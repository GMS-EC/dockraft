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
