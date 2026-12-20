"""Yerel büyük dil modeli (LLM) çeviri motorunu bir kez hazırlar.

Kullanım (proje klasöründe; uygulamada Araçlar → Yerel dil modelini hazırla aynı işi yapar):
    .venv\\Scripts\\python scripts\\llm_hazirla.py                          # önerilen model (Hy-MT3-7B)
    .venv\\Scripts\\python scripts\\llm_hazirla.py --model Qwen3.5-9B-Q4_K_M.gguf
    .venv\\Scripts\\python scripts\\llm_hazirla.py --liste                  # bilinen modeller

Adımlar:
  1. llama.cpp'nin resmi Windows CUDA derlemesini (llama-server, ~377 MB) GitHub'dan indirir,
     SHA-256 özetini doğrular ve models/llama.cpp/ klasörüne açar. Sistem kurulumu yapılmaz.
  2. CUDA çalışma zamanı kütüphanesini (nvidia-cuda-runtime-cu12, ~4 MB) sanal ortama kurar;
     cuBLAS zaten 'gpu' ek grubuyla gelir.
  3. Seçilen GGUF modelini Hugging Face'ten models/llm/ klasörüne indirir.
"""

from __future__ import annotations

import argparse
import hashlib
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if (ROOT / "src" / "otoaltyazi").is_dir():  # kaynaktan çalışırken; kurulum paketinde paket zaten kurulu
    sys.path.insert(0, str(ROOT / "src"))

from otoaltyazi.translate.llm import (  # noqa: E402
    DEFAULT_MODEL,
    LLAMA_BUILD,
    LLAMA_SHA256,
    LLAMA_ZIP,
    LLM_MODELS,
    server_exe,
)


def say(message: str) -> None:
    print(message, flush=True)


for _stream in (sys.stdout, sys.stderr):  # Windows konsolu (cp1254) '→' gibi karakterleri yazamaz
    if _stream is not None and hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")


def download(url: str, dest: Path) -> None:
    tmp = dest.with_suffix(dest.suffix + ".part")
    with urllib.request.urlopen(url, timeout=60) as resp, open(tmp, "wb") as out:
        total = int(resp.headers.get("Content-Length") or 0)
        done = 0
        while True:
            chunk = resp.read(1 << 20)
            if not chunk:
                break
            out.write(chunk)
            done += len(chunk)
            if total:
                print(f"\r  {done / 1e6:7.0f} / {total / 1e6:.0f} MB", end="", flush=True)
    print()
    tmp.replace(dest)


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def prepare_server(models_dir: Path) -> None:
    target = models_dir / "llama.cpp"
    if server_exe(models_dir) is not None and (target / "SURUM.txt").read_text(encoding="utf-8").strip() == LLAMA_BUILD:
        say(f"llama.cpp {LLAMA_BUILD} zaten hazır: {target}")
        return
    url = f"https://github.com/ggml-org/llama.cpp/releases/download/{LLAMA_BUILD}/{LLAMA_ZIP}"
    zip_path = models_dir / LLAMA_ZIP
    say(f"llama.cpp {LLAMA_BUILD} (CUDA 12.4) indiriliyor, ~377 MB: {url}")
    download(url, zip_path)
    digest = sha256(zip_path)
    if digest != LLAMA_SHA256:
        zip_path.unlink(missing_ok=True)
        raise SystemExit(f"SHA-256 tutmadı ({digest}); dosya silindi.")
    if target.exists():
        shutil.rmtree(target)
    target.mkdir(parents=True)
    with zipfile.ZipFile(zip_path) as zf:
        for member in zf.infolist():  # yalnızca düz dosyalar, klasör dışına yazma yok
            name = Path(member.filename).name
            if member.is_dir() or not name:
                continue
            with zf.open(member) as src, open(target / name, "wb") as dst:
                shutil.copyfileobj(src, dst)
    (target / "SURUM.txt").write_text(LLAMA_BUILD + "\n", encoding="utf-8")
    zip_path.unlink()
    say(f"llama.cpp hazır: {target}")


def prepare_cudart() -> None:
    try:
        import nvidia.cuda_runtime  # noqa: F401

        say("CUDA çalışma zamanı zaten kurulu.")
        return
    except ImportError:
        pass
    say("CUDA çalışma zamanı kuruluyor (nvidia-cuda-runtime-cu12, ~4 MB)…")
    subprocess.run([sys.executable, "-m", "pip", "install", "nvidia-cuda-runtime-cu12>=12.4,<13"], check=True)


def prepare_model(models_dir: Path, name: str) -> None:
    info = LLM_MODELS[name]
    dest = models_dir / "llm" / name
    if dest.is_file():
        say(f"Model zaten indirilmiş: {dest}")
        return
    from huggingface_hub import hf_hub_download

    say(f"{name} indiriliyor ({info.size}, lisans {info.license}): {info.repo}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    hf_hub_download(info.repo, info.filename, local_dir=str(dest.parent))
    downloaded = dest.parent / info.filename
    if downloaded != dest:
        downloaded.replace(dest)
    say(f"Model hazır: {dest}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--model", default=DEFAULT_MODEL, choices=sorted(LLM_MODELS))
    parser.add_argument("--models-dir", help="Model klasörü (varsayılan: ayarlardaki)")
    parser.add_argument("--liste", action="store_true", help="Bilinen modelleri göster")
    parser.add_argument("--yalnizca-model", action="store_true", help="llama.cpp'yi atla, yalnızca modeli indir")
    args = parser.parse_args()
    if args.liste:
        for name, info in LLM_MODELS.items():
            mark = " (önerilen)" if name == DEFAULT_MODEL else ""
            say(f"{name:32} {info.size:>8}  {info.license:12} {info.note}{mark}")
        return
    if args.models_dir:
        models_dir = Path(args.models_dir)
    else:
        from otoaltyazi import config

        models_dir = config.load_settings().resolved_models_dir()
    models_dir.mkdir(parents=True, exist_ok=True)
    if not args.yalnizca_model:
        prepare_server(models_dir)
        prepare_cudart()
    prepare_model(models_dir, args.model)
    use_model(models_dir, args.model)


def use_model(models_dir: Path, name: str) -> None:
    """Hazırlanan modeli ayarlara yazar; motor NLLB ise yerel dil modeline geçer (DeepL seçimi korunur)."""
    from otoaltyazi import config

    settings = config.load_settings()
    if settings.resolved_models_dir().resolve() != models_dir.resolve():
        say(f"Tamam. Model, uygulamanın model klasöründen ({settings.resolved_models_dir()}) farklı bir yere kuruldu.")
        return
    if not config.llm_ready(settings):
        settings.llm_model = name
    if settings.engine == "nllb":
        settings.engine = "llm"
    config.save_settings(settings)
    if settings.engine == "llm":
        say(f"Tamam. Çeviri motoru artık yerel dil modeli ({settings.llm_model}).")
    else:
        say("Tamam. Yerel dil modelini kullanmak için uygulamada çeviri motoru olarak 'Yerel dil modeli'ni seçin.")


if __name__ == "__main__":
    main()
