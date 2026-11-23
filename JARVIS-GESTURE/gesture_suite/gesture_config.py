"""
gesture_config.py - every tunable number of the gesture / face-lock system.

Defaults live here. To tune without editing code, create
<data dir>/gesture_tuning.json, e.g.  {"PINCH_T": 0.33, "ZOOM_CD": 0.12}
Only keys that already exist below are accepted.
"""

import json

from .app_config import DATA_DIR, get_logger

log = get_logger("config")

# ── hand gestures ─────────────────────────────────────────────────────────────
LOCK2          = 3;   LOCK2_MISS_MAX = 4;   STABLE = 2
PINCH_T        = 0.38; ZOOM_CD   = 0.10; ZOOM_DB   = 20;  ZOOM_STEP = 240
SWIPE_BUF      = 8;   SWIPE_CD   = 0.25; SWIPE_VEL = 6;   SWIPE_DB  = 10
PAUSE_CD       = 0.7; IDX_BUF    = 6;   IDX_CD     = 0.18
BRT_MIN        = 15;  BRT_MAX    = 45;  BRT_SCL    = 25.0; BRT_THR  = 6
VOL_MIN        = 20;  VOL_MAX    = 50;  VOL_SCL    = 25.0; VOL_THR  = 4
PINKY_T        = 0.50; MINMAX_CD = 0.55; MIN2_WIN  = 3.0;  UP_MGN   = 12
INVERT_BRT     = False
PINCH1         = 0.035; MID3D    = 0.045; TRIPLE    = 0.065
TRIPLE_REL     = 0.090; DRAG_HOLD = 0.20
CLICK_CD       = 0.35;  SCROLL_CD = 0.18; AMP       = 1.5
SMOOTH_A       = 0.30;  DEAD      = 3;    SWIPE1_CD = 1.0; VEL_T    = 0.02
WRIST_H        = 12
FIST_RELEASE   = 5    # frames without the both-fists pose before it can fire again (~0.17 s at 30 fps)

# ── cursor speed (user-adjustable) ────────────────────────────────────────────
# level: (reach multiplier on AMP, responsiveness multiplier on SMOOTH_A)
# Higher reach = a small hand movement covers more screen; higher responsiveness
# = less smoothing lag, so the pointer snaps to the hand faster.
CURSOR_SPEEDS = {1: (1.0, 1.0), 2: (1.8, 1.7), 3: (2.8, 2.4)}
CURSOR_SPEED_DEFAULT = 1
CURSOR_SPEED_LABELS  = {1: "Normal", 2: "Fast", 3: "Turbo"}

# ── face-lock (identity + gaze) ───────────────────────────────────────────────
FACE_CHECK_EVERY   = 20   # check every N frames (~0.67 s at 30 fps)
FACE_SIM_THRESH    = 0.50 # ArcFace similarity ≥ this → confirmed correct user
FACE_WRONG_MAX     = 5    # wrong person (frontal)  → block after ~3 s
FACE_NO_DETECT_MAX = 3    # no face at all (hands)  → block after ~2 s
FACE_TURN_ANGLES   = (-20, 20, -38, 38)   # Haar fallback: angles meaning "turned away"

# ── gaze sensitivity (user-adjustable, 0 = off, 1 = relaxed … 5 = strict) ────
# yaw / pitch : max head turn / tilt (degrees) still counted as "looking at screen"
# blink       : eye-closed blendshape score above which the eye counts as shut
#               (None = ignore eyelids)
# away        : max eye-gaze-away blendshape score (None = ignore where pupils point)
# miss_max    : consecutive failed checks (~0.67 s each) before gestures pause
# eyes / neighbors : only used by the legacy Haar-cascade fallback
# lenient     : level 0 only – never pause because of WHERE the user looks or because
#               the face is turned/lost; only a different person in front of the
#               screen still pauses gestures
GAZE_LEVELS = {
    0: dict(yaw=180, pitch=180, blink=None, away=None, miss_max=10**9,
            eyes=0, neighbors=2, lenient=True),
    1: dict(yaw=60, pitch=45, blink=None, away=None, miss_max=6, eyes=0, neighbors=2),
    2: dict(yaw=50, pitch=38, blink=None, away=0.85, miss_max=4, eyes=1, neighbors=2),
    3: dict(yaw=40, pitch=32, blink=0.80, away=0.75, miss_max=3, eyes=1, neighbors=3),
    4: dict(yaw=30, pitch=26, blink=0.70, away=0.65, miss_max=2, eyes=2, neighbors=3),
    5: dict(yaw=22, pitch=20, blink=0.60, away=0.55, miss_max=1, eyes=2, neighbors=3),
}
GAZE_DEFAULT = 3
GAZE_LABELS  = {0: "Off (identity only)", 1: "Very Relaxed", 2: "Relaxed", 3: "Balanced",
                4: "Strict", 5: "Very Strict"}

# ── liveness (blink challenge at face login) ──────────────────────────────────
# A blink is judged relative to the user's own resting eyelid level (see BlinkDetector).
LIVENESS_REQUIRED    = True
LIVENESS_RISE        = 0.15   # eyelid score must rise this far above the resting level …
LIVENESS_PEAK_MIN    = 0.30   # … and reach at least this absolute value
LIVENESS_WARMUP      = 6      # frames used to learn the resting level before judging
LIVENESS_HOLD_FRAMES = 15     # eyes shut longer than this (~1 s) is not a blink


def _apply_overrides():
    path = DATA_DIR / "gesture_tuning.json"
    if not path.exists():
        return
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as e:
        log.warning("Ignoring unreadable %s: %s", path, e)
        return
    g = globals()
    for key, value in data.items():
        if key.isupper() and key in g and not isinstance(g[key], dict):
            g[key] = value
            log.info("Tuning override: %s = %r", key, value)
        else:
            log.warning("Unknown tuning key ignored: %s", key)


_apply_overrides()
