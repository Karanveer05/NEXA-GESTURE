"""
ui_kit.py — the building blocks shared by the Gesture Hub (ui_gesture.py) and the Admin
dashboard (ui_admin.py), in the look of the NEXA chat window (colours from ui_chat.P).

RENDERING RULE (learned the hard way): never put a QGraphicsEffect (drop shadow, blur …)
on any widget inside these translucent windows. Windows repaints them badly (stale header,
cut-off cards after a page switch). Cards are separated by a border, and the window's soft
shadow is painted by hand in CardWindow.paintEvent().
"""
from __future__ import annotations

from PyQt6.QtCore import QPoint, QRectF, QSize, Qt
from PyQt6.QtGui import QColor, QPainter
from PyQt6.QtWidgets import (
    QAbstractButton, QAbstractItemView, QApplication, QFrame, QHBoxLayout, QHeaderView, QLabel,
    QLineEdit, QPushButton, QSizeGrip, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from ui_chat import P, _apply_app_icon, _font, _icon_btn, _pill, _Sheet

__all__ = ["P", "_font", "_icon_btn", "_pill", "_Sheet", "Switch", "surface", "label", "combo_css",
           "line_edit", "tab_button", "style_table", "fill_table", "CardWindow", "ask", "notice"]


# ── small widgets / styles ───────────────────────────────────────────────────

class Switch(QAbstractButton):
    """A rounded on/off switch in the palette of the chat window."""

    def __init__(self, checked: bool = False):
        super().__init__()
        self.setCheckable(True)
        self.setChecked(checked)
        self.setFixedSize(QSize(46, 26))
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(P.INK if self.isChecked() else P.LINE))
        p.drawRoundedRect(QRectF(0, 0, self.width(), self.height()), 13, 13)
        d = self.height() - 6
        x = self.width() - d - 3 if self.isChecked() else 3
        p.setBrush(QColor(P.ON_INK if self.isChecked() else "#ffffff"))
        p.drawEllipse(QRectF(x, 3, d, d))


def surface() -> QFrame:
    """A white rounded card (border, no shadow effect — see the rendering rule above)."""
    f = QFrame()
    f.setObjectName("surf")
    f.setStyleSheet(f"QFrame#surf{{background:{P.SURFACE};border:1px solid {P.LINE};border-radius:24px;}}")
    return f


def label(text: str, size: int = 10, bold: bool = False, color: str | None = None,
          wrap: bool = False) -> QLabel:
    lab = QLabel(text)
    lab.setFont(_font(size, bold))
    lab.setWordWrap(wrap)
    lab.setStyleSheet(f"color:{color or P.INK};background:transparent;")
    return lab


def combo_css() -> str:
    return (f"QComboBox{{background:{P.SOFT};color:{P.INK};border:1px solid {P.LINE};"
            f"border-radius:14px;padding:6px 12px;}}"
            f"QComboBox::drop-down{{border:none;width:22px;}}"
            f"QComboBox QAbstractItemView{{background:{P.SURFACE};color:{P.INK};border:1px solid {P.LINE};"
            f"selection-background-color:{P.SOFT};selection-color:{P.INK};outline:0;}}")


def line_edit(placeholder: str = "", password: bool = False, height: int = 40) -> QLineEdit:
    e = QLineEdit()
    e.setPlaceholderText(placeholder)
    e.setFont(_font(10))
    e.setFixedHeight(height)
    if password:
        e.setEchoMode(QLineEdit.EchoMode.Password)
    e.setStyleSheet(f"QLineEdit{{background:{P.SOFT};color:{P.INK};border:1px solid {P.LINE};"
                    f"border-radius:{height // 2}px;padding:0 16px;}}"
                    f"QLineEdit:focus{{border:1px solid {P.BLUE};background:{P.SURFACE};}}")
    return e


def tab_button(text: str) -> QPushButton:
    b = QPushButton(text)
    b.setCheckable(True)
    b.setAutoExclusive(True)
    b.setFixedHeight(38)
    b.setFont(_font(10, True))
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    b.setStyleSheet(f"QPushButton{{background:{P.SURFACE};color:{P.INK2};border:1px solid {P.LINE};"
                    f"border-radius:19px;padding:0 18px;}}"
                    f"QPushButton:hover{{background:{P.SOFT};}}"
                    f"QPushButton:checked{{background:{P.INK};color:{P.ON_INK};border:1px solid {P.INK};}}")
    return b


def style_table(t: QTableWidget) -> None:
    t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    t.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    t.setShowGrid(False)
    t.setAlternatingRowColors(False)
    t.verticalHeader().setVisible(False)
    t.verticalHeader().setDefaultSectionSize(40)
    t.horizontalHeader().setStretchLastSection(True)
    t.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
    t.horizontalHeader().setHighlightSections(False)
    t.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
    t.setFont(_font(9))
    t.setFrameShape(QFrame.Shape.NoFrame)
    t.setStyleSheet(
        f"QTableWidget{{background:{P.SURFACE};color:{P.INK};border:none;outline:0;}}"
        f"QTableWidget::item{{padding:0 10px;border-bottom:1px solid {P.LINE};}}"
        f"QTableWidget::item:selected{{background:{P.SOFT};color:{P.INK};}}"
        f"QHeaderView{{background:{P.SURFACE};}}"
        f"QHeaderView::section{{background:{P.SURFACE};color:{P.DIM};border:none;"
        f"border-bottom:1px solid {P.LINE};padding:6px 10px;font-weight:bold;}}"
        f"QScrollBar:vertical{{width:6px;background:transparent;}}"
        f"QScrollBar::handle:vertical{{background:{P.LINE};border-radius:3px;}}"
        f"QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical{{height:0;}}"
        f"QScrollBar:horizontal{{height:6px;background:transparent;}}"
        f"QScrollBar::handle:horizontal{{background:{P.LINE};border-radius:3px;}}"
        f"QScrollBar::add-line:horizontal,QScrollBar::sub-line:horizontal{{width:0;}}")


def fill_table(t: QTableWidget, headers: list[str], rows: list[list], tags: list[str | None] | None = None,
               widths: list[int] | None = None) -> None:
    """Replace the table contents. `tags[i]` may be 'ok' / 'bad' to colour that row's last cell."""
    t.clearContents()
    t.setColumnCount(len(headers))
    t.setHorizontalHeaderLabels(headers)
    t.setRowCount(len(rows))
    for r, row in enumerate(rows):
        for c, val in enumerate(row):
            item = QTableWidgetItem("" if val is None else str(val))
            if tags and tags[r] and c == len(row) - 1:
                item.setForeground(QColor(P.GREEN if tags[r] == "ok" else P.RED))
            t.setItem(r, c, item)
    if widths:
        for c, w in enumerate(widths):
            t.setColumnWidth(c, w)


# ── the window shell ─────────────────────────────────────────────────────────

class CardWindow(QWidget):
    """
    A frameless, translucent window with one big gradient card (the NEXA chat-window look),
    a hand-painted soft shadow, drag-to-move, a resize grip and a sheet overlay slot.
    Subclasses add their content to `self.root` (a QVBoxLayout inside the card).
    """

    def __init__(self, title: str, min_size=(900, 600), size=(1000, 690)):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.Window)
        self.built_dark = P.DARK
        self._drag_from: QPoint | None = None
        self._sheet: QWidget | None = None
        self._placed = False

        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setWindowTitle(title)
        _apply_app_icon(self)
        self.setMinimumSize(*min_size)
        self.resize(*size)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 12, 16, 20)
        self.card = QFrame()
        self.card.setObjectName("card")
        self.card.setStyleSheet(
            f"QFrame#card{{background:qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 {P.BG1},stop:1 {P.BG2});"
            f"border-radius:30px;border:1px solid {P.RING};}}")
        outer.addWidget(self.card)

        self.root = QVBoxLayout(self.card)
        self.root.setContentsMargins(26, 20, 26, 22)
        self.root.setSpacing(14)

        self._grip = QSizeGrip(self)
        self._grip.setFixedSize(20, 20)
        self._grip.setStyleSheet("background:transparent;")
        self._grip.setCursor(Qt.CursorShape.SizeFDiagCursor)

    # header: badge + title/subtitle on the left, anything you pass on the right
    def make_header(self, badge: str, title: str, subtitle: str, *right: QWidget):
        row = QHBoxLayout()
        row.setSpacing(10)
        b = QLabel(badge)
        b.setFixedSize(46, 46)
        b.setAlignment(Qt.AlignmentFlag.AlignCenter)
        b.setFont(_font(18))
        b.setStyleSheet(f"background:{P.INK};color:{P.ON_INK};border-radius:23px;")
        titles = QVBoxLayout()
        titles.setSpacing(0)
        titles.addWidget(label(title, 15, True))
        self.subtitle = label(subtitle, 9, color=P.DIM)
        titles.addWidget(self.subtitle)
        row.addWidget(b)
        row.addLayout(titles)
        row.addStretch(1)
        for w in right:
            row.addWidget(w)
        return row

    def make_chip(self) -> QLabel:
        chip = QLabel("")
        chip.setFont(_font(9, True))
        chip.setFixedHeight(32)
        return chip

    def set_chip(self, chip: QLabel, text: str, color: str) -> None:
        chip.setText(f"  {text}  ")
        chip.setStyleSheet(f"background:{P.SURFACE};color:{color};border:1px solid {P.LINE};border-radius:16px;")

    # sheets (modal-ish overlay cards)
    def show_sheet(self, sheet: _Sheet) -> None:
        self.close_sheet()
        self._sheet = sheet
        sheet.show()
        sheet.recentre()
        sheet.raise_()

    def close_sheet(self) -> None:
        if self._sheet is not None:
            self._sheet.hide()
            self._sheet.deleteLater()
            self._sheet = None

    # window behaviour
    def show_window(self) -> None:
        if not self._placed:
            scr = QApplication.primaryScreen().availableGeometry()
            self.move(scr.center().x() - self.width() // 2, scr.center().y() - self.height() // 2)
            self._placed = True
        self.show()
        self.raise_()
        self.activateWindow()

    def paintEvent(self, _e):
        """A soft drop shadow behind the card, drawn as stacked translucent rounded rects."""
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        r = self.card.geometry()
        layers = 11
        for i in range(layers):
            fade = (1 - i / layers) ** 2
            p.setBrush(QColor(50, 60, 130, int(9 * fade) + 1))
            g = layers - i
            p.drawRoundedRect(r.adjusted(-g, -g + 6, g, g + 6), 30 + g, 30 + g)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._grip.move(self.width() - 26, self.height() - 26)
        if self._sheet is not None:
            self._sheet.recentre()

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self._drag_from = e.globalPosition().toPoint() - self.pos()

    def mouseMoveEvent(self, e):
        if self._drag_from is not None and e.buttons() & Qt.MouseButton.LeftButton:
            self.move(e.globalPosition().toPoint() - self._drag_from)

    def mouseReleaseEvent(self, _e):
        self._drag_from = None


# ── themed confirmation / notice sheets (instead of grey system message boxes) ─

def ask(win: CardWindow, title: str, text: str, ok_text: str, on_yes, danger: bool = False) -> None:
    """Show a Cancel / <ok_text> sheet over the window; call on_yes() if confirmed."""
    sheet = _Sheet(win.card, title, text, width=460)
    row = QHBoxLayout()
    row.setSpacing(10)
    no, yes = _pill("Cancel"), _pill(ok_text, dark=True)
    if danger:
        yes.setStyleSheet(f"QPushButton{{background:{P.RED};color:#ffffff;border:none;border-radius:20px;}}"
                          f"QPushButton:hover{{background:#e5395a;}}")
    no.clicked.connect(win.close_sheet)

    def go():
        win.close_sheet()
        on_yes()
    yes.clicked.connect(go)
    row.addWidget(no)
    row.addWidget(yes)
    sheet.body.addSpacing(8)
    sheet.body.addLayout(row)
    win.show_sheet(sheet)


def notice(win: CardWindow, title: str, text: str, big: str = "") -> None:
    """A one-button sheet. `big` is shown large (e.g. a freshly generated passcode)."""
    sheet = _Sheet(win.card, title, text, width=460)
    if big:
        b = QLabel(big)
        b.setAlignment(Qt.AlignmentFlag.AlignCenter)
        b.setFont(_font(24, True))
        b.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        b.setStyleSheet(f"color:{P.INK};background:{P.SOFT};border-radius:16px;padding:14px;")
        sheet.body.addSpacing(6)
        sheet.body.addWidget(b)
    ok = _pill("OK", dark=True)
    ok.clicked.connect(win.close_sheet)
    sheet.body.addSpacing(8)
    sheet.body.addWidget(ok)
    win.show_sheet(sheet)
