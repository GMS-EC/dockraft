import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.core.database import db
from app.core.instance_registry import instance_registry
from app.core.mfa import generate_totp_secret, totp_at, verify_totp_code
from app.main import app


@pytest.fixture()
def mfa_env(tmp_path: Path):
    orig_db = db.db_path
    orig_multi_user = settings.multi_user
    orig_instances_dir = settings.instances_dir
    orig_data_dir = settings._default_data_dir
    orig_backups_dir = settings._default_backups_dir
    orig_pwd = settings.admin_password
    orig_user = settings.admin_user

    data_dir = tmp_path / "default_data"
    backups_dir = tmp_path / "default_backups"
    instances_dir = tmp_path / "instances"
    data_dir.mkdir(parents=True, exist_ok=True)
    backups_dir.mkdir(parents=True, exist_ok=True)
    instances_dir.mkdir(parents=True, exist_ok=True)

    db.rebind(tmp_path / "dockraft.db")
    settings.multi_user = True
    settings.instances_dir = instances_dir
    settings._default_data_dir = data_dir
    settings._default_backups_dir = backups_dir
    settings.admin_user = "admin"
    settings.admin_password = "AdminSecretPassword123!"
    db.bootstrap_and_migrate(settings)
    instance_registry.ensure_all_loaded()

    yield tmp_path

    for iid in list(instance_registry.list_loaded_ids()):
        if iid != "default":
            instance_registry.remove(iid)
    settings.multi_user = orig_multi_user
    settings.instances_dir = orig_instances_dir
    settings._default_data_dir = orig_data_dir
    settings._default_backups_dir = orig_backups_dir
    settings.admin_password = orig_pwd
    settings.admin_user = orig_user
    db.rebind(orig_db)


def test_totp_rfc6238_generation_and_replay_protection():
    secret = generate_totp_secret()
    now = 1_700_000_000.0
    code_now = totp_at(secret, timestamp=now)
    code_prev = totp_at(secret, timestamp=now - 30.0)

    ok, step = verify_totp_code(secret, code_now, last_step=0, window=1, now=now)
    assert ok is True
    assert step == int(now // 30)

    # Replaying same or older step must be rejected
    ok_replay, _ = verify_totp_code(secret, code_now, last_step=step, window=1, now=now)
    assert ok_replay is False
    ok_older, _ = verify_totp_code(secret, code_prev, last_step=step, window=1, now=now)
    assert ok_older is False

    # Wrong code rejected
    ok_bad, _ = verify_totp_code(secret, "000000" if code_now != "000000" else "111111", last_step=0, window=1, now=now)
    assert ok_bad is False


def test_2fa_setup_login_backup_codes_and_disable_flow(mfa_env):
    with TestClient(app) as c:
        assert c.post("/api/auth/login", json={"username": "admin", "password": "AdminSecretPassword123!"}).status_code == 200
        u = c.post("/api/admin/users", json={"username": "mfauser", "password": "Password123!", "role": "client"}).json()["user"]
        uid = u["id"]

    # Client logs in and sets up 2FA
    with TestClient(app) as c_usr:
        assert c_usr.post("/api/auth/login", json={"username": "mfauser", "password": "Password123!"}).status_code == 200
        setup_res = c_usr.post("/api/auth/2fa/setup")
        assert setup_res.status_code == 200
        setup_data = setup_res.json()
        secret = setup_data["secret"]
        assert setup_data["otpauth_uri"].startswith("otpauth://totp/")
        assert setup_data["qr_data_uri"].startswith("data:image/svg+xml;base64,")

        code = totp_at(secret)
        conf_res = c_usr.post("/api/auth/2fa/confirm", json={"code": code})
        assert conf_res.status_code == 200
        backup_codes = conf_res.json()["backup_codes"]
        assert len(backup_codes) == 8

    # Fresh client: password login returns mfa_required without setting auth cookie
    with TestClient(app) as c_fresh:
        r_login = c_fresh.post("/api/auth/login", json={"username": "mfauser", "password": "Password123!"})
        assert r_login.status_code == 200
        body = r_login.json()
        assert body["status"] == "mfa_required"
        mfa_token = body["mfa_token"]
        assert c_fresh.get("/api/auth/status").status_code == 401

        # Complete step 2 with valid TOTP (use future step if current step was just used, or step+1 via next window)
        next_code = totp_at(secret, timestamp=time.time() + 30.0)
        r_2fa = c_fresh.post("/api/auth/login/2fa", json={"mfa_token": mfa_token, "code": next_code})
        assert r_2fa.status_code == 200
        assert r_2fa.json()["status"] == "success"
        assert c_fresh.get("/api/auth/status").status_code == 200

        # Replaying same code is rejected
        r_replay = c_fresh.post("/api/auth/login/2fa", json={"mfa_token": mfa_token, "code": next_code})
        assert r_replay.status_code == 401

    # Login with one-time backup code succeeds once and fails on reuse
    with TestClient(app) as c_bak:
        mfa_tok2 = c_bak.post("/api/auth/login", json={"username": "mfauser", "password": "Password123!"}).json()["mfa_token"]
        one_code = backup_codes[0]
        assert c_bak.post("/api/auth/login/2fa", json={"mfa_token": mfa_tok2, "code": one_code}).status_code == 200
        assert c_bak.post("/api/auth/login/2fa", json={"mfa_token": mfa_tok2, "code": one_code}).status_code == 401

        # Disable 2FA with password
        assert c_bak.post("/api/auth/2fa/disable", json={"password": "Password123!"}).status_code == 200
        assert c_bak.get("/api/auth/2fa/status").json()["totp_enabled"] is False

    # Normal login works directly again
    with TestClient(app) as c_norm:
        r_ok = c_norm.post("/api/auth/login", json={"username": "mfauser", "password": "Password123!"})
        assert r_ok.status_code == 200
        assert r_ok.json()["status"] == "success"
        assert uid > 0


def test_passkeys_registration_login_and_admin_reset_mfa(mfa_env, monkeypatch):
    import webauthn

    with TestClient(app) as admin_c:
        assert admin_c.post("/api/auth/login", json={"username": "admin", "password": "AdminSecretPassword123!"}).status_code == 200
        uid = admin_c.post("/api/admin/users", json={"username": "pkuser", "password": "Password123!", "role": "client"}).json()["user"]["id"]

    monkeypatch.setattr(
        webauthn,
        "verify_registration_response",
        lambda **kw: SimpleNamespace(
            credential_id=b"cred-1234",
            credential_public_key=b"pubkey-5678",
            sign_count=1,
        ),
    )
    monkeypatch.setattr(
        webauthn,
        "verify_authentication_response",
        lambda **kw: SimpleNamespace(new_sign_count=2),
    )

    with TestClient(app) as usr_c:
        assert usr_c.post("/api/auth/login", json={"username": "pkuser", "password": "Password123!"}).status_code == 200
        opt_r = usr_c.post("/api/auth/passkeys/register/options")
        assert opt_r.status_code == 200
        cid = opt_r.json()["challenge_id"]

        ver_r = usr_c.post(
            "/api/auth/passkeys/register/verify",
            json={
                "challenge_id": cid,
                "name": "Laptop Hello",
                "credential": {"id": "Y3JlZC0xMjM0", "response": {"transports": ["internal"]}},
            },
        )
        assert ver_r.status_code == 200
        pk_id = ver_r.json()["passkey"]["id"]
        pk_list = usr_c.get("/api/auth/passkeys").json()["passkeys"]
        assert len(pk_list) == 1
        assert "public_key_b64" not in pk_list[0]

    # Passwordless Passkey login
    with TestClient(app) as anon_c:
        l_opt = anon_c.post("/api/auth/passkeys/login/options", json={"username": "pkuser"})
        assert l_opt.status_code == 200
        l_cid = l_opt.json()["challenge_id"]

        l_ver = anon_c.post(
            "/api/auth/passkeys/login/verify",
            json={"challenge_id": l_cid, "credential": {"id": "Y3JlZC0xMjM0"}},
        )
        assert l_ver.status_code == 200
        assert l_ver.json()["user"]["username"] == "pkuser"
        assert anon_c.get("/api/auth/status").status_code == 200
        assert db.list_user_passkeys(uid)[0]["sign_count"] == 2

    # Admin users list must not leak MFA secrets & reset-mfa clears passkeys and TOTP
    with TestClient(app) as admin_c:
        assert admin_c.post("/api/auth/login", json={"username": "admin", "password": "AdminSecretPassword123!"}).status_code == 200
        users_resp = admin_c.get("/api/admin/users").json()["users"]
        pk_row = next(u for u in users_resp if u["id"] == uid)
        assert "totp_secret_enc" not in pk_row
        assert "totp_backup_codes_json" not in pk_row
        assert pk_row["totp_enabled"] is False

        r_rst = admin_c.post(f"/api/admin/users/{uid}/reset-mfa")
        assert r_rst.status_code == 200
        assert db.list_user_passkeys(uid) == []
        assert pk_id > 0


def test_resolve_webauthn_rp_ignores_spoofed_origin():
    from starlette.requests import Request
    from app.core.mfa import resolve_webauthn_rp

    scope = {
        "type": "http",
        "method": "POST",
        "scheme": "https",
        "path": "/api/auth/passkeys/login/options",
        "headers": [
            (b"host", b"panel.example.com"),
            (b"x-forwarded-proto", b"https"),
            (b"origin", b"https://evil.example"),
        ],
    }
    rp_id, expected_origin = resolve_webauthn_rp(Request(scope))
    assert rp_id == "panel.example.com"
    assert expected_origin == "https://panel.example.com"


def test_mfa_security_emails_preview_and_single_user_passkey_guard(mfa_env, monkeypatch):
    from app.core import mailer
    from app.routers import auth as auth_router

    sent = []

    async def fake_send_security_mfa_email(smtp_cfg, to_addr, username, event_kind, **kwargs):
        sent.append({"to": to_addr, "username": username, "event_kind": event_kind, **kwargs})

    monkeypatch.setattr(mailer, "send_security_mfa_email", fake_send_security_mfa_email)
    db.save_smtp_config({
        "enabled": True,
        "host": "smtp.example.test",
        "port": 587,
        "from_addr": "admin-alerts@example.test",
        "use_tls": True,
    })

    with TestClient(app) as client:
        # Login page has GitHub-style divider and webauthn autocomplete
        r_login_page = client.get("/login")
        assert r_login_page.status_code == 200
        assert 'data-i18n="login_or_divider"' in r_login_page.text
        assert 'autocomplete="username webauthn"' in r_login_page.text

        assert client.post("/api/auth/login", json={"username": "admin", "password": "AdminSecretPassword123!"}).status_code == 200

        # SMTP preview for security_mfa template works
        r_prev = client.get("/api/admin/smtp/preview?template=security_mfa")
        assert r_prev.status_code == 200
        assert "2FA" in r_prev.json()["html"]

        # Enable 2FA -> sends security email to admin SMTP fallback address
        r_setup = client.post("/api/auth/2fa/setup")
        assert r_setup.status_code == 200
        code = totp_at(r_setup.json()["secret"])
        assert client.post("/api/auth/2fa/confirm", json={"code": code}).status_code == 200
        assert any(e["event_kind"] == "totp_enabled" and e["to"] == "admin-alerts@example.test" for e in sent)

        # Disable 2FA -> sends security email
        assert client.post("/api/auth/2fa/disable", json={"password": "AdminSecretPassword123!"}).status_code == 200
        assert any(e["event_kind"] == "totp_disabled" and e["to"] == "admin-alerts@example.test" for e in sent)

        # Register & delete Passkey -> sends security emails
        monkeypatch.setattr(
            auth_router,
            "verify_passkey_registration",
            lambda cid, uid, cred: ("cred-email-1", "cHVia2V5", 0, ["internal"]),
        )
        r_reg = client.post("/api/auth/passkeys/register/verify", json={"challenge_id": "challenge-123456", "credential": {}, "name": "Laptop"})
        assert r_reg.status_code == 200
        pk_id = r_reg.json()["passkey"]["id"]
        assert any(e["event_kind"] == "passkey_added" and "Laptop" in e["detail_label"] for e in sent)

        # Duplicate credential_id returns clean 400 (not 500)
        r_dup = client.post("/api/auth/passkeys/register/verify", json={"challenge_id": "challenge-234567", "credential": {}, "name": "Laptop 2"})
        assert r_dup.status_code == 400

        assert client.delete(f"/api/auth/passkeys/{pk_id}").status_code == 200
        assert any(e["event_kind"] == "passkey_deleted" and "Laptop" in e["detail_label"] for e in sent)

        # Non-admin passkey login is blocked when MULTI_USER=false
        cli_user = db.create_user("pkclient", "ClientPass123!", role="client", email="cli@example.test")
        db.add_user_passkey(int(cli_user["id"]), "cred-client-blocked", "cHVia2V5", 0, "Phone", ["hybrid"])
        monkeypatch.setattr(auth_router, "verify_passkey_login", lambda cid, cred, pk: 1)

        orig_mu = settings.multi_user
        try:
            settings.multi_user = False
            r_blk = client.post(
                "/api/auth/passkeys/login/verify",
                json={"challenge_id": "challenge-blocked1", "credential": {"id": "cred-client-blocked"}},
            )
            assert r_blk.status_code == 401
        finally:
            settings.multi_user = orig_mu


def test_self_service_password_reset_with_email_code_and_html_templates(mfa_env, monkeypatch):
    from app.core import mailer

    sent_codes = []
    sent_alerts = []

    async def fake_send_code(smtp_cfg, to_addr, username, code, **kwargs):
        sent_codes.append({"to": to_addr, "username": username, "code": code})

    async def fake_send_alert(smtp_cfg, to_addr, username, event_kind, **kwargs):
        sent_alerts.append({"to": to_addr, "username": username, "event_kind": event_kind})

    monkeypatch.setattr(mailer, "send_password_reset_code_email", fake_send_code)
    monkeypatch.setattr(mailer, "send_security_mfa_email", fake_send_alert)

    db.save_smtp_config({
        "enabled": True,
        "host": "smtp.example.test",
        "port": 587,
        "from_addr": "noreply@example.test",
        "use_tls": True,
    })
    db.create_user("resetuser", "OldPassword123!", role="client", email="resetuser@example.test", full_name="Reset User")

    with TestClient(app) as client:
        # Login page exposes forgot-password flow when multi_user + SMTP enabled
        r_login_html = client.get("/login")
        assert r_login_html.status_code == 200
        assert 'id="btn-forgot-password"' in r_login_html.text
        assert 'id="login-reset-step"' in r_login_html.text

        # Preview dedicated HTML templates
        assert client.post("/api/auth/login", json={"username": "admin", "password": "AdminSecretPassword123!"}).status_code == 200
        r_prev_sec = client.get("/api/admin/smtp/preview?template=security_mfa")
        assert r_prev_sec.status_code == 200
        assert "No reconoces esta actividad" in r_prev_sec.json()["html"]
        r_prev_code = client.get("/api/admin/smtp/preview?template=password_reset_code")
        assert r_prev_code.status_code == 200
        assert "482916" in r_prev_code.json()["html"]
        client.get("/logout")

        # Unknown email returns generic 200 without sending code (no enumeration)
        r_unknown = client.post("/api/auth/forgot-password", json={"email": "nobody@example.test"})
        assert r_unknown.status_code == 200
        assert len(sent_codes) == 0

        # Registered client email receives 6-digit code
        r_req = client.post("/api/auth/forgot-password", json={"email": "resetuser@example.test"})
        assert r_req.status_code == 200
        assert len(sent_codes) == 1
        code = sent_codes[0]["code"]
        assert len(code) == 6 and code.isdigit()

        # Wrong code fails cleanly
        r_bad = client.post(
            "/api/auth/reset-password",
            json={"email": "resetuser@example.test", "code": "000000" if code != "000000" else "999999", "new_password": "NewPassword456!"},
        )
        assert r_bad.status_code == 400

        # Valid code resets password and sends confirmation security alert
        r_ok = client.post(
            "/api/auth/reset-password",
            json={"email": "resetuser@example.test", "code": code, "new_password": "NewPassword456!"},
        )
        assert r_ok.status_code == 200
        assert any(a["event_kind"] == "password_changed" and a["to"] == "resetuser@example.test" for a in sent_alerts)

        # Single-use: reusing the same code fails
        r_reuse = client.post(
            "/api/auth/reset-password",
            json={"email": "resetuser@example.test", "code": code, "new_password": "AnotherPassword789!"},
        )
        assert r_reuse.status_code == 400

        # Old password rejected, new password accepted
        assert client.post("/api/auth/login", json={"username": "resetuser", "password": "OldPassword123!"}).status_code == 401
        assert client.post("/api/auth/login", json={"username": "resetuser", "password": "NewPassword456!"}).status_code == 200


def test_self_profile_edit_and_forgot_password_multi_user_gate(mfa_env):
    cli = db.create_user("profclient", "ClientPass123!", role="client", email="old@example.test")

    with TestClient(app) as client:
        # 1. Client edits own profile (full_name, email, phone) — username stays immutable
        assert client.post("/api/auth/login", json={"username": "profclient", "password": "ClientPass123!"}).status_code == 200
        assert client.put("/api/auth/me", json={"full_name": "Juan", "email": "not-an-email", "phone": ""}).status_code == 400
        r_upd = client.put(
            "/api/auth/me",
            json={"full_name": "Juan Pérez", "email": "juan@example.test", "phone": "+593999111222"},
        )
        assert r_upd.status_code == 200
        u = r_upd.json()["user"]
        assert u["username"] == "profclient"
        assert u["full_name"] == "Juan Pérez"
        assert u["email"] == "juan@example.test"
        assert u["phone"] == "+593999111222"
        client.get("/logout")

        # 2. MULTI_USER=false: admin can still edit own profile, while forgot-password is hidden & gated (403)
        orig_mu = settings.multi_user
        try:
            settings.multi_user = False
            r_login_single = client.get("/login")
            assert r_login_single.status_code == 200
            assert 'id="btn-forgot-password"' not in r_login_single.text
            assert client.post("/api/auth/forgot-password", json={"email": "juan@example.test"}).status_code == 403
            assert client.post(
                "/api/auth/reset-password",
                json={"email": "juan@example.test", "code": "123456", "new_password": "NewPassword123!"},
            ).status_code == 403

            assert client.post("/api/auth/login", json={"username": "admin", "password": "AdminSecretPassword123!"}).status_code == 200
            r_adm = client.put(
                "/api/auth/me",
                json={"full_name": "Admin Principal", "email": "admin@example.test", "phone": "Discord: @admin"},
            )
            assert r_adm.status_code == 200
            me = client.get("/api/auth/me").json()
            assert me["username"] == "admin"
            assert me["full_name"] == "Admin Principal"
            assert me["email"] == "admin@example.test"
            assert me["phone"] == "Discord: @admin"
        finally:
            settings.multi_user = orig_mu


def test_user_sessions_history_and_individual_revocation(mfa_env):
    with TestClient(app) as client_a, TestClient(app) as client_b:
        assert client_a.post(
            "/api/auth/login",
            json={"username": "admin", "password": "AdminSecretPassword123!"},
            headers={"user-agent": "Mozilla/5.0 (X11; Linux x86_64) Chrome/130.0"},
        ).status_code == 200
        assert client_b.post(
            "/api/auth/login",
            json={"username": "admin", "password": "AdminSecretPassword123!"},
            headers={"user-agent": "Mozilla/5.0 (Windows NT 10.0) Firefox/131.0"},
        ).status_code == 200

        r_list = client_a.get("/api/auth/sessions")
        assert r_list.status_code == 200
        sessions = r_list.json()["sessions"]
        assert len(sessions) >= 2
        cur_s = next(s for s in sessions if s["is_current"])
        other_s = next(s for s in sessions if not s["is_current"] and not s["revoked"])
        assert "Chrome" in cur_s["device"]
        assert "Firefox" in other_s["device"]

        # Revoke client_b's session individually from client_a
        r_rev = client_a.delete(f"/api/auth/sessions/{other_s['id']}")
        assert r_rev.status_code == 200
        assert r_rev.json()["was_current"] is False

        # client_b is immediately rejected (401), while client_a stays authenticated (200)
        assert client_b.get("/api/auth/me").status_code == 401
        assert client_a.get("/api/auth/me").status_code == 200
