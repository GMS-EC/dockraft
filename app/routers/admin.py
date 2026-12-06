import json
import re
import shutil
import unicodedata
from pathlib import Path
from typing import Any, Dict, List, Optional

import psutil
from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field

from app.config import settings, build_default_runtime_config
from app.core.database import db
from app.core.instance_context import get_current_instance_id, instance_scope
from app.core.instance_registry import instance_registry
from app.core.playit_manager import playit_manager
from app.core.security import get_current_user_info, require_admin
from app.core.server_properties import update_server_properties_port

router = APIRouter(tags=["admin"])

_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,31}$")
_USERNAME_RE = re.compile(r"^[A-Za-z0-9_.-]{3,32}$")


def _ensure_multi_user_enabled() -> None:
    if not settings.multi_user:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="El modo multi-usuario no está habilitado (MULTI_USER=false).",
        )


def _slugify_id(name: str) -> str:
    norm = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^a-z0-9_-]+", "-", norm.lower()).strip("-_")
    if len(slug) < 2:
        slug = f"srv-{slug or 'inst'}"
    return slug[:32]


def _format_ram_str(mb: int) -> str:
    if mb >= 1024 and mb % 1024 == 0:
        return f"{mb // 1024}G"
    return f"{mb}M"


def _parse_ram_mb(ram_str: str, default_mb: int = 2048) -> int:
    s = (ram_str or "").strip().upper()
    try:
        if s.endswith("G"):
            return int(float(s[:-1]) * 1024)
        if s.endswith("M"):
            return int(float(s[:-1]))
        if s.isdigit():
            return int(s)
    except Exception:
        pass
    return default_mb


def _sanitize_user(row: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(row)
    out.pop("password_hash", None)
    out["is_active"] = bool(out.get("is_active", 1))
    return out


def _format_instance_summary(row: Dict[str, Any]) -> Dict[str, Any]:
    inst_id = row["id"]
    rt = instance_registry.get(inst_id)
    live_status = "OFFLINE"
    try:
        with instance_scope(inst_id):
            live_status = rt.process_manager.get_status()
    except Exception:
        pass

    cfg = {}
    try:
        cfg = json.loads(row.get("runtime_config_json") or "{}")
        if not isinstance(cfg, dict):
            cfg = {}
    except Exception:
        cfg = {}

    return {
        "id": inst_id,
        "name": row["name"],
        "owner_id": row["owner_id"],
        "owner_username": row.get("owner_username") or "",
        "mc_port": int(row.get("mc_port", 25565)),
        "display_address": row.get("display_address", "") or "",
        "web_url": row.get("web_url", "") or "",
        "max_ram_mb": int(row.get("max_ram_mb", 2048)),
        "max_cpu_cores": int(row.get("max_cpu_cores", 2)),
        "max_disk_gb": float(row.get("max_disk_gb", 10.0)),
        "max_backups": int(row.get("max_backups", 5)),
        "suspended": bool(row.get("suspended", 0)),
        "status": live_status,
        "server_type": cfg.get("server_type", "paper"),
        "server_version": cfg.get("server_version", ""),
        "created_at": row.get("created_at", ""),
    }


# --- Pydantic Models ---
class CreateUserRequest(BaseModel):
    username: str
    password: str = Field(min_length=6, max_length=128)
    role: str = "client"
    notes: str = ""
    is_active: bool = True


class UpdateUserRequest(BaseModel):
    role: Optional[str] = None
    is_active: Optional[bool] = None
    notes: Optional[str] = None
    password: Optional[str] = Field(default=None, min_length=6, max_length=128)


class CreateInstanceRequest(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    id: Optional[str] = None
    owner_id: Optional[int] = None
    mc_port: Optional[int] = Field(default=None, ge=1024, le=65535)
    display_address: str = ""
    web_url: str = ""
    max_ram_mb: int = Field(default=2048, ge=512, le=262144)
    max_cpu_cores: int = Field(default=2, ge=1, le=128)
    max_disk_gb: float = Field(default=10.0, ge=0.0, le=10000.0)
    max_backups: int = Field(default=5, ge=1, le=200)


class UpdateInstanceRequest(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=64)
    owner_id: Optional[int] = None
    mc_port: Optional[int] = Field(default=None, ge=1024, le=65535)
    display_address: Optional[str] = None
    web_url: Optional[str] = None
    max_ram_mb: Optional[int] = Field(default=None, ge=512, le=262144)
    max_cpu_cores: Optional[int] = Field(default=None, ge=1, le=128)
    max_disk_gb: Optional[float] = Field(default=None, ge=0.0, le=10000.0)
    max_backups: Optional[int] = Field(default=None, ge=1, le=200)
    suspended: Optional[bool] = None


class SuspendRequest(BaseModel):
    suspended: Optional[bool] = None


# --- Accessible Instances Endpoint (Admin + Client) ---
@router.get("/api/instances")
async def list_accessible_instances(user: Dict[str, Any] = Depends(get_current_user_info)):
    """Returns instances the authenticated user can access."""
    if user.get("role") == "admin":
        rows = db.list_instances()
    else:
        rows = db.list_instances(owner_id=int(user["id"]))
    return {"instances": [_format_instance_summary(r) for r in rows]}


# --- Admin Overview ---
@router.get("/api/admin/overview")
async def admin_overview(admin: Dict[str, Any] = Depends(require_admin)):
    mem = psutil.virtual_memory()
    cpu_count = psutil.cpu_count() or 1
    cpu_pct = psutil.cpu_percent(interval=None)
    try:
        disk = shutil.disk_usage(settings.instances_dir if settings.instances_dir.exists() else settings._default_data_dir)
        disk_total_gb = round(disk.total / (1024 ** 3), 1)
        disk_free_gb = round(disk.free / (1024 ** 3), 1)
    except Exception:
        disk_total_gb = 0.0
        disk_free_gb = 0.0

    instances = db.list_instances()
    users = db.list_users()
    allocated_ram_mb = sum(int(i.get("max_ram_mb", 0)) for i in instances)
    allocated_cores = sum(int(i.get("max_cpu_cores", 0)) for i in instances)
    allocated_disk_gb = round(sum(float(i.get("max_disk_gb", 0.0)) for i in instances), 1)
    running_count = 0
    for i in instances:
        try:
            with instance_scope(i["id"]):
                if instance_registry.get(i["id"]).process_manager.get_status() != "OFFLINE":
                    running_count += 1
        except Exception:
            pass

    return {
        "host_ram_total_mb": round(mem.total / (1024 * 1024), 1),
        "host_ram_available_mb": round(mem.available / (1024 * 1024), 1),
        "host_ram_used_percent": round(mem.percent, 1),
        "host_cpu_cores": cpu_count,
        "host_cpu_percent": round(cpu_pct, 1),
        "host_disk_total_gb": disk_total_gb,
        "host_disk_free_gb": disk_free_gb,
        "allocated_ram_mb": allocated_ram_mb,
        "allocated_cpu_cores": allocated_cores,
        "allocated_disk_gb": allocated_disk_gb,
        "total_instances": len(instances),
        "running_instances": running_count,
        "total_users": len(users),
        "active_users": sum(1 for u in users if u.get("is_active")),
        "multi_user": settings.multi_user,
    }


# --- Admin Users CRUD ---
@router.get("/api/admin/users")
async def admin_list_users(admin: Dict[str, Any] = Depends(require_admin)):
    _ensure_multi_user_enabled()
    return {"users": [_sanitize_user(u) for u in db.list_users()]}


@router.post("/api/admin/users", status_code=status.HTTP_201_CREATED)
async def admin_create_user(req: CreateUserRequest, admin: Dict[str, Any] = Depends(require_admin)):
    _ensure_multi_user_enabled()
    username = req.username.strip()
    if not _USERNAME_RE.match(username):
        raise HTTPException(
            status_code=400,
            detail="El nombre de usuario debe tener entre 3 y 32 caracteres (letras, números, ., _, -).",
        )
    if req.role not in ("admin", "client"):
        raise HTTPException(status_code=400, detail="Rol inválido (debe ser 'admin' o 'client').")
    if db.get_user_by_username(username):
        raise HTTPException(status_code=409, detail=f"El usuario '{username}' ya existe.")
    created = db.create_user(
        username=username,
        password=req.password,
        role=req.role,
        notes=req.notes.strip(),
        is_active=req.is_active,
    )
    return {"status": "created", "user": _sanitize_user(created)}


@router.put("/api/admin/users/{user_id}")
async def admin_update_user(user_id: int, req: UpdateUserRequest, admin: Dict[str, Any] = Depends(require_admin)):
    _ensure_multi_user_enabled()
    existing = db.get_user_by_id(user_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Usuario no encontrado.")
    if req.role is not None and req.role not in ("admin", "client"):
        raise HTTPException(status_code=400, detail="Rol inválido.")
    if int(admin["id"]) == user_id:
        if req.is_active is False:
            raise HTTPException(status_code=400, detail="No puedes desactivar tu propia cuenta.")
        if req.role == "client":
            raise HTTPException(status_code=400, detail="No puedes quitar el rol de administrador a tu propia cuenta.")
    updated = db.update_user(
        user_id,
        role=req.role,
        is_active=req.is_active,
        notes=req.notes.strip() if req.notes is not None else None,
        password=req.password,
    )
    return {"status": "updated", "user": _sanitize_user(updated)}  # type: ignore


@router.delete("/api/admin/users/{user_id}")
async def admin_delete_user(user_id: int, admin: Dict[str, Any] = Depends(require_admin)):
    _ensure_multi_user_enabled()
    if int(admin["id"]) == user_id:
        raise HTTPException(status_code=400, detail="No puedes eliminar tu propia cuenta.")
    existing = db.get_user_by_id(user_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Usuario no encontrado.")
    owned = db.list_instances(owner_id=user_id)
    if owned:
        raise HTTPException(
            status_code=409,
            detail=f"El usuario aún posee {len(owned)} instancia(s). Reasígnalas o elimínalas antes de borrar el usuario.",
        )
    db.delete_user(user_id)
    return {"status": "deleted", "user_id": user_id}


# --- Admin Instances CRUD ---
@router.get("/api/admin/instances")
async def admin_list_instances(admin: Dict[str, Any] = Depends(require_admin)):
    return {"instances": [_format_instance_summary(r) for r in db.list_instances()]}


@router.post("/api/admin/instances", status_code=status.HTTP_201_CREATED)
async def admin_create_instance(req: CreateInstanceRequest, admin: Dict[str, Any] = Depends(require_admin)):
    inst_id = (req.id or "").strip().lower() or _slugify_id(req.name)
    if inst_id in ("default", "admin", "all") or not _SLUG_RE.match(inst_id):
        raise HTTPException(
            status_code=400,
            detail="ID de instancia inválido (usa 2-32 caracteres: a-z, 0-9, -, _; no puede ser 'default').",
        )
    if db.get_instance(inst_id):
        raise HTTPException(status_code=409, detail=f"Ya existe una instancia con ID '{inst_id}'.")

    if not settings.multi_user:
        if req.owner_id is not None and int(req.owner_id) != int(admin["id"]):
            raise HTTPException(
                status_code=403,
                detail="El modo multi-usuario no está habilitado (MULTI_USER=false); las instancias pertenecen al administrador.",
            )
        owner_id = int(admin["id"])
    else:
        owner_id = req.owner_id if req.owner_id is not None else int(admin["id"])
    owner = db.get_user_by_id(owner_id)
    if not owner:
        raise HTTPException(status_code=404, detail="Usuario propietario no encontrado.")

    existing_ports = {int(i["mc_port"]) for i in db.list_instances() if i.get("mc_port")}
    if req.mc_port is not None:
        if req.mc_port in existing_ports:
            raise HTTPException(status_code=409, detail=f"El puerto {req.mc_port} ya está asignado a otra instancia.")
        mc_port = req.mc_port
    else:
        mc_port = 25565
        while mc_port in existing_ports and mc_port < 65535:
            mc_port += 1

    settings.instances_dir.mkdir(parents=True, exist_ok=True)
    inst_root = (settings.instances_dir / inst_id).resolve()
    data_dir = inst_root / "data"
    backups_dir = inst_root / "backups"
    data_dir.mkdir(parents=True, exist_ok=True)
    backups_dir.mkdir(parents=True, exist_ok=True)

    cfg = build_default_runtime_config(settings.session_timeout_minutes)
    cfg["server_name"] = req.name.strip()
    cfg["max_ram"] = _format_ram_str(req.max_ram_mb)
    cfg["min_ram"] = _format_ram_str(min(1024, req.max_ram_mb))
    cfg["cpu_cores"] = req.max_cpu_cores
    cfg["disk_limit_gb"] = req.max_disk_gb
    cfg["backup_max_count"] = req.max_backups

    created = db.create_instance(
        instance_id=inst_id,
        name=req.name.strip(),
        owner_id=owner_id,
        data_dir=str(data_dir),
        backups_dir=str(backups_dir),
        mc_port=mc_port,
        display_address=req.display_address.strip(),
        web_url=req.web_url.strip(),
        max_ram_mb=req.max_ram_mb,
        max_cpu_cores=req.max_cpu_cores,
        max_disk_gb=req.max_disk_gb,
        max_backups=req.max_backups,
        suspended=False,
        runtime_config=cfg,
    )

    rt = instance_registry.get(inst_id)
    with instance_scope(inst_id):
        rt.metrics_manager.start()
        rt.task_scheduler.start_loop()

    return {"status": "created", "instance": _format_instance_summary(created)}


@router.put("/api/admin/instances/{instance_id}")
async def admin_update_instance(
    instance_id: str,
    req: UpdateInstanceRequest,
    admin: Dict[str, Any] = Depends(require_admin),
):
    existing = db.get_instance(instance_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Instancia no encontrada.")

    updates: Dict[str, Any] = {}
    if req.name is not None:
        updates["name"] = req.name.strip()
    if req.owner_id is not None:
        if not settings.multi_user and int(req.owner_id) != int(admin["id"]):
            raise HTTPException(status_code=403, detail="El modo multi-usuario no está habilitado (MULTI_USER=false).")
        if not db.get_user_by_id(req.owner_id):
            raise HTTPException(status_code=404, detail="Usuario propietario no encontrado.")
        updates["owner_id"] = req.owner_id
    if req.mc_port is not None:
        for other in db.list_instances():
            if other["id"] != instance_id and int(other.get("mc_port", 0)) == req.mc_port:
                raise HTTPException(status_code=409, detail=f"El puerto {req.mc_port} ya está en uso por '{other['name']}'.")
        updates["mc_port"] = req.mc_port
    if req.display_address is not None:
        updates["display_address"] = req.display_address.strip()
    if req.web_url is not None:
        updates["web_url"] = req.web_url.strip()
    if req.max_ram_mb is not None:
        updates["max_ram_mb"] = req.max_ram_mb
    if req.max_cpu_cores is not None:
        updates["max_cpu_cores"] = req.max_cpu_cores
    if req.max_disk_gb is not None:
        updates["max_disk_gb"] = req.max_disk_gb
    if req.max_backups is not None:
        updates["max_backups"] = req.max_backups
    if req.suspended is not None:
        updates["suspended"] = req.suspended

    updated = db.update_instance(instance_id, **updates)
    if not updated:
        raise HTTPException(status_code=404, detail="Instancia no encontrada.")
    if req.mc_port is not None:
        prop_path = Path(updated["data_dir"]) / "server.properties"
        if prop_path.is_file():
            update_server_properties_port(prop_path, req.mc_port)

    # Clamp runtime_config to updated quotas
    cfg = db.get_instance_runtime_config(instance_id)
    if cfg:
        if req.max_ram_mb is not None and _parse_ram_mb(cfg.get("max_ram", "2G")) > req.max_ram_mb:
            cfg["max_ram"] = _format_ram_str(req.max_ram_mb)
        if req.max_ram_mb is not None and _parse_ram_mb(cfg.get("min_ram", "1G")) > req.max_ram_mb:
            cfg["min_ram"] = _format_ram_str(req.max_ram_mb)
        if req.max_cpu_cores is not None and int(cfg.get("cpu_cores", 2) or 2) > req.max_cpu_cores:
            cfg["cpu_cores"] = req.max_cpu_cores
        if req.max_disk_gb is not None and req.max_disk_gb > 0:
            cur_disk = float(cfg.get("disk_limit_gb", 10.0) or 0)
            if cur_disk <= 0 or cur_disk > req.max_disk_gb:
                cfg["disk_limit_gb"] = req.max_disk_gb
        if req.max_backups is not None and int(cfg.get("backup_max_count", 5) or 5) > req.max_backups:
            cfg["backup_max_count"] = req.max_backups
        db.save_instance_runtime_config(instance_id, cfg)
        instance_registry.register_or_reload(instance_id)

    if req.suspended is True:
        rt = instance_registry.get(instance_id)
        try:
            with instance_scope(instance_id):
                if rt.process_manager.get_status() != "OFFLINE":
                    await rt.process_manager.stop_server()
        except Exception:
            pass

    return {"status": "updated", "instance": _format_instance_summary(updated)}


@router.post("/api/admin/instances/{instance_id}/suspend")
async def admin_suspend_instance(
    instance_id: str,
    req: Optional[SuspendRequest] = None,
    admin: Dict[str, Any] = Depends(require_admin),
):
    existing = db.get_instance(instance_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Instancia no encontrada.")
    new_state = (not bool(existing.get("suspended", 0))) if (req is None or req.suspended is None) else bool(req.suspended)
    updated = db.update_instance(instance_id, suspended=new_state)
    if new_state:
        rt = instance_registry.get(instance_id)
        try:
            with instance_scope(instance_id):
                if rt.process_manager.get_status() != "OFFLINE":
                    await rt.process_manager.stop_server()
        except Exception:
            pass
    return {"status": "updated", "suspended": new_state, "instance": _format_instance_summary(updated)}  # type: ignore


@router.delete("/api/admin/instances/{instance_id}")
async def admin_delete_instance(
    instance_id: str,
    delete_files: bool = Query(default=False),
    admin: Dict[str, Any] = Depends(require_admin),
):
    if instance_id == "default":
        raise HTTPException(status_code=400, detail="No se puede eliminar la instancia principal ('default').")
    existing = db.get_instance(instance_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Instancia no encontrada.")

    rt = instance_registry.get(instance_id)
    try:
        with instance_scope(instance_id):
            if rt.process_manager.get_status() != "OFFLINE":
                await rt.process_manager.stop_server()
    except Exception:
        pass

    instance_registry.remove(instance_id)
    db.delete_instance(instance_id)

    if delete_files:
        for path_str in (existing.get("data_dir"), existing.get("backups_dir")):
            if path_str:
                p = Path(path_str).resolve()
                if p.exists() and settings.instances_dir.resolve() in p.parents:
                    shutil.rmtree(p, ignore_errors=True)
        inst_parent = (settings.instances_dir / instance_id).resolve()
        if inst_parent.exists() and inst_parent.parent == settings.instances_dir.resolve():
            shutil.rmtree(inst_parent, ignore_errors=True)

    return {"status": "deleted", "instance_id": instance_id, "deleted_files": delete_files}


# --- Playit.gg & Network Telemetry Endpoints ---
class PlayitConfigRequest(BaseModel):
    enabled: bool = True
    secret_key: Optional[str] = None
    clear_secret: bool = False


class PlayitActionRequest(BaseModel):
    action: str


@router.get("/api/playit/status")
async def get_playit_status(user: Dict[str, Any] = Depends(get_current_user_info)):
    inst_id = get_current_instance_id()
    inst = db.get_instance(inst_id)
    mc_port = int(inst["mc_port"]) if inst and inst.get("mc_port") else None
    display_address = (inst.get("display_address", "") if inst else "") or ""

    allowed_ports = None
    if user.get("role") != "admin":
        owned = db.list_instances(owner_id=int(user["id"]))
        allowed_ports = {int(i["mc_port"]) for i in owned if i.get("mc_port")}

    payload = playit_manager.get_status_payload(
        include_admin_details=False,
        allowed_ports=allowed_ports,
        mc_port=mc_port,
    )
    payload["display_address"] = display_address
    payload["tunnel_ping"] = playit_manager.get_cached_ping(display_address) if display_address else None
    return payload


@router.post("/api/playit/ping")
async def ping_playit_tunnel(user: Dict[str, Any] = Depends(get_current_user_info)):
    inst_id = get_current_instance_id()
    inst = db.get_instance(inst_id)
    display_address = (inst.get("display_address", "") if inst else "") or ""
    if not display_address:
        return {"address": "", "reachable": False, "latency_ms": None}
    return await playit_manager.ping_address(display_address, force=True)


@router.get("/api/admin/playit")
async def admin_get_playit(admin: Dict[str, Any] = Depends(require_admin)):
    inst = db.get_instance(get_current_instance_id())
    mc_port = int(inst["mc_port"]) if inst and inst.get("mc_port") else None
    return playit_manager.get_status_payload(include_admin_details=True, mc_port=mc_port)


@router.post("/api/admin/playit/config")
async def admin_configure_playit(req: PlayitConfigRequest, admin: Dict[str, Any] = Depends(require_admin)):
    playit_manager.configure(
        enabled=req.enabled,
        secret_key=req.secret_key,
        clear_secret=req.clear_secret,
    )
    if req.enabled:
        await playit_manager.restart()
    else:
        await playit_manager.stop()
    return {"status": "saved", "playit": playit_manager.get_status_payload(include_admin_details=True)}


@router.post("/api/admin/playit/action")
async def admin_playit_action(req: PlayitActionRequest, admin: Dict[str, Any] = Depends(require_admin)):
    act = (req.action or "").strip().lower()
    if act == "start":
        res = await playit_manager.start()
        return {"result": res, "playit": playit_manager.get_status_payload(include_admin_details=True)}
    if act == "stop":
        await playit_manager.stop()
        return {"result": {"status": "stopped"}, "playit": playit_manager.get_status_payload(include_admin_details=True)}
    if act == "restart":
        res = await playit_manager.restart()
        return {"result": res, "playit": playit_manager.get_status_payload(include_admin_details=True)}
    if act == "sync_addresses":
        updated = playit_manager.sync_tunnels_to_instances(overwrite=True)
        return {"result": {"updated_instances": updated}, "playit": playit_manager.get_status_payload(include_admin_details=True)}
    raise HTTPException(status_code=400, detail="Acción Playit inválida.")
