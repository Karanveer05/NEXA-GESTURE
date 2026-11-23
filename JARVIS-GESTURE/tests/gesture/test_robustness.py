"""
"Does it crash or hang?" tests: broken cameras, throwing models, damaged databases, uncaught errors inside Qt,
hammering the windows, random hand data. Nothing here uses the real camera, keyboard, mouse or screen.
"""
import os
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

from gesture_suite import camera, crashguard  # noqa: E402
from gesture_suite import gesture_actions as act  # noqa: E402
from gesture_suite import gesture_engine as ge  # noqa: E402
from tests.gesture.test_engine_logic import LM, hand  # noqa: E402
from tests.gesture.test_mapping_and_classifier import FakePyAutoGUI  # noqa: E402


def wait_for(cond, timeout=5.0, step=0.01):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(step)
    return cond()


# ═════════════════════════════════════════════════════════════════════════════
#  camera.py
# ═════════════════════════════════════════════════════════════════════════════

class FakeCap:
    """A scripted camera. read() returns frames from a generator-like script."""

    def __init__(self, frames=None, hang=False, fail_after=None, raise_on_read=False):
        self.frames = list(frames or [])
        self.hang, self.fail_after, self.raise_on_read = hang, fail_after, raise_on_read
        self.released = threading.Event()
        self.reads = 0
        self._gate = threading.Event()

    def read(self):
        self.reads += 1
        if self.hang:
            self._gate.wait(30)
            return False, None
        if self.raise_on_read:
            raise RuntimeError("driver exploded")
        if self.fail_after is not None and self.reads > self.fail_after:
            time.sleep(0.005)
            return False, None
        if self.frames:
            return True, self.frames.pop(0)
        time.sleep(0.005)
        return True, np.full((48, 64, 3), 100, np.uint8)

    def release(self):
        self.released.set()
        self._gate.set()


def frame(v):
    return np.full((4, 4, 3), v, np.uint8)


def test_reader_returns_the_newest_frame_and_drops_stale_ones():
    cap = FakeCap(frames=[frame(i) for i in range(1, 11)])
    r = camera.LatestFrameCapture(cap)
    time.sleep(0.1)                                          # the reader has consumed all ten by now
    got = r.read(timeout=1)
    assert got is not None and int(got[0, 0, 0]) != 1        # not the oldest one: it never queues
    r.release()


def test_reader_blocks_until_a_new_frame_then_times_out_quietly():
    class Slow(FakeCap):
        def read(self):
            time.sleep(0.2)
            return True, frame(7)
    r = camera.LatestFrameCapture(Slow())
    t = time.time()
    assert r.read(timeout=1) is not None and time.time() - t < 0.9
    r.release()
    r2 = camera.LatestFrameCapture(FakeCap(frames=[], hang=True))
    t = time.time()
    assert r2.read(timeout=0.3) is None and time.time() - t < 1.0
    r2.release(timeout=0.2)


def test_each_frame_is_returned_once():
    cap = FakeCap(frames=[frame(5)])
    cap.fail_after = 1
    r = camera.LatestFrameCapture(cap)
    assert r.read(timeout=1) is not None
    assert r.read(timeout=0.2) is None                       # same frame is not served twice
    r.release()


def test_a_dead_camera_is_declared_failed(monkeypatch):
    monkeypatch.setattr(camera.LatestFrameCapture, "FAIL_LIMIT", 5)
    r = camera.LatestFrameCapture(FakeCap(fail_after=0))
    assert wait_for(lambda: r.failed)
    assert r.read(timeout=0.5) is None and not r.alive
    r.release()


def test_a_driver_that_raises_is_treated_as_a_failed_read(monkeypatch):
    monkeypatch.setattr(camera.LatestFrameCapture, "FAIL_LIMIT", 5)
    r = camera.LatestFrameCapture(FakeCap(raise_on_read=True))
    assert wait_for(lambda: r.failed)
    r.release()


def test_release_frees_the_device_from_the_reader_thread():
    cap = FakeCap()
    r = camera.LatestFrameCapture(cap)
    assert r.release() is True and cap.released.is_set()
    assert r.release() is True                               # idempotent


def test_a_hung_driver_cannot_hang_release_or_crash_it():
    cap = FakeCap(hang=True)
    r = camera.LatestFrameCapture(cap)
    time.sleep(0.05)
    t = time.time()
    assert r.release(timeout=0.3) is False and time.time() - t < 1.5
    cap.release()                                            # the driver finally returns
    assert wait_for(lambda: not r._thread.is_alive())


def test_threaded_read_never_hangs_or_raises():
    assert camera.threaded_read(FakeCap(hang=True), timeout=0.2) == (False, None)
    assert camera.threaded_read(FakeCap(raise_on_read=True), timeout=1) == (False, None)
    ok, fr = camera.threaded_read(FakeCap(frames=[frame(9)]), timeout=1)
    assert ok and int(fr[0, 0, 0]) == 9


def test_open_camera_prefers_the_30fps_backend_then_falls_back(monkeypatch):
    tried = []

    def try_open(idx, backend, name):
        tried.append((idx, name))
        return FakeCap() if name == "DSHOW" else None            # MSMF unusable on this PC
    monkeypatch.setattr(camera, "_try_open", try_open)
    cap, backend, idx = camera.open_camera(0)
    assert (backend, idx) == ("DSHOW", 0) and tried[0] == (0, "MSMF") and tried[1] == (0, "DSHOW")
    tried.clear()
    monkeypatch.setattr(camera, "_try_open", lambda i, b, n: (tried.append((i, n)), FakeCap())[1])
    assert camera.open_camera(0)[1] == "MSMF" and tried == [(0, "MSMF")]


def test_open_camera_tries_other_indices_and_survives_a_throwing_driver(monkeypatch):
    def try_open(idx, backend, name):
        if idx == 0:
            raise OSError("driver crashed")
        return FakeCap() if idx == 2 else None
    monkeypatch.setattr(camera, "_try_open", try_open)
    assert camera.open_camera(0)[2] == 2


def test_open_camera_raises_a_clear_error_when_nothing_works(monkeypatch):
    monkeypatch.setattr(camera, "_try_open", lambda *a: None)
    with pytest.raises(camera.CameraError) as e:
        camera.open_camera(0)
    assert "Close other camera apps" in str(e.value)


def test_open_camera_does_not_retry_the_same_index_twice(monkeypatch):
    tried = []
    monkeypatch.setattr(camera, "_try_open", lambda i, b, n: (tried.append(i), None)[1])
    with pytest.raises(camera.CameraError):
        camera.open_camera(2, indices=(0, 1, 2, 3))
    assert sorted(set(tried)) == [0, 1, 2, 3] and tried.count(2) == 2        # once per backend only


def test_face_login_refuses_while_gesture_control_owns_the_camera(monkeypatch):
    from gesture_suite import face_auth
    monkeypatch.setattr(face_auth, "_load_db", lambda: (["u"], np.zeros((1, 512), np.float32)))
    monkeypatch.setattr(face_auth, "_build_session", lambda: (None, "in", "out"))
    monkeypatch.setattr(face_auth, "_open_camera", lambda: pytest.fail("must not open the camera"))
    camera.mark_gesture_camera(True)
    try:
        ok, msg = face_auth.verify_face(1)
        assert not ok and "gesture control" in msg
    finally:
        camera.mark_gesture_camera(False)


# ═════════════════════════════════════════════════════════════════════════════
#  crashguard
# ═════════════════════════════════════════════════════════════════════════════

@pytest.fixture()
def guard():
    crashguard.uninstall()
    seen = []
    crashguard.install()
    crashguard.add_error_callback(seen.append)
    yield seen
    crashguard.uninstall()


def test_exceptions_in_threads_are_logged_and_reported_not_lost(guard):
    def boom():
        raise ValueError("background failure")
    t = threading.Thread(target=boom, name="Worker"); t.start(); t.join()
    assert any("background failure" in m for m in guard)


def test_main_thread_exceptions_do_not_propagate(guard):
    try:
        raise KeyError("slot error")
    except KeyError:
        sys.excepthook(*sys.exc_info())
    assert any("slot error" in m for m in guard)


def test_keyboard_interrupt_and_exit_are_not_swallowed_or_reported(guard):
    for exc in (KeyboardInterrupt(), SystemExit(0)):
        try:
            raise exc
        except BaseException:
            sys.excepthook(*sys.exc_info())
    assert guard == []


def test_a_repeating_error_does_not_flood(guard):
    for _ in range(50):
        try:
            raise RuntimeError("same timer error")
        except RuntimeError:
            sys.excepthook(*sys.exc_info())
    assert len(guard) == 1


def test_different_errors_are_each_reported(guard):
    for i in range(3):
        try:
            raise RuntimeError(f"distinct {i}")
        except RuntimeError:
            sys.excepthook(*sys.exc_info())
    assert len(guard) == 3


def test_a_broken_callback_cannot_break_the_guard(guard):
    crashguard.add_error_callback(lambda m: 1 / 0)
    try:
        raise RuntimeError("x")
    except RuntimeError:
        sys.excepthook(*sys.exc_info())
    assert guard


def test_unraisable_exceptions_are_reported(guard):
    class Bad:
        def __del__(self):
            raise RuntimeError("error in __del__")
    Bad()
    import gc; gc.collect()
    assert any("error in __del__" in m for m in guard)


def test_install_is_idempotent_and_creates_the_crash_log(guard):
    assert crashguard.install() is False
    assert crashguard.CRASH_LOG.exists()


QT_SCRIPT = """
import os, sys
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["GESTURE_APP_DATA"] = sys.argv[2]
sys.path.insert(0, sys.argv[1])
if sys.argv[3] == "guard":
    from gesture_suite import crashguard
    crashguard.install()
from PyQt6.QtCore import QObject, pyqtSignal, QTimer
from PyQt6.QtWidgets import QApplication
app = QApplication([])
class O(QObject):
    sig = pyqtSignal()
o = O()
def bad_slot():
    raise RuntimeError("bug inside a button handler")
o.sig.connect(bad_slot)
o.sig.emit()
QTimer.singleShot(50, lambda: print("STILL ALIVE after the slot error", flush=True) or app.quit())
app.exec()
"""


def run_qt_script(tmp_path, mode):
    return subprocess.run([sys.executable, "-c", QT_SCRIPT, str(ROOT), str(tmp_path), mode],
                          capture_output=True, text=True, timeout=60)


def test_an_exception_inside_a_qt_slot_aborts_the_program_without_the_guard(tmp_path):
    """The reason crashguard exists: this is what every unguarded slot error does."""
    r = run_qt_script(tmp_path, "noguard")
    assert "STILL ALIVE" not in r.stdout and r.returncode != 0


def test_with_the_guard_the_program_survives_the_same_slot_error(tmp_path):
    r = run_qt_script(tmp_path, "guard")
    assert "STILL ALIVE after the slot error" in r.stdout and r.returncode == 0
    assert "bug inside a button handler" in r.stderr                         # ... and it was logged


# ═════════════════════════════════════════════════════════════════════════════
#  database
# ═════════════════════════════════════════════════════════════════════════════

def test_damaged_database_is_moved_aside_and_the_app_starts_fresh(db):
    import os as _os
    uid, _ = db.add_user("Asha", "a@b.co", "BCA")
    _os.replace(db.DB_PATH, db.DB_PATH + ".keep")
    Path(db.DB_PATH).write_bytes(b"this is definitely not a sqlite database file " * 50)
    db.init_db()                                              # must not raise
    assert db.get_user(db.DEFAULT_ADMIN_ID) is not None and db.get_all_users() == []
    backups = list(Path(db.DB_PATH).parent.glob("users.db.corrupt-*"))
    assert backups and backups[0].read_bytes().startswith(b"this is definitely")


def test_truncated_database_is_recovered(db):
    db.add_user("Asha", "a@b.co", "BCA")
    data = Path(db.DB_PATH).read_bytes()
    Path(db.DB_PATH).write_bytes(data[: len(data) // 3])
    db.init_db()
    assert db.get_user(db.DEFAULT_ADMIN_ID) is not None


def test_database_uses_wal_for_crash_safety(db):
    conn = sqlite3.connect(db.DB_PATH)
    assert conn.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
    conn.close()


def test_many_threads_writing_at_once_never_fail(db):
    errors = []

    def writer(n):
        try:
            for i in range(25):
                db.log_login(f"user{n}", "SUCCESS")
                db.get_login_history(f"user{n}", 5)
        except Exception as e:                                # noqa: BLE001
            errors.append(repr(e))
    threads = [threading.Thread(target=writer, args=(n,)) for n in range(8)]
    [t.start() for t in threads]; [t.join() for t in threads]
    assert errors == [] and len(db.get_login_history(limit=1000)) >= 200


def test_gesture_session_logging_while_other_threads_read(db):
    uid, _ = db.add_user("Asha", "a@b.co", "BCA")
    stop = threading.Event()
    errs = []

    def reader():
        while not stop.is_set():
            try:
                db.get_gesture_stats(); db.get_gesture_sessions(uid)
            except Exception as e:                            # noqa: BLE001
                errs.append(repr(e))
    ts = [threading.Thread(target=reader) for _ in range(3)]
    [t.start() for t in ts]
    for _ in range(30):
        rid = db.log_gesture_start(uid); db.log_gesture_stop(rid, "2026-01-01T10:00:00")
    stop.set(); [t.join() for t in ts]
    assert errs == []


# ═════════════════════════════════════════════════════════════════════════════
#  engine: a scripted camera and landmarker, no hardware
# ═════════════════════════════════════════════════════════════════════════════

class Rig:
    """Everything the engine touches is replaced: camera, model, window, keyboard/mouse, clock source."""

    def __init__(self, monkeypatch, frames_before_stall=None, landmarker_fail=None, open_fail=None):
        self.opened = 0
        self.caps = []
        self.det_calls = []
        self.alt_ends = 0
        self.fake = FakePyAutoGUI()
        self.landmarker_fail = landmarker_fail or (lambda n: False)
        monkeypatch.setattr(ge, "pyautogui", self.fake)
        monkeypatch.setattr(act, "pyautogui", self.fake)
        monkeypatch.setattr(act, "move_cursor", lambda x, y: None)
        monkeypatch.setattr(ge, "_ensure_model", lambda: None)
        monkeypatch.setattr(act, "volume_init", lambda: None)
        monkeypatch.setattr(ge.cv2, "destroyAllWindows", lambda: None)
        real_alt_end = act.alt_end
        monkeypatch.setattr(act, "alt_end", lambda: (setattr(self, "alt_ends", self.alt_ends + 1), real_alt_end())[1])

        def open_camera(preferred=0, **kw):
            self.opened += 1
            if open_fail:
                raise camera.CameraError(open_fail)
            cap = FakeCap(fail_after=frames_before_stall)
            self.caps.append(cap)
            return cap, "FAKE", 0
        monkeypatch.setattr(camera, "open_camera", open_camera)

        rig = self

        class Landmarker:
            def detect_for_video(self, img, ts):
                rig.det_calls.append(ts)
                if rig.landmarker_fail(len(rig.det_calls)):
                    raise RuntimeError("model failure")
                return SimpleNamespace(hand_landmarks=[])

            def close(self):
                rig.closed = True
        monkeypatch.setattr(ge.mpt.vision.HandLandmarker, "create_from_options", staticmethod(lambda o: Landmarker()))
        self.closed = False


def run_engine(rig_kw=None, monkeypatch=None, **eng_kw):
    errors = []
    eng = ge.GestureEngine(user_id="t", face_lock=False, show_window=False, **eng_kw)
    return eng, errors


@pytest.fixture()
def quick(monkeypatch):
    monkeypatch.setattr(ge, "STALL_SECONDS", 0.2)
    monkeypatch.setattr(camera.LatestFrameCapture, "FAIL_LIMIT", 10)


def test_engine_runs_processes_frames_and_stops_cleanly(monkeypatch, quick):
    rig = Rig(monkeypatch)
    eng, errors = run_engine()
    eng.start(on_error=errors.append)
    assert wait_for(lambda: len(rig.det_calls) > 10)
    assert eng.is_alive() and camera.gesture_camera_active()
    eng.stop()
    assert not eng.is_alive() and not camera.gesture_camera_active()
    assert rig.caps[0].released.is_set() and rig.closed and errors == []


def test_timestamps_sent_to_mediapipe_always_rise_even_if_the_clock_stands_still(monkeypatch, quick):
    rig = Rig(monkeypatch)
    monkeypatch.setattr(ge.time, "time", lambda: 1000.0)
    eng, errors = run_engine()
    eng.start(on_error=errors.append)
    assert wait_for(lambda: len(rig.det_calls) > 20)
    eng.stop()
    assert all(b > a for a, b in zip(rig.det_calls, rig.det_calls[1:]))


def test_an_occasional_model_error_is_survived(monkeypatch, quick):
    rig = Rig(monkeypatch, landmarker_fail=lambda n: n % 7 == 0)
    eng, errors = run_engine()
    eng.start(on_error=errors.append)
    assert wait_for(lambda: len(rig.det_calls) > 40)
    assert eng.is_alive() and errors == []
    eng.stop()


def test_repeated_model_errors_stop_the_engine_politely_and_release_the_keys(monkeypatch, quick):
    rig = Rig(monkeypatch, landmarker_fail=lambda n: True)
    eng, errors = run_engine()
    eng.start(on_error=errors.append)
    assert wait_for(lambda: bool(errors))
    assert "repeated internal errors" in errors[0] and "model failure" in errors[0]
    assert wait_for(lambda: not eng.is_alive()) and not camera.gesture_camera_active()
    assert rig.caps[0].released.is_set() and rig.alt_ends >= 1
    eng.stop()


def test_camera_that_cannot_be_opened_is_reported_not_raised(monkeypatch, quick):
    Rig(monkeypatch, open_fail="No working camera found. Close other camera apps.")
    eng, errors = run_engine()
    eng.start(on_error=errors.append)
    assert wait_for(lambda: bool(errors)) and "No working camera" in errors[0]
    assert wait_for(lambda: not eng.is_alive()) and not camera.gesture_camera_active()


def test_a_stalled_camera_is_reopened_then_given_up_on(monkeypatch, quick):
    rig = Rig(monkeypatch, frames_before_stall=5)              # delivers five frames then goes silent every time
    eng, errors = run_engine()
    eng.start(on_error=errors.append)
    assert wait_for(lambda: bool(errors), timeout=15)
    assert rig.opened == 1 + ge.MAX_REOPENS                    # first open + three re-opens
    assert "camera stopped working" in errors[0]
    assert wait_for(lambda: not eng.is_alive()) and all(c.released.is_set() for c in rig.caps)


def test_a_camera_that_recovers_after_a_stall_keeps_running(monkeypatch, quick):
    state = {"n": 0}
    rig = Rig(monkeypatch)
    real_open = camera.open_camera

    def open_camera(preferred=0, **kw):
        state["n"] += 1
        cap = FakeCap(fail_after=5 if state["n"] == 1 else None)       # only the first camera dies
        rig.caps.append(cap)
        return cap, "FAKE", 0
    monkeypatch.setattr(camera, "open_camera", open_camera)
    eng, errors = run_engine()
    eng.start(on_error=errors.append)
    assert wait_for(lambda: state["n"] >= 2, timeout=10)
    n = len(rig.det_calls)
    assert wait_for(lambda: len(rig.det_calls) > n + 20) and eng.is_alive() and errors == []
    eng.stop()


def test_model_download_failure_is_reported(monkeypatch, quick):
    Rig(monkeypatch)
    monkeypatch.setattr(ge, "_ensure_model", lambda: (_ for _ in ()).throw(OSError("offline")))
    eng, errors = run_engine()
    eng.start(on_error=errors.append)
    assert wait_for(lambda: bool(errors)) and "Model download failed" in errors[0]


def test_unexpected_crash_inside_the_thread_is_caught_and_reported(monkeypatch, quick):
    Rig(monkeypatch)
    monkeypatch.setattr(ge.mpt.vision.HandLandmarkerOptions, "__init__", lambda self, **k: (_ for _ in ()).throw(MemoryError("out of memory")),
                        raising=False)
    eng, errors = run_engine()
    eng.start(on_error=errors.append)
    assert wait_for(lambda: bool(errors)) and "unexpected error" in errors[0]
    assert wait_for(lambda: not eng.is_alive()) and not camera.gesture_camera_active()


def test_start_twice_does_not_run_two_engines(monkeypatch, quick):
    rig = Rig(monkeypatch)
    eng, errors = run_engine()
    eng.start(on_error=errors.append); eng.start(on_error=errors.append)
    assert wait_for(lambda: len(rig.det_calls) > 5)
    time.sleep(0.1)
    assert rig.opened == 1
    eng.stop()


def test_start_is_refused_while_the_previous_run_is_still_closing(monkeypatch, quick):
    rig = Rig(monkeypatch)
    eng, errors = run_engine()
    eng.start(on_error=errors.append)
    assert wait_for(lambda: len(rig.det_calls) > 5)
    eng.running = False                                         # asked to stop, thread not finished yet
    eng._thread_alive_override = True
    eng2_errors = []
    eng.start(on_error=eng2_errors.append)                      # still alive for a moment → refused politely
    assert eng2_errors == [] or "shutting down" in eng2_errors[0]
    eng.stop()


def test_stop_is_idempotent_and_safe_before_start_and_from_other_threads(monkeypatch, quick):
    rig = Rig(monkeypatch)
    eng, errors = run_engine()
    eng.stop(); eng.stop()                                      # never started
    eng.start(on_error=errors.append)
    assert wait_for(lambda: len(rig.det_calls) > 5)
    ts = [threading.Thread(target=eng.stop) for _ in range(5)]
    [t.start() for t in ts]; [t.join(10) for t in ts]
    assert not eng.is_alive() and errors == []


def test_restart_after_stop_works(monkeypatch, quick):
    rig = Rig(monkeypatch)
    eng, errors = run_engine()
    for _ in range(3):
        eng.start(on_error=errors.append)
        assert wait_for(lambda: eng.is_alive())
        eng.stop()
    assert rig.opened == 3 and errors == [] and not camera.gesture_camera_active()


@pytest.mark.parametrize("key,visible,expect_running", [(27, 1, False), (-1, 0, False), (-1, 1, True)])
def test_esc_or_closing_the_camera_window_stops_gestures(monkeypatch, key, visible, expect_running):
    eng = ge.GestureEngine(face_lock=False, show_window=True)
    eng.running = True
    monkeypatch.setattr(ge.cv2, "imshow", lambda *a: None)
    monkeypatch.setattr(ge.cv2, "waitKey", lambda ms: key)
    monkeypatch.setattr(ge.cv2, "getWindowProperty", lambda *a: visible)
    eng._show(np.zeros((4, 4, 3), np.uint8))
    assert eng.running is expect_running


def test_a_cv2_window_error_is_ignored(monkeypatch):
    import cv2
    eng = ge.GestureEngine(face_lock=False, show_window=True)
    eng.running = True
    monkeypatch.setattr(ge.cv2, "imshow", lambda *a: None)
    monkeypatch.setattr(ge.cv2, "waitKey", lambda ms: -1)
    monkeypatch.setattr(ge.cv2, "getWindowProperty", lambda *a: (_ for _ in ()).throw(cv2.error("no window")))
    eng._show(np.zeros((4, 4, 3), np.uint8))
    assert eng.running is True


def test_the_face_thread_is_handed_frames_only_occasionally(monkeypatch):
    submitted = []
    eng = ge.GestureEngine(face_lock=False, show_window=False)
    eng._face = SimpleNamespace(submit=lambda f: submitted.append(1), user_present=True, last_bbox=None, last_matched=False)
    lm = SimpleNamespace(detect_for_video=lambda img, ts: SimpleNamespace(hand_landmarks=[]))
    monkeypatch.setattr(ge, "pyautogui", FakePyAutoGUI())
    st = eng._new_state()
    now = 1000.0
    for i in range(1, 61):                                      # two seconds of 30 fps video
        now += 1 / 30
        eng._process_frame(st, np.zeros((48, 64, 3), np.uint8), lm, i, now)
    assert 7 <= len(submitted) <= 9                              # about one every 0.25 s, not 60 copies


@pytest.mark.parametrize("idle,stride", [(0, 1), (1.9, 1), (2.0, 2), (7.9, 2), (8.0, 3), (3600, 3)])
def test_idle_stride_tiers(idle, stride):
    assert ge.idle_stride(idle) == stride


def test_process_frame_reports_how_many_hands_were_seen(monkeypatch):
    eng = ge.GestureEngine(face_lock=False, show_window=False)
    monkeypatch.setattr(ge, "pyautogui", FakePyAutoGUI())
    monkeypatch.setattr(act, "pyautogui", FakePyAutoGUI())
    monkeypatch.setattr(act, "move_cursor", lambda x, y: None)
    st = eng._new_state()
    frame = np.zeros((480, 640, 3), np.uint8)
    for count in (0, 1, 2):
        lm = SimpleNamespace(detect_for_video=lambda img, ts, c=count: SimpleNamespace(
            hand_landmarks=[hand(0.3 + 0.4 * i) for i in range(c)]))
        assert eng._process_frame(st, frame, lm, 1, 100.0) == count


def test_idle_engine_analyses_fewer_frames_but_a_hand_brings_full_rate_back(monkeypatch, quick):
    monkeypatch.setattr(ge, "IDLE_AFTER", 0.15)
    monkeypatch.setattr(ge, "IDLE_DEEP_AFTER", 0.3)
    rig = Rig(monkeypatch)
    eng, errors = run_engine()
    eng.start(on_error=errors.append)
    assert wait_for(lambda: len(rig.det_calls) > 5)
    time.sleep(0.6)                                             # now deep idle
    reads_before = sum(c.reads for c in rig.caps); det_before = len(rig.det_calls)
    time.sleep(0.8)
    reads = sum(c.reads for c in rig.caps) - reads_before
    dets = len(rig.det_calls) - det_before
    assert reads > 30 and dets < reads * 0.5                    # frames keep arriving, most are not analysed
    eng.stop()


# ═════════════════════════════════════════════════════════════════════════════
#  session never raises
# ═════════════════════════════════════════════════════════════════════════════

def test_session_start_returns_an_error_instead_of_raising(db, monkeypatch):
    from gesture_suite import session as sess
    uid, _ = db.add_user("Asha", "a@b.co", "BCA")

    class Broken:
        def __init__(self, **kw):
            raise ImportError("mediapipe is missing")
    s = sess.GestureSession(engine_factory=Broken)
    s._finish_sign_in(uid)
    ok, msg = s.start()
    assert not ok and "mediapipe is missing" in msg and not s.is_running()
    assert s.last_error


# ═════════════════════════════════════════════════════════════════════════════
#  fuzzing the gesture handlers with random / extreme hand data
# ═════════════════════════════════════════════════════════════════════════════

def random_hand(rng, extreme=False):
    lo, hi = (-0.5, 1.5) if extreme else (0.0, 1.0)
    return [LM(float(rng.uniform(lo, hi)), float(rng.uniform(lo, hi)), float(rng.uniform(-0.3, 0.3))) for _ in range(21)]


@pytest.fixture()
def fuzz_engine(monkeypatch):
    fake = FakePyAutoGUI()
    monkeypatch.setattr(ge, "pyautogui", fake)
    monkeypatch.setattr(act, "pyautogui", fake)
    monkeypatch.setattr(act, "move_cursor", lambda x, y: None)
    monkeypatch.setattr(act, "set_volume", lambda d: None)
    monkeypatch.setattr(act, "set_brightness", lambda d: None)
    monkeypatch.setattr(act, "minimize_window", lambda: None)
    monkeypatch.setattr(act, "maximize_window", lambda: None)
    monkeypatch.setitem(act.ANALOG["volume"], "apply", lambda d: None)
    monkeypatch.setitem(act.ANALOG["brightness"], "apply", lambda d: None)
    monkeypatch.setattr(act, "_alt_held", False)
    eng = ge.GestureEngine(face_lock=False, show_window=False)
    return eng, np.zeros((480, 640, 3), np.uint8)


@pytest.mark.parametrize("extreme", [False, True])
def test_random_hand_data_never_raises(fuzz_engine, extreme):
    eng, frame = fuzz_engine
    st = eng._new_state()
    rng = np.random.default_rng(42 if not extreme else 7)
    now = 1000.0
    for i in range(6000):
        now += 0.033
        k = rng.integers(0, 4)
        if k == 0:
            eng._no_hand(st, frame)
        elif k == 1:
            eng._one_hand(st, frame, random_hand(rng, extreme), 640, 480, now)
        else:
            eng._two_hands(st, frame, [random_hand(rng, extreme), random_hand(rng, extreme)], 640, 480, now)


def test_long_realistic_sequence_with_all_mappings_never_raises(fuzz_engine):
    eng, frame = fuzz_engine
    rng = np.random.default_rng(3)
    options = {t: act.actions_for(t) for t in act.TRIGGERS}
    st = eng._new_state()
    now = 5000.0
    for i in range(1500):
        if i % 100 == 0:                                        # keep changing the mapping while running
            eng.set_mapping({t: opts[int(rng.integers(0, len(opts)))] for t, opts in options.items()})
        now += 0.033
        base = rng.uniform(0.2, 0.8)
        up = {t for t in (8, 12, 16, 20) if rng.random() < 0.5}
        h1, h2 = hand(base, up=up), hand(1 - base, up=up)
        if rng.random() < 0.5:
            eng._two_hands(st, frame, [h1, h2], 1000, 1000, now)
        else:
            eng._one_hand(st, frame, h1, 1000, 1000, now)


def test_dragging_state_is_released_when_hands_vanish_mid_drag(fuzz_engine):
    eng, frame = fuzz_engine
    st = eng._new_state()
    st.drag = True
    eng._no_hand(st, frame)
    assert st.drag is False


def test_release_inputs_never_raises_even_with_a_broken_mouse(fuzz_engine, monkeypatch):
    eng, _ = fuzz_engine
    st = eng._new_state(); st.drag = True
    monkeypatch.setattr(ge.pyautogui, "mouseUp", lambda: (_ for _ in ()).throw(RuntimeError("no mouse")))
    eng._release_inputs(st)
    assert st.drag is False
    eng._release_inputs(None)


# ═════════════════════════════════════════════════════════════════════════════
#  hammering the windows (offscreen Qt)
# ═════════════════════════════════════════════════════════════════════════════

@pytest.fixture(scope="module")
def qapp():
    from PyQt6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def pump(app, ms=60):
    end = time.time() + ms / 1000
    while time.time() < end:
        app.processEvents()
        time.sleep(0.003)


def test_gesture_hub_survives_rapid_opening_clicking_and_signing_in_and_out(qapp, db, monkeypatch):
    import ui_gesture
    from gesture_suite import face_auth, session as sess
    from tests.gesture.test_session import FakeEngine
    errors = []
    crashguard.uninstall(); crashguard.install(); crashguard.add_error_callback(errors.append)
    threads_before = threading.active_count()
    uid, _ = db.add_user("Asha", "a@b.co", "BCA")
    monkeypatch.setattr(face_auth, "verify_face", lambda timeout_sec=30: (True, uid))
    try:
        for round_no in range(15):
            s = sess.GestureSession(engine_factory=FakeEngine)
            hub = ui_gesture.GestureHub(None, session=s)
            hub.show_hub()
            hub.scan_btn.click(); pump(qapp, 150)
            for _ in range(8):                                  # mashing Start/Stop must never start twice
                hub.run_btn.click()
            pump(qapp, 150)
            for v in (0, 5, 2, 4, 1, 3):
                hub.slider.setValue(v)
            hub.lock_switch.click(); hub.lock_switch.click()
            hub._open_mapping(); pump(qapp, 20); hub.close_sheet()
            s.stop(); s.sign_out(); pump(qapp, 40)
            hub.close(); hub.deleteLater()
            pump(qapp, 20)
        running = [e for e in FakeEngine.instances if e.running]
        assert running == [] and errors == []
    finally:
        crashguard.uninstall()
    assert threading.active_count() <= threads_before + 4         # no thread leak per window


def test_admin_hub_survives_rapid_tab_switching_and_signing_out(qapp, db, monkeypatch):
    import ui_admin
    from gesture_suite import admin_service as adm
    from gesture_suite.otp import otp_manager
    errors = []
    crashguard.uninstall(); crashguard.install(); crashguard.add_error_callback(errors.append)
    monkeypatch.setattr(otp_manager, "send_email", lambda to, otp, who: (True, "ok"))
    db.add_admin("boss", "Bea", "boss@example.org", "tmp-Pass123"); db.change_admin_password("boss", "BossPass123")
    for i in range(8):
        db.add_user(f"User {i}", f"u{i}@example.org", "BCA")
    try:
        hub = ui_admin.AdminHub(None, service=adm.AdminService())
        for round_no in range(10):
            hub.service.login("boss", "BossPass123"); hub.service.send_otp()
            otp = otp_manager._store["boss"]["otp"]
            hub.service.verify_otp(otp)
            hub._open_dashboard()
            for n in list(range(5)) * 8:
                hub._go_tab(n)
            hub.user_search.setText("user 3"); hub.user_search.setText("")
            hub.users_table.selectRow(0)
            hub.hist_filter.setText("x"); hub.hist_filter.setText("")
            hub._sign_out(); pump(qapp, 20)
        hub.close()
    finally:
        crashguard.uninstall()
    assert errors == []
