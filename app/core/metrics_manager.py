import asyncio
import logging
import time
from collections import deque
from datetime import datetime
from typing import Dict, Any, List, Optional

from app.core.process_manager import process_manager
from app.core.playit_manager import playit_manager
from app.core.database import db
from app.core.instance_context import ScopedManagerProxy, get_current_instance_id, instance_scope

logger = logging.getLogger("dockraft.metrics")

class MetricsManager:
    """
    Ultra-lightweight in-memory metrics recorder using a circular ring buffer (deque).
    Provides real-time and historical telemetry (CPU, RAM, Players) without database
    or disk I/O overhead.
    """
    def __init__(self, maxlen: int = 360, instance_id: Optional[str] = None):
        self.instance_id: str = instance_id or get_current_instance_id()
        # 360 samples at 10-second intervals = 1 hour of high-resolution telemetry (~45 KB RAM)
        self.history: deque = deque(maxlen=maxlen)
        self.peak_cpu: float = 0.0
        self.peak_ram_mb: float = 0.0
        self.peak_players: int = 0
        self._sampling_task: asyncio.Task | None = None
        self._is_running: bool = False

    def record_sample(self) -> Dict[str, Any]:
        """Captures a single performance telemetry point."""
        now = time.time()
        time_str = datetime.fromtimestamp(now).strftime("%H:%M:%S")

        status = process_manager.get_status()
        stats = process_manager.get_stats()

        cpu = round(stats.get("cpu_percent", 0.0), 1)
        ram_mb = round(stats.get("memory_mb", 0.0), 1)
        ram_percent = round(stats.get("memory_percent", 0.0), 1)
        assigned_ram_mb = round(stats.get("assigned_memory_mb", 2048.0), 1)
        players = int(stats.get("online_players", 0))
        disk_used_mb = round(stats.get("disk_used_mb", 0.0), 1)
        disk_limit_mb = round(stats.get("disk_limit_mb", 10240.0), 1)
        disk_percent = round(stats.get("disk_percent", 0.0), 1)
        mc_port = stats.get("mc_port")
        net_stats = playit_manager.sample_network_stats(mc_port=mc_port)
        inst_row = db.get_instance(self.instance_id)
        tunnel_addr = (inst_row.get("display_address", "") if inst_row else "") or ""
        tunnel_ping = playit_manager.get_cached_ping(tunnel_addr) if tunnel_addr else None

        # Track peaks
        if cpu > self.peak_cpu:
            self.peak_cpu = cpu
        if ram_mb > self.peak_ram_mb:
            self.peak_ram_mb = ram_mb
        if players > self.peak_players:
            self.peak_players = players

        sample = {
            "timestamp": int(now),
            "time_str": time_str,
            "status": status,
            "cpu_percent": cpu,
            "memory_mb": ram_mb,
            "memory_percent": ram_percent,
            "assigned_ram_mb": assigned_ram_mb,
            "players_online": players,
            "disk_used_mb": disk_used_mb,
            "disk_limit_mb": disk_limit_mb,
            "disk_percent": disk_percent,
            "net_rx_kbps": net_stats["rx_kbps"],
            "net_tx_kbps": net_stats["tx_kbps"],
            "net_rx_total_mb": net_stats["rx_total_mb"],
            "net_tx_total_mb": net_stats["tx_total_mb"],
            "net_connections": net_stats["active_connections"],
            "tunnel_address": tunnel_addr,
            "tunnel_reachable": tunnel_ping["reachable"] if tunnel_ping else None,
            "tunnel_latency_ms": tunnel_ping["latency_ms"] if tunnel_ping else None,
        }

        self.history.append(sample)
        return sample

    async def _sampler_loop(self) -> None:
        """Background coroutine that samples server telemetry periodically."""
        self._is_running = True
        logger.info("[Dockraft Metrics] Loop de telemetria en memoria iniciado (intervalo: 10s).")
        while self._is_running:
            try:
                with instance_scope(self.instance_id):
                    self.record_sample()
                    inst_row = db.get_instance(self.instance_id)
                    t_addr = (inst_row.get("display_address", "") if inst_row else "") or ""
                    if t_addr:
                        await playit_manager.ping_address(t_addr)
            except Exception as e:
                logger.debug(f"[Dockraft Metrics] Error muestreando telemetria: {e}")
            await asyncio.sleep(10)

    def start(self) -> None:
        """Starts the background telemetry sampler."""
        if self._sampling_task is None or self._sampling_task.done():
            self._sampling_task = asyncio.create_task(self._sampler_loop())

    def stop(self) -> None:
        """Stops the telemetry sampler."""
        self._is_running = False
        if self._sampling_task and not self._sampling_task.done():
            self._sampling_task.cancel()

    def get_history(self) -> List[Dict[str, Any]]:
        """Returns the chronological list of recorded metrics."""
        return list(self.history)

    def get_summary(self) -> Dict[str, Any]:
        """Returns aggregate metrics, peaks, and latest status."""
        stats = process_manager.get_stats()
        history_list = list(self.history)

        avg_cpu = 0.0
        if history_list:
            online_samples = [s["cpu_percent"] for s in history_list if s.get("status") in ["RUNNING", "ONLINE", "STARTING"]]
            if online_samples:
                avg_cpu = round(sum(online_samples) / len(online_samples), 1)

        is_active = stats.get("status") in ["RUNNING", "ONLINE", "STARTING"]
        uptime_clock = stats.get("uptime_clock", "00:00:00") if is_active else "--"
        uptime_formatted = stats.get("uptime_formatted", "Fuera de línea") if is_active else "Fuera de línea"
        net_stats = playit_manager.sample_network_stats(mc_port=stats.get("mc_port"))
        inst_row = db.get_instance(self.instance_id)
        tunnel_addr = (inst_row.get("display_address", "") if inst_row else "") or ""
        tunnel_ping = playit_manager.get_cached_ping(tunnel_addr) if tunnel_addr else None

        return {
            "current_status": process_manager.get_status(),
            "uptime_seconds": stats.get("uptime_seconds", 0),
            "uptime_str": uptime_clock,
            "uptime_clock": uptime_clock,
            "uptime_formatted": uptime_formatted,
            "current_cpu": round(stats.get("cpu_percent", 0.0), 1),
            "peak_cpu": self.peak_cpu,
            "avg_cpu": avg_cpu,
            "current_ram_mb": round(stats.get("memory_mb", 0.0), 1),
            "assigned_ram_mb": round(stats.get("assigned_memory_mb", 2048.0), 1),
            "current_ram_percent": round(stats.get("memory_percent", 0.0), 1),
            "peak_ram_mb": self.peak_ram_mb,
            "current_players": int(stats.get("online_players", 0)),
            "peak_players": self.peak_players,
            "total_samples": len(self.history),
            "disk_used_mb": round(stats.get("disk_used_mb", 0.0), 1),
            "disk_limit_mb": round(stats.get("disk_limit_mb", 10240.0), 1),
            "disk_free_mb": round(stats.get("disk_free_mb", 0.0), 1),
            "disk_percent": round(stats.get("disk_percent", 0.0), 1),
            "disk_limit_gb": round(float(stats.get("disk_limit_mb", 10240.0)) / 1024.0, 1),
            "tps": stats.get("tps"),
            "net_rx_kbps": net_stats["rx_kbps"],
            "net_tx_kbps": net_stats["tx_kbps"],
            "net_rx_total_mb": net_stats["rx_total_mb"],
            "net_tx_total_mb": net_stats["tx_total_mb"],
            "net_connections": net_stats["active_connections"],
            "tunnel_address": tunnel_addr,
            "tunnel_reachable": tunnel_ping["reachable"] if tunnel_ping else None,
            "tunnel_latency_ms": tunnel_ping["latency_ms"] if tunnel_ping else None,
        }

    def reset(self) -> None:
        """Clears recorded history and resets peak counters."""
        self.history.clear()
        self.peak_cpu = 0.0
        self.peak_ram_mb = 0.0
        self.peak_players = 0

metrics_manager = ScopedManagerProxy("metrics_manager")
