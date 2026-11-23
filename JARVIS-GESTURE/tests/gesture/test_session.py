from types import SimpleNamespace

import pytest

from gesture_suite import session as sess
from gesture_suite import face_auth
from gesture_suite import gesture_actions as act


class FakeEngine:
    instances = []

    def __init__(self, **kw):
        self.kw = kw
        self.running = False
        self._alive = False
        self.levels, self.maps, self.speeds = [], [], []
        FakeEngine.instances.append(self)

    def start(self, on_error=None):
        self.running = self._alive = True
        self.on_error = on_error

    def stop(self):
        self.running = self._alive = False

    def is_alive(self):
        return self._alive

    def set_gaze_sensitivity(self, lvl):
        self.levels.append(lvl)

    def set_mapping(self, m):
        self.maps.append(m)

    def set_cursor_speed(self, speed):
        self.speeds.append(speed)


@pytest.fixture()
def s(db):
    FakeEngine.instances.clear()
    return sess.GestureSession(engine_factory=FakeEngine)


@pytest.fixture()
def asha(db):
    uid, _ = db.add_user("Asha", "asha@example.org", "BCA")
    return uid


def sign_in(monkeypatch, s, uid):
    monkeypatch.setattr(face_auth, "verify_face", lambda timeout_sec=30: (True, uid))
    return s.sign_in_with_face()


# ── parsing spoken levels ────────────────────────────────────────────────────

@pytest.mark.parametrize("text,level", [
    ("off", 0), ("turn it off", 0), ("never", 0), (0, 0), ("0", 0),
    ("very relaxed", 1), ("relaxed", 2), ("balanced", 3), ("normal", 3), ("medium", 3),
    ("strict", 4), ("very strict", 5), ("maximum", 5), ("level 4", 4), (5, 5), (7, 5), (-2, 0),
])
def test_parse_level(text, level):
    assert sess.parse_level(text) == level


@pytest.mark.parametrize("text", ["", None, "banana", "sideways"])
def test_parse_level_unclear(text):
    assert sess.parse_level(text) is None


# ── sign in ──────────────────────────────────────────────────────────────────

def test_cannot_start_without_signing_in(s):
    ok, msg = s.start()
    assert not ok and "sign in" in msg.lower()
    assert FakeEngine.instances == []


def test_face_sign_in_success_logs_and_loads_settings(s, db, asha, monkeypatch):
    db.set_user_setting(asha, "gaze_level", 5)
    db.set_user_setting(asha, "face_lock", "0")
    db.set_user_json(asha, "gesture_map", {"both_fists": "mute"})
    ok, msg = sign_in(monkeypatch, s, asha)
    assert ok and "Asha" in msg
    assert s.signed_in and s.gaze_level == 5 and s.face_lock is False
    assert s.mapping["both_fists"] == "mute"
    assert db.get_login_history(asha)[0]["status"] == "SUCCESS"


def test_failed_face_scan_signs_nobody_in(s, monkeypatch):
    monkeypatch.setattr(face_auth, "verify_face",
                        lambda timeout_sec=30: (False, "Liveness check failed – blink once."))
    ok, msg = s.sign_in_with_face()
    assert not ok and "liveness" in msg.lower() and not s.signed_in


def test_camera_exception_is_reported_not_raised(s, monkeypatch):
    def boom(timeout_sec=30):
        raise RuntimeError("camera busy")
    monkeypatch.setattr(face_auth, "verify_face", boom)
    ok, msg = s.sign_in_with_face()
    assert not ok and "camera busy" in msg


def test_deactivated_account_cannot_sign_in(s, db, asha, monkeypatch):
    db.deactivate_user(asha)
    ok, msg = sign_in(monkeypatch, s, asha)
    assert not ok and "deactivated" in msg.lower() and not s.signed_in
    assert db.get_login_history(asha)[0]["status"] == "FAIL"


def test_face_matching_an_admin_is_refused(s, db, monkeypatch):
    ok, msg = sign_in(monkeypatch, s, db.DEFAULT_ADMIN_ID)
    assert not ok and not s.signed_in


def test_face_with_no_account_record(s, monkeypatch):
    ok, msg = sign_in(monkeypatch, s, "GHOST")
    assert not ok and "re-create" in msg.lower()


# ── running ──────────────────────────────────────────────────────────────────

def test_start_passes_saved_settings_to_engine(s, db, asha, monkeypatch):
    db.set_user_setting(asha, "gaze_level", 1)
    sign_in(monkeypatch, s, asha)
    ok, _ = s.start()
    assert ok and s.is_running()
    kw = FakeEngine.instances[-1].kw
    assert kw["user_id"] == asha and kw["gaze_level"] == 1 and kw["face_lock"] is True


def test_start_twice_does_not_create_two_engines(s, asha, monkeypatch):
    sign_in(monkeypatch, s, asha)
    s.start(); ok, msg = s.start()
    assert ok and "already" in msg.lower() and len(FakeEngine.instances) == 1


def test_stop_and_sign_out_stop_the_engine(s, asha, monkeypatch):
    sign_in(monkeypatch, s, asha)
    s.start(); eng = FakeEngine.instances[-1]
    s.stop()
    assert not eng.running and not s.is_running()
    s.start(); eng2 = FakeEngine.instances[-1]
    s.sign_out()
    assert not eng2.running and not s.signed_in
    ok, _ = s.start()
    assert not ok                                   # signed out → voice cannot restart it


def test_engine_that_dies_by_itself_is_noticed(s, asha, monkeypatch):
    events = []
    s.add_listener(lambda e, p=None: events.append(e))
    sign_in(monkeypatch, s, asha)
    s.start()
    FakeEngine.instances[-1]._alive = False         # e.g. user pressed ESC in the camera window
    assert s.refresh() is False
    assert "stopped" in events and not s.is_running()


def test_engine_error_is_remembered_and_broadcast(s, asha, monkeypatch):
    events = []
    s.add_listener(lambda e, p=None: events.append((e, p)))
    sign_in(monkeypatch, s, asha)
    s.start()
    FakeEngine.instances[-1].on_error("No working camera found.")
    assert s.last_error == "No working camera found."
    assert ("error", "No working camera found.") in events


# ── settings persist + apply live ────────────────────────────────────────────

def test_settings_persist_and_apply_live(s, db, asha, monkeypatch):
    sign_in(monkeypatch, s, asha)
    s.start(); eng = FakeEngine.instances[-1]
    assert s.set_gaze_level("very strict")
    assert eng.levels == [5] and db.get_user_setting(asha, "gaze_level") == "5"
    s.set_mapping({"both_fists": "mute", "junk": "x"})
    assert eng.maps[-1]["both_fists"] == "mute" and "junk" not in eng.maps[-1]
    assert db.get_user_json(asha, "gesture_map")["both_fists"] == "mute"
    s.set_face_lock(False)
    assert db.get_user_setting(asha, "face_lock") == "0"
    assert not s.set_gaze_level("banana")           # unclear words change nothing
    assert s.gaze_level == 5


def test_settings_survive_sign_out_and_back_in(s, db, asha, monkeypatch):
    sign_in(monkeypatch, s, asha)
    s.set_gaze_level(0); s.set_mapping({"left_pinky_touch": "show_desktop"})
    s.sign_out()
    s2 = sess.GestureSession(engine_factory=FakeEngine)
    sign_in(monkeypatch, s2, asha)
    assert s2.gaze_level == 0 and s2.mapping["left_pinky_touch"] == "show_desktop"


@pytest.mark.parametrize("text,speed", [
    ("normal", 1), ("slow", 1), ("fast", 2), ("faster", 2), ("turbo", 3), ("very fast", 3),
    ("fastest", 3), ("max", 3), ("level 2", 2), (3, 3), (9, 3), (0, 1),
])
def test_parse_speed(text, speed):
    assert sess.parse_speed(text) == speed


@pytest.mark.parametrize("text", ["", None, "banana", "sideways"])
def test_parse_speed_unclear(text):
    assert sess.parse_speed(text) is None


def test_cursor_speed_persists_applies_live_and_reaches_the_engine(s, db, asha, monkeypatch):
    sign_in(monkeypatch, s, asha)
    assert s.cursor_speed == 1                          # Normal until the user changes it
    s.start(); eng = FakeEngine.instances[-1]
    assert eng.kw["cursor_speed"] == 1
    assert s.set_cursor_speed("turbo")
    assert eng.speeds == [3] and db.get_user_setting(asha, "cursor_speed") == "3"
    assert not s.set_cursor_speed("banana")             # unclear words change nothing
    assert s.cursor_speed == 3
    s.sign_out()
    s2 = sess.GestureSession(engine_factory=FakeEngine)
    sign_in(monkeypatch, s2, asha)
    assert s2.cursor_speed == 3                         # remembered between sessions
    s2.start()
    assert FakeEngine.instances[-1].kw["cursor_speed"] == 3


def test_status_text(s, asha, monkeypatch):
    assert "nobody" in s.status_text().lower()
    sign_in(monkeypatch, s, asha)
    assert "Asha" in s.status_text() and "off" in s.status_text()
    s.start()
    assert "running" in s.status_text()


def test_listener_errors_do_not_break_the_session(s, asha, monkeypatch):
    s.add_listener(lambda e, p=None: 1 / 0)
    ok, _ = sign_in(monkeypatch, s, asha)
    assert ok
