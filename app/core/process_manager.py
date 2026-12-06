import os
import re
import sys
import time
import shutil
import asyncio
import threading
import psutil
from collections import deque
from datetime import datetime
from zoneinfo import ZoneInfo
from typing import Set, List, Deque, Dict, Any, Optional
from fastapi import WebSocket
from app.config import settings
from app.core.database import db
from app.core.fs_utils import atomic_write_text
from app.core.instance_context import ScopedManagerProxy, get_current_instance_id
from app.core.security import build_sanitized_subprocess_env, verify_session_token
from app.core.activity_manager import activity_manager
from app.core.server_properties import ensure_initial_server_properties, update_server_properties_port
import logging

logger = logging.getLogger("dockraft.process_manager")

# Optimized Aikar's flags for modern Paper/Purpur/Java servers
AIKAR_FLAGS = [
    "-XX:+UseG1GC",
    "-XX:+ParallelRefProcEnabled",
    "-XX:MaxGCPauseMillis=200",
    "-XX:+UnlockExperimentalVMOptions",
    "-XX:+DisableExplicitGC",
    "-XX:+AlwaysPreTouch",
    "-XX:G1NewSizePercent=30",
    "-XX:G1MaxNewSizePercent=40",
    "-XX:G1ReservePercent=20",
    "-XX:G1HeapWastePercent=5",
    "-XX:G1MixedGCCountTarget=4",
    "-XX:InitiatingHeapOccupancyPercent=15",
    "-XX:G1MixedGCLiveThresholdPercent=90",
    "-XX:G1RSetUpdatingPauseTimePercent=5",
    "-XX:SurvivorRatio=32",
    "-XX:+PerfDisableSharedMem",
    "-XX:MaxTenuringThreshold=1"
]

class ProcessManager:
    def __init__(self, instance_id: Optional[str] = None):
        self.instance_id: str = instance_id or get_current_instance_id()
        self.process: Optional[asyncio.subprocess.Process] = None
        self.status: str = "OFFLINE"  # OFFLINE, STARTING, RUNNING, STOPPING
        self.connected_websockets: Dict[WebSocket, str] = {}
        self.log_buffer: Deque[str] = deque(maxlen=1000)
        self._reader_task: Optional[asyncio.Task] = None
        self._stats_task: Optional[asyncio.Task] = None
        self._psutil_proc: Optional[psutil.Process] = None
        self._cached_disk_bytes: int = 0
        self._last_disk_check: float = 0.0
        self._disk_check_running: bool = False
        self._cached_server_properties: Dict[str, Any] = {
            "mtime": 0.0,
            "motd": "A Dockraft Minecraft Server",
            "max_players": 20
        }
        self.started_at: Optional[float] = None
        self.online_players: Set[str] = set()
        self._recent_crashes: List[float] = []
        self._intentional_stop: bool = False
        self._stop_task: Optional[asyncio.Task] = None
        self.last_start_time: Optional[float] = None
        self.current_tps: Dict[str, Any] = {
            "1m": 20.0,
            "5m": 20.0,
            "15m": 20.0,
            "status": "optimal"
        }
        self._tps_poller_task: Optional[asyncio.Task] = None
        self._consecutive_low_tps: int = 0
        self._last_tps_alert_time: float = 0.0
        self._tps_alert_active: bool = False
        self._silent_tps_time: float = 0.0
        self._silent_list_time: float = 0.0
        self._reader_task: Optional[asyncio.Task] = None
        self._supervisor_task: Optional[asyncio.Task] = None
        self._restart_task: Optional[asyncio.Task] = None

    def format_uptime(self, seconds: int) -> str:
        """Formats seconds into human-readable Spanish e.g. '2 horas, 27 minutos y 8 segundos'."""
        if seconds <= 0:
            return "0 segundos"
        days = seconds // 86400
        hours = (seconds % 86400) // 3600
        minutes = (seconds % 3600) // 60
        secs = seconds % 60
        parts = []
        if days > 0:
            parts.append(f"{days} días" if days != 1 else "1 día")
        if hours > 0:
            parts.append(f"{hours} horas" if hours != 1 else "1 hora")
        if minutes > 0 or hours > 0 or days > 0:
            parts.append(f"{minutes} minutos" if minutes != 1 else "1 minuto")
        parts.append(f"{secs} segundos" if secs != 1 else "1 segundo")
        if len(parts) == 1:
            return parts[0]
        elif len(parts) == 2:
            return f"{parts[0]} y {parts[1]}"
        else:
            return f"{', '.join(parts[:-1])} y {parts[-1]}"

    def format_uptime_clock(self, seconds: int) -> str:
        """Formats seconds into HH:MM:SS format (or Xd HH:MM:SS if >= 24h) for telemetry cards."""
        if seconds <= 0:
            return "00:00:00"
        days = seconds // 86400
        hours = (seconds % 86400) // 3600
        minutes = (seconds % 3600) // 60
        secs = seconds % 60
        if days > 0:
            return f"{days}d {hours:02d}:{minutes:02d}:{secs:02d}"
        return f"{hours:02d}:{minutes:02d}:{secs:02d}"

    def find_running_server_processes(self) -> List[psutil.Process]:
        """Finds any running Java or Bedrock Minecraft server process on the host/container."""
        found = []
        data_dir_str = str(settings.data_dir).lower()
        current_pid = os.getpid()
        for p in psutil.process_iter(['pid', 'name', 'cmdline']):
            try:
                if p.pid == current_pid:
                    continue
                name = (p.info.get('name') or "").lower()
                cmdline = p.info.get('cmdline') or []
                cmd_str = " ".join(cmdline).lower()

                p_cwd = ""
                try:
                    p_cwd = p.cwd().lower()
                except Exception:
                    pass

                is_mc = False
                # Must be located in or reference this instance's data_dir
                in_data_dir = (data_dir_str in p_cwd) or (data_dir_str in cmd_str)
                if not in_data_dir and (self.instance_id == "default" and str(settings._default_data_dir) == "/server_data"):
                    in_data_dir = ("/server_data" in p_cwd) or ("/server_data" in cmd_str)

                # Filter out Minecraft game clients (e.g., CurseForge, Prism, Lunar, client instances)
                is_client = any(cl in cmd_str or cl in p_cwd for cl in ["curseforge", "prism", "lunar", "instances", "tlauncher", "technic", "modcitos"])
                if is_client and not in_data_dir:
                    continue

                if "bedrock_server" in name or "bedrock_server" in cmd_str:
                    if in_data_dir:
                        is_mc = True
                elif "java" in name or "java" in cmd_str:
                    if in_data_dir:
                        if any(k in cmd_str for k in ["server.jar", "paper", "purpur", "fabric", "forge", "neoforge", "quilt", "quilt-server-launch", "paperclip", "nogui", "spigot", "server"]):
                            is_mc = True
                    elif (self.instance_id == "default" and str(settings._default_data_dir) == "/server_data") and (("/server_data" in p_cwd) or ("/server_data" in cmd_str)):
                        is_mc = True

                if is_mc:
                    found.append(p)
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                continue
        return found

    def clean_stale_session_locks(self) -> int:
        """Removes session.lock files across data_dir if no server is running to prevent DirectoryLock exceptions."""
        if self.find_running_server_processes():
            return 0
        removed = 0
        try:
            for lock_path in settings.data_dir.rglob("session.lock"):
                try:
                    lock_path.unlink(missing_ok=True)
                    removed += 1
                except Exception:
                    pass
        except Exception:
            pass
        return removed

    def get_status(self) -> str:
        if self.process and self.process.returncode is None:
            return self.status
        # Detect if an unattached/reparented Minecraft process is running
        if self.find_running_server_processes():
            return "RUNNING"
        return "OFFLINE"

    def is_installed(self) -> bool:
        """Returns True if a server jar or binary is present in data_dir."""
        cfg = settings.runtime_config
        server_file = cfg.get("server_file")
        if server_file and (settings.data_dir / server_file).exists():
            return True
        if (settings.data_dir / "server.jar").exists():
            return True
        if (settings.data_dir / "bedrock_server").exists() or (settings.data_dir / "bedrock_server.exe").exists():
            return True
        if (settings.data_dir / "run.sh").exists() or (settings.data_dir / "run.bat").exists():
            return True
        try:
            for f in settings.data_dir.iterdir():
                if f.is_file() and f.suffix == ".jar":
                    return True
        except Exception:
            pass
        return False

    def parse_memory_to_mb(self, mem_str: str) -> float:
        """Converts strings like '2G', '4096M', '1024K' into megabytes (float)."""
        if not mem_str:
            return 2048.0
        s = str(mem_str).strip().upper()
        try:
            if s.endswith("G"):
                return float(s[:-1]) * 1024.0
            elif s.endswith("M"):
                return float(s[:-1])
            elif s.endswith("K"):
                return float(s[:-1]) / 1024.0
            return float(s)
        except Exception:
            return 2048.0

    def _compute_disk_size_worker(self) -> None:
        """Background thread worker to compute directory size without blocking the asyncio event loop."""
        total = 0
        try:
            for root, _, files in os.walk(settings.data_dir):
                for f in files:
                    fp = os.path.join(root, f)
                    try:
                        total += os.path.getsize(fp)
                    except (OSError, FileNotFoundError):
                        pass
        except Exception:
            pass
        self._cached_disk_bytes = total
        self._last_disk_check = time.time()
        self._disk_check_running = False

    def get_data_dir_size_bytes(self) -> int:
        """Calculates total size of files in settings.data_dir with 60s cache and background worker."""
        now = time.time()
        # If cache is valid (within 60s) or check is already running, return cached bytes
        if (now - self._last_disk_check) < 60.0 and self._cached_disk_bytes > 0:
            return self._cached_disk_bytes

        # If already calculating in background thread, return current cached value
        if self._disk_check_running:
            return self._cached_disk_bytes

        # Trigger non-blocking background thread update (also on first ever call,
        # so a large data_dir never blocks the asyncio event loop).
        self._disk_check_running = True
        t = threading.Thread(target=self._compute_disk_size_worker, daemon=True)
        t.start()
        return self._cached_disk_bytes

    def get_stats(self) -> Dict[str, Any]:
        """Collects memory, CPU, and disk usage of the server process."""
        status = self.get_status()
        cpu_percent = 0.0
        memory_mb = 0.0
        active_pid = None

        if self.process and self.process.pid and self.process.returncode is None:
            active_pid = self.process.pid
        else:
            rogue = self.find_running_server_processes()
            if rogue:
                active_pid = rogue[0].pid

        if active_pid:
            try:
                if self._psutil_proc is None or self._psutil_proc.pid != active_pid:
                    self._psutil_proc = psutil.Process(active_pid)
                    # Prime the CPU calculation
                    self._psutil_proc.cpu_percent(interval=None)

                # Process RSS memory and delta CPU
                memory_mb = self._psutil_proc.memory_info().rss / (1024 * 1024)
                proc_cpu = self._psutil_proc.cpu_percent(interval=None)

                for child in self._psutil_proc.children(recursive=True):
                    try:
                        memory_mb += child.memory_info().rss / (1024 * 1024)
                        proc_cpu += child.cpu_percent(interval=None)
                    except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                        pass

                num_cores = psutil.cpu_count() or 1
                cpu_percent = min(100.0, proc_cpu / num_cores)
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                self._psutil_proc = None
        else:
            self._psutil_proc = None

        sys_mem = psutil.virtual_memory()
        
        # Check if server binary/jar is present
        cfg = settings.runtime_config
        is_installed = self.is_installed()

        # Assigned RAM & percent relative to allocated limit
        assigned_memory_mb = self.parse_memory_to_mb(cfg.get("max_ram", "2G"))
        memory_percent = round(min(100.0, (memory_mb / assigned_memory_mb) * 100), 1) if assigned_memory_mb > 0 else 0.0

        # Disk usage & configured disk limit
        disk_limit_gb = float(cfg.get("disk_limit_gb", 10.0) or 0)
        used_disk_bytes = self.get_data_dir_size_bytes()
        used_disk_mb = round(used_disk_bytes / (1024 * 1024), 1)

        try:
            usage = shutil.disk_usage(settings.data_dir)
            total_vol_mb = round(usage.total / (1024 * 1024), 1)
            free_vol_mb = round(usage.free / (1024 * 1024), 1)
        except Exception:
            total_vol_mb = 102400.0
            free_vol_mb = 51200.0

        if disk_limit_gb > 0:
            disk_limit_mb = round(disk_limit_gb * 1024, 1)
            disk_free_mb = max(0.0, round(disk_limit_mb - used_disk_mb, 1))
            disk_percent = round(min(100.0, (used_disk_mb / disk_limit_mb) * 100), 1)
        else:
            disk_limit_mb = total_vol_mb
            disk_free_mb = free_vol_mb
            disk_percent = round(min(100.0, (used_disk_mb / total_vol_mb) * 100), 1)

        # Server start time & uptime
        tz_name = os.getenv("TZ", "America/Guayaquil")
        try:
            tz = ZoneInfo(tz_name)
        except Exception:
            tz = None

        if self.started_at and status != "OFFLINE":
            uptime_seconds = int(time.time() - self.started_at)
            uptime_formatted = self.format_uptime(uptime_seconds)
            uptime_clock = self.format_uptime_clock(uptime_seconds)
            started_dt = datetime.fromtimestamp(self.started_at, tz=tz) if tz else datetime.fromtimestamp(self.started_at)
            started_at_str = started_dt.strftime("%Y-%m-%d %H:%M:%S")
        else:
            uptime_seconds = 0
            uptime_formatted = "Fuera de línea"
            uptime_clock = "00:00:00"
            started_at_str = "No iniciado"

        # MOTD and max-players from server.properties (cached by file mtime)
        motd = self._cached_server_properties.get("motd", "A Dockraft Minecraft Server")
        max_players = self._cached_server_properties.get("max_players", 20)
        prop_file = settings.data_dir / "server.properties"
        try:
            if prop_file.exists():
                mtime = prop_file.stat().st_mtime
                if mtime != self._cached_server_properties.get("mtime", 0.0):
                    with open(prop_file, "r", encoding="utf-8", errors="ignore") as pf:
                        for line in pf:
                            line = line.strip()
                            if line.startswith("motd="):
                                motd = line.split("=", 1)[1]
                            elif line.startswith("max-players="):
                                try:
                                    max_players = int(line.split("=", 1)[1])
                                except Exception:
                                    pass
                    self._cached_server_properties = {
                        "mtime": mtime,
                        "motd": motd,
                        "max_players": max_players
                    }
        except Exception:
            pass

        if not is_installed:
            server_name = "--"
            server_type = None
            server_version = None
            server_type_display = "--"
            motd = "Ningún servidor instalado"
            max_players = 0
            online_players_count = 0
            started_at_str = "--"
            uptime_formatted = "--"
            uptime_clock = "--"
            assigned_memory_mb = 0.0
            memory_percent = 0.0
        else:
            server_name = cfg.get("server_name", "Mi Servidor Dockraft")
            server_type = cfg.get("server_type", "paper")
            server_version = cfg.get("server_version", "1.21.4")
            server_type_display = "minecraft-bedrock" if server_type == "bedrock" else "minecraft-java"
            online_players_count = len(self.online_players)

        inst_row = db.get_instance(self.instance_id) if settings.multi_instance else None
        return {
            "instance_id": self.instance_id,
            "status": status,
            "is_installed": is_installed,
            "instance_name": settings.get_instance_label(),
            "display_address": (inst_row.get("display_address", "") if inst_row else ""),
            "mc_port": (int(inst_row["mc_port"]) if inst_row and inst_row.get("mc_port") else settings.get_configured_mc_port()),
            "suspended": bool(inst_row.get("suspended", 0)) if inst_row else False,
            "server_name": server_name,
            "server_type": server_type,
            "server_type_display": server_type_display,
            "server_version": server_version,
            "pid": active_pid,
            "cpu_percent": round(cpu_percent, 1),
            "memory_mb": round(memory_mb, 1),
            "assigned_memory_mb": round(assigned_memory_mb, 1),
            "memory_percent": memory_percent,
            "disk_used_mb": used_disk_mb,
            "disk_limit_mb": disk_limit_mb,
            "disk_free_mb": disk_free_mb,
            "disk_percent": disk_percent,
            "host_memory_total_mb": round(sys_mem.total / (1024 * 1024), 1),
            "host_memory_available_mb": round(sys_mem.available / (1024 * 1024), 1),
            "host_cpu_percent": psutil.cpu_percent(interval=None),
            "started_at": self.started_at,
            "started_at_str": started_at_str,
            "uptime_seconds": uptime_seconds,
            "uptime_formatted": uptime_formatted,
            "uptime_clock": uptime_clock,
            "timezone": tz_name,
            "online_players": online_players_count,
            "max_players": max_players,
            "motd": motd,
            "tps": self.current_tps if status == "RUNNING" else {
                "1m": None, "5m": None, "15m": None, "status": "offline"
            }
        }

    async def broadcast_message(self, message: Dict[str, Any]) -> None:
        """Sends a JSON message to all connected and still-authenticated clients."""
        from app.core.security import resolve_active_ws_token
        dead_sockets: List[WebSocket] = []
        for ws, tok in list(self.connected_websockets.items()):
            resolved_tok = resolve_active_ws_token(tok)
            if not resolved_tok:
                dead_sockets.append(ws)
                try:
                    await ws.close(code=4001)
                except Exception:
                    pass
                continue
            if resolved_tok != tok:
                self.connected_websockets[ws] = resolved_tok
            try:
                await ws.send_json(message)
            except Exception:
                dead_sockets.append(ws)
        for ws in dead_sockets:
            self.connected_websockets.pop(ws, None)

    def _append_log(self, text: str) -> None:
        # deque(maxlen=1000) handles eviction automatically — no manual pop needed
        self.log_buffer.append(text)

    async def _handle_player_event(self, player: str, joined: bool) -> None:
        """Handles player connection/disconnection tracking and webhook dispatch."""
        from app.core.player_manager import _validate_player_name
        clean_player = _validate_player_name((player or "").strip().lstrip(":"))
        if not clean_player:
            return
        if joined:
            self.online_players.add(clean_player)
        else:
            self.online_players.discard(clean_player)

        try:
            from app.core.player_manager import player_manager
            if joined:
                await asyncio.to_thread(player_manager.record_connection, clean_player)
            else:
                await asyncio.to_thread(player_manager.record_disconnection, clean_player)
        except Exception:
            pass

        try:
            from app.core.webhook_manager import webhook_manager as wh
            s_info = wh._get_server_info()
            event_type = "player_join" if joined else "player_leave"
            title = "👤 Jugador Conectado" if joined else "👤 Jugador Desconectado"
            desc = (
                f"El jugador **{clean_player}** se ha conectado al servidor."
                if joined
                else f"El jugador **{clean_player}** ha salido del servidor."
            )
            color = 0x238636 if joined else 0xd29922
            status_text = (
                f"🟢 Conectado ({len(self.online_players)} online)"
                if joined
                else f"⚪ Desconectado ({len(self.online_players)} online)"
            )

            wh.dispatch(
                event_type,
                title,
                desc,
                color=color,
                fields=[
                    {"name": "🎮 Servidor", "value": f"`{s_info['name']}`", "inline": True},
                    {"name": "👤 Jugador", "value": f"`{clean_player}`", "inline": True},
                    {"name": "📊 Estado", "value": status_text, "inline": True},
                ],
            )
        except Exception:
            pass

    @staticmethod
    def _is_chat_line(clean_ansi: str) -> bool:
        """Detects player chat lines so untrusted chat text cannot trigger control-plane parsers."""
        if not clean_ansi:
            return False
        if re.search(r'\[Async Chat Thread[^\]]*\]:\s*(?:\[Not Secure\]\s*)?<[^>]{1,32}>\s+', clean_ansi, re.IGNORECASE):
            return True
        stripped = re.sub(r'^\[\d{2}:\d{2}:\d{2}\s+(?:INFO|WARN|WARNING|ADVERTENCIA|ERROR)\]:\s*', '', clean_ansi.strip())
        stripped = re.sub(r'^\[(?:INFO|WARN|WARNING|ADVERTENCIA|ERROR)\]\s*', '', stripped)
        return bool(re.match(r'^(?:\[Not Secure\]\s*)?<[^>]{1,32}>\s+', stripped))

    async def _read_stream(self, stream: asyncio.StreamReader) -> None:
        """Reads stdout/stderr from process line by line."""
        from app.core.player_manager import _validate_player_name
        while True:
            try:
                line_bytes = await stream.readline()
                if not line_bytes:
                    break
                line = line_bytes.decode("utf-8", errors="replace").rstrip("\r\n")
                suppress_console = False

                clean_ansi = re.sub(r'\x1b\[[0-9;]*[a-zA-Z]', '', line)
                is_chat = self._is_chat_line(clean_ansi)

                # Check if server is running
                if self.status == "STARTING":
                    if ("Done (" in line or "Done (" in clean_ansi or
                        "Server started." in clean_ansi or "For help, type" in clean_ansi or
                        "Listening on" in clean_ansi):
                        self.status = "RUNNING"
                        await self.broadcast_message({"type": "status", "status": self.status})
                        try:
                            from app.core.webhook_manager import webhook_manager as wh
                            s_info = wh._get_server_info()
                            wh.dispatch(
                                "server_start",
                                "🟢 Servidor Iniciado",
                                "El servidor de Minecraft ha iniciado correctamente y está accesible para los jugadores.",
                                color=0x2ea043,
                                fields=[
                                    {"name": "🎮 Servidor", "value": f"`{s_info['name']}`", "inline": True},
                                    {"name": "📦 Tipo / Versión", "value": f"`{s_info['label']}`", "inline": True},
                                    {"name": "📊 Estado", "value": "🟢 En Línea", "inline": True}
                                ]
                            )
                        except Exception:
                            pass

                # Check if server halted due to EULA
                if not is_chat and ("agree to the EULA" in line or "agree to the EULA" in clean_ansi or "Go to eula.txt" in line):
                    await self.broadcast_message({"type": "eula_required"})

                # Track player join/leave for live player count and player history
                if not is_chat and ("joined the game" in line or "joined the game" in clean_ansi):
                    parts = clean_ansi.split("joined the game")[0].strip().split()
                    if parts:
                        player = parts[-1].lstrip(":")
                        await self._handle_player_event(player, joined=True)
                elif not is_chat and ("left the game" in line or "left the game" in clean_ansi):
                    parts = clean_ansi.split("left the game")[0].strip().split()
                    if parts:
                        player = parts[-1].lstrip(":")
                        await self._handle_player_event(player, joined=False)
                elif not is_chat and ("Player connected:" in line or "Player connected:" in clean_ansi):
                    parts = clean_ansi.split("Player connected:")[1].strip().split(",")
                    if parts:
                        player = parts[0].strip()
                        await self._handle_player_event(player, joined=True)
                elif not is_chat and ("Player disconnected:" in line or "Player disconnected:" in clean_ansi):
                    parts = clean_ansi.split("Player disconnected:")[1].strip().split(",")
                    if parts:
                        player = parts[0].strip()
                        await self._handle_player_event(player, joined=False)

                # Check for silent list responses from automated polling
                now_ts = time.time()
                if (now_ts - self._silent_list_time) < 4.0:
                    if re.search(r'issued server command:\s*/?list\b', clean_ansi, re.IGNORECASE):
                        suppress_console = True
                    elif (
                        "players online:" in clean_ansi.lower()
                        or "jugadores en linea" in clean_ansi.lower()
                        or "jugadores en línea" in clean_ansi.lower()
                        or re.search(r'(?:There are|Hay)\s+\d+.*(?:players|jugadores)', clean_ansi, re.IGNORECASE)
                    ):
                        suppress_console = True

                # Authoritative player reconciliation: the tps poller periodically issues
                # "list"; the server replies "There are N ... online: name1, name2".
                # Supports Vanilla, Paper, and Essentials (Spanish & English)
                if not is_chat and ("players online:" in clean_ansi or "jugadores en linea" in clean_ansi.lower() or "jugadores en línea" in clean_ansi.lower()) and self.status in ("RUNNING", "STARTING"):
                    try:
                        if re.search(r'Hay 0 jugadores|There are 0 (?:of|\/)', clean_ansi, re.IGNORECASE) or "0 players online" in clean_ansi.lower():
                            self.online_players.clear()
                        elif "online:" in clean_ansi.lower():
                            after = clean_ansi.split("online:", 1)[1].strip()
                            raw_names = [_validate_player_name(n.strip().lstrip(":")) for n in after.split(",") if n.strip()]
                            valid_names = {n for n in raw_names if n}
                            if after == ":" or not valid_names:
                                self.online_players.clear()
                            else:
                                self.online_players = valid_names
                        elif "en linea:" in clean_ansi.lower() or "en línea:" in clean_ansi.lower():
                            sep = "en linea:" if "en linea:" in clean_ansi.lower() else "en línea:"
                            after = clean_ansi.split(sep, 1)[1].strip()
                            raw_names = [_validate_player_name(n.strip().lstrip(":")) for n in after.split(",") if n.strip()]
                            valid_names = {n for n in raw_names if n}
                            if after == ":" or not valid_names:
                                self.online_players.clear()
                            else:
                                self.online_players = valid_names
                    except Exception:
                        pass

                # Intercept Plugin Update notices in console output
                if not is_chat:
                    try:
                        from app.core.plugin_manager import plugin_manager
                        plugin_manager.handle_console_line(clean_ansi)
                    except Exception:
                        pass

                # Intercept TPS line (Paper / Purpur / Spigot / Fabric Carpet)
                tps_m = None if is_chat else re.search(r'TPS from last 1m, 5m, 15m:\s*([0-9\.\*]+)[,\s]+([0-9\.\*]+)[,\s]+([0-9\.\*]+)', clean_ansi)
                if tps_m:
                    if (now_ts - self._silent_tps_time) < 4.0:
                        suppress_console = True
                        self._silent_tps_time = 0.0

                    try:
                        t1 = float(tps_m.group(1).replace('*', ''))
                        t5 = float(tps_m.group(2).replace('*', ''))
                        t15 = float(tps_m.group(3).replace('*', ''))
                        t1 = min(20.0, max(0.0, t1))
                        t5 = min(20.0, max(0.0, t5))
                        t15 = min(20.0, max(0.0, t15))
                        st = "optimal" if t1 >= 19.5 else ("moderate" if t1 >= 16.0 else "lag")
                        self.current_tps = {
                            "1m": round(t1, 2),
                            "5m": round(t5, 2),
                            "15m": round(t15, 2),
                            "status": st
                        }
                        await self.broadcast_message({"type": "tps", "data": self.current_tps})

                        # Low TPS / Lag Detection and Proactive Notification
                        now = time.time()
                        if t1 < 15.0:
                            self._consecutive_low_tps += 1
                            # Trigger alert after 2 consecutive low checks and 20 min cooldown (1200s)
                            if self._consecutive_low_tps >= 2 and (now - self._last_tps_alert_time > 1200):
                                self._last_tps_alert_time = now
                                self._tps_alert_active = True
                                try:
                                    from app.core.webhook_manager import webhook_manager as wh
                                    s_info = wh._get_server_info()
                                    wh.dispatch(
                                        "low_tps",
                                        "⚠️ Alerta de Rendimiento (TPS Bajos)",
                                        f"El servidor de Minecraft está experimentando lag sostenido. TPS actual: **{t1:.1f} / 20.0** (1m: {t1:.1f}, 5m: {t5:.1f}).",
                                        color=0xd29922 if t1 >= 12.0 else 0xda3633,
                                        fields=[
                                            {"name": "🎮 Servidor", "value": f"`{s_info['name']}`", "inline": True},
                                            {"name": "📊 TPS Actual", "value": f"`{t1:.1f} / 20.0`", "inline": True},
                                            {"name": "⚡ Estado", "value": "⚠️ Lag Sostenido" if t1 >= 12.0 else "🚨 Lag Crítico", "inline": True}
                                        ]
                                    )
                                except Exception:
                                    pass
                        elif t1 >= 18.5:
                            self._consecutive_low_tps = 0
                            self._tps_alert_active = False
                    except Exception:
                        pass

                # Broadcast line to connected WebSocket clients if not suppressed
                if not suppress_console:
                    self._append_log(line)
                    await self.broadcast_message({"type": "log", "data": line})

            except Exception as loop_err:
                logger.error("[Dockraft] Error in _read_stream: %s", loop_err)

    async def _process_supervisor(self) -> None:
        """Monitors the sub-process until completion."""
        if not self.process:
            return
        
        await self.process.wait()
        if self._tps_poller_task and not self._tps_poller_task.done():
            self._tps_poller_task.cancel()
            self._tps_poller_task = None

        if self._stop_task and not self._stop_task.done():
            self._stop_task.cancel()
            self._stop_task = None

        prev_status = self.status
        is_intentional = self._intentional_stop or (prev_status == "STOPPING")
        self._intentional_stop = False

        run_start_time = self.started_at
        self.status = "OFFLINE"
        self.started_at = None
        self.online_players.clear()
        exit_code = self.process.returncode
        msg = f"[Dockraft] Server stopped with exit code: {exit_code}"
        self._append_log(msg)
        await self.broadcast_message({"type": "log", "data": msg})
        await self.broadcast_message({"type": "status", "status": "OFFLINE"})
        self.process = None

        # Auto-diagnose crash ONLY if stopped unexpectedly
        if not is_intentional and exit_code != 0:
            try:
                from app.core.diagnostic_manager import diagnostic_manager
                diag = diagnostic_manager.analyze_diagnostics(
                    since_timestamp=run_start_time,
                    exit_code=exit_code
                )
                if diag.get("has_issue"):
                    await self.broadcast_message({"type": "crash_diagnostics", "data": diag})
            except Exception:
                pass

        try:
            from app.core.webhook_manager import webhook_manager as wh
            s_info = wh._get_server_info()
            if is_intentional or exit_code == 0:
                wh.dispatch(
                    "server_stop",
                    "🛑 Servidor Detenido",
                    f"El servidor de Minecraft se ha detenido de forma segura (código de salida {exit_code}).",
                    color=0x8b949e,
                    fields=[
                        {"name": "🎮 Servidor", "value": f"`{s_info['name']}`", "inline": True},
                        {"name": "📦 Tipo / Versión", "value": f"`{s_info['label']}`", "inline": True},
                        {"name": "📊 Estado", "value": f"🛑 Detenido ({exit_code})", "inline": True}
                    ]
                )
            else:
                wh.dispatch(
                    "server_crash",
                    "⚠️ Caída Inesperada del Servidor (Crash)",
                    f"¡Alerta! El servidor de Minecraft ha finalizado inesperadamente con código de salida {exit_code}.",
                    color=0xda3633,
                    fields=[
                        {"name": "🎮 Servidor", "value": f"`{s_info['name']}`", "inline": True},
                        {"name": "📦 Tipo / Versión", "value": f"`{s_info['label']}`", "inline": True},
                        {"name": "📊 Estado", "value": f"⚠️ Crash ({exit_code})", "inline": True}
                    ]
                )
        except Exception:
            pass

        # Crash Detection and Auto-restart with crash-loop backoff protection (only on non-intentional unexpected crashes)
        if not is_intentional and exit_code != 0:
            crash_detection_enabled = settings.runtime_config.get("crash_detection", True)
            if crash_detection_enabled:
                now = time.time()
                # Prune crashes older than 120 seconds
                self._recent_crashes = [t for t in self._recent_crashes if now - t < 120.0]

                if len(self._recent_crashes) >= 3:
                    loop_msg = "[Dockraft] ¡Alerta! Se detectaron 3 caídas en menos de 2 minutos. Auto-reinicio pausado para evitar saturación del sistema."
                    self._append_log(loop_msg)
                    await self.broadcast_message({"type": "log", "data": loop_msg})
                else:
                    self._recent_crashes.append(now)
                    restart_msg = f"[Dockraft] Caída inesperada detectada (código {exit_code}). Reiniciando servidor automáticamente en 3 segundos (intento {len(self._recent_crashes)}/3)..."
                    self._append_log(restart_msg)
                    await self.broadcast_message({"type": "log", "data": restart_msg})
                    self._restart_task = asyncio.create_task(self._delayed_restart(3))

    async def _delayed_restart(self, delay: int = 3) -> None:
        """Safely restarts the server after a short delay and cleans stale locks."""
        await asyncio.sleep(delay)
        if self.get_status() == "OFFLINE" and self.is_installed():
            self.clean_stale_session_locks()
            await self.start_server()

    @staticmethod
    def _filter_safe_jvm_flags(custom_flags: str) -> List[str]:
        """Validates custom JVM flags against an allowlist pattern."""
        if not custom_flags:
            return []
        _safe_flag_re = re.compile(
            r'^(-X[a-zA-Z0-9:+\-=%.,@/]+|-XX:[+\-]?[a-zA-Z0-9=:.,]+|-D[a-zA-Z0-9._\-]+=\S*|-ea|-da|-server|-client)$'
        )
        _blocked_prefixes = ("-XX:OnOutOfMemoryError", "-XX:OnError", "-XX:AbortVMOnException")
        validated_flags: List[str] = []
        for flag in custom_flags.split():
            if _safe_flag_re.match(flag) and not flag.startswith(_blocked_prefixes):
                validated_flags.append(flag)
            else:
                logger.warning("[Dockraft] WARNING: Flag JVM descartado por no pasar validación: '%s'", flag)
        return validated_flags

    async def start_server(self) -> Dict[str, Any]:
        """Starts the configured Minecraft server."""
        inst_row = db.get_instance(self.instance_id) if settings.multi_instance else None
        if inst_row and inst_row.get("suspended"):
            return {"status": "error", "message": "Esta instancia está suspendida por el administrador y no puede iniciarse."}

        rogue = self.find_running_server_processes()
        if rogue or self.get_status() != "OFFLINE":
            pid_info = f" (PID {rogue[0].pid})" if rogue else ""
            return {"status": "error", "message": f"Ya existe un proceso del servidor en ejecución{pid_info}. Detén o fuerza la finalización (Kill) antes de iniciar."}

        # Clean any stale session.lock files left by previous crashes
        self.clean_stale_session_locks()

        cfg = settings.runtime_config
        server_type = cfg.get("server_type", "paper")
        server_file = cfg.get("server_file", "server.jar")
        server_path = settings.data_dir / server_file

        # Check file existence
        if not server_path.exists():
            # Check if Bedrock binary exists
            bedrock_candidate = settings.data_dir / "bedrock_server"
            bedrock_candidate_win = settings.data_dir / "bedrock_server.exe"
            if server_type == "bedrock":
                if bedrock_candidate.exists():
                    server_path = bedrock_candidate
                elif bedrock_candidate_win.exists():
                    server_path = bedrock_candidate_win
                else:
                    return {"status": "error", "message": f"Bedrock server binary not found in {settings.data_dir}"}
            elif server_type in ("forge", "neoforge"):
                forge_bat = settings.data_dir / "run.bat"
                forge_sh = settings.data_dir / "run.sh"
                if sys.platform == "win32" and forge_bat.exists():
                    server_path = forge_bat
                elif forge_sh.exists():
                    server_path = forge_sh
                elif forge_bat.exists():
                    server_path = forge_bat
                else:
                    return {"status": "error", "message": f"Server file '{server_file}' not found in {settings.data_dir}. Please download or upload one first."}
            else:
                return {"status": "error", "message": f"Server file '{server_file}' not found in {settings.data_dir}. Please download or upload one first."}

        # Ensure server.properties exists and its ports stay aligned with instance MC_PORT
        ensure_initial_server_properties(
            settings.data_dir,
            server_type=server_type,
            server_name=cfg.get("server_name", "Mi Servidor Dockraft"),
            instance_dir=settings.instance_dir,
            sync_initial_defaults=False,
        )
        if self.instance_id != "default" and inst_row and inst_row.get("mc_port"):
            update_server_properties_port(
                settings.data_dir / "server.properties",
                int(inst_row["mc_port"]),
                server_type=server_type,
            )

        # Auto-heal any missing required mod dependencies in mods/ before launching JVM
        if str(server_type).lower() in ("fabric", "quilt", "neoforge", "forge") and (settings.data_dir / "mods").is_dir():
            try:
                from app.core.modpack_manager import modpack_manager

                async def _log_heal(msg: str) -> None:
                    self._append_log(msg)
                    await self.broadcast_message({"type": "log", "data": msg})

                await modpack_manager.auto_heal_missing_server_dependencies(log_cb=_log_heal)

                avail_majors = await asyncio.to_thread(JavaManager.get_available_java_majors)
                mc_ver_cfg = str(cfg.get("server_version") or "").strip()
                pref_java = JavaManager.get_recommended_java(mc_ver_cfg) if mc_ver_cfg else 21
                target_java = await asyncio.to_thread(
                    modpack_manager.select_compatible_java_major,
                    settings.data_dir / "mods",
                    avail_majors,
                    pref_java,
                )
                if target_java:
                    cur_java = str(cfg.get("java_path") or "java").strip()
                    cur_java_ver = await asyncio.to_thread(JavaManager.get_java_version, cur_java)
                    cur_ok = cur_java_ver is not None and await asyncio.to_thread(
                        modpack_manager.is_java_major_compatible_with_mods,
                        settings.data_dir / "mods",
                        cur_java_ver,
                    )
                    if not cur_ok and cur_java_ver != target_java:
                        better_java = await asyncio.to_thread(JavaManager.get_java_for_major, target_java, True)
                        if better_java:
                            settings.save_runtime_config({"java_path": better_java})
                            cfg = settings.runtime_config
                            await _log_heal(
                                f"[Dockraft] Mods activos requieren Java {target_java} "
                                f"(actual: {cur_java_ver or '?'}). Cambiando runtime automáticamente a {better_java}."
                            )
                else:
                    min_java = await asyncio.to_thread(
                        modpack_manager.detect_required_java_major, settings.data_dir / "mods"
                    )
                    if min_java:
                        await _log_heal(
                            f"[Dockraft] ADVERTENCIA: No se encontró un runtime Java compatible en el sistema para los mods instalados."
                        )
            except Exception as heal_exc:
                logger.warning("[ProcessManager] Auto-heal mod dependencies warning: %s", heal_exc)

        # Build command line
        cmd: List[str] = []
        env = build_sanitized_subprocess_env({"DOCKRAFT_INSTANCE_ID": self.instance_id})
        cpu_cores = int(cfg.get("cpu_cores", 0) or 0)
        is_client_owned = False
        if settings.multi_user and inst_row and inst_row.get("owner_id"):
            owner = db.get_user_by_id(int(inst_row["owner_id"]))
            is_client_owned = bool(owner and owner.get("role") != "admin")
        if is_client_owned and inst_row and inst_row.get("max_cpu_cores"):
            max_cores = int(inst_row["max_cpu_cores"])
            cpu_cores = max_cores if cpu_cores <= 0 else min(cpu_cores, max_cores)

        if server_type == "bedrock":
            # Bedrock Native Binary
            if sys.platform != "win32":
                try:
                    os.chmod(server_path, 0o755)
                except Exception:
                    pass
                env["LD_LIBRARY_PATH"] = f".:{env.get('LD_LIBRARY_PATH', '')}"
            cmd = [str(server_path)]
        elif server_type in ("forge", "neoforge") and (
            server_file in ("run.sh", "run.bat")
            or (settings.data_dir / "run.sh").exists()
            or (sys.platform == "win32" and (settings.data_dir / "run.bat").exists())
        ):
            # Modern Forge / NeoForge with run.sh / run.bat launcher
            run_script = settings.data_dir / "run.sh"
            if sys.platform != "win32":
                try:
                    os.chmod(run_script, 0o755)
                except Exception:
                    pass

            # Write memory & processor limits to user_jvm_args.txt for Forge
            _ram_re = re.compile(r'^\d+[MGmg]$')
            min_ram = str(cfg.get("min_ram", "1G")).strip()
            max_ram = str(cfg.get("max_ram", "2G")).strip()
            if not _ram_re.match(min_ram):
                min_ram = "1G"
            if not _ram_re.match(max_ram):
                max_ram = "2G"
            if is_client_owned and inst_row and inst_row.get("max_ram_mb"):
                cap_mb = int(inst_row["max_ram_mb"])
                if self.parse_memory_to_mb(max_ram) > cap_mb:
                    max_ram = f"{cap_mb}M"
                if self.parse_memory_to_mb(min_ram) > cap_mb:
                    min_ram = f"{cap_mb}M"
            jvm_args = [f"-Xms{min_ram}", f"-Xmx{max_ram}"]
            if cpu_cores > 0:
                jvm_args.append(f"-XX:ActiveProcessorCount={cpu_cores}")
            custom_flags = cfg.get("custom_jvm_flags", "").strip()
            if custom_flags:
                jvm_args.extend(self._filter_safe_jvm_flags(custom_flags))

            user_args_file = settings.data_dir / "user_jvm_args.txt"
            atomic_write_text(user_args_file, "\n".join(jvm_args) + "\n")

            java_bin_cfg = str(cfg.get("java_path", "java") or "java").strip()
            if java_bin_cfg != "java":
                jb_path = Path(java_bin_cfg)
                if jb_path.is_file():
                    bin_dir = str(jb_path.resolve().parent)
                    env["PATH"] = f"{bin_dir}{os.pathsep}{env.get('PATH', '')}"
                    env["JAVA_HOME"] = str(jb_path.resolve().parent.parent)

            if sys.platform == "win32":
                run_bat = settings.data_dir / "run.bat"
                if run_bat.exists():
                    try:
                        bat_txt = run_bat.read_text(encoding="utf-8", errors="replace")
                        cleaned_bat = re.sub(r"(?im)^\s*pause\b.*$", "", bat_txt)
                        if cleaned_bat != bat_txt:
                            atomic_write_text(run_bat, cleaned_bat)
                    except Exception:
                        pass
                cmd = ["cmd.exe", "/c", str(run_bat if run_bat.exists() else run_script), "nogui"]
            else:
                cmd = ["bash", str(run_script), "nogui"]
        else:
            # Java Server (Paper, Purpur, Vanilla, Fabric, Legacy Forge)
            java_bin = cfg.get("java_path", "java")
            _ram_re = re.compile(r'^\d+[MGmg]$')
            min_ram = str(cfg.get("min_ram", "1G")).strip()
            max_ram = str(cfg.get("max_ram", "2G")).strip()
            if not _ram_re.match(min_ram):
                min_ram = "1G"
            if not _ram_re.match(max_ram):
                max_ram = "2G"
            if is_client_owned and inst_row and inst_row.get("max_ram_mb"):
                cap_mb = int(inst_row["max_ram_mb"])
                if self.parse_memory_to_mb(max_ram) > cap_mb:
                    max_ram = f"{cap_mb}M"
                if self.parse_memory_to_mb(min_ram) > cap_mb:
                    min_ram = f"{cap_mb}M"

            cmd = [java_bin, f"-Xms{min_ram}", f"-Xmx{max_ram}"]

            if cpu_cores > 0:
                cmd.append(f"-XX:ActiveProcessorCount={cpu_cores}")

            if cfg.get("aikar_flags", True):
                cmd.extend(AIKAR_FLAGS)

            custom_flags = cfg.get("custom_jvm_flags", "").strip()
            if custom_flags:
                cmd.extend(self._filter_safe_jvm_flags(custom_flags))

            cmd.extend(["-jar", str(server_path), "nogui"])

        if self._stop_task and not self._stop_task.done():
            self._stop_task.cancel()
            self._stop_task = None
        self._intentional_stop = False

        self.status = "STARTING"
        msg = f"[Dockraft] Starting command: {' '.join(cmd)}"
        self._append_log(msg)
        await self.broadcast_message({"type": "log", "data": msg})
        await self.broadcast_message({"type": "status", "status": self.status})

        try:
            extra_kw = {"creationflags": 0x08000000} if sys.platform == "win32" else {}
            self.process = await asyncio.create_subprocess_exec(
                *cmd,
                cwd=str(settings.data_dir),
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
                env=env,
                **extra_kw,
            )
            self.started_at = time.time()
            self.last_start_time = self.started_at
            self.online_players.clear()

            # Clear stale plugin update notices from the previous session so that
            # plugins which were already updated don't keep appearing as outdated.
            try:
                from app.core.plugin_manager import plugin_manager
                plugin_manager.clear_for_server_start()
            except Exception:
                pass

            # Start background stream reading
            self._reader_task = asyncio.create_task(self._read_stream(self.process.stdout))
            self._supervisor_task = asyncio.create_task(self._process_supervisor())
            self._tps_poller_task = asyncio.create_task(self._tps_poller_loop())

            try:
                activity_manager.log(
                    category="server",
                    action="Servidor iniciado",
                    details=f"Tipo: {server_type} | Versión: {cfg.get('server_version', 'Desconocida')}",
                    user="admin",
                    status="success"
                )
            except Exception:
                pass

            return {"status": "success", "message": "Server started"}
        except Exception as e:
            self.status = "OFFLINE"
            self.process = None
            err_msg = f"[Dockraft] Error starting server: {str(e)}"
            self._append_log(err_msg)
            await self.broadcast_message({"type": "log", "data": err_msg})
            return {"status": "error", "message": str(e)}

    async def stop_server(self) -> Dict[str, Any]:
        """Sends 'stop' command to server stdin and waits for graceful shutdown."""
        rogue = self.find_running_server_processes()
        if (not self.process or self.process.returncode is not None) and not rogue:
            return {"status": "error", "message": "Server is not running"}

        self._intentional_stop = True
        self.status = "STOPPING"
        await self.broadcast_message({"type": "status", "status": self.status})

        if self.process and self.process.returncode is None and self.process.stdin:
            await self.send_command("stop")
            # The attached process supervisor (_process_supervisor) will reset the state
            # when the process exits; a watchdog force-kills it if it hangs.
            if self._stop_task and not self._stop_task.done():
                self._stop_task.cancel()
            target_pid = self.process.pid
            self._stop_task = asyncio.create_task(self._delayed_kill_check(target_pid=target_pid, timeout=25))
        elif rogue:
            # Unattached / orphaned server process (e.g. survived a panel restart).
            # There is no attached supervisor, so terminate it and watch until OFFLINE,
            # otherwise the status would remain stuck in STOPPING forever.
            for p in rogue:
                try:
                    p.terminate()
                except Exception:
                    pass
            if self._stop_task and not self._stop_task.done():
                self._stop_task.cancel()
            self._stop_task = asyncio.create_task(self._watch_orphan_stop(timeout=25))

        try:
            activity_manager.log(
                category="server",
                action="Servidor detenido",
                details="Solicitud de detención ordenada",
                user="admin",
                status="info"
            )
        except Exception:
            pass
        return {"status": "success", "message": "Stop command sent"}

    async def _watch_orphan_stop(self, timeout: int = 25) -> None:
        """Waits for an unattached server process to exit and resets state to OFFLINE."""
        try:
            for _ in range(timeout):
                await asyncio.sleep(1)
                if self.get_status() == "OFFLINE":
                    break
            if self.get_status() != "OFFLINE":
                await self.kill_server()
                return

            # Orphaned process stopped but no supervisor exists to finalize state.
            self.status = "OFFLINE"
            self.started_at = None
            self._psutil_proc = None
            self.online_players.clear()
            self.clean_stale_session_locks()
            msg = "[Dockraft] Server stopped."
            self._append_log(msg)
            await self.broadcast_message({"type": "log", "data": msg})
            await self.broadcast_message({"type": "status", "status": "OFFLINE"})
        except asyncio.CancelledError:
            pass

    async def _delayed_kill_check(self, target_pid: Optional[int] = None, timeout: int = 25) -> None:
        try:
            await asyncio.sleep(timeout)
            if self.status == "STOPPING":
                target_running = False
                if self.process and self.process.returncode is None:
                    if target_pid is None or self.process.pid == target_pid:
                        target_running = True

                rogue = [p for p in self.find_running_server_processes() if target_pid is None or p.pid == target_pid]
                if target_running or rogue:
                    msg = "[Dockraft] Server did not stop in time. Terminating forcibly..."
                    self._append_log(msg)
                    await self.broadcast_message({"type": "log", "data": msg})
                    await self.kill_server()
        except asyncio.CancelledError:
            pass

    async def restart_server(self) -> Dict[str, Any]:
        """Stops and automatically restarts once offline."""
        if self.get_status() != "OFFLINE":
            await self.stop_server()
            # Wait until it is offline
            for _ in range(25):
                await asyncio.sleep(1)
                if self.get_status() == "OFFLINE":
                    break
            if self.get_status() != "OFFLINE":
                await self.kill_server()

        await asyncio.sleep(1)
        return await self.start_server()

    async def kill_server(self) -> Dict[str, Any]:
        """Immediately terminates the process and any orphaned server processes."""
        self._intentional_stop = True
        if self._stop_task and not self._stop_task.done():
            self._stop_task.cancel()
            self._stop_task = None

        if self.process and self.process.returncode is None:
            try:
                parent = psutil.Process(self.process.pid)
                for child in parent.children(recursive=True):
                    try:
                        child.kill()
                    except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                        pass
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                pass
            try:
                self.process.kill()
            except Exception:
                pass

        for p in self.find_running_server_processes():
            try:
                p.kill()
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                pass

        await asyncio.sleep(0.5)

        self.status = "OFFLINE"
        self.process = None
        self._psutil_proc = None
        self.started_at = None
        self.online_players.clear()

        # Clean stale session.lock so future boots succeed cleanly
        self.clean_stale_session_locks()

        msg = "[Dockraft] Server process forcibly terminated (Kill)."
        self._append_log(msg)
        await self.broadcast_message({"type": "log", "data": msg})
        await self.broadcast_message({"type": "status", "status": "OFFLINE"})

        try:
            activity_manager.log(
                category="server",
                action="Apagado forzado (Kill)",
                details="Proceso de servidor finalizado forzosamente",
                user="admin",
                status="warning"
            )
        except Exception:
            pass

        return {"status": "success", "message": "Server forcibly killed"}

    async def _tps_poller_loop(self) -> None:
        """Periodically requests 'tps' (Paper/Purpur/Spigot-like) and reconciles the
        online player list via a silent 'list' command every ~3 minutes to avoid
        stale players. 'tps' is only sent to engines that support it (Vanilla/Forge/
        Fabric would log an 'unknown command' error every cycle)."""
        await asyncio.sleep(15)
        poll_tick = 0
        tps_supported = ("paper", "purpur", "folia", "velocity", "spigot")
        while self.get_status() == "RUNNING":
            try:
                cfg = settings.runtime_config
                server_type = str(cfg.get("server_type", "paper")).lower()
                if server_type != "bedrock":
                    if server_type in tps_supported:
                        await self.send_command("tps", echo=False)
                    poll_tick += 1
                    if poll_tick % 4 == 0:
                        await self.send_command("list", echo=False)
                await asyncio.sleep(45)
            except asyncio.CancelledError:
                break
            except Exception:
                await asyncio.sleep(45)

    async def send_command(self, cmd_text: str, echo: bool = True, user: str = "admin") -> Dict[str, Any]:
        """Writes command to process stdin and records the activity."""
        clean_cmd = (cmd_text or "").replace("\r", " ").replace("\n", " ").replace("\x00", "").strip()
        if not clean_cmd:
            return {"status": "error", "message": "Empty command"}

        # If server is not running or stdin is not available
        if not self.process or not self.process.stdin or self.process.returncode is not None:
            if echo:
                log_echo = f"> {clean_cmd}"
                fail_echo = f"[Dockraft] Servidor no disponible ({self.status}). No se pudo ejecutar el comando: {clean_cmd}"
                self._append_log(log_echo)
                self._append_log(fail_echo)
                await self.broadcast_message({"type": "log", "data": f"{log_echo}\n{fail_echo}"})
            try:
                activity_manager.log(
                    category="console",
                    action="Comando no ejecutado",
                    details=clean_cmd,
                    user=user or "admin",
                    status="warning"
                )
            except Exception:
                pass
            return {"status": "error", "message": f"Server is not running (status: {self.status})"}

        try:
            if not echo:
                clean_low = clean_cmd.lower().lstrip("/")
                if clean_low == "tps":
                    self._silent_tps_time = time.time()
                elif clean_low == "list":
                    self._silent_list_time = time.time()

            self.process.stdin.write(f"{clean_cmd}\n".encode("utf-8"))
            await self.process.stdin.drain()
            if echo:
                # Echo command to log
                log_echo = f"> {clean_cmd}"
                self._append_log(log_echo)
                await self.broadcast_message({"type": "log", "data": log_echo})
                try:
                    activity_manager.log(
                        category="console",
                        action="Comando ejecutado",
                        details=clean_cmd,
                        user=user or "admin",
                        status="success"
                    )
                except Exception:
                    pass
            return {"status": "success"}
        except Exception as e:
            if echo:
                err_echo = f"[Dockraft] Error al enviar comando: {e}"
                self._append_log(err_echo)
                await self.broadcast_message({"type": "log", "data": err_echo})
            try:
                activity_manager.log(
                    category="console",
                    action="Fallo de comando",
                    details=f"{clean_cmd} (Error: {e})",
                    user=user or "admin",
                    status="error"
                )
            except Exception:
                pass
            return {"status": "error", "message": str(e)}

process_manager = ScopedManagerProxy("process_manager")
