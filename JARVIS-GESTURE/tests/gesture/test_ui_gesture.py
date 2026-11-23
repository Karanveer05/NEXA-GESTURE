"""
Gesture Hub (ui_gesture.py) and its hook into Nexa's ChatController. Headless.
"""
import time

import pytest

import ui_chat
import ui_gesture
from gesture_suite import face_auth
from gesture_suite import gesture_actions as act
from gesture_suite import session as sess
from tests.gesture.test_session import FakeEngine


# ── pure helpers ─────────────────────────────────────────────────────────────

def test_describe_level_covers_every_level():
    texts = [ui_gesture.describe_level(l) for l in range(6)]
    assert "different person" in texts[0]                    # Off keeps the stranger check
    assert "instantly" in texts[5]
    assert len(set(texts)) == 6
    assert ui_gesture.describe_level(99) == texts[5] and ui_gesture.describe_level(-4) == texts[0]


def test_reference_rows_follow_the_mapping():
    rows = ui_gesture.reference_rows({})
    names = [r["name"] for r in rows]
    assert names[:5] == ["Mouse cursor", "Click", "Drag & drop", "Scroll", "Zoom"]
    assert len(rows) == 5 + len(act.TRIGGERS)
    assert not any(r["custom"] for r in rows)                # defaults are not "custom"
    rows = ui_gesture.reference_rows({"both_fists": "mute", "left_index_move": "none"})
    fists = [r for r in rows if r["name"] == "Both fists"][0]
    assert fists["custom"] and "Mute" in fists["desc"]
    left = [r for r in rows if r["name"].startswith("Left index")][0]
    assert left["custom"] and "Do nothing" in left["desc"]
    assert sum(r["custom"] for r in rows) == 2


# ── the window ───────────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def qapp():
    from PyQt6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def pump(app, ms=120):
    end = time.time() + ms / 1000
    while time.time() < end:
        app.processEvents()
        time.sleep(0.005)


def click_run(hub, app):
    """Start/Stop run on a worker thread now; click, then wait for the window to finish the action."""
    hub.run_btn.click()
    wait_until(app, lambda: not hub._starting and hub.run_btn.isEnabled())
    pump(app, 80)


def wait_until(app, cond, timeout=4.0):
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.01)
    app.processEvents()
    return cond()


class FakeCtl:
    def __init__(self):
        self.logs = []

    def _on_log(self, text):
        self.logs.append(text)


@pytest.fixture()
def hub(qapp, db, monkeypatch):
    FakeEngine.instances.clear()
    s = sess.GestureSession(engine_factory=FakeEngine)
    ctl = FakeCtl()
    h = ui_gesture.GestureHub(ctl, session=s)
    h.fake_ctl = ctl
    h.uid, _ = db.add_user("Asha Verma", "asha@example.org", "BCA")
    monkeypatch.setattr(face_auth, "verify_face", lambda timeout_sec=30: (True, h.uid))
    yield h
    h.close()


def sign_in(hub, app):
    hub.scan_btn.click()
    pump(app, 600)


def test_starts_on_the_sign_in_page(hub):
    assert hub.pages.currentIndex() == 0
    assert "Signed out" in hub.state_chip.text()


def test_face_scan_opens_the_dashboard(hub, qapp):
    sign_in(hub, qapp)
    assert hub.pages.currentIndex() == 1
    assert hub.user_name.text() == "Asha Verma" and hub.avatar.text() == "AV"
    assert hub.session.signed_in
    assert hub.scan_btn.isEnabled()


def test_failed_scan_stays_on_sign_in_and_explains(hub, qapp, monkeypatch):
    monkeypatch.setattr(face_auth, "verify_face",
                        lambda timeout_sec=30: (False, "Liveness check failed – blink once."))
    sign_in(hub, qapp)
    assert hub.pages.currentIndex() == 0
    assert "Liveness" in hub.signin_status.text() and "❌" in hub.signin_status.text()
    assert hub.scan_btn.isEnabled()


def test_start_hides_the_hub_and_runs_gestures(hub, qapp):
    sign_in(hub, qapp)
    hub.show(); pump(qapp)
    click_run(hub, qapp)
    assert hub.session.is_running() and not hub.isVisible()
    assert any("Gesture control is ON" in l for l in hub.fake_ctl.logs)
    hub.show(); hub._sync()
    assert "Stop" in hub.run_btn.text() and "Running" in hub.state_chip.text()
    click_run(hub, qapp)                          # now it stops
    assert not hub.session.is_running() and "Start" in hub.run_btn.text()


def test_slider_saves_and_updates_description(hub, qapp, db):
    sign_in(hub, qapp)
    hub.slider.setValue(0)
    assert db.get_user_setting(hub.uid, "gaze_level") == "0"
    assert "Off" in hub.level_chip.text() and "different person" in hub.level_desc.text()
    hub.slider.setValue(5)
    assert db.get_user_setting(hub.uid, "gaze_level") == "5"


def test_speed_slider_saves_and_updates_the_label(hub, qapp, db):
    sign_in(hub, qapp)
    assert hub.speed_slider.value() == 1 and hub.speed_chip.text() == "Normal"
    hub.speed_slider.setValue(3)
    assert db.get_user_setting(hub.uid, "cursor_speed") == "3"
    assert hub.speed_chip.text() == "Turbo"


def test_speed_slider_changes_a_running_session_live(hub, qapp):
    sign_in(hub, qapp)
    hub.show(); click_run(hub, qapp)
    hub.speed_slider.setValue(2)
    assert FakeEngine.instances[-1].speeds[-1] == 2


def test_slider_changes_a_running_session_live(hub, qapp):
    sign_in(hub, qapp)
    hub.show(); click_run(hub, qapp)
    hub.slider.setValue(4)
    assert FakeEngine.instances[-1].levels[-1] == 4


def test_identity_lock_switch_persists_and_disables_slider(hub, qapp, db):
    sign_in(hub, qapp)
    hub.lock_switch.click()
    assert db.get_user_setting(hub.uid, "face_lock") == "0"
    assert not hub.slider.isEnabled()
    assert "never pause" in hub.level_desc.text()
    hub.lock_switch.click()
    assert hub.slider.isEnabled() and db.get_user_setting(hub.uid, "face_lock") == "1"


def test_customize_sheet_saves_a_mapping(hub, qapp, db):
    from PyQt6.QtWidgets import QComboBox, QPushButton
    sign_in(hub, qapp)
    hub._open_mapping(); pump(qapp)
    combos = hub._sheet.findChildren(QComboBox)
    assert len(combos) == len(act.TRIGGERS)
    combos[0].setCurrentIndex([a for a in act.actions_for("both_fists")].index("mute"))
    hub._sheet.findChildren(QPushButton)[-1].click(); pump(qapp)      # Save
    assert db.get_user_json(hub.uid, "gesture_map")["both_fists"] == "mute"
    assert hub._sheet is None
    custom = [r for r in ui_gesture.reference_rows(hub.session.mapping) if r["custom"]]
    assert [r["name"] for r in custom] == ["Both fists"]


def test_customize_cancel_changes_nothing(hub, qapp, db):
    from PyQt6.QtWidgets import QComboBox, QPushButton
    sign_in(hub, qapp)
    hub._open_mapping(); pump(qapp)
    hub._sheet.findChildren(QComboBox)[0].setCurrentIndex(3)
    cancel = [b for b in hub._sheet.findChildren(QPushButton) if b.text() == "Cancel"][0]
    cancel.click(); pump(qapp)
    assert db.get_user_json(hub.uid, "gesture_map") is None


def test_sign_out_returns_to_sign_in_and_stops(hub, qapp):
    sign_in(hub, qapp)
    hub.show(); click_run(hub, qapp)
    hub.show(); hub._sign_out(); pump(qapp)
    assert hub.pages.currentIndex() == 0 and not hub.session.is_running()


def test_engine_camera_error_brings_the_hub_back(hub, qapp):
    sign_in(hub, qapp)
    hub.show(); click_run(hub, qapp)
    assert not hub.isVisible()
    FakeEngine.instances[-1].on_error("No working camera found.")
    pump(qapp, 300)
    assert hub.isVisible() and "No working camera" in hub.run_msg.text()


def test_voice_started_gestures_are_reflected(hub, qapp):
    """Gestures started by the plugin (not the button) update the open window."""
    sign_in(hub, qapp)
    hub.show()
    hub.session.start(); pump(qapp, 300)
    assert "Stop" in hub.run_btn.text()
    hub.session.stop(); pump(qapp, 300)
    assert "Start" in hub.run_btn.text()


# ── hook into Nexa itself ──────────────────────────────────────────────────

@pytest.fixture(scope="module")
def nexa(qapp, tmp_path_factory):
    tmp = tmp_path_factory.mktemp("nexa")
    ui_chat.CHATS_FILE = tmp / "chats.json"
    ui_chat.STATE_FILE = tmp / "ui_state.json"
    from ui import NexaUI
    u = NexaUI("face.png")
    yield u
    u._win.robot.hide()


def test_chat_window_has_a_gesture_button(nexa):
    assert nexa._win.chat.btn_gest.toolTip().lower().startswith("gesture control")


def test_open_gesture_hub_through_nexa(nexa, qapp, db):
    nexa.open_gesture_hub(); pump(qapp, 400)
    hub = nexa._win._gesture_hub
    assert hub is not None and hub.isVisible() and hub.ctl is nexa._win
    nexa.hide_gesture_hub(); pump(qapp)
    assert not hub.isVisible()
    hub.close()


def test_hub_is_rebuilt_when_the_theme_changes(nexa, qapp, db):
    was_dark = ui_chat.P.DARK
    try:
        nexa.open_gesture_hub(); pump(qapp, 300)
        first = nexa._win._gesture_hub
        ui_chat.P.apply(not was_dark)
        nexa.open_gesture_hub(); pump(qapp, 300)
        second = nexa._win._gesture_hub
        assert second is not first and second.built_dark == (not was_dark)
        second.close()
    finally:
        ui_chat.P.apply(was_dark)


# ── rendering safety ─────────────────────────────────────────────────────────

def test_no_graphics_effects_inside_the_translucent_window(hub, qapp):
    """
    Regression: QGraphicsDropShadowEffects on the card and the inner cards made Windows repaint the
    translucent window badly (stale 'Signed out' header, cut-off cards after the page switch). The
    shadow is painted by hand instead, so no widget in the hub may carry an effect.
    """
    from PyQt6.QtWidgets import QWidget
    sign_in(hub, qapp)
    offenders = [w.objectName() or type(w).__name__ for w in [hub.card] + hub.findChildren(QWidget)
                 if w.graphicsEffect() is not None]
    assert offenders == []


def test_header_follows_the_page_after_signing_in(hub, qapp):
    assert "Signed out" in hub.state_chip.text()
    sign_in(hub, qapp)
    assert "Signed in as Asha Verma" in hub.subtitle.text() and "Off" in hub.state_chip.text()
    hub.session.sign_out(); pump(qapp)
    assert "Signed out" in hub.state_chip.text() and hub.pages.currentIndex() == 0
