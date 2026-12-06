import json
import logging
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.config import settings, build_default_runtime_config
from app.core.database import db
from app.core.instance_context import get_current_instance_id, instance_scope

logger = logging.getLogger("dockraft.registry")


class InstanceRuntime:
    """Isolated runtime container for a single Minecraft server instance."""

    def __init__(
        self,
        instance_id: str,
        data_dir: Path,
        backups_dir: Path,
        runtime_config: Dict[str, Any],
    ):
        self.instance_id: str = instance_id
        self.data_dir: Path = Path(data_dir)
        self.backups_dir: Path = Path(backups_dir)
        self.runtime_config: Dict[str, Any] = runtime_config

        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.backups_dir.mkdir(parents=True, exist_ok=True)

    def init_managers(self) -> None:
        """Initializes all per-instance managers after this runtime is registered."""
        from app.core.activity_manager import ActivityManager
        from app.core.file_manager import FileManager
        from app.core.backup_manager import BackupManager
        from app.core.webhook_manager import WebhookManager
        from app.core.process_manager import ProcessManager
        from app.core.metrics_manager import MetricsManager
        from app.core.player_manager import PlayerManager
        from app.core.task_scheduler import TaskScheduler
        from app.core.downloader import DownloadManager
        from app.core.modpack_manager import ModpackManager
        from app.core.plugin_manager import PluginManager
        from app.core.diagnostic_manager import DiagnosticManager

        with instance_scope(self.instance_id):
            self.activity_manager = ActivityManager(instance_id=self.instance_id)
            self.file_manager = FileManager()
            self.backup_manager = BackupManager()
            self.webhook_manager = WebhookManager(instance_id=self.instance_id)
            self.process_manager = ProcessManager(instance_id=self.instance_id)
            self.metrics_manager = MetricsManager(instance_id=self.instance_id)
            self.player_manager = PlayerManager(instance_id=self.instance_id)
            self.task_scheduler = TaskScheduler(instance_id=self.instance_id)
            self.downloader = DownloadManager()
            self.modpack_manager = ModpackManager()
            self.plugin_manager = PluginManager()
            self.diagnostic_manager = DiagnosticManager()

    def stop_background_tasks(self) -> None:
        try:
            self.metrics_manager.stop()
        except Exception:
            pass
        try:
            self.task_scheduler.stop_loop()
        except Exception:
            pass
        try:
            self.activity_manager.flush(force=True)
        except Exception:
            pass
        try:
            self.player_manager.flush()
        except Exception:
            pass


class InstanceRegistry:
    """Manages per-instance runtimes and maps ContextVar instance_id -> InstanceRuntime."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._runtimes: Dict[str, InstanceRuntime] = {}

    def get(self, instance_id: str) -> InstanceRuntime:
        inst_id = instance_id or "default"
        with self._lock:
            rt = self._runtimes.get(inst_id)
            if rt is not None:
                return rt

            if inst_id == "default":
                rt = InstanceRuntime(
                    instance_id="default",
                    data_dir=settings._default_data_dir,
                    backups_dir=settings._default_backups_dir,
                    runtime_config=settings._default_runtime_config,
                )
                self._runtimes["default"] = rt
                rt.init_managers()
                return rt

            inst_row = db.get_instance(inst_id)
            if not inst_row:
                # Fallback to default runtime if unknown ID is queried at low level
                return self.get("default")

            base_cfg = build_default_runtime_config(settings.session_timeout_minutes)
            try:
                saved = json.loads(inst_row.get("runtime_config_json") or "{}")
                if isinstance(saved, dict):
                    base_cfg.update(saved)
            except Exception:
                pass

            rt = InstanceRuntime(
                instance_id=inst_id,
                data_dir=Path(inst_row["data_dir"]).resolve(),
                backups_dir=Path(inst_row["backups_dir"]).resolve(),
                runtime_config=base_cfg,
            )
            self._runtimes[inst_id] = rt
            rt.init_managers()
            return rt

    def get_current(self) -> InstanceRuntime:
        return self.get(get_current_instance_id())

    def list_loaded_ids(self) -> List[str]:
        with self._lock:
            return list(self._runtimes.keys())

    def ensure_all_loaded(self) -> None:
        """Loads all registered instances from SQLite into memory."""
        self.get("default")
        if not settings.multi_instance:
            return
        for row in db.list_instances():
            self.get(row["id"])

    def register_or_reload(self, instance_id: str) -> InstanceRuntime:
        with self._lock:
            if instance_id not in self._runtimes:
                return self.get(instance_id)
            inst_row = db.get_instance(instance_id)
            if inst_row and instance_id != "default":
                rt = self._runtimes[instance_id]
                try:
                    saved = json.loads(inst_row.get("runtime_config_json") or "{}")
                    if isinstance(saved, dict):
                        rt.runtime_config.update(saved)
                except Exception:
                    pass
            return self._runtimes[instance_id]

    def remove(self, instance_id: str) -> None:
        if instance_id == "default":
            return
        with self._lock:
            rt = self._runtimes.pop(instance_id, None)
        if rt is not None:
            rt.stop_background_tasks()


instance_registry = InstanceRegistry()
