"""
ui_admin.py — the Admin dashboard, drawn in the same glassy style as the NEXA chat window.

    AdminHub   one frameless window with two halves
                 sign-in   password → e-mailed OTP → (first login) choose a new password,
                           plus "Forgot password?"
                 dashboard Users · Add user · History · Gesture usage · Settings

All rules live in gesture_suite.admin_service (no Qt there), so nothing here can bypass the
three-step sign-in. Slow calls (camera, SMTP, password hashing) run on a worker thread and come
back through a signal. For safety the window signs the admin out whenever it is hidden and after
IDLE_LOCK_SECONDS without any mouse or keyboard activity.
"""
from __future__ import annotations

import itertools
import threading
import time

from PyQt6.QtCore import QEvent, QObject, Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import (
    QApplication, QComboBox, QHBoxLayout, QLabel, QPushButton, QScrollArea, QStackedWidget, QTableWidget,
    QVBoxLayout, QWidget, QFrame,
)

from gesture_suite import database as db
from gesture_suite.admin_service import AdminService
from gesture_suite.validation import VALID_COURSES, is_valid_email
from ui_kit import (
    CardWindow, P, _font, _icon_btn, _pill, ask, combo_css, fill_table, label, line_edit, notice,
    style_table, surface, tab_button,
)

IDLE_LOCK_SECONDS = 10 * 60          # sign out after this long without input
OTP_SECONDS = 60


def _fmt_duration(seconds) -> str:
    seconds = int(seconds or 0)
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}h {m:02d}m {s:02d}s" if h else (f"{m}m {s:02d}s" if m else f"{s}s")


def _stamp(iso: str | None) -> str:
    return (iso or "–")[:19].replace("T", " ")


class AdminHub(CardWindow):
    _job_done = pyqtSignal(int, object)       # worker thread → Qt thread

    PAGE_LOGIN, PAGE_OTP, PAGE_FORCE, PAGE_FORGOT1, PAGE_FORGOT2, PAGE_DASH = range(6)

    def __init__(self, ctl=None, service: AdminService | None = None):
        super().__init__("Admin dashboard", (940, 620), (1040, 700))
        self.ctl = ctl
        self.service = service or AdminService()
        self._jobs: dict[int, callable] = {}
        self._job_ids = itertools.count(1)
        self._otp_left = 0
        self._last_activity = time.monotonic()

        self.state_chip = self.make_chip()
        self.signout_btn = _pill("Sign out")
        self.signout_btn.setFixedWidth(110)
        self.signout_btn.clicked.connect(self._sign_out)
        close = _icon_btn("–", "Hide", 38)
        close.clicked.connect(self.hide)
        self.root.addLayout(self.make_header("🛡", "Admin dashboard", "Sign in to manage users",
                                             self.state_chip, self.signout_btn, close))

        self.pages = QStackedWidget()
        for build in (self._build_login, self._build_otp, self._build_force, self._build_forgot1,
                      self._build_forgot2, self._build_dashboard):
            self.pages.addWidget(build())
        self.root.addWidget(self.pages, 1)

        self._job_done.connect(self._on_job_done)
        self._tick = QTimer(self)
        self._tick.timeout.connect(self._on_tick)
        self._tick.start(1000)
        QApplication.instance().installEventFilter(self)
        self._show_page(self.PAGE_LOGIN)

    # ── plumbing ──────────────────────────────────────────────────────────────
    def _run(self, fn, then=None, busy: QPushButton | None = None, busy_text: str = "Working…"):
        """Run fn() on a worker thread; call then(result) on the Qt thread."""
        job = next(self._job_ids)
        self._jobs[job] = (then, busy, busy.text() if busy else "")
        if busy is not None:
            busy.setEnabled(False)
            busy.setText(busy_text)

        def work():
            try:
                res = fn()
            except Exception as e:                       # never let a worker die silently
                from gesture_suite.admin_service import Result
                res = Result(False, f"Unexpected error: {e}")
            try:
                self._job_done.emit(job, res)
            except RuntimeError:                         # window already deleted
                pass
        threading.Thread(target=work, daemon=True).start()

    def _on_job_done(self, job: int, res) -> None:
        then, busy, text = self._jobs.pop(job, (None, None, ""))
        if busy is not None:
            busy.setEnabled(True)
            busy.setText(text)
        if then is not None:
            then(res)

    @staticmethod
    def _say(lab, text: str, kind: str = "info") -> None:
        color = {"ok": P.GREEN, "bad": P.RED, "warn": P.AMBER}.get(kind, P.INK2)
        lab.setText(text)
        lab.setStyleSheet(f"color:{color};background:transparent;")

    def _status(self) -> "QLabel":
        lab = label("", 10, True, P.INK2, wrap=True)
        lab.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lab.setMinimumHeight(36)
        return lab

    def _show_page(self, idx: int) -> None:
        self.pages.setCurrentIndex(idx)
        signed = idx == self.PAGE_DASH
        self.signout_btn.setVisible(signed)
        if signed:
            a = self.service.admin
            self.subtitle.setText(f"Signed in as {a['name']}  ·  {a['user_id']}")
            self.set_chip(self.state_chip, "● Admin", P.GREEN)
        else:
            self.subtitle.setText("Sign in to manage users")
            self.set_chip(self.state_chip, "● Signed out", P.DIM)
        if idx == self.PAGE_LOGIN:
            self._refresh_first_run_note()
        self.card.update()

    # ── auth page scaffold ────────────────────────────────────────────────────
    def _auth_page(self, icon: str, title: str, subtitle: str, width: int = 480):
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setAlignment(Qt.AlignmentFlag.AlignCenter)
        panel = surface()
        panel.setFixedWidth(width)
        v = QVBoxLayout(panel)
        v.setContentsMargins(36, 30, 36, 28)
        v.setSpacing(10)
        ic = label(icon, 30)
        ic.setAlignment(Qt.AlignmentFlag.AlignCenter)
        ic.setFixedSize(84, 84)
        ic.setStyleSheet(f"background:{P.SOFT};border-radius:42px;")
        v.addWidget(ic, alignment=Qt.AlignmentFlag.AlignHCenter)
        t = label(title, 17, True)
        t.setAlignment(Qt.AlignmentFlag.AlignCenter)
        v.addWidget(t)
        s = label(subtitle, 10, color=P.INK2, wrap=True)
        s.setAlignment(Qt.AlignmentFlag.AlignCenter)
        v.addWidget(s)
        v.addSpacing(6)
        lay.addWidget(panel)
        return page, v

    def _link(self, text: str, slot) -> QPushButton:
        b = QPushButton(text)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.setFont(_font(9, True))
        b.setStyleSheet(f"QPushButton{{background:transparent;color:{P.BLUE};border:none;padding:4px;}}"
                        f"QPushButton:hover{{color:{P.INK};}}")
        b.clicked.connect(slot)
        return b

    # ── page: login ───────────────────────────────────────────────────────────
    def _build_login(self) -> QWidget:
        page, v = self._auth_page("🛡", "Admin sign-in",
                                  "Enter your credentials. A one-time code is then e-mailed to you.")
        # Fresh install: the installed app has no console, so tell the person what to type. Hidden otherwise.
        self.first_run_note = QLabel("")
        self.first_run_note.setWordWrap(True)
        self.first_run_note.setFont(_font(9))
        self.first_run_note.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.first_run_note.setStyleSheet(
            f"background:{P.SOFT};color:{P.INK2};border-radius:14px;padding:8px 14px;")
        self.first_run_note.hide()
        self._login_icon = v.itemAt(0).widget()          # the big shield; hidden while the note needs the room
        v.addWidget(self.first_run_note)

        self.login_id = line_edit("Admin ID")
        self.login_pw = line_edit("Password", password=True)
        v.addWidget(self.login_id)
        v.addWidget(self.login_pw)
        self.login_msg = self._status()
        v.addWidget(self.login_msg)
        self.login_btn = _pill("🔑   Request OTP", dark=True)
        self.login_btn.setFixedHeight(46)
        self.login_btn.clicked.connect(self._do_login)
        v.addWidget(self.login_btn)
        v.addWidget(self._link("Forgot password?", lambda: self._show_page(self.PAGE_FORGOT1)),
                    alignment=Qt.AlignmentFlag.AlignHCenter)
        self.login_id.returnPressed.connect(self.login_pw.setFocus)
        self.login_pw.returnPressed.connect(self._do_login)
        return page

    def _refresh_first_run_note(self) -> None:
        """Show the one-time first-run login while it is still valid, and offer the Admin ID in the field."""
        creds = db.first_run_credentials()
        self._login_icon.setVisible(not creds)
        if not creds:
            self.first_run_note.hide()
            return
        admin_id, password = creds
        self.first_run_note.setText(
            f"First time? Admin ID:  {admin_id}   ·   Password:  {password}\n"
            "A one-time password: you will choose your own next.")
        self.first_run_note.show()
        if not self.login_id.text():
            self.login_id.setText(admin_id)

    def _do_login(self) -> None:
        aid, pw = self.login_id.text(), self.login_pw.text()
        self._say(self.login_msg, "Checking…")

        def job():
            res = self.service.login(aid, pw)
            return self.service.send_otp() if res.ok else res

        def done(res):
            self.login_pw.clear()
            if not res.ok:
                self._say(self.login_msg, "❌  " + res.message, "bad")
                return
            self._say(self.login_msg, "")
            self._enter_otp_page(res)
        self._run(job, done, self.login_btn, "Checking…")

    # ── page: OTP ─────────────────────────────────────────────────────────────
    def _build_otp(self) -> QWidget:
        page, v = self._auth_page("📧", "Enter the code", "")
        self.otp_info = self.__subtitle_of(v)
        self.otp_code = line_edit("6-digit code")
        self.otp_code.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.otp_code.setFont(_font(18, True))
        self.otp_code.setFixedHeight(54)
        self.otp_code.setMaxLength(6)
        v.addWidget(self.otp_code)
        self.otp_timer = label("", 9, color=P.DIM)
        self.otp_timer.setAlignment(Qt.AlignmentFlag.AlignCenter)
        v.addWidget(self.otp_timer)
        self.otp_msg = self._status()
        v.addWidget(self.otp_msg)
        self.otp_btn = _pill("✅   Verify", dark=True)
        self.otp_btn.setFixedHeight(46)
        self.otp_btn.clicked.connect(self._do_verify)
        v.addWidget(self.otp_btn)
        row = QHBoxLayout()
        self.resend_btn = _pill("🔄  Resend")
        self.resend_btn.clicked.connect(self._do_resend)
        back = _pill("← Back")
        back.clicked.connect(self._sign_out)
        row.addWidget(back)
        row.addWidget(self.resend_btn)
        v.addLayout(row)
        self.otp_code.returnPressed.connect(self._do_verify)
        return page

    @staticmethod
    def __subtitle_of(v: QVBoxLayout):
        """The subtitle label created by _auth_page (third widget in the card)."""
        return v.itemAt(2).widget()

    def _enter_otp_page(self, res) -> None:
        self.otp_info.setText(res.message)
        self.otp_code.clear()
        dev = res.data.get("dev_otp")
        self._say(self.otp_msg, f"Developer mode — your OTP: {dev}" if dev else "", "warn")
        self._otp_left = OTP_SECONDS
        self._show_page(self.PAGE_OTP)
        self.otp_code.setFocus()

    def _do_verify(self) -> None:
        code = self.otp_code.text()
        self._run(lambda: self.service.verify_otp(code), self._after_verify, self.otp_btn, "Checking…")

    def _after_verify(self, res) -> None:
        if not res.ok:
            self._say(self.otp_msg, "❌  " + res.message, "bad")
            return
        self.otp_code.clear()
        if res.data.get("must_change"):
            self._show_page(self.PAGE_FORCE)
            self.force_new.setFocus()
        else:
            self._open_dashboard()

    def _do_resend(self) -> None:
        def done(res):
            if res.ok:
                self._otp_left = OTP_SECONDS
                dev = res.data.get("dev_otp")
                self._say(self.otp_msg, f"Developer mode — your OTP: {dev}" if dev else res.message,
                          "warn" if dev else "ok")
            else:
                self._say(self.otp_msg, "⏳  " + res.message, "warn")
        self._run(lambda: self.service.send_otp(resend=True), done, self.resend_btn, "Sending…")

    # ── page: forced password change ─────────────────────────────────────────
    def _build_force(self) -> QWidget:
        page, v = self._auth_page("🔐", "Set a new password",
                                  "Your temporary password must be replaced before you continue.")
        self.force_new = line_edit("New password", password=True)
        self.force_conf = line_edit("Confirm password", password=True)
        v.addWidget(self.force_new)
        v.addWidget(self.force_conf)
        v.addWidget(label("At least 8 characters, with letters and digits", 9, color=P.DIM))
        self.force_msg = self._status()
        v.addWidget(self.force_msg)
        self.force_btn = _pill("✅   Save & continue", dark=True)
        self.force_btn.setFixedHeight(46)
        self.force_btn.clicked.connect(self._do_force)
        v.addWidget(self.force_btn)
        self.force_conf.returnPressed.connect(self._do_force)
        return page

    def _do_force(self) -> None:
        new, conf = self.force_new.text(), self.force_conf.text()

        def done(res):
            if not res.ok:
                self._say(self.force_msg, "❌  " + res.message, "bad")
                return
            self.force_new.clear()
            self.force_conf.clear()
            self._open_dashboard()
        self._run(lambda: self.service.force_change(new, conf), done, self.force_btn, "Saving…")

    # ── pages: forgot password ───────────────────────────────────────────────
    def _build_forgot1(self) -> QWidget:
        page, v = self._auth_page("🔓", "Forgot password",
                                  "Enter your Admin ID. If it exists, a code is e-mailed to its address.")
        self.fg_id = line_edit("Admin ID")
        v.addWidget(self.fg_id)
        self.fg1_msg = self._status()
        v.addWidget(self.fg1_msg)
        self.fg1_btn = _pill("📧   Send OTP", dark=True)
        self.fg1_btn.setFixedHeight(46)
        self.fg1_btn.clicked.connect(self._do_forgot1)
        v.addWidget(self.fg1_btn)
        back = _pill("← Back")
        back.clicked.connect(lambda: self._show_page(self.PAGE_LOGIN))
        v.addWidget(back)
        self.fg_id.returnPressed.connect(self._do_forgot1)
        return page

    def _do_forgot1(self) -> None:
        aid = self.fg_id.text()

        def done(res):
            if not res.ok:
                self._say(self.fg1_msg, "❌  " + res.message, "bad")
                return
            self._say(self.fg1_msg, "")
            self._say(self.fg2_msg, res.message, "ok")
            self._show_page(self.PAGE_FORGOT2)
            self.fg_otp.setFocus()
        self._run(lambda: self.service.start_reset(aid), done, self.fg1_btn, "Sending…")

    def _build_forgot2(self) -> QWidget:
        page, v = self._auth_page("📧", "Reset your password", "Enter the code and choose a new password.",
                                  width=500)
        self.fg_otp = line_edit("6-digit code")
        self.fg_new = line_edit("New password", password=True)
        self.fg_conf = line_edit("Confirm password", password=True)
        for w in (self.fg_otp, self.fg_new, self.fg_conf):
            v.addWidget(w)
        self.fg2_msg = self._status()
        v.addWidget(self.fg2_msg)
        self.fg2_btn = _pill("✅   Verify & reset", dark=True)
        self.fg2_btn.setFixedHeight(46)
        self.fg2_btn.clicked.connect(self._do_forgot2)
        v.addWidget(self.fg2_btn)
        back = _pill("← Back")
        back.clicked.connect(lambda: self._show_page(self.PAGE_FORGOT1))
        v.addWidget(back)
        self.fg_conf.returnPressed.connect(self._do_forgot2)
        return page

    def _do_forgot2(self) -> None:
        aid, otp, new, conf = self.fg_id.text(), self.fg_otp.text(), self.fg_new.text(), self.fg_conf.text()

        def done(res):
            if not res.ok:
                self._say(self.fg2_msg, "❌  " + res.message, "bad")
                return
            for w in (self.fg_otp, self.fg_new, self.fg_conf):
                w.clear()
            self.login_id.setText(aid)
            self._say(self.login_msg, "✅  " + res.message, "ok")
            self._show_page(self.PAGE_LOGIN)
        self._run(lambda: self.service.finish_reset(aid, otp, new, conf), done, self.fg2_btn, "Checking…")

    # ── dashboard shell ──────────────────────────────────────────────────────
    def _build_dashboard(self) -> QWidget:
        page = QWidget()
        v = QVBoxLayout(page)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(12)
        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.tab_buttons = []
        self.tabs = QStackedWidget()
        for i, (name, builder) in enumerate((
                ("👥  Users", self._build_users), ("➕  Add user", self._build_add),
                ("📋  History", self._build_history), ("🖐  Gesture usage", self._build_usage),
                ("⚙  Settings", self._build_settings))):
            b = tab_button(name)
            b.clicked.connect(lambda _=False, n=i: self._go_tab(n))
            bar.addWidget(b)
            self.tab_buttons.append(b)
            self.tabs.addWidget(builder())
        bar.addStretch(1)
        v.addLayout(bar)
        v.addWidget(self.tabs, 1)
        return page

    def _go_tab(self, n: int) -> None:
        self.tab_buttons[n].setChecked(True)
        self.tabs.setCurrentIndex(n)
        if n == 0:
            self._load_users()
        elif n == 2:
            self._load_history()
        elif n == 3:
            self._load_usage()

    def _open_dashboard(self) -> None:
        self._show_page(self.PAGE_DASH)
        self._go_tab(0)

    def _table_card(self, with_toolbar: QHBoxLayout | None = None):
        card = surface()
        v = QVBoxLayout(card)
        v.setContentsMargins(20, 16, 20, 16)
        v.setSpacing(10)
        if with_toolbar is not None:
            v.addLayout(with_toolbar)
        return card, v

    @staticmethod
    def _toolbar_pill(text: str, slot, danger: bool = False, dark: bool = False) -> QPushButton:
        b = _pill(text, dark=dark)
        b.setFixedHeight(36)
        b.setFont(_font(9, True))
        if danger:
            b.setStyleSheet(f"QPushButton{{background:{P.SURFACE};color:{P.RED};border:1px solid {P.RED};"
                            f"border-radius:18px;padding:0 14px;}}"
                            f"QPushButton:hover{{background:{P.RED};color:#ffffff;}}")
        else:
            b.setStyleSheet(b.styleSheet().replace("border-radius:20px", "border-radius:18px")
                            + "QPushButton{padding:0 14px;}")
        b.clicked.connect(slot)
        return b

    # ── tab: users ────────────────────────────────────────────────────────────
    def _build_users(self) -> QWidget:
        tb = QHBoxLayout()
        tb.setSpacing(8)
        self.user_search = line_edit("Search name, ID, e-mail or course", height=36)
        self.user_search.setMinimumWidth(240)
        self.user_search.textChanged.connect(lambda _t: self._load_users())
        tb.addWidget(self.user_search, 1)
        for text, slot, danger in (("🔄", self._load_users, False), ("📸  Enroll face", self._enroll, False),
                                   ("🔑  Reset passcode", self._reset_passcode, False),
                                   ("✅  Activate", lambda: self._set_active(True), False),
                                   ("⛔  Deactivate", lambda: self._set_active(False), False),
                                   ("🗑  Delete", self._delete_user, True)):
            tb.addWidget(self._toolbar_pill(text, slot, danger))
        card, v = self._table_card(tb)
        self.users_table = QTableWidget()
        style_table(self.users_table)
        v.addWidget(self.users_table, 1)
        self.users_msg = label("", 9, True, P.INK2, wrap=True)
        v.addWidget(self.users_msg)
        return card

    def _reselect(self, table: QTableWidget, uid: str | None) -> None:
        """Keep the same row selected after a table reload (so action buttons can be used in a row)."""
        if not uid:
            return
        for r in range(table.rowCount()):
            item = table.item(r, 0)
            if item is not None and item.text() == uid:
                table.selectRow(r)
                return

    def _load_users(self) -> None:
        keep = self.users_table.item(self.users_table.currentRow(), 0)
        keep = keep.text() if keep is not None else None
        users = self.service.list_users(self.user_search.text())
        fill_table(self.users_table,
                   ["User ID", "Name", "E-mail", "Course", "Status", "Created", "Failed"],
                   [[u["user_id"], u["name"], u["email"] or "–", u["course"] or "–",
                     "Active" if u["active"] else "Inactive", _stamp(u["created_at"]), u["failed_attempts"]]
                    for u in users],
                   widths=[110, 160, 210, 130, 80, 150, 60])
        self._reselect(self.users_table, keep)

    def _selected_uid(self, table: QTableWidget | None = None, msg=None) -> str | None:
        table = table or self.users_table
        row = table.currentRow()
        if row < 0 or table.item(row, 0) is None:
            self._say(msg or self.users_msg, "Select a row first.", "warn")
            return None
        return table.item(row, 0).text()

    def _enroll(self) -> None:
        uid = self._selected_uid()
        if not uid:
            return
        self._say(self.users_msg, "📸  Camera opening… look at it naturally for a few seconds.")
        self._run(lambda: self.service.enroll_face(uid),
                  lambda r: self._say(self.users_msg, ("✅  " if r.ok else "❌  ") + r.message,
                                      "ok" if r.ok else "bad"))

    def _reset_passcode(self) -> None:
        uid = self._selected_uid()
        if not uid:
            return

        def go():
            def done(res):
                if not res.ok:
                    self._say(self.users_msg, "❌  " + res.message, "bad")
                    return
                self._say(self.users_msg, f"✅  New passcode generated for {uid}.", "ok")
                tail = "It was also e-mailed to the user." if res.data.get("emailed") else "No e-mail on file."
                notice(self, "New passcode", f"Passcode for {uid}. Share it with the user. {tail}",
                       big=res.data["passcode"])
            self._run(lambda: self.service.reset_passcode(uid), done)
        ask(self, "Reset passcode?", f"Generate a new passcode for {uid}? The old one stops working.",
            "Reset", go)

    def _set_active(self, active: bool) -> None:
        uid = self._selected_uid()
        if not uid:
            return
        res = self.service.set_user_active(uid, active)
        self._say(self.users_msg, ("✅  " if res.ok else "❌  ") + res.message, "ok" if res.ok else "bad")
        self._load_users()

    def _delete_user(self) -> None:
        uid = self._selected_uid()
        if not uid:
            return

        def go():
            res = self.service.delete_user(uid)
            self._say(self.users_msg, ("✅  " if res.ok else "❌  ") + res.message, "ok" if res.ok else "bad")
            self._load_users()
        ask(self, "Delete user?", f"Permanently delete {uid} and their face data? This cannot be undone.",
            "Delete", go, danger=True)

    # ── tab: add user ─────────────────────────────────────────────────────────
    def _build_add(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setAlignment(Qt.AlignmentFlag.AlignCenter)
        card = surface()
        card.setFixedWidth(520)
        v = QVBoxLayout(card)
        v.setContentsMargins(34, 28, 34, 26)
        v.setSpacing(10)
        v.addWidget(label("Add a new user", 16, True))
        v.addWidget(label("A user ID and a 6-digit passcode are generated for them.", 9, color=P.DIM))
        v.addSpacing(6)
        self.add_name = line_edit("Full name")
        self.add_email = line_edit("E-mail address")
        self.add_email.textChanged.connect(self._email_hint)
        self.add_course = QComboBox()
        self.add_course.setFont(_font(10))
        self.add_course.setFixedHeight(40)
        self.add_course.setStyleSheet(combo_css())
        self.add_course.addItem("— Select course —")
        self.add_course.addItems(VALID_COURSES)
        for w in (self.add_name, self.add_email, self.add_course):
            v.addWidget(w)
        self.add_msg = self._status()
        v.addWidget(self.add_msg)
        self.add_btn = _pill("➕   Create user", dark=True)
        self.add_btn.setFixedHeight(46)
        self.add_btn.clicked.connect(self._do_add_user)
        v.addWidget(self.add_btn)
        lay.addWidget(card)
        return page

    def _email_hint(self, text: str) -> None:
        text = text.strip()
        border = P.LINE if not text else (P.GREEN if is_valid_email(text) else P.RED)
        self.add_email.setStyleSheet(
            f"QLineEdit{{background:{P.SOFT};color:{P.INK};border:1px solid {border};"
            f"border-radius:20px;padding:0 16px;}}"
            f"QLineEdit:focus{{border:1px solid {border if text else P.BLUE};background:{P.SURFACE};}}")

    def _do_add_user(self) -> None:
        name, email = self.add_name.text(), self.add_email.text()
        course = self.add_course.currentText() if self.add_course.currentIndex() > 0 else ""

        def done(res):
            if not res.ok:
                self._say(self.add_msg, "⚠  " + res.message, "bad")
                return
            self._say(self.add_msg, "")
            self.add_name.clear()
            self.add_email.clear()
            self.add_course.setCurrentIndex(0)
            notice(self, "User created",
                   f"User ID: {res.data['user_id']}\nShare this passcode with them. "
                   "Then enroll their face from the Users tab.", big=res.data["passcode"])
            self._go_tab(0)
        self._run(lambda: self.service.add_user(name, email, course), done, self.add_btn, "Creating…")

    # ── tab: login history ───────────────────────────────────────────────────
    def _build_history(self) -> QWidget:
        tb = QHBoxLayout()
        tb.setSpacing(8)
        self.hist_filter = line_edit("Filter by user ID", height=36)
        self.hist_filter.textChanged.connect(lambda _t: self._load_history())
        tb.addWidget(self.hist_filter, 1)
        tb.addWidget(self._toolbar_pill("🔄", self._load_history))
        tb.addWidget(self._toolbar_pill("🗑  Clear selected user", self._clear_hist_user, danger=True))
        tb.addWidget(self._toolbar_pill("🧹  Clear all", self._clear_hist_all, danger=True))
        card, v = self._table_card(tb)
        self.hist_table = QTableWidget()
        style_table(self.hist_table)
        v.addWidget(self.hist_table, 1)
        self.hist_msg = label("", 9, True, P.INK2)
        v.addWidget(self.hist_msg)
        return card

    def _load_history(self) -> None:
        rows = self.service.login_history(self.hist_filter.text())
        fill_table(self.hist_table, ["User ID", "Time", "Status"],
                   [[h["user_id"], _stamp(h["timestamp"]), h["status"]] for h in rows],
                   tags=["ok" if h["status"] == "SUCCESS" else "bad" for h in rows], widths=[170, 220, 120])

    def _clear_hist_user(self) -> None:
        uid = self._selected_uid(self.hist_table, self.hist_msg)
        if uid:
            ask(self, "Clear history?", f"Delete the whole login history of {uid}?", "Delete",
                lambda: self._after_clear(self.service.clear_login_history(uid), self._load_history,
                                          self.hist_msg), danger=True)

    def _clear_hist_all(self) -> None:
        ask(self, "Clear all history?", "Delete the login history of ALL users? This cannot be undone.",
            "Delete all", lambda: self._after_clear(self.service.clear_login_history(), self._load_history,
                                                   self.hist_msg), danger=True)

    def _after_clear(self, res, reload, msg) -> None:
        self._say(msg, ("✅  " if res.ok else "❌  ") + res.message, "ok" if res.ok else "bad")
        reload()

    # ── tab: gesture usage ───────────────────────────────────────────────────
    def _build_usage(self) -> QWidget:
        tb = QHBoxLayout()
        tb.setSpacing(8)
        tb.addWidget(label("Select a user to see their sessions", 9, color=P.DIM))
        tb.addStretch(1)
        tb.addWidget(self._toolbar_pill("🔄", self._load_usage))
        tb.addWidget(self._toolbar_pill("🗑  Clear selected user", self._clear_usage_user, danger=True))
        tb.addWidget(self._toolbar_pill("🧹  Clear all", self._clear_usage_all, danger=True))
        card, v = self._table_card(tb)
        self.usage_table = QTableWidget()
        style_table(self.usage_table)
        self.usage_table.setMaximumHeight(210)
        self.usage_table.itemSelectionChanged.connect(self._load_sessions)
        v.addWidget(self.usage_table)
        self.sessions_table = QTableWidget()
        style_table(self.sessions_table)
        v.addWidget(self.sessions_table, 1)
        self.usage_msg = label("", 9, True, P.INK2)
        v.addWidget(self.usage_msg)
        return card

    def _load_usage(self) -> None:
        keep = self._selected_uid(self.usage_table, self.usage_msg) if self.usage_table.currentRow() >= 0 else None
        stats = self.service.gesture_stats()
        self.usage_table.blockSignals(True)
        fill_table(self.usage_table, ["User ID", "Name", "Sessions", "Total time", "Avg session", "Last used"],
                   [[r["user_id"], r["name"], r["sessions"], _fmt_duration(r["total_seconds"]),
                     _fmt_duration(r["avg_seconds"]), _stamp(r["last_used"])] for r in stats],
                   widths=[110, 170, 80, 120, 120, 160])
        if keep:
            for r in range(self.usage_table.rowCount()):
                if self.usage_table.item(r, 0).text() == keep:
                    self.usage_table.selectRow(r)
        self.usage_table.blockSignals(False)
        self._load_sessions()

    def _load_sessions(self) -> None:
        row = self.usage_table.currentRow()
        uid = self.usage_table.item(row, 0).text() if row >= 0 and self.usage_table.item(row, 0) else None
        rows = self.service.gesture_sessions(uid)
        fill_table(self.sessions_table, ["User ID", "Started", "Stopped", "Duration"],
                   [[r["user_id"], _stamp(r["started_at"]),
                     _stamp(r["stopped_at"]) if r["stopped_at"] else "(did not end cleanly)",
                     _fmt_duration(r["duration"]) if r["stopped_at"] else "–"] for r in rows],
                   widths=[110, 170, 190, 110])

    def _clear_usage_user(self) -> None:
        uid = self._selected_uid(self.usage_table, self.usage_msg)
        if uid:
            ask(self, "Clear gesture history?", f"Delete all gesture sessions of {uid}?", "Delete",
                lambda: self._after_clear(self.service.clear_gesture_history(uid), self._load_usage,
                                          self.usage_msg), danger=True)

    def _clear_usage_all(self) -> None:
        ask(self, "Clear all gesture history?", "Delete the gesture history of ALL users?", "Delete all",
            lambda: self._after_clear(self.service.clear_gesture_history(), self._load_usage,
                                      self.usage_msg), danger=True)

    # ── tab: settings ────────────────────────────────────────────────────────
    def _settings_card(self, title: str, hint: str, fields: list[tuple[str, bool]], button: str, slot):
        card = surface()
        v = QVBoxLayout(card)
        v.setContentsMargins(24, 16, 24, 16)
        v.setSpacing(7)
        v.addWidget(label(title, 12, True))
        v.addWidget(label(hint, 9, color=P.DIM, wrap=True))
        edits = []
        for ph, pw in fields:
            e = line_edit(ph, password=pw)
            v.addWidget(e)
            edits.append(e)
        msg = label("", 9, True, P.INK2, wrap=True)
        msg.setMinimumHeight(22)
        v.addWidget(msg)
        btn = _pill(button, dark=True)
        btn.clicked.connect(lambda: slot(edits, msg, btn))
        v.addWidget(btn)
        return card, edits, msg

    def _build_settings(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setStyleSheet("QScrollArea{background:transparent;border:none;}"
                             "QScrollArea>QWidget>QWidget{background:transparent;}QScrollBar:vertical{width:6px;}")
        scroll.viewport().setAutoFillBackground(False)
        inner = QWidget()
        inner.setStyleSheet("background:transparent;")
        grid = QHBoxLayout(inner)
        grid.setSpacing(14)
        grid.setContentsMargins(0, 0, 8, 0)

        left = QVBoxLayout()
        left.setSpacing(14)
        pw, self.set_pw_fields, _ = self._settings_card(
            "Change my password", "Needs your current password. At least 8 characters, letters and digits.",
            [("Current password", True), ("New password", True), ("Confirm new password", True)],
            "Change password", self._do_change_pw)
        em, self.set_em_fields, _ = self._settings_card(
            "Change my e-mail", "One-time codes are sent to this address.",
            [("New e-mail address", False)], "Change e-mail", self._do_change_email)
        left.addWidget(pw)
        left.addWidget(em)
        left.addStretch(1)
        right = QVBoxLayout()
        ad, self.set_ad_fields, _ = self._settings_card(
            "Create another admin", "They must change this password the first time they sign in.",
            [("Admin ID", False), ("Full name", False), ("E-mail address", False), ("Initial password", True)],
            "Create admin", self._do_add_admin)
        right.addWidget(ad)
        right.addStretch(1)
        grid.addLayout(left, 1)
        grid.addLayout(right, 1)
        scroll.setWidget(inner)
        return scroll

    def _settings_done(self, edits, msg, res, clear: bool = True) -> None:
        self._say(msg, ("✅  " if res.ok else "⚠  ") + res.message, "ok" if res.ok else "bad")
        if res.ok and clear:
            for e in edits:
                e.clear()

    def _do_change_pw(self, edits, msg, btn) -> None:
        cur, new, conf = (e.text() for e in edits)
        self._run(lambda: self.service.change_password(cur, new, conf),
                  lambda r: self._settings_done(edits, msg, r), btn, "Saving…")

    def _do_change_email(self, edits, msg, btn) -> None:
        mail = edits[0].text()
        self._run(lambda: self.service.change_email(mail), lambda r: self._settings_done(edits, msg, r),
                  btn, "Saving…")

    def _do_add_admin(self, edits, msg, btn) -> None:
        a, n, e, p = (x.text() for x in edits)
        self._run(lambda: self.service.add_admin(a, n, e, p), lambda r: self._settings_done(edits, msg, r),
                  btn, "Creating…")

    # ── sign-out, idle lock, timers ──────────────────────────────────────────
    def _sign_out(self) -> None:
        self.service.sign_out()
        self._reset_forms()
        self._show_page(self.PAGE_LOGIN)

    def _reset_forms(self) -> None:
        for w in (self.login_pw, self.otp_code, self.force_new, self.force_conf, self.fg_otp, self.fg_new,
                  self.fg_conf, *self.set_pw_fields, *self.set_ad_fields):
            w.clear()
        self.close_sheet()
        for table in (self.users_table, self.hist_table, self.usage_table, self.sessions_table):
            table.setRowCount(0)                         # no user data left behind on screen

    def hideEvent(self, e):
        """Closing or hiding the window always signs the admin out."""
        if self.service.admin is not None or self.pages.currentIndex() != self.PAGE_LOGIN:
            self._sign_out()
        super().hideEvent(e)

    def eventFilter(self, obj: QObject, ev: QEvent) -> bool:
        if ev.type() in (QEvent.Type.MouseButtonPress, QEvent.Type.KeyPress, QEvent.Type.Wheel) and self.isVisible():
            self._last_activity = time.monotonic()
        return False

    def _on_tick(self) -> None:
        if self.pages.currentIndex() == self.PAGE_OTP:
            self._otp_left = max(0, self._otp_left - 1)
            self.otp_timer.setText("⏱  OTP expired — press Resend" if self._otp_left == 0
                                   else f"⏱  {self._otp_left}s remaining")
        self.idle_check(time.monotonic())

    def idle_check(self, now: float) -> bool:
        """Sign out after IDLE_LOCK_SECONDS of no input. Returns True if it locked."""
        if self.service.signed_in and now - self._last_activity > IDLE_LOCK_SECONDS:
            self._sign_out()
            self._say(self.login_msg, "🔒  Signed out after 10 minutes of inactivity.", "warn")
            return True
        return False

    def show_admin(self) -> None:
        self._last_activity = time.monotonic()
        self.show_window()

    def closeEvent(self, e):
        self._tick.stop()
        self.service.sign_out()
        try:
            QApplication.instance().removeEventFilter(self)
        except Exception:
            pass
        super().closeEvent(e)
