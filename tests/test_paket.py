"""Kurulum paketi: paketleme betiği, kurulu çalışma yolları ve hazırlık pencereleri."""

from __future__ import annotations

import importlib.util
import sys
import tomllib
from pathlib import Path

import pytest

from otoaltyazi import config, gpu, media

ROOT = Path(__file__).resolve().parents[1]


def _load_packager():
    spec = importlib.util.spec_from_file_location("paket_olustur", ROOT / "scripts" / "paket_olustur.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_python_copy_skips_tests_tk_and_caches():
    pk = _load_packager()
    for rel in ("Lib/test/test_os.py", "Lib/tkinter/__init__.py", "Lib/site-packages/pip/__init__.py",
                "Lib/__pycache__/os.cpython-312.pyc", "DLLs/tcl86t.dll", "Scripts/pip.exe", "python.pdb",
                "Doc/python.chm", "tcl/tk8.6/tk.tcl", "Lib/idlelib/idle.py"):
        assert pk.skip_python_path(rel), rel
    for rel in ("python.exe", "pythonw.exe", "python312.dll", "Lib/os.py", "Lib/venv/__init__.py",
                "Lib/ensurepip/__init__.py", "DLLs/_ssl.pyd", "Lib/testing_name.py", "Lib/tomllib/_parser.py"):
        assert not pk.skip_python_path(rel), rel


def test_prune_pyside_keeps_runtime_and_turkish(tmp_path):
    pk = _load_packager()
    pyside = tmp_path / "PySide6"
    for rel in ("Qt6Core.dll", "QtWidgets.pyd", "designer.exe", "include/x.h", "qml/QtQuick/a.qml",
                "translations/qtbase_tr.qm", "translations/qtbase_de.qm", "plugins/platforms/qwindows.dll"):
        (pyside / rel).parent.mkdir(parents=True, exist_ok=True)
        (pyside / rel).write_bytes(b"x" * 10)
    removed = pk.prune_pyside(tmp_path)
    assert removed == 40
    left = sorted(p.relative_to(pyside).as_posix() for p in pyside.rglob("*") if p.is_file())
    assert left == ["Qt6Core.dll", "QtWidgets.pyd", "plugins/platforms/qwindows.dll", "translations/qtbase_tr.qm"]


def test_package_files_exist_and_launch_without_user_site():
    pk = _load_packager()
    for name in pk.BUNDLED_SCRIPTS:
        assert (ROOT / "scripts" / name).is_file()
    assert "pythonw.exe\" -s -m otoaltyazi" in pk.launcher_text()
    pk.launcher_text().encode("ascii")  # .bat dosyası ASCII yazılır
    iss = (ROOT / "paket" / "kurulum.iss").read_bytes()
    assert iss.startswith(b"\xef\xbb\xbf"), "Inno Setup Türkçe karakterler için BOM'lu UTF-8 bekler"
    text = iss.decode("utf-8-sig")
    assert text.count('Parameters: "-s -m otoaltyazi"') == 3
    assert "PrivilegesRequired=lowest" in text
    assert (ROOT / "src" / "otoaltyazi" / "ui" / "simge.ico").is_file()


def test_gpu_extra_matches_runtime_list():
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert tuple(data["project"]["optional-dependencies"]["gpu"]) == gpu.GPU_PACKAGES
    deps = data["project"]["dependencies"]
    assert not any(d.split(">")[0] == "PySide6" for d in deps), "üst paket WebEngine'i de kurar"


def test_app_root_when_installed(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "_RUNNING_FROM_SOURCE", False)
    monkeypatch.setattr(sys, "prefix", str(tmp_path / "python"))
    assert config._app_root() == tmp_path.resolve()
    monkeypatch.setattr(config, "APP_ROOT", tmp_path)
    assert not config.is_installed()
    (tmp_path / "scripts").mkdir()
    assert config.is_installed()
    assert config.script_path("llm_hazirla.py") == tmp_path / "scripts" / "llm_hazirla.py"
    cmd = config.script_command("llm_hazirla.py")
    assert cmd.startswith('"') and "python.exe" in cmd and cmd.endswith('llm_hazirla.py"')


def test_source_checkout_paths():
    assert config.APP_ROOT == config.PROJECT_ROOT
    assert not config.is_installed()
    assert config.script_command("nllb_donustur.py") == ".venv\\Scripts\\python scripts\\nllb_donustur.py"


def test_bundled_ffmpeg_preferred(monkeypatch, tmp_path):
    folder = tmp_path / "ffmpeg"
    folder.mkdir()
    (folder / "ffmpeg.exe").write_bytes(b"")
    monkeypatch.setattr(config, "APP_ROOT", tmp_path)
    if not sys.platform.startswith("win"):
        pytest.skip("Windows'a özgü .exe adları")
    found = media.find_ffmpeg()
    assert found == media.FFmpegPaths(str(folder / "ffmpeg.exe"))  # ffprobe artık gerekmez


def test_prepare_dialogs(qtbot, tmp_path, monkeypatch):
    monkeypatch.setenv("OTOALTYAZI_HOME", str(tmp_path))
    from otoaltyazi.translate.llm import DEFAULT_MODEL
    from otoaltyazi.ui.settings_dialog import GpuPrepareDialog, LlmPrepareDialog, NllbPrepareDialog

    settings = config.Settings()
    llm = LlmPrepareDialog(settings)
    qtbot.addWidget(llm)
    assert llm.option_combo.currentData() == DEFAULT_MODEL
    assert llm.script_args()[:2] == ["--model", DEFAULT_MODEL]
    gpu_dialog = GpuPrepareDialog(settings)
    qtbot.addWidget(gpu_dialog)
    assert gpu_dialog.option_combo.count() == 0 and gpu_dialog.script_args() == []
    nllb = NllbPrepareDialog(settings)
    qtbot.addWidget(nllb)
    assert nllb.script_args()[:2] == ["--model", "1.3B"]
    for dialog in (llm, gpu_dialog, nllb):
        assert config.script_path(dialog.script_name).is_file()


def test_doctor_panel_offers_gpu_install(qtbot):
    from otoaltyazi.ui.settings_dialog import DoctorPanel

    panel = DoctorPanel(autostart=False)
    qtbot.addWidget(panel)
    ok = {"name": "ffmpeg", "status": "ok", "detail": "var"}
    panel._on_finished(True, {"checks": [ok]}, "")
    assert not panel.gpu_btn.isVisibleTo(panel)
    gpu_fail = {"name": "GPU (CUDA)", "status": "fail", "detail": "eksik", "hint": "", "action": "gpu"}
    panel._on_finished(True, {"checks": [ok, gpu_fail]}, "")
    assert panel.gpu_btn.isVisibleTo(panel)
