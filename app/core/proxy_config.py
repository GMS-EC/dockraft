"""Guided configuration editors (velocity.toml, paper-global.yml, spigot.yml) and Velocity-to-backend linking."""
from __future__ import annotations

import re
import secrets
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import yaml

from app.core.server_properties import ensure_velocity_toml

_ALIAS_RE = re.compile(r"[^a-z0-9_-]+")


def sanitize_server_alias(name: str, fallback: str = "server") -> str:
    slug = _ALIAS_RE.sub("-", str(name or "").strip().lower()).strip("-_")
    return (slug[:32] or fallback)


def _toml_escape(val: str) -> str:
    return str(val or "").replace("\\", "\\\\").replace('"', '\\"')


def read_velocity_config(data_dir: Path) -> Dict[str, Any]:
    """Parses key settings from velocity.toml and checks forwarding.secret."""
    toml_path = Path(data_dir) / "velocity.toml"
    secret_path = Path(data_dir) / "forwarding.secret"
    result: Dict[str, Any] = {
        "exists": toml_path.is_file(),
        "motd": "&3A Velocity Server",
        "show_max_players": 500,
        "online_mode": True,
        "forwarding_mode": "modern",
        "compression_threshold": 256,
        "servers": {},
        "try_order": [],
        "has_forwarding_secret": secret_path.is_file() and bool(secret_path.read_text(encoding="utf-8", errors="ignore").strip()),
    }
    if not toml_path.is_file():
        return result

    text = toml_path.read_text(encoding="utf-8", errors="ignore")
    section = ""
    servers: Dict[str, str] = {}
    try_order: List[str] = []

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        sec_m = re.match(r"^\[([^\]]+)\]\s*$", line)
        if sec_m:
            section = sec_m.group(1).strip().lower()
            continue
        kv_m = re.match(r'^([A-Za-z0-9_.-]+)\s*=\s*(.+)$', line)
        if not kv_m:
            continue
        key, raw_val = kv_m.group(1).strip(), kv_m.group(2).strip()
        # Strip trailing inline comment outside quotes
        if not raw_val.startswith('"') and not raw_val.startswith("[") and "#" in raw_val:
            raw_val = raw_val.split("#", 1)[0].strip()

        if section == "":
            if key == "motd":
                m = re.match(r'^"(.*)"$', raw_val)
                result["motd"] = m.group(1).replace('\\"', '"').replace("\\\\", "\\") if m else raw_val.strip('"')
            elif key == "show-max-players":
                try:
                    result["show_max_players"] = int(raw_val)
                except ValueError:
                    pass
            elif key == "online-mode":
                result["online_mode"] = raw_val.lower() == "true"
            elif key == "player-info-forwarding-mode":
                result["forwarding_mode"] = raw_val.strip('"').strip("'").lower()
        elif section == "advanced":
            if key == "compression-threshold":
                try:
                    result["compression_threshold"] = int(raw_val)
                except ValueError:
                    pass
        elif section == "servers":
            if key == "try":
                items = re.findall(r'"([^"]+)"', raw_val)
                try_order = [it.strip() for it in items if it.strip()]
            else:
                addr = raw_val.strip('"').strip("'")
                if addr:
                    servers[key] = addr

    result["servers"] = servers
    result["try_order"] = try_order
    return result


def _upsert_toml_key(lines: List[str], section: str, key: str, formatted_val: str) -> List[str]:
    """Updates or inserts `key = formatted_val` inside the given TOML section ('' for root)."""
    target_sec = section.strip().lower()
    cur_sec = ""
    sec_start = -1
    sec_end = len(lines)
    key_re = re.compile(rf"^(\s*){re.escape(key)}\s*=")

    for idx, raw in enumerate(lines):
        stripped = raw.strip()
        sec_m = re.match(r"^\[([^\]]+)\]\s*$", stripped)
        if sec_m:
            new_sec = sec_m.group(1).strip().lower()
            if cur_sec == target_sec and sec_start != -1:
                sec_end = idx
                break
            cur_sec = new_sec
            if cur_sec == target_sec:
                sec_start = idx
            continue
        if cur_sec == target_sec and key_re.match(raw):
            lines[idx] = f"{key} = {formatted_val}"
            return lines

    if target_sec == "":
        # Insert before first [section]
        insert_at = next((i for i, l in enumerate(lines) if re.match(r"^\s*\[[^\]]+\]\s*$", l)), len(lines))
        lines.insert(insert_at, f"{key} = {formatted_val}")
        return lines

    if sec_start == -1:
        if lines and lines[-1].strip():
            lines.append("")
        lines.append(f"[{section}]")
        lines.append(f"{key} = {formatted_val}")
        return lines

    lines.insert(sec_end, f"{key} = {formatted_val}")
    return lines


def _replace_servers_section(lines: List[str], servers: Dict[str, str], try_order: List[str]) -> List[str]:
    """Replaces the [servers] section cleanly while preserving all other sections."""
    out: List[str] = []
    in_servers = False
    replaced = False

    def _emit_servers() -> List[str]:
        block = ["[servers]"]
        for alias, addr in servers.items():
            clean_alias = sanitize_server_alias(alias, "server")
            block.append(f'{clean_alias} = "{_toml_escape(addr)}"')
        effective_try = [sanitize_server_alias(a, "server") for a in (try_order or list(servers.keys()))]
        try_str = ", ".join(f'"{_toml_escape(a)}"' for a in effective_try)
        block.append(f"try = [{try_str}]")
        return block

    for raw in lines:
        stripped = raw.strip()
        sec_m = re.match(r"^\[([^\]]+)\]\s*$", stripped)
        if sec_m:
            sec_name = sec_m.group(1).strip().lower()
            if in_servers:
                in_servers = False
            if sec_name == "servers":
                in_servers = True
                if not replaced:
                    out.extend(_emit_servers())
                    out.append("")
                    replaced = True
                continue
        if in_servers:
            continue
        out.append(raw)

    if not replaced:
        if out and out[-1].strip():
            out.append("")
        out.extend(_emit_servers())
    return out


def save_velocity_config(
    data_dir: Path,
    updates: Dict[str, Any],
    *,
    mc_port: int = 25577,
) -> Dict[str, Any]:
    """Saves guided Velocity settings into velocity.toml."""
    ensure_velocity_toml(Path(data_dir), mc_port)
    toml_path = Path(data_dir) / "velocity.toml"
    lines = toml_path.read_text(encoding="utf-8", errors="ignore").splitlines()

    if "motd" in updates and updates["motd"] is not None:
        lines = _upsert_toml_key(lines, "", "motd", f'"{_toml_escape(str(updates["motd"]))}"')
    if "show_max_players" in updates and updates["show_max_players"] is not None:
        val = max(1, min(100000, int(updates["show_max_players"])))
        lines = _upsert_toml_key(lines, "", "show-max-players", str(val))
    if "online_mode" in updates and updates["online_mode"] is not None:
        lines = _upsert_toml_key(lines, "", "online-mode", "true" if bool(updates["online_mode"]) else "false")
    if "forwarding_mode" in updates and updates["forwarding_mode"] is not None:
        mode = str(updates["forwarding_mode"]).strip().lower()
        if mode not in ("modern", "legacy", "bungeeguard", "none"):
            raise ValueError("Modo de forwarding inválido (modern, legacy, bungeeguard, none).")
        lines = _upsert_toml_key(lines, "", "player-info-forwarding-mode", f'"{mode}"')
    if "compression_threshold" in updates and updates["compression_threshold"] is not None:
        comp = max(-1, min(65536, int(updates["compression_threshold"])))
        lines = _upsert_toml_key(lines, "advanced", "compression-threshold", str(comp))
    if isinstance(updates.get("servers"), dict):
        try_list = updates.get("try_order") if isinstance(updates.get("try_order"), list) else list(updates["servers"].keys())
        lines = _replace_servers_section(lines, updates["servers"], try_list)

    toml_path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    return read_velocity_config(Path(data_dir))


def _load_yaml_dict(path: Path) -> Dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        loaded = yaml.safe_load(path.read_text(encoding="utf-8", errors="ignore"))
        return loaded if isinstance(loaded, dict) else {}
    except Exception:
        return {}


def _get_nested(data: Dict[str, Any], keys: Tuple[str, ...], default: Any) -> Any:
    cur: Any = data
    for k in keys:
        if not isinstance(cur, dict) or k not in cur:
            return default
        cur = cur[k]
    return default if cur is None else cur


def _set_nested(data: Dict[str, Any], keys: Tuple[str, ...], value: Any) -> None:
    cur = data
    for k in keys[:-1]:
        nxt = cur.get(k)
        if not isinstance(nxt, dict):
            nxt = {}
            cur[k] = nxt
        cur = nxt
    cur[keys[-1]] = value


def read_paper_global_config(data_dir: Path) -> Dict[str, Any]:
    path = Path(data_dir) / "config" / "paper-global.yml"
    raw = _load_yaml_dict(path)
    return {
        "exists": path.is_file(),
        "velocity_enabled": bool(_get_nested(raw, ("proxies", "velocity", "enabled"), False)),
        "velocity_online_mode": bool(_get_nested(raw, ("proxies", "velocity", "online-mode"), True)),
        "velocity_secret": str(_get_nested(raw, ("proxies", "velocity", "secret"), "") or ""),
        "bungee_online_mode": bool(_get_nested(raw, ("proxies", "bungee-cord", "online-mode"), True)),
        "allow_piston_duplication": bool(_get_nested(raw, ("unsupported-settings", "allow-piston-duplication"), False)),
        "allow_permanent_block_break": bool(_get_nested(raw, ("unsupported-settings", "allow-permanent-block-break-exploits"), False)),
    }


def save_paper_global_config(data_dir: Path, updates: Dict[str, Any]) -> Dict[str, Any]:
    path = Path(data_dir) / "config" / "paper-global.yml"
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = _load_yaml_dict(path)

    if "velocity_enabled" in updates and updates["velocity_enabled"] is not None:
        _set_nested(raw, ("proxies", "velocity", "enabled"), bool(updates["velocity_enabled"]))
    if "velocity_online_mode" in updates and updates["velocity_online_mode"] is not None:
        _set_nested(raw, ("proxies", "velocity", "online-mode"), bool(updates["velocity_online_mode"]))
    if "velocity_secret" in updates and updates["velocity_secret"] is not None:
        _set_nested(raw, ("proxies", "velocity", "secret"), str(updates["velocity_secret"]).strip())
    if "bungee_online_mode" in updates and updates["bungee_online_mode"] is not None:
        _set_nested(raw, ("proxies", "bungee-cord", "online-mode"), bool(updates["bungee_online_mode"]))
    if "allow_piston_duplication" in updates and updates["allow_piston_duplication"] is not None:
        _set_nested(raw, ("unsupported-settings", "allow-piston-duplication"), bool(updates["allow_piston_duplication"]))
    if "allow_permanent_block_break" in updates and updates["allow_permanent_block_break"] is not None:
        _set_nested(raw, ("unsupported-settings", "allow-permanent-block-break-exploits"), bool(updates["allow_permanent_block_break"]))

    path.write_text(yaml.safe_dump(raw, sort_keys=False, allow_unicode=True), encoding="utf-8")
    return read_paper_global_config(Path(data_dir))


def read_spigot_config(data_dir: Path) -> Dict[str, Any]:
    path = Path(data_dir) / "spigot.yml"
    raw = _load_yaml_dict(path)
    return {
        "exists": path.is_file(),
        "bungeecord": bool(_get_nested(raw, ("settings", "bungeecord"), False)),
        "timeout_time": int(_get_nested(raw, ("settings", "timeout-time"), 60) or 60),
        "restart_on_crash": bool(_get_nested(raw, ("settings", "restart-on-crash"), False)),
        "mob_spawn_range": int(_get_nested(raw, ("world-settings", "default", "mob-spawn-range"), 8) or 8),
        "merge_radius_item": float(_get_nested(raw, ("world-settings", "default", "merge-radius", "item"), 2.5) or 2.5),
        "merge_radius_exp": float(_get_nested(raw, ("world-settings", "default", "merge-radius", "exp"), 3.0) or 3.0),
        "activation_animals": int(_get_nested(raw, ("world-settings", "default", "entity-activation-range", "animals"), 32) or 32),
        "activation_monsters": int(_get_nested(raw, ("world-settings", "default", "entity-activation-range", "monsters"), 32) or 32),
    }


def save_spigot_config(data_dir: Path, updates: Dict[str, Any]) -> Dict[str, Any]:
    path = Path(data_dir) / "spigot.yml"
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = _load_yaml_dict(path)

    if "bungeecord" in updates and updates["bungeecord"] is not None:
        _set_nested(raw, ("settings", "bungeecord"), bool(updates["bungeecord"]))
    if "timeout_time" in updates and updates["timeout_time"] is not None:
        _set_nested(raw, ("settings", "timeout-time"), max(10, min(600, int(updates["timeout_time"]))))
    if "restart_on_crash" in updates and updates["restart_on_crash"] is not None:
        _set_nested(raw, ("settings", "restart-on-crash"), bool(updates["restart_on_crash"]))
    if "mob_spawn_range" in updates and updates["mob_spawn_range"] is not None:
        _set_nested(raw, ("world-settings", "default", "mob-spawn-range"), max(1, min(16, int(updates["mob_spawn_range"]))))
    if "merge_radius_item" in updates and updates["merge_radius_item"] is not None:
        _set_nested(raw, ("world-settings", "default", "merge-radius", "item"), max(0.0, min(16.0, float(updates["merge_radius_item"]))))
    if "merge_radius_exp" in updates and updates["merge_radius_exp"] is not None:
        _set_nested(raw, ("world-settings", "default", "merge-radius", "exp"), max(0.0, min(16.0, float(updates["merge_radius_exp"]))))
    if "activation_animals" in updates and updates["activation_animals"] is not None:
        _set_nested(raw, ("world-settings", "default", "entity-activation-range", "animals"), max(4, min(128, int(updates["activation_animals"]))))
    if "activation_monsters" in updates and updates["activation_monsters"] is not None:
        _set_nested(raw, ("world-settings", "default", "entity-activation-range", "monsters"), max(4, min(128, int(updates["activation_monsters"]))))

    path.write_text(yaml.safe_dump(raw, sort_keys=False, allow_unicode=True), encoding="utf-8")
    return read_spigot_config(Path(data_dir))


def _set_server_properties_online_mode_false(data_dir: Path) -> None:
    prop_path = Path(data_dir) / "server.properties"
    lines = prop_path.read_text(encoding="utf-8", errors="ignore").splitlines() if prop_path.is_file() else []
    replaced = False
    for idx, raw in enumerate(lines):
        if re.match(r"^\s*online-mode\s*=", raw):
            lines[idx] = "online-mode=false"
            replaced = True
            break
    if not replaced:
        lines.append("online-mode=false")
    prop_path.parent.mkdir(parents=True, exist_ok=True)
    prop_path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")


def link_velocity_to_backends(
    velocity_data_dir: Path,
    backends: List[Dict[str, Any]],
    *,
    velocity_port: int = 25577,
    forwarding_mode: str = "modern",
    regenerate_secret: bool = False,
) -> Dict[str, Any]:
    """Links a Velocity proxy instance to one or more Hub backend servers in one atomic operation."""
    mode = str(forwarding_mode or "modern").strip().lower()
    if mode not in ("modern", "legacy"):
        raise ValueError("Modo de enlace soportado: 'modern' (Paper/Purpur 1.13+) o 'legacy' (Spigot/BungeeCord).")
    if not backends:
        raise ValueError("Selecciona al menos un servidor destino para enlazar.")

    vdir = Path(velocity_data_dir)
    vdir.mkdir(parents=True, exist_ok=True)
    secret_path = vdir / "forwarding.secret"
    existing_secret = secret_path.read_text(encoding="utf-8", errors="ignore").strip() if secret_path.is_file() else ""
    secret = secrets.token_urlsafe(24) if (regenerate_secret or not existing_secret) else existing_secret
    secret_path.write_text(secret + "\n", encoding="utf-8")

    servers_map: Dict[str, str] = {}
    try_order: List[str] = []
    linked_summary: List[Dict[str, Any]] = []

    for b in backends:
        alias = sanitize_server_alias(b.get("alias") or b.get("name") or b.get("id") or "server")
        base_alias = alias
        suffix = 2
        while alias in servers_map:
            alias = f"{base_alias}-{suffix}"
            suffix += 1
        host = str(b.get("host") or "127.0.0.1").strip() or "127.0.0.1"
        port = int(b.get("mc_port") or 25565)
        servers_map[alias] = f"{host}:{port}"
        try_order.append(alias)

        bdir = Path(b["data_dir"])
        _set_server_properties_online_mode_false(bdir)
        updated_files = ["server.properties (online-mode=false)"]
        if mode == "modern":
            save_paper_global_config(
                bdir,
                {
                    "velocity_enabled": True,
                    "velocity_online_mode": True,
                    "velocity_secret": secret,
                },
            )
            updated_files.append("config/paper-global.yml")
        else:
            save_spigot_config(bdir, {"bungeecord": True})
            updated_files.append("spigot.yml")

        linked_summary.append(
            {
                "id": b.get("id"),
                "alias": alias,
                "address": f"{host}:{port}",
                "updated_files": updated_files,
            }
        )

    vel_cfg = save_velocity_config(
        vdir,
        {
            "forwarding_mode": mode,
            "servers": servers_map,
            "try_order": try_order,
        },
        mc_port=velocity_port,
    )
    return {
        "forwarding_mode": mode,
        "secret_configured": True,
        "linked": linked_summary,
        "velocity": vel_cfg,
    }
