"""
database.py - SQLite database layer for Secure Gesture Control System

Security features
  * Salted scrypt password hashing (legacy unsalted SHA-256 hashes are still
    accepted and silently upgraded on the next successful login).
  * Time-based lockout for admin logins, attempt cap for user passcodes.
  * First-run admin gets a random one-time password and must change it.
  * Password strength policy (password_policy_error).
"""

import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import string
import time
from contextlib import contextmanager
from datetime import datetime

from .app_config import DATA_DIR, get_logger

log = get_logger("database")

DB_PATH = os.path.join(str(DATA_DIR), "users.db")

DEFAULT_ADMIN_ID       = "Karanveer Singh"
PLACEHOLDER_ADMIN_MAIL = "admin@example.com"
FIRST_RUN_FILE         = os.path.join(str(DATA_DIR), "first_run_admin.txt")

MAX_ATTEMPTS     = 5      # wrong passwords/passcodes before locking
LOCKOUT_SECONDS  = 300    # admin lock duration (5 minutes)

# scrypt cost parameters (~16 MB RAM, a few tens of ms per hash)
_SCRYPT_N, _SCRYPT_R, _SCRYPT_P = 2 ** 14, 8, 1
_HASH_PREFIX = "scrypt"


# ─────────────────────────────────────────
#  Connection helpers
# ─────────────────────────────────────────

def get_conn():
    """A connection that waits for locks instead of failing, and survives a crash mid-write (WAL)."""
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=10000")
    conn.execute("PRAGMA synchronous=NORMAL")          # safe with WAL, much faster than FULL
    return conn


def _ensure_healthy() -> None:
    """
    Make sure users.db is a usable SQLite database before anything else touches it.
    A damaged file is moved aside (kept for inspection) and a fresh database is created, so the application
    starts instead of crashing on every launch. Also switches the file to WAL journalling.
    """
    if not os.path.exists(DB_PATH):
        return
    problem = ""
    try:
        conn = sqlite3.connect(DB_PATH, timeout=10)
        try:
            row = conn.execute("PRAGMA quick_check").fetchone()
            if not row or row[0] != "ok":
                problem = f"integrity check said: {row[0] if row else 'nothing'}"
            else:
                conn.execute("PRAGMA journal_mode=WAL")
        finally:
            conn.close()
    except sqlite3.DatabaseError as e:
        problem = str(e)
    if problem:
        stamp = time.strftime("%Y%m%d-%H%M%S")
        moved = f"{DB_PATH}.corrupt-{stamp}"
        try:
            os.replace(DB_PATH, moved)
            for ext in ("-wal", "-shm"):
                if os.path.exists(DB_PATH + ext):
                    os.remove(DB_PATH + ext)
            log.error("users.db was damaged (%s). It was moved to %s and a new database will be created.",
                      problem, moved)
        except OSError as e:
            log.error("users.db is damaged (%s) and could not be moved aside: %s", problem, e)
            raise


@contextmanager
def _db():
    """Open a connection, commit on success, always close."""
    conn = get_conn()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _add_column_if_missing(conn, table: str, column: str, ddl: str):
    cols = [r["name"] for r in conn.execute(f"PRAGMA table_info({table})")]
    if column not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")


# ─────────────────────────────────────────
#  Password hashing / policy
# ─────────────────────────────────────────

def hash_passcode(passcode: str) -> str:
    """Salted scrypt hash:  scrypt$N$r$p$<salt hex>$<hash hex>."""
    salt = os.urandom(16)
    dk = hashlib.scrypt(passcode.strip().encode(), salt=salt,
                        n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P, dklen=32)
    return f"{_HASH_PREFIX}${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${salt.hex()}${dk.hex()}"


def _is_legacy_hash(stored: str) -> bool:
    return not stored.startswith(_HASH_PREFIX + "$")


def verify_hash(passcode: str, stored: str) -> bool:
    """Constant-time check against a scrypt hash or a legacy SHA-256 hex digest."""
    if not stored:
        return False
    if _is_legacy_hash(stored):
        legacy = hashlib.sha256(passcode.strip().encode()).hexdigest()
        return hmac.compare_digest(legacy, stored)
    try:
        _, n, r, p, salt_hex, hash_hex = stored.split("$")
        dk = hashlib.scrypt(passcode.strip().encode(), salt=bytes.fromhex(salt_hex),
                            n=int(n), r=int(r), p=int(p), dklen=len(hash_hex) // 2)
        return hmac.compare_digest(dk.hex(), hash_hex)
    except Exception:
        return False


def _upgrade_hash_if_needed(user_id: str, passcode: str, stored: str):
    """Re-hash legacy SHA-256 hashes with scrypt after a successful login."""
    if _is_legacy_hash(stored):
        with _db() as conn:
            conn.execute("UPDATE users SET passcode_hash=? WHERE user_id=?",
                         (hash_passcode(passcode), user_id))
        log.info("Upgraded password hash for %s to scrypt", user_id)


_WEAK_PASSWORDS = {"password", "password1", "12345678", "123456789", "qwerty123",
                   "admin@1234", "admin1234", "iloveyou1", "welcome1"}


def password_policy_error(pwd: str):
    """Return a human-readable problem with `pwd`, or None if it is acceptable."""
    pwd = pwd or ""
    if len(pwd) < 8:
        return "Password must be at least 8 characters."
    if not any(c.isalpha() for c in pwd) or not any(c.isdigit() for c in pwd):
        return "Password must contain both letters and digits."
    if pwd.lower() in _WEAK_PASSWORDS:
        return "That password is too common. Choose another."
    return None


def _temp_password(length: int = 12) -> str:
    alphabet = string.ascii_letters + string.digits
    while True:
        pwd = "".join(secrets.choice(alphabet) for _ in range(length))
        if any(c.isalpha() for c in pwd) and any(c.isdigit() for c in pwd):
            return pwd


# ─────────────────────────────────────────
#  Schema
# ─────────────────────────────────────────

def init_db():
    """Create/upgrade all tables and seed the first-run admin account."""
    _ensure_healthy()
    with _db() as conn:
        conn.execute("PRAGMA journal_mode=WAL")      # crash-safe journalling; the setting is stored in the file
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS users (
                id               INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id          TEXT    UNIQUE NOT NULL,
                name             TEXT    NOT NULL,
                email            TEXT,
                course           TEXT,
                passcode_hash    TEXT    NOT NULL,
                role             TEXT    NOT NULL DEFAULT 'user',
                active           INTEGER NOT NULL DEFAULT 1,
                created_at       TEXT    NOT NULL,
                failed_attempts  INTEGER NOT NULL DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS login_history (
                id        INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id   TEXT NOT NULL,
                timestamp TEXT NOT NULL,
                status    TEXT NOT NULL,
                ip        TEXT
            );

            CREATE TABLE IF NOT EXISTS gesture_log (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id    TEXT NOT NULL,
                started_at TEXT NOT NULL,
                stopped_at TEXT,
                duration   REAL
            );

            -- NOTE: named user_prefs because databases created by earlier versions of
            -- this project already contain an unrelated `user_settings` table.
            CREATE TABLE IF NOT EXISTS user_prefs (
                user_id TEXT NOT NULL,
                key     TEXT NOT NULL,
                value   TEXT NOT NULL,
                PRIMARY KEY (user_id, key)
            );
        """)
        # Migrations for databases created by older versions
        _add_column_if_missing(conn, "users", "locked_until", "REAL NOT NULL DEFAULT 0")
        _add_column_if_missing(conn, "users", "must_change_password", "INTEGER NOT NULL DEFAULT 0")

        # First-run admin: only when there is no admin at all. (Seeding by name would quietly bring the
        # default account back after an admin deliberately replaced it.)
        existing = conn.execute("SELECT id FROM users WHERE role='admin' LIMIT 1").fetchone()
        if not existing:
            temp_pwd = _temp_password()
            conn.execute(
                "INSERT INTO users (user_id, name, email, course, passcode_hash, role, "
                "active, created_at, must_change_password) VALUES (?,?,?,?,?,?,?,?,1)",
                (DEFAULT_ADMIN_ID, "System Admin", PLACEHOLDER_ADMIN_MAIL, "Admin",
                 hash_passcode(temp_pwd), "admin", 1, datetime.now().isoformat())
            )
            _write_first_run_note(temp_pwd)


def first_run_credentials():
    """
    (admin_id, one-time password) while the first-run admin has not yet chosen a password, else None.

    The installed app runs without a console, so this is how the sign-in page can tell a brand-new user what to
    type. It only answers while first_run_admin.txt exists AND that account still has to change its password;
    changing the password deletes the file, so the credentials disappear for good.
    """
    try:
        with open(FIRST_RUN_FILE, encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return None
    admin_id = re.search(r"^\s*Admin ID\s*:\s*(.+?)\s*$", text, re.M)
    password = re.search(r"^\s*Password\s*:\s*(.+?)\s*$", text, re.M)
    if not admin_id or not password:
        return None
    admin = get_user(admin_id.group(1))
    if not admin or admin.get("role") != "admin" or not admin.get("must_change_password"):
        return None
    return admin_id.group(1), password.group(1)


def _write_first_run_note(temp_pwd: str):
    """Tell the installer the one-time admin password (file + console)."""
    msg = (f"First-run admin account created.\n"
           f"  Admin ID : {DEFAULT_ADMIN_ID}\n"
           f"  Password : {temp_pwd}\n"
           f"You will be asked to choose a new password at first login.\n"
           f"This file is deleted automatically once the password is changed.\n")
    try:
        with open(FIRST_RUN_FILE, "w", encoding="utf-8") as f:
            f.write(msg)
    except OSError:
        pass
    print("\n" + "=" * 60 + "\n" + msg + "=" * 60 + "\n")
    log.info("First-run admin created (temporary password written to %s)", FIRST_RUN_FILE)


# ─────────────────────────────────────────
#  Helpers
# ─────────────────────────────────────────

def generate_user_id() -> str:
    """Generate sequential GES2026XXX id."""
    with _db() as conn:
        last = conn.execute(
            "SELECT user_id FROM users WHERE role='user' ORDER BY id DESC LIMIT 1"
        ).fetchone()
    if last:
        try:
            num = int(str(last["user_id"])[7:]) + 1
        except Exception:
            num = 1
    else:
        num = 1
    return f"GES2026{num:03d}"


def generate_passcode(length: int = 6) -> str:
    return "".join(secrets.choice(string.digits) for _ in range(length))


# ─────────────────────────────────────────
#  User CRUD
# ─────────────────────────────────────────

def add_user(name: str, email: str, course: str):
    """Returns (user_id, plain_passcode) on success, raises on failure."""
    uid = generate_user_id()
    plain = generate_passcode()
    with _db() as conn:
        conn.execute(
            "INSERT INTO users (user_id, name, email, course, passcode_hash, role, active, created_at) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (uid, name.strip(), email.strip(), course.strip(), hash_passcode(plain),
             "user", 1, datetime.now().isoformat())
        )
    return uid, plain


def delete_user(user_id: str) -> bool:
    with _db() as conn:
        rows = conn.execute("DELETE FROM users WHERE user_id=? AND role='user'",
                            (user_id,)).rowcount
        if rows:
            conn.execute("DELETE FROM user_prefs WHERE user_id=?", (user_id,))
    return rows > 0


def deactivate_user(user_id: str) -> bool:
    with _db() as conn:
        rows = conn.execute(
            "UPDATE users SET active=0 WHERE user_id=? AND role='user'", (user_id,)
        ).rowcount
    return rows > 0


def activate_user(user_id: str) -> bool:
    """Re-activate an account and clear any lock / failed-attempt counter."""
    with _db() as conn:
        rows = conn.execute(
            "UPDATE users SET active=1, failed_attempts=0, locked_until=0 WHERE user_id=?",
            (user_id,)
        ).rowcount
    return rows > 0


def reset_passcode(user_id: str):
    """Returns new plain passcode."""
    plain = generate_passcode()
    with _db() as conn:
        conn.execute(
            "UPDATE users SET passcode_hash=?, failed_attempts=0, locked_until=0 WHERE user_id=?",
            (hash_passcode(plain), user_id))
    return plain


def get_all_users():
    with _db() as conn:
        rows = conn.execute("SELECT * FROM users WHERE role='user' ORDER BY id").fetchall()
    return [dict(r) for r in rows]


def get_user(user_id: str):
    with _db() as conn:
        row = conn.execute("SELECT * FROM users WHERE user_id=?", (user_id,)).fetchone()
    return dict(row) if row else None


def get_user_by_email(email: str):
    """Look up a regular user by email (for forgot passcode)."""
    with _db() as conn:
        row = conn.execute(
            "SELECT * FROM users WHERE email=? AND role='user'", (email.strip(),)
        ).fetchone()
    return dict(row) if row else None


# ─────────────────────────────────────────
#  Authentication
# ─────────────────────────────────────────

def lock_seconds_remaining(user: dict) -> int:
    """Seconds left on a time-based lock (0 = not locked)."""
    return max(0, int((user.get("locked_until") or 0) - time.time()))


def _fmt_wait(seconds: int) -> str:
    minutes, secs = divmod(seconds, 60)
    return f"{minutes} min {secs:02d} s" if minutes else f"{secs} s"


def verify_user(user_id: str, passcode: str):
    """Passcode login for regular users. Returns (ok: bool, message: str)."""
    user = get_user(user_id)
    if not user:
        return False, "User ID not found."
    if user["role"] == "admin":
        return False, "Use Admin Login for admin accounts."
    if not user["active"]:
        return False, "Account is deactivated. Contact admin."
    if user["failed_attempts"] >= MAX_ATTEMPTS:
        return False, f"Account locked after {MAX_ATTEMPTS} wrong attempts. Contact admin."
    if not verify_hash(passcode, user["passcode_hash"]):
        with _db() as conn:
            conn.execute("UPDATE users SET failed_attempts=failed_attempts+1 WHERE user_id=?",
                         (user_id,))
        log_login(user_id, "FAIL")
        remaining = MAX_ATTEMPTS - user["failed_attempts"] - 1
        return False, f"Wrong passcode. {remaining} attempt(s) left."
    with _db() as conn:
        conn.execute("UPDATE users SET failed_attempts=0 WHERE user_id=?", (user_id,))
    _upgrade_hash_if_needed(user_id, passcode, user["passcode_hash"])
    log_login(user_id, "SUCCESS")
    return True, "OK"


def verify_admin(user_id: str, password: str):
    """
    Admin password check with brute-force protection.
    After MAX_ATTEMPTS wrong passwords the account is locked for LOCKOUT_SECONDS.
    Returns (ok: bool, message: str).
    """
    generic_fail = "Invalid admin ID or password."
    user = get_user(user_id)
    if not user or user["role"] != "admin":
        return False, generic_fail          # don't reveal which part was wrong

    wait = lock_seconds_remaining(user)
    if wait:
        return False, f"Too many failed attempts. Try again in {_fmt_wait(wait)}."

    if not verify_hash(password, user["passcode_hash"]):
        attempts = user["failed_attempts"] + 1
        if attempts >= MAX_ATTEMPTS:
            with _db() as conn:
                conn.execute("UPDATE users SET failed_attempts=0, locked_until=? WHERE user_id=?",
                             (time.time() + LOCKOUT_SECONDS, user_id))
            log_login(user_id, "LOCKED")
            log.warning("Admin %s locked for %ss after %s failures",
                        user_id, LOCKOUT_SECONDS, MAX_ATTEMPTS)
            return False, (f"Too many failed attempts. Account locked for "
                           f"{_fmt_wait(LOCKOUT_SECONDS)}.")
        with _db() as conn:
            conn.execute("UPDATE users SET failed_attempts=? WHERE user_id=?",
                         (attempts, user_id))
        log_login(user_id, "FAIL")
        return False, f"{generic_fail} ({MAX_ATTEMPTS - attempts} attempt(s) left)"

    with _db() as conn:
        conn.execute("UPDATE users SET failed_attempts=0, locked_until=0 WHERE user_id=?",
                     (user_id,))
    _upgrade_hash_if_needed(user_id, password, user["passcode_hash"])
    return True, "OK"


def needs_password_change(user_id: str) -> bool:
    user = get_user(user_id)
    return bool(user and user.get("must_change_password"))


# ─────────────────────────────────────────
#  Logging helpers
# ─────────────────────────────────────────

def log_login(user_id: str, status: str):
    with _db() as conn:
        conn.execute(
            "INSERT INTO login_history (user_id, timestamp, status) VALUES (?,?,?)",
            (user_id, datetime.now().isoformat(), status)
        )


def log_gesture_start(user_id: str) -> int:
    with _db() as conn:
        cur = conn.execute(
            "INSERT INTO gesture_log (user_id, started_at) VALUES (?,?)",
            (user_id, datetime.now().isoformat())
        )
        return cur.lastrowid


def log_gesture_stop(row_id: int, started_at_str: str):
    now = datetime.now()
    try:
        duration = (now - datetime.fromisoformat(started_at_str)).total_seconds()
    except Exception:
        duration = 0
    with _db() as conn:
        conn.execute("UPDATE gesture_log SET stopped_at=?, duration=? WHERE id=?",
                     (now.isoformat(), duration, row_id))


def get_login_history(user_id: str = None, limit: int = 50):
    with _db() as conn:
        if user_id:
            rows = conn.execute(
                "SELECT * FROM login_history WHERE user_id=? ORDER BY id DESC LIMIT ?",
                (user_id, limit)).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM login_history ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]


def delete_login_history(user_id: str = None) -> int:
    """Delete login history for a specific user, or all if user_id is None."""
    with _db() as conn:
        if user_id:
            return conn.execute("DELETE FROM login_history WHERE user_id=?",
                                (user_id,)).rowcount
        return conn.execute("DELETE FROM login_history").rowcount


# ─────────────────────────────────────────
#  Gesture usage history (admin analytics)
# ─────────────────────────────────────────

def get_gesture_sessions(user_id: str = None, limit: int = 200):
    """Recent gesture sessions, newest first. Includes the user's name."""
    sql = ("SELECT g.id, g.user_id, COALESCE(u.name, '') AS name, g.started_at, "
           "g.stopped_at, g.duration FROM gesture_log g "
           "LEFT JOIN users u ON u.user_id = g.user_id ")
    args = []
    if user_id:
        sql += "WHERE g.user_id=? "
        args.append(user_id)
    sql += "ORDER BY g.id DESC LIMIT ?"
    args.append(limit)
    with _db() as conn:
        return [dict(r) for r in conn.execute(sql, args).fetchall()]


def get_gesture_stats():
    """Per-user totals: sessions, total seconds, average seconds, last used."""
    with _db() as conn:
        rows = conn.execute(
            "SELECT g.user_id, COALESCE(u.name, '') AS name, COUNT(*) AS sessions, "
            "COALESCE(SUM(g.duration), 0) AS total_seconds, "
            "COALESCE(AVG(g.duration), 0) AS avg_seconds, "
            "MAX(g.started_at) AS last_used "
            "FROM gesture_log g LEFT JOIN users u ON u.user_id = g.user_id "
            "GROUP BY g.user_id ORDER BY total_seconds DESC").fetchall()
    return [dict(r) for r in rows]


def delete_gesture_history(user_id: str = None) -> int:
    with _db() as conn:
        if user_id:
            return conn.execute("DELETE FROM gesture_log WHERE user_id=?",
                                (user_id,)).rowcount
        return conn.execute("DELETE FROM gesture_log").rowcount


# ─────────────────────────────────────────
#  Per-user settings (gaze level, identity lock, gesture mappings …)
# ─────────────────────────────────────────

def get_user_setting(user_id: str, key: str, default=None):
    """Never raises: a settings problem must not stop the app from opening."""
    try:
        with _db() as conn:
            row = conn.execute("SELECT value FROM user_prefs WHERE user_id=? AND key=?",
                               (user_id, key)).fetchone()
        return row["value"] if row else default
    except sqlite3.Error as e:
        log.warning("Could not read setting %s for %s: %s", key, user_id, e)
        return default


def set_user_setting(user_id: str, key: str, value):
    try:
        with _db() as conn:
            conn.execute("INSERT OR REPLACE INTO user_prefs (user_id, key, value) VALUES (?,?,?)",
                         (user_id, key, str(value)))
    except sqlite3.Error as e:
        log.warning("Could not save setting %s for %s: %s", key, user_id, e)


def get_user_json(user_id: str, key: str, default=None):
    raw = get_user_setting(user_id, key)
    if raw is None:
        return default
    try:
        return json.loads(raw)
    except Exception:
        return default


def set_user_json(user_id: str, key: str, obj):
    set_user_setting(user_id, key, json.dumps(obj))


# ─────────────────────────────────────────
#  Admin account management
# ─────────────────────────────────────────

def add_admin(user_id: str, name: str, email: str, password: str):
    """Create a new admin account (must change password at first login)."""
    with _db() as conn:
        conn.execute(
            "INSERT INTO users (user_id, name, email, course, passcode_hash, role, active, "
            "created_at, must_change_password) VALUES (?,?,?,?,?,?,?,?,1)",
            (user_id.strip(), name.strip(), email.strip(), "Admin",
             hash_passcode(password), "admin", 1, datetime.now().isoformat())
        )


def change_admin_password(user_id: str, new_password: str) -> bool:
    """Change password for an admin account (also clears the must-change flag)."""
    with _db() as conn:
        rows = conn.execute(
            "UPDATE users SET passcode_hash=?, failed_attempts=0, locked_until=0, "
            "must_change_password=0 WHERE user_id=? AND role='admin'",
            (hash_passcode(new_password), user_id)
        ).rowcount
    if rows and user_id == DEFAULT_ADMIN_ID:
        try:
            os.remove(FIRST_RUN_FILE)       # one-time credentials no longer valid
        except OSError:
            pass
    return rows > 0


def change_admin_email(user_id: str, new_email: str) -> bool:
    with _db() as conn:
        rows = conn.execute(
            "UPDATE users SET email=? WHERE user_id=? AND role='admin'",
            (new_email.strip(), user_id)
        ).rowcount
    return rows > 0
