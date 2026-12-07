from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field

from app.config import settings
from app.core.database import db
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

