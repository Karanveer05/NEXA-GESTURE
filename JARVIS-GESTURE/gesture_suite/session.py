"""
session.py - the one place that decides "who is signed in and may gestures run?".

Shared by the Gesture Hub (Qt window) and the voice/text plugin, so both obey the
same rules:

  * Gestures can only be started after a FACE sign-in (with the blink liveness
    check). Voice or chat can never bypass that.
  * Per-user settings (identity lock, eye sensitivity, gesture mapping) are loaded
    at sign-in and saved whenever they change.
  * Changes made while gestures run (sensitivity, mapping) apply immediately.

No Qt in here, so it can be unit-tested and used from any thread. Listeners are
called as listener(event, payload) from whatever thread caused the change; the
Qt side re-emits them as signals.

Events: "signed_in", "signed_out", "started", "stopped", "error", "settings"
"""

import re
import threading

from . import database as db
from . import gesture_actions as act
from .app_config import get_logger
from .gesture_config import (
    GAZE_DEFAULT, GAZE_LABELS,
    CURSOR_SPEEDS, CURSOR_SPEED_DEFAULT, CURSOR_SPEED_LABELS,
)

log = get_logger("session")

_WORD_LEVELS = [          # order matters: "very strict" must be tested before "strict"
    (r"\b(off|none|disable|disabled|ignore|never)\b", 0),
    (r"\bvery\s+relaxed\b|\bvery\s+loose\b|\bvery\s+low\b", 1),
    (r"\bvery\s+strict\b|\bvery\s+high\b|\bmaximum\b|\bmax\b", 5),
    (r"\brelaxed\b|\bloose\b|\blow\b|\blenient\b", 2),
    (r"\bstrict\b|\bhigh\b|\btight\b", 4),
    (r"\bbalanced\b|\bnormal\b|\bmedium\b|\bdefault\b|\bmiddle\b", 3),
]


def parse_level(value):
    """0-5 from a number or words ('off', 'relaxed', 'very strict', '4'). None if unclear."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return max(0, min(5, int(round(value))))
    text = str(value or "").strip().lower()
    if not text:
        return None
    m = re.search(r"\b([0-5])\b", text)
    if m:
        return int(m.group(1))
    for pattern, level in _WORD_LEVELS:
        if re.search(pattern, text):
            return level
    return None


_WORD_SPEEDS = [          # order matters: "very fast" must be tested before "fast"
    (r"\bturbo\b|\bvery\s+fast\b|\bfastest\b|\bmaximum\b|\bmax\b|\bsuper\b", 3),
    (r"\bfast\b|\bquick\b|\bquicker\b|\bfaster\b|\bhigh\b", 2),
    (r"\bnormal\b|\bdefault\b|\bslow\b|\bslower\b|\bmedium\b|\blow\b|\bprecise\b", 1),
]


def parse_speed(value):
    """1-3 from a number or words ('normal', 'fast', 'turbo', 'very fast'). None if unclear."""
    lo, hi = min(CURSOR_SPEEDS), max(CURSOR_SPEEDS)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return max(lo, min(hi, int(round(value))))
    text = str(value or "").strip().lower()
    if not text:
        return None
    m = re.search(r"\b([1-9])\b", text)
    if m:
        return max(lo, min(hi, int(m.group(1))))
    for pattern, speed in _WORD_SPEEDS:
        if re.search(pattern, text):
            return speed
    return None


class GestureSession:
    def __init__(self, engine_factory=None):
        self._lock = threading.RLock()
        self._listeners = []
        self._engine_factory = engine_factory
        self.user = None
        self.engine = None
        self.last_error = ""
        self.gaze_level = GAZE_DEFAULT
        self.cursor_speed = CURSOR_SPEED_DEFAULT
        self.face_lock = True
        self.mapping = act.default_mapping()
        self._was_running = False
        try:
            db.init_db()
        except Exception as e:                    # pragma: no cover - disk problems
            log.error("Could not initialise the database: %s", e)

    # ── listeners ─────────────────────────────────────────────────────────────
    def add_listener(self, fn):
        with self._lock:
            if fn not in self._listeners:
                self._listeners.append(fn)

    def remove_listener(self, fn):
        with self._lock:
            if fn in self._listeners:
                self._listeners.remove(fn)

    def _notify(self, event, payload=None):
        with self._lock:
            listeners = list(self._listeners)
        for fn in listeners:
            try:
                fn(event, payload)
            except Exception as e:
                log.warning("Session listener failed: %s", e)

    # ── sign in / out ─────────────────────────────────────────────────────────
    @property
    def signed_in(self) -> bool:
        return self.user is not None

    def sign_in_with_face(self, timeout: int = 30):
        """Camera + ArcFace + blink liveness. Returns (ok, message)."""
        try:
            from . import face_auth
            ok, data = face_auth.verify_face(timeout_sec=timeout)
        except Exception as e:
            log.error("Face sign-in error: %s", e)
            ok, data = False, str(e)
        if not ok:
            return False, data
        return self._finish_sign_in(data)

    def _finish_sign_in(self, user_id):
        user = db.get_user(user_id)
        if not user:
            return False, (f"Face matched ({user_id}) but there is no account record. "
                           "Ask the admin to re-create your account.")
        if user["role"] != "user":
            return False, "Admin accounts sign in with a password, not a face scan."
        if not user["active"]:
            db.log_login(user_id, "FAIL")
            return False, "Account deactivated. Contact the admin."
        db.log_login(user_id, "SUCCESS")
        self.stop()
        with self._lock:
            self.user = user
            self._load_settings(user_id)
            self.last_error = ""
        log.info("Signed in: %s", user_id)
        self._notify("signed_in", user)
        return True, f"Welcome, {user['name']}!"

    def sign_out(self):
        self.stop()
        with self._lock:
            self.user = None
        self._notify("signed_out")

    # ── settings (persisted per user) ─────────────────────────────────────────
    def _load_settings(self, uid):
        try:
            level = int(db.get_user_setting(uid, "gaze_level", GAZE_DEFAULT))
        except (TypeError, ValueError):
            level = GAZE_DEFAULT
        self.gaze_level = max(0, min(5, level))
        self.cursor_speed = parse_speed(
            db.get_user_setting(uid, "cursor_speed", CURSOR_SPEED_DEFAULT)) or CURSOR_SPEED_DEFAULT
        self.face_lock = db.get_user_setting(uid, "face_lock", "1") == "1"
        self.mapping = act.normalize_mapping(db.get_user_json(uid, "gesture_map"))

    def set_gaze_level(self, level):
        level = parse_level(level)
        if level is None:
            return False
        self.gaze_level = level
        if self.user:
            db.set_user_setting(self.user["user_id"], "gaze_level", level)
        if self.engine:
            self.engine.set_gaze_sensitivity(level)
        self._notify("settings", "gaze_level")
        return True

    def set_cursor_speed(self, speed):
        speed = parse_speed(speed)
        if speed is None:
            return False
        self.cursor_speed = speed
        if self.user:
            db.set_user_setting(self.user["user_id"], "cursor_speed", speed)
        if self.engine:
            self.engine.set_cursor_speed(speed)
        self._notify("settings", "cursor_speed")
        return True

    def set_face_lock(self, on: bool):
        self.face_lock = bool(on)
        if self.user:
            db.set_user_setting(self.user["user_id"], "face_lock", "1" if on else "0")
        self._notify("settings", "face_lock")

    def set_mapping(self, mapping):
        self.mapping = act.normalize_mapping(mapping)
        if self.user:
            db.set_user_json(self.user["user_id"], "gesture_map", self.mapping)
        if self.engine:
            self.engine.set_mapping(self.mapping)
        self._notify("settings", "mapping")

    # ── engine ────────────────────────────────────────────────────────────────
    def is_running(self) -> bool:
        eng = self.engine
        return bool(eng and eng.running and eng.is_alive())

    def start(self):
        """Start gesture control for the signed-in user. Returns (ok, message)."""
        with self._lock:
            if not self.user:
                return False, "Not signed in. Sign in with your face first."
            if self.is_running():
                return True, "Gesture control is already running."
            if self._engine_factory is not None:
                factory = self._engine_factory
            else:
                from .gesture_engine import GestureEngine as factory
            self.last_error = ""
            try:
                self.engine = factory(user_id=self.user["user_id"], cam_index=0, show_window=True,
                                      face_lock=self.face_lock, gaze_level=self.gaze_level,
                                      mapping=self.mapping, cursor_speed=self.cursor_speed)
                self.engine.start(on_error=self._on_engine_error)
            except Exception as e:                    # a missing library, a bad driver ... must not crash the caller
                log.exception("Could not start gesture control")
                self.engine = None
                self.last_error = f"{type(e).__name__}: {e}"
                return False, f"Gesture control could not start: {self.last_error}"
            self._was_running = True
        self._notify("started")
        return True, "Gesture control started."

    def _on_engine_error(self, msg):
        self.last_error = str(msg)
        log.error("Engine error: %s", msg)
        self._notify("error", self.last_error)

    def stop(self):
        with self._lock:
            eng, self.engine = self.engine, None
            was = self._was_running
            self._was_running = False
        if eng is not None:
            try:
                eng.stop()
            except Exception as e:
                log.warning("Engine stop failed: %s", e)
        if was:
            self._notify("stopped")

    def refresh(self) -> bool:
        """Detect an engine that ended by itself (ESC in the camera window, camera error)."""
        running = self.is_running()
        if self._was_running and not running:
            self.stop()
        return running

    # ── text for voice / chat answers ─────────────────────────────────────────
    def status_text(self) -> str:
        if not self.user:
            return "Nobody is signed in. Gesture control needs a face sign-in first."
        lock = "on" if self.face_lock else "off"
        state = "running" if self.is_running() else "off"
        return (f"{self.user['name']} is signed in. Gesture control is {state}. "
                f"Identity lock is {lock}, eye sensitivity is {GAZE_LABELS[self.gaze_level]} "
                f"({self.gaze_level} of 5). Cursor speed is "
                f"{CURSOR_SPEED_LABELS[self.cursor_speed]}.")


_warm = threading.Event()


def warm_up() -> None:
    """
    Import the heavy libraries (OpenCV, MediaPipe, ONNX Runtime) in the BACKGROUND, once. Importing them takes
    2-4 seconds; doing it inside the Start button's click handler froze the whole window. Called when the
    Gesture Hub is first shown, so by the time the user presses Start everything is already loaded.
    """
    if _warm.is_set():
        return
    _warm.set()

    def work():
        try:
            from . import gesture_engine, face_auth, face_lock   # noqa: F401
            log.info("Gesture libraries pre-loaded")
        except Exception as e:                                    # Start will report the real problem
            log.warning("Pre-loading the gesture libraries failed: %s", e)
    threading.Thread(target=work, daemon=True, name="GestureWarmUp").start()


_session = None
_session_lock = threading.Lock()


def get_session() -> GestureSession:
    global _session
    with _session_lock:
        if _session is None:
            _session = GestureSession()
        return _session
