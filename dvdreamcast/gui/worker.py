"""Run slow things off the UI thread."""
from __future__ import annotations
import logging, threading, traceback
from PySide6.QtCore import QObject, QThread, Signal
from .backend import user_error


class Task(QThread):
    """fn(task) runs in the thread; it may use task.progress(fraction, message), task.cancel and task.item.emit."""
    progressed = Signal(float, str)
    item = Signal(object)
    succeeded = Signal(object)
    failed = Signal(str, str, bool)      # message, details, was cancelled

    def __init__(self, fn, parent=None):
        super().__init__(parent)
        self.fn, self.cancel = fn, threading.Event()

    def progress(self, fraction: float, message: str = ""):
        self.progressed.emit(float(fraction), str(message))

    def run(self):
        try:
            result = self.fn(self)
        except BaseException as e:      # everything must reach the window
            cancelled = self.cancel.is_set() or type(e).__name__ == "Cancelled"
            msg = user_error(e) or "Something went wrong inside the program."
            self.failed.emit(msg, traceback.format_exc(), cancelled)
        else:
            self.succeeded.emit(result)


class LogRelay(QObject, logging.Handler):
    """Forwards the dvdreamcast logger to the window (thread safe through the signal)."""
    line = Signal(str)

    def __init__(self):
        QObject.__init__(self)
        logging.Handler.__init__(self, logging.INFO)
        self.setFormatter(logging.Formatter("%(levelname)s: %(message)s"))

    def emit(self, record):
        self.line.emit(self.format(record))
