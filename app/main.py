import os
import sys
import json
import time
import logging
import asyncio
from typing import Any, Dict, Optional, List, Tuple
from urllib.parse import urlparse
from contextlib import asynccontextmanager
from fastapi import FastAPI, WebSocket, WebSocketDisconnect, Request, status
from fastapi.responses import RedirectResponse, HTMLResponse
from fastapi.templating import Jinja2Templates
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

from app.config import settings, BASE_DIR, APP_VERSION
from app.core.database import db, VALID_INSTANCE_PERMISSIONS
from app.core.instance_context import (
    get_current_instance_id,
    instance_scope,
    reset_current_instance_id,
    reset_current_user_ctx,
    set_current_instance_id,
    set_current_user_ctx,
)
from app.core.instance_registry import instance_registry
from app.core.network_monitor import network_monitor
from app.core.security import (
    decode_session_token,
    get_token_from_request,
    resolve_active_ws_token,
    get_current_user,
    login_limiter,
    is_authenticated,
    get_client_ip,
)
from app.core.process_manager import process_manager
from app.core.downloader import downloader
from app.core.backup_manager import backup_manager
from app.core.task_scheduler import task_scheduler
from app.core.metrics_manager import metrics_manager
from app.core.modpack_manager import modpack_manager
from app.core.player_manager import player_manager
from app.core.activity_manager import activity_manager

logger = logging.getLogger("dockraft.main")


# --- Security Headers Middleware ---
class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """Adds security-related HTTP response headers to every response."""
    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = "geolocation=(), microphone=(), camera=()"
        # CSP: allow same-origin + inline event handlers used by templates, styles, and mc-heads avatars
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; "
            "script-src 'self' 'unsafe-inline'; "
            "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
            "font-src 'self' https://fonts.gstatic.com; "
            "img-src 'self' data: https://mc-heads.net https://cdn.modrinth.com; "
            "connect-src 'self' ws: wss:;"
        )
        if not request.url.path.startswith("/static/"):
            response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
            response.headers["Pragma"] = "no-cache"
            response.headers["Expires"] = "0"
        return response


def _required_permissions_for_request(path: str, method: str) -> Optional[Tuple[str, ...]]:
    """Maps an instance-scoped HTTP request path/method to required member permission(s)."""
    if path.startswith("/api/server/members") or path in ("/api/server/delete", "/api/activity/clear"):
        return ("__owner__",)
    if path in ("/api/server/start", "/api/server/stop", "/api/server/restart", "/api/server/kill"):
        return ("power",)
    if path == "/api/server/command":
        return ("console",)
    if path.startswith("/api/server/alerts/") and method in ("POST", "PUT", "DELETE", "PATCH"):
        return ("power", "settings")
    if path.startswith("/api/players"):
        return ("players",)
    if path.startswith("/api/files"):
        return ("files",)
    if path.startswith("/api/backups"):
        return ("backups",)
    if path.startswith("/api/tasks"):
        return ("tasks",)
    if path == "/api/server/import" or path.startswith("/api/server/import/"):
        return ("installer",)
    if path == "/api/server/eula" and method != "GET":
        return ("installer", "settings", "power")
    if path.startswith("/api/diagnostics") and method != "GET":
        return ("console", "settings")
    if (
        path.startswith("/api/server/properties")
        or path.startswith("/api/server/guided-config")
        or path.startswith("/api/server/velocity/")
        or path.startswith("/api/webhooks")
        or path == "/api/metrics/reset"
        or (path == "/api/config" and method != "GET")
    ):
        return ("settings",)
    if (
        path.startswith("/api/installer")
        or path.startswith("/api/plugins")
        or path.startswith("/api/mods")
        or path.startswith("/api/modpacks")
    ):
        return ("installer",)
    return None


class InstanceContextMiddleware(BaseHTTPMiddleware):
    """Resolves the active server instance for each HTTP request and enforces ownership/suspension."""

    async def dispatch(self, request: Request, call_next):
        if not settings.multi_instance:
            tok_inst = set_current_instance_id("default")
            tok_user = set_current_user_ctx(None)
            try:
                return await call_next(request)
            finally:
                reset_current_user_ctx(tok_user)
                reset_current_instance_id(tok_inst)

        raw_tok = get_token_from_request(request)
        user = decode_session_token(raw_tok) if raw_tok else None
        tok_user = set_current_user_ctx(user)

        req_header = (request.headers.get("X-Dockraft-Instance") or "").strip()
        req_query = (request.query_params.get("instance") or "").strip()
        req_cookie = (request.cookies.get("dockraft_instance") or "").strip()
        explicit = req_header or req_query
        requested_id = explicit or req_cookie or "default"

        path = request.url.path
        is_global_route = (
            path.startswith("/static/")
            or path.startswith("/api/auth/")
            or path.startswith("/api/admin/")
            or path == "/api/instances"
            or path in ("/login", "/logout")
        )

        chosen_id = requested_id
        if user and not is_global_route:
            inst = db.get_instance(requested_id)
            if not inst:
                if explicit:
                    reset_current_user_ctx(tok_user)
                    return JSONResponse({"detail": f"Instancia '{requested_id}' no encontrada."}, status_code=404)
                owned = db.list_instances() if user.get("role") == "admin" else db.list_instances_for_user(int(user["id"]))
                if owned:
                    chosen_id = owned[0]["id"]
                    inst = owned[0]
            if inst:
                membership = None
                if user.get("role") != "admin":
                    membership = db.get_instance_membership(inst["id"], int(user["id"]))
                    if not membership:
                        if explicit:
                            reset_current_user_ctx(tok_user)
                            return JSONResponse(
                                {"detail": "No tienes permiso para acceder a esta instancia."},
                                status_code=403,
                            )
                        owned = db.list_instances_for_user(int(user["id"]))
                        if owned:
                            chosen_id = owned[0]["id"]
                            inst = owned[0]
                            membership = db.get_instance_membership(inst["id"], int(user["id"]))
                        else:
                            reset_current_user_ctx(tok_user)
                            return JSONResponse(
                                {"detail": "No tienes ninguna instancia asignada."},
                                status_code=403,
                            )
                if (
                    user.get("role") != "admin"
                    and inst.get("suspended")
                    and path.startswith("/api/")
                    and not path.startswith("/api/server/alerts/")
                    and request.method in ("POST", "PUT", "DELETE", "PATCH")
                ):
                    reset_current_user_ctx(tok_user)
                    return JSONResponse(
                        {"detail": "Esta instancia está suspendida por el administrador."},
                        status_code=403,
                    )
                if membership and membership.get("role") == "member":
                    req_perms = _required_permissions_for_request(path, request.method)
                    if req_perms:
                        granted = set(membership.get("permissions") or [])
                        if "__owner__" in req_perms or not any(p in granted for p in req_perms):
                            reset_current_user_ctx(tok_user)
                            return JSONResponse(
                                {"detail": "No tienes permiso para realizar esta acción en esta instancia."},
                                status_code=403,
                            )

        tok_inst = set_current_instance_id(chosen_id)
        try:
            return await call_next(request)
        finally:
            reset_current_user_ctx(tok_user)
            reset_current_instance_id(tok_inst)


# --- Lifespan (replaces deprecated @app.on_event) ---
_autostart_task: Optional[asyncio.Task] = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application startup and shutdown lifecycle manager."""
    global _autostart_task
    app.state.event_loop = asyncio.get_running_loop()
    if sys.platform == "win32":
        loop = asyncio.get_running_loop()
        orig_handler = loop.get_exception_handler()

        def _win_quiet_reset_handler(lp, context):
            exc = context.get("exception")
            if isinstance(exc, ConnectionResetError) and getattr(exc, "winerror", None) == 10054:
                return
            if orig_handler:
                orig_handler(lp, context)
            else:
                lp.default_exception_handler(context)

        loop.set_exception_handler(_win_quiet_reset_handler)

    db.bootstrap_and_migrate(settings)
    instance_registry.ensure_all_loaded()

    if "pytest" not in sys.modules:
        network_monitor.start()
        from app.core.billing_lifecycle import billing_lifecycle
        billing_lifecycle.start()

    autostart_tasks: List[asyncio.Task] = []
    for inst_id in instance_registry.list_loaded_ids():
        rt = instance_registry.get(inst_id)
        with instance_scope(inst_id):
            rt.task_scheduler.start_loop()
            rt.metrics_manager.start()
            inst_row = db.get_instance(inst_id) if settings.multi_instance else None
            is_suspended = bool(inst_row and inst_row.get("suspended"))
            if not is_suspended and rt.runtime_config.get("autostart_server", False) and rt.process_manager.is_installed():
                if rt.process_manager.is_disk_quota_exceeded():
                    logger.warning("[Dockraft] Inicio automático omitido (%s): cuota de disco superada.", inst_id)
                else:
                    async def _autostart(runtime=rt, iid=inst_id):
                        await asyncio.sleep(2)
                        with instance_scope(iid):
                            if runtime.process_manager.get_status() == "OFFLINE":
                                logger.info("[Dockraft] Inicio automático habilitado (%s): arrancando servidor...", iid)
                                await runtime.process_manager.start_server()
                    autostart_tasks.append(asyncio.create_task(_autostart()))

    yield
    if _autostart_task and not _autostart_task.done():
        _autostart_task.cancel()
    for t in autostart_tasks:
        if not t.done():
            t.cancel()
    for inst_id in instance_registry.list_loaded_ids():
        instance_registry.get(inst_id).stop_background_tasks()
    try:
        from app.core.billing_lifecycle import billing_lifecycle
        await billing_lifecycle.stop()
    except Exception:
        pass
    await network_monitor.stop()


app = FastAPI(
    title="Dockraft",
    description="Ultra-lightweight Minecraft Server Panel",
    version=APP_VERSION,
    lifespan=lifespan,
)

# --- CORS Middleware ---
_raw_origins = os.getenv("ALLOWED_ORIGINS", "")
_allowed_origins: List[str] = [o.strip() for o in _raw_origins.split(",") if o.strip()]

if _allowed_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_allowed_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-Requested-With", "X-Dockraft-Instance"],
    )
else:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-Dockraft-Instance"],
    )

app.add_middleware(InstanceContextMiddleware)
app.add_middleware(SecurityHeadersMiddleware)


# --- Helper ---
def _is_server_installed() -> bool:
    """Returns True if any known server binary or configured server_file exists in data_dir."""
    return process_manager.is_installed()


# --- Modular Routers ---
from app.routers import (
    auth as auth_router,
    server as server_router,
    players as players_router,
    installer as installer_router,
    activity as activity_router,
    files as files_router,
    backups as backups_router,
    webhooks as webhooks_router,
    tasks as tasks_router,
    plugins as plugins_router,
    admin as admin_router,
)
from app.routers.installer import get_update_info
from app.routers.auth import clear_session_cookies as _clear_session_cookies

app.include_router(auth_router.router)
app.include_router(server_router.router)
app.include_router(players_router.router)
app.include_router(installer_router.router)
app.include_router(activity_router.router)
app.include_router(files_router.router)
app.include_router(backups_router.router)
app.include_router(webhooks_router.router)
app.include_router(tasks_router.router)
app.include_router(plugins_router.router)
app.include_router(admin_router.router)


def _is_allowed_ws_origin(websocket: WebSocket) -> bool:
    """Validates WebSocket Origin header against ALLOWED_ORIGINS or same-host policy (CSWSH defense)."""
    origin = (websocket.headers.get("origin") or "").strip()
    if not origin:
        return True
    if _allowed_origins:
        return "*" in _allowed_origins or origin in _allowed_origins
    host = (websocket.headers.get("host") or "").strip().lower()
    if not host:
        return False
    parsed = urlparse(origin)
    return parsed.scheme in ("http", "https") and parsed.netloc.lower() == host


# --- WebSocket Console & Stats Hub ---
@app.websocket("/ws/console")
async def websocket_console(websocket: WebSocket):
    auth_header = websocket.headers.get("authorization") or ""
    bearer_token = auth_header[7:].strip() if auth_header.startswith("Bearer ") else None
    cookie_token = (
        websocket.cookies.get("dockraft_token")
        or websocket.cookies.get("dockraft_session")
        or websocket.cookies.get("litemc_token")
    )
    effective_token = bearer_token or cookie_token
    ws_user = decode_session_token(effective_token) if effective_token else None
    if (
        not _is_allowed_ws_origin(websocket)
        or not settings.admin_password
        or not effective_token
        or not ws_user
    ):
        await websocket.close(code=4001)
        return

    ws_instance_id = "default"
    ws_membership: Optional[Dict[str, Any]] = None
    if settings.multi_instance:
        ws_instance_id = (
            (websocket.query_params.get("instance") or "").strip()
            or (websocket.cookies.get("dockraft_instance") or "").strip()
            or "default"
        )
        inst_row = db.get_instance(ws_instance_id)
        if not inst_row:
            await websocket.close(code=4004)
            return
        if ws_user.get("role") != "admin":
            ws_membership = db.get_instance_membership(ws_instance_id, int(ws_user["id"]))
            if not ws_membership:
                await websocket.close(code=4003)
                return
            if ws_membership.get("role") == "member":
                perms = set(ws_membership.get("permissions") or [])
                if "console" not in perms and "power" not in perms:
                    await websocket.close(code=4003)
                    return

    with instance_scope(ws_instance_id):
        await websocket.accept()
        process_manager.connected_websockets[websocket] = effective_token

        try:
            initial_stats = process_manager.get_stats()
            await websocket.send_json({
                "type": "init",
                "status": process_manager.get_status(),
                "history": list(process_manager.log_buffer),
            })
            await websocket.send_json({
                "type": "stats",
                "data": initial_stats,
            })

            async def stats_pusher():
                nonlocal effective_token
                while True:
                    await asyncio.sleep(2)
                    resolved_tok = resolve_active_ws_token(effective_token) if settings.admin_password else None
                    if not settings.admin_password or not resolved_tok:
                        try:
                            await websocket.close(code=4001)
                        except Exception:
                            pass
                        break
                    if resolved_tok != effective_token:
                        effective_token = resolved_tok
                        process_manager.connected_websockets[websocket] = resolved_tok
                    try:
                        with instance_scope(ws_instance_id):
                            await websocket.send_json({
                                "type": "stats",
                                "data": process_manager.get_stats(),
                            })
                    except Exception:
                        break

            stats_task = asyncio.create_task(stats_pusher())

            while True:
                data = await websocket.receive_json()
                resolved_tok = resolve_active_ws_token(effective_token) if settings.admin_password else None
                if not settings.admin_password or not resolved_tok:
                    await websocket.close(code=4001)
                    break
                if resolved_tok != effective_token:
                    effective_token = resolved_tok
                    process_manager.connected_websockets[websocket] = resolved_tok
                msg_type = data.get("type")
                if msg_type == "ping":
                    await websocket.send_json({"type": "pong"})
                elif msg_type == "command":
                    if settings.multi_instance and ws_user.get("role") != "admin":
                        if ws_membership and ws_membership.get("role") == "member" and "console" not in (ws_membership.get("permissions") or []):
                            continue
                        cur_inst = db.get_instance(ws_instance_id)
                        if cur_inst and cur_inst.get("suspended"):
                            continue
                    cmd = data.get("command", "")
                    with instance_scope(ws_instance_id):
                        await process_manager.send_command(cmd, user=ws_user.get("username", "admin"))

        except WebSocketDisconnect:
            pass
        except Exception:
            pass
        finally:
            process_manager.connected_websockets.pop(websocket, None)
            if "stats_task" in locals() and not stats_task.done():
                stats_task.cancel()


# --- Serve Static UI & Modular Jinja2 Templates ---
WEB_DIR = BASE_DIR / "web"
if (WEB_DIR / "static").exists():
    app.mount("/static", StaticFiles(directory=str(WEB_DIR / "static")), name="static")

templates_dir = WEB_DIR / "templates"
templates = Jinja2Templates(directory=str(templates_dir))
START_TIME_TOKEN = str(int(time.time()))
templates.env.globals["asset_v"] = START_TIME_TOKEN
templates.env.globals["app_version"] = APP_VERSION


@app.get("/login", response_class=HTMLResponse)
async def login_page(request: Request):
    """Isolated secure login page rendered via Jinja2."""
    session_expired = request.query_params.get("expired") == "1"

    if not settings.admin_password or (is_authenticated(request) and not session_expired):
        return RedirectResponse(url="/", status_code=status.HTTP_307_TEMPORARY_REDIRECT)

    client_ip = get_client_ip(request)
    is_locked, remaining = login_limiter.is_locked(client_ip)

    resp = templates.TemplateResponse(
        request=request,
        name="login.html",
        context={
            "admin_user": getattr(settings, "admin_user", "admin"),
            "is_locked": is_locked,
            "cooldown_seconds": remaining,
            "max_attempts": getattr(settings, "login_max_attempts", 5),
            "app_name": "Dockraft",
            "app_version": APP_VERSION,
            "asset_v": START_TIME_TOKEN,
            "session_expired": session_expired,
            "multi_user": bool(getattr(settings, "multi_user", False)),
        },
    )
    if session_expired:
        _clear_session_cookies(resp)
    return resp


@app.get("/", response_class=HTMLResponse)
async def root(request: Request):
    """Main Dockraft Dashboard view."""
    if settings.admin_password and not is_authenticated(request):
        return RedirectResponse(url="/login", status_code=status.HTTP_307_TEMPORARY_REDIRECT)

    raw_tok = get_token_from_request(request)
    cur_user = decode_session_token(raw_tok) if raw_tok else None
    if not cur_user:
        cur_user = {
            "id": 1,
            "username": getattr(settings, "admin_user", "admin"),
            "role": "admin",
        }
    is_admin = cur_user.get("role", "admin") == "admin"

    req_server = (request.query_params.get("server") or "").strip()
    req_view = (request.query_params.get("view") or "").strip().lower()
    active_inst_id = req_server or get_current_instance_id()
    accessible_instances: List[Dict[str, Any]] = []
    active_inst_row: Optional[Dict[str, Any]] = None
    if settings.multi_instance:
        rows = db.list_instances() if is_admin else db.list_instances_for_user(int(cur_user["id"]))
        accessible_instances = []
        for r in rows:
            acc_role = "admin" if is_admin else (r.get("access_role") or "owner")
            perms = list(VALID_INSTANCE_PERMISSIONS) if acc_role in ("admin", "owner") else list(r.get("permissions") or [])
            is_member = acc_role == "member"
            accessible_instances.append({
                "id": r["id"],
                "name": r["name"],
                "mc_port": int(r.get("mc_port", 25565)),
                "server_edition": (r.get("server_edition") or "java").strip().lower() or "java",
                "bedrock_port": int(r["bedrock_port"]) if r.get("bedrock_port") else None,
                "display_address": r.get("display_address", "") or "",
                "bedrock_display_address": r.get("bedrock_display_address", "") or "",
                "web_url": r.get("web_url", "") or "",
                "max_ram_mb": int(r.get("max_ram_mb", 2048)),
                "max_cpu_cores": int(r.get("max_cpu_cores", 2)),
                "max_disk_gb": float(r.get("max_disk_gb", 10.0)),
                "max_backups": int(r.get("max_backups", 5)),
                "suspended": bool(r.get("suspended", 0)),
                "access_role": acc_role,
                "permissions": perms,
                "billing_type": "" if is_member else (r.get("billing_type", "recurring") or "recurring"),
                "billing_status": "" if is_member else (r.get("billing_status", "active") or "active"),
                "next_billing_date": "" if is_member else (r.get("next_billing_date", "") or ""),
            })
        active_inst_row = next((i for i in accessible_instances if i["id"] == active_inst_id), None)
        if not active_inst_row and accessible_instances:
            active_inst_row = accessible_instances[0]
            active_inst_id = active_inst_row["id"]

    if req_server and active_inst_row and active_inst_row["id"] == req_server:
        view_mode = "server"
    elif req_view == "server":
        view_mode = "server"
    else:
        view_mode = "hub"

    if settings.multi_instance and not active_inst_row:
        cfg = dict(settings._default_runtime_config)
        stats = {"status": "OFFLINE", "is_installed": False}
        is_installed = False
        server_status = "OFFLINE"
        instance_name = ""
    else:
        with instance_scope(active_inst_id):
            stats = process_manager.get_stats()
            cfg = settings.runtime_config
            is_installed = bool(stats.get("is_installed", False))
            server_status = stats.get("status", "OFFLINE")
            if view_mode == "server" and active_inst_row:
                instance_name = str(active_inst_row.get("name") or settings.get_instance_label())
            else:
                instance_name = ""

    def _safe_json_embed(data: Any) -> str:
        return json.dumps(data).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")

    dockraft_ctx = {
        "multi_instance": True,
        "multi_user": settings.multi_user,
        "view_mode": view_mode,
        "user": {
            "id": cur_user.get("id"),
            "username": cur_user.get("username", "admin"),
            "role": cur_user.get("role", "admin"),
        },
        "active_instance": active_inst_row or {
            "id": active_inst_id,
            "name": instance_name,
            "mc_port": settings.get_configured_mc_port() or 25565,
            "server_edition": "java",
            "bedrock_port": None,
            "display_address": "",
            "bedrock_display_address": "",
            "suspended": False,
            "access_role": "admin" if is_admin else "owner",
            "permissions": list(VALID_INSTANCE_PERMISSIONS),
        },
        "instances": accessible_instances,
    }

    active_access_role = (active_inst_row or {}).get("access_role", "admin" if is_admin else "owner")
    can_manage_members = bool(is_admin or active_access_role == "owner")
    active_permissions = list((active_inst_row or {}).get("permissions") or VALID_INSTANCE_PERMISSIONS)

    billing_banner_info: Dict[str, Any] = {
        "next_billing_date": "",
        "days_remaining": None,
        "delete_scheduled_date": "",
        "show_expiring_warning": False,
    }
    if view_mode == "server" and active_inst_row and active_access_role != "member":
        b_type = active_inst_row.get("billing_type", "recurring")
        b_status = active_inst_row.get("billing_status", "active")
        raw_due = (active_inst_row.get("next_billing_date") or "").strip()
        if b_type == "recurring" and b_status != "free" and raw_due:
            try:
                from datetime import date as _date, timedelta as _td
                due_d = _date.fromisoformat(raw_due)
                days_rem = (due_d - _date.today()).days
                auto_cfg = db.get_billing_automation_config()
                del_date_str = ""
                if (active_inst_row.get("suspended") or b_status == "overdue") and auto_cfg.get("auto_delete", True):
                    susp_d = due_d + _td(days=int(auto_cfg.get("suspend_after_days", 1) or 1))
                    del_d = susp_d + _td(days=int(auto_cfg.get("grace_days_before_delete", 7) or 7))
                    del_date_str = del_d.isoformat()
                rem_days = int(auto_cfg.get("remind_days_before", 3) or 3)
                billing_banner_info = {
                    "next_billing_date": raw_due,
                    "days_remaining": days_rem,
                    "delete_scheduled_date": del_date_str,
                    "show_expiring_warning": bool(not is_admin and not active_inst_row.get("suspended") and 0 <= days_rem <= rem_days),
                }
            except ValueError:
                pass

    instance_alerts = db.list_active_instance_alerts(active_inst_id) if view_mode == "server" else []

    resp = templates.TemplateResponse(
        request=request,
        name="index.html",
        context={
            "admin_user": getattr(settings, "admin_user", "admin"),
            "current_user": dockraft_ctx["user"],
            "is_admin": is_admin,
            "multi_instance": True,
            "multi_user": settings.multi_user,
            "view_mode": view_mode,
            "active_instance": dockraft_ctx["active_instance"],
            "accessible_instances": accessible_instances,
            "display_address": dockraft_ctx["active_instance"].get("display_address", ""),
            "instance_suspended": bool(dockraft_ctx["active_instance"].get("suspended", False)),
            "billing_banner_info": billing_banner_info,
            "instance_alerts": instance_alerts,
            "can_manage_members": can_manage_members,
            "active_permissions": active_permissions,
            "app_name": "Dockraft",
            "app_version": APP_VERSION,
            "asset_v": START_TIME_TOKEN,
            "instance_name": instance_name,
            "stats": stats,
            "cfg": cfg,
            "is_installed": is_installed,
            "server_status": server_status,
            "server_name": stats.get("server_name") or cfg.get("server_name", "Mi Servidor Dockraft"),
            "server_version": stats.get("server_version") or cfg.get("server_version", ""),
            "server_type": stats.get("server_type") or cfg.get("server_type", ""),
            "motd": stats.get("motd", ""),
            "stats_json": _safe_json_embed(stats),
            "cfg_json": _safe_json_embed(cfg),
            "dockraft_ctx_json": _safe_json_embed(dockraft_ctx),
        },
    )
    if req_server and active_inst_row and active_inst_row["id"] == req_server:
        resp.set_cookie(
            key="dockraft_instance",
            value=req_server,
            httponly=False,
            samesite="lax",
            path="/",
        )
    return resp
