"""Light and dark colours with one accent, following the system; all sizes derive from the user's font."""
from __future__ import annotations
import os
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFontMetrics, QPainter, QPalette, QPen
from PySide6.QtWidgets import QProxyStyle, QStyle

LIGHT = dict(bg="#f6f6f8", panel="#ffffff", rail="#ececf0", text="#1c1d21", muted="#53565e", line="#c4c6ce",
             accent="#a8420a", on_accent="#ffffff", soft="#fbeee5", fill="#f2bd96", good="#17692c", warn="#7a5200", bad="#a51d1d")
DARK = dict(bg="#18191c", panel="#222328", rail="#1f2024", text="#ececef", muted="#b4b7c0", line="#4a4d56",
            accent="#ffa45c", on_accent="#1d1005", soft="#3a2b20", fill="#8c4f22", good="#6fd189", warn="#e9bd5a", bad="#ff9089")
colors = dict(LIGHT)


def system_dark(app) -> bool:
    forced = os.environ.get("DVDC_THEME")
    if forced:
        return forced == "dark"
    try:
        return app.styleHints().colorScheme() == Qt.ColorScheme.Dark
    except AttributeError:          # Qt < 6.5
        return app.palette().color(QPalette.ColorRole.Window).lightness() < 128


class Marks(QProxyStyle):
    """Check boxes and radio buttons with an outline that is visible in both themes (Fusion's nearly vanishes)."""

    def drawPrimitive(self, element, opt, painter, widget=None):
        E, S = QStyle.PrimitiveElement, QStyle.StateFlag
        if element not in (E.PE_IndicatorCheckBox, E.PE_IndicatorRadioButton):
            return super().drawPrimitive(element, opt, painter, widget)
        on, enabled = bool(opt.state & S.State_On), bool(opt.state & S.State_Enabled)
        r = QRectF(opt.rect).adjusted(1, 1, -1, -1)
        accent = QColor(colors["accent" if enabled else "line"])
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(accent if on else QColor(colors["muted" if enabled else "line"]),
                            2.5 if opt.state & S.State_HasFocus else 1.5))
        painter.setBrush(QColor(colors["panel"]))
        if element == E.PE_IndicatorRadioButton:
            painter.drawEllipse(r)
            if on:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(accent)
                painter.drawEllipse(r.center(), r.width() / 4, r.height() / 4)
        else:
            if on:
                painter.setBrush(accent)
            painter.drawRoundedRect(r, 2, 2)
            if on:
                painter.setPen(QPen(QColor(colors["on_accent"]), 2))
                x, y, w, h = r.x(), r.y(), r.width(), r.height()
                painter.drawPolyline([QPointF(x + w * a, y + h * b) for a, b in ((.2, .52), (.42, .74), (.8, .28))])
        painter.restore()


def apply(app, dark: bool | None = None) -> None:
    c = DARK if (system_dark(app) if dark is None else dark) else LIGHT
    colors.update(c)
    app.setStyle(Marks("Fusion"))
    pal = QPalette()
    R, G = QPalette.ColorRole, QPalette.ColorGroup
    for role, key in ((R.Window, "bg"), (R.WindowText, "text"), (R.Base, "panel"), (R.AlternateBase, "rail"),
                      (R.Text, "text"), (R.Button, "panel"), (R.ButtonText, "text"), (R.ToolTipBase, "panel"),
                      (R.ToolTipText, "text"), (R.Highlight, "accent"), (R.HighlightedText, "on_accent"),
                      (R.Link, "accent"), (R.PlaceholderText, "muted")):
        pal.setColor(role, QColor(c[key]))
    for role in (R.WindowText, R.Text, R.ButtonText):
        pal.setColor(G.Disabled, role, QColor(c["line"]))
    app.setPalette(pal)
    u = max(4, QFontMetrics(app.font()).height() // 3)          # spacing unit
    app.setStyleSheet("""
QPushButton {{ padding:{u}px {u3}px; border:1px solid {line}; border-radius:{u}px; background:{panel}; }}
QPushButton:hover {{ border-color:{accent}; }}
QPushButton:focus {{ border:2px solid {accent}; padding:{um}px {um3}px; }}
QPushButton:disabled {{ color:{muted}; border-style:dashed; }}
QPushButton#primary {{ background:{accent}; color:{on_accent}; border:2px solid {accent}; font-weight:600;
  padding:{um}px {um3}px; }}
QPushButton#primary:focus {{ border-color:{text}; }}
QPushButton#primary:disabled {{ background:{rail}; color:{muted}; border-color:{line}; }}
QWidget#rail {{ background:{rail}; }}
QPushButton#step {{ text-align:left; border:0; border-left:{half}px solid transparent; border-radius:0;
  background:transparent; padding:{u2}px {u2}px; }}
QPushButton#step:checked {{ border-left-color:{accent}; background:{panel}; font-weight:600; }}
QPushButton#step:disabled {{ color:{muted}; }}
QPushButton#step:focus {{ border:2px solid {accent}; padding:{um2}px {um2}px; }}
QFrame#card, QFrame#drop, QFrame#banner {{ background:{panel}; border:1px solid {line}; border-radius:{u2}px; }}
QFrame#card[selected="true"] {{ border:2px solid {accent}; background:{soft}; }}
QFrame#drop {{ border:2px dashed {line}; }}
QFrame#drop[over="true"] {{ border-color:{accent}; background:{soft}; }}
QFrame#banner {{ border-left:{half}px solid {accent}; }}
QLabel#h1 {{ font-size:{h1}pt; font-weight:600; }}
QLabel#h2 {{ font-size:{h2}pt; font-weight:600; }}
QLabel#muted {{ color:{muted}; }}
QLabel#good {{ color:{good}; font-weight:600; }}
QLabel#warn {{ color:{warn}; font-weight:600; }}
QLabel#bad {{ color:{bad}; font-weight:600; }}
QProgressBar {{ border:1px solid {line}; border-radius:{u}px; background:{panel}; text-align:center;
  min-height:{u4}px; color:{text}; }}
QProgressBar::chunk {{ background:{fill}; }}
QScrollArea {{ border:0; }}
""".format(u=u, um=u - 1, u2=u * 2, um2=u * 2 - 2, u3=u * 3, um3=u * 3 - 1, u4=u * 4, half=max(3, u // 2 + 1),
           h1=round(app.font().pointSizeF() * 1.6, 1), h2=round(app.font().pointSizeF() * 1.15, 1), **c))
