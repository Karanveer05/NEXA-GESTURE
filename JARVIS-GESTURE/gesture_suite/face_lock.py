"""
face_lock.py - continuous identity + gaze verification for a running gesture session.

A background thread grabs the newest camera frame every ~0.67 s and decides
whether the enrolled user is sitting in front of the screen and looking at it.
The gesture loop only reads `user_present`, so it is never blocked by face work.

Per-check outcome (counters are consecutive misses; "miss_max" comes from the
user's gaze-sensitivity level):

  PATH C    right person, facing screen, eyes open and on screen → present
  PATH B    different person facing the screen → blocked after FACE_WRONG_MAX
  PATH TURN right person but head turned / eyes shut / looking away → blocked after miss_max
  PATH A    no face at all (hands in front, user left)  → blocked after FACE_NO_DETECT_MAX

Gaze uses MediaPipe Face Landmarker (head pose + eyelid + eye-direction
blendshapes). If that model is unavailable it falls back to the old Haar-cascade
eye count so the lock keeps working.
"""

import threading
import time

import cv2
import numpy as np

from . import gesture_config as cfg
from .app_config import get_logger
from .face_gaze import GazeAnalyzer, head_turned, is_attentive

log = get_logger("facelock")


class FaceLock:
    def __init__(self, user_id: str, gaze_level: int = cfg.GAZE_DEFAULT):
        self.user_id    = user_id
        self.gaze_level = gaze_level
        self.enabled    = True          # becomes False if init fails → lock is skipped

        self.user_present = True
        self.last_bbox    = None
        self.last_matched = False
        self._verified_once = False      # recognised at least once this session

        self._no_face_cnt = self._turned_cnt = self._wrong_cnt = self._no_eye_cnt = 0
        self._embedding = None
        self._sess = self._in_name = self._out_name = None
        self._eye1 = self._eye2 = None          # Haar fallback cascades

        self._frame = None
        self._frame_lock = threading.Lock()
        self._running = False
        self._thread = None

    # ── public API ────────────────────────────────────────────────────────────

    def set_gaze_level(self, level: int):
        self.gaze_level = max(0, min(5, int(level)))

    def submit(self, frame):
        """Hand the latest camera frame to the checker thread (cheap, non-blocking)."""
        with self._frame_lock:
            self._frame = frame

    def start(self) -> bool:
        """Load models and start the checker thread. Returns False if the lock is disabled."""
        try:
            from .face_auth import MODEL_PATH, _build_session, _load_db
            if not MODEL_PATH.exists():
                log.warning("ArcFace model not found – face-lock disabled.")
                return self._disable()
            names, embs = _load_db()
            if self.user_id not in names:
                log.warning("No face enrolled for '%s' – face-lock disabled.", self.user_id)
                return self._disable()
            self._embedding = embs[names.index(self.user_id)]
            self._sess, self._in_name, self._out_name = _build_session()
        except Exception as e:
            log.error("Face-lock init error: %s – disabled.", e)
            return self._disable()

        self.user_present = False       # locked until the first successful check
        self._running = True
        self._thread = threading.Thread(target=self._loop, daemon=True, name="FaceLock")
        self._thread.start()
        log.info("Face-lock active for '%s' (similarity >= %.2f)", self.user_id,
                 cfg.FACE_SIM_THRESH)
        return True

    def stop(self):
        self._running = False
        if self._thread:
            self._thread.join(timeout=2)
            self._thread = None

    # ── internals ─────────────────────────────────────────────────────────────

    def _disable(self) -> bool:
        self.enabled = False
        self.user_present = True
        return False

    def _loop(self):
        gaze = GazeAnalyzer()
        if gaze.available:
            log.info("Gaze detection: MediaPipe Face Landmarker")
        else:
            self._load_haar_eyes()
        interval = cfg.FACE_CHECK_EVERY / 30.0
        try:
            while self._running:
                time.sleep(interval)
                with self._frame_lock:
                    frame = self._frame
                if frame is None:
                    continue
                self.last_bbox, self.last_matched = self._check(frame, gaze)
        finally:
            gaze.close()

    def _load_haar_eyes(self):
        e1 = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_eye.xml")
        e2 = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_eye_tree_glasses.xml")
        self._eye1 = e1 if not e1.empty() else None
        self._eye2 = e2 if not e2.empty() else None
        log.info("Gaze detection: Haar eye-cascade fallback")

    def _haar_eyes_visible(self, crop, gz) -> bool:
        if gz["eyes"] <= 0 or (self._eye1 is None and self._eye2 is None):
            return True
        gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
        roi = gray[:int(gray.shape[0] * 0.80)]
        total = 0
        for ec in (self._eye1, self._eye2):
            if ec is not None:
                total += len(ec.detectMultiScale(roi, scaleFactor=1.03,
                                                 minNeighbors=gz["neighbors"], minSize=(8, 8)))
        return total >= gz["eyes"]

    def _mark_present(self):
        self.user_present = True
        self._no_face_cnt = self._turned_cnt = self._wrong_cnt = self._no_eye_cnt = 0

    def _check(self, frame, gaze):
        """One verification pass → (face bbox or None, matched?)."""
        try:
            from .face_auth import _detect_face, _embed
            gz = cfg.GAZE_LEVELS[self.gaze_level]
            metrics = gaze.analyse(frame) if gaze.available else None

            straight = _detect_face(frame)
            if straight is not None:
                crop, bbox = straight
                emb = _embed(self._sess, self._in_name, self._out_name, crop)
                sim = float(np.dot(self._embedding, emb))
                if sim < cfg.FACE_SIM_THRESH + 0.15:                # dim room: also judge a contrast-stretched copy
                    from .camera import stretch_contrast
                    emb2 = _embed(self._sess, self._in_name, self._out_name, stretch_contrast(crop))
                    sim = max(sim, float(np.dot(self._embedding, emb2)))

                if sim < cfg.FACE_SIM_THRESH:                       # PATH B
                    self._wrong_cnt += 1
                    self._turned_cnt = self._no_face_cnt = self._no_eye_cnt = 0
                    if self._wrong_cnt >= cfg.FACE_WRONG_MAX:
                        self.user_present = False
                    return bbox, False

                if metrics is not None:
                    attentive = is_attentive(metrics, gz)
                    turned = head_turned(metrics, gz)
                else:
                    attentive = self._haar_eyes_visible(crop, gz)   # fallback can't tell turn from shut eyes
                    turned = False

                if attentive:                                       # PATH C
                    self._verified_once = True
                    self._mark_present()
                    return bbox, True

                # right person, but not looking at the screen
                self._no_face_cnt = self._wrong_cnt = 0
                if turned:
                    self._turned_cnt += 1
                    self._no_eye_cnt = 0
                    if self._turned_cnt >= gz["miss_max"]:
                        self.user_present = False
                else:
                    self._no_eye_cnt += 1
                    self._turned_cnt = 0
                    if self._no_eye_cnt >= gz["miss_max"]:
                        self.user_present = False
                return bbox, False

            # No frontal face for ArcFace ---------------------------------------
            if gz.get("lenient") and self._verified_once:
                # Level 0 ("Off"): once the user has been recognised, looking away /
                # down / a turned or lost face must NOT pause gestures. Only a
                # different person facing the screen (PATH B) does.
                self._mark_present()
                return None, False

            if metrics is not None:
                # MediaPipe sees a face the frontal detector cannot use
                if head_turned(metrics, gz) or not is_attentive(metrics, gz):
                    self._turned_cnt += 1                           # PATH TURN
                    self._wrong_cnt = self._no_face_cnt = 0
                    if self._turned_cnt >= gz["miss_max"]:
                        self.user_present = False
                    return None, False
            else:
                for angle in cfg.FACE_TURN_ANGLES:                  # Haar fallback
                    h, w = frame.shape[:2]
                    M = cv2.getRotationMatrix2D((w // 2, h // 2), angle, 1.0)
                    if _detect_face(cv2.warpAffine(frame, M, (w, h))) is not None:
                        self._turned_cnt += 1
                        self._wrong_cnt = self._no_face_cnt = 0
                        if self._turned_cnt >= gz["miss_max"]:
                            self.user_present = False
                        return None, False

            self._no_face_cnt += 1                                  # PATH A
            self._turned_cnt = self._wrong_cnt = 0
            if self._no_face_cnt >= cfg.FACE_NO_DETECT_MAX:
                self.user_present = False
            return None, False

        except Exception as e:
            log.error("Face check error: %s", e)
            return None, False
