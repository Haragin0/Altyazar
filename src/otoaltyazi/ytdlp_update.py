"""yt-dlp'yi uygulamanın kendi Python'unda güncelleme (Araçlar → yt-dlp'yi güncelle).

Siteler değiştikçe yt-dlp'nin yeni sürümü gerekir. Kurulum paketi kendi Python'unu ve pip'ini kullanıcı
klasöründe (yazılabilir) taşıdığından güncelleme yalnızca `python -m pip install -U yt-dlp` demektir.
Çıktı satır satır yazılır (pencerede görünür); sonunda yeni sürüm uygulamanın kullanacağı biçimde, ayrı
bir süreçte okunarak doğrulanır.

Çalıştırma: python -m otoaltyazi.ytdlp_update
"""

from __future__ import annotations

import datetime as dt
import os
import re
import subprocess
import sys

PACKAGE = "yt-dlp"
STALE_DAYS = 60  # bu kadar eski sürüm için sistem kontrolü uyarır

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def installed_version(python: str | None = None) -> str | None:
    """Uygulamanın göreceği yt-dlp sürümü; ayrı süreçte okunur (bu süreçteki eski içe aktarma etkilemez)."""
    code = "import yt_dlp.version as v; print(v.__version__)"
    try:
        proc = subprocess.run([python or sys.executable, "-c", code], capture_output=True, text=True,
                              timeout=60, creationflags=_NO_WINDOW, env=_env())
    except (OSError, subprocess.TimeoutExpired):
        return None
    return proc.stdout.strip() or None if proc.returncode == 0 else None


def version_date(version: str | None) -> dt.date | None:
    """yt-dlp sürümleri tarihtir: 2026.12.06 (ara sürümlerde 2026.12.06.1)."""
    if not version:
        return None
    parts = version.split(".")
    try:
        return dt.date(int(parts[0]), int(parts[1]), int(parts[2]))
    except (ValueError, IndexError):
        return None


def age_days(version: str | None, today: dt.date | None = None) -> int | None:
    date = version_date(version)
    if date is None:
        return None
    return ((today or dt.date.today()) - date).days


def _env() -> dict:
    env = dict(os.environ)
    env.setdefault("PYTHONIOENCODING", "utf-8")
    return env


def pip_command(python: str | None = None) -> list[str]:
    return [python or sys.executable, "-m", "pip", "install", "--upgrade", "--disable-pip-version-check",
            "--no-input", PACKAGE]


def update(python: str | None = None, out=None) -> tuple[str | None, str | None]:
    """pip ile günceller; (önceki, sonraki) sürüm. pip başarısız olursa RuntimeError."""
    out = out or sys.stdout
    before = installed_version(python)
    print(f"Kurulu sürüm: {before or 'yok'}", file=out, flush=True)
    cmd = pip_command(python)
    print("$ " + subprocess.list2cmdline(cmd), file=out, flush=True)
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                            errors="replace", creationflags=_NO_WINDOW, env=_env())
    assert proc.stdout is not None
    lines = []
    for line in proc.stdout:
        lines.append(line)
        print(line.rstrip(), file=out, flush=True)
    if proc.wait() != 0:
        raise RuntimeError(f"pip başarısız oldu (çıkış kodu {proc.returncode}). İnternet bağlantısını ve "
                           "yukarıdaki iletiyi kontrol edin.")
    after = installed_version(python)
    if after is None:
        raise RuntimeError("Güncellemeden sonra yt-dlp yüklenemedi.")
    installed = installed_by_pip("".join(lines))
    if installed and not same_version(installed, after):
        # Ör. Python klasörü yazılamadığı için pip kullanıcı klasörüne kurdu; uygulama onu görmez.
        raise RuntimeError(f"pip {installed} sürümünü kurdu ama uygulama hâlâ {after} sürümünü görüyor. "
                           "Python klasörü yazılamıyor olabilir.")
    return before, after


def same_version(a: str, b: str) -> bool:
    """pip sürümü normalleştirir (2026.12.6), yt-dlp kendini 2026.12.06 diye bildirir."""
    return [int(x) for x in re.findall(r"\d+", a)] == [int(x) for x in re.findall(r"\d+", b)]


def installed_by_pip(output: str) -> str | None:
    """pip çıktısındaki 'Successfully installed ... yt-dlp-2026.12.13' satırından sürüm."""
    match = re.search(r"Successfully installed .*?\byt[-_]dlp-(\S+)", output, re.I)
    return match.group(1) if match else None


def main() -> int:
    try:
        before, after = update()
    except RuntimeError as exc:
        print(f"Hata: {exc}", file=sys.stderr, flush=True)
        return 1
    if before and same_version(before, after or ""):
        print(f"yt-dlp zaten en yeni sürümde: {after}.", flush=True)
    else:
        print(f"yt-dlp güncellendi: {before or 'yok'} → {after}. Sonraki indirmeler yeni sürümü kullanır.",
              flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
