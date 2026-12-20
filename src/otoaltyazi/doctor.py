"""Sistem kontrolü: GPU, ffmpeg, modeller, yt-dlp ve DeepL hazır mı?"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path

from . import config, gpu, languages, media

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
SYMBOLS = {"ok": "✓", "warn": "!", "fail": "✗"}


@dataclass
class Check:
    name: str
    status: str  # ok | warn | fail
    detail: str
    hint: str = ""
    action: str = ""  # arayüzde düğmeyle çözülebiliyorsa: "gpu"

    def to_dict(self) -> dict:
        return asdict(self)


def run_checks(settings: config.Settings, quick: bool = False) -> list[Check]:
    checks = [_python()]
    for fn in (_gpu, _ffmpeg, _whisper_model, _language_models, _nllb_model, _llm_model, _speakers, _deepl, _ytdlp):
        try:
            check = fn(settings, quick)
            if check is not None:
                checks.append(check)
        except Exception as exc:  # bir kontrolün çökmesi raporu engellemesin
            checks.append(Check(fn.__name__.strip("_"), "fail", f"Kontrol yapılamadı: {exc}"))
    return checks


def format_report(checks: list[Check]) -> str:
    lines = []
    for c in checks:
        lines.append(f"{SYMBOLS.get(c.status, '?')} {c.name}: {c.detail}")
        if c.hint and c.status != "ok":
            lines.append(f"    → {c.hint}")
    return "\n".join(lines)


def _python() -> Check:
    v = sys.version_info
    ok = (3, 10) <= (v.major, v.minor) < (3, 14)
    return Check("Python", "ok" if ok else "warn", f"{v.major}.{v.minor}.{v.micro}",
                 "" if ok else "Python 3.10–3.13 önerilir (ML paketleri daha yeni sürümlerde eksik olabilir).")


def _gpu(settings: config.Settings, quick: bool) -> Check:
    name = "GPU (CUDA)"
    if settings.device == "cpu":
        return Check(name, "warn", "Ayarlarda CPU seçili; GPU kullanılmıyor.")
    added = gpu.setup_cuda_dll_paths()
    count = gpu.cuda_device_count()
    if count == 0:
        return Check(name, "warn", "Kullanılabilir NVIDIA GPU bulunamadı; işlemler CPU'da (daha yavaş) yapılır.",
                     "NVIDIA sürücüsünü güncelleyin.")
    dll_names = {p.name.lower() for d in added for p in d.glob("*.dll")}
    missing = [n for n in gpu.REQUIRED_DLLS if n not in dll_names]

    def missing_libs(extra: str = "") -> Check:
        if config.is_installed():
            hint = f"Araçlar → 'GPU desteğini kur' ({gpu.GPU_DOWNLOAD_SIZE} indirme)"
        else:
            hint = "Proje klasöründe: .venv\\Scripts\\python -m pip install -e .[gpu]"
        return Check(name, "fail", f"GPU var ama CUDA kütüphaneleri eksik: {', '.join(missing)}{extra}", hint,
                     action="gpu")

    # Kütüphaneler pip paketlerinde yoksa yine de denenir: sistemde CUDA Toolkit kurulu olabilir.
    if missing and quick:
        return missing_libs()
    if quick:
        return Check(name, "ok", f"{count} GPU bulundu (deneme atlandı)")
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe":
        exe = exe.with_name("python.exe")
    start = time.monotonic()
    try:
        proc = subprocess.run(
            [str(exe), "-m", "otoaltyazi.cli", "doctor", "--gpu-test", "--json-progress"],
            capture_output=True, timeout=300, creationflags=_NO_WINDOW,
        )
    except subprocess.TimeoutExpired:
        return Check(name, "fail", "GPU denemesi zaman aşımına uğradı.")
    result = None
    for line in proc.stdout.decode("utf-8", "replace").splitlines():
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        if msg.get("type") == "result":
            result = msg["data"]
    if result is None:
        if missing:
            return missing_libs()
        tail = proc.stderr.decode("utf-8", "replace").strip().splitlines()[-3:]
        return Check(name, "fail", "GPU denemesi çöktü: " + " | ".join(tail),
                     "Ayarlar'dan cihazı CPU yapabilir ya da GPU kütüphanelerini yeniden kurabilirsiniz.")
    status = "ok" if result.get("ok") else ("warn" if result.get("skipped") else "fail")
    if missing and status == "fail":
        return missing_libs()
    detail = f"{result.get('detail', '')} ({time.monotonic() - start:.1f} sn)"
    if missing and status == "ok":
        detail += " · sistemdeki CUDA kütüphaneleri kullanılıyor"
    return Check(name, status, detail, result.get("hint", ""))


def gpu_selftest(settings: config.Settings) -> dict:
    """Ayrı süreçte çalışır: GPU'da gerçek bir çıkarım yaparak CUDA kütüphanelerini dener."""
    gpu.setup_cuda_dll_paths()
    import numpy as np

    models_dir = settings.resolved_models_dir()
    try:
        from faster_whisper import WhisperModel
        from faster_whisper.utils import download_model

        path = download_model(settings.whisper_model, local_files_only=True,
                              cache_dir=str(models_dir / "whisper"))
    except Exception:
        path = None
    if path is None:
        return {"ok": False, "skipped": True,
                "detail": "GPU bulundu; Whisper modeli henüz indirilmediği için deneme ilk transkripsiyonda yapılacak."}
    model = WhisperModel(path, device="cuda", compute_type="float16")
    noise = (np.random.default_rng(0).standard_normal(32000) * 0.05).astype("float32")
    segments, _ = model.transcribe(noise, language="en", vad_filter=False, beam_size=1)
    list(segments)
    import ctranslate2

    name = ""
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"],
                             capture_output=True, timeout=10, creationflags=_NO_WINDOW)
        name = out.stdout.decode("utf-8", "replace").strip().splitlines()[0]
    except (OSError, IndexError, subprocess.TimeoutExpired):
        pass
    return {"ok": True, "detail": f"{name or 'NVIDIA GPU'} · Whisper GPU'da çalıştı (ctranslate2 {ctranslate2.__version__})"}


def _ffmpeg(settings: config.Settings, quick: bool) -> Check:
    try:
        paths = media.find_ffmpeg(settings.ffmpeg_path)
    except media.FFmpegNotFoundError:
        return Check("ffmpeg", "fail", "Bulunamadı (gömülü ve yakılmış altyazı için gerekli).",
                     "PowerShell: winget install Gyan.FFmpeg — sonra uygulamayı yeniden başlatın.")

    def run(*args: str) -> str:
        out = subprocess.run([paths.ffmpeg, "-hide_banner", *args], capture_output=True, timeout=30,
                             creationflags=_NO_WINDOW)
        return out.stdout.decode("utf-8", "replace")

    version = run("-version").splitlines()[0] if run("-version") else "?"
    has_ass = " ass " in run("-filters")
    parts = [version.replace("ffmpeg version ", "sürüm ").split(" Copyright")[0]]
    parts.append("libass var" if has_ass else "libass YOK")
    if not quick:
        parts.append("NVENC çalışıyor" if media.nvenc_available(paths) else "NVENC yok (CPU ile kodlanır)")
    status = "ok" if has_ass else "warn"
    hint = "" if has_ass else "Yakılmış altyazı için libass içeren bir ffmpeg kurun (winget install Gyan.FFmpeg)."
    return Check("ffmpeg", status, " · ".join(parts), hint)


def _whisper_model(settings: config.Settings, quick: bool) -> Check:
    from faster_whisper.utils import download_model

    name = f"Whisper modeli ({settings.whisper_model})"
    try:
        download_model(settings.whisper_model, local_files_only=True,
                       cache_dir=str(settings.resolved_models_dir() / "whisper"))
        return Check(name, "ok", "İndirilmiş")
    except Exception:
        size = {"large-v3": "~3 GB", "large-v3-turbo": "~1,6 GB", "medium": "~1,5 GB",
                config.TURKISH_WHISPER: "~3,1 GB"}.get(
            settings.whisper_model, "birkaç yüz MB")
        return Check(name, "warn", f"Henüz indirilmedi; ilk transkripsiyonda otomatik indirilir ({size}).")


def _language_models(settings: config.Settings, quick: bool) -> Check | None:
    from . import whisper_models

    chosen = {lang: m for lang, m in (settings.language_models or {}).items()
              if m and m != settings.whisper_model}
    if not chosen:
        return None
    missing = []
    for lang, model in chosen.items():
        if whisper_models.is_local(model):
            ready = whisper_models.is_ready(model, settings.resolved_models_dir())
        else:
            try:
                from faster_whisper.utils import download_model

                download_model(model, local_files_only=True,
                               cache_dir=str(settings.resolved_models_dir() / "whisper"))
                ready = True
            except Exception:
                ready = False
        if not ready:
            info = whisper_models.language_model(lang)
            size = info.size if info else (whisper_models.MODELS[model].size if model in whisper_models.MODELS
                                           else "")
            missing.append(f"{languages.name_of(lang)} ({size})" if size else languages.name_of(lang))
    names = ", ".join(languages.name_of(lang) for lang in chosen)
    name = f"Dile özel modeller ({names})"
    if not missing:
        return Check(name, "ok", "İndirilmiş")
    return Check(name, "warn", "Henüz indirilmedi; o dildeki ilk videoda indirilir: " + ", ".join(missing))


def _speakers(settings: config.Settings, quick: bool) -> Check:
    from .diarize import DOWNLOAD_SIZE, models_ready

    name = "Konuşmacı ayrımı"
    try:
        from .diarize import _load_sherpa

        version = _load_sherpa().__version__
    except Exception as exc:
        status = "fail" if settings.diarize else "warn"
        return Check(name, status, f"sherpa-onnx yüklenemedi: {exc}", "pip install sherpa-onnx")
    if models_ready(settings.resolved_models_dir()):
        return Check(name, "ok", f"Hazır (sherpa-onnx {version})")
    detail = f"Model ilk kullanımda indirilir ({DOWNLOAD_SIZE})."
    return Check(name, "ok" if not settings.diarize else "warn", detail)


def _nllb_model(settings: config.Settings, quick: bool) -> Check:
    from .translate.nllb import PREPARE_HINT, model_ready

    folder = settings.resolved_models_dir() / settings.nllb_model
    if model_ready(folder):
        size = sum(f.stat().st_size for f in folder.iterdir() if f.is_file()) / 1e9
        return Check(f"NLLB modeli ({settings.nllb_model})", "ok", f"Hazır ({size:.1f} GB)")
    status = "fail" if settings.engine == "nllb" else "warn"
    return Check(f"NLLB modeli ({settings.nllb_model})", status, "Hazır değil.", PREPARE_HINT)


def _llm_model(settings: config.Settings, quick: bool) -> Check:
    from .translate.llm import LLAMA_BUILD, PREPARE_HINT, model_path, server_dir, server_exe

    name = f"Yerel dil modeli ({settings.llm_model})"
    models_dir = settings.resolved_models_dir()
    used = settings.engine == "llm"
    missing = []
    exe = server_exe(models_dir)
    if exe is None:
        missing.append("llama.cpp (llama-server)")
    path = model_path(models_dir, settings.llm_model)
    if not path.is_file():
        missing.append("model dosyası")
    if missing:
        detail = f"Hazır değil: {', '.join(missing)} eksik." + ("" if used else " (yalnızca bu motor için gerekli)")
        return Check(name, "fail" if used else "warn", detail, PREPARE_HINT)
    version_file = server_dir(models_dir) / "SURUM.txt"
    version = version_file.read_text(encoding="utf-8").strip() if version_file.is_file() else "?"
    parts = [f"Hazır ({path.stat().st_size / 1e9:.1f} GB)", f"llama.cpp {version}"]
    status, hint = "ok", ""
    if version != LLAMA_BUILD:
        status, hint = "warn", "Önerilen llama.cpp sürümü farklı; " + PREPARE_HINT
    if not quick and used:
        from .translate.base import TranslationError
        from .translate.llm import LlmTranslator

        started = time.monotonic()
        try:
            translator = LlmTranslator(models_dir, settings.llm_model, settings.device, parallel=1)
            try:
                out = translator.translate(["Good morning."], "en", "tr")[0]
            finally:
                translator.close()
        except TranslationError as exc:
            return Check(name, "fail", str(exc), PREPARE_HINT)
        parts.append(f"deneme: 'Good morning.' → '{out}' ({time.monotonic() - started:.1f} sn)")
    return Check(name, status, " · ".join(parts), hint)


def _deepl(settings: config.Settings, quick: bool) -> Check:
    key = config.get_deepl_key()
    if not key:
        status = "fail" if settings.engine == "deepl" else "warn"
        return Check("DeepL", status, "API anahtarı yok (yalnızca DeepL motoru için gerekli).",
                     "Ayarlar → DeepL bölümünden anahtarınızı ekleyin.")
    if quick:
        return Check("DeepL", "ok", "Anahtar kayıtlı (deneme atlandı)")
    from .translate.base import TranslationError
    from .translate.deepl_engine import DeepLTranslator

    try:
        usage = DeepLTranslator(key).usage()
    except TranslationError as exc:
        return Check("DeepL", "fail", str(exc))
    if usage is None:
        return Check("DeepL", "ok", "Anahtar geçerli")
    count, limit = usage
    return Check("DeepL", "ok", f"Anahtar geçerli · bu ay {count:,} / {limit:,} karakter".replace(",", "."))


def _ytdlp(settings: config.Settings, quick: bool) -> Check:
    try:
        from yt_dlp.version import __version__ as version
    except ImportError:
        return Check("yt-dlp", "fail", "Kurulu değil.", "pip install -U yt-dlp[default]")
    deno = shutil.which("deno")
    local = os.environ.get("LOCALAPPDATA")
    if not deno and local and (Path(local) / "Microsoft" / "WinGet" / "Links" / "deno.exe").exists():
        deno = "deno"
    from .ytdlp_update import STALE_DAYS, age_days

    age = age_days(version)
    if age is not None and age > STALE_DAYS:
        return Check("yt-dlp", "warn", f"Sürüm {version} · {age} gün önce çıktı",
                     "Siteler değiştikçe linkten indirme bozulabilir: Araçlar → yt-dlp'yi güncelle"
                     + ("" if deno else ". YouTube için Deno da gerekebilir: winget install DenoLand.Deno"),
                     action="ytdlp")
    if deno:
        return Check("yt-dlp", "ok", f"Sürüm {version} · Deno var")
    return Check("yt-dlp", "warn", f"Sürüm {version} · Deno yok",
                 "YouTube linkleri için gerekebilir: winget install DenoLand.Deno")
