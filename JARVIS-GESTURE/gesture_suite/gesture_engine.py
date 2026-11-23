"""
gesture_engine.py  –  Combined 1-hand + 2-hand (MediaPipe Tasks API 0.10.x)
1 HAND  : cursor, left-click, right-click, drag, scroll, palm-swipe
2 HANDS : zoom, index-finger volume/brightness, window-switch, pause/play,
          minimize, maximize

Structure (this file only orchestrates; the details live in small modules):
  gesture_config      – every tunable number
  gesture_classifier  – pure hand-pose maths (unit-tested)
  gesture_actions     – what gestures DO (volume, brightness, windows, mapping)
  face_lock / face_gaze – identity + gaze verification in a background thread
"""
import os, logging, threading, time, urllib.request
from pathlib import Path
from collections import deque
from types import SimpleNamespace

os.environ["TF_CPP_MIN_LOG_LEVEL"]  = "3"
os.environ["GLOG_minloglevel"]      = "2"
os.environ["MEDIAPIPE_DISABLE_GPU"] = "1"
logging.getLogger("mediapipe").setLevel(logging.CRITICAL)

import cv2
import mediapipe as mp
import mediapipe.tasks as mpt
import numpy as np
import pyautogui

from . import camera
from . import gesture_actions as act
from . import gesture_classifier as gc
from .app_config import get_logger
from .face_lock import FaceLock
from .gesture_config import (
    LOCK2, LOCK2_MISS_MAX, STABLE, PINCH_T, ZOOM_CD, ZOOM_DB, ZOOM_STEP,
    SWIPE_BUF, SWIPE_CD, SWIPE_VEL, SWIPE_DB, PAUSE_CD, IDX_BUF, IDX_CD,
    PINKY_T, MINMAX_CD, MIN2_WIN, PINCH1, MID3D, TRIPLE, TRIPLE_REL, DRAG_HOLD,
    CLICK_CD, SCROLL_CD, AMP, SMOOTH_A, DEAD, SWIPE1_CD, VEL_T, WRIST_H,
    GAZE_DEFAULT,
    FIST_RELEASE, CURSOR_SPEEDS, CURSOR_SPEED_DEFAULT,
)

log = get_logger("engine")

# OpenCV spawns one worker per CPU core by default; the image operations here are tiny, so a small pool is
# plenty and stops it competing with MediaPipe / ONNX for the CPU.
cv2.setNumThreads(2)

FACE_SUBMIT_SECONDS = 0.25       # hand the face thread a fresh frame this often (it only checks ~every 0.67 s)
IDLE_AFTER = 2.0                 # seconds without a hand before the engine starts analysing fewer frames
IDLE_DEEP_AFTER = 8.0            # ... and fewer still after this long


def idle_stride(idle_seconds: float) -> int:
    """
    Analyse every Nth frame. With a hand in view every frame is analysed (smooth, low latency). After a few
    quiet seconds nobody is gesturing, so the (CPU-hungry) hand model runs on every 2nd, then every 3rd frame:
    roughly halving the CPU use while idle. A hand appearing is noticed within one stride (<= 100 ms) and the
    full rate resumes immediately.
    """
    if idle_seconds >= IDLE_DEEP_AFTER:
        return 3
    if idle_seconds >= IDLE_AFTER:
        return 2
    return 1
MAX_CONSECUTIVE_ERRORS = 25      # per-frame errors in a row before the engine gives up and tells the user
STALL_SECONDS = 3.0              # no camera frame for this long = the camera stalled
MAX_REOPENS = 3                  # how many times a stalled/unplugged camera is re-opened before giving up
STABLE_SECONDS = 10.0            # the retry counter resets only after the camera has run this long without trouble

HERE       = Path(__file__).resolve().parent.parent   # project root
MODEL_PATH = HERE / "hand_landmarker.task"
MODEL_URL  = "https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker/float16/1/hand_landmarker.task"


# ── drawing helpers ───────────────────────────────────────────────────────────
def _hud(f, txt, y, sc=0.62):
    cv2.putText(f, camera.ascii_text(txt), (10, y), cv2.FONT_HERSHEY_SIMPLEX, sc, (255, 255, 255), 2, cv2.LINE_AA)


def _draw_hand(frame, lms, w, h):
    for c in mpt.vision.HandLandmarksConnections.HAND_CONNECTIONS:
        a = lms[c.start]; b = lms[c.end]
        cv2.line(frame, (int(a.x*w), int(a.y*h)), (int(b.x*w), int(b.y*h)), (0, 200, 0), 2)


def _ensure_model():
    if not MODEL_PATH.exists():
        log.info("Downloading hand_landmarker.task …")
        urllib.request.urlretrieve(MODEL_URL, str(MODEL_PATH))
        log.info("Hand model ready.")


# ═══════════════════════════════════════════════════════════════════════════════
class GestureEngine:
    def __init__(self, user_id="unknown", cam_index=0, show_window=True, face_lock=True,
                 gaze_level=GAZE_DEFAULT, mapping=None, cursor_speed=CURSOR_SPEED_DEFAULT):
        self.user_id = user_id; self.cam_index = cam_index; self.show_window = show_window
        self.face_lock  = face_lock              # False → skip identity verification
        self.gaze_level = gaze_level             # 1 relaxed … 5 strict (adjustable live)
        self.cursor_speed = CURSOR_SPEED_DEFAULT
        self.set_cursor_speed(cursor_speed)      # 1 normal … 3 turbo (adjustable live)
        self.mapping    = act.normalize_mapping(mapping)
        self.running = False; self._thread = None
        self._log_id = None; self._started_at = None; self._on_error = None
        self._face = None                        # FaceLock, created in _run
        self._last_face_submit = 0.0

    # ── live settings ─────────────────────────────────────────────────────────
    def set_gaze_sensitivity(self, level: int):
        """Change gaze/eye strictness (0 off, 1 relaxed … 5 strict). Safe while running."""
        self.gaze_level = max(0, min(5, int(level)))
        if self._face:
            self._face.set_gaze_level(self.gaze_level)

    def set_cursor_speed(self, level: int):
        """Change pointer speed (1 normal, 2 fast, 3 turbo). Safe while running."""
        try:
            level = int(level)
        except (TypeError, ValueError):
            level = CURSOR_SPEED_DEFAULT
        self.cursor_speed = max(min(CURSOR_SPEEDS), min(max(CURSOR_SPEEDS), level))

    def set_mapping(self, mapping):
        """Swap the gesture → action mapping. Safe while running."""
        self.mapping = act.normalize_mapping(mapping)

    # ── lifecycle ─────────────────────────────────────────────────────────────
    def start(self, on_error=None):
        if self.running:
            return
        if self._thread is not None and self._thread.is_alive():      # the previous run has not finished closing
            log.warning("start() ignored: the previous session is still shutting down")
            if on_error:
                on_error("Gesture control is still shutting down - try again in a moment.")
            return
        self._on_error = on_error; self.running = True
        self._thread = threading.Thread(target=self._run, daemon=True); self._thread.start()
        try:
            from .database import log_gesture_start
            from datetime import datetime
            self._started_at = datetime.now().isoformat()
            self._log_id = log_gesture_start(self.user_id)
        except Exception as e:
            log.warning("Could not log gesture start: %s", e)

    def stop(self):
        """Safe to call any number of times, from any thread."""
        self.running = False
        try:
            act.alt_end()
        except Exception:
            pass
        t = self._thread
        if t is not None and t is not threading.current_thread():
            t.join(timeout=4)
            if t.is_alive():                                    # camera driver hang: keep the reference so a
                log.warning("Engine thread did not stop in 4 s")  # new start() cannot run a second engine beside it
            else:
                self._thread = None
        try:
            from .database import log_gesture_stop
            if self._log_id and self._started_at:
                log_gesture_stop(self._log_id, self._started_at)
        except Exception as e:
            log.warning("Could not log gesture stop: %s", e)
        self._log_id = None                                     # log the end of a session only once

    def is_alive(self):
        return self._thread is not None and self._thread.is_alive()

    # ── camera ────────────────────────────────────────────────────────────────
    # ── error reporting ───────────────────────────────────────────────────────
    def _fail(self, msg: str) -> None:
        """A fatal problem: log it, stop, and tell whoever started us (the UI shows it)."""
        log.error(msg)
        self.running = False
        cb = self._on_error
        if cb:
            try:
                cb(msg)
            except Exception:
                log.exception("on_error callback failed")

    def _show(self, frame):
        if not self.show_window:
            return
        cv2.imshow("Gesture Controller", frame)
        if (cv2.waitKey(1) & 0xFF) == 27:                       # Esc stops gesture control
            log.info("Stopping: Esc was pressed in the camera window")
            self.running = False
            return
        try:                                                    # the user closed the camera window with the X
            if cv2.getWindowProperty("Gesture Controller", cv2.WND_PROP_VISIBLE) < 1:
                log.info("Stopping: the camera window was closed")
                self.running = False
        except cv2.error:
            pass

    def _open_reader(self):
        cap, backend, index = camera.open_camera(self.cam_index)
        return camera.LatestFrameCapture(cap, f"{backend}:{index}")

    # ═════════════════════════════════════════════════════════════════════════
    #  Main loop
    # ═════════════════════════════════════════════════════════════════════════
    def _run(self):
        """Thread entry. Nothing that happens inside may kill the thread silently or leave the camera held."""
        try:
            self._run_loop()
        except Exception as e:                                  # last line of defence
            log.exception("Gesture engine crashed")
            self._fail(f"Gesture control stopped because of an unexpected error: {type(e).__name__}: {e}")
        finally:
            self.running = False
            camera.mark_gesture_camera(False)

    def _run_loop(self):
        try:
            _ensure_model()
        except Exception as e:
            self._fail(f"Model download failed: {e}")
            return

        try:
            reader = self._open_reader()
        except camera.CameraError as e:
            self._fail(str(e))
            return
        camera.mark_gesture_camera(True)
        landmarker = None
        st = None
        try:
            try:
                act.volume_init()                               # COM must be set up on THIS thread
            except Exception as e:
                log.warning("Volume init failed: %s", e)
            if not act.HAS_PYCAW:
                log.info("Volume: media-key fallback in use")
            if not act.HAS_SBC:
                log.info("Brightness: PowerShell/WMI fallback in use (sbc not installed)")

            hl_opts = mpt.vision.HandLandmarkerOptions(
                base_options=mpt.BaseOptions(model_asset_path=str(MODEL_PATH)),
                running_mode=mpt.vision.RunningMode.VIDEO,
                num_hands=2,
                min_hand_detection_confidence=0.50,
                min_hand_presence_confidence=0.50,
                min_tracking_confidence=0.50)
            landmarker = mpt.vision.HandLandmarker.create_from_options(hl_opts)

            st = self._new_state()
            if self.face_lock:
                self._face = FaceLock(self.user_id, self.gaze_level)
                if not self._face.start():
                    self.face_lock = False
                    self._face = None

            frame_idx = errors = reopens = 0
            last_ts = 0
            last_reopen = 0.0
            idle_since = time.monotonic()
            while self.running:
                frame = reader.read(timeout=1.0)
                if frame is None:                               # nothing new for a second
                    if reader.failed or reader.seconds_since_frame() > STALL_SECONDS:
                        if reopens >= MAX_REOPENS:
                            self._fail("The camera stopped working and could not be re-opened. "
                                       "Check that it is connected and not used by another app.")
                            break
                        reopens += 1
                        last_reopen = time.monotonic()
                        log.warning("Camera stalled - re-opening (%s of %s)", reopens, MAX_REOPENS)
                        reader.release()
                        try:
                            reader = self._open_reader()
                        except camera.CameraError as e:
                            self._fail(str(e))
                            break
                    elif self.show_window:
                        cv2.waitKey(1)                          # keep the window responsive while waiting
                    continue
                if reopens and time.monotonic() - last_reopen > STABLE_SECONDS:
                    reopens = 0                                  # a camera that flaps (frames, stall, frames ...) is not 'fixed'
                frame_idx += 1
                try:
                    now = time.time()
                    stride = idle_stride(time.monotonic() - idle_since)
                    if stride > 1 and frame_idx % stride:
                        self._show_idle(frame)                  # quiet period: skip the hand model on this frame
                        continue
                    ts = max(int(now * 1000), last_ts + 1)       # MediaPipe needs strictly rising timestamps
                    last_ts = ts
                    hands = self._process_frame(st, frame, landmarker, ts, now)
                    if hands:
                        idle_since = time.monotonic()
                    errors = 0
                except Exception as e:
                    errors += 1
                    if errors <= 3 or errors % 50 == 0:
                        log.exception("Frame error #%s: %s", errors, e)
                    self._release_inputs(st)                    # never leave a key or mouse button held
                    if errors >= MAX_CONSECUTIVE_ERRORS:
                        self._fail("Gesture control stopped after repeated internal errors "
                                   f"(last: {type(e).__name__}: {e}). See app.log for details.")
                        break
        finally:
            self._release_inputs(st)
            if self._face:
                try:
                    self._face.stop()
                except Exception:
                    log.exception("face lock stop failed")
                self._face = None
            reader.release()
            if landmarker is not None:
                try:
                    landmarker.close()
                except Exception:
                    pass
            if self.show_window:
                try:
                    cv2.destroyAllWindows()
                except Exception:
                    pass
            log.info("GestureEngine stopped for %s", self.user_id)

    def _release_inputs(self, st) -> None:
        """Let go of Alt and the mouse button (called on errors and on exit)."""
        try:
            act.alt_end()
        except Exception:
            pass
        if st is not None and getattr(st, "drag", False):
            try:
                pyautogui.mouseUp()
            except Exception:
                pass
            st.drag = False

    def _show_idle(self, frame) -> None:
        """A frame whose analysis was skipped: just keep the camera window moving."""
        if not self.show_window:
            return
        frame = camera.brighten(cv2.flip(frame, 1))
        _hud(frame, "SHOW HAND(S) TO ACTIVATE", 30)
        _hud(frame, f"User: {self.user_id} {'[LOCKED]' if self._face else ''}", frame.shape[0] - 12, 0.45)
        self._show(frame)

    def _process_frame(self, st, frame, landmarker, ts, now) -> int:
        """Analyse one frame. Returns how many hands were seen (0, 1 or 2)."""
        frame = camera.brighten(cv2.flip(frame, 1))      # dim room: hands and face stay detectable
        h, w = frame.shape[:2]

        if self._face and now - self._last_face_submit >= FACE_SUBMIT_SECONDS:   # share a frame (rarely)
            self._last_face_submit = now
            self._face.submit(frame.copy())

        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        det = landmarker.detect_for_video(mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb), ts)
        n = len(det.hand_landmarks) if det.hand_landmarks else 0

        # ── face-lock gate: pause ALL gestures when the user is not verified ──
        if self._face and not self._face.user_present:
            self._release_inputs(st)
            self._draw_blocked(frame, w, h)
            self._show(frame)
            return n

        if self._face and self._face.last_bbox:
            x1, y1, x2, y2 = self._face.last_bbox
            color = (0, 220, 80) if self._face.last_matched else (0, 140, 255)
            cv2.rectangle(frame, (x1, y1), (x2, y2), color, 2)
            label = f"OK: {self.user_id}" if self._face.last_matched else "Verifying..."
            cv2.putText(frame, label, (x1, max(20, y1 - 8)),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.50, color, 1, cv2.LINE_AA)

        if n == 2:
            if self._two_hands(st, frame, det.hand_landmarks, w, h, now):
                self._show(frame)
                return n
        elif n == 1:
            self._one_hand(st, frame, det.hand_landmarks[0], w, h, now)
        else:
            self._no_hand(st, frame)

        lock_tag = "[LOCKED]" if self._face else ""
        _hud(frame, f"User: {self.user_id} {lock_tag}", frame.shape[0] - 12, 0.45)
        self._show(frame)
        return n

    # ── per-session mutable state ─────────────────────────────────────────────
    def _new_state(self):
        cur = pyautogui.position()
        return SimpleNamespace(
            # 2-hand
            lock2=0, lock2_miss=0, D0=None,
            swp=deque(maxlen=SWIPE_BUF),
            riy=deque(maxlen=IDX_BUF), liy=deque(maxlen=IDX_BUF),
            tz=0.0, tp=0.0, ts=0.0, t_analog={"left_index_move": 0.0, "right_index_move": 0.0},
            tmR=0.0, tmL=0.0, ms=0, lmt=0.0, ptL=False, ptR=False,
            sf=0, so=0, sir=0, sil=0,
            fl=False, fnf=0,                     # both-fists latch / frames since the fists last looked closed
            # 1-hand
            drag=False, pd=False, mpd=False, cm=False,
            lfp=None, lcp=cur, scp=cur, lst=0.0, lct=0.0, lscrt=0.0,
            wh=deque(maxlen=WRIST_H), drag_pending=False, drag_pending_t=0.0,
            # screen geometry (primary size sets pointer speed; virtual desktop = clamp area)
            sw=pyautogui.size()[0], sh=pyautogui.size()[1], vscreen=act.virtual_screen(),
        )

    def _draw_blocked(self, frame, w, h):
        overlay = frame.copy()
        cv2.rectangle(overlay, (0, 0), (w, h), (0, 0, 50), -1)
        cv2.addWeighted(overlay, 0.45, frame, 0.55, 0, frame)
        _hud(frame, "USER NOT DETECTED", 30, 0.80)
        _hud(frame, "GESTURES PAUSED  -  Look at camera", 58, 0.55)
        _hud(frame, f"Expected: {self.user_id}", 84, 0.48)
        bbox = self._face.last_bbox
        if bbox:
            x1, y1, x2, y2 = bbox
            cv2.rectangle(frame, (x1, y1), (x2, y2), (0, 50, 220), 2)
            cv2.putText(frame, "Unknown", (x1, max(20, y1-8)),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 50, 220), 2, cv2.LINE_AA)

    # ═════════════════════════════════════════════════════════════════════════
    #  2 HANDS
    # ═════════════════════════════════════════════════════════════════════════
    def _two_hands(self, st, frame, hands, w, h, now) -> bool:
        """Returns True when the frame is already complete and the loop should `continue`."""
        m = self.mapping
        st.lock2_miss = 0                              # hands visible — reset grace counter
        if st.drag: pyautogui.mouseUp(); st.drag = False
        st.cm = st.pd = st.mpd = False; st.wh.clear()

        lmsA, lmsB = hands[0], hands[1]
        pA = gc.lm2px(lmsA, w, h); pB = gc.lm2px(lmsB, w, h)

        st.lock2 += 1
        if st.lock2 < LOCK2:
            act.alt_end(); _hud(frame, f"Locking {st.lock2}/{LOCK2}…", 30)
            return True

        lp, rp = (pA, pB) if gc.ctr(pA)[0] <= gc.ctr(pB)[0] else (pB, pA)
        for lms in (lmsA, lmsB): _draw_hand(frame, lms, w, h)

        cL = gc.ctr(lp); cR = gc.ctr(rp)
        mid = ((cL[0]+cR[0])*.5, (cL[1]+cR[1])*.5)
        _hud(frame, "2-HAND ACTIVE", 30, 0.58)

        # ZOOM (both hands pinching, spread / close)
        piL = gc.pinch_ratio(lp) < PINCH_T; piR = gc.pinch_ratio(rp) < PINCH_T
        if piL and piR:
            act.alt_end(); D = gc.l2(cL, cR)
            if st.D0 is None: st.D0 = D
            dpx = D - st.D0
            if (now-st.tz) >= ZOOM_CD and abs(dpx) > ZOOM_DB:
                steps = max(1, int(abs(dpx)/ZOOM_DB))
                act.zoom(ZOOM_STEP*steps*(1 if dpx > 0 else -1))
                _hud(frame, "ZOOM IN" if dpx > 0 else "ZOOM OUT", 70)
                st.tz = now; st.D0 = D
            st.swp.clear(); st.riy.clear(); st.liy.clear()
            st.sf = st.so = st.sir = st.sil = 0
            st.fl = False; st.fnf = 0
            return False

        st.D0 = None
        tL = gc.pinch_ratio(lp, 4, 20) < PINKY_T; tR = gc.pinch_ratio(rp, 4, 20) < PINKY_T
        tLe = tL and not st.ptL; tRe = tR and not st.ptR
        st.ptL, st.ptR = tL, tR

        # ── RIGHT pinky+thumb: touch twice (within MIN2_WIN) to confirm ────────
        a_r = m["right_pinky_twice"]
        if tRe and (now-st.tmR) >= MINMAX_CD:
            if a_r != "none":
                if st.ms == 1 and (now-st.lmt) <= MIN2_WIN:
                    _hud(frame, act.run_instant(a_r) or "", 70); st.ms = 0
                else:
                    _hud(frame, f"Touch again: {act.ACTIONS[a_r][0]}", 70)
                    st.ms = 1; st.lmt = now
            st.tmR = now
        if st.ms == 1 and (now-st.lmt) > MIN2_WIN: st.ms = 0        # hint expired

        # ── LEFT pinky+thumb: single touch ─────────────────────────────────────
        if tLe and (now-st.tmL) >= MINMAX_CD:
            label = act.run_instant(m["left_pinky_touch"])
            if label: _hud(frame, label, 95)
            st.tmL = now

        fiL = gc.is_fist(lp); fiR = gc.is_fist(rp)
        opL = gc.is_open(lp); opR = gc.is_open(rp)
        iL = gc.is_index_only(lp); iR = gc.is_index_only(rp)
        st.sf  = st.sf+1  if (fiL and fiR) else 0
        st.so  = st.so+1  if (opL and opR) else 0
        st.sir = st.sir+1 if iR else 0
        st.sil = st.sil+1 if iL else 0

        # Both fists fire ONCE per pose. Holding the fists up used to re-fire every PAUSE_CD (0.7 s), toggling
        # pause/play over and over. The pose has to be released (FIST_RELEASE frames without it) before it can
        # fire again, so one tracking glitch while the fists stay up does not count as a release.
        if fiL and fiR: st.fnf = 0
        else:           st.fnf += 1
        if st.fnf >= FIST_RELEASE: st.fl = False

        a_sw = m["both_palms_swipe"]
        if st.sf >= STABLE:                                           # both fists
            act.alt_end()
            if not st.fl and (now-st.tp) >= PAUSE_CD:
                label = act.run_instant(m["both_fists"])
                if label: _hud(frame, label, 120)
                st.tp = now; st.fl = True
        elif st.so >= STABLE:                                         # both open palms
            if a_sw == "window_switch": act.alt_start()
            else: act.alt_end()
            if a_sw != "none":
                st.swp.append(mid[0])
                if len(st.swp) >= 3 and (now-st.ts) >= SWIPE_CD:
                    diffs = [st.swp[i]-st.swp[i-1] for i in range(1, len(st.swp))]
                    vel = sum(diffs)/len(diffs)
                    if abs(st.swp[-1]-st.swp[0]) < SWIPE_DB: vel = 0.
                    if abs(vel) >= SWIPE_VEL:
                        label = act.run_swipe(a_sw, vel > 0, alt_held=(a_sw == "window_switch"))
                        if label: _hud(frame, label, 145)
                        st.ts = now; st.swp.clear()
        else:
            st.swp.clear(); act.alt_end()
            self._analog(st, frame, "right_index_move", st.sir, rp, st.riy, 170, now)
            self._analog(st, frame, "left_index_move",  st.sil, lp, st.liy, 195, now)
        return False

    def _analog(self, st, frame, trigger, count, pts, buf, y_hud, now):
        """Index finger up/down → volume or brightness (whichever the mapping says)."""
        a = act.ANALOG.get(self.mapping[trigger])
        if a is None or count < STABLE:
            buf.clear(); return
        buf.append(pts[8][1])
        if len(buf) >= 2 and (now - st.t_analog[trigger]) >= IDX_CD:
            dy = buf[-1] - buf[0]; ady = abs(dy)
            if ady >= a["thr"]:
                sc = min(1., ady / a["scl"])
                step = int(a["mn"] + (a["mx"] - a["mn"]) * sc)
                up = (dy < 0) ^ a["invert"]
                a["apply"](+step if up else -step)
                _hud(frame, f"{a['label']} {'UP' if up else 'DN'} +{step}", y_hud)
                st.t_analog[trigger] = now; buf.clear()

    # ═════════════════════════════════════════════════════════════════════════
    #  1 HAND
    # ═════════════════════════════════════════════════════════════════════════
    def _one_hand(self, st, frame, lms, w, h, now):
        # Grace period: don't instantly reset the 2-hand lock on a single dropped frame
        st.lock2_miss += 1
        if st.lock2_miss >= LOCK2_MISS_MAX: st.lock2 = 0
        st.swp.clear(); st.riy.clear(); st.liy.clear()
        st.D0 = None; act.alt_end(); st.ms = 0; st.ptL = st.ptR = False
        st.sf = st.so = st.sir = st.sil = 0
        st.fl = False; st.fnf = 0

        _draw_hand(frame, lms, w, h)

        th, th2, ix, mx, wr = lms[4], lms[2], lms[8], lms[12], lms[0]
        st.wh.append((now, wr.x))
        tu, iu, mu, ru, pu = gc.finger_states(lms)
        palm = iu and mu and ru and pu
        _hud(frame, "1-HAND: cursor/click/scroll", 30, 0.55)

        # palm swipe (tabs by default)
        a_sw = self.mapping["palm_swipe_1hand"]
        if a_sw != "none" and palm and len(st.wh) >= 2:
            ts_, xs = zip(*st.wh); dt = ts_[-1]-ts_[0]; dx2 = xs[-1]-xs[0]
            vel = dx2/dt if dt > 0 else 0
            if abs(vel) > VEL_T and (now-st.lst) > SWIPE1_CD:
                label = act.run_swipe(a_sw, vel > 0)
                if label: _hud(frame, label, 70)
                st.lst = now

        dti = gc.nd(th, ix); dtm = gc.nd(th, mx); dim = gc.nd(ix, mx); dtm3 = gc.nd3(th, mx)
        triple_in   = dti < TRIPLE and dtm < TRIPLE and dim < TRIPLE
        triple_hold = dti < TRIPLE_REL and dtm < TRIPLE_REL and dim < TRIPLE_REL   # hysteresis

        # DRAG — thumb+index+middle pinch, held for DRAG_HOLD seconds
        if st.drag:
            if not triple_hold:
                pyautogui.mouseUp(); st.drag = False; st.drag_pending = False
                _hud(frame, "DRAG END", 70)
            else:
                _hud(frame, "DRAGGING", 70)
        elif triple_in:
            if not st.drag_pending:
                st.drag_pending = True; st.drag_pending_t = now
            elif (now - st.drag_pending_t) >= DRAG_HOLD:
                pyautogui.mouseDown(); st.drag = True
                st.lfp = (ix.x, ix.y); st.lcp = pyautogui.position(); st.scp = st.lcp
                _hud(frame, "DRAG START", 70)
            else:
                _hud(frame, f"DRAG {(now-st.drag_pending_t):.1f}s…", 70)
        else:
            st.drag_pending = False

        # clicks (suppressed while a drag is pending or active)
        if not st.drag and not st.drag_pending:
            if not st.pd and dti < PINCH1 and (now-st.lct) > CLICK_CD:
                pyautogui.click(); st.pd = True; st.lct = now; _hud(frame, "CLICK", 70)
            elif st.pd and dti >= PINCH1: st.pd = False

            if not st.mpd and dtm3 < MID3D and (now-st.lct) > CLICK_CD:
                pyautogui.click(button="right"); st.mpd = True; st.lct = now; _hud(frame, "R-CLICK", 70)
            elif st.mpd and dtm3 >= MID3D: st.mpd = False

        # scroll (thumb only)
        if not iu and not mu and not ru and not pu and (now-st.lscrt) > SCROLL_CD:
            pyautogui.scroll(int((th2.y-th.y)*2500)); st.lscrt = now

        # cursor — relative motion, clamped to the whole (multi-monitor) desktop
        if (iu and not mu) or st.drag:
            if not st.cm:
                st.cm = True; st.lfp = (ix.x, ix.y); st.lcp = pyautogui.position(); st.scp = st.lcp
            reach, snap = CURSOR_SPEEDS[self.cursor_speed]
            amp = AMP*reach; alpha = min(1.0, SMOOTH_A*snap)
            ddx = (ix.x-st.lfp[0])*st.sw*amp; ddy = (ix.y-st.lfp[1])*st.sh*amp
            if abs(ddx) < DEAD and abs(ddy) < DEAD: ddx = ddy = 0
            vl, vt, vr, vb = st.vscreen
            tx = float(np.clip(st.lcp[0]+ddx, vl, vr-1)); ty = float(np.clip(st.lcp[1]+ddy, vt, vb-1))
            sx = st.scp[0]*(1-alpha)+tx*alpha; sy = st.scp[1]*(1-alpha)+ty*alpha
            st.scp = (sx, sy); act.move_cursor(sx, sy)
            st.lcp = (tx, ty); st.lfp = (ix.x, ix.y)
            _hud(frame, "DRAG" if st.drag else "CURSOR", 90)
        else:
            st.cm = False

    # ═════════════════════════════════════════════════════════════════════════
    #  NO HAND
    # ═════════════════════════════════════════════════════════════════════════
    def _no_hand(self, st, frame):
        st.lock2_miss += 1
        if st.lock2_miss >= LOCK2_MISS_MAX: st.lock2 = 0
        act.alt_end(); st.D0 = None; st.ms = 0; st.ptL = st.ptR = False
        st.sf = st.so = st.sir = st.sil = 0
        st.fl = False; st.fnf = 0
        st.swp.clear(); st.riy.clear(); st.liy.clear()
        if st.drag: pyautogui.mouseUp(); st.drag = False
        st.cm = False; st.wh.clear()
        _hud(frame, "SHOW HAND(S) TO ACTIVATE", 30)
