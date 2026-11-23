import hashlib
import time

import pytest


# ── password hashing ─────────────────────────────────────────────────────────

def test_hash_is_salted_scrypt(db):
    h1 = db.hash_passcode("Secret123")
    h2 = db.hash_passcode("Secret123")
    assert h1.startswith("scrypt$")
    assert h1 != h2                       # random salt → different every time
    assert db.verify_hash("Secret123", h1)
    assert db.verify_hash("Secret123", h2)
    assert not db.verify_hash("secret123", h1)


def test_legacy_sha256_hash_still_verifies(db):
    legacy = hashlib.sha256(b"OldPass9").hexdigest()
    assert db.verify_hash("OldPass9", legacy)
    assert not db.verify_hash("wrong", legacy)


def test_garbage_hash_never_verifies(db):
    assert not db.verify_hash("x", "")
    assert not db.verify_hash("x", "scrypt$broken")


def test_legacy_hash_is_upgraded_on_admin_login(db):
    legacy = hashlib.sha256(b"OldAdmin1").hexdigest()
    db.add_admin("boss", "Boss", "boss@example.org", "tmp-password1")
    with db._db() as conn:
        conn.execute("UPDATE users SET passcode_hash=?, must_change_password=0 WHERE user_id='boss'",
                     (legacy,))
    ok, _ = db.verify_admin("boss", "OldAdmin1")
    assert ok
    assert db.get_user("boss")["passcode_hash"].startswith("scrypt$")
    assert db.verify_admin("boss", "OldAdmin1")[0]       # still works after upgrade


# ── password policy ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("pwd", ["short1", "allletters", "12345678", "", "Admin@1234", "password1"])
def test_policy_rejects_weak(db, pwd):
    assert db.password_policy_error(pwd)


def test_policy_accepts_good(db):
    assert db.password_policy_error("Gesture2026") is None


# ── first-run admin ──────────────────────────────────────────────────────────

def test_first_run_admin_has_random_temp_password(db):
    admin = db.get_user(db.DEFAULT_ADMIN_ID)
    assert admin["role"] == "admin"
    assert admin["must_change_password"] == 1
    assert not db.verify_admin(db.DEFAULT_ADMIN_ID, "Admin@1234")[0]   # no well-known default
    assert db.needs_password_change(db.DEFAULT_ADMIN_ID)


def test_first_run_credentials_are_available_until_the_password_is_changed(db):
    admin_id, password = db.first_run_credentials()
    assert admin_id == db.DEFAULT_ADMIN_ID
    assert db.verify_admin(admin_id, password)[0]                  # exactly what the person must type
    db.change_admin_password(admin_id, "BrandNew123")
    assert db.first_run_credentials() is None                      # gone for good


def test_first_run_credentials_ignore_a_stale_or_broken_file(db, tmp_path, monkeypatch):
    db.change_admin_password(db.DEFAULT_ADMIN_ID, "BrandNew123")   # file deleted by the change
    stale = tmp_path / "first_run_admin.txt"
    stale.write_text(f"  Admin ID : {db.DEFAULT_ADMIN_ID}\n  Password : OldTemp12345\n", encoding="utf-8")
    monkeypatch.setattr(db, "FIRST_RUN_FILE", str(stale))
    assert db.first_run_credentials() is None                      # account no longer has to change its password
    stale.write_text("garbage", encoding="utf-8")
    assert db.first_run_credentials() is None


def test_changing_password_clears_must_change_flag(db):
    assert db.change_admin_password(db.DEFAULT_ADMIN_ID, "BrandNew123")
    assert not db.needs_password_change(db.DEFAULT_ADMIN_ID)
    assert db.verify_admin(db.DEFAULT_ADMIN_ID, "BrandNew123")[0]


def test_new_admin_must_change_password(db):
    db.add_admin("second", "Second", "s@example.org", "Temp12345")
    assert db.needs_password_change("second")


# ── admin lockout ────────────────────────────────────────────────────────────

def test_admin_locks_after_max_attempts(db):
    db.change_admin_password(db.DEFAULT_ADMIN_ID, "RightPass1")
    for i in range(db.MAX_ATTEMPTS - 1):
        ok, msg = db.verify_admin(db.DEFAULT_ADMIN_ID, "wrong")
        assert not ok and "locked" not in msg.lower()
    ok, msg = db.verify_admin(db.DEFAULT_ADMIN_ID, "wrong")
    assert not ok and "locked" in msg.lower()
    # even the correct password is refused while locked
    ok, msg = db.verify_admin(db.DEFAULT_ADMIN_ID, "RightPass1")
    assert not ok and "try again" in msg.lower()


def test_lock_expires(db):
    db.change_admin_password(db.DEFAULT_ADMIN_ID, "RightPass1")
    for _ in range(db.MAX_ATTEMPTS):
        db.verify_admin(db.DEFAULT_ADMIN_ID, "wrong")
    with db._db() as conn:
        conn.execute("UPDATE users SET locked_until=? WHERE user_id=?",
                     (time.time() - 1, db.DEFAULT_ADMIN_ID))
    assert db.verify_admin(db.DEFAULT_ADMIN_ID, "RightPass1")[0]


def test_failed_logins_are_recorded(db):
    db.verify_admin(db.DEFAULT_ADMIN_ID, "wrong")
    statuses = [h["status"] for h in db.get_login_history(db.DEFAULT_ADMIN_ID)]
    assert "FAIL" in statuses


def test_login_error_does_not_reveal_whether_id_exists(db):
    unknown = db.verify_admin("nobody", "whatever1")[1]
    known = db.verify_admin(db.DEFAULT_ADMIN_ID, "whatever1")[1]
    assert unknown.split("(")[0].strip() == known.split("(")[0].strip()


# ── users ────────────────────────────────────────────────────────────────────

def test_add_user_and_passcode_login(db):
    uid, plain = db.add_user("Asha", "asha@example.org", "BCA")
    assert uid == "GES2026001" and len(plain) == 6 and plain.isdigit()
    assert db.verify_user(uid, plain)[0]
    assert db.get_user(uid)["passcode_hash"].startswith("scrypt$")


def test_user_locked_after_wrong_passcodes_and_activate_clears(db):
    uid, plain = db.add_user("Ravi", "r@example.org", "MCA")
    for _ in range(db.MAX_ATTEMPTS):
        db.verify_user(uid, "000000x")
    assert "locked" in db.verify_user(uid, plain)[1].lower()
    db.activate_user(uid)
    assert db.verify_user(uid, plain)[0]


def test_delete_user_removes_settings(db):
    uid, _ = db.add_user("Temp", "t@example.org", "BBA")
    db.set_user_setting(uid, "gaze_level", 4)
    assert db.delete_user(uid)
    assert db.get_user_setting(uid, "gaze_level") is None


# ── per-user settings ────────────────────────────────────────────────────────

def test_settings_roundtrip(db):
    db.set_user_setting("u1", "gaze_level", 4)
    assert db.get_user_setting("u1", "gaze_level") == "4"
    assert db.get_user_setting("u1", "missing", "dflt") == "dflt"
    db.set_user_json("u1", "gesture_map", {"both_fists": "mute"})
    assert db.get_user_json("u1", "gesture_map") == {"both_fists": "mute"}
    db.set_user_setting("u1", "gaze_level", 2)               # overwrite
    assert db.get_user_setting("u1", "gaze_level") == "2"


# ── gesture history ──────────────────────────────────────────────────────────

def test_gesture_stats(db):
    uid, _ = db.add_user("Meena", "m@example.org", "BCA")
    for secs in (10, 30):
        rid = db.log_gesture_start(uid)
        from datetime import datetime, timedelta
        started = (datetime.now() - timedelta(seconds=secs)).isoformat()
        db.log_gesture_stop(rid, started)
    stats = {r["user_id"]: r for r in db.get_gesture_stats()}
    assert stats[uid]["sessions"] == 2
    assert 39 <= stats[uid]["total_seconds"] <= 42
    assert stats[uid]["name"] == "Meena"
    assert len(db.get_gesture_sessions(uid)) == 2
    assert db.delete_gesture_history(uid) == 2
    assert db.get_gesture_stats() == []


def test_migration_adds_columns_to_old_database(db):
    """A database from an older version (no lock / must-change columns) is upgraded."""
    import sqlite3, os
    os.remove(db.DB_PATH)
    conn = sqlite3.connect(db.DB_PATH)
    conn.execute("""CREATE TABLE users (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT UNIQUE NOT NULL,
        name TEXT NOT NULL, email TEXT, course TEXT, passcode_hash TEXT NOT NULL,
        role TEXT NOT NULL DEFAULT 'user', active INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL, failed_attempts INTEGER NOT NULL DEFAULT 0)""")
    conn.execute("INSERT INTO users (user_id,name,passcode_hash,role,created_at) VALUES "
                 "('old','Old','%s','admin','2024-01-01')" % hashlib.sha256(b"Legacy123").hexdigest())
    conn.commit(); conn.close()
    db.init_db()
    old = db.get_user("old")
    assert old["locked_until"] == 0 and old["must_change_password"] == 0
    assert db.verify_admin("old", "Legacy123")[0]


def test_old_incompatible_user_settings_table_does_not_break_settings(db):
    """
    Regression: real databases from earlier versions already contain a
    `user_settings` table with different columns. Settings must still work and
    the legacy table must be left untouched.
    """
    import sqlite3, os
    os.remove(db.DB_PATH)
    conn = sqlite3.connect(db.DB_PATH)
    conn.execute("""CREATE TABLE user_settings (user_id TEXT PRIMARY KEY,
                    voice_gender TEXT NOT NULL DEFAULT 'male', eye_sensitivity REAL DEFAULT 0.5)""")
    conn.execute("INSERT INTO user_settings (user_id) VALUES ('legacy-user')")
    conn.commit(); conn.close()

    db.init_db()
    db.set_user_setting("u1", "gaze_level", 5)
    assert db.get_user_setting("u1", "gaze_level") == "5"
    db.set_user_json("u1", "gesture_map", {"both_fists": "mute"})
    assert db.get_user_json("u1", "gesture_map") == {"both_fists": "mute"}

    conn = sqlite3.connect(db.DB_PATH)
    assert conn.execute("SELECT user_id FROM user_settings").fetchall() == [("legacy-user",)]
    conn.close()


def test_settings_reads_never_raise_even_if_table_is_broken(db):
    with db._db() as conn:
        conn.execute("DROP TABLE user_prefs")
    assert db.get_user_setting("u1", "gaze_level", "fallback") == "fallback"
    db.set_user_setting("u1", "gaze_level", 3)           # must not raise either


def test_default_admin_is_not_recreated_when_another_admin_exists(db):
    """Replacing the default admin must stick: the next start-up may not bring it back."""
    db.add_admin("replacement", "New Admin", "new@example.org", "tmp-Pass123")
    with db._db() as conn:
        conn.execute("DELETE FROM users WHERE user_id=?", (db.DEFAULT_ADMIN_ID,))
    db.init_db()
    assert db.get_user(db.DEFAULT_ADMIN_ID) is None
    with db._db() as conn:
        admins = [r["user_id"] for r in conn.execute("SELECT user_id FROM users WHERE role='admin'")]
    assert admins == ["replacement"]


def test_a_default_admin_is_created_when_there_are_no_admins_at_all(db):
    with db._db() as conn:
        conn.execute("DELETE FROM users WHERE role='admin'")
    db.init_db()
    assert db.get_user(db.DEFAULT_ADMIN_ID) is not None
