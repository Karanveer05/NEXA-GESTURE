"""
admin_service.py - everything the admin dashboard does, with no Qt in it.

Sign-in is a strict three-step ladder (same rules as the original admin app):

    1. password        db.verify_admin()   - 5 wrong tries lock the account for 5 minutes
    2. e-mailed OTP    60 s, 5 guesses, 15 s resend cooldown
    3. forced change   only while the account still has its temporary password

Nothing in the dashboard works until all steps are done (`signed_in`). Every method
that changes data checks this, so the window cannot be bypassed by calling the service
directly (the voice plugin only ever *opens* the window, it never logs anyone in).

Methods block (camera, SMTP), so the Qt side calls them from a worker thread.
"""

import sqlite3
import threading
from dataclasses import dataclass, field

from . import database as db
from . import app_config
from .app_config import get_logger
from .otp import otp_manager
from .validation import VALID_COURSES, clean_name, is_valid_email

log = get_logger("admin")


@dataclass
class Result:
    ok: bool
    message: str = ""
    data: dict = field(default_factory=dict)


def otp_fallback_allowed(admin) -> bool:
    """
    Showing the OTP on screen when e-mail fails would defeat the second factor, so it is only
    allowed in dev mode (GESTURE_DEV_MODE=1) or while the admin still has the placeholder
    address (fresh install - there is nobody to e-mail yet).
    """
    if app_config.DEV_MODE:                       # read at call time so it can be switched in tests
        return True
    email = ((admin or {}).get("email") or "").strip().lower()
    return email == db.PLACEHOLDER_ADMIN_MAIL


class AdminService:
    def __init__(self):
        self._lock = threading.RLock()
        self.admin = None                 # set once the OTP has been accepted
        self._pw_ok_for = None            # admin id whose password was accepted (waiting for OTP)
        self._must_change = False
        self._reset_for = None            # admin id with an OTP outstanding for password reset

    # ── state ─────────────────────────────────────────────────────────────────
    @property
    def signed_in(self) -> bool:
        return self.admin is not None and not self._must_change

    @property
    def needs_password_change(self) -> bool:
        return self.admin is not None and self._must_change

    def sign_out(self):
        with self._lock:
            self.admin = self._pw_ok_for = self._reset_for = None
            self._must_change = False

    def _denied(self) -> Result:
        return Result(False, "Sign in as an admin first.")

    # ── step 1: password ──────────────────────────────────────────────────────
    def login(self, admin_id: str, password: str) -> Result:
        admin_id = (admin_id or "").strip()
        if not admin_id or not (password or "").strip():
            return Result(False, "Fill in both fields.")
        ok, msg = db.verify_admin(admin_id, password)
        if not ok:
            return Result(False, msg)
        with self._lock:
            self.admin = None
            self._must_change = False
            self._pw_ok_for = admin_id
        return Result(True, "Password accepted.")

    # ── step 2: OTP ───────────────────────────────────────────────────────────
    def send_otp(self, resend: bool = False) -> Result:
        """E-mail a fresh OTP to the admin whose password was just accepted."""
        admin_id = self._pw_ok_for
        if not admin_id:
            return self._denied()
        if resend:
            wait = otp_manager.cooldown_remaining(admin_id)
            if wait:
                return Result(False, f"Please wait {wait}s before resending.")
        return self._deliver_otp(admin_id)

    def _deliver_otp(self, admin_id: str) -> Result:
        admin = db.get_user(admin_id)
        email = (admin or {}).get("email") or db.PLACEHOLDER_ADMIN_MAIL
        otp = otp_manager.generate(admin_id)
        ok, msg = otp_manager.send_email(email, otp, admin_id)
        if ok:
            return Result(True, f"OTP sent to {email} (expires in 60 s).", {"email": email})
        if otp_fallback_allowed(admin):
            return Result(True, f"E-mail failed ({msg}). Developer mode - your OTP: {otp}",
                          {"email": email, "dev_otp": otp})
        return Result(False, f"Could not send the OTP e-mail. {msg}")

    def verify_otp(self, code: str) -> Result:
        admin_id = self._pw_ok_for
        if not admin_id:
            return self._denied()
        code = (code or "").strip()
        if not code:
            return Result(False, "Enter the OTP.")
        ok, msg = otp_manager.verify(admin_id, code)
        if not ok:
            return Result(False, msg)
        admin = db.get_user(admin_id)
        db.log_login(admin_id, "SUCCESS")
        with self._lock:
            self.admin = admin
            self._must_change = bool(admin.get("must_change_password"))
            self._pw_ok_for = None
        return Result(True, "Signed in.", {"must_change": self._must_change})

    # ── step 3: forced password change ───────────────────────────────────────
    def force_change(self, new: str, confirm: str) -> Result:
        if not self.needs_password_change:
            return self._denied()
        return self._set_password(new, confirm, clear_flag=True)

    def _set_password(self, new: str, confirm: str, clear_flag: bool = False) -> Result:
        new, confirm = (new or "").strip(), (confirm or "").strip()
        problem = db.password_policy_error(new)
        if problem:
            return Result(False, problem)
        if new != confirm:
            return Result(False, "Passwords do not match.")
        if not db.change_admin_password(self.admin["user_id"], new):
            return Result(False, "Could not update the password.")
        log.info("Admin %s changed their password", self.admin["user_id"])
        if clear_flag:
            self._must_change = False
            self.admin = db.get_user(self.admin["user_id"])
        return Result(True, "Password changed.")

    # ── forgot password ──────────────────────────────────────────────────────
    def start_reset(self, admin_id: str) -> Result:
        """Always answers the same way, so it cannot be used to discover admin IDs."""
        admin_id = (admin_id or "").strip()
        if not admin_id:
            return Result(False, "Enter your Admin ID.")
        generic = Result(True, "If that admin account exists, an OTP has been sent to its e-mail.")
        admin = db.get_user(admin_id)
        if not admin or admin["role"] != "admin" or not admin.get("email"):
            return generic
        wait = otp_manager.cooldown_remaining(admin_id)
        if wait:
            return Result(False, f"Please wait {wait}s before requesting another OTP.")
        res = self._deliver_otp(admin_id)
        if not res.ok:
            return res
        self._reset_for = admin_id
        if res.data.get("dev_otp"):
            return res                                    # dev/bootstrap mode only
        return generic

    def finish_reset(self, admin_id: str, otp: str, new: str, confirm: str) -> Result:
        admin_id = (admin_id or "").strip()
        new, confirm = (new or "").strip(), (confirm or "").strip()
        problem = db.password_policy_error(new)
        if problem:
            return Result(False, problem)
        if new != confirm:
            return Result(False, "Passwords do not match.")
        ok, msg = otp_manager.verify(admin_id, (otp or "").strip())
        if not ok:
            return Result(False, msg)
        if not db.change_admin_password(admin_id, new):
            return Result(False, "Could not update the password.")
        log.info("Admin %s reset their password by e-mail OTP", admin_id)
        return Result(True, "Password changed. Please sign in with the new password.")

    # ── users ────────────────────────────────────────────────────────────────
    def list_users(self, search: str = ""):
        if not self.signed_in:
            return []
        q = (search or "").strip().lower()
        users = db.get_all_users()
        if q:
            users = [u for u in users if q in " ".join(
                str(u.get(k) or "") for k in ("user_id", "name", "email", "course")).lower()]
        return users

    def add_user(self, name: str, email: str, course: str) -> Result:
        if not self.signed_in:
            return self._denied()
        name, email, course = clean_name(name), (email or "").strip(), (course or "").strip()
        if not name:
            return Result(False, "Full name is required.")
        if not email:
            return Result(False, "E-mail address is required.")
        if not is_valid_email(email):
            return Result(False, "Invalid e-mail format. It must look like user@domain.com.")
        if course not in VALID_COURSES:
            return Result(False, "Please choose a course from the list.")
        try:
            uid, passcode = db.add_user(name, email, course)
        except Exception as e:
            log.error("add_user failed: %s", e)
            return Result(False, f"Could not create the user: {e}")
        return Result(True, f"User {name} created.", {"user_id": uid, "passcode": passcode})

    def delete_user(self, user_id: str) -> Result:
        if not self.signed_in:
            return self._denied()
        if not db.delete_user(user_id):
            return Result(False, "Deletion failed (the account may be an admin).")
        try:
            from . import face_auth
            face_auth.delete_face(user_id)
        except Exception as e:
            log.warning("Could not delete the face data of %s: %s", user_id, e)
        log.info("Admin %s deleted user %s", self.admin["user_id"], user_id)
        return Result(True, f"User {user_id} deleted.")

    def set_user_active(self, user_id: str, active: bool) -> Result:
        if not self.signed_in:
            return self._denied()
        changed = db.activate_user(user_id) if active else db.deactivate_user(user_id)
        if not changed:
            return Result(False, "No such user.")
        return Result(True, f"User {user_id} {'activated' if active else 'deactivated'}.")

    def reset_passcode(self, user_id: str) -> Result:
        if not self.signed_in:
            return self._denied()
        user = db.get_user(user_id)
        if not user or user["role"] != "user":
            return Result(False, "No such user.")
        pin = db.reset_passcode(user_id)
        if user.get("email"):
            threading.Thread(
                target=lambda: otp_manager.send_email(user["email"], f"Your new passcode: {pin}",
                                                      user["name"]),
                daemon=True).start()
        return Result(True, "Passcode reset.", {"passcode": pin, "emailed": bool(user.get("email"))})

    def enroll_face(self, user_id: str) -> Result:
        """Opens the camera (blocking). Run from a worker thread."""
        if not self.signed_in:
            return self._denied()
        user = db.get_user(user_id)
        if not user or user["role"] != "user":
            return Result(False, "No such user.")
        try:
            from . import face_auth
            ok, msg = face_auth.enroll_face(user_id, user["name"])
        except Exception as e:
            return Result(False, str(e))
        return Result(ok, f"Face enrolled for {user['name']} ({user_id})." if ok else (msg or "Enrolment failed."))

    # ── history / usage ──────────────────────────────────────────────────────
    def login_history(self, user_filter: str = "", limit: int = 200):
        if not self.signed_in:
            return []
        return db.get_login_history(user_id=(user_filter or "").strip() or None, limit=limit)

    def clear_login_history(self, user_id: str | None = None) -> Result:
        if not self.signed_in:
            return self._denied()
        n = db.delete_login_history(user_id=user_id)
        return Result(True, f"Deleted {n} record(s).", {"deleted": n})

    def gesture_stats(self):
        return db.get_gesture_stats() if self.signed_in else []

    def gesture_sessions(self, user_id: str | None = None, limit: int = 200):
        return db.get_gesture_sessions(user_id=user_id, limit=limit) if self.signed_in else []

    def clear_gesture_history(self, user_id: str | None = None) -> Result:
        if not self.signed_in:
            return self._denied()
        n = db.delete_gesture_history(user_id=user_id)
        return Result(True, f"Deleted {n} session(s).", {"deleted": n})

    # ── admin settings ───────────────────────────────────────────────────────
    def change_password(self, current: str, new: str, confirm: str) -> Result:
        if not self.signed_in:
            return self._denied()
        if not (current or "").strip() or not (new or "").strip() or not (confirm or "").strip():
            return Result(False, "All fields are required.")
        ok, msg = db.verify_admin(self.admin["user_id"], current)
        if not ok:
            return Result(False, msg)
        return self._set_password(new, confirm)

    def change_email(self, new_email: str) -> Result:
        if not self.signed_in:
            return self._denied()
        new_email = (new_email or "").strip()
        if not new_email:
            return Result(False, "E-mail address is required.")
        if not is_valid_email(new_email):
            return Result(False, "Invalid e-mail format. It must look like user@domain.com.")
        if not db.change_admin_email(self.admin["user_id"], new_email):
            return Result(False, "Could not update the e-mail.")
        self.admin = db.get_user(self.admin["user_id"])
        return Result(True, f"E-mail updated to {new_email}.")

    def add_admin(self, admin_id: str, name: str, email: str, password: str) -> Result:
        if not self.signed_in:
            return self._denied()
        admin_id, name, email, password = (admin_id or "").strip(), clean_name(name), \
            (email or "").strip(), (password or "").strip()
        if not admin_id or not name or not email or not password:
            return Result(False, "All fields are required.")
        if not is_valid_email(email):
            return Result(False, "Invalid e-mail format. It must look like user@domain.com.")
        problem = db.password_policy_error(password)
        if problem:
            return Result(False, problem)
        try:
            db.add_admin(admin_id, name, email, password)
        except sqlite3.IntegrityError:
            return Result(False, "That admin ID already exists.")
        except Exception as e:
            return Result(False, f"Could not create the admin: {e}")
        return Result(True, f"Admin '{admin_id}' created. They must change this password at first login.")
