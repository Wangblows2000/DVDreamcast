"""Small widgets shared by the pages."""
from __future__ import annotations
import re
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QCheckBox, QFrame, QHBoxLayout, QLabel, QRadioButton, QScrollArea, QVBoxLayout,
                               QWidget)


def breakable(text: str) -> str:
    """Let very long words (file names) wrap: add zero-width break points."""
    return re.sub(r"(\S{24})(?=\S)", "\\1\u200b", text)


def label(text="", name="", wrap=True) -> QLabel:
    w = QLabel(breakable(text))
    w.setTextFormat(Qt.TextFormat.PlainText)        # disc texts must never be read as markup
    w.setWordWrap(wrap)
    w.setMinimumWidth(1)
    if name:
        w.setObjectName(name)
    return w


def set_name(widget, name: str):
    widget.setAccessibleName(name)
    return widget


class ClickLabel(QLabel):
    clicked = Signal()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and self.rect().contains(e.position().toPoint()):
            self.clicked.emit()


class Check(QWidget):
    """A check box whose text wraps (QCheckBox cannot)."""
    toggled = Signal(bool)

    def __init__(self, text: str, checked=True, accessible="", bold=False):
        super().__init__()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.box = set_name(QCheckBox(), accessible or text)
        lab = ClickLabel(breakable(text))
        lab.setTextFormat(Qt.TextFormat.PlainText)
        lab.setWordWrap(True)
        lab.setMinimumWidth(1)
        if bold:
            lab.setObjectName("h2")
        lab.clicked.connect(self.box.click)
        self.box.setChecked(checked)
        self.box.toggled.connect(self.toggled)
        lay.addWidget(self.box, 0, Qt.AlignmentFlag.AlignTop)
        lay.addWidget(lab, 1)

    def isChecked(self):
        return self.box.isChecked()

    def setChecked(self, v):
        self.box.setChecked(v)


class Card(QFrame):
    def __init__(self, name="card"):
        super().__init__()
        self.setObjectName(name)
        self.box = QVBoxLayout(self)

    def add(self, *widgets):
        for w in widgets:
            self.box.addWidget(w)
        return self


class Choice(Card):
    """An explained option: radio button plus description; clicking anywhere selects it."""

    def __init__(self, key: str, title: str, text: str):
        super().__init__()
        self.key = key
        self.radio = set_name(QRadioButton(title), title)
        self.radio.setAccessibleDescription(text)
        self.radio.setAutoExclusive(False)          # the group does it (each card is its own parent)
        self.badge = label("Recommended", "good")
        self.info, self.warning = label(), label("", "warn")
        self.add(self.radio, self.badge, label(text, "muted"), self.info, self.warning)
        for w in (self.badge, self.info, self.warning):
            w.hide()
        self.box.addStretch(1)
        self.radio.toggled.connect(self._mark)

    def advise(self, recommended: bool, info: str, warning: str):
        for w, text in ((self.badge, "Recommended" if recommended else ""), (self.info, info), (self.warning, warning)):
            w.setText(text)
            w.setVisible(bool(text))
        self.radio.setAccessibleDescription(" ".join(filter(None, (
            "Recommended." if recommended else "", info, warning))))

    def _mark(self, on):
        self.setProperty("selected", on)
        self.style().unpolish(self)
        self.style().polish(self)

    def mousePressEvent(self, _):
        self.radio.click()
        self.radio.setFocus()


def scroll(widget: QWidget) -> QScrollArea:
    s = QScrollArea()
    s.setWidgetResizable(True)
    s.setWidget(widget)
    s.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    s.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    return s


def clear(layout):
    while layout.count():
        item = layout.takeAt(0)
        if item.widget():
            item.widget().hide()
            item.widget().deleteLater()
        elif item.layout():
            clear(item.layout())
