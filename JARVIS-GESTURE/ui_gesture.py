"""
ui_gesture.py — the Gesture Hub: face sign-in and the gesture dashboard, drawn in
the same glassy style as the NEXA chat window (ui_chat.py).

    GestureHub   a frameless window with two pages
                   1. Sign in   – look at the camera (face match + blink liveness)
                   2. Dashboard – start/stop gestures, identity lock, eye sensitivity,
                                  "Customize gestures", and a live gesture reference

All real work happens in gesture_suite.session (no Qt there). This file only draws
and forwards clicks, so the voice plugin and this window always follow the same rules.

Everything here runs on the Qt thread. Camera scans run on a worker thread and report
back through a signal; session events from other threads arrive through a signal too.
"""
from __future__ import annotations

import threading

from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import (
    QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QScrollArea, QSlider,
    QStackedWidget, QVBoxLayout, QWidget,
)

from ui_kit import CardWindow, P, Switch, _font, _icon_btn, _pill, _Sheet
from ui_kit import combo_css as _combo_css, label as _label, surface as _surface
from gesture_suite import gesture_actions as act
from gesture_suite.gesture_config import (
    CURSOR_SPEED_LABELS, CURSOR_SPEEDS, FACE_CHECK_EVERY, GAZE_LABELS, GAZE_LEVELS,
)
from gesture_suite.session import get_session


# ── pure helpers (unit-tested without a display) ─────────────────────────────

def describe_level(level: int) -> str:
    """One sentence on what an eye-sensitivity level does."""
    level = max(0, min(5, int(level)))
    if level == 0:
        return ("Never pauses because of where you look. Only a different person "
                "in front of the screen pauses your gestures.")
    secs = GAZE_LEVELS[level]["miss_max"] * FACE_CHECK_EVERY / 30.0
    if secs <= 1.0:
        return "Pauses almost instantly when you look away from the screen."
    return f"Pauses about {secs:.0f} s after you look away from the screen."


# Gestures that cannot be remapped, then the ones that can (built from the live mapping).
_FIXED_ROWS = [
    ("🖱", "Mouse cursor", "Raise your index finger, keep the others closed, and move your hand"),
    ("🤏", "Click", "Thumb + index pinch = left click   ·   thumb + middle = right click"),
    ("✊", "Drag & drop", "Thumb + index + middle pinch, hold for 0.2 s, then move"),
    ("👍", "Scroll", "Show only your thumb and move it up or down"),
    ("🔍", "Zoom", "Pinch with both hands, then spread apart or bring together"),
]
_TRIGGER_ICONS = {
    "both_fists": "✊✊", "both_palms_swipe": "🖐🖐", "right_pinky_twice": "🤙",
    "left_pinky_touch": "🤙", "palm_swipe_1hand": "🖐",
    "left_index_move": "☝", "right_index_move": "☝",
}


def reference_rows(mapping: dict) -> list[dict]:
    """Rows of the gesture reference: fixed gestures first, then every remappable one
    with the action it currently performs. `custom` marks changes from the default."""
    rows = [dict(icon=i, name=n, desc=d, custom=False) for i, n, d in _FIXED_ROWS]
    mapping = act.normalize_mapping(mapping)
    for trig, (label, _kind, default) in act.TRIGGERS.items():
        action = mapping[trig]
        rows.append(dict(icon=_TRIGGER_ICONS.get(trig, "🖐"), name=label,
                         desc="→  " + act.ACTIONS[action][0], custom=action != default))
    return rows


# ── the window ───────────────────────────────────────────────────────────────

class GestureHub(CardWindow):
    _event = pyqtSignal(str, object)          # session events, any thread → Qt thread
    _scan_done = pyqtSignal(bool, str)        # face scan finished (worker thread → Qt thread)
    gestures_started = pyqtSignal()           # the hub hid itself because gestures started
    _start_done = pyqtSignal(bool, str)       # Start finished (worker thread -> Qt thread)

    def __init__(self, ctl=None, session=None):
        super().__init__("Gesture Control", (900, 600), (1000, 690))
        self.ctl = ctl
        self.session = session or get_session()

        self.root.addLayout(self._build_header())
        self.pages = QStackedWidget()
        self.pages.addWidget(self._build_signin_page())
        self.pages.addWidget(self._build_dashboard_page())
        self.root.addWidget(self.pages, 1)

        self._event.connect(self._handle_event)
        self._scan_done.connect(self._on_scan_done)
        self._start_done.connect(self._on_start_done)
        self._starting = False
        self.session.add_listener(self._relay)
        self._poll = QTimer(self)
        self._poll.timeout.connect(self._tick)
        self._poll.start(1000)
        self._sync()

    # ── header ────────────────────────────────────────────────────────────────
    def _build_header(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(10)
        badge = QLabel("🖐")
        badge.setFixedSize(46, 46)
        badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        badge.setFont(_font(18))
        badge.setStyleSheet(f"background:{P.INK};color:{P.ON_INK};border-radius:23px;")
        titles = QVBoxLayout()
        titles.setSpacing(0)
        titles.addWidget(_label("Gesture Control", 15, True))
        self.subtitle = _label("Sign in with your face to begin", 9, color=P.DIM)
        titles.addWidget(self.subtitle)
        self.state_chip = QLabel("")
        self.state_chip.setFont(_font(9, True))
        self.state_chip.setFixedHeight(32)
        mini = _icon_btn("–", "Hide", 38)
        mini.clicked.connect(self.hide)
        row.addWidget(badge)
        row.addLayout(titles)
        row.addStretch(1)
        row.addWidget(self.state_chip)
        row.addWidget(mini)
        return row

    # ── page 1: sign in ───────────────────────────────────────────────────────
    def _build_signin_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setAlignment(Qt.AlignmentFlag.AlignCenter)
        panel = _surface()
        panel.setFixedWidth(520)
        v = QVBoxLayout(panel)
        v.setContentsMargins(36, 32, 36, 30)
        v.setSpacing(10)

        icon = QLabel("🪪")
        icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon.setFixedSize(92, 92)
        icon.setFont(_font(34))
        icon.setStyleSheet(f"background:{P.SOFT};border-radius:46px;")
        v.addWidget(icon, alignment=Qt.AlignmentFlag.AlignHCenter)
        t = _label("Sign in with your face", 17, True)
        t.setAlignment(Qt.AlignmentFlag.AlignCenter)
        v.addWidget(t)
        s = _label("Look at the camera. When it says your face is OK, blink once — "
                   "that proves it is really you and not a photo.", 10, color=P.INK2, wrap=True)
        s.setAlignment(Qt.AlignmentFlag.AlignCenter)
        v.addWidget(s)
        v.addSpacing(8)

        self.scan_btn = _pill("📷   Scan my face", dark=True)
        self.scan_btn.setFixedHeight(48)
        self.scan_btn.setFont(_font(11, True))
        self.scan_btn.clicked.connect(self._scan)
        v.addWidget(self.scan_btn)

        self.signin_status = _label("", 10, True, P.INK2, wrap=True)
        self.signin_status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.signin_status.setMinimumHeight(40)
        v.addWidget(self.signin_status)

        note = QLabel("🔒  Gestures can only start after this sign-in — voice commands can't skip it.")
        note.setWordWrap(True)
        note.setFont(_font(9))
        note.setStyleSheet(f"background:{P.SOFT};color:{P.INK2};border-radius:14px;padding:10px 14px;")
        v.addWidget(note)
        lay.addWidget(panel)
        return page

    # ── page 2: dashboard ─────────────────────────────────────────────────────
    def _build_dashboard_page(self) -> QWidget:
        page = QWidget()
        lay = QHBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(16)

        left = QVBoxLayout()
        left.setSpacing(12)
        left.addWidget(self._build_profile_card())
        left.addWidget(self._build_identity_card())
        left.addStretch(1)
        lay.addLayout(left, 0)

        lay.addWidget(self._build_reference_card(), 1)
        return page

    def _build_profile_card(self) -> QFrame:
        card = _surface()
        card.setFixedWidth(372)
        v = QVBoxLayout(card)
        v.setContentsMargins(22, 20, 22, 20)
        v.setSpacing(12)

        top = QHBoxLayout()
        top.setSpacing(12)
        self.avatar = QLabel("")
        self.avatar.setFixedSize(52, 52)
        self.avatar.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.avatar.setFont(_font(15, True))
        self.avatar.setStyleSheet(f"background:{P.BLUE};color:#ffffff;border-radius:26px;")
        who = QVBoxLayout()
        who.setSpacing(0)
        self.user_name = _label("", 13, True)
        self.user_meta = _label("", 9, color=P.DIM)
        who.addWidget(self.user_name)
        who.addWidget(self.user_meta)
        top.addWidget(self.avatar)
        top.addLayout(who, 1)
        v.addLayout(top)

        self.run_btn = _pill("▶   Start gesture control", dark=True)
        self.run_btn.setFixedHeight(50)
        self.run_btn.setFont(_font(11, True))
        self.run_btn.clicked.connect(self._toggle_run)
        v.addWidget(self.run_btn)

        self.run_msg = _label("The camera opens in its own window. Press Esc in it, or say "
                              "“stop gesture control”, to end.", 9, color=P.DIM, wrap=True)
        v.addWidget(self.run_msg)

        row = QHBoxLayout()
        row.setSpacing(10)
        custom = _pill("⚙  Customize")
        custom.clicked.connect(self._open_mapping)
        out = _pill("Sign out")
        out.clicked.connect(self._sign_out)
        row.addWidget(custom, 1)
        row.addWidget(out)
        v.addLayout(row)
        return card

    def _build_identity_card(self) -> QFrame:
        card = _surface()
        card.setFixedWidth(372)
        v = QVBoxLayout(card)
        v.setContentsMargins(22, 18, 22, 18)
        v.setSpacing(8)

        head = QHBoxLayout()
        col = QVBoxLayout()
        col.setSpacing(0)
        col.addWidget(_label("🔒  Identity lock", 11, True))
        col.addWidget(_label("Only your face can use gestures", 9, color=P.DIM))
        head.addLayout(col, 1)
        self.lock_switch = Switch(True)
        self.lock_switch.toggled.connect(self._on_lock)
        head.addWidget(self.lock_switch)
        v.addLayout(head)

        v.addSpacing(6)
        eye = QHBoxLayout()
        eye.addWidget(_label("👁  Eye sensitivity", 10, True))
        eye.addStretch(1)
        self.level_chip = QLabel("")
        self.level_chip.setFont(_font(9, True))
        eye.addWidget(self.level_chip)
        v.addLayout(eye)

        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(0, 5)
        self.slider.setPageStep(1)
        self.slider.setTickPosition(QSlider.TickPosition.NoTicks)
        self.slider.setCursor(Qt.CursorShape.PointingHandCursor)
        self.slider.setFixedHeight(28)
        self.slider.setStyleSheet(
            f"QSlider::groove:horizontal{{height:8px;border-radius:4px;background:{P.SOFT};border:1px solid {P.LINE};}}"
            f"QSlider::sub-page:horizontal{{background:{P.BLUE};border-radius:4px;}}"
            f"QSlider::handle:horizontal{{background:{P.INK};width:22px;height:22px;margin:-9px 0;border-radius:11px;}}")
        self.slider.valueChanged.connect(self._on_level)
        v.addWidget(self.slider)

        ends = QHBoxLayout()
        ends.addWidget(_label("Off", 8, color=P.DIM))
        ends.addStretch(1)
        ends.addWidget(_label("Relaxed", 8, color=P.DIM))
        ends.addStretch(1)
        ends.addWidget(_label("Strict", 8, color=P.DIM))
        v.addLayout(ends)

        self.level_desc = _label("", 9, color=P.INK2, wrap=True)
        self.level_desc.setMinimumHeight(38)
        v.addWidget(self.level_desc)

        # Cursor speed - how far / how fast the pointer follows the hand (applies live)
        v.addSpacing(8)
        spd = QHBoxLayout()
        spd.addWidget(_label("⚡  Cursor speed", 10, True))
        spd.addStretch(1)
        self.speed_chip = QLabel("")
        self.speed_chip.setFont(_font(9, True))
        spd.addWidget(self.speed_chip)
        v.addLayout(spd)

        self.speed_slider = QSlider(Qt.Orientation.Horizontal)
        self.speed_slider.setRange(min(CURSOR_SPEEDS), max(CURSOR_SPEEDS))
        self.speed_slider.setPageStep(1)
        self.speed_slider.setTickPosition(QSlider.TickPosition.NoTicks)
        self.speed_slider.setCursor(Qt.CursorShape.PointingHandCursor)
        self.speed_slider.setFixedHeight(28)
        self.speed_slider.setStyleSheet(self.slider.styleSheet())
        self.speed_slider.valueChanged.connect(self._on_speed)
        v.addWidget(self.speed_slider)

        spd_ends = QHBoxLayout()
        spd_ends.addWidget(_label("Normal", 8, color=P.DIM))
        spd_ends.addStretch(1)
        spd_ends.addWidget(_label("Fast", 8, color=P.DIM))
        spd_ends.addStretch(1)
        spd_ends.addWidget(_label("Turbo", 8, color=P.DIM))
        v.addLayout(spd_ends)
        return card

    def _build_reference_card(self) -> QFrame:
        card = _surface()
        v = QVBoxLayout(card)
        v.setContentsMargins(22, 18, 10, 18)
        v.setSpacing(8)
        head = QHBoxLayout()
        head.addWidget(_label("Gesture reference", 12, True))
        head.addStretch(1)
        head.addWidget(_label("Shows what each gesture does for you right now", 9, color=P.DIM))
        head.addSpacing(12)
        v.addLayout(head)

        self.ref_area = QScrollArea()
        self.ref_area.setWidgetResizable(True)
        self.ref_area.setFrameShape(QFrame.Shape.NoFrame)
        # Painted in the card's own colour (not transparent) so the rows stay distinct in dark mode.
        self.ref_area.setStyleSheet(f"QScrollArea{{background:{P.SURFACE};border:none;}}"
                                    f"QScrollArea>QWidget>QWidget{{background:{P.SURFACE};}}"
                                    "QScrollBar:vertical{width:6px;}")
        self.ref_area.viewport().setStyleSheet(f"background:{P.SURFACE};")
        self.ref_inner = QWidget()
        self.ref_inner.setStyleSheet(f"background:{P.SURFACE};")
        self.ref_lay = QVBoxLayout(self.ref_inner)
        self.ref_lay.setContentsMargins(0, 0, 12, 0)
        self.ref_lay.setSpacing(8)
        self.ref_area.setWidget(self.ref_inner)
        v.addWidget(self.ref_area, 1)
        return card

    def _refresh_reference(self) -> None:
        while self.ref_lay.count():
            item = self.ref_lay.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        for r in reference_rows(self.session.mapping):
            row = QFrame()
            row.setObjectName("refrow")
            row.setStyleSheet(f"QFrame#refrow{{background:{P.SOFT};border-radius:18px;}}")
            h = QHBoxLayout(row)
            h.setContentsMargins(14, 10, 14, 10)
            h.setSpacing(12)
            ic = QLabel(r["icon"])
            ic.setFixedSize(46, 46)
            ic.setAlignment(Qt.AlignmentFlag.AlignCenter)
            ic.setFont(_font(14))
            ic.setStyleSheet(f"background:{P.SURFACE};border-radius:23px;")
            txt = QVBoxLayout()
            txt.setSpacing(1)
            txt.addWidget(_label(r["name"], 10, True))
            txt.addWidget(_label(r["desc"], 9, color=P.INK2, wrap=True))
            h.addWidget(ic)
            h.addLayout(txt, 1)
            if r["custom"]:
                tag = QLabel("custom")
                tag.setFont(_font(8, True))
                tag.setStyleSheet(f"background:{P.BLUE};color:#ffffff;border-radius:9px;padding:2px 9px;")
                h.addWidget(tag, alignment=Qt.AlignmentFlag.AlignTop)
            self.ref_lay.addWidget(row)
        self.ref_lay.addStretch(1)

    # ── state → widgets ───────────────────────────────────────────────────────
    def _sync(self) -> None:
        s = self.session
        running = s.is_running()
        if not s.signed_in:
            self.pages.setCurrentIndex(0)
            self.subtitle.setText("Sign in with your face to begin")
            self._set_chip("● Signed out", P.DIM)
            return
        self.pages.setCurrentIndex(1)
        u = s.user
        self.avatar.setText("".join(w[0] for w in u["name"].split()[:2]).upper() or "?")
        self.user_name.setText(u["name"])
        self.user_meta.setText(f"{u['user_id']}  ·  {u.get('course') or '–'}")
        self.subtitle.setText(f"Signed in as {u['name']}")
        self._set_chip("● Running" if running else "● Off", P.GREEN if running else P.DIM)
        self.run_btn.setText("■   Stop gesture control" if running else "▶   Start gesture control")
        self.run_btn.setStyleSheet(
            (f"QPushButton{{background:{P.RED};color:#ffffff;border:none;border-radius:25px;}}"
             f"QPushButton:hover{{background:#e5395a;}}") if running else
            (f"QPushButton{{background:{P.INK};color:{P.ON_INK};border:none;border-radius:25px;}}"
             f"QPushButton:hover{{background:{P.INK2};}}"))
        for w, val in ((self.lock_switch, s.face_lock), (self.slider, s.gaze_level),
                       (self.speed_slider, s.cursor_speed)):
            w.blockSignals(True)
            (w.setChecked if isinstance(w, Switch) else w.setValue)(val)
            w.blockSignals(False)
        self._show_level(s.gaze_level)
        self._show_speed(s.cursor_speed)
        self.slider.setEnabled(s.face_lock)
        self._refresh_reference()

    def _set_chip(self, text: str, color: str) -> None:
        self.state_chip.setText(f"  {text}  ")
        self.state_chip.setStyleSheet(
            f"background:{P.SURFACE};color:{color};border:1px solid {P.LINE};border-radius:16px;")

    def _show_level(self, level: int) -> None:
        self.level_chip.setText(GAZE_LABELS[level])
        self.level_chip.setStyleSheet(
            f"background:{P.SOFT};color:{P.INK};border-radius:11px;padding:3px 10px;")
        self.level_desc.setText(describe_level(level) if self.session.face_lock
                                else "Identity lock is off, so gestures never pause.")

    def _show_speed(self, speed: int) -> None:
        self.speed_chip.setText(CURSOR_SPEED_LABELS[speed])
        self.speed_chip.setStyleSheet(
            f"background:{P.SOFT};color:{P.INK};border-radius:11px;padding:3px 10px;")

    # ── session events ────────────────────────────────────────────────────────
    def _relay(self, event, payload=None) -> None:      # called from ANY thread
        try:
            self._event.emit(event, payload)
        except RuntimeError:                              # window already deleted
            pass

    def _handle_event(self, event: str, payload) -> None:
        if event == "error":
            self.show_hub()
            self.run_msg.setText(f"⚠  {payload}")
            self.run_msg.setStyleSheet(f"color:{P.RED};background:transparent;")
        elif event == "started":
            self.run_msg.setStyleSheet(f"color:{P.DIM};background:transparent;")
        self._sync()

    def _tick(self) -> None:
        if self.isVisible():
            was = self.session.is_running()
            self.session.refresh()
            if was != self.session.is_running():
                self._sync()

    # ── actions ───────────────────────────────────────────────────────────────
    def _scan(self) -> None:
        self.scan_btn.setEnabled(False)
        self.scan_btn.setText("📷   Camera opening…")
        self._signin_msg("Look at the camera. When asked, blink once.", P.INK2)

        def work():
            ok, msg = self.session.sign_in_with_face(30)
            try:
                self._scan_done.emit(ok, msg)
            except RuntimeError:
                pass
        threading.Thread(target=work, daemon=True).start()

    def _on_scan_done(self, ok: bool, msg: str) -> None:
        self.scan_btn.setEnabled(True)
        self.scan_btn.setText("📷   Scan my face")
        self._signin_msg(("✅  " if ok else "❌  ") + msg, P.GREEN if ok else P.RED)
        self._sync()

    def _signin_msg(self, text: str, color: str) -> None:
        self.signin_status.setText(text)
        self.signin_status.setStyleSheet(f"color:{color};background:transparent;")

    def _toggle_run(self) -> None:
        if self._starting:                # a second click while starting must not start twice
            return
        if self.session.is_running():
            self.run_btn.setEnabled(False)
            self.run_btn.setText("■   Stopping…")

            def stopper():
                self.session.stop()                               # joins the engine thread: do it off the UI thread
                try:
                    self._start_done.emit(True, "stopped")
                except RuntimeError:
                    pass
            threading.Thread(target=stopper, daemon=True).start()
            return
        # Starting loads the camera and several models - never on the UI thread.
        self._starting = True
        self.run_btn.setEnabled(False)
        self.run_btn.setText("⏳   Starting…")
        self.run_msg.setText("Opening the camera and loading the models…")
        self.run_msg.setStyleSheet(f"color:{P.DIM};background:transparent;")

        def starter():
            try:
                ok, msg = self.session.start()
            except Exception as e:                                # never lose an error inside a thread
                ok, msg = False, f"{type(e).__name__}: {e}"
            try:
                self._start_done.emit(ok, msg)
            except RuntimeError:
                pass
        threading.Thread(target=starter, daemon=True, name="GestureStart").start()

    def _on_start_done(self, ok: bool, msg: str) -> None:
        was_stopping = msg == "stopped"
        self._starting = False
        self.run_btn.setEnabled(True)
        self._sync()
        if was_stopping:
            self._log("Gesture control stopped.")
            return
        if not ok:
            self.run_msg.setText(f"⚠  {msg}")
            self.run_msg.setStyleSheet(f"color:{P.RED};background:transparent;")
            return
        self._log("Gesture control is ON — Esc in the camera window (or say “stop gesture control”) ends it.")
        self.hide()                       # get out of the way; the robot stays on screen
        self.gestures_started.emit()

    def _sign_out(self) -> None:
        self.session.sign_out()
        self._signin_msg("", P.INK2)

    def _on_lock(self, on: bool) -> None:
        self.session.set_face_lock(on)
        self._sync()
        if self.session.is_running():
            self.run_msg.setText("Identity lock changes apply the next time gestures start.")

    def _on_level(self, value: int) -> None:
        self.session.set_gaze_level(value)       # persists + applies live
        self._show_level(value)

    def _on_speed(self, value: int) -> None:
        self.session.set_cursor_speed(value)     # persists + applies live
        self._show_speed(value)

    def _log(self, text: str) -> None:
        if self.ctl is not None:
            try:
                self.ctl._on_log(f"SYS: {text}")
            except Exception:
                pass

    # ── customize sheet ───────────────────────────────────────────────────────
    def _open_mapping(self) -> None:
        if self._sheet is not None:
            self._sheet.deleteLater()
        sheet = _Sheet(self.card, "Customize gestures",
                       "Choose what each gesture does. Changes apply immediately, even while gestures run.",
                       width=640)
        grid = QGridLayout()
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(10)
        combos: dict[str, tuple[QComboBox, list[str]]] = {}
        for r, (trig, (label, _kind, _default)) in enumerate(act.TRIGGERS.items()):
            grid.addWidget(_label(label, 10, True, P.INK2), r, 0)
            options = act.actions_for(trig)
            box = QComboBox()
            box.setFont(_font(10))
            box.setFixedHeight(36)
            box.setStyleSheet(_combo_css())
            box.addItems([act.ACTIONS[a][0] for a in options])
            box.setCurrentIndex(options.index(self.session.mapping[trig]))
            grid.addWidget(box, r, 1)
            combos[trig] = (box, options)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        sheet.body.addSpacing(6)
        sheet.body.addLayout(grid)
        sheet.body.addSpacing(10)

        def collect() -> dict:
            return {t: opts[b.currentIndex()] for t, (b, opts) in combos.items()}

        def save() -> None:
            self.session.set_mapping(collect())
            close()

        def reset() -> None:
            for t, (b, opts) in combos.items():
                b.setCurrentIndex(opts.index(act.TRIGGERS[t][2]))

        def close() -> None:
            sheet.hide()
            sheet.deleteLater()
            self._sheet = None

        btns = QHBoxLayout()
        btns.setSpacing(10)
        c, rs, ok = _pill("Cancel"), _pill("Reset to defaults"), _pill("Save", dark=True)
        c.clicked.connect(close)
        rs.clicked.connect(reset)
        ok.clicked.connect(save)
        for b in (c, rs, ok):
            btns.addWidget(b)
        sheet.body.addLayout(btns)
        self._sheet = sheet
        sheet.show()
        sheet.recentre()
        sheet.raise_()

    # ── window behaviour ──────────────────────────────────────────────────────
    def show_hub(self) -> None:
        try:
            from gesture_suite.session import warm_up
            warm_up()                     # load the heavy libraries now, while the user is reading the screen
        except Exception:
            pass
        self._sync()
        self.show_window()

    def closeEvent(self, e):
        self.session.remove_listener(self._relay)
        self._poll.stop()
        super().closeEvent(e)
