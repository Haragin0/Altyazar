"""GPU (CUDA) kurulumu: pip ile gelen NVIDIA kütüphanelerini bulma ve cihaz seçimi."""

from __future__ import annotations

import logging
import os
from pathlib import Path

log = logging.getLogger(__name__)

# pyproject.toml'daki 'gpu' ek grubuyla aynı olmalı (testte denetlenir). Kurulum paketinde bunlar
# büyük olduğu için (~600 MB indirme, ~925 MB yer) yalnızca NVIDIA ekran kartı olanlara sonradan kurulur
# (scripts/gpu_hazirla.py, Araçlar → GPU desteğini kur). cuDNN gerekmez: ctranslate2 4.9 Whisper'ı
# yalnızca cuBLAS ile GPU'da çalıştırır; çıktı cuDNN'li ortamla birebir aynı (Aralık 2026 ölçümü).
GPU_PACKAGES = (
    "nvidia-cublas-cu12>=12.4",
    "nvidia-cuda-runtime-cu12>=12.4,<13",
)
GPU_DOWNLOAD_SIZE = "~600 MB"
REQUIRED_DLLS = ("cublas64_12.dll", "cublaslt64_12.dll")

_dll_handles: list = []  # os.add_dll_directory tutamaçları canlı kalmalı
_added_dirs: list[Path] = []
_configured = False


def setup_cuda_dll_paths() -> list[Path]:
    """CUDA DLL klasörlerini (pip paketleri nvidia-*: cuBLAS, cudart; varsa cuDNN) arama yoluna ekler.

    ctranslate2 veya faster_whisper içe aktarılmadan önce çağrılmalıdır. Eklenen klasörleri döndürür.
    """
    global _configured
    if _configured or os.name != "nt":
        return list(_added_dirs)
    _configured = True
    try:
        import nvidia  # ad alanı paketi: nvidia-cublas-cu12, nvidia-cuda-runtime-cu12
    except ImportError:
        return []
    for base in list(getattr(nvidia, "__path__", [])):
        for sub in sorted(Path(base).iterdir()):
            bin_dir = sub / "bin"
            if bin_dir.is_dir() and any(bin_dir.glob("*.dll")):
                try:
                    _dll_handles.append(os.add_dll_directory(str(bin_dir)))
                except OSError:
                    continue
                os.environ["PATH"] = str(bin_dir) + os.pathsep + os.environ.get("PATH", "")
                _added_dirs.append(bin_dir)
    if _added_dirs:
        log.debug("CUDA DLL klasörleri eklendi: %s", ", ".join(map(str, _added_dirs)))
    return list(_added_dirs)


def cuda_device_count() -> int:
    setup_cuda_dll_paths()
    try:
        import ctranslate2

        return int(ctranslate2.get_cuda_device_count())
    except Exception as exc:
        log.debug("CUDA cihazı sorgulanamadı: %s", exc)
        return 0


def pick_device(preference: str = "auto") -> tuple[str, str]:
    """(cihaz, hesaplama türü) döndürür: GPU'da float16, CPU'da int8."""
    if preference == "cpu":
        return "cpu", "int8"
    if cuda_device_count() > 0:
        return "cuda", "float16"
    if preference == "cuda":
        log.warning("CUDA istendi ama kullanılabilir GPU bulunamadı; CPU kullanılacak.")
    return "cpu", "int8"


def looks_like_cuda_error(exc: BaseException) -> bool:
    text = str(exc).lower()
    return any(key in text for key in ("cuda", "cublas", "cudnn", "gpu", "out of memory"))
