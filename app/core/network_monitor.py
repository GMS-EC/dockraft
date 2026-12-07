import asyncio
import logging
import threading
import time
from collections import deque
from datetime import datetime
from typing import Any, Deque, Dict, List, Optional, Tuple

import psutil

logger = logging.getLogger("dockraft.network")

_IGNORED_NIC_EXACT = {"lo", "lo0"}
_IGNORED_NIC_SUBSTRS = ("loopback", "isatap", "teredo")


class NetworkMonitor:
    """Dedicated host/container NIC network monitor and manual endpoint latency probe."""

    SAMPLE_INTERVAL = 2.0
    HISTORY_INTERVAL = 10.0
    _MIN_SAMPLE_DT = 0.9
    _PING_CACHE_TTL = 15.0

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._task: Optional[asyncio.Task] = None
        self._is_running: bool = False

        self._last_sample_mono: Optional[float] = None
        self._last_history_mono: Optional[float] = None
        self._prev_rx_bytes: int = 0
        self._prev_tx_bytes: int = 0
        self._prev_rx_packets: int = 0
        self._prev_tx_packets: int = 0

        self._baseline_rx_bytes: Optional[int] = None
        self._baseline_tx_bytes: Optional[int] = None
        self._baseline_dropin: int = 0
        self._baseline_dropout: int = 0
        self._baseline_errin: int = 0
        self._baseline_errout: int = 0

        self._window: Deque[Tuple[float, float]] = deque(maxlen=30)
        self.history: Deque[Dict[str, Any]] = deque(maxlen=360)
        self._proc_io_prev: Dict[str, Tuple[int, int, int, int, int]] = {}
        self._server_peaks: Dict[str, Dict[str, float]] = {}
        self._server_totals_mb: Dict[str, Dict[str, float]] = {}

        self._peak_rx_kbps: float = 0.0
        self._peak_tx_kbps: float = 0.0
        self._cached_stats: Dict[str, Any] = {
            "rx_kbps": 0.0,
            "tx_kbps": 0.0,
            "rx_mbps": 0.0,
            "tx_mbps": 0.0,
            "avg_rx_kbps": 0.0,
            "avg_tx_kbps": 0.0,
            "peak_rx_kbps": 0.0,
            "peak_tx_kbps": 0.0,
            "rx_total_mb": 0.0,
            "tx_total_mb": 0.0,
            "session_rx_mb": 0.0,
            "session_tx_mb": 0.0,
            "packets_rx_ps": 0.0,
            "packets_tx_ps": 0.0,
            "dropin": 0,
            "dropout": 0,
            "errin": 0,
            "errout": 0,
            "interfaces": [],
        }

        self._ping_cache: Dict[str, Dict[str, Any]] = {}

    @staticmethod
    def _is_ignored_nic(name: str) -> bool:
        low = (name or "").strip().lower()
        if not low:
            return True
        if low in _IGNORED_NIC_EXACT:
            return True
        return any(sub in low for sub in _IGNORED_NIC_SUBSTRS)

    @classmethod
    def _read_nic_totals(cls) -> Tuple[int, int, int, int, int, int, int, int, List[str]]:
        rx_b = tx_b = rx_p = tx_p = errin = errout = dropin = dropout = 0
        active_ifaces: List[str] = []

        try:
            per_nic = psutil.net_io_counters(pernic=True) or {}
        except Exception:
            per_nic = {}

        for nic_name, counters in per_nic.items():
            if cls._is_ignored_nic(nic_name):
                continue
            active_ifaces.append(nic_name)
            rx_b += int(getattr(counters, "bytes_recv", 0) or 0)
            tx_b += int(getattr(counters, "bytes_sent", 0) or 0)
            rx_p += int(getattr(counters, "packets_recv", 0) or 0)
            tx_p += int(getattr(counters, "packets_sent", 0) or 0)
            errin += int(getattr(counters, "errin", 0) or 0)
            errout += int(getattr(counters, "errout", 0) or 0)
            dropin += int(getattr(counters, "dropin", 0) or 0)
            dropout += int(getattr(counters, "dropout", 0) or 0)

        if not active_ifaces:
            try:
                agg = psutil.net_io_counters(pernic=False)
                if agg:
                    rx_b = int(getattr(agg, "bytes_recv", 0) or 0)
                    tx_b = int(getattr(agg, "bytes_sent", 0) or 0)
                    rx_p = int(getattr(agg, "packets_recv", 0) or 0)
                    tx_p = int(getattr(agg, "packets_sent", 0) or 0)
                    errin = int(getattr(agg, "errin", 0) or 0)
                    errout = int(getattr(agg, "errout", 0) or 0)
                    dropin = int(getattr(agg, "dropin", 0) or 0)
                    dropout = int(getattr(agg, "dropout", 0) or 0)
            except Exception:
                pass

        return rx_b, tx_b, rx_p, tx_p, errin, errout, dropin, dropout, sorted(active_ifaces)

    def sample_once(self, force: bool = False) -> Dict[str, Any]:
        """Samples non-loopback NIC counters using monotonic time and updates rate/peak/average caches."""
        now = time.monotonic()
        with self._lock:
            if not force and self._last_sample_mono is not None and (now - self._last_sample_mono) < self._MIN_SAMPLE_DT:
                return dict(self._cached_stats)

            rx_b, tx_b, rx_p, tx_p, errin, errout, dropin, dropout, ifaces = self._read_nic_totals()

            if self._baseline_rx_bytes is None or self._last_sample_mono is None:
                self._baseline_rx_bytes = rx_b
                self._baseline_tx_bytes = tx_b
                self._baseline_dropin = dropin
                self._baseline_dropout = dropout
                self._baseline_errin = errin
                self._baseline_errout = errout

                self._prev_rx_bytes = rx_b
                self._prev_tx_bytes = tx_b
                self._prev_rx_packets = rx_p
                self._prev_tx_packets = tx_p
                self._last_sample_mono = now

                self._cached_stats = {
                    "rx_kbps": 0.0,
                    "tx_kbps": 0.0,
                    "rx_mbps": 0.0,
                    "tx_mbps": 0.0,
                    "avg_rx_kbps": 0.0,
                    "avg_tx_kbps": 0.0,
                    "peak_rx_kbps": round(self._peak_rx_kbps, 1),
                    "peak_tx_kbps": round(self._peak_tx_kbps, 1),
                    "rx_total_mb": 0.0,
                    "tx_total_mb": 0.0,
                    "session_rx_mb": 0.0,
                    "session_tx_mb": 0.0,
                    "packets_rx_ps": 0.0,
                    "packets_tx_ps": 0.0,
                    "dropin": 0,
                    "dropout": 0,
                    "errin": 0,
                    "errout": 0,
                    "interfaces": ifaces,
                }
                return dict(self._cached_stats)

            dt = max(0.1, now - self._last_sample_mono)
            d_rx = max(0, rx_b - self._prev_rx_bytes)
            d_tx = max(0, tx_b - self._prev_tx_bytes)
            d_rx_p = max(0, rx_p - self._prev_rx_packets)
            d_tx_p = max(0, tx_p - self._prev_tx_packets)

            rx_bps = d_rx / dt
            tx_bps = d_tx / dt
            rx_kbps = round(rx_bps / 1024.0, 1)
            tx_kbps = round(tx_bps / 1024.0, 1)
            rx_mbps = round((rx_bps * 8.0) / 1_000_000.0, 2)
            tx_mbps = round((tx_bps * 8.0) / 1_000_000.0, 2)

            self._window.append((rx_kbps, tx_kbps))
            avg_rx_kbps = round(sum(item[0] for item in self._window) / len(self._window), 1)
            avg_tx_kbps = round(sum(item[1] for item in self._window) / len(self._window), 1)

            if rx_kbps > self._peak_rx_kbps:
                self._peak_rx_kbps = rx_kbps
            if tx_kbps > self._peak_tx_kbps:
                self._peak_tx_kbps = tx_kbps

            sess_rx_mb = round(max(0, rx_b - (self._baseline_rx_bytes or 0)) / (1024.0 * 1024.0), 2)
            sess_tx_mb = round(max(0, tx_b - (self._baseline_tx_bytes or 0)) / (1024.0 * 1024.0), 2)

            self._prev_rx_bytes = rx_b
            self._prev_tx_bytes = tx_b
            self._prev_rx_packets = rx_p
            self._prev_tx_packets = tx_p
            self._last_sample_mono = now

            self._cached_stats = {
                "rx_kbps": rx_kbps,
                "tx_kbps": tx_kbps,
                "rx_mbps": rx_mbps,
                "tx_mbps": tx_mbps,
                "avg_rx_kbps": avg_rx_kbps,
                "avg_tx_kbps": avg_tx_kbps,
                "peak_rx_kbps": round(self._peak_rx_kbps, 1),
                "peak_tx_kbps": round(self._peak_tx_kbps, 1),
                "rx_total_mb": sess_rx_mb,
                "tx_total_mb": sess_tx_mb,
                "session_rx_mb": sess_rx_mb,
                "session_tx_mb": sess_tx_mb,
                "packets_rx_ps": round(d_rx_p / dt, 1),
                "packets_tx_ps": round(d_tx_p / dt, 1),
                "dropin": max(0, dropin - self._baseline_dropin),
                "dropout": max(0, dropout - self._baseline_dropout),
                "errin": max(0, errin - self._baseline_errin),
                "errout": max(0, errout - self._baseline_errout),
                "interfaces": ifaces,
            }
            return dict(self._cached_stats)

    def reset_session(self) -> None:
        """Resets session baselines, peaks, and rolling average window."""
        with self._lock:
            self._last_sample_mono = None
            self._baseline_rx_bytes = None
            self._baseline_tx_bytes = None
            self._baseline_dropin = 0
            self._baseline_dropout = 0
            self._baseline_errin = 0
            self._baseline_errout = 0
            self._window.clear()
            self._peak_rx_kbps = 0.0
            self._peak_tx_kbps = 0.0
            self.sample_once(force=True)

    @staticmethod
    def count_port_connections(mc_port: Optional[int]) -> int:
        if not mc_port:
            return 0
        active_connections = 0
        try:
            target_port = int(mc_port)
            for conn in psutil.net_connections(kind="inet"):
                if conn.status == "ESTABLISHED" and conn.laddr and getattr(conn.laddr, "port", None) == target_port:
                    active_connections += 1
        except Exception:
            pass
        return active_connections

    def get_snapshot(self, mc_port: Optional[int] = None) -> Dict[str, Any]:
        """Returns the latest network telemetry snapshot plus active TCP connections on mc_port."""
        snap = self.sample_once(force=False)
        snap["active_connections"] = self.count_port_connections(mc_port)
        return snap

    def _read_proc_net_weight(self, inst_id: str, proc: Any) -> Tuple[float, float]:
        """Estimates relative RX/TX activity from non-disk process I/O counters."""
        if proc is None:
            return 0.0, 0.0
        try:
            pid = int(getattr(proc, "pid", 0) or 0)
            if pid <= 0:
                return 0.0, 0.0
            io = proc.io_counters()
            read_bytes = int(getattr(io, "read_bytes", 0) or 0)
            write_bytes = int(getattr(io, "write_bytes", 0) or 0)
            rchar = int(getattr(io, "rchar", read_bytes) or 0)
            wchar = int(getattr(io, "wchar", write_bytes) or 0)
            other_bytes = int(getattr(io, "other_bytes", 0) or 0)

            prev = self._proc_io_prev.get(inst_id)
            self._proc_io_prev[inst_id] = (pid, rchar, wchar, read_bytes, write_bytes, other_bytes)  # type: ignore[assignment]
            if not prev or prev[0] != pid:
                return 0.0, 0.0

            _, p_rchar, p_wchar, p_rb, p_wb, p_other = prev  # type: ignore[misc]
            if hasattr(io, "rchar") and hasattr(io, "wchar"):
                d_r = max(0, (rchar - p_rchar) - max(0, read_bytes - p_rb))
                d_w = max(0, (wchar - p_wchar) - max(0, write_bytes - p_wb))
                return float(d_r), float(d_w)
            d_other = max(0, other_bytes - p_other)
            return float(d_other) * 0.5, float(d_other) * 0.5
        except Exception:
            return 0.0, 0.0

    def _read_host_resources(self) -> Dict[str, Any]:
        """Samples host CPU and RAM usage safely."""
        host_cpu = 0.0
        host_ram_pct = 0.0
        host_ram_used_mb = 0.0
        host_ram_total_mb = 0.0
        host_cpu_cores = 1
        try:
            host_cpu = round(float(psutil.cpu_percent(interval=None) or 0.0), 1)
        except Exception:
            pass
        try:
            vm = psutil.virtual_memory()
            host_ram_pct = round(float(vm.percent or 0.0), 1)
            host_ram_used_mb = round(float(vm.used or 0.0) / (1024.0 * 1024.0), 1)
            host_ram_total_mb = round(float(vm.total or 0.0) / (1024.0 * 1024.0), 1)
        except Exception:
            pass
        try:
            host_cpu_cores = max(1, int(psutil.cpu_count(logical=True) or 1))
        except Exception:
            pass
        return {
            "host_cpu_pct": host_cpu,
            "host_ram_pct": host_ram_pct,
            "host_ram_used_mb": host_ram_used_mb,
            "host_ram_total_mb": host_ram_total_mb,
            "host_cpu_cores": host_cpu_cores,
        }

    def _collect_servers_breakdown(
        self,
        total_rx_kbps: float,
        total_tx_kbps: float,
        dt_seconds: float = 0.0,
    ) -> Tuple[List[Dict[str, Any]], Dict[str, Dict[str, Any]], int]:
        """Builds per-server network breakdown, attributing host NIC traffic proportionally across running servers."""
        from app.core.database import db
        from app.core.instance_registry import instance_registry

        rows = db.list_instances()
        entries: List[Dict[str, Any]] = []
        total_conns = 0
        logical_cores = 1
        try:
            logical_cores = max(1, int(psutil.cpu_count(logical=True) or 1))
        except Exception:
            pass

        for row in rows:
            inst_id = row["id"]
            mc_port = int(row.get("mc_port", 25565) or 25565)
            display_addr = (row.get("display_address", "") or "").strip()
            owner_username = (row.get("owner_username") or "").strip()
            max_ram_mb = int(row.get("max_ram_mb", 2048) or 2048)
            max_cpu_cores = int(row.get("max_cpu_cores", 2) or 2)
            conns = self.count_port_connections(mc_port)
            total_conns += conns

            status = "OFFLINE"
            players = 0
            proc = None
            try:
                rt = instance_registry.get(inst_id)
                status = rt.process_manager.get_status()
                players = len(getattr(rt.process_manager, "online_players", set()) or set())
                proc = getattr(rt.process_manager, "_psutil_proc", None)
            except Exception:
                pass

            is_running = status in ("RUNNING", "ONLINE", "STARTING")
            w_rx, w_tx = (0.0, 0.0)
            cpu_pct = 0.0
            ram_mb = 0.0
            ram_pct = 0.0
            if is_running:
                io_rx, io_tx = self._read_proc_net_weight(inst_id, proc)
                fallback = float(conns * 10 + players * 10 + 1)
                w_rx = io_rx if io_rx > 0 else fallback
                w_tx = io_tx if io_tx > 0 else fallback
                if proc is not None:
                    try:
                        raw_cpu = float(proc.cpu_percent(interval=None) or 0.0)
                        cpu_pct = round(min(100.0, raw_cpu / logical_cores), 1)
                    except Exception:
                        cpu_pct = 0.0
                    try:
                        ram_mb = round(float(proc.memory_info().rss) / (1024.0 * 1024.0), 1)
                        ram_pct = round(min(100.0, (ram_mb / max(1, max_ram_mb)) * 100.0), 1)
                    except Exception:
                        ram_mb = 0.0
                        ram_pct = 0.0

            ping = self.get_cached_ping(display_addr) if display_addr else None
            entries.append({
                "id": inst_id,
                "name": row.get("name") or inst_id,
                "owner_username": owner_username,
                "mc_port": mc_port,
                "display_address": display_addr,
                "max_ram_mb": max_ram_mb,
                "max_cpu_cores": max_cpu_cores,
                "status": status,
                "is_running": is_running,
                "players": players,
                "connections": conns,
                "cpu_pct": cpu_pct,
                "ram_mb": ram_mb,
                "ram_pct": ram_pct,
                "w_rx": w_rx,
                "w_tx": w_tx,
                "ping": ping,
            })

        sum_w_rx = sum(e["w_rx"] for e in entries if e["is_running"])
        sum_w_tx = sum(e["w_tx"] for e in entries if e["is_running"])

        servers_list: List[Dict[str, Any]] = []
        servers_map: Dict[str, Dict[str, Any]] = {}
        for e in entries:
            iid = e["id"]
            if e["is_running"] and sum_w_rx > 0:
                srx = round(total_rx_kbps * (e["w_rx"] / sum_w_rx), 1)
            else:
                srx = 0.0
            if e["is_running"] and sum_w_tx > 0:
                stx = round(total_tx_kbps * (e["w_tx"] / sum_w_tx), 1)
            else:
                stx = 0.0

            peaks = self._server_peaks.setdefault(iid, {"rx": 0.0, "tx": 0.0})
            if srx > peaks["rx"]:
                peaks["rx"] = srx
            if stx > peaks["tx"]:
                peaks["tx"] = stx

            totals = self._server_totals_mb.setdefault(iid, {"rx": 0.0, "tx": 0.0})
            if dt_seconds > 0:
                totals["rx"] = round(totals["rx"] + (srx * dt_seconds) / 1024.0, 2)
                totals["tx"] = round(totals["tx"] + (stx * dt_seconds) / 1024.0, 2)

            ping = e["ping"]
            info = {
                "id": iid,
                "name": e["name"],
                "owner_username": e["owner_username"],
                "mc_port": e["mc_port"],
                "display_address": e["display_address"],
                "max_ram_mb": e["max_ram_mb"],
                "max_cpu_cores": e["max_cpu_cores"],
                "status": e["status"],
                "players": e["players"],
                "connections": e["connections"],
                "cpu_pct": e["cpu_pct"],
                "ram_mb": e["ram_mb"],
                "ram_pct": e["ram_pct"],
                "rx_kbps": srx,
                "tx_kbps": stx,
                "peak_rx_kbps": round(peaks["rx"], 1),
                "peak_tx_kbps": round(peaks["tx"], 1),
                "total_rx_mb": totals["rx"],
                "total_tx_mb": totals["tx"],
                "reachable": ping["reachable"] if ping else None,
                "latency_ms": ping["latency_ms"] if ping else None,
            }
            servers_list.append(info)
            servers_map[iid] = {
                "name": e["name"],
                "owner_username": e["owner_username"],
                "rx_kbps": srx,
                "tx_kbps": stx,
                "cpu_pct": e["cpu_pct"],
                "ram_mb": e["ram_mb"],
                "ram_pct": e["ram_pct"],
                "connections": e["connections"],
                "players": e["players"],
                "status": e["status"],
            }

        return servers_list, servers_map, total_conns

    def record_history_sample(self) -> Dict[str, Any]:
        """Captures a unified host + per-server network and resource sample into the in-memory ring buffer."""
        now_wall = time.time()
        now_mono = time.monotonic()
        with self._lock:
            snap = self.sample_once(force=False)
            host_res = self._read_host_resources()
            dt = (now_mono - self._last_history_mono) if self._last_history_mono is not None else 0.0
            self._last_history_mono = now_mono
            servers_list, servers_map, total_conns = self._collect_servers_breakdown(
                snap["rx_kbps"],
                snap["tx_kbps"],
                dt_seconds=max(0.0, dt),
            )
            total_players = sum(int(s.get("players", 0) or 0) for s in servers_list)
            sample = {
                "timestamp": int(now_wall),
                "time_str": datetime.fromtimestamp(now_wall).strftime("%H:%M:%S"),
                "rx_kbps": snap["rx_kbps"],
                "tx_kbps": snap["tx_kbps"],
                "rx_mbps": snap["rx_mbps"],
                "tx_mbps": snap["tx_mbps"],
                "host_cpu_pct": host_res["host_cpu_pct"],
                "host_ram_pct": host_res["host_ram_pct"],
                "host_ram_used_mb": host_res["host_ram_used_mb"],
                "host_ram_total_mb": host_res["host_ram_total_mb"],
                "total_players": total_players,
                "total_connections": total_conns,
                "servers": servers_map,
            }
            self.history.append(sample)
            return sample

    def get_admin_history_payload(self) -> Dict[str, Any]:
        """Returns unified general + network history, host summary, and live per-server breakdown for Admin."""
        with self._lock:
            if not self.history:
                self.record_history_sample()
            snap = self.sample_once(force=False)
            host_res = self._read_host_resources()
            servers_list, _, total_conns = self._collect_servers_breakdown(
                snap["rx_kbps"],
                snap["tx_kbps"],
                dt_seconds=0.0,
            )
            running_count = sum(1 for s in servers_list if s["status"] in ("RUNNING", "ONLINE", "STARTING"))
            total_players = sum(int(s.get("players", 0) or 0) for s in servers_list)
            return {
                "history": list(self.history),
                "summary": {
                    **snap,
                    **host_res,
                    "total_players": total_players,
                    "total_connections": total_conns,
                    "total_samples": len(self.history),
                    "running_servers": running_count,
                    "total_servers": len(servers_list),
                },
                "servers": servers_list,
            }

    def reset_history(self) -> None:
        """Clears unified network history, per-server accumulators, and session baselines."""
        with self._lock:
            self.history.clear()
            self._proc_io_prev.clear()
            self._server_peaks.clear()
            self._server_totals_mb.clear()
            self._last_history_mono = None
            self.reset_session()

    async def _sampler_loop(self) -> None:
        self._is_running = True
        logger.info("[Dockraft Network] Monitor de red iniciado (intervalo: %.1fs).", self.SAMPLE_INTERVAL)
        tick = 0
        history_ticks = max(1, int(round(self.HISTORY_INTERVAL / self.SAMPLE_INTERVAL)))
        ping_ticks = max(1, int(round(30.0 / self.SAMPLE_INTERVAL)))
        while self._is_running:
            try:
                self.sample_once(force=True)
                if tick % history_ticks == 0:
                    self.record_history_sample()
                if tick % ping_ticks == 0:
                    from app.core.database import db
                    for inst in db.list_instances():
                        addr = (inst.get("display_address", "") or "").strip()
                        if addr:
                            await self.ping_address(addr)
                tick += 1
            except Exception as e:
                logger.debug("[Dockraft Network] Error muestreando red: %s", e)
            await asyncio.sleep(self.SAMPLE_INTERVAL)

    def start(self) -> None:
        if self._task is None or self._task.done():
            self.sample_once(force=True)
            self._task = asyncio.create_task(self._sampler_loop())

    async def stop(self) -> None:
        self._is_running = False
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        self._task = None

    @staticmethod
    def _split_host_port(address: str) -> Optional[Tuple[str, int]]:
        raw = (address or "").strip()
        if not raw:
            return None
        if raw.lower().startswith("mc://"):
            raw = raw[5:].strip()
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


network_monitor = NetworkMonitor()
