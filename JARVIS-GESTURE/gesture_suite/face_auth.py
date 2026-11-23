"""
face_auth.py
Face authentication helpers using ArcFace ONNX (algo unchanged).
  verify_face()           → (True, user_dict) | (False, error_msg)
  enroll_face(user_id, name) → (True, "") | (False, error_msg)
  delete_face(user_id)    → removes embedding from face_db

verify_face() also runs a LIVENESS check: after the face is recognised the
user must blink once (detected with MediaPipe eyelid blendshapes). A printed
photo or a frozen screenshot cannot blink, so it is rejected.
"""
import os, sys, time, cv2, numpy as np
from pathlib import Path
from numpy.linalg import norm

from . import gesture_config as cfg
from . import camera as _camera
from .app_config import DATA_DIR, get_logger
from .face_gaze import BlinkDetector, GazeAnalyzer

log = get_logger("faceauth")

# Resolve base directory: PyInstaller bundles resources into sys._MEIPASS;
# when running from source, use the directory of this file.
if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
    # Read-only bundle dir (models, haarcascades, etc.)
    BUNDLE_DIR = Path(sys._MEIPASS)
else:
    BUNDLE_DIR   = Path(__file__).resolve().parent.parent      # project root (models/ lives here)

# Face data lives in the shared app-data folder (see app_config.py), so it
# survives regardless of where the EXE is moved.
WRITABLE_DIR = DATA_DIR

DB_DIR     = WRITABLE_DIR / "face_db"
EMB_PATH   = DB_DIR / "embeddings.npz"
MODEL_PATH = BUNDLE_DIR / "models" / "arcface.onnx"
DB_DIR.mkdir(exist_ok=True)

# Locate Haar cascade: prefer the bundled copy (works in EXE), fall back to cv2.data
_CASCADE_FILE = "haarcascade_frontalface_default.xml"
_cascade_path = str(BUNDLE_DIR / _CASCADE_FILE)
if not os.path.exists(_cascade_path):
    _cascade_path = cv2.data.haarcascades + _CASCADE_FILE
FACE_CASCADE = cv2.CascadeClassifier(_cascade_path)
if FACE_CASCADE.empty():
    raise RuntimeError(
        f"Failed to load Haar cascade from: {_cascade_path}\n"
        "Ensure haarcascade_frontalface_default.xml is bundled with the EXE."
    )

SIM_THRESHOLD = 0.50   # cosine similarity required to accept
ENROLL_WANT   = 14     # frames to collect during enrolment


# ── DB helpers (unchanged algo) ──────────────────────────────────────────────

def _load_db():
    if EMB_PATH.exists():
        data  = np.load(str(EMB_PATH), allow_pickle=True)
        names = list(data["names"])          # list of user_id strings
        embs  = np.array(data["embs"]).astype(np.float32)
    else:
        names, embs = [], np.empty((0, 512), dtype=np.float32)
    return names, embs


def _save_db(names, embs):
    np.savez_compressed(str(EMB_PATH),
                        names=np.array(names, dtype=object), embs=embs)


def _build_session():
    if not MODEL_PATH.exists():
        raise FileNotFoundError(f"ArcFace model not found at {MODEL_PATH}")
    import onnxruntime as ort
    so = ort.SessionOptions()
    so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    # One face model, checked a few times a second: two threads are plenty. The defaults use one thread per core
    # and BUSY-WAIT between runs, which burned CPU all the time and made everything else (the hand tracking, the
    # voice) stutter.
    so.intra_op_num_threads = 2
    so.inter_op_num_threads = 1
    try:
        so.add_session_config_entry("session.intra_op.allow_spinning", "0")
    except Exception:
        pass
    sess = ort.InferenceSession(str(MODEL_PATH), sess_options=so,
                                providers=["CPUExecutionProvider"])
    return sess, sess.get_inputs()[0].name, sess.get_outputs()[0].name


def _preprocess(bgr):
    """Preprocess face crop → NCHW float32 tensor for ArcFace w600k_mbf."""
    rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
    img = cv2.resize(rgb, (112, 112), interpolation=cv2.INTER_LINEAR)
    img = (img.astype(np.float32) / 255.0 - 0.5) / 0.5   # [-1, 1]
    img = img.transpose(2, 0, 1)                           # HWC → CHW
    return np.expand_dims(img, 0)                          # → [1,3,112,112]


def _embed(sess, in_n, out_n, crop):
    emb = sess.run([out_n], {in_n: _preprocess(crop)})[0][0].astype(np.float32)
    return emb / (norm(emb) + 1e-8)


def _best_score(sess, in_n, out_n, crop, db_embs):
    """
    (embedding, similarities) for the crop as seen, and - when the picture is dim or flat - for a contrast-stretched
    copy too; the better one wins. A dim room lowers the contrast the face model relies on.
    """
    emb = _embed(sess, in_n, out_n, crop)
    sims = np.dot(db_embs, emb)
    if float(sims.max()) < SIM_THRESHOLD + 0.15:
        emb2 = _embed(sess, in_n, out_n, _camera.stretch_contrast(crop))
        sims2 = np.dot(db_embs, emb2)
        if float(sims2.max()) > float(sims.max()):
            return emb2, sims2
    return emb, sims


def _detect_face(frame):
    gray  = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    # Relaxed params: smaller minSize + fewer minNeighbors = easier to detect
    faces = FACE_CASCADE.detectMultiScale(gray, 1.1, 3, minSize=(60, 60))
    if len(faces) == 0:
        return None
    x, y, w, h = max(faces, key=lambda r: r[2]*r[3])
    pad = int(0.12 * max(w, h))
    x1 = max(0, x-pad); y1 = max(0, y-pad)
    x2 = min(frame.shape[1], x+w+pad); y2 = min(frame.shape[0], y+h+pad)
    return frame[y1:y2, x1:x2].copy(), (x1, y1, x2, y2)


# ── Robust camera opener ─────────────────────────────────────────────────────

def _threaded_read(cap, timeout=3.0):
    """cap.read() with a hard time-out (a hung driver must never freeze the login window)."""
    return _camera.threaded_read(cap, timeout)


def _open_camera():
    """
    Open the webcam for face login / enrolment: the 30 fps Media Foundation backend first, DirectShow as the
    fallback, virtual and black cameras skipped (see camera.py). Returns the capture, or None.
    """
    try:
        cap, backend, index = _camera.open_camera(0)
        log.info(f"Face login camera: index={index} backend={backend}")
        return cap
    except _camera.CameraError as e:
        log.error(str(e))
        return None


# ── Public API ────────────────────────────────────────────────────────────────

def verify_face(timeout_sec: int = 20):
    """
    Open camera, run ArcFace, match against DB, then require a blink (liveness).
    Returns (True, user_id_str) or (False, error_msg).
    Shows a live OpenCV window.
    """
    try:
        names, db_embs = _load_db()
    except Exception as e:
        return False, f"Face DB error: {e}"

    if len(names) == 0:
        return False, "No faces enrolled. Ask admin to enroll your face first."

    try:
        sess, in_n, out_n = _build_session()
    except FileNotFoundError as e:
        return False, str(e)

    if _camera.gesture_camera_active():
        return False, _camera.busy_message()
    cap = _open_camera()
    if cap is None:
        return False, "Cannot open camera. Close other camera apps and try again."

    # Liveness: needs the Face Landmarker model. If it cannot be loaded the check
    # is skipped (and logged) rather than locking everybody out.
    analyzer = GazeAnalyzer() if cfg.LIVENESS_REQUIRED else None
    liveness_on = bool(analyzer and analyzer.available)
    if cfg.LIVENESS_REQUIRED and not liveness_on:
        log.warning("Liveness check skipped: Face Landmarker model unavailable")
    blink = BlinkDetector()
    live_ok = not liveness_on
    confirmed_uid, confirmed_t = None, 0.0
    CONFIRM_FRESH = 4.0          # seconds a face match stays valid while we wait for the blink

    t0 = time.time()
    best_score = -1.0
    verified = False
    eyelid = None

    while time.time() - t0 < timeout_sec:
        ret, frame = _threaded_read(cap, timeout=2.0)
        if not ret or frame is None:
            continue
        # Skip black warmup frames
        if frame.mean() < 5:
            continue
        frame = _camera.brighten(cv2.flip(frame, 1))      # dim room: lift it so the face can be found
        now = time.time()

        # Eyelid tracking runs on EVERY frame. It must not depend on the face match of
        # that frame: closing the eyes lowers the ArcFace score, so a blink would
        # otherwise be invisible exactly when it happens.
        eyelid = None
        if liveness_on and not live_ok:
            m = analyzer.analyse(frame)
            if m is not None:
                eyelid = m["blink"]

        res = _detect_face(frame)
        if res:
            crop, (x1, y1, x2, y2) = res
            emb, sims = _best_score(sess, in_n, out_n, crop, db_embs)
            idx   = int(np.argmax(sims))
            score = float(sims[idx])
            uid   = names[idx]

            color = (0, 255, 0) if score >= SIM_THRESHOLD else (0, 120, 255)
            cv2.rectangle(frame, (x1, y1), (x2, y2), color, 2)
            label = f"{uid}  {score:.2f}" if score >= SIM_THRESHOLD else f"? {score:.2f}"
            cv2.putText(frame, label, (x1, max(20, y1-8)),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.7, color, 2)

            if score > best_score:
                best_score = score

            if score >= SIM_THRESHOLD:
                if uid != confirmed_uid:            # new/changed identity → restart blink test
                    confirmed_uid = uid
                    blink = BlinkDetector()
                    live_ok = not liveness_on
                confirmed_t = now
        else:
            cv2.putText(frame, "Show your face (look at the camera)", (10, 35),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.8, (200, 200, 200), 2)

        fresh = confirmed_uid is not None and (now - confirmed_t) <= CONFIRM_FRESH
        if fresh and not live_ok and eyelid is not None:
            if blink.update(eyelid):
                live_ok = True

        if fresh and live_ok:
            cv2.putText(frame, "VERIFIED", (10, 50),
                        cv2.FONT_HERSHEY_SIMPLEX, 1.2, (0, 255, 0), 3)
            cv2.imshow("Face Login - press ESC to cancel", frame)
            cv2.waitKey(600)
            verified = True
            break
        if fresh and not live_ok:
            cv2.putText(frame, "Face OK - now blink once, slowly", (10, 50),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 220, 255), 2)
            if eyelid is not None:                  # live feedback so you can see it reacting
                cv2.putText(frame, f"eyelid {eyelid:.2f}  (rest {blink.baseline:.2f})",
                            (10, frame.shape[0] - 14), cv2.FONT_HERSHEY_SIMPLEX, 0.5,
                            (180, 220, 255), 1)

        remain = max(0, int(timeout_sec - (time.time()-t0)))
        cv2.putText(frame, f"{remain}s", (frame.shape[1]-55, 30),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.8, (100, 200, 255), 2)
        cv2.imshow("Face Login - press ESC to cancel", frame)
        if (cv2.waitKey(1) & 0xFF) == 27:
            break

    cap.release()
    cv2.destroyAllWindows()
    if analyzer:
        analyzer.close()

    if verified:
        return True, confirmed_uid
    if confirmed_uid and not live_ok:
        log.warning("Liveness failed for candidate %s", confirmed_uid)
        return False, ("I recognised your face but did not see you blink. Look straight at "
                       "the camera and blink slowly once, then try again.")
    return False, f"Face not recognised (best score {best_score:.2f}). Try again."


def enroll_face(user_id: str, name: str):
    """
    Capture ENROLL_WANT frames from camera, compute mean embedding,
    store under user_id key in face_db.
    Returns (True, "") on success or (False, error_msg).
    """
    try:
        sess, in_n, out_n = _build_session()
    except FileNotFoundError as e:
        return False, str(e)

    cap = _open_camera()
    if cap is None:
        return False, "Cannot open camera. Close other camera apps and try again."

    samples = []
    ENROLL_TIMEOUT = 60          # give up after 60 s if face is never detected
    t_start = time.time()
    consecutive_fail = 0
    log.info(f"Camera ready. Enrolling {name} ({user_id})…")

    while len(samples) < ENROLL_WANT:
        # Timeout guard — prevents infinite black-screen hang
        if time.time() - t_start > ENROLL_TIMEOUT:
            break

        ret, frame = _threaded_read(cap, timeout=2.0)
        if not ret or frame is None:
            consecutive_fail += 1
            if consecutive_fail > 30:
                break          # camera died
            continue
        # Skip black warmup frames
        if frame.mean() < 5:
            consecutive_fail = 0
            continue
        consecutive_fail = 0

        frame = _camera.brighten(cv2.flip(frame, 1))
        res = _detect_face(frame)

        if res:
            crop, (x1, y1, x2, y2) = res
            emb = _embed(sess, in_n, out_n, crop)
            samples.append(emb)
            cv2.rectangle(frame, (x1, y1), (x2, y2), (0, 255, 0), 2)
        else:
            # Guide text when no face is found
            cv2.putText(frame, "No face detected - move closer / improve lighting",
                        (10, frame.shape[0] - 15),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 100, 255), 2)

        elapsed  = int(time.time() - t_start)
        remain   = max(0, ENROLL_TIMEOUT - elapsed)
        cv2.putText(frame, f"Enrolling {name}: {len(samples)}/{ENROLL_WANT}",
                    (10, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 255, 0), 2)
        cv2.putText(frame, f"Press Q to cancel  |  {remain}s remaining",
                    (10, 60), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (180, 180, 180), 1)
        cv2.imshow("Face Enrolment", frame)
        if (cv2.waitKey(1) & 0xFF) == ord("q"):
            break

    cap.release()
    cv2.destroyAllWindows()

    if len(samples) < 4:
        return False, "Too few face samples captured. Make sure your face is visible."

    user_emb = np.mean(np.stack(samples), axis=0)
    user_emb = user_emb / (norm(user_emb) + 1e-8)

    # Update DB — overwrite if user_id already enrolled
    names, embs = _load_db()
    if user_id in names:
        idx = names.index(user_id)
        embs[idx] = user_emb
    else:
        names.append(user_id)
        embs = np.vstack([embs, user_emb[None, :]])

    _save_db(names, embs)
    log.info(f"Enrolled '{name}' as {user_id}. Total: {len(names)}")
    return True, ""


def delete_face(user_id: str):
    """Remove a user_id's embedding from face_db (called on user deletion)."""
    names, embs = _load_db()
    if user_id not in names:
        return
    idx = names.index(user_id)
    names.pop(idx)
    embs = np.delete(embs, idx, axis=0)
    _save_db(names, embs)
    log.info(f"Removed face for {user_id}")
