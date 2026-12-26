"""Start the desktop window."""
from __future__ import annotations
import logging, sys
from logging.handlers import RotatingFileHandler
from PySide6.QtWidgets import QApplication
from dvdreamcast.settings import config_dir
from . import theme
from .window import MainWindow


def log_to_file() -> None:
    """A windowed program has no console: keep a log file, including unexpected errors."""
    log = logging.getLogger("dvdreamcast")
    try:
        config_dir().mkdir(parents=True, exist_ok=True)
        h = RotatingFileHandler(config_dir() / "dvdreamcast.log", maxBytes=1_000_000, backupCount=2,
                                encoding="utf-8", delay=True)
    except OSError:
        return
    h.setLevel(logging.INFO)
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    log.addHandler(h)
    previous = sys.excepthook

    def hook(kind, value, tb):
        log.critical("unexpected error", exc_info=(kind, value, tb))
        previous(kind, value, tb)
    sys.excepthook = hook


def main(argv=None) -> int:
    logging.getLogger("dvdreamcast").setLevel(logging.INFO)
    app = QApplication.instance() or QApplication(argv or sys.argv[:1])
    app.setApplicationName("DVDreamcast")
    log_to_file()
    theme.apply(app)
    win = MainWindow()

    def retheme(*_):
        theme.apply(app)
    try:
        app.styleHints().colorSchemeChanged.connect(retheme)
    except AttributeError:
        pass
    win.show()
    win.offer_resume()
    return app.exec()
