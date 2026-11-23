from types import SimpleNamespace

import pytest

from gesture_suite import gesture_actions as act
from gesture_suite import gesture_classifier as gc
class FakePyAutoGUI:
    """Records every call instead of touching the real keyboard / mouse."""

    def __init__(self):
        self.calls = []

    def __getattr__(self, name):
        def _rec(*a, **k):
            self.calls.append((name, a, k))
        return _rec

    def position(self):
        return (500, 400)

    def size(self):
        return (1920, 1080)

    def names(self):
        return [c[0] for c in self.calls]


@pytest.fixture()
def fake(monkeypatch):
    f = FakePyAutoGUI()
    monkeypatch.setattr(act, "pyautogui", f)
    return f


# ── mapping rules ────────────────────────────────────────────────────────────

def test_default_mapping_matches_original_behaviour():
    m = act.default_mapping()
    assert m["both_fists"] == "play_pause"
    assert m["both_palms_swipe"] == "window_switch"
    assert m["right_pinky_twice"] == "minimize"
    assert m["left_pinky_touch"] == "maximize"
    assert m["palm_swipe_1hand"] == "tab_switch"
    assert m["left_index_move"] == "volume"
    assert m["right_index_move"] == "brightness"


def test_normalize_drops_invalid_entries():
    m = act.normalize_mapping({"both_fists": "mute",
                               "both_palms_swipe": "volume",     # wrong kind for a swipe
                               "no_such_trigger": "mute",
                               "left_pinky_touch": "nonsense"})
    assert m["both_fists"] == "mute"
    assert m["both_palms_swipe"] == "window_switch"              # fell back to default
    assert m["left_pinky_touch"] == "maximize"
    assert "no_such_trigger" not in m


@pytest.mark.parametrize("bad", [None, "text", 5, []])
def test_normalize_survives_garbage(bad):
    assert act.normalize_mapping(bad) == act.default_mapping()


def test_actions_offered_match_trigger_kind():
    assert "volume" in act.actions_for("left_index_move")
    assert "mute" not in act.actions_for("left_index_move")
    assert "tab_switch" in act.actions_for("palm_swipe_1hand")
    assert all(a in act.ACTIONS for t in act.TRIGGERS for a in act.actions_for(t))
    assert all("none" in act.actions_for(t) for t in act.TRIGGERS)


# ── executing actions ────────────────────────────────────────────────────────

def test_run_instant_play_pause_presses_space(fake):
    assert act.run_instant("play_pause") == "PAUSE/PLAY"
    assert fake.calls == [("press", ("space",), {})]


def test_run_instant_hotkeys(fake):
    act.run_instant("show_desktop"); act.run_instant("screenshot")
    assert ("hotkey", ("win", "d"), {}) in fake.calls
    assert ("hotkey", ("win", "shift", "s"), {}) in fake.calls


def test_none_action_does_nothing(fake):
    assert act.run_instant("none") is None
    assert act.run_swipe("none", True) is None
    assert fake.calls == []


def test_swipe_directions(fake):
    act.run_swipe("tab_switch", True); act.run_swipe("tab_switch", False)
    assert ("hotkey", ("ctrl", "tab"), {}) in fake.calls
    assert ("hotkey", ("ctrl", "shift", "tab"), {}) in fake.calls


def test_window_switch_with_alt_already_held_only_presses_tab(fake):
    act.run_swipe("window_switch", True, alt_held=True)
    assert fake.calls == [("press", ("tab",), {})]


def test_window_switch_alone_uses_alt_tab(fake):
    act.run_swipe("window_switch", False)
    assert fake.calls == [("hotkey", ("alt", "shift", "tab"), {})]


def test_volume_fallback_uses_media_keys(fake, monkeypatch):
    monkeypatch.setattr(act, "_endpoint", None)
    act.set_volume(+5)                       # 5 % → 2 presses
    assert fake.names().count("press") == 2
    assert all(c[1] == ("volumeup",) for c in fake.calls)
    fake.calls.clear()
    act.set_volume(-1)                       # tiny change still moves one step
    assert fake.calls == [("press", ("volumedown",), {})]


def test_volume_uses_pycaw_when_available(fake, monkeypatch):
    class EP:
        level = 0.5
        def GetMasterVolumeLevelScalar(self): return self.level
        def SetMasterVolumeLevelScalar(self, v, ctx): self.level = v
    ep = EP()
    monkeypatch.setattr(act, "_endpoint", ep)
    act.set_volume(+10)
    assert ep.level == pytest.approx(0.6)
    act.set_volume(+100)
    assert ep.level == 1.0                   # clamped
    assert fake.calls == []                  # no key presses needed


def test_pycaw_failure_falls_back_to_keys(fake, monkeypatch):
    class Broken:
        def GetMasterVolumeLevelScalar(self): raise RuntimeError("COM error")
    monkeypatch.setattr(act, "_endpoint", Broken())
    act.set_volume(+4)
    assert fake.names() == ["press", "press"]


def test_brightness_without_sbc_uses_fallback_thread(monkeypatch):
    started = []
    monkeypatch.setattr(act, "HAS_SBC", False)
    monkeypatch.setattr(act.threading, "Thread",
                        lambda target, args, daemon: SimpleNamespace(start=lambda: started.append(args)))
    act.set_brightness(+20)
    assert started == [(20,)]
    act._brt_busy.release()                  # the fake thread never ran its `finally`


def test_virtual_screen_is_sane():
    left, top, right, bottom = act.virtual_screen()
    assert right > left and bottom > top


# ── pure hand maths ──────────────────────────────────────────────────────────

def make_pts(up=(), down=()):
    """21 pixel landmarks; wrist at (500,800), middle MCP 200px above it."""
    pts = [(500, 650)] * 21
    pts[0] = (500, 800); pts[9] = (500, 600)
    for tip, pip in ((8, 6), (12, 10), (16, 14), (20, 18)):
        pts[pip] = (500, 500)
        pts[tip] = (500, 300) if tip in up else (500, 650)
    return pts


def test_open_hand():
    p = make_pts(up={8, 12, 16, 20})
    assert gc.is_open(p) and not gc.is_fist(p) and not gc.is_index_only(p)


def test_fist():
    p = make_pts()
    assert gc.is_fist(p) and not gc.is_open(p)


def test_index_only():
    p = make_pts(up={8})
    assert gc.is_index_only(p) and not gc.is_fist(p) and not gc.is_open(p)


def test_pinch_ratio_scales_with_hand_size():
    p = make_pts()
    p[4] = (500, 600); p[8] = (500, 600)
    assert gc.pinch_ratio(p, 4, 8) == pytest.approx(0, abs=1e-6)
    p[8] = (600, 600)                          # 100 px apart, hand size 200 px
    assert gc.pinch_ratio(p, 4, 8) == pytest.approx(0.5)


def test_finger_states():
    class L:  # minimal landmark
        def __init__(self, x, y): self.x, self.y, self.z = x, y, 0
    lms = [L(0.5, 0.8) for _ in range(21)]
    lms[2] = L(0.5, 0.7); lms[4] = L(0.6, 0.7)           # thumb out sideways
    lms[6] = L(0.5, 0.5); lms[8] = L(0.5, 0.3)           # index tip above joint
    lms[10] = L(0.5, 0.5); lms[12] = L(0.5, 0.6)         # middle curled
    assert gc.finger_states(lms)[:3] == [True, True, False]
