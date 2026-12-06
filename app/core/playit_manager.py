import asyncio
import logging
import os
import re
import shutil
import sys
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional, Set, Tuple

import psutil

from app.config import settings
from app.core.database import db
from app.core.fs_utils import atomic_write_text
from app.core.security import build_sanitized_subprocess_env

logger = logging.getLogger("dockraft.playit")

_CLAIM_URL_RE = re.compile(r"(https://playit\.gg/claim/[A-Za-z0-9_-]+)")
_TUNNEL_MAP_RE = re.compile(
    r"([a-zA-Z0-9.-]+(?:\.joinmc\.link|\.ply\.gg|\.playit\.gg):(\d+))\s*(?:=>|->)\s*([0-9a-zA-Z.:_-]+):(\d+)"
)
_GENERIC_TUNNEL_RE = re.compile(
    r"\b([a-zA-Z0-9.-]+\.(?:joinmc\.link|ply\.gg|playit\.gg):(\d+))\b"
)


class PlayitManager:
    """Supervises an optional embedded Playit.gg agent and collects live network/tunnel telemetry."""

    _PING_CACHE_TTL = 15.0

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.process: Optional[asyncio.subprocess.Process] = None
        self._reader_task: Optional[asyncio.Task] = None
        self._supervisor_task: Optional[asyncio.Task] = None
        self._intentional_stop: bool = False
        self._recent_restarts: List[float] = []

        self.status: str = "stopped"  # stopped | starting | claiming | connected | error | binary_missing
        self.claim_url: Optional[str] = None
        self.last_error: Optional[str] = None
        self.tunnels: List[Dict[str, Any]] = []
        self.logs: Deque[str] = deque(maxlen=150)

        self._last_net_io: Optional[Tuple[float, int, int]] = None
        self._ping_cache: Dict[str, Dict[str, Any]] = {}
        self._agent_proc: Optional[psutil.Process] = None

    @property
    def secret_toml_path(self) -> Path:
        return settings.panel_state_dir / "playit.toml"

    def find_binary(self) -> Optional[str]:
        configured = (getattr(settings, "playit_bin", "") or "").strip()
        if configured and Path(configured).is_file():
            return configured
        for candidate in ("playit", "playit-cli", "playit.exe"):
            found = shutil.which(candidate)
            if found:
                return found
        for std_path in ("/usr/bin/playit", "/usr/local/bin/playit"):
            if Path(std_path).is_file():
                return std_path
        return None

    def get_config(self) -> Dict[str, Any]:
        env_key = (getattr(settings, "playit_secret_key", "") or "").strip()
        env_enabled = bool(getattr(settings, "playit_enabled", False))
        db_enabled = db.get_meta("playit_enabled")
        db_key = (db.get_meta("playit_secret_key") or "").strip()

        effective_key = env_key or db_key
        if db_enabled is not None:
            effective_enabled = (db_enabled == "1") or bool(env_key)
        else:
            effective_enabled = env_enabled or bool(effective_key)
        return {
            "enabled": effective_enabled,
            "secret_key": effective_key,
            "has_secret_key": bool(effective_key),
        }

    def is_enabled(self) -> bool:
        return bool(self.get_config().get("enabled", False))

    def configure(
        self,
        *,
        enabled: bool,
        secret_key: Optional[str] = None,
        clear_secret: bool = False,
    ) -> Dict[str, Any]:
        db.set_meta("playit_enabled", "1" if enabled else "0")
        if clear_secret:
            db.set_meta("playit_secret_key", "")
            if self.secret_toml_path.exists():
                try:
                    self.secret_toml_path.unlink()
                except OSError:
                    pass
        elif secret_key is not None and secret_key.strip():
            clean_key = secret_key.strip()
            db.set_meta("playit_secret_key", clean_key)
            self._write_secret_toml(clean_key)
        return self.get_config()

    def _write_secret_toml(self, secret_key: str) -> None:
        if not secret_key:
            return
        safe_val = secret_key.replace('"', "")
        atomic_write_text(self.secret_toml_path, f'secret_key = "{safe_val}"\n', mode=0o600)

    def _append_log(self, line: str) -> None:
        clean = (line or "").rstrip()
        if not clean:
            return
        secret = self.get_config().get("secret_key") or ""
        if secret and secret in clean:
            clean = clean.replace(secret, "***REDACTED***")
        with self._lock:
            self.logs.append(clean)

    def parse_output_line(self, line: str) -> None:
        """Parses Playit agent stdout lines for claim links, connected state, and tunnel mappings."""
        self._append_log(line)
        text = (line or "").strip()
        if not text:
            return

        m_claim = _CLAIM_URL_RE.search(text)
        if m_claim:
            with self._lock:
                self.claim_url = m_claim.group(1)
                self.status = "claiming"
                self.last_error = None
            return

        m_map = _TUNNEL_MAP_RE.search(text)
        if m_map:
            pub_addr = m_map.group(1)
            pub_port = int(m_map.group(2))
            local_host = m_map.group(3)
            local_port = int(m_map.group(4))
            self._upsert_tunnel(
                {
                    "public_address": pub_addr,
                    "public_port": pub_port,
                    "local_host": local_host,
                    "local_port": local_port,
                }
            )
            with self._lock:
                self.status = "connected"
                self.claim_url = None
                self.last_error = None
            self.sync_tunnels_to_instances(overwrite=False)
            return

        m_gen = _GENERIC_TUNNEL_RE.search(text)
        if m_gen:
            pub_addr = m_gen.group(1)
            pub_port = int(m_gen.group(2))
            local_port = pub_port
            m_local = re.search(r"127\.0\.0\.1:(\d+)|localhost:(\d+)|0\.0\.0\.0:(\d+)", text)
            if m_local:
                local_port = int(next(g for g in m_local.groups() if g is not None))
            self._upsert_tunnel(
                {
                    "public_address": pub_addr,
                    "public_port": pub_port,
                    "local_host": "127.0.0.1",
                    "local_port": local_port,
                }
            )
            with self._lock:
                self.status = "connected"
                self.claim_url = None
                self.last_error = None
            self.sync_tunnels_to_instances(overwrite=False)
            return

        low = text.lower()
        if any(k in low for k in ("tunnel running", "agent connected", "registered", "tunnels running")):
            with self._lock:
                self.status = "connected"
                self.claim_url = None
                self.last_error = None

    def _upsert_tunnel(self, tunnel: Dict[str, Any]) -> None:
        with self._lock:
            for idx, existing in enumerate(self.tunnels):
                if (
                    existing.get("public_address") == tunnel["public_address"]
                    and existing.get("local_port") == tunnel["local_port"]
                ):
                    self.tunnels[idx] = tunnel
                    return
            self.tunnels.append(tunnel)

    def sync_tunnels_to_instances(self, overwrite: bool = False) -> int:
        """Updates instances' display_address when a parsed tunnel matches their mc_port."""
        with self._lock:
            tunnels_copy = list(self.tunnels)
        if not tunnels_copy:
            return 0
        port_map = {int(t["local_port"]): str(t["public_address"]) for t in tunnels_copy if t.get("local_port")}
        updated_count = 0
        for inst in db.list_instances():
            mc_port = int(inst.get("mc_port", 25565) or 25565)
            pub = port_map.get(mc_port)
            if not pub:
                continue
            cur_addr = (inst.get("display_address") or "").strip()
            if overwrite or not cur_addr:
                if cur_addr != pub:
                    db.update_instance(inst["id"], display_address=pub)
                    updated_count += 1
        return updated_count

    async def start(self) -> Dict[str, Any]:
        cfg = self.get_config()
        if not cfg["enabled"]:
            return {"status": "disabled", "message": "Playit está deshabilitado."}
        if self.process and self.process.returncode is None:
            return {"status": "already_running", "message": "El agente Playit ya está en ejecución."}

        binary = self.find_binary()
        if not binary:
            with self._lock:
                self.status = "binary_missing"
                self.last_error = "Binario 'playit' no encontrado en el sistema."
            return {"status": "error", "message": self.last_error}

        secret_key = cfg.get("secret_key", "")
        if secret_key:
            self._write_secret_toml(secret_key)

        cmd = [binary, "--secret_path", str(self.secret_toml_path), "--stdout"]
        extra_env = {"SECRET_KEY": secret_key} if secret_key else {}
        env = build_sanitized_subprocess_env(extra_env)

        self._intentional_stop = False
        with self._lock:
            self.status = "starting"
            self.last_error = None

        try:
            extra_kw = {"creationflags": 0x08000000} if sys.platform == "win32" else {}
            self.process = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
                env=env,
                **extra_kw,
            )
            self._reader_task = asyncio.create_task(self._read_stdout())
            self._supervisor_task = asyncio.create_task(self._supervise())
            logger.info("[Dockraft Playit] Agente iniciado (PID %s)", self.process.pid)
            return {"status": "started", "pid": self.process.pid}
        except Exception as e:
            with self._lock:
                self.status = "error"
                self.last_error = str(e)
            logger.error("[Dockraft Playit] Error iniciando agente: %s", e)
            return {"status": "error", "message": str(e)}

    async def stop(self) -> None:
        self._intentional_stop = True
        for task in (self._supervisor_task, self._reader_task):
            if task and not task.done():
                task.cancel()
        if self.process and self.process.returncode is None:
            try:
                self.process.terminate()
                await asyncio.wait_for(self.process.wait(), timeout=5.0)
            except Exception:
                try:
                    self.process.kill()
                except Exception:
                    pass
        self.process = None
        self._agent_proc = None
        with self._lock:
            self.status = "stopped"

    async def restart(self) -> Dict[str, Any]:
        await self.stop()
        return await self.start()

    async def _read_stdout(self) -> None:
        if not self.process or not self.process.stdout:
            return
        try:
            while True:
                raw = await self.process.stdout.readline()
                if not raw:
                    break
                self.parse_output_line(raw.decode("utf-8", errors="replace"))
        except asyncio.CancelledError:
            pass
        except Exception as e:
            logger.debug("[Dockraft Playit] Reader stopped: %s", e)

    async def _supervise(self) -> None:
        if not self.process:
            return
        try:
            rc = await self.process.wait()
            if self._intentional_stop:
                return
            with self._lock:
                self.status = "error"
                self.last_error = f"Agente Playit finalizó inesperadamente (código {rc})."
            if not self.is_enabled():
                return
            now = time.time()
            self._recent_restarts = [t for t in self._recent_restarts if (now - t) < 120.0]
            if len(self._recent_restarts) < 5:
                self._recent_restarts.append(now)
                await asyncio.sleep(3.0)
                if not self._intentional_stop and self.is_enabled():
                    await self.start()
        except asyncio.CancelledError:
            pass
        except Exception as e:
            logger.debug("[Dockraft Playit] Supervisor error: %s", e)

    def sample_network_stats(self, mc_port: Optional[int] = None) -> Dict[str, Any]:
        """Samples host/container network throughput (RX/TX KB/s), active port connections, and agent CPU/RAM."""
        rx_kbps = 0.0
        tx_kbps = 0.0
        rx_total_mb = 0.0
        tx_total_mb = 0.0

        try:
            counters = psutil.net_io_counters()
            if counters:
                now = time.time()
                rx_bytes = int(counters.bytes_recv)
                tx_bytes = int(counters.bytes_sent)
                rx_total_mb = round(rx_bytes / (1024 * 1024), 2)
                tx_total_mb = round(tx_bytes / (1024 * 1024), 2)
                with self._lock:
                    if self._last_net_io is not None:
                        prev_t, prev_rx, prev_tx = self._last_net_io
                        dt = max(0.1, now - prev_t)
                        rx_kbps = round(max(0, rx_bytes - prev_rx) / 1024.0 / dt, 1)
                        tx_kbps = round(max(0, tx_bytes - prev_tx) / 1024.0 / dt, 1)
                    self._last_net_io = (now, rx_bytes, tx_bytes)
        except Exception:
            pass

        active_connections = 0
        if mc_port:
            try:
                for conn in psutil.net_connections(kind="inet"):
                    if conn.status == "ESTABLISHED" and conn.laddr and getattr(conn.laddr, "port", None) == int(mc_port):
                        active_connections += 1
            except Exception:
                pass

        agent_cpu = 0.0
        agent_ram_mb = 0.0
        if self.process and self.process.pid and self.process.returncode is None:
            try:
                if self._agent_proc is None or self._agent_proc.pid != self.process.pid:
                    self._agent_proc = psutil.Process(self.process.pid)
                    self._agent_proc.cpu_percent(interval=None)
                agent_cpu = round(self._agent_proc.cpu_percent(interval=None), 1)
                agent_ram_mb = round(self._agent_proc.memory_info().rss / (1024 * 1024), 1)
            except Exception:
                self._agent_proc = None

        return {
            "rx_kbps": rx_kbps,
            "tx_kbps": tx_kbps,
            "rx_total_mb": rx_total_mb,
            "tx_total_mb": tx_total_mb,
            "active_connections": active_connections,
            "agent_cpu_percent": agent_cpu,
            "agent_ram_mb": agent_ram_mb,
        }

    @staticmethod
    def _split_host_port(address: str) -> Optional[Tuple[str, int]]:
        raw = (address or "").strip()
        if not raw:
            return None
        if ":" in raw:
            host, port_s = raw.rsplit(":", 1)
            if port_s.isdigit() and 1 <= int(port_s) <= 65535:
                return host.strip(), int(port_s)
        return raw, 25565

    def get_cached_ping(self, address: str) -> Optional[Dict[str, Any]]:
        clean = (address or "").strip()
        if not clean:
            return None
        with self._lock:
            entry = self._ping_cache.get(clean)
            return dict(entry) if entry else None

    async def ping_address(self, address: str, timeout: float = 2.5, force: bool = False) -> Dict[str, Any]:
        clean = (address or "").strip()
        parsed = self._split_host_port(clean)
        if not parsed:
            return {"address": clean, "reachable": False, "latency_ms": None, "checked_at": time.time()}

        now = time.time()
        if not force:
            with self._lock:
                cached = self._ping_cache.get(clean)
                if cached and (now - cached.get("checked_at", 0)) < self._PING_CACHE_TTL:
                    return dict(cached)

        host, port = parsed
        t0 = time.perf_counter()
        reachable = False
        latency_ms: Optional[float] = None
        try:
            reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout=timeout)
            latency_ms = round((time.perf_counter() - t0) * 1000.0, 1)
            reachable = True
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass
        except Exception:
            reachable = False
            latency_ms = None

        result = {
            "address": clean,
            "reachable": reachable,
            "latency_ms": latency_ms,
            "checked_at": time.time(),
        }
        with self._lock:
            self._ping_cache[clean] = result
        return result

    def get_status_payload(
        self,
        *,
        include_admin_details: bool = False,
        allowed_ports: Optional[Set[int]] = None,
        mc_port: Optional[int] = None,
    ) -> Dict[str, Any]:
        cfg = self.get_config()
        binary = self.find_binary()
        with self._lock:
            tunnels_list = list(self.tunnels)
            logs_list = list(self.logs) if include_admin_details else []
            cur_status = self.status
            claim_url = self.claim_url if include_admin_details else None
            last_error = self.last_error

        if not include_admin_details and allowed_ports is not None:
            tunnels_list = [t for t in tunnels_list if int(t.get("local_port", 0)) in allowed_ports]

        payload: Dict[str, Any] = {
            "enabled": bool(cfg["enabled"]),
            "has_secret_key": bool(cfg["has_secret_key"]),
            "binary_installed": bool(binary),
            "status": cur_status,
            "tunnels": tunnels_list,
            "last_error": last_error,
            "network": self.sample_network_stats(mc_port=mc_port),
        }
        if include_admin_details:
            payload["binary_path"] = binary or ""
            payload["claim_url"] = claim_url
            payload["logs"] = logs_list
        return payload


playit_manager = PlayitManager()
