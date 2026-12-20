"""`python -m otoaltyazi` → masaüstü uygulaması."""

from __future__ import annotations

import logging
import sys
import traceback


def main() -> int:
    from .cli import setup_logging

    # pythonw ile başlatıldığında stdout/stderr yoktur; loglar dosyaya gider.
    if sys.stderr is None:
        import io

        sys.stderr = io.StringIO()
    if sys.stdout is None:
        import io

        sys.stdout = io.StringIO()
    setup_logging(json_mode=False, filename="arayuz.log")
    log = logging.getLogger("otoaltyazi.arayuz")

    from PySide6.QtWidgets import QApplication, QMessageBox

    def excepthook(exc_type, exc, tb) -> None:
        text = "".join(traceback.format_exception(exc_type, exc, tb))
        log.error("Beklenmeyen hata:\n%s", text)
        if QApplication.instance() is not None:
            QMessageBox.critical(None, "Beklenmeyen hata", f"{exc}\n\nAyrıntılar günlük dosyasında (arayuz.log).")

    sys.excepthook = excepthook
    from .ui.main_window import run

    return run()


if __name__ == "__main__":
    sys.exit(main())
