"""
Gesture control plugin - start / stop / tune the hand-gesture controller by voice or chat.

Drop-in NEXA plugin (discovered automatically at start-up).

Security rules (enforced in gesture_suite.session, shared with the Gesture Hub window):
  * Gestures can only be started after a FACE sign-in (blink liveness included).
    Voice or chat never bypasses it - if nobody is signed in, the Gesture Hub opens.
  * Turning the identity lock OFF is deliberately NOT available here; do that in the
    Gesture Hub, where the signed-in person is looking at the screen.
"""

PLUGIN = {
    "name": "gesture_control",
    "description": (
        "Controls the hand-gesture controller (mouse, zoom, volume, brightness, window "
        "switching with the webcam). Use for: 'start gesture control', 'stop gesture control', "
        "'is gesture control on', 'open the gesture hub', 'sign out of gestures', 'open the admin "
        "dashboard' (only opens the window - the admin must still sign in there), and for "
        "'set eye sensitivity / gaze sensitivity to relaxed|balanced|strict|off|0-5', and "
        "'set cursor speed / mouse speed to normal|fast|turbo|1-3' (make the pointer faster or slower). "
        "Gestures need a face sign-in first - if nobody is signed in this tool opens the "
        "Gesture Hub so the user can scan their face. Do NOT use computer_control or "
        "computer_settings for these requests; they cannot run the gesture controller."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "enum": ["start", "stop", "status", "open_hub", "open_admin", "set_sensitivity",
                         "set_cursor_speed", "sign_out"],
                "description": "What to do. 'status' reports whether gestures are on and who is signed in.",
            },
            "level": {
                "type": "STRING",
                "description": ("Only for set_sensitivity: 0-5 or a word - off, very relaxed, "
                                "relaxed, balanced, strict, very strict. 'off' keeps the identity "
                                "check but never pauses gestures because of where the user looks."),
            },
            "speed": {
                "type": "STRING",
                "description": ("Only for set_cursor_speed: 1-3 or a word - normal (or slow), fast, "
                                "turbo (or very fast)."),
            },
        },
        "required": ["action"],
    },
}


def _hub(player, method: str) -> None:
    fn = getattr(player, method, None)
    if callable(fn):
        try:
            fn()
        except Exception:
            pass


def _log(player, text: str) -> None:
    if player:
        try:
            player.write_log(f"NEXA: {text}")
        except Exception:
            pass


def run(parameters: dict, player=None, session_memory=None) -> str:
    try:
        from gesture_suite.gesture_config import CURSOR_SPEED_LABELS, GAZE_LABELS
        from gesture_suite.session import get_session, parse_level, parse_speed

        action = str((parameters or {}).get("action") or "status").strip().lower()
        s = get_session()

        if action == "open_hub":
            _hub(player, "open_gesture_hub")
            return "I've opened the Gesture Hub."

        if action == "open_admin":
            _hub(player, "open_admin_hub")                 # opens the sign-in screen; never signs in
            return "I've opened the Admin dashboard. The admin has to sign in there."

        if action == "status":
            return s.status_text()

        if action == "stop":
            if not s.is_running():
                return "Gesture control is not running."
            s.stop()
            _log(player, "Gesture control stopped.")
            return "Gesture control stopped."

        if action == "sign_out":
            if not s.signed_in:
                return "Nobody is signed in."
            s.sign_out()
            return "Signed out of gesture control."

        if action in ("start", "set_sensitivity", "set_cursor_speed") and not s.signed_in:
            _hub(player, "open_gesture_hub")
            return ("Sir, gesture control needs a face sign-in first. I've opened the Gesture "
                    "Hub - please scan your face there.")

        if action == "start":
            ok, msg = s.start()
            if ok:
                _hub(player, "hide_gesture_hub")
                _log(player, "Gesture control is on. Press Esc in the camera window to stop it.")
                return ("Gesture control is on. The camera window is open; say 'stop gesture "
                        "control' or press Escape in it to stop.")
            return msg

        if action == "set_sensitivity":
            level = parse_level((parameters or {}).get("level"))
            if level is None:
                return ("Which sensitivity? Say off, relaxed, balanced, strict, or a number "
                        "from zero to five.")
            s.set_gaze_level(level)
            return f"Eye sensitivity is now {GAZE_LABELS[level]}, level {level} of 5."

        if action == "set_cursor_speed":
            speed = parse_speed((parameters or {}).get("speed"))
            if speed is None:
                return "Which speed? Say normal, fast, or turbo."
            s.set_cursor_speed(speed)
            return f"Cursor speed is now {CURSOR_SPEED_LABELS[speed]}, level {speed} of 3."

        return f"I don't know the gesture action '{action}'."
    except Exception as e:
        return f"Sir, gesture control failed: {e}"
