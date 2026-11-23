"""Admin service: the three-step sign-in ladder, permissions and every dashboard action."""
import pytest

from gesture_suite import admin_service as adm
from gesture_suite import app_config
from gesture_suite.otp import otp_manager


class Mail:
    """Replaces SMTP: records e-mails; can be told to fail."""

    def __init__(self):
        self.sent, self.fail = [], False

    def __call__(self, to, otp, who):
        if self.fail:
            return False, "SMTP is down"
        self.sent.append((to, otp, who))
        return True, f"OTP sent to {to}"


@pytest.fixture()
def mail(monkeypatch):
    m = Mail()
    monkeypatch.setattr(otp_manager, "send_email", m)
    otp_manager._store.clear()
    return m


@pytest.fixture()
def svc(db, mail):
    return adm.AdminService()


@pytest.fixture()
def boss(db):
    """A real admin (own e-mail, no forced password change) – the normal day-to-day case."""
    db.add_admin("boss", "Boss", "boss@example.org", "tmp-Pass123")
    db.change_admin_password("boss", "BossPass123")
    return "boss", "BossPass123"


def sign_in(svc, mail, creds):
    uid, pw = creds
    assert svc.login(uid, pw).ok
    assert svc.send_otp().ok
    assert svc.verify_otp(mail.sent[-1][1]).ok
    assert svc.signed_in


# ── step 1: password ─────────────────────────────────────────────────────────

def test_wrong_password_is_rejected_and_counted(svc, boss):
    res = svc.login("boss", "nope")
    assert not res.ok and "attempt" in res.message.lower() and not svc.signed_in


def test_empty_fields(svc):
    assert not svc.login("", "x").ok and not svc.login("boss", "  ").ok


def test_account_locks_after_five_wrong_passwords(svc, boss):
    for _ in range(5):
        svc.login("boss", "wrong")
    res = svc.login(*boss)
    assert not res.ok and "try again" in res.message.lower()


# ── step 2: OTP ──────────────────────────────────────────────────────────────

def test_otp_cannot_be_requested_before_the_password(svc, mail):
    assert not svc.send_otp().ok and mail.sent == []
    assert not svc.verify_otp("123456").ok


def test_otp_goes_to_the_admins_email_only(svc, mail, boss):
    svc.login(*boss)
    res = svc.send_otp()
    assert res.ok and mail.sent[-1][0] == "boss@example.org" and "dev_otp" not in res.data


def test_wrong_otp_does_not_sign_in_and_burns_after_five(svc, mail, boss):
    svc.login(*boss); svc.send_otp()
    for _ in range(4):
        assert not svc.verify_otp("000000").ok
    res = svc.verify_otp("000000")
    assert not res.ok and "too many" in res.message.lower()
    assert not svc.signed_in and not svc.verify_otp(mail.sent[-1][1]).ok


def test_resend_has_a_cooldown(svc, mail, boss):
    svc.login(*boss); svc.send_otp()
    again = svc.send_otp(resend=True)
    assert not again.ok and "wait" in again.message.lower() and len(mail.sent) == 1


def test_email_failure_never_reveals_the_otp_for_a_real_admin(svc, mail, boss):
    mail.fail = True
    svc.login(*boss)
    res = svc.send_otp()
    assert not res.ok and "dev_otp" not in res.data and "SMTP is down" in res.message


def test_dev_mode_shows_the_otp_when_email_fails(svc, mail, boss, monkeypatch):
    monkeypatch.setattr(app_config, "DEV_MODE", True)
    mail.fail = True
    svc.login(*boss)
    res = svc.send_otp()
    assert res.ok and res.data["dev_otp"].isdigit()
    assert svc.verify_otp(res.data["dev_otp"]).ok


def test_fresh_install_with_placeholder_email_may_show_the_otp(svc, mail, db):
    """First run: nobody has a real e-mail yet, so the on-screen OTP is the only way in."""
    from pathlib import Path
    temp = [l for l in Path(db.FIRST_RUN_FILE).read_text().splitlines() if "Password" in l][0].split(": ")[1].strip()
    mail.fail = True
    assert svc.login(db.DEFAULT_ADMIN_ID, temp).ok
    res = svc.send_otp()
    assert res.ok and res.data.get("dev_otp")


# ── step 3: forced password change ───────────────────────────────────────────

def test_first_login_forces_a_password_change_before_anything_works(svc, mail, db):
    from pathlib import Path
    temp = [l for l in Path(db.FIRST_RUN_FILE).read_text().splitlines() if "Password" in l][0].split(": ")[1].strip()
    mail.fail = True
    svc.login(db.DEFAULT_ADMIN_ID, temp)
    otp = svc.send_otp().data["dev_otp"]
    res = svc.verify_otp(otp)
    assert res.ok and res.data["must_change"] and svc.needs_password_change and not svc.signed_in
    assert not svc.add_user("A", "a@b.co", "BCA").ok                 # dashboard locked meanwhile
    assert svc.list_users() == []
    assert not svc.force_change("short", "short").ok
    assert not svc.force_change("Gesture2026", "Different2026").ok
    assert svc.force_change("Gesture2026", "Gesture2026").ok
    assert svc.signed_in and not db.needs_password_change(db.DEFAULT_ADMIN_ID)
    assert not Path(db.FIRST_RUN_FILE).exists()


def test_force_change_is_refused_when_not_pending(svc, boss, mail):
    sign_in(svc, mail, boss)
    assert not svc.force_change("Whatever123", "Whatever123").ok


# ── forgot password ──────────────────────────────────────────────────────────

def test_forgot_password_flow(svc, mail, db, boss):
    res = svc.start_reset("boss")
    assert res.ok and mail.sent[-1][0] == "boss@example.org"
    otp = mail.sent[-1][1]
    assert not svc.finish_reset("boss", otp, "weak", "weak").ok
    assert not svc.finish_reset("boss", otp, "NewBoss12345", "Other12345").ok
    assert not svc.finish_reset("boss", "000000", "NewBoss12345", "NewBoss12345").ok
    res = svc.finish_reset("boss", otp, "NewBoss12345", "NewBoss12345")
    assert res.ok
    assert db.verify_admin("boss", "NewBoss12345")[0] and not db.verify_admin("boss", boss[1])[0]
    assert not svc.signed_in                                          # resetting does not sign you in


def test_forgot_password_does_not_reveal_which_admin_ids_exist(svc, mail, boss):
    real = svc.start_reset("boss").message
    fake = svc.start_reset("nobody-here").message
    assert real == fake and len(mail.sent) == 1                       # nothing sent for the fake id


def test_forgot_password_respects_the_resend_cooldown(svc, mail, boss):
    svc.start_reset("boss")
    again = svc.start_reset("boss")
    assert not again.ok and "wait" in again.message.lower()


# ── dashboard permissions ───────────────────────────────────────────────────

def test_nothing_works_when_signed_out(svc):
    for res in (svc.add_user("A", "a@b.co", "BCA"), svc.delete_user("X"), svc.set_user_active("X", True),
                svc.reset_passcode("X"), svc.enroll_face("X"), svc.clear_login_history(),
                svc.clear_gesture_history(), svc.change_password("a", "b", "c"),
                svc.change_email("a@b.co"), svc.add_admin("x", "X", "x@y.co", "Gesture2026")):
        assert not res.ok and "sign in" in res.message.lower()
    assert svc.list_users() == [] and svc.login_history() == [] and svc.gesture_stats() == []


def test_password_stage_alone_is_not_enough(svc, boss):
    svc.login(*boss)
    assert not svc.signed_in and not svc.add_user("A", "a@b.co", "BCA").ok


def test_sign_out_locks_the_dashboard_again(svc, mail, boss):
    sign_in(svc, mail, boss)
    svc.sign_out()
    assert not svc.signed_in and not svc.add_user("A", "a@b.co", "BCA").ok


# ── users ────────────────────────────────────────────────────────────────────

@pytest.fixture()
def admin(svc, mail, boss):
    sign_in(svc, mail, boss)
    return svc


@pytest.mark.parametrize("name,email,course,fragment", [
    ("", "a@b.co", "BCA", "name"),
    ("Asha", "", "BCA", "e-mail"),
    ("Asha", "not-an-email", "BCA", "invalid"),
    ("Asha", "a@b.co", "Basket Weaving", "course"),
    ("Asha", "a@b.co", "", "course"),
])
def test_add_user_validation(admin, name, email, course, fragment):
    res = admin.add_user(name, email, course)
    assert not res.ok and fragment in res.message.lower() and admin.list_users() == []


def test_add_user_returns_credentials_and_cleans_the_name(admin, db):
    res = admin.add_user("  Asha \t  Verma\x00 ", " asha@example.org ", "BCA")
    assert res.ok and res.data["user_id"] == "GES2026001" and len(res.data["passcode"]) == 6
    u = db.get_user("GES2026001")
    assert u["name"] == "Asha Verma" and u["email"] == "asha@example.org"
    assert db.verify_user("GES2026001", res.data["passcode"])[0]


def test_search_filters_users(admin):
    admin.add_user("Asha Verma", "asha@example.org", "BCA")
    admin.add_user("Ravi Kumar", "ravi@example.org", "MCA")
    assert [u["name"] for u in admin.list_users("ravi")] == ["Ravi Kumar"]
    assert [u["name"] for u in admin.list_users("mca")] == ["Ravi Kumar"]
    assert len(admin.list_users("")) == 2 and admin.list_users("zzz") == []


def test_activate_deactivate_delete(admin, db):
    uid = admin.add_user("Asha", "asha@example.org", "BCA").data["user_id"]
    assert admin.set_user_active(uid, False).ok and db.get_user(uid)["active"] == 0
    assert admin.set_user_active(uid, True).ok and db.get_user(uid)["active"] == 1
    assert not admin.set_user_active("GHOST", True).ok
    assert admin.delete_user(uid).ok and db.get_user(uid) is None
    assert not admin.delete_user(uid).ok


def test_an_admin_account_cannot_be_deleted_as_a_user(admin, db):
    res = admin.delete_user("boss")
    assert not res.ok and db.get_user("boss") is not None


def test_reset_passcode_changes_it_and_emails_the_user(admin, db, mail):
    uid = admin.add_user("Asha", "asha@example.org", "BCA").data["user_id"]
    old = db.get_user(uid)["passcode_hash"]
    res = admin.reset_passcode(uid)
    assert res.ok and res.data["emailed"] and len(res.data["passcode"]) == 6
    assert db.get_user(uid)["passcode_hash"] != old
    import time
    for _ in range(50):                                   # the e-mail goes out on a worker thread
        if any("new passcode" in m[1] for m in mail.sent):
            break
        time.sleep(0.02)
    assert any(m[0] == "asha@example.org" and res.data["passcode"] in m[1] for m in mail.sent)
    assert not admin.reset_passcode("boss").ok            # only regular users


def test_enroll_face_uses_the_camera_module(admin, monkeypatch):
    from gesture_suite import face_auth
    uid = admin.add_user("Asha", "asha@example.org", "BCA").data["user_id"]
    calls = []
    monkeypatch.setattr(face_auth, "enroll_face", lambda u, n: (calls.append((u, n)), (True, ""))[1])
    assert admin.enroll_face(uid).ok and calls == [(uid, "Asha")]
    monkeypatch.setattr(face_auth, "enroll_face", lambda u, n: (False, "Too few face samples"))
    res = admin.enroll_face(uid)
    assert not res.ok and "few" in res.message.lower()
    assert not admin.enroll_face("GHOST").ok


# ── history / usage ──────────────────────────────────────────────────────────

def test_history_filter_and_clear(admin, db):
    db.log_login("A1", "SUCCESS"); db.log_login("A1", "FAIL"); db.log_login("B2", "SUCCESS")
    assert {h["user_id"] for h in admin.login_history("A1")} == {"A1"}
    assert admin.clear_login_history("A1").data["deleted"] == 2
    assert {h["user_id"] for h in admin.login_history()} >= {"B2"} and not admin.login_history("A1")


def test_gesture_usage_stats_and_clear(admin, db):
    uid = admin.add_user("Asha", "asha@example.org", "BCA").data["user_id"]
    rid = db.log_gesture_start(uid); db.log_gesture_stop(rid, "2026-01-01T10:00:00")
    assert admin.gesture_stats()[0]["user_id"] == uid and len(admin.gesture_sessions(uid)) == 1
    assert admin.clear_gesture_history(uid).data["deleted"] == 1 and admin.gesture_stats() == []


# ── admin settings ───────────────────────────────────────────────────────────

def test_change_password_needs_the_current_one_and_a_strong_new_one(admin, db):
    assert not admin.change_password("", "NewPass12345", "NewPass12345").ok
    assert not admin.change_password("wrong", "NewPass12345", "NewPass12345").ok
    assert not admin.change_password("BossPass123", "weak", "weak").ok
    assert not admin.change_password("BossPass123", "NewPass12345", "Mismatch12345").ok
    assert admin.change_password("BossPass123", "NewPass12345", "NewPass12345").ok
    assert db.verify_admin("boss", "NewPass12345")[0]


def test_change_email(admin, db):
    assert not admin.change_email("").ok and not admin.change_email("nope").ok
    assert admin.change_email("new@example.org").ok
    assert db.get_user("boss")["email"] == "new@example.org" and admin.admin["email"] == "new@example.org"


def test_add_admin_rules(admin, db):
    assert not admin.add_admin("", "N", "n@x.org", "Gesture2026").ok
    assert not admin.add_admin("n1", "N", "bad", "Gesture2026").ok
    assert not admin.add_admin("n1", "N", "n@x.org", "weak").ok
    assert admin.add_admin("n1", "Nina", "n@x.org", "Gesture2026").ok
    assert db.needs_password_change("n1")                         # must change at first login
    dup = admin.add_admin("n1", "Nina", "n@x.org", "Gesture2026")
    assert not dup.ok and "already exists" in dup.message
