"""
otp.py - OTP generation, validation, and email delivery

SMTP credentials are NOT stored here. They are read (at send time) from
environment variables or from <data dir>/smtp_config.json – see app_config.py
and information/email_setup_guide.txt.
"""

import hmac
import secrets
import smtplib
import ssl
import threading
import time
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

from .app_config import get_logger, load_smtp

log = get_logger("otp")

OTP_EXPIRY_SECONDS   = 60   # 1 minute
MAX_VERIFY_ATTEMPTS  = 5    # wrong guesses before the OTP is thrown away
RESEND_COOLDOWN_SECS = 15   # minimum gap between two OTPs for the same account
SMTP_TIMEOUT_SECS    = 15


class OTPManager:
    """Thread-safe OTP store with auto-expiry, attempt limit and resend cooldown."""

    def __init__(self):
        # user_id -> {"otp": str, "expire": float, "issued": float, "tries": int}
        self._store: dict = {}
        self._lock = threading.Lock()

    # ── Generate ──────────────────────────────────────────────────────────────

    def cooldown_remaining(self, user_id: str) -> int:
        """Seconds the caller must still wait before requesting another OTP."""
        with self._lock:
            entry = self._store.get(user_id)
            if not entry:
                return 0
            return max(0, int(entry["issued"] + RESEND_COOLDOWN_SECS - time.time() + 0.999))

    def generate(self, user_id: str) -> str:
        otp = f"{secrets.randbelow(900000) + 100000}"      # 6 digits, CSPRNG
        now = time.time()
        with self._lock:
            self._store[user_id] = {"otp": otp, "expire": now + OTP_EXPIRY_SECONDS,
                                    "issued": now, "tries": 0}
        return otp

    # ── Verify ────────────────────────────────────────────────────────────────

    def verify(self, user_id: str, entered: str) -> tuple[bool, str]:
        with self._lock:
            entry = self._store.get(user_id)
            if not entry:
                return False, "No OTP generated. Request a new one."
            if time.time() > entry["expire"]:
                self._store.pop(user_id, None)
                return False, "OTP expired. Request a new one."
            if not hmac.compare_digest(entered.strip(), entry["otp"]):
                entry["tries"] += 1
                if entry["tries"] >= MAX_VERIFY_ATTEMPTS:
                    self._store.pop(user_id, None)
                    log.warning("OTP for %s discarded after %s wrong guesses",
                                user_id, MAX_VERIFY_ATTEMPTS)
                    return False, "Too many wrong attempts. Request a new OTP."
                left = MAX_VERIFY_ATTEMPTS - entry["tries"]
                return False, f"Wrong OTP. {left} attempt(s) left."
            self._store.pop(user_id, None)
        return True, "OK"

    # ── Send via Email ────────────────────────────────────────────────────────

    def send_email(self, to_email: str, otp: str, admin_id: str) -> tuple[bool, str]:
        cfg = load_smtp()
        if not cfg["user"] or not cfg["password"]:
            return False, ("Email is not configured. Set GESTURE_SMTP_USER / "
                           "GESTURE_SMTP_PASSWORD or create smtp_config.json "
                           "(see information/email_setup_guide.txt).")
        try:
            msg = MIMEMultipart("alternative")
            msg["Subject"] = "OTP for FaceGest "
            msg["From"]    = cfg["user"]
            msg["To"]      = to_email

            html = f"""
            <html><body style="font-family:Arial,sans-serif;background:#0d1117;color:#e6edf3;padding:30px;">
              <div style="max-width:480px;margin:auto;background:#161b22;border-radius:12px;
                          padding:32px;border:1px solid #30363d;">
                <h2 style="color:#58a6ff;margin-top:0;">🎯 Gesture Control</h2>
                <p>Hello <strong>{admin_id}</strong>,</p>
                <p>Your one-time verification code is:</p>
                <div style="font-size:40px;font-weight:bold;letter-spacing:10px;
                            color:#f0883e;background:#0d1117;padding:16px 24px;
                            border-radius:8px;text-align:center;margin:20px 0;">
                  {otp}
                </div>
                <p style="color:#8b949e;">This OTP expires in <strong>{OTP_EXPIRY_SECONDS} seconds</strong>.</p>
                <p style="color:#8b949e;">If you did not request this, ignore this email.</p>
              </div>
            </body></html>
            """
            msg.attach(MIMEText(html, "html"))

            with smtplib.SMTP(cfg["host"], cfg["port"], timeout=SMTP_TIMEOUT_SECS) as server:
                server.ehlo()
                server.starttls(context=ssl.create_default_context())   # verifies the server cert
                server.login(cfg["user"], cfg["password"])
                server.sendmail(cfg["user"], to_email, msg.as_string())

            log.info("OTP e-mail sent to %s", to_email)
            return True, f"OTP sent to {to_email}"

        except smtplib.SMTPAuthenticationError:
            log.error("SMTP authentication failed for %s", cfg["user"])
            return False, "SMTP login failed. Check the e-mail settings (App Password)."
        except Exception as e:
            log.error("E-mail error: %s", e)
            return False, f"Email error: {e}"


# Singleton used across the app
otp_manager = OTPManager()
