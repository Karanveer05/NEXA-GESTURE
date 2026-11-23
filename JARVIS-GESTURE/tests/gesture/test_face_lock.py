"""
FaceLock decision logic with the face detector / ArcFace / MediaPipe stubbed out.
"""
from types import SimpleNamespace

import numpy as np
import pytest

from gesture_suite import face_auth
from gesture_suite import gesture_config as cfg
from gesture_suite.face_lock import FaceLock

FRAME = np.zeros((480, 640, 3), dtype=np.uint8)
BBOX = (100, 100, 200, 200)
GOOD = np.array([1.0, 0.0], dtype=np.float32)
OTHER = np.array([0.0, 1.0], dtype=np.float32)


def gaze(**kw):
    m = dict(yaw=0, pitch=0, blink=0.1, away=0.1)
    m.update(kw)
    return SimpleNamespace(available=True, analyse=lambda frame: m)


NO_FACE_GAZE = SimpleNamespace(available=True, analyse=lambda frame: None)


@pytest.fixture()
def lock(monkeypatch):
    fl = FaceLock("user1", gaze_level=3)
    fl._embedding = GOOD
    fl.user_present = True
    state = SimpleNamespace(detect=(FRAME, BBOX), emb=GOOD)
    monkeypatch.setattr(face_auth, "_detect_face", lambda f: state.detect)
    monkeypatch.setattr(face_auth, "_embed", lambda *a: state.emb)
    fl.state = state
    return fl


def run(fl, g, n):
    for _ in range(n):
        fl._check(FRAME, g)


def test_right_person_looking_is_present(lock):
    bbox, matched = lock._check(FRAME, gaze())
    assert matched and bbox == BBOX and lock.user_present


def test_wrong_person_blocked_after_wrong_max(lock):
    lock.state.emb = OTHER
    run(lock, gaze(), cfg.FACE_WRONG_MAX - 1)
    assert lock.user_present
    run(lock, gaze(), 1)
    assert not lock.user_present


def test_head_turned_blocks_after_miss_max_for_level(lock):
    for level in (1, 3, 5):
        lock.user_present = True
        lock._turned_cnt = lock._no_eye_cnt = 0
        lock.set_gaze_level(level)
        need = cfg.GAZE_LEVELS[level]["miss_max"]
        run(lock, gaze(yaw=85), need - 1)
        assert lock.user_present, f"level {level} blocked too early"
        run(lock, gaze(yaw=85), 1)
        assert not lock.user_present, f"level {level} did not block"


def test_strict_level_blocks_instantly_relaxed_does_not(lock):
    lock.set_gaze_level(5)
    run(lock, gaze(yaw=85), 1)
    assert not lock.user_present
    lock.user_present = True; lock._turned_cnt = 0
    lock.set_gaze_level(1)
    run(lock, gaze(yaw=85), 2)
    assert lock.user_present


def test_moderate_turn_passes_relaxed_fails_strict(lock):
    lock.set_gaze_level(1)
    assert lock._check(FRAME, gaze(yaw=35))[1] is True
    lock.set_gaze_level(5)
    assert lock._check(FRAME, gaze(yaw=35))[1] is False


def test_closed_eyes_count_as_not_looking(lock):
    lock.set_gaze_level(5)
    bbox, matched = lock._check(FRAME, gaze(blink=0.95))
    assert not matched and not lock.user_present


def test_looking_down_with_eyes_blocks_at_balanced(lock):
    lock.set_gaze_level(3)
    run(lock, gaze(away=0.9), cfg.GAZE_LEVELS[3]["miss_max"])
    assert not lock.user_present


def test_recovery_when_user_looks_back(lock):
    lock.set_gaze_level(5)
    run(lock, gaze(yaw=85), 1)
    assert not lock.user_present
    run(lock, gaze(), 1)
    assert lock.user_present


def test_no_face_at_all_blocks_after_no_detect_max(lock):
    lock.state.detect = None
    run(lock, NO_FACE_GAZE, cfg.FACE_NO_DETECT_MAX - 1)
    assert lock.user_present
    run(lock, NO_FACE_GAZE, 1)
    assert not lock.user_present


def test_face_seen_by_mediapipe_but_not_by_frontal_detector_counts_as_turned(lock):
    lock.state.detect = None
    lock.set_gaze_level(5)
    run(lock, gaze(yaw=70), 1)
    assert not lock.user_present


def test_detector_error_is_swallowed(lock, monkeypatch):
    def boom(frame):
        raise RuntimeError("camera glitch")
    monkeypatch.setattr(face_auth, "_detect_face", boom)
    assert lock._check(FRAME, gaze()) == (None, False)
    assert lock.user_present                      # one glitch must not lock the user out


def test_gaze_level_is_clamped(lock):
    lock.set_gaze_level(42)
    assert lock.gaze_level == 5
    lock.set_gaze_level(-4)
    assert lock.gaze_level == 0


# ── level 0: "Off (identity only)" ───────────────────────────────────────────

def test_off_level_never_pauses_for_looking_away(lock):
    lock.set_gaze_level(0)
    assert lock._check(FRAME, gaze())[1] is True               # recognised once
    for g in (gaze(yaw=85), gaze(pitch=70), gaze(blink=0.99), gaze(away=0.99)):
        run(lock, g, 20)
        assert lock.user_present
    lock.state.detect = None                                    # face turned right away / looking down
    run(lock, gaze(yaw=85), 20)
    assert lock.user_present
    run(lock, NO_FACE_GAZE, 50)                                 # even face lost for a long time
    assert lock.user_present


def test_off_level_still_blocks_a_different_person(lock):
    lock.set_gaze_level(0)
    lock._check(FRAME, gaze())
    lock.state.emb = OTHER
    run(lock, gaze(), cfg.FACE_WRONG_MAX)
    assert not lock.user_present


def test_off_level_does_not_relax_before_first_recognition(lock):
    lock.set_gaze_level(0)
    lock.state.detect = None
    run(lock, NO_FACE_GAZE, cfg.FACE_NO_DETECT_MAX)
    assert not lock.user_present                                # never verified → stays locked


def test_off_level_recovers_after_wrong_person_leaves(lock):
    lock.set_gaze_level(0)
    lock._check(FRAME, gaze())
    lock.state.emb = OTHER
    run(lock, gaze(), cfg.FACE_WRONG_MAX)
    assert not lock.user_present
    lock.state.emb = GOOD
    run(lock, gaze(), 1)
    assert lock.user_present
