"""
Admin dashboard window (ui_admin.py), driven like a person would: typing into fields and
clicking buttons. Headless. The e-mail is replaced by a recorder; the camera is never used.
"""
import time
from pathlib import Path

import pytest
from PyQt6.QtWidgets import QPushButton, QWidget

import ui_admin
from gesture_suite import admin_service as adm
from gesture_suite import app_config
from gesture_suite.otp import otp_manager
from tests.gesture.test_admin_service import Mail


@pytest.fixture(scope="module")
def qapp():
    from PyQt6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def wait_for(app, cond, timeout=4.0):
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.01)
    app.processEvents()
    return cond()


def pump(app, ms=150):
    wait_for(app, lambda: False, ms / 1000)


@pytest.fixture()
def mail(monkeypatch):
    m = Mail()
    monkeypatch.setattr(otp_manager, "send_email", m)
    otp_manager._store.clear()
    return m


@pytest.fixture()
def boss(db):
    db.add_admin("boss", "Bea Boss", "boss@example.org", "tmp-Pass123")
    db.change_admin_password("boss", "BossPass123")
    return "boss", "BossPass123"


@pytest.fixture()
def hub(qapp, db, mail):
    h = ui_admin.AdminHub(None, service=adm.AdminService())
    h.mail = mail
    yield h
    h.close()


def log_in(hub, app, creds, expect_dashboard=True):
    hub.login_id.setText(creds[0])
    hub.login_pw.setText(creds[1])
    hub.login_btn.click()
    assert wait_for(app, lambda: hub.pages.currentIndex() == hub.PAGE_OTP)
    hub.otp_code.setText(hub.mail.sent[-1][1])
    hub.otp_btn.click()
    if expect_dashboard:
        assert wait_for(app, lambda: hub.pages.currentIndex() == hub.PAGE_DASH)


def button(widget, text):
    """The VISIBLE button containing `text` (several tabs share names such as 'Clear all')."""
    found = [b for b in widget.findChildren(QPushButton) if text in b.text() and b.isVisibleTo(widget)]
    assert found, f"no visible button containing {text!r}"
    return found[0]


def click_when_ready(app, widget, text):
    """Buttons are disabled (and renamed 'Creating…') while a background job runs; wait for it."""
    def ready():
        return any(text in b.text() and b.isVisibleTo(widget) and b.isEnabled()
                   for b in widget.findChildren(QPushButton))
    assert wait_for(app, ready), f"button {text!r} never became ready"
    button(widget, text).click()


def confirm_sheet(hub, text):
    """Click the confirm button of the sheet currently shown."""
    assert hub._sheet is not None, "no sheet is open"
    button(hub._sheet, text).click()


# ── sign-in ──────────────────────────────────────────────────────────────────

def test_starts_signed_out(hub):
    assert hub.pages.currentIndex() == hub.PAGE_LOGIN
    assert "Signed out" in hub.state_chip.text() and hub.signout_btn.isHidden()


def test_wrong_password_shows_an_error_and_stays_out(hub, qapp, boss):
    hub.login_id.setText("boss"); hub.login_pw.setText("nope"); hub.login_btn.click()
    assert wait_for(qapp, lambda: "❌" in hub.login_msg.text())
    assert hub.pages.currentIndex() == hub.PAGE_LOGIN and hub.login_pw.text() == ""
    assert hub.login_btn.isEnabled()


def test_full_sign_in_opens_the_dashboard(hub, qapp, boss):
    log_in(hub, qapp, boss)
    assert hub.service.signed_in and "Bea Boss" in hub.subtitle.text()
    assert "Admin" in hub.state_chip.text() and not hub.signout_btn.isHidden() or hub.signout_btn.isVisibleTo(hub)
    assert hub.mail.sent[-1][0] == "boss@example.org"
    assert len(hub.tab_buttons) == 5 and hub.tab_buttons[0].isChecked()


def test_wrong_otp_is_rejected_and_the_dashboard_stays_closed(hub, qapp, boss):
    hub.login_id.setText("boss"); hub.login_pw.setText(boss[1]); hub.login_btn.click()
    assert wait_for(qapp, lambda: hub.pages.currentIndex() == hub.PAGE_OTP)
    hub.otp_code.setText("000000"); hub.otp_btn.click()
    assert wait_for(qapp, lambda: "❌" in hub.otp_msg.text())
    assert hub.pages.currentIndex() == hub.PAGE_OTP and not hub.service.signed_in


def test_email_failure_never_shows_the_otp_for_a_real_admin(hub, qapp, boss):
    hub.mail.fail = True
    hub.login_id.setText("boss"); hub.login_pw.setText(boss[1]); hub.login_btn.click()
    assert wait_for(qapp, lambda: "❌" in hub.login_msg.text())
    assert hub.pages.currentIndex() == hub.PAGE_LOGIN
    assert "OTP:" not in hub.login_msg.text() and "OTP:" not in hub.otp_msg.text()


def test_resend_cooldown_message(hub, qapp, boss):
    hub.login_id.setText("boss"); hub.login_pw.setText(boss[1]); hub.login_btn.click()
    assert wait_for(qapp, lambda: hub.pages.currentIndex() == hub.PAGE_OTP)
    hub.resend_btn.click()
    assert wait_for(qapp, lambda: "wait" in hub.otp_msg.text().lower())
    assert len(hub.mail.sent) == 1


def test_first_run_admin_must_choose_a_new_password(hub, qapp, db):
    temp = [l for l in Path(db.FIRST_RUN_FILE).read_text().splitlines() if "Password" in l][0].split(": ")[1].strip()
    hub.mail.fail = True                                         # fresh install: no real e-mail yet
    hub.login_id.setText(db.DEFAULT_ADMIN_ID); hub.login_pw.setText(temp); hub.login_btn.click()
    assert wait_for(qapp, lambda: hub.pages.currentIndex() == hub.PAGE_OTP)
    assert "Developer mode" in hub.otp_msg.text()                # bootstrap: OTP shown on screen
    hub.otp_code.setText(hub.otp_msg.text().split(": ")[-1].strip()); hub.otp_btn.click()
    assert wait_for(qapp, lambda: hub.pages.currentIndex() == hub.PAGE_FORCE)
    assert not hub.service.signed_in
    hub.force_new.setText("weak"); hub.force_conf.setText("weak"); hub.force_btn.click()
    assert wait_for(qapp, lambda: "❌" in hub.force_msg.text())
    assert hub.pages.currentIndex() == hub.PAGE_FORCE
    hub.force_new.setText("Gesture2026"); hub.force_conf.setText("Gesture2026"); hub.force_btn.click()
    assert wait_for(qapp, lambda: hub.pages.currentIndex() == hub.PAGE_DASH)
    assert not db.needs_password_change(db.DEFAULT_ADMIN_ID)


def test_sign_in_page_tells_a_new_person_the_first_run_login(hub, qapp, db):
    admin_id, password = db.first_run_credentials()
    hub._show_page(hub.PAGE_LOGIN)
    assert not hub.first_run_note.isHidden()
    assert admin_id in hub.first_run_note.text() and password in hub.first_run_note.text()
    assert hub.login_id.text() == admin_id                       # the ID is already filled in
    assert hub.login_pw.text() == ""                             # the password is never pre-typed


def test_first_run_note_disappears_once_the_password_is_changed(hub, qapp, db):
    db.change_admin_password(db.DEFAULT_ADMIN_ID, "Gesture2026")
    hub._show_page(hub.PAGE_LOGIN)
    assert hub.first_run_note.isHidden()


def test_forgot_password_flow(hub, qapp, boss, db):
    button(hub, "Forgot password").click()
    assert hub.pages.currentIndex() == hub.PAGE_FORGOT1
    hub.fg_id.setText("boss"); hub.fg1_btn.click()
    assert wait_for(qapp, lambda: hub.pages.currentIndex() == hub.PAGE_FORGOT2)
    hub.fg_otp.setText(hub.mail.sent[-1][1]); hub.fg_new.setText("Another12345"); hub.fg_conf.setText("Another12345")
    hub.fg2_btn.click()
    assert wait_for(qapp, lambda: hub.pages.currentIndex() == hub.PAGE_LOGIN)
    assert "Password changed" in hub.login_msg.text() and hub.login_id.text() == "boss"
    assert db.verify_admin("boss", "Another12345")[0]
    assert not hub.service.signed_in


# ── dashboard: users ─────────────────────────────────────────────────────────

def add_user_via_ui(hub, app, name="Asha Verma", email="asha@example.org", course="BCA"):
    hub._go_tab(1)
    hub.add_name.setText(name); hub.add_email.setText(email)
    hub.add_course.setCurrentIndex(hub.add_course.findText(course))
    hub.add_btn.click()
    assert wait_for(app, lambda: hub._sheet is not None)


def test_add_user_shows_the_passcode_and_lists_the_user(hub, qapp, boss, db):
    log_in(hub, qapp, boss)
    add_user_via_ui(hub, qapp)
    from PyQt6.QtWidgets import QLabel
    big = [l.text() for l in hub._sheet.findChildren(QLabel) if l.text().isdigit() and len(l.text()) == 6]
    assert big and db.verify_user("GES2026001", big[0])[0]
    button(hub._sheet, "OK").click()
    assert hub.tabs.currentIndex() == 0
    assert wait_for(qapp, lambda: hub.users_table.rowCount() == 1)
    assert hub.users_table.item(0, 1).text() == "Asha Verma"


def test_add_user_validation_messages(hub, qapp, boss):
    log_in(hub, qapp, boss)
    hub._go_tab(1)
    hub.add_name.setText("Asha"); hub.add_email.setText("not-an-email"); hub.add_btn.click()
    assert wait_for(qapp, lambda: "⚠" in hub.add_msg.text())
    assert hub._sheet is None and hub.users_table.rowCount() == 0


def test_search_deactivate_and_delete_with_confirmation(hub, qapp, boss, db):
    log_in(hub, qapp, boss)
    add_user_via_ui(hub, qapp, "Asha Verma", "asha@example.org", "BCA"); button(hub._sheet, "OK").click()
    add_user_via_ui(hub, qapp, "Ravi Kumar", "ravi@example.org", "MCA"); button(hub._sheet, "OK").click()
    wait_for(qapp, lambda: hub.users_table.rowCount() == 2)

    hub.user_search.setText("ravi")
    assert wait_for(qapp, lambda: hub.users_table.rowCount() == 1)
    hub.users_table.selectRow(0)
    button(hub, "Deactivate").click()
    assert db.get_user("GES2026002")["active"] == 0 and "deactivated" in hub.users_msg.text()

    button(hub, "Activate").click()
    assert db.get_user("GES2026002")["active"] == 1

    button(hub, "Delete").click()                                  # asks first
    assert hub._sheet is not None and db.get_user("GES2026002") is not None
    confirm_sheet(hub, "Cancel")
    assert db.get_user("GES2026002") is not None                   # cancelled: still there
    button(hub, "Delete").click()
    confirm_sheet(hub, "Delete")
    assert db.get_user("GES2026002") is None and hub.users_table.rowCount() == 0


def test_actions_without_a_selection_ask_for_one(hub, qapp, boss):
    log_in(hub, qapp, boss)
    button(hub, "Delete").click()
    assert "Select a row" in hub.users_msg.text() and hub._sheet is None


def test_reset_passcode_shows_the_new_passcode(hub, qapp, boss, db):
    log_in(hub, qapp, boss)
    add_user_via_ui(hub, qapp); button(hub._sheet, "OK").click()
    wait_for(qapp, lambda: hub.users_table.rowCount() == 1)
    old = db.get_user("GES2026001")["passcode_hash"]
    hub.users_table.selectRow(0)
    button(hub, "Reset passcode").click()
    confirm_sheet(hub, "Reset")
    assert wait_for(qapp, lambda: db.get_user("GES2026001")["passcode_hash"] != old)
    assert wait_for(qapp, lambda: hub._sheet is not None)


# ── dashboard: history, usage, settings ──────────────────────────────────────

def test_history_tab_lists_and_clears(hub, qapp, boss, db):
    log_in(hub, qapp, boss)
    db.log_login("GES2026001", "FAIL")
    hub._go_tab(2)
    assert hub.hist_table.rowCount() >= 2
    statuses = {hub.hist_table.item(r, 2).text() for r in range(hub.hist_table.rowCount())}
    assert {"SUCCESS", "FAIL"} <= statuses
    hub.hist_filter.setText("GES2026001")
    assert wait_for(qapp, lambda: hub.hist_table.rowCount() == 1)
    hub.hist_filter.setText("")
    button(hub, "Clear all").click()
    confirm_sheet(hub, "Delete all")
    assert db.get_login_history() == [] and hub.hist_table.rowCount() == 0


def test_gesture_usage_tab(hub, qapp, boss, db):
    log_in(hub, qapp, boss)
    uid, _ = db.add_user("Asha", "asha@example.org", "BCA")
    rid = db.log_gesture_start(uid); db.log_gesture_stop(rid, "2026-01-01T10:00:00")
    hub._go_tab(3)
    assert hub.usage_table.rowCount() == 1 and hub.sessions_table.rowCount() == 1
    hub.usage_table.selectRow(0)
    pump(qapp)
    assert hub.sessions_table.rowCount() == 1
    button(hub, "Clear all").click()
    confirm_sheet(hub, "Delete all")
    assert hub.usage_table.rowCount() == 0 and db.get_gesture_stats() == []


def test_settings_change_email_and_add_admin(hub, qapp, boss, db):
    log_in(hub, qapp, boss)
    hub._go_tab(4)
    hub.set_em_fields[0].setText("new@example.org")
    button(hub, "Change e-mail").click()
    assert wait_for(qapp, lambda: db.get_user("boss")["email"] == "new@example.org")

    a, n, e, p = hub.set_ad_fields
    a.setText("nina"); n.setText("Nina"); e.setText("nina@example.org"); p.setText("Gesture2026")
    button(hub, "Create admin").click()
    assert wait_for(qapp, lambda: db.get_user("nina") is not None)
    assert db.needs_password_change("nina")
    assert wait_for(qapp, lambda: a.text() == "")                  # the finished job clears the form
    a.setText("nina"); n.setText("Nina"); e.setText("nina@example.org"); p.setText("Gesture2026")
    click_when_ready(qapp, hub, "Create admin")
    from PyQt6.QtWidgets import QLabel
    assert wait_for(qapp, lambda: any("already exists" in l.text() for l in hub.findChildren(QLabel)))


def test_settings_change_password_needs_the_current_one(hub, qapp, boss, db):
    log_in(hub, qapp, boss)
    hub._go_tab(4)
    cur, new, conf = hub.set_pw_fields
    cur.setText("wrong"); new.setText("NewPass12345"); conf.setText("NewPass12345")
    button(hub, "Change password").click()
    pump(qapp, 600)
    assert db.verify_admin("boss", "BossPass123")[0]
    cur.setText("BossPass123")
    button(hub, "Change password").click()
    assert wait_for(qapp, lambda: db.verify_admin("boss", "NewPass12345")[0])


# ── security behaviour of the window ─────────────────────────────────────────

def test_sign_out_button_returns_to_login_and_clears_the_screen(hub, qapp, boss, db):
    log_in(hub, qapp, boss)
    db.add_user("Asha", "asha@example.org", "BCA")
    hub._go_tab(0)
    assert hub.users_table.rowCount() == 1
    hub.signout_btn.click()
    assert hub.pages.currentIndex() == hub.PAGE_LOGIN and not hub.service.signed_in
    assert hub.users_table.rowCount() == 0 and hub.login_pw.text() == ""


def test_hiding_the_window_signs_the_admin_out(hub, qapp, boss):
    hub.show_admin()
    log_in(hub, qapp, boss)
    hub.hide(); pump(qapp)
    assert not hub.service.signed_in and hub.pages.currentIndex() == hub.PAGE_LOGIN


def test_idle_lock(hub, qapp, boss):
    log_in(hub, qapp, boss)
    assert hub.idle_check(hub._last_activity + 5) is False and hub.service.signed_in
    assert hub.idle_check(hub._last_activity + ui_admin.IDLE_LOCK_SECONDS + 1) is True
    assert not hub.service.signed_in and "inactivity" in hub.login_msg.text()


def test_otp_countdown_runs_and_expires(hub, qapp, boss):
    hub.login_id.setText("boss"); hub.login_pw.setText(boss[1]); hub.login_btn.click()
    assert wait_for(qapp, lambda: hub.pages.currentIndex() == hub.PAGE_OTP)
    hub._otp_left = 2
    hub._on_tick(); assert "1s" in hub.otp_timer.text()
    hub._on_tick(); assert "expired" in hub.otp_timer.text()


def test_no_graphics_effects_anywhere(hub, qapp, boss):
    """Same rendering rule as the Gesture Hub (see ui_kit): effects break repainting on Windows."""
    log_in(hub, qapp, boss)
    for n in range(5):
        hub._go_tab(n)
    add_user_via_ui(hub, qapp)
    offenders = [w.objectName() or type(w).__name__ for w in [hub.card] + hub.findChildren(QWidget)
                 if w.graphicsEffect() is not None and w is not hub._sheet]
    # the confirmation/notice sheet is the one place Nexa's own _Sheet adds a shadow
    assert offenders == []


# ── hook into Nexa ─────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def nexa(qapp, tmp_path_factory):
    import ui_chat
    tmp = tmp_path_factory.mktemp("nexa_admin")
    ui_chat.CHATS_FILE = tmp / "chats.json"
    ui_chat.STATE_FILE = tmp / "ui_state.json"
    from ui import NexaUI
    u = NexaUI("face.png")
    yield u
    u._win.robot.hide()


def test_rail_has_an_admin_button(nexa):
    assert "admin" in nexa._win.chat.btn_admin.toolTip().lower()


def test_open_admin_through_nexa_and_hide(nexa, qapp, db):
    nexa.open_admin_hub(); pump(qapp, 400)
    hub = nexa._win._admin_hub
    assert hub is not None and hub.isVisible() and hub.ctl is nexa._win
    assert hub.pages.currentIndex() == hub.PAGE_LOGIN
    nexa._win.hide_admin_hub(); pump(qapp)
    assert not hub.isVisible()
    hub.close()


def test_admin_window_is_rebuilt_when_the_theme_changes(nexa, qapp, db):
    import ui_chat
    was = ui_chat.P.DARK
    try:
        nexa.open_admin_hub(); pump(qapp, 300)
        first = nexa._win._admin_hub
        ui_chat.P.apply(not was)
        nexa.open_admin_hub(); pump(qapp, 300)
        second = nexa._win._admin_hub
        assert second is not first and second.built_dark == (not was)
        second.close()
    finally:
        ui_chat.P.apply(was)
