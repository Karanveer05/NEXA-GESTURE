"""
app_config.py - shared paths, logging and secrets/config loading.

* DATA_DIR   – where users.db, face_db, logs and smtp_config.json live.
               Order of precedence:
                 1. env var GESTURE_APP_DATA
                 2. legacy C:\\GestureAppData (kept so existing installs keep their data)
                 3. per-user app-data folder (platformdirs / %APPDATA%)
* get_logger – one rotating-file + console logger for the whole app.
* load_smtp  – SMTP settings from env vars or DATA_DIR/smtp_config.json
               (credentials are NEVER stored in source code).
"""

import json
import logging
import os
from logging.handlers import RotatingFileHandler
from pathlib import Path

_LEGACY_DIR = Path(r"C:\GestureAppData")
_APP_NAME   = "GestureControl"


def _resolve_data_dir() -> Path:
    env = os.environ.get("GESTURE_APP_DATA")
    if env:
        return Path(env)
    if _LEGACY_DIR.exists():
        return _LEGACY_DIR
    try:
        from platformdirs import user_data_dir
        return Path(user_data_dir(_APP_NAME, appauthor=False))
    except Exception:
        base = os.environ.get("APPDATA") or str(Path.home())
        return Path(base) / _APP_NAME


DATA_DIR = _resolve_data_dir()
DATA_DIR.mkdir(parents=True, exist_ok=True)

LOG_PATH = DATA_DIR / "app.log"

# Developer switch: shows the OTP on screen when e-mail delivery fails.
# Off by default – otherwise a failed e-mail would bypass the 2nd factor.
DEV_MODE = os.environ.get("GESTURE_DEV_MODE", "0") == "1"


# ── Logging ──────────────────────────────────────────────────────────────────

_configured = False


def _configure_logging():
    global _configured
    if _configured:
        return
    root = logging.getLogger("gesture")
    root.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s",
                            "%Y-%m-%d %H:%M:%S")
    try:
        fh = RotatingFileHandler(LOG_PATH, maxBytes=512_000, backupCount=3,
                                 encoding="utf-8")
        fh.setFormatter(fmt)
        root.addHandler(fh)
    except Exception:
        pass            # read-only folder etc. – console logging still works
    sh = logging.StreamHandler()
    sh.setFormatter(fmt)
    root.addHandler(sh)
    root.propagate = False
    _configured = True


def get_logger(name: str) -> logging.Logger:
    """Return a child logger of 'gesture' (e.g. get_logger('engine'))."""
    _configure_logging()
    return logging.getLogger(f"gesture.{name}")


# ── SMTP settings (kept out of source control) ───────────────────────────────

SMTP_CONFIG_PATH = DATA_DIR / "smtp_config.json"


def load_smtp() -> dict:
    """
    Returns {"host", "port", "user", "password"}.
    Env vars (GESTURE_SMTP_HOST/PORT/USER/PASSWORD) override smtp_config.json.
    """
    cfg = {"host": "smtp.gmail.com", "port": 587, "user": "", "password": ""}
    try:
        if SMTP_CONFIG_PATH.exists():
            cfg.update(json.loads(SMTP_CONFIG_PATH.read_text(encoding="utf-8")))
    except Exception as e:
        get_logger("config").warning("Could not read %s: %s", SMTP_CONFIG_PATH, e)
    for key, env in (("host", "GESTURE_SMTP_HOST"), ("port", "GESTURE_SMTP_PORT"),
                     ("user", "GESTURE_SMTP_USER"), ("password", "GESTURE_SMTP_PASSWORD")):
        if os.environ.get(env):
            cfg[key] = os.environ[env]
    cfg["port"] = int(cfg["port"])
    return cfg
