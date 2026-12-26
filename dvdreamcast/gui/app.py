"""Start the desktop window."""
from __future__ import annotations
import logging, sys
from PySide6.QtWidgets import QApplication
from . import theme
from .window import MainWindow


def main(argv=None) -> int:
    logging.getLogger("dvdreamcast").setLevel(logging.INFO)
    app = QApplication.instance() or QApplication(argv or sys.argv[:1])
    app.setApplicationName("DVDreamcast")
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
