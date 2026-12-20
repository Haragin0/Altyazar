"""Ağır işleri (indirme, transkript, çeviri, ffmpeg) ayrı bir Python sürecinde çalıştırır.

İşçi süreci `python -m otoaltyazi.cli <komut> --json-progress` olarak başlatılır ve stdout'a
satır satır JSON yazar: {"type": "progress"|"result"|"error", ...}. Kütüphane çıktıları ve
loglar stderr'e gider; bunlar log paneline aktarılır.

Satır düzeyindeki işler (alternatif çeviri, aralığı yeniden çözme) açık tutulan bir kalıcı işçiye
(`cli serve`) gönderilir: model istekler arasında bellekte kalır, ikinci istekten itibaren yükleme
beklenmez. Ağır bir iş (transkript, çeviri, dışa aktarma) başlamadan önce kalıcı işçi kapatılır
ki ekran kartı belleği o işe kalsın; kalıcı işçi boşta kalınca da kendiliğinden kapanır.
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
from pathlib import Path

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, Signal

from .. import config
from ..cli import SERVE_COMMANDS

log = logging.getLogger(__name__)


def python_executable() -> str:
    """İşçi için konsollu python.exe (pythonw'nin stdout'u güvenilir değildir)."""
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe":
        candidate = exe.with_name("python.exe")
        if candidate.exists():
            return str(candidate)
    return str(exe)


def _environment() -> QProcessEnvironment:
    env = QProcessEnvironment.systemEnvironment()
    env.insert("PYTHONIOENCODING", "utf-8")
    env.insert("PYTHONUTF8", "1")
    env.insert("PYTHONUNBUFFERED", "1")
    if config.is_installed():
        env.insert("PYTHONNOUSERSITE", "1")  # kullanıcının pip --user paketleri gömülü Python'a karışmasın
    src_dir = str(config.PROJECT_ROOT / "src")
    if (config.PROJECT_ROOT / "pyproject.toml").is_file():
        existing = env.value("PYTHONPATH", "")
        env.insert("PYTHONPATH", src_dir + (os.pathsep + existing if existing else ""))
    return env


def _kill_tree(proc: QProcess) -> None:
    """Süreci alt süreçleriyle birlikte sonlandırır."""
    pid = proc.processId()
    if os.name == "nt" and pid:
        subprocess.run(
            ["taskkill", "/T", "/F", "/PID", str(pid)],
            capture_output=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    else:
        proc.kill()


CANCEL_WAIT_MS = 2000  # iptal edilen kalıcı işçinin kapanması için en uzun bekleme


class Worker(QObject):
    """Tek bir işçi süreci. Aynı anda yalnızca bir iş çalışır."""

    progress = Signal(str, float, str)  # aşama, oran (-1: belirsiz), mesaj
    log_line = Signal(str)
    finished = Signal(bool, dict, str)  # başarılı mı, sonuç, hata mesajı

    def __init__(self, parent: QObject | None = None, keep_alive: bool = False):
        super().__init__(parent)
        self._proc: QProcess | None = None
        self._buffer = b""
        self._err_buffer = b""
        self._result: dict = {}
        self._error = ""
        self._error_detail = ""
        self._cancelled = False
        self._raw_mode = False
        # Kalıcı işçi: satır düzeyindeki işler için açık tutulan süreç (keep_alive kapalıysa kullanılmaz).
        self.keep_alive = keep_alive
        self._server: QProcess | None = None
        self._server_buffer = b""
        self._server_err_buffer = b""
        self._live = False  # kalıcı işçide süren bir istek var

    def is_running(self) -> bool:
        if self._live:
            return True
        return self._proc is not None and self._proc.state() != QProcess.ProcessState.NotRunning

    def start_cli(self, args: list[str]) -> None:
        """otoaltyazi.cli komutunu JSON ilerleme moduyla başlatır."""
        if self.keep_alive and args and args[0] in SERVE_COMMANDS:
            self._start_live(args)
            return
        self._start([python_executable(), "-m", "otoaltyazi.cli", *args, "--json-progress"], raw=False)

    def start_script(self, args: list[str]) -> None:
        """Düz metin çıktılı bir Python betiği çalıştırır (çıktı log paneline gider)."""
        self._start([python_executable(), *args], raw=True)

    def _reset(self, raw: bool) -> None:
        if self.is_running():
            raise RuntimeError("Zaten çalışan bir iş var.")
        self._buffer = self._err_buffer = b""
        self._result, self._error, self._error_detail = {}, "", ""
        self._cancelled = False
        self._raw_mode = raw

    def _start(self, cmd: list[str], raw: bool) -> None:
        self._reset(raw)
        self.shutdown_server()  # ekran kartı belleği bu işe kalsın
        proc = QProcess(self)
        proc.setProcessEnvironment(_environment())
        proc.setWorkingDirectory(str(config.APP_ROOT))
        proc.readyReadStandardOutput.connect(self._read_stdout)
        proc.readyReadStandardError.connect(self._read_stderr)
        proc.finished.connect(self._on_finished)
        proc.errorOccurred.connect(self._on_error)
        self._proc = proc
        log.info("İşçi başlatılıyor: %s", subprocess.list2cmdline(cmd))
        proc.start(cmd[0], cmd[1:])

    def cancel(self) -> None:
        """Süreci ve alt süreçlerini (ffmpeg, yerel dil modeli sunucusu vb.) sonlandırır."""
        if not self.is_running():
            return
        self._cancelled = True
        if self._live:
            assert self._server is not None
            _kill_tree(self._server)  # model yeniden yüklenir; iptal sonrası temiz başlangıç
            return
        assert self._proc is not None
        _kill_tree(self._proc)

    def stop(self, wait_ms: int = 3000) -> None:
        """Uygulama kapanırken: süren işi öldürüp bitmesini bekler; sonucu bildirmez."""
        self.blockSignals(True)
        proc = self._server if self._live else self._proc
        self.cancel()
        if proc is not None:
            proc.waitForFinished(wait_ms)

    # --- Kalıcı işçi ---

    def server_running(self) -> bool:
        return self._server is not None and self._server.state() != QProcess.ProcessState.NotRunning

    def _start_live(self, args: list[str]) -> None:
        self._reset(raw=False)
        if not self.server_running():
            self._start_server()
        assert self._server is not None
        self._live = True
        log.info("Kalıcı işçiye istek: %s", subprocess.list2cmdline(args))
        self._server.write((json.dumps({"args": args}, ensure_ascii=False) + "\n").encode("utf-8"))

    def _start_server(self) -> None:
        server = QProcess(self)
        server.setProcessEnvironment(_environment())
        server.setWorkingDirectory(str(config.APP_ROOT))
        server.readyReadStandardOutput.connect(self._read_server_stdout)
        server.readyReadStandardError.connect(self._read_server_stderr)
        server.finished.connect(self._on_server_finished)
        server.errorOccurred.connect(self._on_server_error)
        self._server = server
        self._server_buffer = self._server_err_buffer = b""
        cmd = [python_executable(), "-m", "otoaltyazi.cli", "serve"]
        log.info("Kalıcı işçi başlatılıyor: %s", subprocess.list2cmdline(cmd))
        server.start(cmd[0], cmd[1:])

    def shutdown_server(self, wait_ms: int = 5000) -> None:
        """Kalıcı işçiyi kapatır (modeller bellekten çıkar). Süren istek yoksa çağrılmalı."""
        server, self._server = self._server, None
        if server is None:
            return
        if self._live:  # süren isteği iptal edilmiş say
            self._live = False
            self._error = "İptal edildi."
            self._cancelled = True
            self.finished.emit(False, {}, self._error)
        server.blockSignals(True)
        if server.state() != QProcess.ProcessState.NotRunning:
            server.closeWriteChannel()  # stdin kapanınca işçi modeli bırakıp çıkar
            if not server.waitForFinished(wait_ms):
                _kill_tree(server)
                server.waitForFinished(2000)
        server.deleteLater()
        log.info("Kalıcı işçi kapatıldı.")

    def _read_server_stdout(self) -> None:
        server = self._server
        if server is None:
            return
        self._server_buffer += bytes(server.readAllStandardOutput())
        *lines, self._server_buffer = self._server_buffer.split(b"\n")
        for raw in lines:
            self._handle_server_line(raw.decode("utf-8", errors="replace").strip())

    def _handle_server_line(self, line: str) -> None:
        if not line:
            return
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            self.log_line.emit(line)
            return
        if msg.get("type") != "done":
            if self._live:
                self._handle_line(line)
            return
        if not self._live:
            return
        if self._cancelled:  # iptal, sonuç süreç kapanmadan gelse de geçerli
            self._reap_server()
            self._drop_server("")
            return
        self._live = False
        ok = bool(msg.get("ok")) and not self._error
        if not ok and not self._error:
            self._error = "İşlem başarısız oldu. Ayrıntılar log panelinde."
        self._emit_finished(ok)

    def _read_server_stderr(self) -> None:
        server = self._server
        if server is None:
            return
        self._server_err_buffer += bytes(server.readAllStandardError())
        *lines, self._server_err_buffer = self._server_err_buffer.replace(b"\r", b"\n").split(b"\n")
        for raw in lines:
            text = raw.decode("utf-8", errors="replace").rstrip()
            if text:
                self.log_line.emit(text)

    def _on_server_error(self, error: QProcess.ProcessError) -> None:
        if error == QProcess.ProcessError.FailedToStart:
            self._drop_server("İşçi süreci başlatılamadı (Python bulunamadı).")

    def _on_server_finished(self, exit_code: int, _status) -> None:
        self._read_server_stdout()
        self._read_server_stderr()
        self._drop_server(f"Kalıcı işçi beklenmedik şekilde kapandı (çıkış kodu {exit_code}). "
                          "Ayrıntılar log panelinde.")

    def _reap_server(self) -> None:
        """İptalde öldürülen ama henüz kapanmamış işçiyi bekler; yeni istek ona yazılmasın."""
        server = self._server
        if server is None:
            return
        server.blockSignals(True)
        if server.state() != QProcess.ProcessState.NotRunning and not server.waitForFinished(CANCEL_WAIT_MS):
            _kill_tree(server)
            server.waitForFinished(CANCEL_WAIT_MS)

    def _drop_server(self, error: str) -> None:
        """Kalıcı işçi kapandı (boşta kaldı, çöktü ya da iptal edildi)."""
        server, self._server = self._server, None
        if server is not None:
            server.deleteLater()
        if not self._live:
            return  # boşta kapanması olağandır
        self._live = False
        if self._cancelled:
            self._error = "İptal edildi."
        elif not self._error:
            self._error = error
        self._emit_finished(False)

    # --- Çıktı okuma ---

    def _read_stdout(self) -> None:
        assert self._proc is not None
        self._buffer += bytes(self._proc.readAllStandardOutput())
        *lines, self._buffer = self._buffer.split(b"\n")
        for raw in lines:
            self._handle_line(raw.decode("utf-8", errors="replace").strip())

    def _handle_line(self, line: str) -> None:
        if not line:
            return
        if self._raw_mode:
            self.log_line.emit(line)
            return
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            self.log_line.emit(line)
            return
        kind = msg.get("type")
        if kind == "progress":
            self.progress.emit(str(msg.get("stage", "")), float(msg.get("value", -1)), str(msg.get("message", "")))
        elif kind == "result":
            self._result = msg.get("data") or {}
        elif kind == "error":
            self._error = str(msg.get("message", "Bilinmeyen hata"))
            self._error_detail = str(msg.get("detail", ""))

    def _read_stderr(self) -> None:
        assert self._proc is not None
        self._err_buffer += bytes(self._proc.readAllStandardError())
        # İlerleme çubukları \r ile aynı satırı günceller; her ikisini de satır sonu say.
        parts = self._err_buffer.replace(b"\r", b"\n").split(b"\n")
        *lines, self._err_buffer = parts
        for raw in lines:
            text = raw.decode("utf-8", errors="replace").rstrip()
            if text:
                self.log_line.emit(text)

    def _on_error(self, error: QProcess.ProcessError) -> None:
        if error == QProcess.ProcessError.FailedToStart:
            self._error = "İşçi süreci başlatılamadı (Python bulunamadı)."
            self._finish(False)

    def _on_finished(self, exit_code: int, _status) -> None:
        self._read_stdout()
        if self._buffer.strip():
            self._handle_line(self._buffer.decode("utf-8", errors="replace").strip())
            self._buffer = b""
        if self._err_buffer.strip():
            self.log_line.emit(self._err_buffer.decode("utf-8", errors="replace").rstrip())
            self._err_buffer = b""
        if self._cancelled:
            self._error = "İptal edildi."
            self._finish(False)
        elif exit_code == 0 and not self._error:
            self._finish(True)
        else:
            if not self._error:
                self._error = f"İşlem başarısız oldu (çıkış kodu {exit_code}). Ayrıntılar log panelinde."
            self._finish(False)

    def _finish(self, ok: bool) -> None:
        proc, self._proc = self._proc, None
        if proc is not None:
            proc.deleteLater()
        self._emit_finished(ok)

    def _emit_finished(self, ok: bool) -> None:
        if self._error_detail:
            self.log_line.emit(self._error_detail)
        self.finished.emit(ok, self._result, "" if ok else self._error)

    @property
    def cancelled(self) -> bool:
        return self._cancelled
