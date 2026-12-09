import os
import sys
import re
import time
import logging
import shutil
import zipfile
import asyncio
import threading
from pathlib import Path
from typing import Any, Callable, Dict, Optional, List, Union, Tuple
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, UploadFile, File, Form
from pydantic import BaseModel, Field, field_validator, ConfigDict

from app.config import settings
from app.core.database import db, VALID_INSTANCE_PERMISSIONS
from app.core.instance_context import get_current_instance_id, get_current_user_ctx, instance_scope
from app.core.security import get_current_user, get_current_user_info
from app.core.activity_manager import activity_manager
from app.core.process_manager import process_manager
from app.core.downloader import downloader
from app.core.file_manager import file_manager
from app.core.java_manager import JavaManager
from app.core.metrics_manager import metrics_manager
from app.core.fs_utils import atomic_write_text, PROTECTED_INTERNAL_FILES, safe_extract_zip
from app.core.server_properties import (
    parse_properties_text,
    sync_property_aliases,
    update_env_mc_port,
)

router = APIRouter(tags=["server"])
logger = logging.getLogger("dockraft.server")


class CommandRequest(BaseModel):
    command: str


class EulaRequest(BaseModel):
    accepted: bool


class RawPropertiesRequest(BaseModel):
    content: str


class RuntimeConfigUpdate(BaseModel):
    model_config = ConfigDict(extra="ignore")

    server_name: Optional[str] = None
    server_type: Optional[str] = None
    server_version: Optional[str] = None
    server_build: Optional[Union[str, int]] = None
    server_file: Optional[str] = None
    java_path: Optional[str] = None
    java_version: Optional[int] = None
    min_ram: Optional[str] = None
    max_ram: Optional[str] = None
    aikar_flags: Optional[bool] = None
    custom_jvm_flags: Optional[str] = None
    eula_accepted: Optional[bool] = None
    auto_restart: Optional[bool] = None
    disk_limit_gb: Optional[float] = Field(default=None, ge=0.0, le=10240.0)
    cpu_cores: Optional[int] = Field(default=None, ge=0, le=128)
    auto_backup: Optional[bool] = None
    backup_interval_hours: Optional[int] = Field(default=None, ge=1, le=720)
    backup_max_count: Optional[int] = Field(default=None, ge=1, le=500)
    backup_scope: Optional[str] = None
    backup_targets: Optional[List[str]] = None
    backup_compression: Optional[bool] = None
    backup_stop_server: Optional[bool] = None
    backup_pre_command: Optional[str] = None
    autostart_server: Optional[bool] = None
    crash_detection: Optional[bool] = None
    crash_max_retries: Optional[int] = Field(default=None, ge=1, le=10)
    crash_window_seconds: Optional[int] = Field(default=None, ge=60, le=3600)
    crash_restart_delay_seconds: Optional[int] = Field(default=None, ge=1, le=60)
    session_timeout_minutes: Optional[int] = Field(default=None, ge=0, le=43200)

    @field_validator("min_ram", "max_ram")
    @classmethod
    def validate_ram_format(cls, v: Optional[str]) -> Optional[str]:
        if v is not None:
            v = v.strip()
            if not re.match(r"^\d+[MGmg]$", v):
                raise ValueError("El formato de RAM debe ser numérico seguido de M o G (ej: 1G, 2048M)")
        return v

    @field_validator("server_file")
    @classmethod
    def validate_server_file(cls, v: Optional[str]) -> Optional[str]:
        if v is not None:
            v = v.strip()
            if not v or ".." in v or "/" in v or "\\" in v or v.lower() in PROTECTED_INTERNAL_FILES:
                raise ValueError("Nombre de archivo ejecutable del servidor no válido")
        return v

    @field_validator("java_path")
    @classmethod
    def validate_java_path(cls, v: Optional[str]) -> Optional[str]:
        if v is not None:
            v = v.strip()
            if not v:
                return "java"
            if any(ch in v for ch in (";", "|", "&", "$", "`", ">", "<", "\n", "\r")):
                raise ValueError("Ruta de Java contiene caracteres no permitidos")
            exe_name = Path(v).name.lower()
            if not (exe_name == "java" or exe_name == "java.exe" or exe_name.startswith("java")):
                raise ValueError("La ruta debe apuntar a un binario de Java válido")
        return v


def _sync_property_aliases(props: Dict[str, str]) -> None:
    """Synchronizes Java/Bedrock equivalent property keys in-place."""
    sync_property_aliases(props)


@router.get("/api/health")
async def health_check():
    """Lightweight unauthenticated healthcheck endpoint for Docker."""
    return {"status": "ok"}


@router.get("/api/server/status", dependencies=[Depends(get_current_user)])
async def server_status():
    return process_manager.get_stats()


@router.get("/api/server/alerts", dependencies=[Depends(get_current_user)])
async def server_alerts():
    return {"alerts": db.list_active_instance_alerts(get_current_instance_id())}


@router.post("/api/server/alerts/{alert_id}/dismiss", dependencies=[Depends(get_current_user)])
async def server_dismiss_alert(alert_id: int):
    ok = db.dismiss_instance_alert(get_current_instance_id(), alert_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Alerta no encontrada.")
    return {"status": "dismissed", "id": alert_id}


@router.post("/api/server/start", dependencies=[Depends(get_current_user)])
async def server_start():
    res = await process_manager.start_server()
    if isinstance(res, dict) and res.get("status") == "error" and "Cuota de disco" in str(res.get("message", "")):
        raise HTTPException(status_code=400, detail=res["message"])
    return res


@router.post("/api/server/stop", dependencies=[Depends(get_current_user)])
async def server_stop():
    return await process_manager.stop_server()


@router.post("/api/server/restart", dependencies=[Depends(get_current_user)])
async def server_restart():
    res = await process_manager.restart_server()
    if isinstance(res, dict) and res.get("status") == "error" and "Cuota de disco" in str(res.get("message", "")):
        raise HTTPException(status_code=400, detail=res["message"])
    return res


@router.post("/api/server/kill", dependencies=[Depends(get_current_user)])
async def server_kill():
    return await process_manager.kill_server()


@router.post("/api/server/delete", dependencies=[Depends(get_current_user)])
async def delete_server():
    """Safely uninstalls/wipes the server files, keeping the backups directory intact."""
    if process_manager.get_status() != "OFFLINE":
        raise HTTPException(status_code=400, detail="Por favor detén el servidor antes de eliminarlo")

    protected_items = {"backups", "dockraft_config.json", "litemc_config.json"}
    deleted_count = 0
    try:
        for item in settings.data_dir.iterdir():
            if item.name in protected_items or item.name.startswith("."):
                continue
            if item.is_dir():
                shutil.rmtree(item, ignore_errors=True)
                deleted_count += 1
            elif item.is_file():
                try:
                    item.unlink()
                    deleted_count += 1
                except Exception:
                    pass

        settings.save_runtime_config({
            "server_type": "paper",
            "server_version": "",
            "server_file": "server.jar",
            "modpack_id": None,
            "modpack_slug": None,
            "modpack_name": None,
            "modpack_version_id": None,
            "modpack_version_name": None,
            "modpack_type": None,
            "modpack_source": None,
            "loader_version": None,
        })
        manifest_path = settings.data_dir / ".dockraft_modpack_manifest.json"
        if manifest_path.exists():
            try:
                manifest_path.unlink()
                deleted_count += 1
            except OSError:
                pass

        try:
            u = get_current_user_ctx() or {}
            activity_manager.log(
                category="server",
                action="Servidor eliminado",
                details=f"Archivos del servidor eliminados ({deleted_count} elementos)",
                user=str(u.get("username") or "admin"),
                status="warning",
            )
        except Exception:
            pass
        return {
            "status": "success",
            "message": "Servidor eliminado correctamente. Las copias de seguridad se han conservado.",
            "deleted_items": deleted_count,
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error al eliminar servidor: {str(e)}")


@router.post("/api/server/command", dependencies=[Depends(get_current_user)])
async def server_command(req: CommandRequest):
    u = get_current_user_ctx() or {}
    return await process_manager.send_command(req.command, user=str(u.get("username") or "admin"))


def _discover_custom_server_commands(data_dir: Path) -> List[str]:
    """Scans installed plugins (plugin.yml), well-known mods, and recent command history for autocomplete."""
    discovered: set[str] = set()

    # 1. Scan Paper/Spigot/Purpur plugin.yml command keys
    plugins_dir = data_dir / "plugins"
    if plugins_dir.is_dir():
        try:
            import yaml
            for jar_p in list(plugins_dir.glob("*.jar"))[:60]:
                try:
                    with zipfile.ZipFile(jar_p, "r") as zf:
                        yml_name = "plugin.yml" if "plugin.yml" in zf.namelist() else (
                            "paper-plugin.yml" if "paper-plugin.yml" in zf.namelist() else None
                        )
                        if not yml_name:
                            continue
                        raw = zf.read(yml_name).decode("utf-8", errors="ignore")
                        parsed = yaml.safe_load(raw)
                        if isinstance(parsed, dict) and isinstance(parsed.get("commands"), dict):
                            for cname in parsed["commands"].keys():
                                clean = str(cname or "").strip().lstrip("/")
                                if clean and re.fullmatch(r"[A-Za-z0-9_:-]{1,40}", clean):
                                    discovered.add(clean)
                except Exception:
                    continue
        except Exception:
            pass

    # 2. Detect popular modded commands from installed mod jar names
    mods_dir = data_dir / "mods"
    if mods_dir.is_dir():
        try:
            mod_names = " ".join(p.name.lower() for p in mods_dir.glob("*.jar"))
            if "cobblemon" in mod_names:
                discovered.update({
                    "pokegive", "pokespawn", "pokeheal", "pokeedit", "spawnpokemon",
                    "spawnpokemonat", "givepokemon", "checkspawn", "friendship",
                    "levelup", "teach", "pc", "helditem", "cobblemon",
                })
            if "spark" in mod_names:
                discovered.add("spark")
            if "luckperms" in mod_names:
                discovered.update({"lp", "luckperms"})
            if "worldedit" in mod_names:
                discovered.update({"/wand", "/set", "/undo", "/redo", "/copy", "/paste", "/pos1", "/pos2"})
            if "ftb-essentials" in mod_names or "ftbessentials" in mod_names:
                discovered.update({"home", "sethome", "tpa", "tpaccept", "spawn", "warp", "back", "rtp", "fly", "god", "heal"})
            if "ftb-chunks" in mod_names or "ftbchunks" in mod_names:
                discovered.add("ftbchunks")
            if "ftb-teams" in mod_names or "ftbteams" in mod_names:
                discovered.add("ftbteams")
            if "chunky" in mod_names:
                discovered.add("chunky")
            if "geyser" in mod_names:
                discovered.update({"geyser", "floodgate"})
            if "waystones" in mod_names:
                discovered.add("waystones")
        except Exception:
            pass

    return sorted(discovered)


@router.get("/api/server/commands", dependencies=[Depends(get_current_user)])
async def get_server_commands():
    """Returns server type, live/known players, and discovered custom commands for Console Tab autocomplete."""
    from app.core.player_manager import player_manager

    data_dir = Path(settings.data_dir)
    server_type = str(settings.runtime_config.get("server_type") or "paper").strip().lower()
    online_players = sorted(process_manager.online_players)

    known_players: List[str] = []
    try:
        pdata = await asyncio.to_thread(player_manager.get_all_data)
        raw_players = pdata.get("players") or []
        known_players = sorted({
            str(p.get("name") or "").strip()
            for p in raw_players
            if isinstance(p, dict) and p.get("name")
        })[:100]
    except Exception:
        pass

    custom_cmds = await asyncio.to_thread(_discover_custom_server_commands, data_dir)

    # Include recently executed console commands so custom mod/plugin commands stay suggested
    recent_cmds: set[str] = set()
    try:
        logs_res = activity_manager.get_logs(limit=150)
        log_entries = logs_res.get("logs", []) if isinstance(logs_res, dict) else (logs_res or [])
        for entry in log_entries:
            if isinstance(entry, dict) and entry.get("category") == "console":
                det = str(entry.get("details") or "").strip()
                if det:
                    head = det.split()[0].lstrip("/")
                    if head and re.fullmatch(r"[A-Za-z0-9_:-]{1,40}", head):
                        recent_cmds.add(head)
    except Exception:
        pass

    merged_custom = sorted(set(custom_cmds) | recent_cmds)
    return {
        "server_type": server_type,
        "online_players": online_players,
        "known_players": known_players,
        "custom_commands": merged_custom,
    }


@router.get("/api/server/eula", dependencies=[Depends(get_current_user)])
async def get_eula():
    eula_file = settings.data_dir / "eula.txt"
    accepted = False
    if eula_file.exists():
        with open(eula_file, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                if line.strip().lower() == "eula=true":
                    accepted = True
                    break
    return {"accepted": accepted}


@router.post("/api/server/eula", dependencies=[Depends(get_current_user)])
async def set_eula(req: EulaRequest):
    eula_file = settings.data_dir / "eula.txt"
    val = "true" if req.accepted else "false"
    atomic_write_text(
        eula_file,
        f"# By changing the setting below to TRUE you are indicating your agreement to our EULA (https://account.mojang.com/documents/minecraft_eula).\neula={val}\n",
    )
    return {"status": "success", "accepted": req.accepted}


@router.get("/api/config", dependencies=[Depends(get_current_user)])
async def get_config():
    return settings.runtime_config


_LOCKED_PORT_KEYS = ("server-port", "server-portv6", "server-udp-ports", "query.port", "rcon.port")


def _parse_ram_mb_cfg(val: str) -> int:
    s = (val or "").strip().upper()
    try:
        if s.endswith("G"):
            return int(float(s[:-1]) * 1024)
        if s.endswith("M"):
            return int(float(s[:-1]))
        if s.isdigit():
            return int(s)
    except Exception:
        pass
    return 0


@router.post("/api/config", dependencies=[Depends(get_current_user)])
async def update_config(config: RuntimeConfigUpdate, request: Request, response: Response):
    data = config.model_dump(exclude_unset=True)
    if settings.multi_user:
        user = get_current_user_ctx()
        if user and user.get("role") != "admin":
            inst = db.get_instance(get_current_instance_id())
            if inst:
                max_ram_mb = int(inst.get("max_ram_mb", 2048))
                if "max_ram" in data and _parse_ram_mb_cfg(str(data["max_ram"])) > max_ram_mb:
                    raise HTTPException(
                        status_code=403,
                        detail=f"RAM máxima asignada por el administrador: {max_ram_mb} MB.",
                    )
                if "min_ram" in data and _parse_ram_mb_cfg(str(data["min_ram"])) > max_ram_mb:
                    raise HTTPException(
                        status_code=403,
                        detail=f"RAM mínima no puede superar el límite asignado ({max_ram_mb} MB).",
                    )
                max_cores = int(inst.get("max_cpu_cores", 2))
                if "cpu_cores" in data and int(data["cpu_cores"] or 0) > max_cores:
                    raise HTTPException(
                        status_code=403,
                        detail=f"Núcleos de CPU máximos asignados por el administrador: {max_cores}.",
                    )
                max_disk = float(inst.get("max_disk_gb", 10.0) or 0)
                if "disk_limit_gb" in data and max_disk > 0:
                    req_disk = float(data["disk_limit_gb"] or 0)
                    if req_disk <= 0 or req_disk > max_disk:
                        raise HTTPException(
                            status_code=403,
                            detail=f"Límite de disco asignado por el administrador: {max_disk} GB.",
                        )
                max_bk = int(inst.get("max_backups", 5))
                if "backup_max_count" in data and int(data["backup_max_count"] or 0) > max_bk:
                    raise HTTPException(
                        status_code=403,
                        detail=f"Máximo de respaldos asignado por el administrador: {max_bk}.",
                    )
            if "custom_jvm_flags" in data:
                cur_flags = str(settings.runtime_config.get("custom_jvm_flags") or "").strip()
                new_flags = str(data.get("custom_jvm_flags") or "").strip()
                if new_flags != cur_flags:
                    raise HTTPException(
                        status_code=403,
                        detail="Los flags JVM personalizados solo pueden ser modificados por el administrador.",
                    )
                data.pop("custom_jvm_flags", None)
            if "java_path" in data:
                req_java = str(data.get("java_path") or "").strip()
                cur_java = str(settings.runtime_config.get("java_path") or "java").strip()
                if req_java and req_java != "java" and req_java != cur_java:
                    detected_paths = {
                        str(rt.get("path") or "").strip()
                        for rt in JavaManager.detect_runtimes()
                        if rt.get("path")
                    }
                    if req_java not in detected_paths:
                        raise HTTPException(
                            status_code=403,
                            detail="Solo puedes seleccionar una versión de Java instalada en el servidor.",
                        )
            data.pop("session_timeout_minutes", None)

    if "crash_max_retries" in data and data["crash_max_retries"] is not None:
        data["crash_max_retries"] = max(1, min(10, int(data["crash_max_retries"])))
    if "crash_window_seconds" in data and data["crash_window_seconds"] is not None:
        data["crash_window_seconds"] = max(60, min(3600, int(data["crash_window_seconds"])))
    if "crash_restart_delay_seconds" in data and data["crash_restart_delay_seconds"] is not None:
        data["crash_restart_delay_seconds"] = max(1, min(60, int(data["crash_restart_delay_seconds"])))
    if "session_timeout_minutes" in data:
        data["_last_env_session_timeout_minutes"] = settings.session_timeout_minutes
    settings.save_runtime_config(data)
    try:
        u = get_current_user_ctx() or {}
        changed_keys = [k for k in data.keys() if not k.startswith("_")]
        if changed_keys:
            activity_manager.log(
                category="server",
                action="Configuración actualizada",
                details=f"Parámetros modificados: {', '.join(changed_keys[:8])}",
                user=str(u.get("username") or "admin"),
                status="info",
            )
    except Exception:
        pass
    if "session_timeout_minutes" in data and settings.admin_password:
        try:
            from app.core.security import create_session_token, get_all_tokens_from_request, get_session_max_age, mark_token_refreshed, revoke_token
            from app.routers.auth import set_session_cookies

            old_tokens = get_all_tokens_from_request(request)
            if old_tokens:
                new_token = create_session_token()
                for tok in old_tokens:
                    revoke_token(tok)
                    mark_token_refreshed(tok, new_token)
                set_session_cookies(response, new_token, get_session_max_age())
        except Exception:
            pass
    return {"status": "saved", "config": settings.runtime_config}


@router.get("/api/metrics/history", dependencies=[Depends(get_current_user)])
async def get_metrics_history():
    """Returns chronological telemetry samples and summary statistics."""
    return {
        "history": metrics_manager.get_history(),
        "summary": metrics_manager.get_summary(),
    }


@router.post("/api/metrics/reset", dependencies=[Depends(get_current_user)])
async def reset_metrics():
    """Clears recorded telemetry buffer and peaks."""
    metrics_manager.reset()
    return {"status": "reset", "summary": metrics_manager.get_summary()}


@router.get("/api/server/properties", dependencies=[Depends(get_current_user)])
async def get_properties():
    """Reads server.properties if present and returns key-values."""
    prop_file = settings.data_dir / "server.properties"
    server_type = settings.runtime_config.get("server_type", "paper")
    if not prop_file.exists():
        return {"exists": False, "server_type": server_type, "properties": {}}

    props: Dict[str, str] = {}
    with open(prop_file, "r", encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, val = line.split("=", 1)
                props[key.strip()] = val.strip()

    _sync_property_aliases(props)
    return {"exists": True, "server_type": server_type, "properties": props}


@router.post("/api/server/properties", dependencies=[Depends(get_current_user)])
async def save_properties(new_props: Dict[str, str]):
    """Updates key-values in server.properties, keeping formatting/comments where possible."""
    prop_file = settings.data_dir / "server.properties"
    server_type = settings.runtime_config.get("server_type", "paper")
    lines = []
    keys_written = set()

    existing_props: Dict[str, str] = {}
    if prop_file.exists():
        existing_props = parse_properties_text(prop_file.read_text(encoding="utf-8", errors="replace"))

    to_save = dict(new_props)
    _sync_property_aliases(to_save)

    if settings.multi_user:
        user = get_current_user_ctx()
        if user and user.get("role") != "admin":
            inst = db.get_instance(get_current_instance_id())
            assigned_port = str(inst["mc_port"]) if inst and inst.get("mc_port") else ""
            for k in _LOCKED_PORT_KEYS:
                if k in to_save:
                    submitted_v = str(to_save[k]).strip()
                    existing_v = existing_props.get(k, "").strip()
                    if k == "server-port" and assigned_port:
                        if submitted_v and submitted_v != assigned_port:
                            raise HTTPException(
                                status_code=403,
                                detail=f"El puerto del servidor ({assigned_port}) es administrado por el administrador.",
                            )
                    elif existing_v and submitted_v != existing_v:
                        raise HTTPException(
                            status_code=403,
                            detail=f"La propiedad '{k}' está bloqueada por el administrador.",
                        )

    if server_type == "bedrock" and "server-port" in to_save:
        new_port_str = str(to_save["server-port"]).strip()
        old_port_str = existing_props.get("server-port", "").strip()
        old_udp_str = existing_props.get("server-udp-ports", "").strip()
        saved_udp_str = str(to_save.get("server-udp-ports", "")).strip()
        if "server-udp-ports" in existing_props and (not old_udp_str or old_udp_str.isdigit()):
            if "server-udp-ports" not in to_save or (saved_udp_str == old_udp_str and new_port_str != old_port_str):
                to_save["server-udp-ports"] = new_port_str

    if prop_file.exists():
        with open(prop_file, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                stripped = line.strip()
                if stripped and not stripped.startswith("#") and "=" in stripped:
                    key, _ = stripped.split("=", 1)
                    key = key.strip()
                    if key in to_save:
                        lines.append(f"{key}={to_save[key]}\n")
                        keys_written.add(key)
                        continue
                lines.append(line)

    for k, v in to_save.items():
        if k not in keys_written:
            lines.append(f"{k}={v}\n")

    atomic_write_text(prop_file, "".join(lines))

    saved_port_raw = str(to_save.get("server-port", existing_props.get("server-port", ""))).strip()
    if saved_port_raw.isdigit() and 1 <= int(saved_port_raw) <= 65535:
        update_env_mc_port(settings.instance_dir, int(saved_port_raw))

    try:
        u = get_current_user_ctx() or {}
        activity_manager.log(
            category="server",
            action="server.properties actualizado",
            details=f"{len(to_save)} propiedades guardadas",
            user=str(u.get("username") or "admin"),
            status="info",
        )
    except Exception:
        pass
    return {"status": "success", "server_type": server_type}


@router.get("/api/server/properties/raw", dependencies=[Depends(get_current_user)])
async def get_raw_properties():
    """Reads full raw text of server.properties."""
    prop_file = settings.data_dir / "server.properties"
    server_type = settings.runtime_config.get("server_type", "paper")
    if not prop_file.exists():
        return {"exists": False, "server_type": server_type, "content": ""}
    content = prop_file.read_text(encoding="utf-8", errors="replace")
    return {"exists": True, "server_type": server_type, "content": content}


@router.post("/api/server/properties/raw", dependencies=[Depends(get_current_user)])
async def save_raw_properties(req: RawPropertiesRequest):
    """Saves full raw text of server.properties with atomic write."""
    prop_file = settings.data_dir / "server.properties"
    server_type = settings.runtime_config.get("server_type", "paper")
    parsed = parse_properties_text(req.content)
    if settings.multi_user:
        user = get_current_user_ctx()
        if user and user.get("role") != "admin":
            inst = db.get_instance(get_current_instance_id())
            existing_props = parse_properties_text(prop_file.read_text(encoding="utf-8", errors="replace")) if prop_file.exists() else {}
            assigned_port = str(inst["mc_port"]) if inst and inst.get("mc_port") else ""
            for k in _LOCKED_PORT_KEYS:
                new_v = parsed.get(k, "").strip()
                old_v = existing_props.get(k, "").strip()
                if k == "server-port" and assigned_port:
                    if new_v and new_v != assigned_port:
                        raise HTTPException(
                            status_code=403,
                            detail=f"El puerto del servidor ({assigned_port}) es administrado por el administrador.",
                        )
                elif new_v != old_v:
                    raise HTTPException(
                        status_code=403,
                        detail=f"La propiedad '{k}' está bloqueada por el administrador.",
                    )
    atomic_write_text(prop_file, req.content)
    saved_port_raw = parsed.get("server-port", "").strip()
    if saved_port_raw.isdigit() and 1 <= int(saved_port_raw) <= 65535:
        update_env_mc_port(settings.instance_dir, int(saved_port_raw))
    return {"status": "success", "server_type": server_type}


@router.get("/api/java/runtimes", dependencies=[Depends(get_current_user)])
async def get_runtimes():
    return await asyncio.to_thread(JavaManager.detect_runtimes)


_IMPORT_UPLOAD_ID_RE = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
_IMPORT_JOBS_LOCK = threading.Lock()
_IMPORT_JOBS: Dict[str, Dict[str, Any]] = {}


def _set_import_job_state(instance_id: str, **updates: Any) -> Dict[str, Any]:
    with _IMPORT_JOBS_LOCK:
        cur = dict(_IMPORT_JOBS.get(instance_id) or {})
        cur.update(updates)
        cur["updated_at"] = time.time()
        _IMPORT_JOBS[instance_id] = cur
        return dict(cur)


def _get_import_job_state(instance_id: str) -> Dict[str, Any]:
    with _IMPORT_JOBS_LOCK:
        st = _IMPORT_JOBS.get(instance_id)
        if not st:
            return {
                "is_running": False,
                "job_id": None,
                "stage": "idle",
                "percent": 0,
                "files_done": 0,
                "total_files": 0,
                "bytes_done": 0,
                "total_bytes": 0,
                "message": "",
                "error": None,
                "server_type": None,
                "server_file": None,
            }
        return dict(st)


def _validate_import_upload_id(upload_id: str) -> str:
    clean = (upload_id or "").strip()
    if not _IMPORT_UPLOAD_ID_RE.match(clean):
        raise HTTPException(status_code=400, detail="Identificador de importación inválido")
    return clean


def _maybe_flatten_single_server_folder(data_dir: Path) -> None:
    """If an imported zip wrapped all server files inside a single subfolder, move them up to data_dir."""
    root_markers = ("run.sh", "run.bat", "bedrock_server", "bedrock_server.exe", "velocity.toml", "mods", "plugins")
    has_root_server = any((data_dir / m).exists() for m in root_markers) or any(
        f.is_file() and f.name.endswith(".jar") for f in data_dir.iterdir()
    )
    if has_root_server:
        return

    candidate_dirs = [
        e for e in data_dir.iterdir()
        if e.is_dir()
        and not e.name.startswith(".dockraft_")
        and e.name.lower() not in PROTECTED_INTERNAL_FILES
    ]
    if len(candidate_dirs) != 1:
        return
    wrapper = candidate_dirs[0]
    markers = ("server.properties", "eula.txt", "run.sh", "run.bat", "bedrock_server", "bedrock_server.exe", "velocity.toml", "mods", "plugins")
    has_marker = any((wrapper / m).exists() for m in markers) or any(
        f.is_file() and f.name.endswith(".jar") for f in wrapper.iterdir()
    )
    if not has_marker:
        return
    for child in list(wrapper.iterdir()):
        if child.name.lower() in PROTECTED_INTERNAL_FILES:
            continue
        dest = data_dir / child.name
        if dest.exists():
            if dest.is_dir():
                shutil.rmtree(dest, ignore_errors=True)
            else:
                dest.unlink(missing_ok=True)
        shutil.move(str(child), str(dest))
    try:
        wrapper.rmdir()
    except OSError:
        pass


def _finalize_server_import_sync(
    temp_zip: Path,
    accept_eula: bool = True,
    progress_cb: Optional[Callable[[Dict[str, Any]], None]] = None,
) -> Dict[str, Any]:
    """Blocking worker that validates, extracts, detects engine/version, and configures an imported zip."""
    def _emit(payload: Dict[str, Any]) -> None:
        if progress_cb:
            try:
                progress_cb(payload)
            except Exception:
                pass

    try:
        _emit({"stage": "validating", "percent": 2, "message": "Verificando archivo .zip..."})
        if not temp_zip.exists() or not zipfile.is_zipfile(temp_zip):
            raise HTTPException(status_code=400, detail="El archivo subido no es un .zip válido o está incompleto.")

        with zipfile.ZipFile(temp_zip, "r") as zf:
            infos = zf.infolist()
            total_files = len(infos)
            total_uncompressed = sum(max(0, int(info.file_size or 0)) for info in infos)
        # Subtract the temporary zip itself since it is deleted right after extraction
        temp_size = temp_zip.stat().st_size if temp_zip.exists() else 0
        file_manager._check_disk_quota(extra_bytes=max(0, total_uncompressed - temp_size))

        disk_limit_gb = file_manager._effective_disk_limit_gb()
        max_extract_bytes = max(
            20 * 1024 * 1024 * 1024,
            int(disk_limit_gb * 1024 * 1024 * 1024) if disk_limit_gb > 0 else 0,
        )

        def _on_extract_progress(files_done: int, n_files: int, bytes_done: int, tot_bytes: int) -> None:
            ratio = (bytes_done / tot_bytes) if tot_bytes > 0 else (files_done / max(1, n_files))
            pct = min(92, max(5, int(5 + ratio * 87)))
            _emit({
                "stage": "extracting",
                "percent": pct,
                "files_done": files_done,
                "total_files": n_files,
                "bytes_done": bytes_done,
                "total_bytes": tot_bytes,
            })

        _emit({
            "stage": "extracting",
            "percent": 5,
            "files_done": 0,
            "total_files": total_files,
            "bytes_done": 0,
            "total_bytes": total_uncompressed,
        })

        try:
            safe_extract_zip(
                temp_zip,
                settings.data_dir,
                lambda member: Path(member.filename).parts[0].lower() in PROTECTED_INTERNAL_FILES if Path(member.filename).parts else False,
                500000,
                max_extract_bytes,
                500.0,
                progress_callback=_on_extract_progress,
            )
            _emit({"stage": "detecting", "percent": 95, "message": "Detectando motor y configurando servidor..."})
            _maybe_flatten_single_server_folder(settings.data_dir)
            file_manager.invalidate_quota_cache()
        except ValueError as ve:
            raise HTTPException(status_code=400, detail=str(ve))

        detected_type = "paper"
        detected_file = "server.jar"

        if (settings.data_dir / "bedrock_server").exists() or (settings.data_dir / "bedrock_server.exe").exists():
            detected_type = "bedrock"
            detected_file = "bedrock_server.exe" if sys.platform == "win32" else "bedrock_server"
            if sys.platform != "win32":
                try:
                    os.chmod(settings.data_dir / "bedrock_server", 0o755)
                except Exception:
                    pass
        elif (settings.data_dir / "run.sh").exists() or (settings.data_dir / "run.bat").exists():
            is_neoforge = (settings.data_dir / "libraries" / "net" / "neoforged").exists()
            detected_type = "neoforge" if is_neoforge else "forge"
            detected_file = "run.bat" if (sys.platform == "win32" and (settings.data_dir / "run.bat").exists()) else "run.sh"
            if sys.platform != "win32" and (settings.data_dir / "run.sh").exists():
                try:
                    os.chmod(settings.data_dir / "run.sh", 0o755)
                except Exception:
                    pass
        elif (settings.data_dir / "quilt-server-launch.jar").exists():
            detected_type = "quilt"
            detected_file = "quilt-server-launch.jar"
        else:
            jar_candidates = [f for f in settings.data_dir.iterdir() if f.is_file() and f.name.endswith(".jar")]
            explicit_match = False
            for f in jar_candidates:
                fn = f.name.lower()
                if "velocity" in fn:
                    detected_type = "velocity"
                    detected_file = f.name
                    explicit_match = True
                    break
                elif "neoforge" in fn:
                    detected_type = "neoforge"
                    detected_file = f.name
                    explicit_match = True
                    break
                elif "forge" in fn:
                    detected_type = "forge"
                    detected_file = f.name
                    explicit_match = True
                    break
                elif "quilt" in fn:
                    detected_type = "quilt"
                    detected_file = f.name
                    explicit_match = True
                    break
                elif "fabric" in fn:
                    detected_type = "fabric"
                    detected_file = f.name
                    explicit_match = True
                    break
                elif "purpur" in fn:
                    detected_type = "purpur"
                    detected_file = f.name
                    explicit_match = True
                    break
                elif "paper" in fn:
                    detected_type = "paper"
                    detected_file = f.name
                    explicit_match = True
                    break
                elif "server" in fn:
                    detected_file = f.name

            if not explicit_match:
                if (settings.data_dir / ".fabric").is_dir() or (settings.data_dir / "fabric-server-launcher.properties").is_file():
                    detected_type = "fabric"
                elif (settings.data_dir / ".quilt").is_dir():
                    detected_type = "quilt"
                elif (settings.data_dir / "velocity.toml").is_file():
                    detected_type = "velocity"
                elif (settings.data_dir / detected_file).is_file():
                    try:
                        with zipfile.ZipFile(settings.data_dir / detected_file, "r") as jzf:
                            jnames = jzf.namelist()
                            if any(n.startswith("net/fabricmc/") for n in jnames) or "install.properties" in jnames:
                                detected_type = "fabric"
                            elif any(n.startswith("org/quiltmc/") for n in jnames):
                                detected_type = "quilt"
                            elif any(n.startswith("com/velocitypowered/") for n in jnames):
                                detected_type = "velocity"
                            elif any(n.startswith("org/purpurmc/") for n in jnames):
                                detected_type = "purpur"
                            elif any(n.startswith("io/papermc/") for n in jnames):
                                detected_type = "paper"
                    except Exception:
                        pass

        if accept_eula and detected_type != "velocity":
            downloader.accept_eula()

        detected_version = downloader.detect_server_version(server_file=detected_file) or "importado"

        cfg_updates: Dict[str, Any] = {
            "server_type": detected_type,
            "server_file": detected_file,
            "server_version": detected_version,
        }

        if detected_type != "bedrock":
            auto_java_path: Optional[str] = None
            mods_dir = settings.data_dir / "mods"
            if detected_type in ("fabric", "quilt", "neoforge", "forge") and mods_dir.is_dir():
                try:
                    from app.core.modpack_manager import modpack_manager

                    avail_majors = JavaManager.get_available_java_majors()
                    pref_java = (
                        JavaManager.get_recommended_java(detected_version)
                        if detected_version and detected_version != "importado"
                        else 21
                    )
                    target_major = modpack_manager.select_compatible_java_major(
                        mods_dir, avail_majors, pref_java
                    )
                    if target_major:
                        auto_java_path = JavaManager.get_java_for_major(target_major, exact=True)
                except Exception:
                    pass
            if not auto_java_path:
                if detected_version and detected_version != "importado":
                    auto_java_path = JavaManager.get_best_java_path(detected_version)
                elif detected_type in ("fabric", "quilt", "neoforge", "forge", "velocity"):
                    auto_java_path = JavaManager.get_java_for_major(21, exact=True) or JavaManager.get_best_java_path("1.21.1")
            if auto_java_path:
                cfg_updates["java_path"] = auto_java_path

        settings.save_runtime_config(cfg_updates)
        downloader.ensure_initial_config(sync_initial_defaults=False)

        result = {
            "status": "success",
            "message": f"Servidor importado correctamente como '{detected_type}' ({detected_file})",
            "server_type": detected_type,
            "server_file": detected_file,
        }
        _emit({
            "is_running": False,
            "stage": "completed",
            "percent": 100,
            "message": result["message"],
            "error": None,
            "server_type": detected_type,
            "server_file": detected_file,
        })
        return result
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error al importar el servidor: {str(e)}")
    finally:
        if temp_zip.exists():
            try:
                temp_zip.unlink()
            except Exception:
                pass
        file_manager.invalidate_quota_cache()


async def _finalize_server_import(temp_zip: Path, accept_eula: bool = True) -> Dict[str, Any]:
    """Runs _finalize_server_import_sync on a worker thread preserving active instance context."""
    inst_id = get_current_instance_id()

    def _run_scoped() -> Dict[str, Any]:
        with instance_scope(inst_id):
            return _finalize_server_import_sync(temp_zip, accept_eula=accept_eula)

    return await asyncio.to_thread(_run_scoped)


class ImportFinalizeRequest(BaseModel):
    upload_id: str
    accept_eula: bool = True
    background: bool = True


@router.post("/api/server/import/chunk", dependencies=[Depends(get_current_user)])
async def import_server_chunk(
    upload_id: str = Form(...),
    filename: str = Form("server.zip"),
    chunk_index: int = Form(...),
    total_chunks: int = Form(...),
    total_size: int = Form(0),
    chunk_offset: Optional[int] = Form(None),
    file: UploadFile = File(...),
):
    """Receives a chunk of a server import .zip archive directly into data_dir."""
    if process_manager.get_status() != "OFFLINE":
        await file.close()
        raise HTTPException(status_code=400, detail="Por favor detén el servidor antes de importar")
    if not (filename or "").lower().endswith(".zip"):
        await file.close()
        raise HTTPException(status_code=400, detail="El archivo debe tener formato .zip")

    clean_id = _validate_import_upload_id(upload_id)
    if total_chunks < 1 or chunk_index < 0 or chunk_index >= total_chunks:
        await file.close()
        raise HTTPException(status_code=400, detail="Índice de fragmento inválido")

    inst_id = get_current_instance_id()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    part_file = settings.data_dir / f".dockraft_import_{clean_id}.part"
    if chunk_index == 0:
        logger.info("[Import:%s] Starting chunked upload %s (%s, %d chunks, %d bytes)", inst_id, clean_id, filename, total_chunks, total_size)
        if total_size > 0:
            await asyncio.to_thread(file_manager._check_disk_quota, extra_bytes=total_size)
    if chunk_index > 0 and not part_file.exists():
        await file.close()
        raise HTTPException(status_code=409, detail="La importación temporal no existe o fue cancelada; vuelve a intentarlo.")

    received = 0
    try:
        if chunk_index == 0:
            out_mode = "wb"
            seek_pos = None
        elif chunk_offset is not None and chunk_offset >= 0:
            out_mode = "r+b"
            seek_pos = int(chunk_offset)
        else:
            out_mode = "ab"
            seek_pos = None

        with open(part_file, out_mode) as out_f:
            if seek_pos is not None:
                out_f.seek(seek_pos)
            while True:
                data = await file.read(256 * 1024)
                if not data:
                    break
                received += len(data)
                out_f.write(data)
        return {"status": "chunk_ok", "chunk_index": chunk_index, "received": received}
    except Exception as e:
        logger.exception("[Import:%s] Failed saving chunk %d/%d for %s", inst_id, chunk_index + 1, total_chunks, clean_id)
        if chunk_index == 0 and part_file.exists():
            part_file.unlink(missing_ok=True)
        raise HTTPException(status_code=500, detail=f"Error guardando fragmento de importación: {e}")
    finally:
        await file.close()


@router.get("/api/server/import/status", dependencies=[Depends(get_current_user)])
async def import_server_status():
    """Returns live progress of an ongoing or recently completed server import job."""
    return _get_import_job_state(get_current_instance_id())


@router.post("/api/server/import/finalize", dependencies=[Depends(get_current_user)])
async def import_server_finalize(req: ImportFinalizeRequest):
    """Extracts and configures a server from a previously chunk-uploaded .zip archive.

    Runs asynchronously in a background thread by default (background=True) so large
    multi-GB archives never hit Cloudflare/Nginx HTTP read timeouts while reporting
    live progress via GET /api/server/import/status.
    """
    if process_manager.get_status() != "OFFLINE":
        raise HTTPException(status_code=400, detail="Por favor detén el servidor antes de importar")
    clean_id = _validate_import_upload_id(req.upload_id)
    inst_id = get_current_instance_id()
    part_file = settings.data_dir / f".dockraft_import_{clean_id}.part"
    if not part_file.exists():
        raise HTTPException(status_code=404, detail="Archivo de importación no encontrado; vuelve a subir el .zip.")

    if not req.background:
        return await _finalize_server_import(part_file, accept_eula=req.accept_eula)

    cur_job = _get_import_job_state(inst_id)
    stale_running = cur_job.get("is_running") and (time.time() - float(cur_job.get("updated_at") or 0)) > 1800
    if cur_job.get("is_running") and not stale_running:
        raise HTTPException(status_code=409, detail="Ya hay una importación en curso para este servidor.")

    job_id = clean_id
    logger.info("[Import:%s] Starting background finalize job %s (%s, %d bytes)", inst_id, job_id, part_file.name, part_file.stat().st_size)
    _set_import_job_state(
        inst_id,
        is_running=True,
        job_id=job_id,
        stage="validating",
        percent=1,
        files_done=0,
        total_files=0,
        bytes_done=0,
        total_bytes=0,
        message="Iniciando extracción...",
        error=None,
        server_type=None,
        server_file=None,
    )

    def _run_scoped() -> None:
        with instance_scope(inst_id):
            try:
                res = _finalize_server_import_sync(
                    part_file,
                    accept_eula=req.accept_eula,
                    progress_cb=lambda data: _set_import_job_state(inst_id, job_id=job_id, **data),
                )
                logger.info("[Import:%s] Completed job %s: %s", inst_id, job_id, res.get("message"))
            except HTTPException as he:
                logger.warning("[Import:%s] Job %s failed (HTTP %s): %s", inst_id, job_id, he.status_code, he.detail)
                _set_import_job_state(
                    inst_id,
                    is_running=False,
                    job_id=job_id,
                    stage="error",
                    error=str(he.detail),
                    message=str(he.detail),
                )
            except Exception as exc:
                logger.exception("[Import:%s] Job %s crashed unexpectedly", inst_id, job_id)
                _set_import_job_state(
                    inst_id,
                    is_running=False,
                    job_id=job_id,
                    stage="error",
                    error=str(exc),
                    message=f"Error al importar el servidor: {exc}",
                )

    t = threading.Thread(target=_run_scoped, name=f"dockraft-import-{inst_id}", daemon=True)
    t.start()
    return {"status": "started", "job_id": job_id}


@router.delete("/api/server/import/chunk", dependencies=[Depends(get_current_user)])
async def import_server_chunk_cancel(upload_id: str = Query(...)):
    """Deletes a cancelled partial server import file."""
    clean_id = _validate_import_upload_id(upload_id)
    part_file = settings.data_dir / f".dockraft_import_{clean_id}.part"
    if part_file.exists():
        part_file.unlink(missing_ok=True)
    return {"status": "cancelled", "upload_id": clean_id}


@router.post("/api/server/import", dependencies=[Depends(get_current_user)])
async def import_server(file: UploadFile = File(...), accept_eula: bool = Form(True)):
    """Imports an existing Minecraft server from an uploaded zip archive."""
    if process_manager.get_status() != "OFFLINE":
        raise HTTPException(status_code=400, detail="Por favor detén el servidor antes de importar")

    if not (file.filename or "").lower().endswith(".zip"):
        raise HTTPException(status_code=400, detail="El archivo debe tener formato .zip")

    temp_zip = settings.data_dir / f"import_temp_{int(time.time())}.zip"
    try:
        with open(temp_zip, "wb") as buffer:
            while True:
                data = await file.read(256 * 1024)
                if not data:
                    break
                buffer.write(data)
    finally:
        await file.close()

    return await _finalize_server_import(temp_zip, accept_eula=accept_eula)


# --- Per-Instance Sub-Users / RBAC Members ---
class MemberUpsertRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    permissions: List[str] = Field(default_factory=list)
    password: Optional[str] = Field(default=None, max_length=128)
    full_name: str = Field(default="", max_length=100)
    create_if_missing: bool = False


class MemberPermissionsUpdateRequest(BaseModel):
    permissions: List[str] = Field(default_factory=list)


def _require_instance_owner_or_admin(user: Dict[str, Any]) -> Tuple[str, Dict[str, Any]]:
    inst_id = get_current_instance_id()
    inst = db.get_instance(inst_id)
    if not inst:
        raise HTTPException(status_code=404, detail="Instancia no encontrada.")
    if user.get("role") != "admin" and int(inst["owner_id"]) != int(user["id"]):
        raise HTTPException(status_code=403, detail="Solo el propietario o el administrador puede gestionar sub-usuarios.")
    return inst_id, inst


@router.get("/api/server/members")
async def list_server_members(user: Dict[str, Any] = Depends(get_current_user_info)):
    """Lists sub-users with delegated permissions for the active instance."""
    inst_id, _ = _require_instance_owner_or_admin(user)
    return {
        "members": db.list_instance_members(inst_id),
        "available_permissions": list(VALID_INSTANCE_PERMISSIONS),
    }


@router.post("/api/server/members")
async def add_or_update_server_member(req: MemberUpsertRequest, user: Dict[str, Any] = Depends(get_current_user_info)):
    """Grants or updates granular permissions for a sub-user on the active instance."""
    inst_id, inst = _require_instance_owner_or_admin(user)
    clean_perms = db._sanitize_permissions(req.permissions)
    if not clean_perms:
        raise HTTPException(status_code=400, detail="Selecciona al menos un permiso válido.")

    clean_username = req.username.strip()
    if not clean_username:
        raise HTTPException(status_code=400, detail="El nombre de usuario es obligatorio.")

    target = db.get_user_by_username(clean_username)
    if not target:
        if req.create_if_missing:
            pwd = str(req.password or "")
            if len(pwd) < 6:
                raise HTTPException(status_code=400, detail="La contraseña del nuevo sub-usuario debe tener al menos 6 caracteres.")
            try:
                target = db.create_user(
                    username=clean_username,
                    password=pwd,
                    role="client",
                    full_name=req.full_name.strip(),
                    notes=f"Sub-usuario invitado a instancia {inst_id}",
                )
            except Exception as e:
                raise HTTPException(status_code=400, detail=f"No se pudo crear el sub-usuario: {e}")
        else:
            raise HTTPException(status_code=404, detail=f"Usuario '{clean_username}' no encontrado.")

    if int(target["id"]) == int(inst["owner_id"]):
        raise HTTPException(status_code=400, detail="El propietario del servidor ya tiene control total.")
    if target.get("role") == "admin":
        raise HTTPException(status_code=400, detail="Los administradores globales ya tienen acceso completo.")

    member = db.upsert_instance_member(inst_id, int(target["id"]), clean_perms)
    try:
        from app.core.activity_manager import activity_manager
        activity_manager.log(
            category="security",
            action="Sub-usuario actualizado",
            details=f"{target['username']}: {', '.join(clean_perms)}",
            user=str(user.get("username", "admin")),
            status="info",
        )
    except Exception:
        pass
    return {"status": "saved", "member": member}


@router.put("/api/server/members/{target_user_id}")
async def update_server_member_permissions(
    target_user_id: int,
    req: MemberPermissionsUpdateRequest,
    user: Dict[str, Any] = Depends(get_current_user_info),
):
    """Updates permissions for an existing sub-user on the active instance."""
    inst_id, inst = _require_instance_owner_or_admin(user)
    if int(target_user_id) == int(inst["owner_id"]):
        raise HTTPException(status_code=400, detail="No se pueden restringir los permisos del propietario.")
    clean_perms = db._sanitize_permissions(req.permissions)
    if not clean_perms:
        raise HTTPException(status_code=400, detail="Selecciona al menos un permiso válido.")
    existing = db.get_instance_membership(inst_id, int(target_user_id))
    if not existing or existing.get("role") != "member":
        raise HTTPException(status_code=404, detail="Sub-usuario no encontrado en esta instancia.")
    member = db.upsert_instance_member(inst_id, int(target_user_id), clean_perms)
    return {"status": "saved", "member": member}


@router.delete("/api/server/members/{target_user_id}")
async def remove_server_member(target_user_id: int, user: Dict[str, Any] = Depends(get_current_user_info)):
    """Revokes a sub-user's access to the active instance."""
    inst_id, _ = _require_instance_owner_or_admin(user)
    removed = db.remove_instance_member(inst_id, int(target_user_id))
    if not removed:
        raise HTTPException(status_code=404, detail="Sub-usuario no encontrado en esta instancia.")
    return {"status": "deleted", "user_id": int(target_user_id)}


# --- Guided Config Editor (velocity.toml / paper-global.yml / spigot.yml) & Velocity Link Wizard ---
class GuidedConfigUpdateRequest(BaseModel):
    velocity: Optional[Dict[str, Any]] = None
    paper_global: Optional[Dict[str, Any]] = None
    spigot: Optional[Dict[str, Any]] = None


class VelocityBackendTarget(BaseModel):
    instance_id: str = Field(min_length=1, max_length=64)
    alias: str = Field(default="", max_length=32)


class VelocityLinkRequest(BaseModel):
    backends: List[VelocityBackendTarget] = Field(default_factory=list)
    forwarding_mode: str = Field(default="modern", max_length=16)
    regenerate_secret: bool = False


@router.get("/api/server/guided-config")
async def get_guided_config(user: Dict[str, Any] = Depends(get_current_user_info)):
    """Returns guided config state (velocity.toml, paper-global.yml, spigot.yml) and linkable Hub backends."""
    from app.core.proxy_config import (
        read_paper_global_config,
        read_spigot_config,
        read_velocity_config,
        sanitize_server_alias,
    )

    inst_id = get_current_instance_id()
    cfg = settings.runtime_config
    server_type = str(cfg.get("server_type") or "").strip().lower()
    data_dir = Path(settings.data_dir)

    is_velocity = server_type == "velocity" or (data_dir / "velocity.toml").is_file()
    is_paper_family = (not is_velocity) and (
        server_type in ("paper", "purpur", "folia", "spigot")
        or (data_dir / "config" / "paper-global.yml").is_file()
        or (data_dir / "spigot.yml").is_file()
    )
    payload: Dict[str, Any] = {
        "instance_id": inst_id,
        "server_type": server_type,
        "is_velocity": is_velocity,
        "is_paper_family": is_paper_family,
        "velocity": read_velocity_config(data_dir) if is_velocity else None,
        "paper_global": read_paper_global_config(data_dir) if is_paper_family else None,
        "spigot": read_spigot_config(data_dir) if is_paper_family else None,
        "linkable_instances": [],
    }

    if is_velocity:
        accessible = (
            db.list_instances()
            if user.get("role") == "admin"
            else db.list_instances_for_user(int(user["id"]))
        )
        linkable: List[Dict[str, Any]] = []
        for row in accessible:
            if row["id"] == inst_id:
                continue
            # Only include instances where user is admin/owner or has settings permission
            if user.get("role") != "admin" and row.get("access_role") == "member":
                if "settings" not in (row.get("permissions") or []):
                    continue
            rcfg = row.get("runtime_config") or {}
            stype = str(rcfg.get("server_type") or "").strip().lower()
            if stype in ("velocity", "bedrock"):
                continue
            linkable.append(
                {
                    "id": row["id"],
                    "name": row["name"],
                    "alias": sanitize_server_alias(row["name"], row["id"]),
                    "mc_port": int(row.get("mc_port") or 25565),
                    "server_type": stype or "java",
                }
            )
        payload["linkable_instances"] = linkable

    return payload


@router.put("/api/server/guided-config")
async def save_guided_config(req: GuidedConfigUpdateRequest, user: Dict[str, Any] = Depends(get_current_user_info)):
    """Saves guided config changes to velocity.toml, config/paper-global.yml, or spigot.yml."""
    from app.core.proxy_config import (
        save_paper_global_config,
        save_spigot_config,
        save_velocity_config,
    )

    data_dir = Path(settings.data_dir)
    mc_port = int(settings.get_configured_mc_port() or 25577)
    result: Dict[str, Any] = {"status": "saved"}
    try:
        if req.velocity is not None:
            result["velocity"] = save_velocity_config(data_dir, req.velocity, mc_port=mc_port)
        if req.paper_global is not None:
            result["paper_global"] = save_paper_global_config(data_dir, req.paper_global)
        if req.spigot is not None:
            result["spigot"] = save_spigot_config(data_dir, req.spigot)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return result


@router.post("/api/server/velocity/link")
async def link_velocity_servers(req: VelocityLinkRequest, user: Dict[str, Any] = Depends(get_current_user_info)):
    """Links the active Velocity proxy to selected Hub backend servers in one click."""
    from app.core.proxy_config import link_velocity_to_backends

    inst_id = get_current_instance_id()
    cfg = settings.runtime_config
    server_type = str(cfg.get("server_type") or "").strip().lower()
    vdir = Path(settings.data_dir)
    if server_type != "velocity" and not (vdir / "velocity.toml").is_file():
        raise HTTPException(status_code=400, detail="Esta instancia no es un proxy Velocity.")
    if not req.backends:
        raise HTTPException(status_code=400, detail="Selecciona al menos un servidor destino para enlazar.")

    resolved_backends: List[Dict[str, Any]] = []
    for target in req.backends:
        if target.instance_id == inst_id:
            raise HTTPException(status_code=400, detail="No puedes enlazar Velocity consigo mismo.")
        row = db.get_instance(target.instance_id)
        if not row:
            raise HTTPException(status_code=404, detail=f"Instancia '{target.instance_id}' no encontrada.")
        if user.get("role") != "admin":
            mem = db.get_instance_membership(target.instance_id, int(user["id"]))
            if not mem or (mem.get("role") == "member" and "settings" not in (mem.get("permissions") or [])):
                raise HTTPException(status_code=403, detail=f"Sin permisos de configuración sobre '{row['name']}'.")
        resolved_backends.append(
            {
                "id": row["id"],
                "name": row["name"],
                "alias": target.alias.strip() or row["name"],
                "mc_port": int(row.get("mc_port") or 25565),
                "data_dir": row["data_dir"],
            }
        )

    try:
        summary = link_velocity_to_backends(
            vdir,
            resolved_backends,
            velocity_port=int(settings.get_configured_mc_port() or 25577),
            forwarding_mode=req.forwarding_mode,
            regenerate_secret=req.regenerate_secret,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    try:
        from app.core.activity_manager import activity_manager
        aliases = ", ".join(item["alias"] for item in summary["linked"])
        activity_manager.log(
            category="config",
            action="Velocity enlazado",
            details=f"Modo {summary['forwarding_mode']}: {aliases}",
            user=str(user.get("username", "admin")),
            status="success",
        )
    except Exception:
        pass
    return {"status": "linked", **summary}


