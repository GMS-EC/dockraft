import asyncio
import hashlib
import hmac
import re
import secrets
import sqlite3
import threading
import time
from typing import Any, Dict, Optional
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field

from app.config import settings
from app.core import mailer
from app.core.database import db
from app.core.mfa import (
    build_otpauth_uri,
    build_qr_svg_data_uri,
    create_mfa_challenge_token,
    create_passkey_login_options,
    create_passkey_registration_options,
    generate_backup_codes,
    generate_totp_secret,
    pop_pending_totp,
    store_pending_totp,
    verify_and_consume_backup_code,
    verify_mfa_challenge_token,
    verify_passkey_login,
    verify_passkey_registration,
    verify_totp_code,
)
from app.core.security import (
    authenticate_user,
    create_session_token,
    get_current_user_info,
    login_limiter,
    get_session_max_age,
    get_configured_session_timeout_minutes,
    revoke_token,
    mark_token_refreshed,
    clear_token_refresh_chain,
    get_all_tokens_from_request,
    get_client_ip,
    verify_password,
)
from app.core.instance_context import get_current_instance_id
from app.core.activity_manager import activity_manager

router = APIRouter(tags=["auth"])


class LoginRequest(BaseModel):
    username: Optional[str] = "admin"
    password: str
    totp_code: Optional[str] = None


class Login2FARequest(BaseModel):
    mfa_token: str = Field(min_length=10, max_length=1024)
    code: str = Field(min_length=4, max_length=32)


class Confirm2FARequest(BaseModel):
    code: str = Field(min_length=6, max_length=12)


class Disable2FARequest(BaseModel):
    password: Optional[str] = None
    code: Optional[str] = None


class PasskeyRegisterVerifyRequest(BaseModel):
    challenge_id: str = Field(min_length=8, max_length=256)
    credential: Dict[str, Any]
    name: Optional[str] = Field(default="Passkey", max_length=64)


class PasskeyLoginOptionsRequest(BaseModel):
    username: Optional[str] = None


class PasskeyLoginVerifyRequest(BaseModel):
    challenge_id: str = Field(min_length=8, max_length=256)
    credential: Dict[str, Any]


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=6, max_length=128)


class UpdateProfileRequest(BaseModel):
    full_name: str = Field(default="", max_length=120)
    email: str = Field(default="", max_length=160)
    phone: str = Field(default="", max_length=64)


_PROFILE_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class ForgotPasswordRequest(BaseModel):
    email: str = Field(min_length=3, max_length=160)


class ResetPasswordWithCodeRequest(BaseModel):
    email: str = Field(min_length=3, max_length=160)
    code: str = Field(min_length=4, max_length=16)
    new_password: str = Field(min_length=6, max_length=128)


_PWD_RESET_LOCK = threading.RLock()
_PWD_RESET_CODES: Dict[str, Dict[str, Any]] = {}
_PWD_RESET_TTL_SEC = 900.0  # 15 minutes
_PWD_RESET_MAX_ENTRIES = 500


def _hash_reset_code(email_norm: str, code: str) -> str:
    clean = "".join(ch for ch in str(code or "") if ch.isdigit())
    key = str(getattr(settings, "secret_key", "") or "dockraft-reset").encode("utf-8")
    return hmac.new(key, f"{email_norm}:{clean}".encode("utf-8"), hashlib.sha256).hexdigest()


def _prune_reset_codes(now: float) -> None:
    expired = [k for k, v in _PWD_RESET_CODES.items() if float(v.get("exp", 0)) < now]
    for k in expired:
        _PWD_RESET_CODES.pop(k, None)
    while len(_PWD_RESET_CODES) > _PWD_RESET_MAX_ENTRIES:
        oldest = next(iter(_PWD_RESET_CODES))
        _PWD_RESET_CODES.pop(oldest, None)


def _is_env_root_admin(user: dict) -> bool:
    return (
        user.get("role") == "admin"
        and str(user.get("username", "")).strip().lower() == str(getattr(settings, "admin_user", "admin")).strip().lower()
        and bool(settings.admin_password)
    )


def _schedule_mfa_security_email(
    user: dict,
    event_kind: str,
    *,
    detail_label: str = "",
    client_ip: str = "",
) -> None:
    """Schedules a best-effort security alert email when 2FA or Passkeys change."""
    try:
        smtp_cfg = db.get_smtp_config()
    except Exception:
        return
    if not smtp_cfg.get("enabled") or not str(smtp_cfg.get("host") or "").strip():
        return

    db_user = None
    uid = user.get("id")
    if uid is not None:
        try:
            db_user = db.get_user_by_id(int(uid))
        except Exception:
            db_user = None
    src = db_user or user
    to_addr = str(src.get("email") or "").strip()
    if (not to_addr or "@" not in to_addr) and src.get("role") == "admin":
        fallback = str(smtp_cfg.get("from_addr") or smtp_cfg.get("username") or "").strip()
        if "@" in fallback:
            to_addr = fallback
    if not to_addr or "@" not in to_addr:
        return

    username = str(src.get("username") or "admin")
    full_name = str(src.get("full_name") or "")

    async def _send() -> None:
        try:
            await mailer.send_security_mfa_email(
                smtp_cfg,
                to_addr,
                username,
                event_kind,
                full_name=full_name,
                detail_label=detail_label,
                client_ip=client_ip,
            )
        except Exception:
            pass

    try:
        asyncio.get_running_loop().create_task(_send())
    except RuntimeError:
        pass


def set_session_cookies(response: Response, token: str, max_age: int) -> None:
    """Sets both current and legacy session cookies with consistent security flags."""
    _secure = settings.https_enabled
    for cookie_name in ("dockraft_token", "litemc_token"):
        response.set_cookie(
            key=cookie_name,
            value=token,
            httponly=True,
            secure=_secure,
            max_age=max_age,
            samesite="lax",
        )


def clear_session_cookies(response: Response) -> None:
    """Deletes all session cookies with consistent security flags."""
    _secure = settings.https_enabled
    for cookie_name in ("dockraft_token", "dockraft_session", "litemc_token"):
        response.delete_cookie(
            key=cookie_name,
            httponly=True,
            secure=_secure,
            samesite="lax",
        )


@router.get("/api/auth/status")
async def auth_status(user: dict = Depends(get_current_user_info)):
    return {
        "auth_required": bool(settings.admin_password),
        "authenticated": True,
        "admin_user": getattr(settings, "admin_user", "admin"),
        "user": {
            "id": user.get("id"),
            "username": user.get("username"),
            "role": user.get("role", "admin"),
        },
        "multi_instance": True,
        "multi_user": settings.multi_user,
        "active_instance": get_current_instance_id(),
        "session_timeout_minutes": get_configured_session_timeout_minutes(),
    }


@router.get("/api/auth/me")
async def auth_me(user: dict = Depends(get_current_user_info)):
    """Returns the authenticated user's profile and billing metadata."""
    db_user = None
    if user.get("id") is not None:
        try:
            db_user = db.get_user_by_id(int(user["id"]))
        except Exception:
            db_user = None
    src = db_user or user
    servers_billing = []
    if src.get("id") is not None:
        try:
            for inst in db.list_instances(owner_id=int(src["id"])):
                servers_billing.append(
                    {
                        "id": inst["id"],
                        "name": inst["name"],
                        "plan_id": inst.get("plan_id", "") or "",
                        "plan_name": inst.get("plan_name", "") or "",
                        "billing_type": inst.get("billing_type", "recurring") or "recurring",
                        "billing_cycle": inst.get("billing_cycle", "monthly") or "monthly",
                        "billing_amount": float(inst.get("billing_amount") or 0.0),
                        "billing_currency": inst.get("billing_currency", "USD") or "USD",
                        "next_billing_date": inst.get("next_billing_date", "") or "",
                        "billing_status": inst.get("billing_status", "active") or "active",
                    }
                )
        except Exception:
            servers_billing = []
    mfa_info = {"totp_enabled": False, "passkeys_count": 0}
    if src.get("id") is not None:
        try:
            st = db.get_user_mfa_state(int(src["id"]))
            mfa_info = {
                "totp_enabled": bool(st.get("totp_enabled")),
                "passkeys_count": int(st.get("passkeys_count", 0)),
            }
        except Exception:
            pass
    return {
        "id": src.get("id"),
        "username": src.get("username"),
        "role": src.get("role", "admin"),
        "full_name": src.get("full_name", "") or "",
        "email": src.get("email", "") or "",
        "phone": src.get("phone", "") or "",
        "billing_cycle": src.get("billing_cycle", "none") or "none",
        "billing_amount": float(src.get("billing_amount") or 0.0),
        "billing_currency": src.get("billing_currency", "USD") or "USD",
        "next_billing_date": src.get("next_billing_date", "") or "",
        "billing_status": src.get("billing_status", "active") or "active",
        "servers_billing": servers_billing,
        "created_at": src.get("created_at", "") or "",
        "can_change_password": not _is_env_root_admin(user),
        "totp_enabled": mfa_info["totp_enabled"],
        "passkeys_count": mfa_info["passkeys_count"],
    }


@router.put("/api/auth/me")
async def auth_update_me(
    req: UpdateProfileRequest,
    user: dict = Depends(get_current_user_info),
):
    """Allows the authenticated user (admin or client) to edit their own profile (except username)."""
    uid = user.get("id")
    if uid is None:
        raise HTTPException(status_code=400, detail="Usuario no soportado para edición de perfil.")
    full_name = (req.full_name or "").strip()
    email = (req.email or "").strip()
    phone = (req.phone or "").strip()
    if email and not _PROFILE_EMAIL_RE.match(email):
        raise HTTPException(status_code=400, detail="El correo electrónico no tiene un formato válido.")

    db_user = db.get_user_by_id(int(uid))
    if not db_user and user.get("role") == "admin":
        db_user = db.ensure_admin_user(getattr(settings, "admin_user", "admin"), settings.admin_password)
        uid = db_user["id"]
    if not db_user:
        raise HTTPException(status_code=404, detail="Usuario no encontrado.")

    updated = db.update_user(
        int(uid),
        full_name=full_name,
        email=email,
        phone=phone,
    )
    if not updated:
        raise HTTPException(status_code=500, detail="No se pudo actualizar el perfil.")
    return {
        "status": "updated",
        "user": {
            "id": updated.get("id"),
            "username": updated.get("username"),
            "role": updated.get("role", "admin"),
            "full_name": updated.get("full_name", "") or "",
            "email": updated.get("email", "") or "",
            "phone": updated.get("phone", "") or "",
        },
    }


@router.post("/api/auth/change-password")
async def auth_change_password(
    req: ChangePasswordRequest,
    request: Request,
    response: Response,
    user: dict = Depends(get_current_user_info),
):
    """Allows a SQLite-backed user (client or secondary admin) to change their own password."""
    if _is_env_root_admin(user):
        raise HTTPException(
            status_code=400,
            detail="La contraseña del administrador principal se gestiona mediante ADMIN_PASSWORD en .env / docker-compose.yml.",
        )

    uid = user.get("id")
    db_user = db.get_user_by_id(int(uid)) if uid is not None else None
    if not db_user:
        raise HTTPException(status_code=404, detail="Usuario no encontrado.")

    if not verify_password(req.current_password, str(db_user.get("password_hash", ""))):
        raise HTTPException(status_code=400, detail="La contraseña actual es incorrecta.")

    if req.new_password == req.current_password:
        raise HTTPException(status_code=400, detail="La nueva contraseña debe ser diferente a la actual.")

    updated = db.update_user(int(db_user["id"]), password=req.new_password)
    if not updated:
        raise HTTPException(status_code=500, detail="No se pudo actualizar la contraseña.")

    new_token = create_session_token(user=updated)
    for tok in get_all_tokens_from_request(request):
        db.update_session_token_on_refresh(tok, new_token)
        revoke_token(tok)
        mark_token_refreshed(tok, new_token)
    db.revoke_other_user_sessions(int(db_user["id"]), new_token)
    set_session_cookies(response, new_token, get_session_max_age())

    try:
        activity_manager.log(
            "security",
            "Cambio de contraseña",
            f"El usuario '{updated.get('username')}' actualizó su contraseña",
            user=str(updated.get("username") or "client"),
            status="success",
        )
    except Exception:
        pass
    _schedule_mfa_security_email(updated, "password_changed", detail_label="Cambio desde Mi Cuenta", client_ip=get_client_ip(request))

    return {"status": "success", "message": "Contraseña actualizada correctamente."}


@router.post("/api/auth/forgot-password")
async def auth_forgot_password(req: ForgotPasswordRequest, request: Request):
    """Sends a 6-digit single-use password reset code to a registered email (MULTI_USER=true only)."""
    if not settings.multi_user:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="El modo multi-usuario no está habilitado (MULTI_USER=false).",
        )
    client_ip = get_client_ip(request)
    is_locked, remaining = login_limiter.is_locked(client_ip)
    if is_locked:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Demasiados intentos. Reintente en {remaining} segundos.",
            headers={"Retry-After": str(remaining)},
        )

    smtp_cfg = db.get_smtp_config()
    if not smtp_cfg.get("enabled") or not str(smtp_cfg.get("host") or "").strip():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="El envío de correos SMTP no está habilitado en este panel.",
        )

    email_norm = req.email.strip().lower()
    if "@" not in email_norm:
        raise HTTPException(status_code=400, detail="Ingresa un correo electrónico válido.")

    generic_msg = "Si el correo está registrado, recibirás un código de verificación en unos instantes."
    db_user = db.get_user_by_email(email_norm)
    if (
        db_user
        and db_user.get("is_active", True)
        and (settings.multi_user or db_user.get("role") == "admin")
        and not _is_env_root_admin(db_user)
    ):
        code = f"{secrets.randbelow(1_000_000):06d}"
        code_hash = _hash_reset_code(email_norm, code)
        now = time.time()
        with _PWD_RESET_LOCK:
            _prune_reset_codes(now)
            _PWD_RESET_CODES[email_norm] = {
                "user_id": int(db_user["id"]),
                "code_hash": code_hash,
                "exp": now + _PWD_RESET_TTL_SEC,
                "attempts_left": 5,
            }

        async def _send_code() -> None:
            try:
                await mailer.send_password_reset_code_email(
                    smtp_cfg,
                    email_norm,
                    str(db_user.get("username") or ""),
                    code,
                    expires_minutes=15,
                    full_name=str(db_user.get("full_name") or ""),
                    client_ip=client_ip,
                )
            except Exception:
                pass

        try:
            asyncio.get_running_loop().create_task(_send_code())
        except RuntimeError:
            pass

    return {"status": "ok", "message": generic_msg}


@router.post("/api/auth/reset-password")
async def auth_reset_password_with_code(req: ResetPasswordWithCodeRequest, request: Request):
    """Verifies the 6-digit email code and updates the user's password in SQLite (MULTI_USER=true only)."""
    if not settings.multi_user:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="El modo multi-usuario no está habilitado (MULTI_USER=false).",
        )
    client_ip = get_client_ip(request)
    is_locked, remaining = login_limiter.is_locked(client_ip)
    if is_locked:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Demasiados intentos fallidos. Reintente en {remaining} segundos.",
            headers={"Retry-After": str(remaining)},
        )

    email_norm = req.email.strip().lower()
    clean_code = "".join(ch for ch in str(req.code or "") if ch.isdigit())
    if len(clean_code) != 6:
        raise HTTPException(status_code=400, detail="El código de verificación debe tener 6 dígitos.")

    now = time.time()
    matched_uid: Optional[int] = None
    with _PWD_RESET_LOCK:
        _prune_reset_codes(now)
        entry = _PWD_RESET_CODES.get(email_norm)
        if entry and float(entry.get("exp", 0)) >= now:
            expected_hash = str(entry.get("code_hash") or "")
            candidate_hash = _hash_reset_code(email_norm, clean_code)
            if hmac.compare_digest(expected_hash, candidate_hash):
                matched_uid = int(entry["user_id"])
                _PWD_RESET_CODES.pop(email_norm, None)
            else:
                entry["attempts_left"] = int(entry.get("attempts_left", 1)) - 1
                if entry["attempts_left"] <= 0:
                    _PWD_RESET_CODES.pop(email_norm, None)

    if matched_uid is None:
        remaining_attempts, cooldown = login_limiter.record_failure(client_ip)
        if cooldown > 0:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"Demasiados intentos fallidos. Acceso bloqueado ({cooldown}s).",
                headers={"Retry-After": str(cooldown)},
            )
        raise HTTPException(
            status_code=400,
            detail=f"Código inválido o expirado. Intentos restantes: {remaining_attempts}",
        )

    db_user = db.get_user_by_id(matched_uid)
    if (
        not db_user
        or not db_user.get("is_active", True)
        or (not settings.multi_user and db_user.get("role") != "admin")
        or _is_env_root_admin(db_user)
    ):
        raise HTTPException(status_code=400, detail="No se pudo restablecer la contraseña para esta cuenta.")

    updated = db.update_user(matched_uid, password=req.new_password)
    if not updated:
        raise HTTPException(status_code=500, detail="No se pudo actualizar la contraseña.")

    db.revoke_other_user_sessions(matched_uid, "")
    login_limiter.record_success(client_ip)
    try:
        activity_manager.log(
            "security",
            "Contraseña restablecida por correo",
            f"El usuario '{updated.get('username')}' restableció su contraseña mediante código de correo (IP: {client_ip})",
            user=str(updated.get("username") or "client"),
            status="success",
        )
    except Exception:
        pass
    _schedule_mfa_security_email(updated, "password_changed", detail_label="Restablecimiento por correo", client_ip=client_ip)
    return {"status": "success", "message": "Contraseña restablecida correctamente. Ya puedes iniciar sesión."}


def _parse_device_label(user_agent: str) -> str:
    ua = str(user_agent or "")
    low = ua.lower()
    if "edg/" in low or "edge/" in low:
        browser = "Edge"
    elif "opr/" in low or "opera" in low:
        browser = "Opera"
    elif "chrome/" in low and "chromium" not in low:
        browser = "Chrome"
    elif "firefox/" in low:
        browser = "Firefox"
    elif "safari/" in low and "chrome/" not in low:
        browser = "Safari"
    elif "curl/" in low:
        browser = "curl"
    elif "python" in low or "httpx" in low:
        browser = "API / TestClient"
    else:
        browser = "Navegador"

    if "iphone" in low or "ipad" in low or "ios" in low:
        os_name = "iOS"
    elif "android" in low:
        os_name = "Android"
    elif "windows" in low:
        os_name = "Windows"
    elif "mac os" in low or "macintosh" in low:
        os_name = "macOS"
    elif "linux" in low:
        os_name = "Linux"
    else:
        os_name = "Dispositivo"
    return f"{browser} · {os_name}"


def _record_login_session(user: dict, token: str, method: str, request: Request) -> None:
    uid = user.get("id")
    if uid is None or not token:
        return
    try:
        db.record_user_session(
            int(uid),
            token,
            method=method,
            ip_address=get_client_ip(request),
            user_agent=request.headers.get("user-agent", ""),
        )
    except Exception:
        pass


@router.get("/api/auth/sessions")
async def auth_list_sessions(request: Request, user: dict = Depends(get_current_user_info)):
    """Returns the authenticated user's login history and active sessions."""
    uid = user.get("id")
    if uid is None:
        return {"sessions": []}
    cur_tokens = get_all_tokens_from_request(request)
    cur_hashes = {db._hash_session_token(t) for t in cur_tokens if t}
    rows = db.list_user_sessions(int(uid), limit=20)
    sessions = []
    for r in rows:
        sessions.append(
            {
                "id": r["id"],
                "method": r["method"],
                "ip_address": r["ip_address"],
                "device": _parse_device_label(r["user_agent"]),
                "created_at": r["created_at"],
                "last_seen_at": r["last_seen_at"],
                "revoked": r["revoked"],
                "revoked_at": r["revoked_at"],
                "is_current": (r["token_hash"] in cur_hashes) and not r["revoked"],
            }
        )
    return {"sessions": sessions}


@router.delete("/api/auth/sessions/{session_id}")
async def auth_revoke_session(session_id: int, request: Request, response: Response, user: dict = Depends(get_current_user_info)):
    """Revokes a single session by ID for the authenticated user."""
    uid = user.get("id")
    if uid is None:
        raise HTTPException(status_code=400, detail="Usuario no soportado.")
    revoked_hash = db.revoke_user_session(int(uid), int(session_id))
    if not revoked_hash:
        raise HTTPException(status_code=404, detail="Sesión no encontrada.")
    cur_tokens = get_all_tokens_from_request(request)
    is_current = any(db._hash_session_token(t) == revoked_hash for t in cur_tokens if t)
    if is_current:
        for tok in cur_tokens:
            revoke_token(tok)
            clear_token_refresh_chain(tok)
        clear_session_cookies(response)
    return {"status": "revoked", "id": int(session_id), "was_current": is_current}


@router.post("/api/auth/sessions/revoke-others")
async def auth_revoke_other_sessions(request: Request, user: dict = Depends(get_current_user_info)):
    """Revokes all active sessions for the authenticated user except the current one."""
    uid = user.get("id")
    if uid is None:
        raise HTTPException(status_code=400, detail="Usuario no soportado.")
    cur_tokens = get_all_tokens_from_request(request)
    cur_tok = cur_tokens[0] if cur_tokens else ""
    count = db.revoke_other_user_sessions(int(uid), cur_tok)
    return {"status": "ok", "revoked_count": count}


@router.post("/api/auth/refresh")
async def auth_refresh(request: Request, response: Response, user: dict = Depends(get_current_user_info)):
    """Refreshes the active session token, revoking the previous token(s)."""
    new_token = create_session_token(user=user if settings.multi_user or user.get("role") != "admin" else None)
    for tok in get_all_tokens_from_request(request):
        db.update_session_token_on_refresh(tok, new_token)
        revoke_token(tok)
        mark_token_refreshed(tok, new_token)
    max_age = get_session_max_age()
    set_session_cookies(response, new_token, max_age)
    return {
        "status": "success",
        "token": new_token,
        "session_timeout_minutes": get_configured_session_timeout_minutes(),
    }


@router.post("/api/auth/login")
async def auth_login(req: LoginRequest, request: Request, response: Response):
    client_ip = get_client_ip(request)
    max_age = get_session_max_age()

    # 1. Rate limiting check: check if this IP is currently locked out
    is_locked, remaining = login_limiter.is_locked(client_ip)
    if is_locked:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Demasiados intentos fallidos. Acceso bloqueado temporalmente. Reintente en {remaining} segundos.",
            headers={"Retry-After": str(remaining)},
        )

    # 2. Verify credentials (env admin or SQLite multi-user; fail-closed if admin_password is empty)
    authed_user = authenticate_user(req.username, req.password)
    if authed_user:
        used_2fa = False
        uid = authed_user.get("id")
        if uid is not None:
            mfa = db.get_user_mfa_state(int(uid))
            if mfa.get("totp_enabled"):
                used_2fa = True
                provided_code = (req.totp_code or "").strip()
                if not provided_code:
                    return {
                        "status": "mfa_required",
                        "mfa_token": create_mfa_challenge_token(authed_user),
                        "username": authed_user.get("username"),
                    }
                ok, matched_step = verify_totp_code(
                    mfa.get("totp_secret", ""),
                    provided_code,
                    last_step=int(mfa.get("totp_last_step", 0) or 0),
                )
                if ok:
                    db.update_user_totp_last_step(int(uid), matched_step)
                else:
                    ok_bak, remaining_hashes = verify_and_consume_backup_code(
                        provided_code, mfa.get("backup_code_hashes") or []
                    )
                    if not ok_bak:
                        remaining_attempts, cooldown = login_limiter.record_failure(client_ip)
                        if cooldown > 0:
                            raise HTTPException(
                                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                                detail=f"Demasiados intentos fallidos. Acceso bloqueado ({cooldown}s).",
                                headers={"Retry-After": str(cooldown)},
                            )
                        raise HTTPException(
                            status_code=status.HTTP_401_UNAUTHORIZED,
                            detail=f"Código 2FA inválido. Intentos restantes: {remaining_attempts}",
                        )
                    db.replace_user_backup_codes(int(uid), remaining_hashes)

        login_limiter.record_success(client_ip)
        token = create_session_token(user=authed_user if settings.multi_user or authed_user.get("role") != "admin" else None)
        _record_login_session(authed_user, token, "2fa" if used_2fa else "password", request)
        set_session_cookies(response, token, max_age)
        try:
            activity_manager.log(
                "security",
                "Inicio de sesión exitoso",
                f"Usuario '{authed_user.get('username') or req.username or 'admin'}' conectado (IP: {client_ip})",
                user=authed_user.get("username") or req.username or "admin",
                status="success",
            )
        except Exception:
            pass
        return {
            "status": "success",
            "user": {
                "id": authed_user.get("id"),
                "username": authed_user.get("username"),
                "role": authed_user.get("role", "admin"),
            },
            "session_timeout_minutes": get_configured_session_timeout_minutes(),
        }

    # 4. Record failed attempt and check if threshold reached
    remaining_attempts, cooldown = login_limiter.record_failure(client_ip)
    if cooldown > 0:
        try:
            activity_manager.log(
                "security",
                "Bloqueo por fuerza bruta",
                f"5 intentos fallidos superados (IP: {client_ip})",
                user="desconocido",
                status="error",
            )
        except Exception:
            pass
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Ha alcanzado el límite de 5 intentos fallidos. Acceso bloqueado durante 10 minutos ({cooldown}s).",
            headers={"Retry-After": str(cooldown)},
        )

    try:
        activity_manager.log(
            "security",
            "Intento de inicio fallido",
            f"Credenciales inválidas para '{req.username or 'admin'}' (IP: {client_ip})",
            user=req.username or "desconocido",
            status="warning",
        )
    except Exception:
        pass

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=f"Credenciales inválidas. Intentos restantes antes del bloqueo: {remaining_attempts}",
    )


@router.post("/api/auth/logout")
async def auth_logout(request: Request, response: Response):
    for tok in get_all_tokens_from_request(request):
        db.revoke_session_by_token(tok)
        revoke_token(tok)
        clear_token_refresh_chain(tok)
    clear_session_cookies(response)
    try:
        activity_manager.log("security", "Cierre de sesión", "Sesión cerrada por el usuario", user="admin", status="info")
    except Exception:
        pass
    return {"status": "success", "message": "Sesión cerrada"}


@router.get("/logout")
async def logout_page(request: Request):
    for tok in get_all_tokens_from_request(request):
        db.revoke_session_by_token(tok)
        revoke_token(tok)
        clear_token_refresh_chain(tok)
    redirect_resp = RedirectResponse(url="/login", status_code=status.HTTP_307_TEMPORARY_REDIRECT)
    clear_session_cookies(redirect_resp)
    return redirect_resp


# --- 2FA (TOTP) & Passkeys (WebAuthn) Endpoints ---
@router.post("/api/auth/login/2fa")
async def auth_login_2fa(req: Login2FARequest, request: Request, response: Response):
    client_ip = get_client_ip(request)
    is_locked, remaining = login_limiter.is_locked(client_ip)
    if is_locked:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Demasiados intentos fallidos. Acceso bloqueado temporalmente. Reintente en {remaining} segundos.",
            headers={"Retry-After": str(remaining)},
        )

    claims = verify_mfa_challenge_token(req.mfa_token)
    if not claims:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Sesión de verificación 2FA expirada o inválida.")

    db_user = db.get_user_by_id(int(claims["uid"]))
    if not db_user or not db_user.get("is_active", True) or int(db_user.get("token_version", 1)) != int(claims.get("tv", 1)):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Usuario inválido o desactivado.")
    if not settings.multi_user and db_user.get("role") != "admin":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="El modo multi-usuario está deshabilitado.")

    mfa = db.get_user_mfa_state(int(db_user["id"]))
    if not mfa.get("totp_enabled"):
        raise HTTPException(status_code=400, detail="El 2FA no está activo para este usuario.")

    ok, matched_step = verify_totp_code(
        mfa.get("totp_secret", ""),
        req.code,
        last_step=int(mfa.get("totp_last_step", 0) or 0),
    )
    if ok:
        db.update_user_totp_last_step(int(db_user["id"]), matched_step)
    else:
        ok_bak, remaining_hashes = verify_and_consume_backup_code(req.code, mfa.get("backup_code_hashes") or [])
        if not ok_bak:
            remaining_attempts, cooldown = login_limiter.record_failure(client_ip)
            if cooldown > 0:
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail=f"Demasiados intentos fallidos. Acceso bloqueado ({cooldown}s).",
                    headers={"Retry-After": str(cooldown)},
                )
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail=f"Código 2FA inválido. Intentos restantes: {remaining_attempts}",
            )
        db.replace_user_backup_codes(int(db_user["id"]), remaining_hashes)

    login_limiter.record_success(client_ip)
    token = create_session_token(user=db_user if settings.multi_user or db_user.get("role") != "admin" else None)
    _record_login_session(db_user, token, "2fa", request)
    set_session_cookies(response, token, get_session_max_age())
    return {
        "status": "success",
        "user": {
            "id": db_user.get("id"),
            "username": db_user.get("username"),
            "role": db_user.get("role", "admin"),
        },
        "session_timeout_minutes": get_configured_session_timeout_minutes(),
    }


@router.get("/api/auth/2fa/status")
async def get_2fa_status(user: dict = Depends(get_current_user_info)):
    uid = user.get("id")
    if uid is None:
        return {"totp_enabled": False, "backup_codes_remaining": 0, "passkeys_count": 0}
    mfa = db.get_user_mfa_state(int(uid))
    return {
        "totp_enabled": bool(mfa.get("totp_enabled")),
        "backup_codes_remaining": len(mfa.get("backup_code_hashes") or []),
        "passkeys_count": int(mfa.get("passkeys_count", 0)),
    }


@router.post("/api/auth/2fa/setup")
async def setup_2fa(user: dict = Depends(get_current_user_info)):
    uid = user.get("id")
    if uid is None:
        raise HTTPException(status_code=400, detail="Usuario no soportado para 2FA.")
    secret = generate_totp_secret()
    store_pending_totp(int(uid), secret)
    uri = build_otpauth_uri(secret, str(user.get("username") or "admin"))
    qr_svg = build_qr_svg_data_uri(uri)
    return {"secret": secret, "otpauth_uri": uri, "qr_data_uri": qr_svg}


@router.post("/api/auth/2fa/confirm")
async def confirm_2fa(req: Confirm2FARequest, request: Request, user: dict = Depends(get_current_user_info)):
    uid = user.get("id")
    if uid is None:
        raise HTTPException(status_code=400, detail="Usuario no soportado para 2FA.")
    secret = pop_pending_totp(int(uid))
    if not secret:
        raise HTTPException(status_code=400, detail="No hay configuración 2FA pendiente o ha expirado. Inicia de nuevo.")
    ok, matched_step = verify_totp_code(secret, req.code)
    if not ok:
        store_pending_totp(int(uid), secret)
        raise HTTPException(status_code=400, detail="El código TOTP de verificación es incorrecto.")
    plain_codes, code_hashes = generate_backup_codes(8)
    db.enable_user_totp(int(uid), secret, code_hashes)
    db.update_user_totp_last_step(int(uid), matched_step)
    try:
        activity_manager.log("security", "2FA activado", f"Usuario '{user.get('username')}' activó 2FA (TOTP)", user=str(user.get("username") or "admin"), status="success")
    except Exception:
        pass
    _schedule_mfa_security_email(user, "totp_enabled", detail_label="TOTP (App autenticadora)", client_ip=get_client_ip(request))
    return {"status": "enabled", "backup_codes": plain_codes}


@router.post("/api/auth/2fa/disable")
async def disable_2fa(req: Disable2FARequest, request: Request, user: dict = Depends(get_current_user_info)):
    uid = user.get("id")
    if uid is None:
        raise HTTPException(status_code=400, detail="Usuario no soportado.")
    db_user = db.get_user_by_id(int(uid))
    if not db_user:
        raise HTTPException(status_code=404, detail="Usuario no encontrado.")
    mfa = db.get_user_mfa_state(int(uid))
    if not mfa.get("totp_enabled"):
        raise HTTPException(status_code=400, detail="El 2FA ya está desactivado.")

    verified = False
    if req.password:
        if _is_env_root_admin(user):
            verified = secrets.compare_digest(req.password, str(settings.admin_password or ""))
        else:
            verified = verify_password(req.password, str(db_user.get("password_hash") or ""))
    if not verified and req.code:
        ok, _ = verify_totp_code(mfa.get("totp_secret", ""), req.code, last_step=int(mfa.get("totp_last_step", 0) or 0))
        if ok:
            verified = True
        else:
            ok_bak, _ = verify_and_consume_backup_code(req.code, mfa.get("backup_code_hashes") or [])
            verified = ok_bak
    if not verified:
        raise HTTPException(status_code=401, detail="Contraseña o código 2FA incorrecto para desactivar 2FA.")

    db.disable_user_totp(int(uid))
    try:
        activity_manager.log("security", "2FA desactivado", f"Usuario '{user.get('username')}' desactivó 2FA", user=str(user.get("username") or "admin"), status="warning")
    except Exception:
        pass
    _schedule_mfa_security_email(db_user, "totp_disabled", detail_label="TOTP desactivado", client_ip=get_client_ip(request))
    return {"status": "disabled"}


@router.get("/api/auth/passkeys")
async def list_passkeys(user: dict = Depends(get_current_user_info)):
    uid = user.get("id")
    if uid is None:
        return {"passkeys": []}
    rows = db.list_user_passkeys(int(uid))
    safe_rows = [
        {
            "id": r["id"],
            "name": r["name"],
            "credential_id": r["credential_id"],
            "sign_count": r["sign_count"],
            "transports": r["transports"],
            "created_at": r["created_at"],
            "last_used_at": r["last_used_at"],
        }
        for r in rows
    ]
    return {"passkeys": safe_rows}


@router.post("/api/auth/passkeys/register/options")
async def passkey_register_options(request: Request, user: dict = Depends(get_current_user_info)):
    uid = user.get("id")
    if uid is None:
        raise HTTPException(status_code=400, detail="Usuario no soportado para Passkeys.")
    db_user = db.get_user_by_id(int(uid)) or user
    existing = db.list_user_passkeys(int(uid))
    challenge_id, options = create_passkey_registration_options(request, db_user, existing)
    return {"challenge_id": challenge_id, "options": options}


@router.post("/api/auth/passkeys/register/verify")
async def passkey_register_verify(req: PasskeyRegisterVerifyRequest, request: Request, user: dict = Depends(get_current_user_info)):
    uid = user.get("id")
    if uid is None:
        raise HTTPException(status_code=400, detail="Usuario no soportado para Passkeys.")
    try:
        cred_id, pub_key, sign_count, transports = verify_passkey_registration(req.challenge_id, int(uid), req.credential)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"No se pudo verificar el Passkey: {exc}")
    try:
        pk = db.add_user_passkey(int(uid), cred_id, pub_key, sign_count, req.name or "Passkey", transports)
    except sqlite3.IntegrityError:
        raise HTTPException(status_code=400, detail="Este Passkey ya está registrado.")
    try:
        activity_manager.log("security", "Passkey registrado", f"Usuario '{user.get('username')}' registró Passkey '{pk['name']}'", user=str(user.get("username") or "admin"), status="success")
    except Exception:
        pass
    _schedule_mfa_security_email(user, "passkey_added", detail_label=f"Passkey: {pk['name']}", client_ip=get_client_ip(request))
    return {"status": "registered", "passkey": pk}


@router.delete("/api/auth/passkeys/{passkey_id}")
async def delete_passkey(passkey_id: int, request: Request, user: dict = Depends(get_current_user_info)):
    uid = user.get("id")
    if uid is None:
        raise HTTPException(status_code=400, detail="Usuario no soportado.")
    existing_pks = db.list_user_passkeys(int(uid))
    target_pk = next((p for p in existing_pks if int(p["id"]) == int(passkey_id)), None)
    if not db.delete_user_passkey(int(uid), int(passkey_id)):
        raise HTTPException(status_code=404, detail="Passkey no encontrado.")
    pk_name = target_pk["name"] if target_pk else f"#{passkey_id}"
    _schedule_mfa_security_email(user, "passkey_deleted", detail_label=f"Passkey: {pk_name}", client_ip=get_client_ip(request))
    return {"status": "deleted", "id": int(passkey_id)}


@router.post("/api/auth/passkeys/login/options")
async def passkey_login_options(request: Request, req: Optional[PasskeyLoginOptionsRequest] = None):
    if not settings.admin_password:
        raise HTTPException(status_code=400, detail="La autenticación no está habilitada.")
    allow_pks = None
    if req and req.username and req.username.strip():
        target = db.get_user_by_username(req.username.strip())
        if target and (settings.multi_user or target.get("role") == "admin"):
            allow_pks = db.list_user_passkeys(int(target["id"]))
    challenge_id, options = create_passkey_login_options(request, allow_pks)
    return {"challenge_id": challenge_id, "options": options}


@router.post("/api/auth/passkeys/login/verify")
async def passkey_login_verify(req: PasskeyLoginVerifyRequest, request: Request, response: Response):
    client_ip = get_client_ip(request)
    is_locked, remaining = login_limiter.is_locked(client_ip)
    if is_locked:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Demasiados intentos fallidos. Acceso bloqueado ({remaining}s).",
            headers={"Retry-After": str(remaining)},
        )

    cred_id = str(req.credential.get("id") or req.credential.get("rawId") or "").strip().rstrip("=")
    stored_pk = db.get_passkey_by_credential_id(cred_id) if cred_id else None
    if not stored_pk:
        login_limiter.record_failure(client_ip)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Passkey no reconocido.")

    db_user = db.get_user_by_id(int(stored_pk["user_id"]))
    if not db_user or not db_user.get("is_active", True):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Usuario inactivo o no encontrado.")
    if not settings.multi_user and db_user.get("role") != "admin":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="El modo multi-usuario está deshabilitado.")

    try:
        new_sign_count = verify_passkey_login(req.challenge_id, req.credential, stored_pk)
    except Exception:
        remaining_attempts, cooldown = login_limiter.record_failure(client_ip)
        if cooldown > 0:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"Demasiados intentos fallidos. Acceso bloqueado ({cooldown}s).",
                headers={"Retry-After": str(cooldown)},
            )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Verificación Passkey inválida. Intentos restantes: {remaining_attempts}",
        )

    db.update_passkey_usage(stored_pk["credential_id"], new_sign_count)
    login_limiter.record_success(client_ip)
    token = create_session_token(user=db_user if settings.multi_user or db_user.get("role") != "admin" else None)
    _record_login_session(db_user, token, "passkey", request)
    set_session_cookies(response, token, get_session_max_age())
    try:
        activity_manager.log("security", "Inicio de sesión con Passkey", f"Usuario '{db_user.get('username')}' autenticado con Passkey (IP: {client_ip})", user=str(db_user.get("username") or "admin"), status="success")
    except Exception:
        pass
    return {
        "status": "success",
        "user": {
            "id": db_user.get("id"),
            "username": db_user.get("username"),
            "role": db_user.get("role", "admin"),
        },
        "session_timeout_minutes": get_configured_session_timeout_minutes(),
    }

