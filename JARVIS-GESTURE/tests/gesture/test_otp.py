import re

from gesture_suite import otp as otp_module
from gesture_suite.otp import OTPManager


def test_otp_is_six_digits_and_verifies_once():
    m = OTPManager()
    code = m.generate("u")
    assert re.fullmatch(r"[1-9]\d{5}", code)
    assert m.verify("u", code) == (True, "OK")
    ok, msg = m.verify("u", code)               # single use
    assert not ok and "no otp" in msg.lower()


def test_wrong_otp_counts_attempts_then_burns_otp():
    m = OTPManager()
    code = m.generate("u")
    bad = "000000" if code != "000000" else "111111"
    for i in range(otp_module.MAX_VERIFY_ATTEMPTS - 1):
        ok, msg = m.verify("u", bad)
        assert not ok and "wrong" in msg.lower()
    ok, msg = m.verify("u", bad)
    assert not ok and "too many" in msg.lower()
    # the real code no longer works either
    assert not m.verify("u", code)[0]


def test_otp_expires(monkeypatch):
    m = OTPManager()
    code = m.generate("u")
    real = otp_module.time.time()
    monkeypatch.setattr(otp_module.time, "time",
                        lambda: real + otp_module.OTP_EXPIRY_SECONDS + 1)
    ok, msg = m.verify("u", code)
    assert not ok and "expired" in msg.lower()


def test_resend_cooldown(monkeypatch):
    m = OTPManager()
    assert m.cooldown_remaining("u") == 0
    m.generate("u")
    assert 0 < m.cooldown_remaining("u") <= otp_module.RESEND_COOLDOWN_SECS
    real = otp_module.time.time()
    monkeypatch.setattr(otp_module.time, "time",
                        lambda: real + otp_module.RESEND_COOLDOWN_SECS + 1)
    assert m.cooldown_remaining("u") == 0


def test_otps_are_per_user():
    m = OTPManager()
    a, b = m.generate("a"), m.generate("b")
    assert m.verify("a", a)[0]
    assert m.verify("b", b)[0]


def test_email_refuses_when_not_configured(monkeypatch):
    monkeypatch.setattr(otp_module, "load_smtp",
                        lambda: {"host": "h", "port": 587, "user": "", "password": ""})
    ok, msg = OTPManager().send_email("x@y.z", "123456", "admin")
    assert not ok and "not configured" in msg.lower()


def test_source_contains_no_smtp_credentials():
    from pathlib import Path
    src = Path(otp_module.__file__).read_text(encoding="utf-8")
    assert "@gmail.com" not in src
    assert "SMTP_PASSWORD =" not in src
