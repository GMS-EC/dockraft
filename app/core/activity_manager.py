import json
import logging
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import List, Dict, Any, Optional
from app.config import settings
from app.core.database import db
from app.core.fs_utils import atomic_write_text
from app.core.instance_context import ScopedManagerProxy, get_current_instance_id

logger = logging.getLogger("dockraft.activity")

class ActivityManager:
    """Manages persistent audit and activity logs including console commands,
    server lifecycle, backups, updates, players, and security events.
    """

    MAX_ENTRIES = 1500
    RETENTION_DAYS = 7
    SAVE_DEBOUNCE_SECONDS = 3.0

    def __init__(
        self,
        log_file: Optional[Any] = None,
        max_entries: int = 1500,
        retention_days: int = 7,
        instance_id: Optional[str] = None,
    ):
        self.instance_id: str = instance_id or get_current_instance_id()
        self._entries: List[Dict[str, Any]] = []
        self._next_id: int = 1
        self._loaded: bool = False
        self._custom_log_file = Path(log_file) if log_file else None
        self.max_entries = max_entries
        self.retention_days = retention_days
        self._lock = threading.RLock()
        self._save_timer: Optional[threading.Timer] = None
        self._save_pending: bool = False

    @property
    def log_file(self) -> Path:
        if self._custom_log_file:
            return self._custom_log_file
        return settings.data_dir / "activity_logs.json"

    def _ensure_loaded(self):
        if self._loaded:
            return
        self._loaded = True
        if self._custom_log_file is None:
            try:
                self._entries = db.load_activity_logs(self.instance_id)
                if self._entries:
                    self._next_id = max(e.get("id", 0) for e in self._entries) + 1
                    self.prune_expired(self.retention_days)
            except Exception as e:
                logger.warning("[Dockraft] Warning loading SQLite activity logs: %s", e)
                self._entries = []
            return
        if self.log_file.exists():
            try:
                with open(self.log_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    if isinstance(data, list):
                        self._entries = data
                        if self._entries:
                            max_id = max(e.get("id", 0) for e in self._entries)
                            self._next_id = max_id + 1
                        # Prune expired records upon load
                        if self.prune_expired(self.retention_days) > 0:
                            self.flush(force=True)
            except Exception as e:
                logger.warning("[Dockraft] Warning loading activity_logs.json: %s", e)
                self._entries = []

    def _schedule_save(self) -> None:
        """Coalesces disk writes so frequent events don't fsync the whole file each time."""
        with self._lock:
            self._save_pending = True
            if self._save_timer is None:
                timer = threading.Timer(self.SAVE_DEBOUNCE_SECONDS, self.flush)
                timer.daemon = True
                self._save_timer = timer
                timer.start()

    def flush(self, force: bool = False) -> None:
        """Writes pending entries to disk. Call at shutdown with force=True."""
        if self._custom_log_file is None:
            with self._lock:
                self._save_timer = None
                self._save_pending = False
            return
        with self._lock:
            self._save_timer = None
            if not self._save_pending and not force:
                return
            self._save_pending = False
            self.prune_expired(self.retention_days)
            # Keep at most max_entries
            limit = self.max_entries or self.MAX_ENTRIES
            if len(self._entries) > limit:
                self._entries = self._entries[-limit:]
            json_str = json.dumps(self._entries, indent=2, ensure_ascii=False)
        try:
            atomic_write_text(self.log_file, json_str)
        except Exception as e:
            logger.error("[Dockraft] Error saving activity_logs.json: %s", e)

    def _save(self):
        """Debounced persist (internal alias)."""
        self._schedule_save()

    def prune_expired(self, max_age_days: Optional[int] = None) -> int:
        """Prunes log entries older than max_age_days (default: 7 days).
        Returns the number of pruned entries.
        """
        days = max_age_days if max_age_days is not None else self.retention_days
        if days is None or days <= 0:
            return 0

        now_sec = time.time()
        cutoff_sec = now_sec - (days * 86400)
        initial_count = len(self._entries)
        survivors = []

        for e in self._entries:
            # Check created_at float
            c_at = e.get("created_at")
            if c_at is not None:
                try:
                    if float(c_at) >= cutoff_sec:
                        survivors.append(e)
                    continue
                except (ValueError, TypeError):
                    pass

            # Fallback to iso timestamp
            iso_val = e.get("iso")
            if iso_val:
                try:
                    dt = datetime.fromisoformat(iso_val)
                    if dt.timestamp() >= cutoff_sec:
                        survivors.append(e)
                    continue
                except Exception:
                    pass

            # Fallback to timestamp string %Y-%m-%d %H:%M:%S
            ts_val = e.get("timestamp")
            if ts_val:
                try:
                    dt = datetime.strptime(ts_val, "%Y-%m-%d %H:%M:%S")
                    if dt.timestamp() >= cutoff_sec:
                        survivors.append(e)
                    continue
                except Exception:
                    pass

            # Retain if timestamp cannot be parsed
            survivors.append(e)

        pruned = initial_count - len(survivors)
        if pruned > 0:
            self._entries = survivors
            if self._custom_log_file is None and days is not None and days > 0:
                try:
                    db.prune_activity_logs(self.instance_id, cutoff_sec)
                except Exception:
                    pass
        return pruned

    def log(
        self,
        category: str,
        action: str,
        details: str = "",
        user: str = "admin",
        status: str = "success"
    ) -> Dict[str, Any]:
        """Records a new activity event.
        Categories: console, server, backup, update, player, security, task, file
        Statuses: success, warning, error, info
        """
        with self._lock:
            self._ensure_loaded()
            now = datetime.now()
            entry = {
                "id": self._next_id,
                "timestamp": now.strftime("%Y-%m-%d %H:%M:%S"),
                "iso": now.isoformat(),
                "created_at": time.time(),
                "category": category,
                "action": action,
                "details": details,
                "user": user or "admin",
                "status": status
            }
            self._next_id += 1
            self._entries.append(entry)
            # Enforce the in-memory ring buffer immediately (debounced write trims the disk copy).
            limit = self.max_entries or self.MAX_ENTRIES
            if len(self._entries) > limit:
                self._entries = self._entries[-limit:]
            if self._custom_log_file is None:
                try:
                    if db.get_instance(self.instance_id) is not None:
                        db_id = db.add_activity_log(self.instance_id, entry, max_entries=limit)
                        entry["id"] = db_id
                        self._next_id = max(self._next_id, db_id + 1)
                except Exception as e:
                    logger.error("[Dockraft] Error saving activity log to SQLite: %s", e)
            else:
                self._save()
            return entry

    def get_logs(
        self,
        category: Optional[str] = None,
        search: Optional[str] = None,
        limit: int = 100,
        offset: int = 0
    ) -> Dict[str, Any]:
        """Returns filtered and paginated activity logs along with category counts."""
        self._ensure_loaded()
        self.prune_expired(self.retention_days)

        # Category counts
        counts = {
            "all": len(self._entries),
            "console": 0,
            "server": 0,
            "backup": 0,
            "update": 0,
            "player": 0,
            "security": 0,
            "task": 0,
            "file": 0
        }
        for e in self._entries:
            cat = e.get("category", "")
            if cat in counts:
                counts[cat] += 1

        # Filtering
        filtered = list(self._entries)
        if category and category != "all":
            filtered = [e for e in filtered if e.get("category") == category]

        if search and search.strip():
            q = search.strip().lower()
            filtered = [
                e for e in filtered
                if q in e.get("action", "").lower()
                or q in e.get("details", "").lower()
                or q in e.get("user", "").lower()
                or q in e.get("timestamp", "").lower()
            ]

        # Order by newest first
        filtered.reverse()

        total = len(filtered)
        paginated = filtered[offset : offset + limit]

        return {
            "total": total,
            "limit": limit,
            "offset": offset,
            "counts": counts,
            "logs": paginated
        }

    def clear_logs(self) -> bool:
        """Clears all logged activities."""
        self._ensure_loaded()
        self._entries = []
        if self._custom_log_file is None:
            try:
                db.clear_activity_logs(self.instance_id)
            except Exception as e:
                logger.error("[Dockraft] Error clearing SQLite activity logs: %s", e)
        else:
            self.flush(force=True)
        return True

    def export_logs(self, format_type: str = "csv") -> str:
        """Exports all logs as CSV, formatted plain text, or JSON."""
        self._ensure_loaded()
        if format_type == "json":
            return json.dumps(self._entries, indent=2, ensure_ascii=False)

        if format_type == "csv":
            import csv
            import io

            def _csv_safe(val: Any) -> Any:
                s = str(val) if val is not None else ""
                if s and s[0] in ("=", "+", "-", "@", "\t", "\r"):
                    return f"'{s}"
                return s

            output = io.StringIO()
            output.write("\ufeff")
            writer = csv.writer(output)
            writer.writerow(["id", "timestamp", "category", "action", "details", "user", "status"])
            for e in self._entries:
                writer.writerow([
                    _csv_safe(e.get("id", "")),
                    _csv_safe(e.get("timestamp", "")),
                    _csv_safe(e.get("category", "")),
                    _csv_safe(e.get("action", "")),
                    _csv_safe(e.get("details", "")),
                    _csv_safe(e.get("user", "admin")),
                    _csv_safe(e.get("status", "info")),
                ])
            return output.getvalue()

        # Plain text format
        lines = [
            "==================================================",
            f" DOCKRAFT - REGISTRO DE AUDITORÍA Y ACTIVIDAD",
            f" Exportado: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
            f" Total de eventos: {len(self._entries)}",
            "==================================================\n"
        ]
        for e in self._entries:
            ts = e.get("timestamp", "")
            cat = (e.get("category") or "").upper().ljust(8)
            status = e.get("status", "info").upper()
            action = e.get("action", "")
            details = e.get("details", "")
            user = e.get("user", "admin")
            lines.append(f"[{ts}] [{cat}] [{status}] ({user}) {action}: {details}")

        return "\n".join(lines)

activity_manager = ScopedManagerProxy("activity_manager")
