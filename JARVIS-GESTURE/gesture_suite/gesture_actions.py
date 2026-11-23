"""
gesture_actions.py - everything a gesture can DO to the computer.

* DPI awareness + multi-monitor (virtual desktop) geometry
* window helpers (Win32), keyboard shortcuts, zoom
* volume   : pycaw (both old and new API)  → falls back to media keys
* brightness: screen_brightness_control (all monitors) → falls back to PowerShell/WMI
* user-customisable gesture → action mapping (TRIGGERS / ACTIONS)
"""

import ctypes
import subprocess
import threading

import pyautogui

from . import gesture_config as cfg
from .app_config import get_logger

log = get_logger("actions")

pyautogui.FAILSAFE = False
pyautogui.PAUSE    = 0.01

_user32 = ctypes.windll.user32


# ─────────────────────────────────────────────────────────────────────────────
#  DPI awareness + multi-monitor geometry
# ─────────────────────────────────────────────────────────────────────────────

def enable_dpi_awareness():
    """
    Make the process per-monitor DPI aware so mouse coordinates, screen size
    and Tk windows all use real pixels on scaled (125 %/150 %) displays.
    Call once, BEFORE any window is created.
    """
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)      # per-monitor
        return
    except Exception:
        pass
    try:
        _user32.SetProcessDPIAware()
    except Exception:
        pass


def primary_size():
    return pyautogui.size()


def virtual_screen():
    """(left, top, right, bottom) of the whole multi-monitor desktop."""
    left   = _user32.GetSystemMetrics(76)    # SM_XVIRTUALSCREEN
    top    = _user32.GetSystemMetrics(77)    # SM_YVIRTUALSCREEN
    width  = _user32.GetSystemMetrics(78)    # SM_CXVIRTUALSCREEN
    height = _user32.GetSystemMetrics(79)    # SM_CYVIRTUALSCREEN
    if width <= 0 or height <= 0:
        w, h = pyautogui.size()
        return 0, 0, w, h
    return left, top, left + width, top + height


def move_cursor(x: float, y: float):
    """Move the cursor anywhere on the virtual desktop (negative coords allowed)."""
    _user32.SetCursorPos(int(x), int(y))


# ─────────────────────────────────────────────────────────────────────────────
#  Keyboard / window helpers
# ─────────────────────────────────────────────────────────────────────────────

_alt_held = False


def alt_start():
    global _alt_held
    if not _alt_held:
        pyautogui.keyDown("alt")
        _alt_held = True


def alt_end():
    global _alt_held
    if _alt_held:
        pyautogui.keyUp("alt")
        _alt_held = False


def zoom(amount):
    pyautogui.keyDown("ctrl")
    try:
        pyautogui.scroll(amount)
    finally:
        pyautogui.keyUp("ctrl")


_SW_MINIMIZE, _SW_MAXIMIZE, _SW_RESTORE = 6, 3, 9


def minimize_window():
    """Minimize the foreground window directly via Win32 (any app, any monitor)."""
    hwnd = _user32.GetForegroundWindow()
    if hwnd:
        _user32.ShowWindow(hwnd, _SW_MINIMIZE)


def maximize_window():
    """Maximize the foreground window, or restore it if already maximized."""
    hwnd = _user32.GetForegroundWindow()
    if hwnd:
        placement = ctypes.create_string_buffer(44)          # WINDOWPLACEMENT
        _user32.GetWindowPlacement(hwnd, placement)
        show_cmd = int.from_bytes(placement.raw[8:12], "little")
        _user32.ShowWindow(hwnd, _SW_RESTORE if show_cmd == _SW_MAXIMIZE else _SW_MAXIMIZE)


# ─────────────────────────────────────────────────────────────────────────────
#  Volume  (pycaw → media keys)
# ─────────────────────────────────────────────────────────────────────────────

_endpoint = None
HAS_PYCAW = False


def volume_init():
    """
    Initialise pycaw. Must run on the thread that will change the volume
    (COM is per-thread), so GestureEngine calls it from its own loop.
    Supports both the old (GetSpeakers().Activate) and new (.EndpointVolume) API.
    """
    global _endpoint, HAS_PYCAW
    _endpoint, HAS_PYCAW = None, False
    try:
        from pycaw.pycaw import AudioUtilities
        dev = AudioUtilities.GetSpeakers()
        ep = getattr(dev, "EndpointVolume", None)
        if ep is None:                                   # older pycaw
            from comtypes import CLSCTX_ALL
            from pycaw.pycaw import IAudioEndpointVolume
            iface = dev.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
            ep = ctypes.cast(iface, ctypes.POINTER(IAudioEndpointVolume))
        ep.GetMasterVolumeLevelScalar()                  # smoke test
        _endpoint, HAS_PYCAW = ep, True
        log.info("Volume control: pycaw")
    except Exception as e:
        log.warning("pycaw unavailable (%s) – using media keys for volume", e)


def set_volume(delta_percent: float):
    if _endpoint is not None:
        try:
            cur = _endpoint.GetMasterVolumeLevelScalar()
            _endpoint.SetMasterVolumeLevelScalar(
                float(max(0., min(1., cur + delta_percent / 100.))), None)
            return
        except Exception as e:
            log.warning("pycaw volume failed (%s) – falling back to keys", e)
    # fallback: each media-key press = 2 %
    presses = max(1, int(abs(delta_percent) / 2))
    key = "volumeup" if delta_percent > 0 else "volumedown"
    for _ in range(presses):
        pyautogui.press(key)


# ─────────────────────────────────────────────────────────────────────────────
#  Brightness  (screen_brightness_control, all monitors → PowerShell/WMI)
# ─────────────────────────────────────────────────────────────────────────────

try:
    import screen_brightness_control as sbc
    HAS_SBC = True
except Exception:
    sbc = None
    HAS_SBC = False

_brt_busy = threading.Lock()


def _ps_brightness(delta: int):
    """Laptop-panel fallback that needs no extra package (PowerShell + WMI)."""
    script = (
        "$c=(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightness"
        " -ErrorAction Stop | Select-Object -First 1).CurrentBrightness;"
        f"$n=[Math]::Max(0,[Math]::Min(100,$c+({int(delta)})));"
        "Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightnessMethods"
        " | ForEach-Object { Invoke-CimMethod -InputObject $_ -MethodName WmiSetBrightness"
        " -Arguments @{Timeout=1;Brightness=$n} | Out-Null }"
    )
    try:
        subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                       capture_output=True, timeout=8,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception as e:
        log.warning("PowerShell brightness failed: %s", e)
    finally:
        _brt_busy.release()


def set_brightness(delta: int):
    """Change brightness by `delta` percent on EVERY controllable monitor."""
    if HAS_SBC:
        try:
            changed = False
            for idx in range(len(sbc.list_monitors())):
                try:
                    cur = sbc.get_brightness(display=idx)
                    cur = cur[0] if isinstance(cur, list) else int(cur)
                    sbc.set_brightness(max(0, min(100, cur + int(delta))), display=idx)
                    changed = True
                except Exception as e:
                    log.debug("brightness skip display %s: %s", idx, e)
            if changed:
                return
        except Exception as e:
            log.warning("sbc failed: %s", e)
    # fallback runs off-thread (PowerShell start-up is slow); drop if still busy
    if _brt_busy.acquire(blocking=False):
        threading.Thread(target=_ps_brightness, args=(delta,), daemon=True).start()


# ─────────────────────────────────────────────────────────────────────────────
#  Customisable gesture → action mapping
# ─────────────────────────────────────────────────────────────────────────────

# kind: "instant" (fires once), "swipe" (left/right direction), "analog" (move up/down)
# trigger id -> (label shown to user, kind, default action)
TRIGGERS = {
    "both_fists":        ("Both fists",                 "instant", "play_pause"),
    "both_palms_swipe":  ("Both open palms – swipe",    "swipe",   "window_switch"),
    "right_pinky_twice": ("Right thumb+pinky (twice)",  "instant", "minimize"),
    "left_pinky_touch":  ("Left thumb+pinky",           "instant", "maximize"),
    "palm_swipe_1hand":  ("One open palm – swipe",      "swipe",   "tab_switch"),
    "left_index_move":   ("Left index finger up/down",  "analog",  "volume"),
    "right_index_move":  ("Right index finger up/down", "analog",  "brightness"),
}

# action id -> (label, kind)
ACTIONS = {
    "none":          ("Do nothing",                    None),
    "play_pause":    ("Pause / Play (Space)",          "instant"),
    "media_toggle":  ("Media play/pause key",          "instant"),
    "mute":          ("Mute / unmute",                 "instant"),
    "minimize":      ("Minimize window",               "instant"),
    "maximize":      ("Maximize / restore window",     "instant"),
    "show_desktop":  ("Show desktop (Win+D)",          "instant"),
    "task_view":     ("Task view (Win+Tab)",           "instant"),
    "screenshot":    ("Screenshot (Win+Shift+S)",      "instant"),
    "window_switch": ("Switch window (Alt+Tab)",       "swipe"),
    "tab_switch":    ("Switch browser tab (Ctrl+Tab)", "swipe"),
    "volume":        ("Volume",                        "analog"),
    "brightness":    ("Brightness",                    "analog"),
}


def actions_for(trigger_id: str):
    """Action ids that make sense for this trigger (same kind, plus 'none')."""
    kind = TRIGGERS[trigger_id][1]
    return [a for a, (_, k) in ACTIONS.items() if a == "none" or k == kind]


def default_mapping() -> dict:
    return {t: spec[2] for t, spec in TRIGGERS.items()}


def normalize_mapping(raw) -> dict:
    """Merge a stored/partial mapping over the defaults, dropping invalid entries."""
    mapping = default_mapping()
    if isinstance(raw, dict):
        for trig, act in raw.items():
            if trig in TRIGGERS and act in actions_for(trig):
                mapping[trig] = act
    return mapping


# Volume steps (VOL_MIN..VOL_MAX = 20..50) are "gesture units"; 10 units = 1 % of
# system volume, i.e. 2-5 % per update (the same size as 1-2 media-key presses).
_VOLUME_PERCENT_PER_UNIT = 0.1

# analog profile: how a vertical finger movement is turned into a change
ANALOG = {
    "volume":     dict(thr=cfg.VOL_THR, scl=cfg.VOL_SCL, mn=cfg.VOL_MIN, mx=cfg.VOL_MAX,
                       invert=False, label="VOL",
                       apply=lambda d: set_volume(d * _VOLUME_PERCENT_PER_UNIT)),
    "brightness": dict(thr=cfg.BRT_THR, scl=cfg.BRT_SCL, mn=cfg.BRT_MIN, mx=cfg.BRT_MAX,
                       invert=cfg.INVERT_BRT, label="BRIGHT", apply=set_brightness),
}


def run_instant(action: str):
    """Perform an 'instant' action. Returns the HUD label (or None)."""
    if action == "play_pause":
        pyautogui.press("space");              return "PAUSE/PLAY"
    if action == "media_toggle":
        pyautogui.press("playpause");          return "PLAY/PAUSE"
    if action == "mute":
        pyautogui.press("volumemute");         return "MUTE"
    if action == "minimize":
        minimize_window();                     return "MINIMIZED ↓"
    if action == "maximize":
        maximize_window();                     return "MAXIMIZE / RESTORE ↑"
    if action == "show_desktop":
        pyautogui.hotkey("win", "d");          return "SHOW DESKTOP"
    if action == "task_view":
        pyautogui.hotkey("win", "tab");        return "TASK VIEW"
    if action == "screenshot":
        pyautogui.hotkey("win", "shift", "s"); return "SCREENSHOT"
    return None


def run_swipe(action: str, forward: bool, alt_held: bool = False):
    """Perform a directional action. Returns the HUD label (or None)."""
    if action == "window_switch":
        if alt_held:                              # Alt already held by the 2-hand pose
            if forward:
                pyautogui.press("tab")
            else:
                pyautogui.keyDown("shift"); pyautogui.press("tab"); pyautogui.keyUp("shift")
        else:
            pyautogui.hotkey(*(("alt", "tab") if forward else ("alt", "shift", "tab")))
        return "WIN SWITCH"
    if action == "tab_switch":
        pyautogui.hotkey(*(("ctrl", "tab") if forward else ("ctrl", "shift", "tab")))
        return "TAB SWITCH"
    return None
