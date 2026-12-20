"""NVIDIA ekran kartında çalışmak için gereken CUDA kütüphanelerini (cuBLAS, cudart) kurar.

Kurulum paketi bunları içermez (~600 MB indirme, ~925 MB yer); uygulamada Araçlar → GPU desteğini kur
bu betiği çalıştırır. Kaynaktan çalışırken aynı iş için: .venv\\Scripts\\python -m pip install -e .[gpu]

Kullanım:
    python scripts\\gpu_hazirla.py
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if (ROOT / "src" / "otoaltyazi").is_dir():
    sys.path.insert(0, str(ROOT / "src"))

from otoaltyazi.gpu import GPU_DOWNLOAD_SIZE, GPU_PACKAGES, REQUIRED_DLLS  # noqa: E402


def say(message: str) -> None:
    print(message, flush=True)


def installed_dlls() -> set[str]:
    """Yeni bir süreçte, kurulu nvidia-* paketlerindeki DLL adları."""
    code = (
        "import nvidia, pathlib\n"
        "for b in nvidia.__path__:\n"
        "    for d in pathlib.Path(b).glob('*/bin/*.dll'): print(d.name.lower())\n"
    )
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    return set(proc.stdout.split()) if proc.returncode == 0 else set()


def main() -> int:
    say(f"CUDA kütüphaneleri kuruluyor ({GPU_DOWNLOAD_SIZE} indirme; bağlantıya göre birkaç dakika sürer)…")
    cmd = [sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "--no-warn-script-location",
           "--progress-bar", "off", *GPU_PACKAGES]
    say("$ " + subprocess.list2cmdline(cmd))
    if subprocess.run(cmd).returncode != 0:
        say("Kurulum başarısız oldu. İnternet bağlantısını ve disk alanını denetleyip yeniden deneyin.")
        return 1
    missing = [n for n in REQUIRED_DLLS if n not in installed_dlls()]
    if missing:
        say(f"Paketler kuruldu ama şu DLL'ler bulunamadı: {', '.join(missing)}")
        return 1
    say("Tamam. GPU desteği kuruldu; Sistem kontrolü ile ekran kartının çalıştığını doğrulayabilirsiniz.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
