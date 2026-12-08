import calendar
import json
import os
import re
import secrets
import shutil
import tempfile
import unicodedata
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

import psutil
from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

from app.config import settings, build_default_runtime_config
from app.core import admin_notifications, mailer
from app.core.billing_lifecycle import billing_lifecycle
from app.core.database import db
from app.core.instance_context import instance_scope
from app.core.instance_registry import instance_registry
from app.core.network_monitor import network_monitor
from app.core.security import get_current_user_info, require_admin
from app.core.server_properties import update_server_properties_port

router = APIRouter(tags=["admin"])

_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,31}$")
_USERNAME_RE = re.compile(r"^[A-Za-z0-9_.-]{3,32}$")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_BILLING_TYPES = {"free", "one_time", "recurring"}
_BILLING_CYCLES = {"none", "monthly", "quarterly", "semiannual", "annual", "yearly", "custom"}
_BILLING_STATUSES = {"active", "pending", "overdue", "free"}
_CYCLE_MONTHS = {
    "monthly": 1,
    "quarterly": 3,
    "semiannual": 6,
    "annual": 12,
    "yearly": 12,
}


def _add_billing_cycle(base: date, cycle: str) -> Optional[date]:
    months = _CYCLE_MONTHS.get((cycle or "").strip().lower())
    if not months:
        return None
    total_months = (base.month - 1) + months
    target_year = base.year + (total_months // 12)
    target_month = (total_months % 12) + 1
    max_day = calendar.monthrange(target_year, target_month)[1]
    return date(target_year, target_month, min(base.day, max_day))


def _compute_billing_state(row: Dict[str, Any], today: Optional[date] = None) -> Dict[str, Any]:
    ref_today = today or date.today()
    b_type = (row.get("billing_type") or "recurring").strip() or "recurring"
    b_status = (row.get("billing_status") or "active").strip() or "active"
    raw_due = (row.get("next_billing_date") or "").strip()

    days_remaining: Optional[int] = None
    if b_type == "recurring" and raw_due and _DATE_RE.match(raw_due):
        try:
            due_date = date.fromisoformat(raw_due)
            days_remaining = (due_date - ref_today).days
        except ValueError:
            days_remaining = None

    if b_type == "free" or b_status == "free":
        urgency = "free"
    elif b_type == "one_time":
        urgency = "one_time"
    elif b_status == "overdue" or (days_remaining is not None and days_remaining < 0):
        urgency = "overdue"
    elif days_remaining is not None and 0 <= days_remaining <= 5:
        urgency = "expiring_soon"
    elif b_status == "pending":
        urgency = "pending"
    else:
        urgency = "ok"

    return {
        "days_remaining": days_remaining,
        "urgency": urgency,
    }


def _generate_username_from_full_name(full_name: str) -> str:
    normalized = unicodedata.normalize("NFKD", full_name or "").encode("ascii", "ignore").decode("ascii").lower()
    words = re.findall(r"[a-z0-9]+", normalized)
    if len(words) >= 2:
        base = f"{words[0]}.{words[-1]}"
    elif len(words) == 1:
        base = words[0]
    else:
        base = "cliente"
    if len(base) < 3:
        base = f"{base}_mc"
    base = base[:26]
    candidate = base
    suffix = 2
    while db.get_user_by_username(candidate):
        suffix_str = str(suffix)
        candidate = f"{base[:32 - len(suffix_str)]}{suffix_str}"
        suffix += 1
    return candidate


def _validate_user_profile_fields(
    *,
    email: Optional[str] = None,
    billing_cycle: Optional[str] = None,
    billing_status: Optional[str] = None,
    billing_amount: Optional[float] = None,
    next_billing_date: Optional[str] = None,
) -> None:
    if email is not None and email.strip() and not _EMAIL_RE.match(email.strip()):
        raise HTTPException(status_code=400, detail="El correo electrónico no tiene un formato válido.")
    if billing_cycle is not None and billing_cycle not in _BILLING_CYCLES:
        raise HTTPException(status_code=400, detail="Ciclo de facturación inválido.")
    if billing_status is not None and billing_status not in _BILLING_STATUSES:
        raise HTTPException(status_code=400, detail="Estado de facturación inválido.")
    if billing_amount is not None and float(billing_amount) < 0:
        raise HTTPException(status_code=400, detail="El monto de facturación no puede ser negativo.")
    if next_billing_date is not None and next_billing_date.strip() and not _DATE_RE.match(next_billing_date.strip()):
        raise HTTPException(status_code=400, detail="La próxima fecha de cobro debe tener formato YYYY-MM-DD.")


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
    out.pop("totp_secret_enc", None)
    out.pop("totp_backup_codes_json", None)
    out.pop("totp_last_step", None)
    out["totp_enabled"] = bool(out.get("totp_enabled", 0))
    out["is_active"] = bool(out.get("is_active", 1))
    return out


def _format_instance_summary(row: Dict[str, Any]) -> Dict[str, Any]:
    inst_id = row["id"]
    rt = instance_registry.get(inst_id)
    live_status = "OFFLINE"
    disk_quota_exceeded = False
    try:
        with instance_scope(inst_id):
            live_status = rt.process_manager.get_status()
            disk_quota_exceeded = bool(rt.process_manager.is_disk_quota_exceeded())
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
        "server_edition": (row.get("server_edition") or "java").strip().lower() or "java",
        "bedrock_port": int(row["bedrock_port"]) if row.get("bedrock_port") else None,
        "display_address": row.get("display_address", "") or "",
        "bedrock_display_address": row.get("bedrock_display_address", "") or "",
        "web_url": row.get("web_url", "") or "",
        "max_ram_mb": int(row.get("max_ram_mb", 2048)),
        "max_cpu_cores": int(row.get("max_cpu_cores", 2)),
        "max_disk_gb": float(row.get("max_disk_gb", 10.0)),
        "max_backups": int(row.get("max_backups", 5)),
        "suspended": bool(row.get("suspended", 0)),
        "disk_quota_exceeded": disk_quota_exceeded,
        "status": live_status,
        "server_type": cfg.get("server_type", "paper"),
        "server_version": cfg.get("server_version", ""),
        "plan_id": row.get("plan_id", "") or "",
        "plan_name": row.get("plan_name", "") or "",
        "billing_type": row.get("billing_type", "recurring") or "recurring",
        "billing_cycle": row.get("billing_cycle", "monthly") or "monthly",
        "billing_amount": float(row.get("billing_amount") or 0.0),
        "billing_currency": row.get("billing_currency", "USD") or "USD",
        "next_billing_date": row.get("next_billing_date", "") or "",
        "billing_status": row.get("billing_status", "active") or "active",
        "created_at": row.get("created_at", ""),
    }


# --- Pydantic Models ---
class CreateUserRequest(BaseModel):
    username: str
    password: str = Field(min_length=6, max_length=128)
    role: str = "client"
    notes: str = ""
    is_active: bool = True
    full_name: str = ""
    email: str = ""
    phone: str = ""
    billing_cycle: str = "none"
    billing_amount: float = Field(default=0.0, ge=0.0, le=1000000.0)
    billing_currency: str = Field(default="USD", max_length=10)
    next_billing_date: str = ""
    billing_status: str = "active"


def _is_env_root_admin_row(row: Dict[str, Any]) -> bool:
    return (
        row.get("role") == "admin"
        and str(row.get("username", "")).strip().lower() == str(getattr(settings, "admin_user", "admin")).strip().lower()
        and bool(settings.admin_password)
    )


class UpdateUserRequest(BaseModel):
    username: Optional[str] = None
    role: Optional[str] = None
    is_active: Optional[bool] = None
    notes: Optional[str] = None
    password: Optional[str] = Field(default=None, min_length=6, max_length=128)
    full_name: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    billing_cycle: Optional[str] = None
    billing_amount: Optional[float] = Field(default=None, ge=0.0, le=1000000.0)
    billing_currency: Optional[str] = Field(default=None, max_length=10)
    next_billing_date: Optional[str] = None
    billing_status: Optional[str] = None


class ResetUserPasswordRequest(BaseModel):
    new_password: Optional[str] = Field(default=None, min_length=6, max_length=128)
    send_email: bool = False


class ResendWelcomeRequest(BaseModel):
    reset_password: bool = False
    temporary_password: Optional[str] = Field(default=None, min_length=6, max_length=128)


_SERVER_EDITIONS = {"java", "bedrock", "geyser"}


class CreateInstanceRequest(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    id: Optional[str] = None
    owner_id: Optional[int] = None
    server_edition: Optional[str] = None
    mc_port: Optional[int] = Field(default=None, ge=1024, le=65535)
    bedrock_port: Optional[int] = Field(default=None, ge=1024, le=65535)
    display_address: str = ""
    bedrock_display_address: str = ""
    web_url: str = ""
    max_ram_mb: int = Field(default=2048, ge=512, le=262144)
    max_cpu_cores: int = Field(default=2, ge=1, le=128)
    max_disk_gb: float = Field(default=10.0, ge=0.0, le=10000.0)
    max_backups: int = Field(default=5, ge=1, le=200)
    plan_id: str = ""
    plan_name: str = ""
    billing_type: str = "recurring"
    billing_cycle: str = "monthly"
    billing_amount: float = Field(default=0.0, ge=0.0, le=1000000.0)
    billing_currency: str = Field(default="USD", max_length=10)
    next_billing_date: str = ""
    billing_status: str = "active"
    send_welcome_email: bool = False
    reset_client_password: bool = False
    client_temp_password: Optional[str] = Field(default=None, min_length=6, max_length=128)
    new_client_full_name: str = ""
    new_client_email: str = ""
    new_client_phone: str = ""


class UpdateInstanceRequest(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=64)
    owner_id: Optional[int] = None
    server_edition: Optional[str] = None
    mc_port: Optional[int] = Field(default=None, ge=1024, le=65535)
    bedrock_port: Optional[int] = Field(default=None, ge=1024, le=65535)
    display_address: Optional[str] = None
    bedrock_display_address: Optional[str] = None
    web_url: Optional[str] = None
    max_ram_mb: Optional[int] = Field(default=None, ge=512, le=262144)
    max_cpu_cores: Optional[int] = Field(default=None, ge=1, le=128)
    max_disk_gb: Optional[float] = Field(default=None, ge=0.0, le=10000.0)
    max_backups: Optional[int] = Field(default=None, ge=1, le=200)
    suspended: Optional[bool] = None
    plan_id: Optional[str] = None
    plan_name: Optional[str] = None
    billing_type: Optional[str] = None
    billing_cycle: Optional[str] = None
    billing_amount: Optional[float] = Field(default=None, ge=0.0, le=1000000.0)
    billing_currency: Optional[str] = Field(default=None, max_length=10)
    next_billing_date: Optional[str] = None
    billing_status: Optional[str] = None


class PlanRequest(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    description: str = ""
    server_edition: str = "java"
    max_ram_mb: int = Field(default=2048, ge=512, le=262144)
    max_cpu_cores: int = Field(default=2, ge=1, le=128)
    max_disk_gb: float = Field(default=10.0, ge=0.0, le=10000.0)
    max_backups: int = Field(default=5, ge=1, le=200)
    billing_type: str = "recurring"
    billing_cycle: str = "monthly"
    price: float = Field(default=0.0, ge=0.0, le=1000000.0)
    currency: str = Field(default="USD", max_length=10)
    is_active: bool = True


class PlanUpdateRequest(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=64)
    description: Optional[str] = None
    server_edition: Optional[str] = None
    max_ram_mb: Optional[int] = Field(default=None, ge=512, le=262144)
    max_cpu_cores: Optional[int] = Field(default=None, ge=1, le=128)
    max_disk_gb: Optional[float] = Field(default=None, ge=0.0, le=10000.0)
    max_backups: Optional[int] = Field(default=None, ge=1, le=200)
    billing_type: Optional[str] = None
    billing_cycle: Optional[str] = None
    price: Optional[float] = Field(default=None, ge=0.0, le=1000000.0)
    currency: Optional[str] = Field(default=None, max_length=10)
    is_active: Optional[bool] = None


class SmtpConfigRequest(BaseModel):
    enabled: bool = False
    host: str = ""
    port: int = Field(default=587, ge=1, le=65535)
    username: str = ""
    password: Optional[str] = None
    from_addr: str = ""
    from_name: str = "Dockraft"
    use_tls: bool = True
    panel_url: str = ""
    support_contact: str = ""


class SmtpTestRequest(BaseModel):
    to_addr: str
    enabled: Optional[bool] = None
    host: Optional[str] = None
    port: Optional[int] = Field(default=None, ge=1, le=65535)
    username: Optional[str] = None
    password: Optional[str] = None
    from_addr: Optional[str] = None
    from_name: Optional[str] = None
    use_tls: Optional[bool] = None
    panel_url: Optional[str] = None
    support_contact: Optional[str] = None


class SuspendRequest(BaseModel):
    suspended: Optional[bool] = None


# --- Accessible Instances Endpoint (Admin + Client) ---
@router.get("/api/instances")
async def list_accessible_instances(user: Dict[str, Any] = Depends(get_current_user_info)):
    """Returns instances the authenticated user can access."""
    from app.core.database import VALID_INSTANCE_PERMISSIONS
    is_admin = user.get("role") == "admin"
    if is_admin:
        rows = db.list_instances()
    else:
        rows = db.list_instances_for_user(int(user["id"]))

    result = []
    for r in rows:
        item = _format_instance_summary(r)
        acc_role = "admin" if is_admin else (r.get("access_role") or "owner")
        item["access_role"] = acc_role
        item["permissions"] = (
            list(VALID_INSTANCE_PERMISSIONS)
            if acc_role in ("admin", "owner")
            else list(r.get("permissions") or [])
        )
        if acc_role == "member":
            item["billing_amount"] = 0.0
            item["billing_status"] = ""
            item["next_billing_date"] = ""
            item["plan_name"] = ""
        result.append(item)
    return {"instances": result}


# --- Admin Overview ---
def _validate_panel_resource_budget(
    *,
    new_ram_mb: int,
    new_cpu_cores: int,
    new_disk_gb: float,
    exclude_instance_id: Optional[str] = None,
) -> None:
    """Enforces DOCKRAFT_MAX_RAM_GB, DOCKRAFT_MAX_CPU_CORES and DOCKRAFT_MAX_DISK_GB when configured (> 0)."""
    if not settings.has_panel_resource_budget():
        return
    others = [i for i in db.list_instances() if i["id"] != exclude_instance_id]
    if settings.panel_max_ram_gb > 0:
        limit_mb = int(round(settings.panel_max_ram_gb * 1024.0))
        used_mb = sum(int(i.get("max_ram_mb", 0) or 0) for i in others)
        if used_mb + int(new_ram_mb) > limit_mb:
            avail_mb = max(0, limit_mb - used_mb)
            raise HTTPException(
                status_code=400,
                detail=(
                    f"La RAM asignada ({new_ram_mb} MB) excede el presupuesto disponible de Dockraft "
                    f"({avail_mb} MB libres de {limit_mb} MB — DOCKRAFT_MAX_RAM_GB={settings.panel_max_ram_gb:g})."
                ),
            )
    if settings.panel_max_cpu_cores > 0:
        limit_cpu = int(settings.panel_max_cpu_cores)
        if int(new_cpu_cores) > limit_cpu:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Los núcleos CPU ({new_cpu_cores}) superan el límite configurado para Dockraft "
                    f"({limit_cpu} vCPU — DOCKRAFT_MAX_CPU_CORES={limit_cpu})."
                ),
            )
    if settings.panel_max_disk_gb > 0:
        limit_disk = float(settings.panel_max_disk_gb)
        used_disk = sum(float(i.get("max_disk_gb", 0.0) or 0.0) for i in others)
        if used_disk + float(new_disk_gb) > limit_disk + 1e-6:
            avail_disk = max(0.0, round(limit_disk - used_disk, 1))
            raise HTTPException(
                status_code=400,
                detail=(
                    f"La cuota de disco ({new_disk_gb:g} GB) excede el presupuesto disponible de Dockraft "
                    f"({avail_disk:g} GB libres de {limit_disk:g} GB — DOCKRAFT_MAX_DISK_GB={limit_disk:g})."
                ),
            )


def _collect_used_ports(
    instances: List[Dict[str, Any]], exclude_id: str = ""
) -> Dict[int, Dict[str, str]]:
    """Maps every occupied port (primary mc_port + secondary bedrock_port) to its owning instance."""
    used: Dict[int, Dict[str, str]] = {}
    for inst in instances:
        iid = str(inst.get("id", ""))
        if exclude_id and iid == exclude_id:
            continue
        owner_info = {"id": iid, "name": str(inst.get("name") or iid)}
        if inst.get("mc_port"):
            used[int(inst["mc_port"])] = owner_info
        if inst.get("bedrock_port"):
            used[int(inst["bedrock_port"])] = owner_info
    return used


def _pick_free_port(pool: List[int], used: Dict[int, Any], *, step: int = 1, fallback_start: int = 25565) -> int:
    """Returns the first free port from pool (checking port+1 when step=2), or falls back."""
    for p in pool:
        if p in used:
            continue
        if step == 2 and (p + 1) in used:
            continue
        return p
    cand = (max(pool) + step) if pool else fallback_start
    while (cand in used or (step == 2 and (cand + 1) in used)) and cand < 65535:
        cand += step
    return cand


def _build_port_pool(instances: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Builds Java/Bedrock port pool availability from MC_JAVA_PORTS / MC_BEDROCK_PORTS."""
    used_by_port = _collect_used_ports(instances)

    java_entries = []
    for p in settings.get_java_port_pool():
        owner = used_by_port.get(p)
        java_entries.append({
            "port": p,
            "in_use": owner is not None,
            "used_by_id": owner["id"] if owner else None,
            "used_by_name": owner["name"] if owner else None,
        })

    bedrock_entries = []
    for p in settings.get_bedrock_port_pool():
        v6 = p + 1
        owner = used_by_port.get(p) or used_by_port.get(v6)
        bedrock_entries.append({
            "port": p,
            "ipv6_port": v6,
            "in_use": owner is not None,
            "used_by_id": owner["id"] if owner else None,
            "used_by_name": owner["name"] if owner else None,
        })

    return {
        "java_spec": settings.mc_java_ports_spec,
        "bedrock_spec": settings.mc_bedrock_ports_spec,
        "java": java_entries,
        "bedrock": bedrock_entries,
    }


@router.get("/api/admin/overview")
async def admin_overview(admin: Dict[str, Any] = Depends(require_admin)):
    mem = psutil.virtual_memory()
    raw_host_ram_mb = round(mem.total / (1024 * 1024), 1)
    raw_cpu_count = psutil.cpu_count() or 1
    try:
        disk = shutil.disk_usage(settings.instances_dir if settings.instances_dir.exists() else settings._default_data_dir)
        raw_disk_total_gb = round(disk.total / (1024 ** 3), 1)
        disk_free_gb = round(disk.free / (1024 ** 3), 1)
    except Exception:
        raw_disk_total_gb = 0.0
        disk_free_gb = 0.0

    panel_ram_total_mb = settings.get_panel_ram_limit_mb(raw_host_ram_mb)
    panel_cpu_cores = settings.get_panel_cpu_limit_cores(raw_cpu_count)
    panel_disk_total_gb = settings.get_panel_disk_limit_gb(raw_disk_total_gb)

    instances = db.list_instances()
    users = db.list_users()
    allocated_ram_mb = sum(int(i.get("max_ram_mb", 0)) for i in instances)
    allocated_cores = sum(int(i.get("max_cpu_cores", 0)) for i in instances)
    allocated_disk_gb = round(sum(float(i.get("max_disk_gb", 0.0)) for i in instances), 1)
    running_count = 0
    app_ram_used_mb = 0.0
    weighted_cpu_cores = 0.0
    try:
        app_ram_used_mb += float(psutil.Process().memory_info().rss) / (1024.0 * 1024.0)
    except Exception:
        pass
    for i in instances:
        try:
            with instance_scope(i["id"]):
                st = instance_registry.get(i["id"]).process_manager.get_stats()
                if st.get("status", "OFFLINE") != "OFFLINE":
                    running_count += 1
                    app_ram_used_mb += float(st.get("memory_mb", 0.0) or 0.0)
                    scpu = float(st.get("cpu_percent", 0.0) or 0.0)
                    scores = max(1, int(i.get("max_cpu_cores", 1) or 1))
                    weighted_cpu_cores += (scpu / 100.0) * scores
        except Exception:
            pass

    app_ram_used_mb = round(app_ram_used_mb, 1)
    app_ram_used_pct = round(min(100.0, (app_ram_used_mb / panel_ram_total_mb) * 100.0), 1) if panel_ram_total_mb > 0 else 0.0
    app_cpu_pct = round(min(100.0, (weighted_cpu_cores / max(1, panel_cpu_cores)) * 100.0), 1)
    effective_ram_avail_mb = round(max(0.0, panel_ram_total_mb - app_ram_used_mb), 1)
    effective_disk_free_gb = round(min(disk_free_gb, max(0.0, panel_disk_total_gb - allocated_disk_gb)), 1) if settings.panel_max_disk_gb > 0 else disk_free_gb

    return {
        "host_ram_total_mb": panel_ram_total_mb,
        "host_ram_available_mb": effective_ram_avail_mb,
        "host_ram_used_percent": app_ram_used_pct,
        "host_cpu_cores": panel_cpu_cores,
        "host_cpu_percent": app_cpu_pct,
        "host_disk_total_gb": panel_disk_total_gb,
        "host_disk_free_gb": effective_disk_free_gb,
        "panel_budget_active": settings.has_panel_resource_budget(),
        "allocated_ram_mb": allocated_ram_mb,
        "allocated_cpu_cores": allocated_cores,
        "allocated_disk_gb": allocated_disk_gb,
        "total_instances": len(instances),
        "running_instances": running_count,
        "total_users": len(users),
        "active_users": sum(1 for u in users if u.get("is_active")),
        "multi_user": settings.multi_user,
        "network": network_monitor.get_app_snapshot(),
        "port_pool": _build_port_pool(instances),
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
    _validate_user_profile_fields(
        email=req.email,
        billing_cycle=req.billing_cycle,
        billing_status=req.billing_status,
        billing_amount=req.billing_amount,
        next_billing_date=req.next_billing_date,
    )
    if db.get_user_by_username(username):
        raise HTTPException(status_code=409, detail=f"El usuario '{username}' ya existe.")
    created = db.create_user(
        username=username,
        password=req.password,
        role=req.role,
        notes=req.notes.strip(),
        is_active=req.is_active,
        full_name=req.full_name.strip(),
        email=req.email.strip(),
        phone=req.phone.strip(),
        billing_cycle=req.billing_cycle,
        billing_amount=req.billing_amount,
        billing_currency=(req.billing_currency or "USD").strip().upper(),
        next_billing_date=req.next_billing_date.strip(),
        billing_status=req.billing_status,
    )
    return {"status": "created", "user": _sanitize_user(created)}


@router.put("/api/admin/users/{user_id}")
async def admin_update_user(user_id: int, req: UpdateUserRequest, admin: Dict[str, Any] = Depends(require_admin)):
    _ensure_multi_user_enabled()
    existing = db.get_user_by_id(user_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Usuario no encontrado.")
    if existing.get("role") == "admin":
        raise HTTPException(status_code=400, detail="No puedes restablecer la contraseña de una cuenta de administrador.")
    clean_username: Optional[str] = None
    if req.username is not None:
        clean_username = req.username.strip()
        if not _USERNAME_RE.match(clean_username):
            raise HTTPException(
                status_code=400,
                detail="El nombre de usuario debe tener entre 3 y 32 caracteres (letras, números, ., _, -).",
            )
        if clean_username.lower() != str(existing.get("username", "")).lower():
            if _is_env_root_admin_row(existing):
                raise HTTPException(
                    status_code=400,
                    detail="No se puede cambiar el usuario del administrador principal definido en .env.",
                )
            other_user = db.get_user_by_username(clean_username)
            if other_user and int(other_user["id"]) != user_id:
                raise HTTPException(status_code=409, detail=f"El usuario '{clean_username}' ya existe.")
    if req.password and _is_env_root_admin_row(existing):
        raise HTTPException(
            status_code=400,
            detail="La contraseña del administrador principal se gestiona mediante ADMIN_PASSWORD en .env / docker-compose.yml.",
        )
    if req.role is not None and req.role not in ("admin", "client"):
        raise HTTPException(status_code=400, detail="Rol inválido.")
    _validate_user_profile_fields(
        email=req.email,
        billing_cycle=req.billing_cycle,
        billing_status=req.billing_status,
        billing_amount=req.billing_amount,
        next_billing_date=req.next_billing_date,
    )
    if existing.get("role") == "admin" and req.is_active is False:
        raise HTTPException(status_code=400, detail="No puedes desactivar una cuenta de administrador.")
    if int(admin["id"]) == user_id:
        if req.is_active is False:
            raise HTTPException(status_code=400, detail="No puedes desactivar tu propia cuenta.")
        if req.role == "client":
            raise HTTPException(status_code=400, detail="No puedes quitar el rol de administrador a tu propia cuenta.")
    updated = db.update_user(
        user_id,
        username=clean_username,
        role=req.role,
        is_active=req.is_active,
        notes=req.notes.strip() if req.notes is not None else None,
        password=req.password,
        full_name=req.full_name.strip() if req.full_name is not None else None,
        email=req.email.strip() if req.email is not None else None,
        phone=req.phone.strip() if req.phone is not None else None,
        billing_cycle=req.billing_cycle,
        billing_amount=req.billing_amount,
        billing_currency=req.billing_currency.strip().upper() if req.billing_currency is not None else None,
        next_billing_date=req.next_billing_date.strip() if req.next_billing_date is not None else None,
        billing_status=req.billing_status,
    )
    return {"status": "updated", "user": _sanitize_user(updated)}  # type: ignore


@router.post("/api/admin/users/{user_id}/reset-mfa")
async def admin_reset_user_mfa(user_id: int, admin: Dict[str, Any] = Depends(require_admin)):
    """Disables 2FA and removes all Passkeys for a locked-out user."""
    target = db.get_user_by_id(user_id)
    if not target:
        raise HTTPException(status_code=404, detail="Usuario no encontrado.")
    db.reset_user_mfa(user_id)
    try:
        from app.core.activity_manager import activity_manager
        activity_manager.log(
            category="security",
            action="MFA restablecido por admin",
            details=f"2FA y Passkeys eliminados para '{target.get('username')}'",
            user=str(admin.get("username", "admin")),
            status="warning",
        )
    except Exception:
        pass
    return {"status": "reset", "user_id": user_id}


@router.post("/api/admin/users/{user_id}/reset-password")
async def admin_reset_user_password(
    user_id: int,
    req: Optional[ResetUserPasswordRequest] = None,
    admin: Dict[str, Any] = Depends(require_admin),
):
    _ensure_multi_user_enabled()
    existing = db.get_user_by_id(user_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Usuario no encontrado.")
    if existing.get("role") == "admin":
        raise HTTPException(status_code=400, detail="No puedes restablecer la contraseña de una cuenta de administrador.")
    if _is_env_root_admin_row(existing):
        raise HTTPException(
            status_code=400,
            detail="La contraseña del administrador principal se gestiona mediante ADMIN_PASSWORD en .env / docker-compose.yml.",
        )
    final_pwd = (req.new_password if (req and req.new_password) else None) or f"Dk-{secrets.token_urlsafe(8)}"
    updated = db.update_user(user_id, password=final_pwd)
    email_sent = False
    email_error: Optional[str] = None
    if req and req.send_email:
        owner_email = (existing.get("email") or "").strip()
        smtp_cfg = db.get_smtp_config()
        if not owner_email:
            email_error = "El usuario no tiene correo electrónico registrado."
        elif not smtp_cfg.get("enabled") or not smtp_cfg.get("host"):
            email_error = "El envío SMTP global no está habilitado o configurado."
        else:
            try:
                await mailer.send_password_reset_email(
                    smtp_cfg,
                    to_addr=owner_email,
                    username=existing["username"],
                    full_name=existing.get("full_name") or "",
                    password_plain=final_pwd,
                )
                email_sent = True
            except Exception as exc:
                email_error = str(exc)
    return {
        "status": "reset",
        "user": _sanitize_user(updated),  # type: ignore
        "temporary_password": final_pwd,
        "email_sent": email_sent,
        "email_error": email_error,
    }


@router.delete("/api/admin/users/{user_id}")
async def admin_delete_user(user_id: int, admin: Dict[str, Any] = Depends(require_admin)):
    _ensure_multi_user_enabled()
    if int(admin["id"]) == user_id:
        raise HTTPException(status_code=400, detail="No puedes eliminar tu propia cuenta.")
    existing = db.get_user_by_id(user_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Usuario no encontrado.")
    if existing.get("role") == "admin":
        raise HTTPException(status_code=400, detail="No puedes restablecer la contraseña de una cuenta de administrador.")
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
    rows = db.list_instances()
    return {
        "instances": [_format_instance_summary(r) for r in rows],
        "port_pool": _build_port_pool(rows),
    }


@router.post("/api/admin/instances", status_code=status.HTTP_201_CREATED)
async def admin_create_instance(req: CreateInstanceRequest, admin: Dict[str, Any] = Depends(require_admin)):
    explicit_id = (req.id or "").strip().lower()
    if explicit_id:
        inst_id = explicit_id
        if inst_id in ("default", "admin", "all") or not _SLUG_RE.match(inst_id):
            raise HTTPException(
                status_code=400,
                detail="ID de instancia inválido (usa 2-32 caracteres: a-z, 0-9, -, _; no puede ser 'default').",
            )
        if db.get_instance(inst_id):
            raise HTTPException(status_code=409, detail=f"Ya existe una instancia con ID '{inst_id}'.")
    else:
        inst_id = f"srv-{secrets.token_hex(5)}"
        while db.get_instance(inst_id):
            inst_id = f"srv-{secrets.token_hex(5)}"

    inline_full_name = (req.new_client_full_name or "").strip()
    inline_email = (req.new_client_email or "").strip()
    inline_phone = (req.new_client_phone or "").strip()

    if inline_full_name:
        if not settings.multi_user:
            raise HTTPException(
                status_code=403,
                detail="El modo multi-usuario no está habilitado (MULTI_USER=false); las instancias pertenecen al administrador.",
            )
        if inline_email and not _EMAIL_RE.match(inline_email):
            raise HTTPException(status_code=400, detail="El correo electrónico del cliente no es válido.")
        owner = None
        owner_id = int(admin["id"])
    else:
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

    plan_id = (req.plan_id or "").strip()
    plan_name = (req.plan_name or "").strip()
    plan_currency = ""
    plan_edition = ""
    if plan_id:
        plan = db.get_plan(plan_id)
        if not plan:
            raise HTTPException(status_code=404, detail="Plan no encontrado.")
        if not plan_name:
            plan_name = plan.get("name", "")
        plan_currency = (plan.get("currency") or "").strip().upper()
        plan_edition = (plan.get("server_edition") or "").strip().lower()

    server_edition = (req.server_edition or plan_edition or "java").strip().lower()
    if server_edition not in _SERVER_EDITIONS:
        raise HTTPException(status_code=400, detail="Edición de servidor inválida (java, bedrock, geyser).")

    existing_by_port = _collect_used_ports(db.list_instances())
    if req.mc_port is not None:
        if req.mc_port in existing_by_port:
            other = existing_by_port[req.mc_port]
            raise HTTPException(status_code=409, detail=f"El puerto {req.mc_port} ya está en uso por '{other['name']}'.")
        mc_port = req.mc_port
    else:
        if server_edition == "bedrock":
            mc_port = _pick_free_port(settings.get_bedrock_port_pool(), existing_by_port, step=2, fallback_start=19132)
        else:
            mc_port = _pick_free_port(settings.get_java_port_pool(), existing_by_port, step=1, fallback_start=25565)

    bedrock_port: Optional[int] = None
    if server_edition == "geyser":
        used_with_primary = dict(existing_by_port)
        used_with_primary[mc_port] = {"id": inst_id, "name": req.name.strip()}
        if req.bedrock_port is not None:
            if req.bedrock_port == mc_port:
                raise HTTPException(status_code=400, detail="El puerto UDP de Bedrock/Geyser no puede coincidir con el puerto TCP de Java.")
            if req.bedrock_port in existing_by_port:
                other = existing_by_port[req.bedrock_port]
                raise HTTPException(status_code=409, detail=f"El puerto UDP {req.bedrock_port} ya está en uso por '{other['name']}'.")
            bedrock_port = req.bedrock_port
        else:
            bedrock_port = _pick_free_port(settings.get_bedrock_port_pool(), used_with_primary, step=2, fallback_start=19132)

    billing_type = (req.billing_type or "recurring").strip() or "recurring"
    if billing_type not in _BILLING_TYPES:
        raise HTTPException(status_code=400, detail="Tipo de cobro inválido (free, one_time, recurring).")
    _validate_user_profile_fields(
        billing_cycle=req.billing_cycle,
        billing_status=req.billing_status,
        billing_amount=req.billing_amount,
        next_billing_date=req.next_billing_date,
    )
    _validate_panel_resource_budget(
        new_ram_mb=req.max_ram_mb,
        new_cpu_cores=req.max_cpu_cores,
        new_disk_gb=req.max_disk_gb,
    )

    created_user: Optional[Dict[str, Any]] = None
    temp_pwd: Optional[str] = None
    if inline_full_name:
        gen_username = _generate_username_from_full_name(inline_full_name)
        temp_pwd = (req.client_temp_password or "").strip() or f"Dk-{secrets.token_urlsafe(8)}"
        created_user = db.create_user(
            username=gen_username,
            password=temp_pwd,
            role="client",
            full_name=inline_full_name,
            email=inline_email,
            phone=inline_phone,
        )
        owner = created_user
        owner_id = int(created_user["id"])
    elif req.reset_client_password and owner and owner.get("role") != "admin" and not _is_env_root_admin_row(owner):
        temp_pwd = (req.client_temp_password or "").strip() or f"Dk-{secrets.token_urlsafe(8)}"
        db.update_user(owner_id, password=temp_pwd)

    settings.instances_dir.mkdir(parents=True, exist_ok=True)
    settings._default_backups_dir.mkdir(parents=True, exist_ok=True)
    inst_root = (settings.instances_dir / inst_id).resolve()
    data_dir = inst_root / "data"
    backups_dir = (settings._default_backups_dir / inst_id).resolve()
    data_dir.mkdir(parents=True, exist_ok=True)
    backups_dir.mkdir(parents=True, exist_ok=True)

    effective_next_billing = req.next_billing_date.strip()
    if not effective_next_billing and billing_type == "recurring" and req.billing_cycle != "none":
        auto_due = _add_billing_cycle(date.today(), req.billing_cycle)
        if auto_due is not None:
            effective_next_billing = auto_due.isoformat()

    effective_currency = (req.billing_currency or "").strip().upper()
    if (not effective_currency or effective_currency == "USD") and plan_currency:
        effective_currency = plan_currency
    if not effective_currency:
        effective_currency = "USD"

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
        server_edition=server_edition,
        bedrock_port=bedrock_port,
        display_address=req.display_address.strip(),
        bedrock_display_address=req.bedrock_display_address.strip() if server_edition == "geyser" else "",
        web_url=req.web_url.strip(),
        max_ram_mb=req.max_ram_mb,
        max_cpu_cores=req.max_cpu_cores,
        max_disk_gb=req.max_disk_gb,
        max_backups=req.max_backups,
        suspended=False,
        runtime_config=cfg,
        plan_id=plan_id,
        plan_name=plan_name,
        billing_type=billing_type,
        billing_cycle=req.billing_cycle,
        billing_amount=req.billing_amount,
        billing_currency=effective_currency,
        next_billing_date=effective_next_billing,
        billing_status=req.billing_status,
    )

    rt = instance_registry.get(inst_id)
    with instance_scope(inst_id):
        rt.metrics_manager.start()
        rt.task_scheduler.start_loop()

    email_sent = False
    email_error: Optional[str] = None
    if req.send_welcome_email:
        assert owner is not None
        owner_email = (owner.get("email") or "").strip()
        smtp_cfg = db.get_smtp_config()
        if not owner_email:
            email_error = "El usuario propietario no tiene correo electrónico registrado."
        elif not smtp_cfg.get("enabled") or not smtp_cfg.get("host"):
            email_error = "El envío SMTP global no está habilitado o configurado."
        else:
            try:
                await mailer.send_server_welcome_email(
                    smtp_cfg,
                    to_addr=owner_email,
                    username=owner["username"],
                    full_name=owner.get("full_name", "") or "",
                    password_plain=temp_pwd,
                    server_name=created["name"],
                    connect_address=created.get("display_address", "") or "",
                    mc_port=int(created.get("mc_port", 25565)),
                    plan_name=created.get("plan_name", "") or "",
                    max_ram_mb=int(created.get("max_ram_mb", 2048)),
                    max_cpu_cores=int(created.get("max_cpu_cores", 2)),
                    max_disk_gb=float(created.get("max_disk_gb", 10.0)),
                    billing_type=created.get("billing_type", "recurring"),
                    billing_cycle=created.get("billing_cycle", "monthly"),
                    billing_amount=float(created.get("billing_amount") or 0.0),
                    billing_currency=created.get("billing_currency", "USD"),
                    next_billing_date=created.get("next_billing_date", "") or "",
                )
                email_sent = True
            except Exception as exc:
                email_error = str(exc)
                await admin_notifications.notify_admin_telegram(
                    "failures",
                    "⚠️ Error enviando correo de bienvenida",
                    f"No se pudo enviar el correo SMTP al crear el servidor '{created['name']}'.",
                    fields=[
                        {"name": "Servidor", "value": created["name"]},
                        {"name": "Destinatario", "value": owner_email},
                        {"name": "Error", "value": email_error[:200]},
                    ],
                    severity="warning",
                )

    port_summary = created.get("display_address") or f":{created.get('mc_port', 25565)}"
    if created.get("bedrock_display_address"):
        port_summary = f"{port_summary} · Bedrock: {created['bedrock_display_address']}"
    elif created.get("bedrock_port"):
        port_summary = f"{port_summary} · UDP :{created['bedrock_port']}"
    await admin_notifications.notify_admin_telegram(
        "renewals",
        "🆕 Servidor Creado",
        f"Se creó el servidor '{created['name']}'.",
        fields=[
            {"name": "Servidor", "value": created["name"]},
            {"name": "Cliente", "value": (owner.get("full_name") or owner.get("username")) if owner else str(owner_id)},
            {"name": "Plan", "value": created.get("plan_name") or "Personalizado"},
            {"name": "Puerto / Conexión", "value": port_summary},
            {"name": "Vencimiento", "value": created.get("next_billing_date") or "Sin vencimiento"},
        ],
        severity="success",
    )

    return {
        "status": "created",
        "instance": _format_instance_summary(created),
        "email_sent": email_sent,
        "email_error": email_error,
        "created_user": _sanitize_user(created_user) if created_user else None,
        "temporary_password": temp_pwd,
    }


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
    all_instances = db.list_instances()
    others_by_port = _collect_used_ports(all_instances, exclude_id=instance_id)

    target_edition = (existing.get("server_edition") or "java").strip().lower()
    if req.server_edition is not None:
        ed = req.server_edition.strip().lower()
        if ed not in _SERVER_EDITIONS:
            raise HTTPException(status_code=400, detail="Edición de servidor inválida (java, bedrock, geyser).")
        target_edition = ed
        updates["server_edition"] = ed

    effective_mc_port = int(existing.get("mc_port", 25565))
    if req.mc_port is not None:
        if req.mc_port in others_by_port:
            other = others_by_port[req.mc_port]
            raise HTTPException(status_code=409, detail=f"El puerto {req.mc_port} ya está en uso por '{other['name']}'.")
        updates["mc_port"] = req.mc_port
        effective_mc_port = req.mc_port

    if target_edition == "geyser":
        if req.bedrock_port is not None:
            if req.bedrock_port == effective_mc_port:
                raise HTTPException(status_code=400, detail="El puerto UDP de Bedrock/Geyser no puede coincidir con el puerto TCP de Java.")
            if req.bedrock_port in others_by_port:
                other = others_by_port[req.bedrock_port]
                raise HTTPException(status_code=409, detail=f"El puerto UDP {req.bedrock_port} ya está en uso por '{other['name']}'.")
            updates["bedrock_port"] = req.bedrock_port
        elif not existing.get("bedrock_port"):
            used_with_primary = dict(others_by_port)
            used_with_primary[effective_mc_port] = {"id": instance_id, "name": existing.get("name", instance_id)}
            updates["bedrock_port"] = _pick_free_port(settings.get_bedrock_port_pool(), used_with_primary, step=2, fallback_start=19132)
    elif req.server_edition is not None or req.bedrock_port is not None:
        updates["bedrock_port"] = None
        updates["bedrock_display_address"] = ""
    if req.display_address is not None:
        updates["display_address"] = req.display_address.strip()
    if req.bedrock_display_address is not None:
        updates["bedrock_display_address"] = req.bedrock_display_address.strip() if target_edition == "geyser" else ""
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
    if req.max_ram_mb is not None or req.max_cpu_cores is not None or req.max_disk_gb is not None:
        _validate_panel_resource_budget(
            new_ram_mb=req.max_ram_mb if req.max_ram_mb is not None else int(existing.get("max_ram_mb", 2048)),
            new_cpu_cores=req.max_cpu_cores if req.max_cpu_cores is not None else int(existing.get("max_cpu_cores", 2)),
            new_disk_gb=req.max_disk_gb if req.max_disk_gb is not None else float(existing.get("max_disk_gb", 10.0)),
            exclude_instance_id=instance_id,
        )
    if req.suspended is not None:
        updates["suspended"] = req.suspended
    if req.billing_type is not None:
        if req.billing_type not in _BILLING_TYPES:
            raise HTTPException(status_code=400, detail="Tipo de cobro inválido (free, one_time, recurring).")
        updates["billing_type"] = req.billing_type
    _validate_user_profile_fields(
        billing_cycle=req.billing_cycle,
        billing_status=req.billing_status,
        billing_amount=req.billing_amount,
        next_billing_date=req.next_billing_date,
    )
    if req.plan_id is not None:
        updates["plan_id"] = req.plan_id.strip()
    if req.plan_name is not None:
        updates["plan_name"] = req.plan_name.strip()
    if req.billing_cycle is not None:
        updates["billing_cycle"] = req.billing_cycle
    if req.billing_amount is not None:
        updates["billing_amount"] = req.billing_amount
    if req.billing_currency is not None:
        updates["billing_currency"] = req.billing_currency.strip().upper() or "USD"
    if req.next_billing_date is not None:
        updates["next_billing_date"] = req.next_billing_date.strip()
    if req.billing_status is not None:
        updates["billing_status"] = req.billing_status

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
    await admin_notifications.notify_admin_telegram(
        "expirations",
        "⛔ Servidor Suspendido" if new_state else "✅ Servidor Reactivado",
        f"El administrador {'suspendió' if new_state else 'reactivó'} manualmente '{existing['name']}'.",
        fields=[
            {"name": "Servidor", "value": existing["name"]},
            {"name": "Cliente", "value": existing.get("owner_username") or str(existing.get("owner_id", ""))},
        ],
        severity="warning" if new_state else "success",
    )
    return {"status": "updated", "suspended": new_state, "instance": _format_instance_summary(updated)}  # type: ignore


@router.delete("/api/admin/instances/{instance_id}")
async def admin_delete_instance(
    instance_id: str,
    delete_files: bool = Query(default=False),
    admin: Dict[str, Any] = Depends(require_admin),
):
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
    billing_lifecycle.clear_instance_state(instance_id)
    if instance_id == "default":
        db.set_meta("default_instance_deleted", "1")

    if delete_files:
        instances_root = settings.instances_dir.resolve()
        backups_root = settings._default_backups_dir.resolve()
        for path_str in (existing.get("data_dir"), existing.get("backups_dir")):
            if path_str:
                p = Path(path_str).resolve()
                if p.exists() and (
                    (p != instances_root and instances_root in p.parents)
                    or (p != backups_root and backups_root in p.parents)
                ):
                    shutil.rmtree(p, ignore_errors=True)
        inst_parent = (settings.instances_dir / instance_id).resolve()
        if inst_parent.exists() and inst_parent.parent == instances_root:
            shutil.rmtree(inst_parent, ignore_errors=True)

    return {"status": "deleted", "instance_id": instance_id, "deleted_files": delete_files}


# --- Admin-Only Unified Network Telemetry Endpoints ---
@router.get("/api/admin/network/history")
async def admin_network_history(admin: Dict[str, Any] = Depends(require_admin)):
    return network_monitor.get_admin_history_payload()


@router.post("/api/admin/network/reset")
async def admin_network_reset(admin: Dict[str, Any] = Depends(require_admin)):
    network_monitor.reset_history()
    return {"status": "reset"}


@router.post("/api/admin/network/ping/{instance_id}")
async def admin_ping_instance(instance_id: str, admin: Dict[str, Any] = Depends(require_admin)):
    inst = db.get_instance(instance_id)
    if not inst:
        raise HTTPException(status_code=404, detail="Instancia no encontrada.")
    display_address = (inst.get("display_address", "") or "").strip()
    if not display_address:
        return {"instance_id": instance_id, "address": "", "reachable": False, "latency_ms": None}
    res = await network_monitor.ping_address(display_address, force=True)
    res["instance_id"] = instance_id
    return res


# --- Plans CRUD ---
@router.get("/api/admin/plans")
async def admin_list_plans(admin: Dict[str, Any] = Depends(require_admin)):
    _ensure_multi_user_enabled()
    return {"plans": db.list_plans()}


@router.post("/api/admin/plans", status_code=status.HTTP_201_CREATED)
async def admin_create_plan(req: PlanRequest, admin: Dict[str, Any] = Depends(require_admin)):
    _ensure_multi_user_enabled()
    if req.billing_type not in _BILLING_TYPES:
        raise HTTPException(status_code=400, detail="Tipo de cobro inválido (free, one_time, recurring).")
    plan_edition = (req.server_edition or "java").strip().lower()
    if plan_edition not in _SERVER_EDITIONS:
        raise HTTPException(status_code=400, detail="Edición de servidor inválida (java, bedrock, geyser).")
    _validate_user_profile_fields(billing_cycle=req.billing_cycle, billing_amount=req.price)
    base_id = _slugify_id(req.name)
    plan_id = base_id
    suffix = 2
    while db.get_plan(plan_id):
        plan_id = f"{base_id[:28]}-{suffix}"
        suffix += 1
    created = db.create_plan(
        plan_id=plan_id,
        name=req.name.strip(),
        description=req.description.strip(),
        server_edition=plan_edition,
        max_ram_mb=req.max_ram_mb,
        max_cpu_cores=req.max_cpu_cores,
        max_disk_gb=req.max_disk_gb,
        max_backups=req.max_backups,
        billing_type=req.billing_type,
        billing_cycle=req.billing_cycle,
        price=req.price,
        currency=req.currency,
        is_active=req.is_active,
    )
    return {"status": "created", "plan": created}


@router.put("/api/admin/plans/{plan_id}")
async def admin_update_plan(plan_id: str, req: PlanUpdateRequest, admin: Dict[str, Any] = Depends(require_admin)):
    _ensure_multi_user_enabled()
    existing = db.get_plan(plan_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Plan no encontrado.")
    if req.billing_type is not None and req.billing_type not in _BILLING_TYPES:
        raise HTTPException(status_code=400, detail="Tipo de cobro inválido (free, one_time, recurring).")
    if req.server_edition is not None and req.server_edition.strip().lower() not in _SERVER_EDITIONS:
        raise HTTPException(status_code=400, detail="Edición de servidor inválida (java, bedrock, geyser).")
    _validate_user_profile_fields(billing_cycle=req.billing_cycle, billing_amount=req.price)
    updates: Dict[str, Any] = {}
    for field in (
        "name", "description", "server_edition", "max_ram_mb", "max_cpu_cores", "max_disk_gb",
        "max_backups", "billing_type", "billing_cycle", "price", "currency", "is_active",
    ):
        val = getattr(req, field)
        if val is not None:
            updates[field] = val.strip() if isinstance(val, str) else val
    updated = db.update_plan(plan_id, **updates)
    return {"status": "updated", "plan": updated}


@router.delete("/api/admin/plans/{plan_id}")
async def admin_delete_plan(plan_id: str, admin: Dict[str, Any] = Depends(require_admin)):
    _ensure_multi_user_enabled()
    if not db.get_plan(plan_id):
        raise HTTPException(status_code=404, detail="Plan no encontrado.")
    db.delete_plan(plan_id)
    return {"status": "deleted", "plan_id": plan_id}


# --- Global SMTP Configuration ---
@router.get("/api/admin/smtp")
async def admin_get_smtp(admin: Dict[str, Any] = Depends(require_admin)):
    return {"smtp": mailer.sanitize_smtp_config(db.get_smtp_config())}


@router.put("/api/admin/smtp")
async def admin_save_smtp(req: SmtpConfigRequest, admin: Dict[str, Any] = Depends(require_admin)):
    current = db.get_smtp_config()
    if req.from_addr.strip() and not _EMAIL_RE.match(req.from_addr.strip()):
        raise HTTPException(status_code=400, detail="El correo remitente (From) no es válido.")
    if req.password is None or req.password == mailer.SECRET_MASK:
        effective_pwd = current.get("password", "")
    else:
        effective_pwd = req.password

    saved = db.save_smtp_config(
        {
            "enabled": req.enabled,
            "host": req.host.strip(),
            "port": req.port,
            "username": req.username.strip(),
            "password": effective_pwd,
            "from_addr": req.from_addr.strip(),
            "from_name": req.from_name.strip() or "Dockraft",
            "use_tls": req.use_tls,
            "panel_url": req.panel_url.strip(),
            "support_contact": req.support_contact.strip(),
        }
    )
    return {"status": "saved", "smtp": mailer.sanitize_smtp_config(saved)}


@router.post("/api/admin/smtp/test")
async def admin_test_smtp(req: SmtpTestRequest, admin: Dict[str, Any] = Depends(require_admin)):
    to_addr = (req.to_addr or "").strip()
    if not to_addr or not _EMAIL_RE.match(to_addr):
        raise HTTPException(status_code=400, detail="Ingresa un correo destino válido para la prueba.")
    cfg = dict(db.get_smtp_config())
    if req.host is not None:
        cfg["host"] = req.host.strip()
    if req.port is not None:
        cfg["port"] = req.port
    if req.username is not None:
        cfg["username"] = req.username.strip()
    if req.password is not None and req.password != mailer.SECRET_MASK:
        cfg["password"] = req.password
    if req.from_addr is not None:
        cfg["from_addr"] = req.from_addr.strip()
    if req.from_name is not None:
        cfg["from_name"] = req.from_name.strip() or "Dockraft"
    if req.use_tls is not None:
        cfg["use_tls"] = req.use_tls
    if req.panel_url is not None:
        cfg["panel_url"] = req.panel_url.strip()
    if req.support_contact is not None:
        cfg["support_contact"] = req.support_contact.strip()

    try:
        await mailer.send_test_email(cfg, to_addr)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Error enviando correo de prueba: {exc}")
    return {"status": "sent", "to_addr": to_addr}


@router.get("/api/admin/smtp/preview")
async def admin_preview_smtp(
    template: str = Query(default="welcome"),
    admin: Dict[str, Any] = Depends(require_admin),
):
    try:
        return mailer.render_email_preview(template, db.get_smtp_config())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# --- Billing Overview & Quick Renewal ---
class RenewBillingRequest(BaseModel):
    cycle: Optional[str] = None
    unsuspend: bool = True


@router.get("/api/admin/billing")
async def admin_get_billing(admin: Dict[str, Any] = Depends(require_admin)):
    _ensure_multi_user_enabled()
    users_by_id = {int(u["id"]): u for u in db.list_users()}
    today = date.today()
    items: List[Dict[str, Any]] = []
    overdue_count = 0
    expiring_soon_count = 0
    active_paid_count = 0
    monthly_revenue_by_currency: Dict[str, float] = {}

    for row in db.list_instances():
        summary = _format_instance_summary(row)
        owner = users_by_id.get(int(row["owner_id"])) if row.get("owner_id") is not None else None
        state = _compute_billing_state(row, today=today)
        urgency = state["urgency"]

        if urgency == "overdue":
            overdue_count += 1
        elif urgency == "expiring_soon":
            expiring_soon_count += 1

        b_type = summary["billing_type"]
        b_amt = float(summary["billing_amount"] or 0.0)
        b_cur = summary["billing_currency"] or "USD"
        b_cycle = summary["billing_cycle"] or "monthly"
        if urgency in ("ok", "expiring_soon", "pending") and b_type == "recurring" and b_amt > 0:
            active_paid_count += 1
            if not summary["suspended"]:
                months = _CYCLE_MONTHS.get(b_cycle, 1)
                monthly_revenue_by_currency[b_cur] = round(
                    monthly_revenue_by_currency.get(b_cur, 0.0) + (b_amt / months), 2
                )

        auto_cfg = db.get_billing_automation_config()
        delete_scheduled_date = ""
        if (
            urgency == "overdue"
            and auto_cfg.get("auto_delete", True)
            and b_type == "recurring"
            and summary["next_billing_date"]
            and _DATE_RE.match(summary["next_billing_date"])
        ):
            try:
                due_d = date.fromisoformat(summary["next_billing_date"])
                suspend_d = due_d + timedelta(days=int(auto_cfg.get("suspend_after_days", 1) or 1))
                del_d = suspend_d + timedelta(days=int(auto_cfg.get("grace_days_before_delete", 7) or 7))
                delete_scheduled_date = del_d.isoformat()
            except ValueError:
                delete_scheduled_date = ""

        items.append(
            {
                **summary,
                "owner_email": (owner.get("email") or "") if owner else "",
                "owner_full_name": (owner.get("full_name") or "") if owner else "",
                "days_remaining": state["days_remaining"],
                "urgency": urgency,
                "delete_scheduled_date": delete_scheduled_date,
            }
        )

    rank_map = {
        "overdue": 0,
        "expiring_soon": 1,
        "pending": 2,
        "ok": 3,
        "one_time": 4,
        "free": 5,
    }
    items.sort(
        key=lambda it: (
            rank_map.get(it["urgency"], 9),
            it["days_remaining"] if it["days_remaining"] is not None else 999999,
            it["name"].lower(),
        )
    )

    return {
        "summary": {
            "overdue_count": overdue_count,
            "expiring_soon_count": expiring_soon_count,
            "active_paid_count": active_paid_count,
            "monthly_revenue_by_currency": monthly_revenue_by_currency,
        },
        "items": items,
    }


@router.post("/api/admin/billing/{instance_id}/renew")
async def admin_renew_billing(
    instance_id: str,
    req: Optional[RenewBillingRequest] = None,
    admin: Dict[str, Any] = Depends(require_admin),
):
    _ensure_multi_user_enabled()
    existing = db.get_instance(instance_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Instancia no encontrada.")

    effective_cycle = (req.cycle if (req and req.cycle) else None) or existing.get("billing_cycle") or "monthly"
    if effective_cycle == "none":
        effective_cycle = "monthly"
    if effective_cycle not in _CYCLE_MONTHS:
        raise HTTPException(status_code=400, detail="Ciclo de facturación inválido para renovación.")

    today = date.today()
    base_date = today
    raw_due = (existing.get("next_billing_date") or "").strip()
    if raw_due and _DATE_RE.match(raw_due):
        try:
            parsed_due = date.fromisoformat(raw_due)
            if parsed_due >= today:
                base_date = parsed_due
        except ValueError:
            pass

    new_due = _add_billing_cycle(base_date, effective_cycle)
    assert new_due is not None

    updates: Dict[str, Any] = {
        "billing_type": "recurring",
        "billing_cycle": effective_cycle,
        "billing_status": "active",
        "next_billing_date": new_due.isoformat(),
    }
    if (req is None or req.unsuspend) and existing.get("suspended"):
        updates["suspended"] = False

    updated = db.update_instance(instance_id, **updates)
    billing_lifecycle.clear_instance_state(instance_id)

    owner = db.get_user_by_id(int(existing["owner_id"])) if existing.get("owner_id") is not None else None
    db.record_billing_payment(
        instance_id=instance_id,
        instance_name=existing["name"],
        owner_username=(owner.get("username") if owner else existing.get("owner_username")) or "",
        plan_name=existing.get("plan_name") or "",
        billing_cycle=effective_cycle,
        amount=float(existing.get("billing_amount") or 0.0),
        currency=existing.get("billing_currency") or "USD",
        previous_due_date=raw_due,
        new_due_date=new_due.isoformat(),
        recorded_by=str(admin.get("username") or "admin"),
    )

    email_sent = False
    owner_email = (owner.get("email") or "").strip() if owner else ""
    smtp_cfg = db.get_smtp_config()
    if owner and owner_email and smtp_cfg.get("enabled") and smtp_cfg.get("host"):
        try:
            await mailer.send_billing_lifecycle_email(
                smtp_cfg,
                stage="renewed",
                to_addr=owner_email,
                username=owner.get("username") or "",
                full_name=owner.get("full_name") or "",
                server_name=existing["name"],
                plan_name=existing.get("plan_name") or "",
                billing_cycle=effective_cycle,
                billing_amount=float(existing.get("billing_amount") or 0.0),
                billing_currency=existing.get("billing_currency") or "USD",
                due_date=new_due.isoformat(),
            )
            email_sent = True
        except Exception:
            email_sent = False

    await admin_notifications.notify_admin_telegram(
        "renewals",
        "💳 Servidor Renovado",
        f"Se renovó la suscripción del servidor '{existing['name']}'.",
        fields=[
            {"name": "Servidor", "value": existing["name"]},
            {"name": "Cliente", "value": existing.get("owner_username") or str(existing.get("owner_id", ""))},
            {"name": "Plan", "value": existing.get("plan_name") or "Personalizado"},
            {"name": "Ciclo", "value": effective_cycle},
            {"name": "Monto", "value": f"{float(existing.get('billing_amount') or 0.0):.2f} {existing.get('billing_currency') or 'USD'}"},
            {"name": "Próximo cobro", "value": new_due.isoformat()},
        ],
        severity="success",
    )
    return {
        "status": "renewed",
        "next_billing_date": new_due.isoformat(),
        "email_sent": email_sent,
        "instance": _format_instance_summary(updated),  # type: ignore
    }


# --- Admin Global Telegram Alerts ---
class AdminTelegramConfigRequest(BaseModel):
    enabled: bool = False
    bot_token: Optional[str] = None
    chat_id: str = ""
    notify_crashes: bool = True
    notify_failures: bool = True
    notify_renewals: bool = True
    notify_expirations: bool = True


class AdminTelegramTestRequest(BaseModel):
    bot_token: Optional[str] = None
    chat_id: Optional[str] = None


@router.get("/api/admin/telegram")
async def admin_get_telegram(admin: Dict[str, Any] = Depends(require_admin)):
    return {"telegram": admin_notifications.sanitize_telegram_config(db.get_telegram_config())}


@router.put("/api/admin/telegram")
async def admin_save_telegram(req: AdminTelegramConfigRequest, admin: Dict[str, Any] = Depends(require_admin)):
    current = db.get_telegram_config()
    if req.bot_token is None or req.bot_token == admin_notifications.SECRET_MASK:
        effective_token = current.get("bot_token", "")
    else:
        effective_token = req.bot_token.strip()

    saved = db.save_telegram_config(
        {
            "enabled": req.enabled,
            "bot_token": effective_token,
            "chat_id": req.chat_id.strip(),
            "notify_crashes": req.notify_crashes,
            "notify_failures": req.notify_failures,
            "notify_renewals": req.notify_renewals,
            "notify_expirations": req.notify_expirations,
        }
    )
    return {"status": "saved", "telegram": admin_notifications.sanitize_telegram_config(saved)}


@router.post("/api/admin/telegram/test")
async def admin_test_telegram(
    req: Optional[AdminTelegramTestRequest] = None,
    admin: Dict[str, Any] = Depends(require_admin),
):
    cfg = dict(db.get_telegram_config())
    if req:
        if req.bot_token is not None and req.bot_token != admin_notifications.SECRET_MASK:
            cfg["bot_token"] = req.bot_token.strip()
        if req.chat_id is not None:
            cfg["chat_id"] = req.chat_id.strip()
    try:
        await admin_notifications.send_test_telegram(cfg)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Error enviando prueba a Telegram: {exc}")
    return {"status": "sent"}


@router.post("/api/admin/billing/notify-expirations")
async def admin_notify_expirations(admin: Dict[str, Any] = Depends(require_admin)):
    _ensure_multi_user_enabled()
    tg_cfg = db.get_telegram_config()
    if not tg_cfg.get("enabled") or not tg_cfg.get("bot_token") or not tg_cfg.get("chat_id"):
        raise HTTPException(status_code=400, detail="Telegram del administrador no está habilitado o configurado.")

    billing_data = await admin_get_billing(admin=admin)
    alerts = [
        it for it in billing_data["items"]
        if it["urgency"] in ("overdue", "expiring_soon")
    ]
    if not alerts:
        return {"status": "ok", "notified": 0, "message": "No hay servidores vencidos o próximos a vencer."}

    lines = []
    for it in alerts[:15]:
        tag = "🔴 VENCIDO" if it["urgency"] == "overdue" else "🟡 POR VENCER"
        due = it.get("next_billing_date") or "--"
        lines.append(f"{tag}: {it['name']} (@{it.get('owner_username', '')}) — {due}")

    sent = await admin_notifications.notify_admin_telegram(
        "expirations",
        f"📅 Resumen de Vencimientos ({len(alerts)})",
        "\n".join(lines),
        fields=[
            {"name": "Vencidos", "value": str(billing_data["summary"]["overdue_count"])},
            {"name": "Por vencer (≤ 5d)", "value": str(billing_data["summary"]["expiring_soon_count"])},
        ],
    )
    if not sent:
        raise HTTPException(status_code=400, detail="No se pudo enviar la alerta a Telegram (verifica que las alertas de vencimiento estén activas).")
    return {"status": "sent", "notified": len(alerts)}


# --- Billing Lifecycle Automation Settings ---
class BillingAutomationRequest(BaseModel):
    enabled: bool = True
    remind_days_before: int = Field(default=3, ge=1, le=30)
    suspend_after_days: int = Field(default=1, ge=1, le=14)
    grace_days_before_delete: int = Field(default=7, ge=1, le=60)
    auto_suspend: bool = True
    auto_delete: bool = True


@router.get("/api/admin/billing/automation")
async def admin_get_billing_automation(admin: Dict[str, Any] = Depends(require_admin)):
    _ensure_multi_user_enabled()
    return {"automation": db.get_billing_automation_config()}


@router.put("/api/admin/billing/automation")
async def admin_save_billing_automation(
    req: BillingAutomationRequest,
    admin: Dict[str, Any] = Depends(require_admin),
):
    _ensure_multi_user_enabled()
    saved = db.save_billing_automation_config(req.model_dump())
    return {"status": "saved", "automation": saved}


@router.post("/api/admin/billing/run-lifecycle")
async def admin_run_billing_lifecycle(admin: Dict[str, Any] = Depends(require_admin)):
    _ensure_multi_user_enabled()
    summary = await billing_lifecycle.run_check()
    return {"status": "ok", "summary": summary}


@router.get("/api/admin/billing/payments")
async def admin_list_billing_payments(
    limit: int = Query(default=50, ge=1, le=200),
    admin: Dict[str, Any] = Depends(require_admin),
):
    _ensure_multi_user_enabled()
    return {"payments": db.list_billing_payments(limit=limit)}


@router.get("/api/admin/notifications/logs")
async def admin_list_notification_logs(
    limit: int = Query(default=50, ge=1, le=150),
    admin: Dict[str, Any] = Depends(require_admin),
):
    return {"logs": db.list_notification_logs(limit=limit)}


@router.post("/api/admin/instances/{instance_id}/resend-welcome")
async def admin_resend_welcome_email(
    instance_id: str,
    req: Optional[ResendWelcomeRequest] = None,
    admin: Dict[str, Any] = Depends(require_admin),
):
    inst = db.get_instance(instance_id)
    if not inst:
        raise HTTPException(status_code=404, detail="Instancia no encontrada.")
    owner = db.get_user_by_id(int(inst["owner_id"])) if inst.get("owner_id") is not None else None
    if not owner:
        raise HTTPException(status_code=404, detail="Propietario no encontrado.")
    owner_email = (owner.get("email") or "").strip()
    if not owner_email:
        raise HTTPException(status_code=400, detail="El propietario no tiene correo electrónico registrado.")
    smtp_cfg = db.get_smtp_config()
    if not smtp_cfg.get("enabled") or not smtp_cfg.get("host"):
        raise HTTPException(status_code=400, detail="El envío SMTP global no está habilitado o configurado.")

    temp_pwd: Optional[str] = None
    if req and req.reset_password and owner.get("role") != "admin":
        temp_pwd = req.temporary_password or f"Dk-{secrets.token_urlsafe(8)}"
        db.update_user(int(owner["id"]), password=temp_pwd)

    await mailer.send_server_welcome_email(
        smtp_cfg,
        to_addr=owner_email,
        username=owner["username"],
        full_name=owner.get("full_name", "") or "",
        password_plain=temp_pwd,
        server_name=inst["name"],
        connect_address=inst.get("display_address", "") or "",
        mc_port=int(inst.get("mc_port", 25565)),
        plan_name=inst.get("plan_name", "") or "",
        max_ram_mb=int(inst.get("max_ram_mb", 2048)),
        max_cpu_cores=int(inst.get("max_cpu_cores", 2)),
        max_disk_gb=float(inst.get("max_disk_gb", 10.0)),
        billing_type=inst.get("billing_type", "recurring"),
        billing_cycle=inst.get("billing_cycle", "monthly"),
        billing_amount=float(inst.get("billing_amount") or 0.0),
        billing_currency=inst.get("billing_currency", "USD"),
        next_billing_date=inst.get("next_billing_date", "") or "",
    )
    return {"status": "sent", "to": owner_email}


def _cleanup_temp_file(path_str: str) -> None:
    try:
        os.unlink(path_str)
    except OSError:
        pass


@router.get("/api/admin/db/backup")
async def admin_download_db_backup(admin: Dict[str, Any] = Depends(require_admin)):
    fd, tmp_path = tempfile.mkstemp(prefix="dockraft_db_", suffix=".sqlite3")
    os.close(fd)
    try:
        db.create_backup_file(Path(tmp_path))
    except Exception as exc:
        _cleanup_temp_file(tmp_path)
        raise HTTPException(status_code=500, detail=f"No se pudo respaldar la base de datos: {exc}")
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    return FileResponse(
        tmp_path,
        filename=f"dockraft-db-{ts}.sqlite3",
        media_type="application/x-sqlite3",
        background=BackgroundTask(_cleanup_temp_file, tmp_path),
    )
