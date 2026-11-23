"""
face_gaze.py - head-pose, eye-openness and eye-gaze from MediaPipe Face Landmarker.

Replaces the old Haar-cascade "count the eyes" test, which failed with glasses,
low light and downward glances. MediaPipe gives:
  * head yaw / pitch   – from the facial transformation matrix
  * eye-blink scores   – blendshapes eyeBlinkLeft / eyeBlinkRight
  * eye-gaze direction – blendshapes eyeLook{In,Out,Up,Down}{Left,Right}

Also provides BlinkDetector, used for the liveness check at face login.
"""

import math
from collections import deque
import urllib.request
from pathlib import Path

import numpy as np

from . import gesture_config as cfg
from .app_config import DATA_DIR, get_logger

log = get_logger("gaze")

HERE      = Path(__file__).resolve().parent.parent   # project root
MODEL_URL = ("https://storage.googleapis.com/mediapipe-models/face_landmarker/"
             "face_landmarker/float16/1/face_landmarker.task")
MODEL_NAME = "face_landmarker.task"


# ─────────────────────────────────────────────────────────────────────────────
#  Pure maths (unit-tested without a camera)
# ─────────────────────────────────────────────────────────────────────────────

def head_pose_from_matrix(matrix):
    """
    (yaw, pitch) in degrees from MediaPipe's 4x4 facial transformation matrix.
    A face looking straight at the camera gives a near-identity rotation, so
    both angles are ≈ 0. Only the magnitudes are used by the gaze check.
    """
    r = np.asarray(matrix, dtype=float)[:3, :3]
    sy = math.hypot(r[0, 0], r[1, 0])
    pitch = math.degrees(math.atan2(r[2, 1], r[2, 2]))
    yaw   = math.degrees(math.atan2(-r[2, 0], sy))
    # atan2 wraps near ±180° when the matrix is flipped; fold into [-90, 90]
    pitch = (pitch + 90) % 180 - 90 if abs(pitch) > 90 else pitch
    return yaw, pitch


def gaze_metrics(blendshapes: dict, matrix) -> dict:
    """Condense raw blendshape scores + pose matrix into the numbers we threshold."""
    g = blendshapes.get
    blink = (g("eyeBlinkLeft", 0.0) + g("eyeBlinkRight", 0.0)) / 2.0
    horiz = max((g("eyeLookOutLeft", 0.0) + g("eyeLookInRight", 0.0)) / 2.0,
                (g("eyeLookInLeft", 0.0) + g("eyeLookOutRight", 0.0)) / 2.0)
    vert  = max((g("eyeLookUpLeft", 0.0) + g("eyeLookUpRight", 0.0)) / 2.0,
                (g("eyeLookDownLeft", 0.0) + g("eyeLookDownRight", 0.0)) / 2.0)
    yaw, pitch = head_pose_from_matrix(matrix)
    return {"yaw": yaw, "pitch": pitch, "blink": blink, "away": max(horiz, vert)}


def is_attentive(metrics: dict, level_cfg: dict) -> bool:
    """True if the user is facing the screen with eyes open and pointed at it."""
    if abs(metrics["yaw"]) > level_cfg["yaw"] or abs(metrics["pitch"]) > level_cfg["pitch"]:
        return False
    if level_cfg["blink"] is not None and metrics["blink"] > level_cfg["blink"]:
        return False
    if level_cfg["away"] is not None and metrics["away"] > level_cfg["away"]:
        return False
    return True


def head_turned(metrics: dict, level_cfg: dict) -> bool:
    """True if the head itself (not just the eyes) is turned/tilted out of range."""
    return (abs(metrics["yaw"]) > level_cfg["yaw"]
            or abs(metrics["pitch"]) > level_cfg["pitch"])


class BlinkDetector:
    """
    Detects one blink *relative to the user's own resting eyelid level*.

    People (and cameras, glasses, screen glare) differ a lot: one person's open
    eyes score 0.05, another's 0.30, and real blinks may peak anywhere from 0.4 to
    0.9. So instead of fixed "open below X / closed above Y" thresholds, the
    resting level is estimated from the last ~3 s of scores (their 20th percentile)
    and a blink is a clear RISE above it that falls back at least half-way.

      * a still photo (constant score, even eyes-closed) never rises  → no blink
      * eyes held shut for more than `hold` frames                    → not a blink
      * tiny twitches below `peak_min`                                → not a blink
    """

    def __init__(self, rise=None, peak_min=None, warmup=None, hold=None):
        self.rise     = cfg.LIVENESS_RISE       if rise     is None else rise
        self.peak_min = cfg.LIVENESS_PEAK_MIN   if peak_min is None else peak_min
        self.warmup   = cfg.LIVENESS_WARMUP     if warmup   is None else warmup
        self.hold     = cfg.LIVENESS_HOLD_FRAMES if hold    is None else hold
        self._hist = deque(maxlen=45)
        self._seen = 0
        self._state = "open"
        self._peak = 0.0
        self._held = 0
        self.done = False

    @property
    def baseline(self) -> float:
        return float(np.percentile(self._hist, 20)) if self._hist else 0.0

    def update(self, blink_score: float) -> bool:
        if self.done:
            return True
        self._hist.append(float(blink_score))
        self._seen += 1
        if self._seen < self.warmup:                 # learn the resting level first
            return False
        base = self.baseline
        if self._state == "open":
            if blink_score >= max(self.peak_min, base + self.rise):
                self._state, self._peak, self._held = "closed", blink_score, 0
        else:
            self._peak = max(self._peak, blink_score)
            self._held += 1
            fell_back = (blink_score <= base + (self._peak - base) * 0.5
                         and blink_score <= self._peak - 0.12)
            if fell_back:
                self.done = True
            elif self._held > self.hold:             # stayed shut: not a blink, start over
                self._state = "open"
        return self.done


# ─────────────────────────────────────────────────────────────────────────────
#  MediaPipe wrapper
# ─────────────────────────────────────────────────────────────────────────────

def ensure_face_model():
    """Path to face_landmarker.task, downloading it once if needed (None on failure)."""
    for folder in (HERE, DATA_DIR):
        p = folder / MODEL_NAME
        if p.exists():
            return p
    for folder in (HERE, DATA_DIR):
        target = folder / MODEL_NAME
        try:
            log.info("Downloading %s …", MODEL_NAME)
            urllib.request.urlretrieve(MODEL_URL, str(target))
            return target
        except Exception as e:
            log.warning("Could not download face model to %s: %s", folder, e)
    return None


class GazeAnalyzer:
    """
    One FaceLandmarker instance. Not thread-safe – create one per thread.
    `available` is False when the model/library could not be loaded; callers then
    fall back to the old Haar-cascade eye test.
    """

    def __init__(self):
        self.available = False
        self._lm = None
        self._mp = None
        try:
            import mediapipe as mp
            import mediapipe.tasks as mpt
            path = ensure_face_model()
            if path is None:
                return
            opts = mpt.vision.FaceLandmarkerOptions(
                base_options=mpt.BaseOptions(model_asset_path=str(path)),
                running_mode=mpt.vision.RunningMode.IMAGE,
                num_faces=1,
                output_face_blendshapes=True,
                output_facial_transformation_matrixes=True)
            self._lm = mpt.vision.FaceLandmarker.create_from_options(opts)
            self._mp = mp
            self.available = True
        except Exception as e:
            log.warning("Face Landmarker unavailable (%s) – using Haar fallback", e)

    def analyse(self, bgr):
        """
        Returns None if no face is found, otherwise
        {"yaw","pitch","blink","away","bbox":(x1,y1,x2,y2)}.
        """
        if not self.available:
            return None
        import cv2
        h, w = bgr.shape[:2]
        rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
        res = self._lm.detect(self._mp.Image(image_format=self._mp.ImageFormat.SRGB, data=rgb))
        if not res.face_landmarks:
            return None
        shapes = {c.category_name: c.score for c in res.face_blendshapes[0]}
        matrix = res.facial_transformation_matrixes[0]
        m = gaze_metrics(shapes, matrix)
        lms = res.face_landmarks[0]
        xs = [p.x for p in lms]; ys = [p.y for p in lms]
        m["bbox"] = (max(0, int(min(xs) * w)), max(0, int(min(ys) * h)),
                     min(w, int(max(xs) * w)), min(h, int(max(ys) * h)))
        return m

    def close(self):
        try:
            if self._lm is not None:
                self._lm.close()
        except Exception:
            pass
        self._lm = None
        self.available = False
