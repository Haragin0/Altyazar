"""NLLB-200 çeviri modelini bir kez CTranslate2 biçimine dönüştürür.

Kullanım (proje klasöründe):
    .venv\\Scripts\\python scripts\\nllb_donustur.py               # 1.3B (önerilen, ~5,5 GB indirme)
    .venv\\Scripts\\python scripts\\nllb_donustur.py --model 3.3B  # en büyük (~17,5 GB indirme, ~3,3 GB sonuç)
    .venv\\Scripts\\python scripts\\nllb_donustur.py --model 600M  # daha hafif (~2,5 GB indirme)

Adımlar:
  1. Geçici bir sanal ortam kurar (transformers + CPU sürümü torch + ctranslate2).
  2. Resmi facebook/nllb-200-* modelini Hugging Face'ten indirir.
  3. int8_float16 olarak dönüştürür, tokenizer.json'u yanına kopyalar → models/<model adı>/
  4. Geçici ortamı ve indirilen ham modeli siler.

Not: NLLB-200'ün lisansı CC-BY-NC 4.0'dır (ticari olmayan kullanım).
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time
import venv
from pathlib import Path

MODELS = {
    "1.3B": "facebook/nllb-200-distilled-1.3B",
    "3.3B": "facebook/nllb-200-3.3B",  # dönüştürme sırasında ~20 GB RAM kullanır
    "600M": "facebook/nllb-200-distilled-600M",
}


def say(message: str) -> None:
    print(message, flush=True)


def run(cmd: list, env: dict | None = None) -> None:
    cmd = [str(c) for c in cmd]
    say("$ " + subprocess.list2cmdline(cmd))
    subprocess.run(cmd, check=True, env=env)


def folder_size(folder: Path) -> int:
    total = 0
    for path in folder.rglob("*"):
        try:
            if path.is_file():
                total += path.stat().st_size
        except OSError:
            pass
    return total


def fetch_with_watchdog(cmd: list, env: dict, folder: Path, stall_seconds: int = 180) -> int:
    """İndirmeyi çalıştırır; klasör stall_seconds boyunca hiç büyümezse süreci durdurur (takılma)."""
    proc = subprocess.Popen([str(c) for c in cmd], env=env)
    last_size, last_change = -1, time.monotonic()
    while proc.poll() is None:
        time.sleep(10)
        size = folder_size(folder)
        if size != last_size:
            if last_size >= 0:
                say(f"  {size / 1e9:.1f} GB indirildi")
            last_size, last_change = size, time.monotonic()
        elif time.monotonic() - last_change > stall_seconds:
            say(f"İndirme {stall_seconds} sn'dir ilerlemiyor; yeniden başlatılıyor…")
            proc.kill()
            proc.wait()
            return 1
    return proc.returncode


def main() -> int:
    parser = argparse.ArgumentParser(description="NLLB-200 modelini CTranslate2 biçimine dönüştürür.")
    parser.add_argument("--model", choices=sorted(MODELS), default="1.3B")
    parser.add_argument("--models-dir", help="Model klasörü (varsayılan: ayarlardaki)")
    parser.add_argument("--keep", action="store_true", help="Geçici ortamı ve ham modeli silme")
    args = parser.parse_args()

    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")

    import ctranslate2
    from otoaltyazi import config

    settings = config.load_settings()
    models_dir = Path(args.models_dir) if args.models_dir else settings.resolved_models_dir()
    repo = MODELS[args.model]
    out_dir = models_dir / repo.split("/")[1]
    if (out_dir / "model.bin").is_file() and (out_dir / "tokenizer.json").is_file():
        say(f"Model zaten hazır: {out_dir}")
        return 0

    work = models_dir / ".nllb-gecici"
    env_dir = work / "ortam"
    scripts = env_dir / ("Scripts" if os.name == "nt" else "bin")
    py = scripts / ("python.exe" if os.name == "nt" else "python")
    work.mkdir(parents=True, exist_ok=True)

    if not py.exists():
        say("1/4 Geçici Python ortamı kuruluyor…")
        venv.EnvBuilder(with_pip=True, clear=True).create(env_dir)
    else:
        say("1/4 Geçici Python ortamı zaten var.")

    say("2/4 Dönüştürme araçları kuruluyor (torch CPU, transformers, ctranslate2; kuruluysa atlanır)…")
    run([py, "-m", "pip", "install", "--quiet", "--disable-pip-version-check", "torch",
         "--index-url", "https://download.pytorch.org/whl/cpu"])
    run([py, "-m", "pip", "install", "--quiet", "--disable-pip-version-check",
         f"ctranslate2=={ctranslate2.__version__}", "transformers>=4.40,<5", "sentencepiece", "protobuf"])

    say(f"3/4 {repo} indiriliyor (bağlantı koparsa kaldığı yerden devam eder)…")
    # Düz HTTP indirmesi yarım dosyadan devam edebilir; xet aktarımı edemez.
    env = dict(os.environ, HF_HOME=str(work / "hf"), HF_HUB_DISABLE_SYMLINKS_WARNING="1",
               HF_HUB_DISABLE_XET="1", HF_HUB_ENABLE_HF_TRANSFER="0", PYTHONIOENCODING="utf-8")
    fetch = (
        "import sys; from huggingface_hub import snapshot_download; "
        "snapshot_download(sys.argv[1], allow_patterns=['*.json', '*.bin', '*.model'])"
    )
    for attempt in range(1, 31):
        if fetch_with_watchdog([py, "-c", fetch, repo], env, work / "hf") == 0:
            break
        say(f"İndirme kesildi; yeniden deneniyor ({attempt}/30)…")
        time.sleep(min(60, 5 * attempt))
    else:
        say("HATA: Model indirilemedi. İnternet bağlantınızı kontrol edip betiği yeniden çalıştırın "
            "(indirilen kısım korunur).")
        return 1

    say("Dönüştürülüyor…")
    env["HF_HUB_OFFLINE"] = "1"
    tmp_out = out_dir.with_name(out_dir.name + ".tmp")
    shutil.rmtree(tmp_out, ignore_errors=True)
    converter = scripts / ("ct2-transformers-converter.exe" if os.name == "nt" else "ct2-transformers-converter")
    run([converter, "--model", repo, "--output_dir", tmp_out, "--quantization", "int8_float16",
         "--copy_files", "tokenizer.json", "--low_cpu_mem_usage"], env=env)
    if not ((tmp_out / "model.bin").is_file() and (tmp_out / "tokenizer.json").is_file()):
        say("HATA: Dönüştürme çıktısı eksik.")
        return 1
    if out_dir.exists():
        shutil.rmtree(out_dir)
    tmp_out.rename(out_dir)

    say("4/4 Geçici dosyalar temizleniyor…")
    if not args.keep:
        shutil.rmtree(work, ignore_errors=True)
    size = sum(f.stat().st_size for f in out_dir.iterdir() if f.is_file()) / 1e9
    say(f"Hazır: {out_dir} ({size:.1f} GB)")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except subprocess.CalledProcessError as exc:
        print(f"HATA: Komut başarısız oldu (kod {exc.returncode}).", flush=True)
        sys.exit(1)
