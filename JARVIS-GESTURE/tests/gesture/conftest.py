"""
Shared pytest setup.

The app-data folder is redirected to a throw-away temp directory BEFORE any
project module is imported, so tests never touch the real users.db / face_db.
"""
import os
import sys
import tempfile
from pathlib import Path

_TMP = tempfile.mkdtemp(prefix="gesture_tests_")
os.environ["GESTURE_APP_DATA"] = _TMP
os.environ.pop("GESTURE_DEV_MODE", None)
os.environ["QT_QPA_PLATFORM"] = "offscreen"                       # no windows during tests
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")
for _k in ("GESTURE_SMTP_USER", "GESTURE_SMTP_PASSWORD"):
    os.environ.pop(_k, None)

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))   # project root

import pytest  # noqa: E402


@pytest.fixture()
def db(monkeypatch):
    """A fresh, empty database for each test."""
    from gesture_suite import database
    if os.path.exists(database.DB_PATH):
        os.remove(database.DB_PATH)
    monkeypatch.setattr(database, "FIRST_RUN_FILE", os.path.join(_TMP, "first_run_admin.txt"))
    database.init_db()
    return database
