"""The voice/text plugin: discovery by Nexa's real loader + its security rules."""
import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

from gesture_suite import session as sess
from tests.gesture.test_session import FakeEngine, sign_in  # noqa: F401  (fixtures reused)


def load_plugin():
    spec = importlib.util.spec_from_file_location("gesture_control_plugin", ROOT / "plugins" / "gesture_control.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Player:
    def __init__(self):
        self.calls, self.logs = [], []

    def open_admin_hub(self):
        self.calls.append("admin")

    def open_gesture_hub(self):
        self.calls.append("open")

    def hide_gesture_hub(self):
        self.calls.append("hide")

    def write_log(self, t):
        self.logs.append(t)


@pytest.fixture()
def env(db, monkeypatch):
    FakeEngine.instances.clear()
    s = sess.GestureSession(engine_factory=FakeEngine)
    monkeypatch.setattr(sess, "_session", s)
    uid, _ = db.add_user("Asha", "asha@example.org", "BCA")
    return load_plugin(), s, Player(), uid


# ── discovery with the project's real plugin loader ──────────────────────────

def test_nexa_loader_accepts_the_plugin():
    from core.plugin_loader import discover_plugins
    messages = []
    reg = discover_plugins(ROOT / "plugins", set(), logger=messages.append)
    assert reg.has("gesture_control"), f"plugin was not discovered / failed validation: {messages}"
    decl = [d for d in reg.get_tool_declarations() if d["name"] == "gesture_control"][0]
    assert decl["parameters"]["properties"]["action"]["enum"][:2] == ["start", "stop"]


# ── security ─────────────────────────────────────────────────────────────────

def test_voice_cannot_start_gestures_without_face_sign_in(env):
    plugin, s, player, _ = env
    out = plugin.run({"action": "start"}, player)
    assert "sign-in" in out.lower() or "sign in" in out.lower()
    assert player.calls == ["open"]                  # the hub opens for the face scan
    assert FakeEngine.instances == [] and not s.is_running()


def test_voice_cannot_change_sensitivity_when_signed_out(env):
    plugin, s, player, _ = env
    out = plugin.run({"action": "set_sensitivity", "level": "off"}, player)
    assert "sign-in" in out.lower()
    assert s.gaze_level == sess.GAZE_DEFAULT


def test_identity_lock_cannot_be_disabled_by_voice(env):
    plugin, s, player, uid = env
    assert "identity_lock" not in plugin.PLUGIN["parameters"]["properties"]["action"]["enum"]
    out = plugin.run({"action": "identity_lock", "level": "off"}, player)
    assert "don't know" in out.lower() and s.face_lock is True


# ── normal use ───────────────────────────────────────────────────────────────

def test_start_stop_status_flow(env, monkeypatch):
    plugin, s, player, uid = env
    sign_in(monkeypatch, s, uid)
    assert "off" in plugin.run({"action": "status"}, player)
    out = plugin.run({"action": "start"}, player)
    assert "on" in out.lower() and s.is_running() and "hide" in player.calls
    assert "running" in plugin.run({"action": "status"}, player)
    assert "stopped" in plugin.run({"action": "stop"}, player).lower()
    assert not s.is_running()
    assert "not running" in plugin.run({"action": "stop"}, player).lower()


@pytest.mark.parametrize("word,level", [("off", 0), ("relaxed", 2), ("very strict", 5), ("3", 3)])
def test_set_sensitivity_by_words(env, monkeypatch, word, level):
    plugin, s, player, uid = env
    sign_in(monkeypatch, s, uid)
    out = plugin.run({"action": "set_sensitivity", "level": word}, player)
    assert s.gaze_level == level and f"level {level}" in out


def test_voice_cannot_change_cursor_speed_when_signed_out(env):
    plugin, s, player, _ = env
    out = plugin.run({"action": "set_cursor_speed", "speed": "fast"}, player)
    assert "sign-in" in out.lower() and s.cursor_speed == 1


@pytest.mark.parametrize("word,speed", [("normal", 1), ("fast", 2), ("turbo", 3), ("very fast", 3)])
def test_set_cursor_speed_by_words(env, monkeypatch, word, speed):
    plugin, s, player, uid = env
    sign_in(monkeypatch, s, uid)
    out = plugin.run({"action": "set_cursor_speed", "speed": word}, player)
    assert s.cursor_speed == speed and f"level {speed}" in out


def test_unclear_cursor_speed_asks_again_and_changes_nothing(env, monkeypatch):
    plugin, s, player, uid = env
    sign_in(monkeypatch, s, uid)
    out = plugin.run({"action": "set_cursor_speed", "speed": "sideways"}, player)
    assert "which speed" in out.lower() and s.cursor_speed == 1


def test_unclear_sensitivity_asks_again_and_changes_nothing(env, monkeypatch):
    plugin, s, player, uid = env
    sign_in(monkeypatch, s, uid)
    out = plugin.run({"action": "set_sensitivity", "level": "sideways"}, player)
    assert "which sensitivity" in out.lower() and s.gaze_level == sess.GAZE_DEFAULT


def test_open_hub_and_sign_out(env, monkeypatch):
    plugin, s, player, uid = env
    assert "opened" in plugin.run({"action": "open_hub"}, player).lower()
    assert "nobody" in plugin.run({"action": "sign_out"}, player).lower()
    sign_in(monkeypatch, s, uid)
    assert "signed out" in plugin.run({"action": "sign_out"}, player).lower()
    assert not s.signed_in


def test_plugin_never_raises(env):
    plugin, s, player, _ = env
    assert isinstance(plugin.run(None, None), str)
    assert isinstance(plugin.run({"action": 123}, None), str)


def test_voice_can_open_the_admin_window_but_never_signs_anyone_in(env):
    plugin, s, player, _ = env
    assert "open_admin" in plugin.PLUGIN["parameters"]["properties"]["action"]["enum"]
    out = plugin.run({"action": "open_admin"}, player)
    assert player.calls == ["admin"] and "sign in" in out.lower()
    from gesture_suite.admin_service import AdminService
    assert not AdminService().signed_in                      # nothing in the plugin path touches admin auth
