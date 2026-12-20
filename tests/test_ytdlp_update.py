"""yt-dlp'yi uygulama içinden güncelleme."""

from __future__ import annotations

import datetime as dt
import io
import subprocess
import sys

import pytest

from otoaltyazi import doctor, download, ytdlp_update


def test_version_age():
    assert ytdlp_update.version_date("2026.12.06") == dt.date(2026, 12, 6)
    assert ytdlp_update.version_date("2026.12.06.1") == dt.date(2026, 12, 6)
    assert ytdlp_update.version_date("garip") is None and ytdlp_update.age_days(None) is None
    assert ytdlp_update.age_days("2026.10.01", dt.date(2026, 12, 14)) == 74


def test_installed_by_pip():
    out = "Installing collected packages: yt-dlp\nSuccessfully installed yt-dlp-2026.12.13\n"
    assert ytdlp_update.installed_by_pip(out) == "2026.12.13"
    assert ytdlp_update.installed_by_pip("Requirement already satisfied: yt-dlp") is None


def test_installed_version_reads_current_python():
    import yt_dlp.version

    assert ytdlp_update.installed_version() == yt_dlp.version.__version__


class FakePopen:
    def __init__(self, lines, code=0):
        self.stdout = iter(lines)
        self.returncode = code

    def wait(self):
        return self.returncode


def test_same_version_ignores_zero_padding():
    assert ytdlp_update.same_version("2026.12.6", "2026.12.06")
    assert not ytdlp_update.same_version("2026.12.12", "2026.12.06")
    assert not ytdlp_update.same_version("2026.12.6", "2026.12.06.1")


def test_update_accepts_normalized_pip_version(monkeypatch):
    versions = iter(["2026.11.23", "2026.12.06"])
    monkeypatch.setattr(ytdlp_update, "installed_version", lambda python=None: next(versions))
    monkeypatch.setattr(subprocess, "Popen",
                        lambda cmd, **kw: FakePopen(["Successfully installed yt-dlp-2026.12.6\n"]))
    assert ytdlp_update.update(out=io.StringIO()) == ("2026.11.23", "2026.12.06")


def test_update_reports_versions(monkeypatch):
    versions = iter(["2026.10.01", "2026.12.13"])
    monkeypatch.setattr(ytdlp_update, "installed_version", lambda python=None: next(versions))
    monkeypatch.setattr(subprocess, "Popen",
                        lambda cmd, **kw: FakePopen(["Successfully installed yt-dlp-2026.12.13\n"]))
    out = io.StringIO()
    assert ytdlp_update.update(out=out) == ("2026.10.01", "2026.12.13")
    assert "--upgrade" in out.getvalue() and "Successfully installed" in out.getvalue()


def test_update_detects_invisible_install(monkeypatch):
    monkeypatch.setattr(ytdlp_update, "installed_version", lambda python=None: "2026.10.01")
    monkeypatch.setattr(subprocess, "Popen",
                        lambda cmd, **kw: FakePopen(["Successfully installed yt-dlp-2026.12.13\n"]))
    with pytest.raises(RuntimeError, match="hâlâ 2026.10.01"):
        ytdlp_update.update(out=io.StringIO())


def test_update_pip_failure(monkeypatch):
    monkeypatch.setattr(ytdlp_update, "installed_version", lambda python=None: "2026.10.01")
    monkeypatch.setattr(subprocess, "Popen", lambda cmd, **kw: FakePopen(["ERROR: no network\n"], code=1))
    with pytest.raises(RuntimeError, match="pip başarısız"):
        ytdlp_update.update(out=io.StringIO())


def test_module_runs_as_script():
    # Gerçek pip çağırmadan: yalnızca modülün -m ile yüklendiğini ve sürüm okumanın çalıştığını dener.
    proc = subprocess.run([sys.executable, "-c", "import otoaltyazi.ytdlp_update as u; print(u.installed_version())"],
                          capture_output=True, text=True)
    assert proc.returncode == 0 and proc.stdout.strip()


def test_doctor_warns_when_old(monkeypatch):
    import yt_dlp.version

    monkeypatch.setattr(yt_dlp.version, "__version__", "2020.01.01")
    check = doctor._ytdlp(None, quick=True)
    assert check.status == "warn" and "yt-dlp'yi güncelle" in check.hint and check.action == "ytdlp"
    monkeypatch.setattr(yt_dlp.version, "__version__", dt.date.today().strftime("%Y.%m.%d"))
    assert doctor._ytdlp(None, quick=True).action == ""


def test_download_error_suggests_update(monkeypatch, tmp_path):
    import yt_dlp

    class Boom:
        def __init__(self, *a, **k): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def extract_info(self, *a, **k): raise yt_dlp.utils.DownloadError("ERROR: [vimeo] 123: Unable to extract info")

    monkeypatch.setattr(yt_dlp, "YoutubeDL", Boom)
    with pytest.raises(download.DownloadError, match="yt-dlp'yi güncelle"):
        download.download("https://vimeo.com/123", tmp_path)
    Boom.extract_info = lambda *a, **k: (_ for _ in ()).throw(yt_dlp.utils.DownloadError("ERROR: Private video"))
    with pytest.raises(download.DownloadError) as info:
        download.download("https://vimeo.com/123", tmp_path)
    assert "güncelle" not in str(info.value)


def test_menu_and_dialog(qtbot):
    from otoaltyazi.ui.main_window import MainWindow
    from otoaltyazi.ui.settings_dialog import YtdlpUpdateDialog

    window = MainWindow()
    qtbot.addWidget(window)
    texts = [a.text() for m in window.menuBar().actions() if m.menu() for a in m.menu().actions()]
    assert "yt-dlp'yi güncelle…" in texts
    dialog = YtdlpUpdateDialog(window.settings, window)
    qtbot.addWidget(dialog)
    assert not dialog.option_combo.isVisible()


def test_escape_does_not_hide_a_running_preparation(qtbot, monkeypatch):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QMessageBox

    from otoaltyazi import config
    from otoaltyazi.ui.settings_dialog import NllbPrepareDialog

    answers, asked = [QMessageBox.StandardButton.No, QMessageBox.StandardButton.Yes], []
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: asked.append(a[2]) or answers.pop(0))
    dialog = NllbPrepareDialog(config.Settings())
    qtbot.addWidget(dialog)
    dialog.show()
    cancelled = []
    monkeypatch.setattr(dialog.worker, "is_running", lambda: not cancelled)
    monkeypatch.setattr(dialog.worker, "cancel", lambda: cancelled.append(True))
    QTest.keyClick(dialog, Qt.Key.Key_Escape)
    assert dialog.isVisible() and not cancelled and len(asked) == 1
    dialog.close()  # çarpı da aynı yoldan
    assert not dialog.isVisible() and cancelled and len(asked) == 2
