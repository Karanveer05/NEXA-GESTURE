"""
Drives GestureEngine's per-frame handlers with synthetic hand landmarks and a
fake keyboard/mouse - no camera, no real input is ever sent.
"""
from types import SimpleNamespace

import numpy as np
import pytest

from gesture_suite import gesture_actions as act
from gesture_suite import gesture_engine as ge
from tests.gesture.test_mapping_and_classifier import FakePyAutoGUI

W = H = 1000


class LM:
    def __init__(self, x, y, z=0.0):
        self.x, self.y, self.z = x, y, z


def hand(cx, up=(), thumb_touch=None, tip_dy=0.0, wrist_x=None):
    """
    21 normalised landmarks for a hand centred at x=cx.
    up          – fingertip ids (8,12,16,20) that are extended
    thumb_touch – tip id the thumb tip is pressed against (e.g. 20 = pinky)
    tip_dy      – shift every fingertip vertically (to simulate movement)
    """
    lms = [LM(cx, 0.65) for _ in range(21)]
    lms[0] = LM(cx if wrist_x is None else wrist_x, 0.8)
    lms[9] = LM(cx, 0.6)
    lms[2] = LM(cx, 0.7)
    lms[4] = LM(cx + 0.15, 0.72)          # thumb held out to the side (no pinch)
    for tip, pip in ((8, 6), (12, 10), (16, 14), (20, 18)):
        lms[pip] = LM(cx, 0.5)
        lms[tip] = LM(cx, (0.3 if tip in up else 0.65) + tip_dy)
    if thumb_touch is not None:
        t = lms[thumb_touch]
        lms[4] = LM(t.x, t.y)
    return lms


@pytest.fixture()
def rig(monkeypatch):
    fake = FakePyAutoGUI()
    monkeypatch.setattr(act, "pyautogui", fake)
    monkeypatch.setattr(ge, "pyautogui", fake)
    monkeypatch.setattr(act, "_alt_held", False)
    moved = []
    monkeypatch.setattr(act, "move_cursor", lambda x, y: moved.append((x, y)))
    monkeypatch.setattr(act, "virtual_screen", lambda: (0, 0, 1920, 1080))
    eng = ge.GestureEngine(user_id="t", face_lock=False, show_window=False)
    st = eng._new_state()
    frame = np.zeros((H, W, 3), dtype=np.uint8)
    return SimpleNamespace(eng=eng, st=st, frame=frame, fake=fake, moved=moved)


def feed2(r, left, right, t):
    return r.eng._two_hands(r.st, r.frame, [left, right], W, H, t)


def warm_up(r, left, right, t0=100.0):
    """The 2-hand pose needs LOCK2 frames before anything fires."""
    t = t0
    for _ in range(ge.LOCK2):
        feed2(r, left, right, t); t += 0.05
    return t


# ── two hands ────────────────────────────────────────────────────────────────

def test_lock_frames_do_not_act(rig):
    L, R = hand(0.3), hand(0.7)
    assert feed2(rig, L, R, 1.0) is True            # still locking
    assert rig.fake.calls == []


def test_both_fists_default_presses_space(rig):
    L, R = hand(0.3), hand(0.7)                      # all fingers down = fists
    t = warm_up(rig, L, R)
    for _ in range(3):
        feed2(rig, L, R, t); t += 1.0
    assert ("press", ("space",), {}) in rig.fake.calls


def _space_presses(rig):
    return [c for c in rig.fake.calls if c == ("press", ("space",), {})]


def test_holding_both_fists_fires_once_not_repeatedly(rig):
    L, R = hand(0.3), hand(0.7)
    t = warm_up(rig, L, R)
    for _ in range(40):                              # fists held for ~4 seconds
        feed2(rig, L, R, t); t += 0.1
    assert len(_space_presses(rig)) == 1


def test_both_fists_fires_again_after_the_hands_open(rig):
    L, R = hand(0.3), hand(0.7)
    palms = (hand(0.3, up={8, 12, 16, 20}), hand(0.7, up={8, 12, 16, 20}))
    t = warm_up(rig, L, R)
    for _ in range(10):
        feed2(rig, L, R, t); t += 0.1
    for _ in range(8):                               # open the hands properly
        feed2(rig, *palms, t); t += 0.1
    for _ in range(10):
        feed2(rig, L, R, t); t += 0.1
    assert len(_space_presses(rig)) == 2


def test_one_flickered_frame_does_not_refire_both_fists(rig):
    L, R = hand(0.3), hand(0.7)
    t = warm_up(rig, L, R)
    for i in range(40):
        flicker = i in (12, 25)                      # tracking glitch: one hand looks open for a frame
        feed2(rig, hand(0.3, up={8, 12, 16, 20}) if flicker else L, R, t); t += 0.1
    assert len(_space_presses(rig)) == 1


def test_both_fists_works_again_after_the_hands_leave_the_view(rig):
    L, R = hand(0.3), hand(0.7)
    t = warm_up(rig, L, R)
    for _ in range(5):
        feed2(rig, L, R, t); t += 0.1
    rig.eng._no_hand(rig.st, rig.frame)              # hands dropped out of the camera
    t = warm_up(rig, L, R, t0=t + 2.0)
    for _ in range(5):
        feed2(rig, L, R, t); t += 0.1
    assert len(_space_presses(rig)) == 2


def test_both_fists_remapped_to_mute(rig):
    rig.eng.set_mapping({"both_fists": "mute"})
    L, R = hand(0.3), hand(0.7)
    t = warm_up(rig, L, R)
    for _ in range(3):
        feed2(rig, L, R, t); t += 1.0
    assert ("press", ("volumemute",), {}) in rig.fake.calls
    assert ("press", ("space",), {}) not in rig.fake.calls


def test_both_fists_disabled(rig):
    rig.eng.set_mapping({"both_fists": "none"})
    L, R = hand(0.3), hand(0.7)
    t = warm_up(rig, L, R)
    for _ in range(4):
        feed2(rig, L, R, t); t += 1.0
    assert rig.fake.calls == []


def palms_swipe(r, step=0.02, frames=8, t0=None):
    t = warm_up(r, hand(0.3, up={8, 12, 16, 20}), hand(0.7, up={8, 12, 16, 20}))
    for i in range(frames):
        dx = step * i
        feed2(r, hand(0.3 + dx, up={8, 12, 16, 20}), hand(0.7 + dx, up={8, 12, 16, 20}), t)
        t += 0.3


def test_open_palms_swipe_is_alt_tab_with_alt_held(rig):
    palms_swipe(rig)
    names = rig.fake.calls
    assert ("keyDown", ("alt",), {}) in names
    assert ("press", ("tab",), {}) in names


def test_open_palms_swipe_remapped_to_browser_tabs_never_holds_alt(rig):
    rig.eng.set_mapping({"both_palms_swipe": "tab_switch"})
    palms_swipe(rig)
    assert ("hotkey", ("ctrl", "tab"), {}) in rig.fake.calls
    assert ("keyDown", ("alt",), {}) not in rig.fake.calls


def analog_run(r, moving="left"):
    """Left index finger raised and moving up while the right hand is a fist."""
    idx_up = {8}
    t = warm_up(r, hand(0.3, up=idx_up), hand(0.7))
    for i in range(6):
        left = hand(0.3, up=idx_up, tip_dy=-0.012 * i)
        feed2(r, left, hand(0.7), t); t += 0.5


def test_left_index_moves_volume_by_default(rig, monkeypatch):
    vol, brt = [], []
    monkeypatch.setitem(act.ANALOG["volume"], "apply", vol.append)
    monkeypatch.setitem(act.ANALOG["brightness"], "apply", brt.append)
    analog_run(rig)
    assert vol and all(v > 0 for v in vol)            # finger moved up → louder
    assert not brt


def test_left_index_remapped_to_brightness(rig, monkeypatch):
    vol, brt = [], []
    monkeypatch.setitem(act.ANALOG["volume"], "apply", vol.append)
    monkeypatch.setitem(act.ANALOG["brightness"], "apply", brt.append)
    rig.eng.set_mapping({"left_index_move": "brightness"})
    analog_run(rig)
    assert brt and not vol


def test_left_index_disabled(rig, monkeypatch):
    vol, brt = [], []
    monkeypatch.setitem(act.ANALOG["volume"], "apply", vol.append)
    monkeypatch.setitem(act.ANALOG["brightness"], "apply", brt.append)
    rig.eng.set_mapping({"left_index_move": "none"})
    analog_run(rig)
    assert not vol and not brt


def test_right_pinky_needs_two_touches_to_minimize(rig, monkeypatch):
    hits = []
    monkeypatch.setattr(act, "minimize_window", lambda: hits.append("min"))
    t = warm_up(rig, hand(0.3), hand(0.7))
    far, near = hand(0.7), hand(0.7, thumb_touch=20)
    feed2(rig, hand(0.3), near, t);  t += 1.0         # 1st touch → only a hint
    assert hits == []
    feed2(rig, hand(0.3), far, t);   t += 1.0         # release
    feed2(rig, hand(0.3), near, t)                    # 2nd touch within the window
    assert hits == ["min"]


def test_left_pinky_maximizes_with_single_touch(rig, monkeypatch):
    hits = []
    monkeypatch.setattr(act, "maximize_window", lambda: hits.append("max"))
    t = warm_up(rig, hand(0.3), hand(0.7))
    feed2(rig, hand(0.3, thumb_touch=20), hand(0.7), t)
    assert hits == ["max"]


def test_left_pinky_can_be_remapped(rig, monkeypatch):
    rig.eng.set_mapping({"left_pinky_touch": "show_desktop"})
    t = warm_up(rig, hand(0.3), hand(0.7))
    feed2(rig, hand(0.3, thumb_touch=20), hand(0.7), t)
    assert ("hotkey", ("win", "d"), {}) in rig.fake.calls


# ── one hand ─────────────────────────────────────────────────────────────────

def test_index_pinch_clicks(rig):
    lms = hand(0.5, up={8})
    lms[4] = LM(0.5, 0.3); lms[8] = LM(0.5, 0.3)      # thumb tip on index tip
    lms[12] = LM(0.8, 0.65)                           # middle far away (no drag)
    rig.eng._one_hand(rig.st, rig.frame, lms, W, H, 100.0)
    assert ("click", (), {}) in rig.fake.calls


def test_palm_swipe_default_switches_tabs(rig):
    open_a = hand(0.3, up={8, 12, 16, 20}, wrist_x=0.30)
    open_b = hand(0.3, up={8, 12, 16, 20}, wrist_x=0.60)
    rig.eng._one_hand(rig.st, rig.frame, open_a, W, H, 100.0)
    rig.eng._one_hand(rig.st, rig.frame, open_b, W, H, 100.1)
    assert ("hotkey", ("ctrl", "tab"), {}) in rig.fake.calls


def test_palm_swipe_remapped_to_alt_tab_and_disabled(rig):
    rig.eng.set_mapping({"palm_swipe_1hand": "window_switch"})
    a = hand(0.3, up={8, 12, 16, 20}, wrist_x=0.30)
    b = hand(0.3, up={8, 12, 16, 20}, wrist_x=0.60)
    rig.eng._one_hand(rig.st, rig.frame, a, W, H, 100.0)
    rig.eng._one_hand(rig.st, rig.frame, b, W, H, 100.1)
    assert ("hotkey", ("alt", "tab"), {}) in rig.fake.calls

    rig.fake.calls.clear()
    rig.eng.set_mapping({"palm_swipe_1hand": "none"})
    rig.st.wh.clear(); rig.st.lst = 0.0
    rig.eng._one_hand(rig.st, rig.frame, a, W, H, 200.0)
    rig.eng._one_hand(rig.st, rig.frame, b, W, H, 200.1)
    assert not [c for c in rig.fake.calls if c[0] == "hotkey"]


def test_cursor_is_clamped_to_virtual_desktop_and_can_go_negative(rig, monkeypatch):
    # second monitor to the LEFT of the primary: desktop spans x = -1920 … 1920
    rig.st.vscreen = (-1920, 0, 1920, 1080)
    rig.st.lcp = rig.st.scp = (10, 500)
    lms = hand(0.5, up={8})
    lms[8] = LM(0.5, 0.3)
    rig.eng._one_hand(rig.st, rig.frame, lms, W, H, 100.0)       # sets reference point
    far_left = hand(0.5, up={8})
    far_left[8] = LM(0.0, 0.3)                                    # big move left
    for i in range(40):
        rig.eng._one_hand(rig.st, rig.frame, far_left, W, H, 100.1 + i * 0.03)
        far_left[8] = LM(0.0, 0.3)
        rig.st.lfp = (0.5, 0.3)                                   # keep pushing left each frame
    xs = [p[0] for p in rig.moved]
    assert min(xs) < 0                                            # reached the left monitor
    assert min(xs) >= -1920                                       # never beyond the desktop


def test_no_hand_releases_everything(rig):
    rig.st.drag = True
    act._alt_held = True
    rig.eng._no_hand(rig.st, rig.frame)
    assert not rig.st.drag
    assert ("mouseUp", (), {}) in rig.fake.calls
    assert ("keyUp", ("alt",), {}) in rig.fake.calls


# ── live settings ────────────────────────────────────────────────────────────

def test_gaze_level_is_clamped_and_forwarded():
    eng = ge.GestureEngine(face_lock=False)
    eng.set_gaze_sensitivity(99)
    assert eng.gaze_level == 5
    eng.set_gaze_sensitivity(-3)
    assert eng.gaze_level == 0
    eng._face = SimpleNamespace(set_gaze_level=lambda l: setattr(eng, "forwarded", l))
    eng.set_gaze_sensitivity(4)
    assert eng.forwarded == 4


def test_cursor_speed_is_clamped_and_bad_values_fall_back():
    eng = ge.GestureEngine(face_lock=False)
    assert eng.cursor_speed == 1
    eng.set_cursor_speed(99)
    assert eng.cursor_speed == 3
    eng.set_cursor_speed(-5)
    assert eng.cursor_speed == 1
    eng.set_cursor_speed("junk")
    assert eng.cursor_speed == 1


def test_faster_cursor_speed_moves_the_pointer_further(rig):
    def travel(speed):
        rig.moved.clear()
        rig.eng.set_cursor_speed(speed)
        rig.st.cm = False
        rig.st.lcp = rig.st.scp = (500.0, 500.0)
        a = hand(0.5, up={8}); a[8] = LM(0.40, 0.4)
        b = hand(0.5, up={8}); b[8] = LM(0.45, 0.4)
        rig.eng._one_hand(rig.st, rig.frame, a, W, H, 100.0)      # reference point
        rig.eng._one_hand(rig.st, rig.frame, b, W, H, 100.03)     # small hand move right
        return rig.moved[-1][0] - 500.0
    assert travel(1) < travel(2) < travel(3)


def test_engine_accepts_partial_or_bad_mapping():
    eng = ge.GestureEngine(face_lock=False, mapping={"both_fists": "mute", "x": "y"})
    assert eng.mapping["both_fists"] == "mute"
    assert eng.mapping["left_pinky_touch"] == "maximize"
