import math

import numpy as np
import pytest

from gesture_suite import gesture_config as cfg
from gesture_suite.face_gaze import BlinkDetector, gaze_metrics, head_pose_from_matrix, head_turned, is_attentive


def rot_y(deg):
    a = math.radians(deg)
    m = np.eye(4)
    m[0, 0], m[0, 2], m[2, 0], m[2, 2] = math.cos(a), math.sin(a), -math.sin(a), math.cos(a)
    return m


def rot_x(deg):
    a = math.radians(deg)
    m = np.eye(4)
    m[1, 1], m[1, 2], m[2, 1], m[2, 2] = math.cos(a), -math.sin(a), math.sin(a), math.cos(a)
    return m


# ── head pose ────────────────────────────────────────────────────────────────

def test_frontal_face_has_zero_pose():
    yaw, pitch = head_pose_from_matrix(np.eye(4))
    assert abs(yaw) < 1e-6 and abs(pitch) < 1e-6


@pytest.mark.parametrize("deg", [15, 30, 45, -30])
def test_yaw_magnitude_recovered(deg):
    yaw, pitch = head_pose_from_matrix(rot_y(deg))
    assert abs(abs(yaw) - abs(deg)) < 0.5 and abs(pitch) < 0.5


@pytest.mark.parametrize("deg", [10, 25, -25])
def test_pitch_magnitude_recovered(deg):
    yaw, pitch = head_pose_from_matrix(rot_x(deg))
    assert abs(abs(pitch) - abs(deg)) < 0.5 and abs(yaw) < 0.5


# ── blendshape condensation ──────────────────────────────────────────────────

def test_gaze_metrics_blink_and_away():
    shapes = {"eyeBlinkLeft": 0.9, "eyeBlinkRight": 0.7,
              "eyeLookOutLeft": 0.8, "eyeLookInRight": 0.6}
    m = gaze_metrics(shapes, np.eye(4))
    assert m["blink"] == pytest.approx(0.8)
    assert m["away"] == pytest.approx(0.7)
    assert m["yaw"] == pytest.approx(0, abs=1e-6)


def test_missing_blendshapes_default_to_zero():
    m = gaze_metrics({}, np.eye(4))
    assert m["blink"] == 0 and m["away"] == 0


# ── sensitivity levels ───────────────────────────────────────────────────────

def metrics(yaw=0, pitch=0, blink=0.1, away=0.1):
    return dict(yaw=yaw, pitch=pitch, blink=blink, away=away)


def test_facing_camera_passes_every_level():
    for lvl, gz in cfg.GAZE_LEVELS.items():
        assert is_attentive(metrics(), gz), lvl


def test_all_active_levels_fail_when_head_far_turned():
    for lvl in range(1, 6):
        assert not is_attentive(metrics(yaw=75), cfg.GAZE_LEVELS[lvl])


def test_level_zero_is_off_and_accepts_anything():
    gz = cfg.GAZE_LEVELS[0]
    assert gz["lenient"]
    assert is_attentive(metrics(yaw=90, pitch=90, blink=1.0, away=1.0), gz)
    assert not head_turned(metrics(yaw=90, pitch=90), gz)
    assert cfg.GAZE_LABELS[0].startswith("Off")


def test_strictness_increases_with_level():
    """A moderate head turn is tolerated by relaxed levels but rejected by strict ones."""
    results = [is_attentive(metrics(yaw=35), cfg.GAZE_LEVELS[l]) for l in range(1, 6)]
    assert results == sorted(results, reverse=True)          # True…True, False…False
    assert results[0] is True and results[-1] is False


def test_closed_eyes_ignored_by_relaxed_but_caught_by_strict():
    shut = metrics(blink=0.95)
    assert is_attentive(shut, cfg.GAZE_LEVELS[1])
    assert not is_attentive(shut, cfg.GAZE_LEVELS[5])


def test_looking_away_with_eyes_only():
    away = metrics(away=0.9)
    assert is_attentive(away, cfg.GAZE_LEVELS[1])
    assert not is_attentive(away, cfg.GAZE_LEVELS[3])
    assert not head_turned(away, cfg.GAZE_LEVELS[3])          # eyes, not head


def test_miss_max_never_increases_with_strictness():
    miss = [cfg.GAZE_LEVELS[l]["miss_max"] for l in range(1, 6)]
    assert miss == sorted(miss, reverse=True)
    assert miss[-1] == 1                                       # level 5 = original instant block


# ── liveness: blink detector ────────────────────────────────────────────────
# Excerpts (x100) of a REAL eyelid-score trace recorded from a webcam. This user's
# eyes rest around 0.05 and their blinks are either subtle-and-slow or one frame
# wide - the old fixed 0.30/0.55 thresholds never saw a blink at all.
REAL_SLOW_BLINK = [5, 4, 6, 6, 7, 7, 6, 7, 7, 13, 9, 9, 7, 9, 10, 14, 11, 8, 5, 6, 5, 6, 6, 13, 20, 18,
                   20, 32, 22, 19, 19, 10, 21, 24, 17, 6, 5, 3, 5, 4, 3]
REAL_FAST_BLINK = [4, 4, 5, 5, 5, 5, 9, 9, 3, 6, 5, 5, 6, 3, 4, 6, 6, 18, 47, 14, 12, 9, 7, 11, 9, 5, 7, 6, 6]
REAL_STARING = [4, 4, 4, 4, 5, 4, 5, 5, 5, 5, 4, 4, 4, 5, 5, 4, 3, 3, 3, 3, 5, 3, 2, 3, 3, 3, 3, 4, 4, 4,
                2, 4, 4, 5, 4, 4, 6, 6, 6, 6, 6, 3, 3, 4, 4, 4, 4, 4, 5, 4, 5, 5, 7, 6, 5, 5, 4, 3, 5, 2]


def first_blink(scores, **kw):
    det = BlinkDetector(**kw)
    for i, x in enumerate(scores):
        if det.update(x):
            return i
    return None


def test_blink_detected_after_open_closed_open():
    assert first_blink([0.1] * 8 + [0.8, 0.9, 0.1, 0.1]) is not None


def test_real_fast_one_frame_blink_is_detected():
    assert first_blink([x / 100 for x in REAL_FAST_BLINK]) is not None


def test_real_slow_subtle_blink_is_detected():
    assert first_blink([x / 100 for x in REAL_SLOW_BLINK]) is not None


def test_real_staring_without_blinking_is_not_a_blink():
    assert first_blink([x / 100 for x in REAL_STARING]) is None


def test_user_with_high_resting_eyelid_score_can_still_blink():
    """Squinting at a bright screen: resting 0.30, blink peaks 0.62 (the old code needed <0.30 first)."""
    assert first_blink([0.31, 0.29, 0.33, 0.30, 0.32, 0.31, 0.30, 0.34, 0.62, 0.40, 0.31, 0.30]) is not None


def test_no_blink_from_static_open_eyes():
    assert first_blink([0.1] * 200) is None


def test_photo_with_closed_eyes_is_not_a_blink():
    assert first_blink([0.9] * 200) is None


def test_tiny_twitch_is_not_a_blink():
    assert first_blink([0.1] * 8 + [0.2, 0.22, 0.2, 0.12, 0.1, 0.1]) is None


def test_eyes_held_shut_is_not_a_blink_but_a_later_real_blink_still_counts():
    held = [0.1] * 8 + [0.8] * 40                           # shut for ~2.5 s: not a blink
    assert first_blink(held) is None
    assert first_blink(held + [0.1] * 10 + [0.7, 0.1, 0.1]) is not None


def test_rejects_still_photo_noise_and_small_hand_wobble():
    rng = np.random.default_rng(3)
    for amp in (0.0, 0.05, 0.10):                           # photo noise, then a photo moved by hand
        for _ in range(300):
            x = 0.06 + amp * np.sin(np.linspace(0, rng.uniform(5, 40), 150)) + rng.normal(0, 0.03, 150)
            assert first_blink(np.clip(x, 0, 1)) is None


def test_needs_a_short_warmup_before_judging():
    assert first_blink([0.1, 0.9, 0.1]) is None             # too early to know the resting level


def test_detector_stays_done_once_it_has_seen_a_blink():
    det = BlinkDetector()
    for x in [0.1] * 8 + [0.8, 0.1]:
        det.update(x)
    assert det.done and det.update(0.1) is True
