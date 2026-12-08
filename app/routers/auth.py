import secrets
from typing import Any, Dict, Optional
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field

from app.config import settings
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
    get_current_user,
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


def _is_env_root_admin(user: dict) -> bool:
    return (
        user.get("role") == "admin"
        and str(user.get("username", "")).strip().lower() == str(getattr(settings, "admin_user", "admin")).strip().lower()
        and bool(settings.admin_password)
    )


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
        revoke_token(tok)
        mark_token_refreshed(tok, new_token)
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

    return {"status": "success", "message": "Contraseña actualizada correctamente."}


@router.post("/api/auth/refresh")
async def auth_refresh(request: Request, response: Response, user: dict = Depends(get_current_user_info)):
    """Refreshes the active session token, revoking the previous token(s)."""
    new_token = create_session_token(user=user if settings.multi_user or user.get("role") != "admin" else None)
    for tok in get_all_tokens_from_request(request):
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
        uid = authed_user.get("id")
        if uid is not None:
            mfa = db.get_user_mfa_state(int(uid))
            if mfa.get("totp_enabled"):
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
async def confirm_2fa(req: Confirm2FARequest, user: dict = Depends(get_current_user_info)):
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
    return {"status": "enabled", "backup_codes": plain_codes}


@router.post("/api/auth/2fa/disable")
async def disable_2fa(req: Disable2FARequest, user: dict = Depends(get_current_user_info)):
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
async def passkey_register_verify(req: PasskeyRegisterVerifyRequest, user: dict = Depends(get_current_user_info)):
    uid = user.get("id")
    if uid is None:
        raise HTTPException(status_code=400, detail="Usuario no soportado para Passkeys.")
    try:
        cred_id, pub_key, sign_count, transports = verify_passkey_registration(req.challenge_id, int(uid), req.credential)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"No se pudo verificar el Passkey: {exc}")
    pk = db.add_user_passkey(int(uid), cred_id, pub_key, sign_count, req.name or "Passkey", transports)
    try:
        activity_manager.log("security", "Passkey registrado", f"Usuario '{user.get('username')}' registró Passkey '{pk['name']}'", user=str(user.get("username") or "admin"), status="success")
    except Exception:
        pass
    return {"status": "registered", "passkey": pk}


@router.delete("/api/auth/passkeys/{passkey_id}")
async def delete_passkey(passkey_id: int, user: dict = Depends(get_current_user_info)):
    uid = user.get("id")
    if uid is None:
        raise HTTPException(status_code=400, detail="Usuario no soportado.")
    if not db.delete_user_passkey(int(uid), int(passkey_id)):
        raise HTTPException(status_code=404, detail="Passkey no encontrado.")
    return {"status": "deleted", "id": int(passkey_id)}


@router.post("/api/auth/passkeys/login/options")
async def passkey_login_options(request: Request, req: Optional[PasskeyLoginOptionsRequest] = None):
    if not settings.admin_password:
        raise HTTPException(status_code=400, detail="La autenticación no está habilitada.")
    allow_pks = None
    if req and req.username and req.username.strip():
        target = db.get_user_by_username(req.username.strip())
        if target:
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

    cred_id = str(req.credential.get("id") or req.credential.get("rawId") or "").strip()
    stored_pk = db.get_passkey_by_credential_id(cred_id) if cred_id else None
    if not stored_pk:
        login_limiter.record_failure(client_ip)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Passkey no reconocido.")

    db_user = db.get_user_by_id(int(stored_pk["user_id"]))
    if not db_user or not db_user.get("is_active", True):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Usuario inactivo o no encontrado.")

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

