"""
camera.py - opening the webcam well, and reading it without lag or hangs.

Measured on the development PC: the camera delivers only ~17 fps through the DirectShow backend (the driver
picks long exposures indoors) but a steady 30 fps through Media Foundation (MSMF), so MSMF is tried first and
DirectShow is the fallback. Both are validated (threaded reads with a time-out, black virtual cameras skipped).

LatestFrameCapture keeps one reader thread that always stores only the NEWEST frame:
  * the processing loop can never fall behind and accumulate old frames (that is what makes a gesture
    controller feel laggy),
  * a camera that stops delivering frames (unplugged, driver stall) is noticed instead of freezing the loop,
  * the reader thread owns the device, so release can never crash a read that is still in progress.
"""
from __future__ import annotations

import threading
import time

import cv2

from .app_config import get_logger

log = get_logger("camera")

WIDTH, HEIGHT, FPS = 640, 480, 30
_BACKENDS = [("MSMF", getattr(cv2, "CAP_MSMF", 1400)), ("DSHOW", getattr(cv2, "CAP_DSHOW", 700))]

_active = threading.Event()          # set while gesture control owns the camera (other tools can check it)


def gesture_camera_active() -> bool:
    return _active.is_set()


def busy_message() -> str:
    return ("The camera is being used by gesture control right now. Stop gesture control first, "
            "then ask again.")


class CameraError(RuntimeError):
    pass


def threaded_read(cap, timeout: float = 2.0):
    """cap.read() that cannot hang the caller: (ok, frame), or (False, None) after `timeout` seconds."""
    out = {}

    def work():
        try:
            out["ok"], out["frame"] = cap.read()
        except Exception:
            out["ok"], out["frame"] = False, None
    t = threading.Thread(target=work, daemon=True)
    t.start()
    t.join(timeout)
    if "ok" not in out:
        return False, None
    return out["ok"], out["frame"]


def _try_open(index: int, backend: int, name: str):
    cap = cv2.VideoCapture(index, backend)
    if not cap.isOpened():
        cap.release()
        return None
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, WIDTH)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, HEIGHT)
    cap.set(cv2.CAP_PROP_FPS, FPS)
    good, black = 0, 0
    for attempt in range(20):
        ok, frame = threaded_read(cap, 2.5)
        if not ok or frame is None:
            if attempt == 0:                                  # first read failed or hung → broken
                break
            continue
        if frame.mean() > 8:
            good += 1
            if good >= 3:                                     # three real frames in a row of attempts
                return cap
        else:
            black += 1
            if black >= 8:                                    # virtual camera / lens cap
                break
        time.sleep(0.03)
    cap.release()
    return None


def open_camera(preferred: int = 0, indices=(0, 1, 2, 3), backends=None):
    """
    Open the first working camera. Returns (cap, backend_name, index). Raises CameraError.
    `preferred` is tried first. Total time is bounded; failures are logged, never raised mid-search.
    """
    order = []
    for idx in (preferred, *indices):
        if idx not in order:
            order.append(idx)
    for idx in order:
        for name, backend in (backends or _BACKENDS):
            try:
                cap = _try_open(idx, backend, name)
            except Exception as e:                            # a driver that throws must not stop the search
                log.warning("Camera %s via %s raised %s", idx, name, e)
                cap = None
            if cap is not None:
                log.info("Camera OK: index=%s backend=%s", idx, name)
                return cap, name, idx
            log.info("Camera %s via %s: not usable", idx, name)
    raise CameraError("No working camera found. Close other camera apps (Teams, Zoom, browser tabs) and try again.")


class LatestFrameCapture:
    """One thread reads continuously; read() returns the newest frame. See the module docstring."""

    FAIL_LIMIT = 150                      # consecutive failed reads (~3 s) before the camera is declared dead

    def __init__(self, cap, name: str = ""):
        self._cap = cap
        self.name = name
        self._lock = threading.Lock()
        self._frame = None
        self._seq = 0
        self._seen = 0
        self._new = threading.Event()
        self._stop = threading.Event()
        self.failed = False
        self.frames = 0
        self.last_frame_time = time.monotonic()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="CameraReader")
        self._thread.start()

    def _loop(self):
        fails = 0
        try:
            while not self._stop.is_set():
                try:
                    ok, frame = self._cap.read()
                except Exception:
                    ok, frame = False, None
                if ok and frame is not None:
                    fails = 0
                    with self._lock:
                        self._frame = frame
                        self._seq += 1
                        self.frames += 1
                        self.last_frame_time = time.monotonic()
                    self._new.set()
                else:
                    fails += 1
                    if fails >= self.FAIL_LIMIT:
                        self.failed = True
                        self._new.set()
                        break
                    time.sleep(0.02)
        finally:
            try:
                self._cap.release()                           # the reader owns the device
            except Exception:
                pass

    def read(self, timeout: float = 1.0):
        """The newest frame not returned before, or None on time-out / dead camera."""
        end = time.monotonic() + timeout
        while True:
            with self._lock:
                if self._seq != self._seen:
                    self._seen = self._seq
                    return self._frame
            if self.failed or self._stop.is_set():
                return None
            left = end - time.monotonic()
            if left <= 0:
                return None
            self._new.wait(min(left, 0.2))
            self._new.clear()

    def seconds_since_frame(self) -> float:
        return time.monotonic() - self.last_frame_time

    @property
    def alive(self) -> bool:
        return self._thread.is_alive() and not self.failed

    def release(self, timeout: float = 2.0) -> bool:
        """Stop reading and free the camera. True if the reader ended in time (False = a hung driver)."""
        self._stop.set()
        self._thread.join(timeout)
        ended = not self._thread.is_alive()
        if not ended:
            log.warning("Camera reader did not stop within %.1fs (driver hang?) - leaving it to finish by itself",
                        timeout)
        return ended


_DARK_BELOW = 95                      # average pixel value (0-255) under which a frame counts as dim
_TARGET_MEAN = 110                    # what a dim frame is brightened towards
_MAX_GAIN = 4.0


def brighten(frame):
    """
    Lift a dim camera image (evening room, auto-exposure not settled yet) so face and hand detectors can find
    what they would find in a normal picture. A LINEAR gain keeps contrast (a gamma curve lifts the blacks and
    washes the face out grey, which made the face model score a correct face far too low). Normal frames are
    returned untouched; a black (covered) lens is left alone.
    """
    if frame is None or getattr(frame, "size", 0) == 0:
        return frame
    try:
        mean = float(frame[::8, ::8].mean())                       # sampled: cheap
        if mean >= _DARK_BELOW or mean < 1.0:
            return frame
        gain = min(_MAX_GAIN, _TARGET_MEAN / mean)
        return cv2.convertScaleAbs(frame, alpha=gain, beta=0)      # saturating multiply, ~0.2 ms
    except Exception:                                              # never let image tweaking break the camera loop
        return frame


def stretch_contrast(img):
    """Per-channel 2%-98% contrast stretch (for judging a dim, low-contrast face crop). Returns a new image."""
    try:
        import numpy as np
        out = np.empty_like(img)
        for c in range(img.shape[2]):
            lo, hi = np.percentile(img[:, :, c], (2, 98))
            if hi - lo < 8:
                out[:, :, c] = img[:, :, c]
            else:
                out[:, :, c] = np.clip((img[:, :, c].astype(np.float32) - lo) * (255.0 / (hi - lo)), 0, 255)
        return out
    except Exception:
        return img


def ascii_text(text: str) -> str:
    """OpenCV's text renderer cannot draw characters like … — – ·; it prints each as '?'. Use plain ASCII."""
    return (str(text).replace("…", "...").replace("—", "-").replace("–", "-")
            .replace("·", "-").encode("ascii", "replace").decode("ascii"))


def mark_gesture_camera(active: bool) -> None:
    (_active.set if active else _active.clear)()
