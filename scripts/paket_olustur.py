"""Python kurmadan çalışan kurulum paketini oluşturur.

Kullanım (proje klasöründe):
    .venv\\Scripts\\python scripts\\paket_olustur.py             # dist\\OtoVideoAltyazi\\ (taşınabilir klasör)
    .venv\\Scripts\\python scripts\\paket_olustur.py --kurulum   # + dist\\OtoVideoAltyazi-Kurulum-<sürüm>.exe
    .venv\\Scripts\\python scripts\\paket_olustur.py --zip       # + dist\\OtoVideoAltyazi-<sürüm>.zip

Adımlar:
  1. Bu bilgisayardaki Python'u (sanal ortamın temel kurulumu) testler, tkinter, IDLE ve belgeler
     olmadan dist\\OtoVideoAltyazi\\python\\ altına kopyalar; pip'i ensurepip ile (çevrimdışı) ekler.
  2. Uygulamayı tekerlek (wheel) olarak paketleyip bağımlılıklarıyla birlikte bu Python'a kurar
     (PyPI'den; pip önbelleği varsa oradan). GPU kütüphaneleri (~925 MB) varsayılan olarak eklenmez:
     uygulamada Araçlar → GPU desteğini kur ile sonradan indirilir (--gpu ile pakete eklenir).
  3. Hazırlık betiklerini, ffmpeg'i (bulunduğu yerden), simgeyi ve başlatıcıyı ekler.
  4. --kurulum ile Inno Setup 6 (ISCC.exe) kullanarak kurulum dosyası üretir (paket\\kurulum.iss).

Kurulum dosyası kullanıcı klasörüne kurar (%LOCALAPPDATA%\\Programs\\OtoVideoAltyazi), yönetici izni istemez.
Ayarlar, modeller ve önbellek yine %APPDATA% / %LOCALAPPDATA%\\OtoVideoAltyazi altında kalır.
"""

from __future__ import annotations

import argparse
import datetime as dt
import os
import shutil
import subprocess
import sys
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
APP_DIR_NAME = "OtoVideoAltyazi"
MARKER = "OTOALTYAZI_PAKET.txt"  # yalnızca bu dosyayı içeren klasör silinip yeniden oluşturulur

# Ana dizine kopyalanan hazırlık betikleri (uygulama bunları Araçlar menüsünden çalıştırır)
BUNDLED_SCRIPTS = ("nllb_donustur.py", "llm_hazirla.py", "gpu_hazirla.py")

# Python kopyalanırken atlananlar (kökten göreli, / ile)
SKIP_DIRS = {
    "Doc", "Tools", "include", "libs", "Scripts", "tcl",
    "Lib/test", "Lib/idlelib", "Lib/tkinter", "Lib/turtledemo", "Lib/site-packages",
}
SKIP_FILES = {"DLLs/_tkinter.pyd", "DLLs/tcl86t.dll", "DLLs/tk86t.dll", "NEWS.txt", "Lib/turtle.py"}

# Gömülü PySide6'dan atılanlar: geliştirici araçları ve QML; Qt çevirilerinden yalnızca Türkçe kalır.
PYSIDE_SKIP_DIRS = ("include", "typesystems", "glue", "metatypes", "qml", "scripts")


def say(message: str) -> None:
    print(message, flush=True)


def run(cmd: list, **kwargs) -> None:
    cmd = [str(c) for c in cmd]
    say("$ " + subprocess.list2cmdline(cmd))
    subprocess.run(cmd, check=True, **kwargs)


def skip_python_path(rel: str) -> bool:
    """Python kurulumundan kopyalanmayacak mı? rel: kökten göreli yol (/ ile)."""
    parts = PurePosixPath(rel).parts
    if "__pycache__" in parts:
        return True
    for n in range(1, len(parts) + 1):
        if "/".join(parts[:n]) in SKIP_DIRS:
            return True
    name = parts[-1].lower()
    return rel in SKIP_FILES or name.endswith((".pdb", "_d.pyd", "_d.dll", "_d.exe"))


def copy_python(base: Path, dest: Path) -> None:
    if not (base / "python.exe").is_file() or not (base / "Lib" / "os.py").is_file():
        raise SystemExit(f"Geçerli bir Python kurulumu değil: {base}")
    count = 0
    for src in base.rglob("*"):
        rel = src.relative_to(base).as_posix()
        if src.is_dir() or skip_python_path(rel):
            continue
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, target)
        count += 1
    say(f"Python kopyalandı: {count} dosya ({base})")


def prune_pyside(site_packages: Path) -> int:
    """PySide6'dan çalışma için gerekmeyen dosyaları siler; silinen bayt sayısını döndürür."""
    pyside = site_packages / "PySide6"
    if not pyside.is_dir():
        return 0
    removed = 0

    def drop(path: Path) -> None:
        nonlocal removed
        if path.is_dir():
            removed += sum(f.stat().st_size for f in path.rglob("*") if f.is_file())
            shutil.rmtree(path)
        elif path.is_file():
            removed += path.stat().st_size
            path.unlink()

    for name in PYSIDE_SKIP_DIRS:
        drop(pyside / name)
    for exe in pyside.glob("*.exe"):  # designer, linguist, qml araçları…
        if exe.name.lower() != "qtwebengineprocess.exe":
            drop(exe)
    translations = pyside / "translations"
    if translations.is_dir():
        for qm in translations.rglob("*"):
            if qm.is_file() and not qm.stem.endswith("_tr"):
                drop(qm)
    return removed


def find_ffmpeg_dir(explicit: str | None) -> Path | None:
    if explicit:
        return Path(explicit)
    sys.path.insert(0, str(ROOT / "src"))
    from otoaltyazi.media import FFmpegNotFoundError, find_ffmpeg

    try:
        return Path(find_ffmpeg().ffmpeg).parent
    except FFmpegNotFoundError:
        return None


def ffmpeg_version(exe: Path) -> str:
    try:
        out = subprocess.run([str(exe), "-version"], capture_output=True, text=True, timeout=30).stdout
    except (OSError, subprocess.TimeoutExpired):
        return "bilinmiyor"
    return out.splitlines()[0] if out else "bilinmiyor"


def copy_ffmpeg(src_dir: Path, dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    # ffprobe gerekmez: medya bilgisi PyAV ile okunur (paket ~230 MB küçülür).
    if not (src_dir / "ffmpeg.exe").is_file():
        raise SystemExit(f"ffmpeg.exe bulunamadı: {src_dir}")
    shutil.copy2(src_dir / "ffmpeg.exe", dest / "ffmpeg.exe")
    for lic in (src_dir / "LICENSE", src_dir.parent / "LICENSE", src_dir.parent / "LICENSE.txt"):
        if lic.is_file():
            shutil.copy2(lic, dest / "LICENSE.txt")
            break
    version = ffmpeg_version(dest / "ffmpeg.exe")
    (dest / "BENIOKU.txt").write_text(
        "Bu klasördeki ffmpeg, FFmpeg projesinin (https://ffmpeg.org) derlenmiş hâlleridir.\n"
        f"Sürüm: {version}\n"
        "Lisans: GPL-3.0 (LICENSE.txt). Derleme: Gyan Doshi (https://www.gyan.dev/ffmpeg/builds/).\n"
        "Kaynak kod: https://ffmpeg.org/download.html ve derleme betikleri "
        "https://github.com/GyanD/codexffmpeg adresindedir.\n"
        "OtoVideoAltyazı ffmpeg'i ayrı bir program olarak çalıştırır; ona bağlanmaz.\n",
        encoding="utf-8",
    )
    say(f"ffmpeg eklendi: {version}")


def find_iscc() -> Path | None:
    found = shutil.which("ISCC") or shutil.which("iscc")
    if found:
        return Path(found)
    for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"),
                 str(Path(os.environ.get("LOCALAPPDATA", "")) / "Programs")):
        if base and (Path(base) / "Inno Setup 6" / "ISCC.exe").is_file():
            return Path(base) / "Inno Setup 6" / "ISCC.exe"
    return None


def launcher_text() -> str:
    return (
        "@echo off\r\n"
        "rem OtoVideoAltyazi'yi konsol penceresi olmadan baslatir (tasinabilir kullanim).\r\n"
        'start "" "%~dp0python\\pythonw.exe" -s -m otoaltyazi %*\r\n'
    )


def folder_size(folder: Path) -> int:
    return sum(f.stat().st_size for f in folder.rglob("*") if f.is_file())


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--python", help="Kopyalanacak Python kurulumu (varsayılan: bu ortamın temel Python'u)")
    parser.add_argument("--ffmpeg", help="ffmpeg.exe'nin bulunduğu klasör (varsayılan: otomatik bul)")
    parser.add_argument("--ffmpegsiz", action="store_true", help="ffmpeg'i pakete ekleme")
    parser.add_argument("--gpu", action="store_true", help="CUDA kütüphanelerini de ekle (~925 MB)")
    parser.add_argument("--cikti", default=str(ROOT / "dist"), help="Çıktı klasörü")
    parser.add_argument("--kurulum", action="store_true", help="Inno Setup ile kurulum dosyası üret")
    parser.add_argument("--zip", action="store_true", help="Taşınabilir .zip üret")
    args = parser.parse_args()

    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    sys.path.insert(0, str(ROOT / "src"))
    from otoaltyazi import __version__

    out_root = Path(args.cikti)
    app = out_root / APP_DIR_NAME
    if app.exists():
        if not (app / MARKER).is_file():
            raise SystemExit(f"{app} zaten var ve bu betiğin oluşturduğu bir paket değil; silmiyorum.")
        say(f"Eski paket siliniyor: {app}")
        shutil.rmtree(app)
    app.mkdir(parents=True)
    (app / MARKER).write_text(f"{__version__}\n{dt.datetime.now():%Y-%m-%d %H:%M}\n", encoding="utf-8")

    say("1/4 Python kopyalanıyor…")
    base = Path(args.python) if args.python else Path(sys.base_prefix)
    py_dir = app / "python"
    copy_python(base, py_dir)
    py = py_dir / "python.exe"
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV")}
    env["PYTHONNOUSERSITE"] = "1"  # kullanıcının kendi site-packages'ı karışmasın
    run([py, "-m", "ensurepip", "--default-pip"], env=env)

    say("2/4 Uygulama ve bağımlılıkları kuruluyor…")
    wheel_dir = ROOT / "build" / "paket-wheel"
    shutil.rmtree(wheel_dir, ignore_errors=True)
    run([sys.executable, "-m", "pip", "wheel", "--no-deps", "--disable-pip-version-check", "-w", wheel_dir, ROOT])
    wheel = next(wheel_dir.glob("otoaltyazi-*.whl"))
    spec = f"{wheel}[gpu]" if args.gpu else str(wheel)
    run([py, "-m", "pip", "install", "--disable-pip-version-check", "--no-warn-script-location",
         "--progress-bar", "off", spec], env=env)
    site_packages = py_dir / "Lib" / "site-packages"
    removed = prune_pyside(site_packages)
    say(f"PySide6'dan gereksiz dosyalar atıldı: {removed / 1e6:.0f} MB")
    # pip'in Scripts\*.exe başlatıcıları python.exe'nin mutlak yolunu içerir; kurulumdan sonra çalışmaz.
    shutil.rmtree(py_dir / "Scripts", ignore_errors=True)
    run([py, "-m", "compileall", "-q", "-j", "0", py_dir / "Lib"], env=env)

    say("3/4 Betikler, ffmpeg ve başlatıcı ekleniyor…")
    (app / "scripts").mkdir()
    for name in BUNDLED_SCRIPTS:
        shutil.copy2(ROOT / "scripts" / name, app / "scripts" / name)
    shutil.copy2(ROOT / "src" / "otoaltyazi" / "ui" / "simge.ico", app / "simge.ico")
    (app / "OtoVideoAltyazi.bat").write_text(launcher_text(), encoding="ascii")
    if not args.ffmpegsiz:
        ff = find_ffmpeg_dir(args.ffmpeg)
        if ff is None:
            raise SystemExit("ffmpeg bulunamadı. --ffmpeg <klasör> verin ya da --ffmpegsiz kullanın.")
        copy_ffmpeg(ff, app / "ffmpeg")
    say(f"Paket hazır: {app} ({folder_size(app) / 1e9:.2f} GB)")

    if args.zip:
        say("Zip oluşturuluyor…")
        archive = shutil.make_archive(str(out_root / f"{APP_DIR_NAME}-{__version__}"), "zip", out_root, APP_DIR_NAME)
        say(f"Zip: {archive} ({Path(archive).stat().st_size / 1e9:.2f} GB)")

    if args.kurulum:
        say("4/4 Kurulum dosyası oluşturuluyor…")
        iscc = find_iscc()
        if iscc is None:
            raise SystemExit("Inno Setup 6 bulunamadı (ISCC.exe). Kurmak için: winget install JRSoftware.InnoSetup")
        run([iscc, "/Q", f"/DSurum={__version__}", f"/DKaynak={app}", f"/DCikti={out_root}",
             ROOT / "paket" / "kurulum.iss"])
        setup = out_root / f"{APP_DIR_NAME}-Kurulum-{__version__}.exe"
        say(f"Kurulum dosyası: {setup} ({setup.stat().st_size / 1e9:.2f} GB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
