import hashlib
import hmac
import json
import logging
import os
import secrets
import sqlite3
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

logger = logging.getLogger("dockraft.database")

_PBKDF2_ITERATIONS = 260_000


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def hash_password(plain: str) -> str:
    """Hashes a plaintext password using PBKDF2-HMAC-SHA256 with a random 16-byte salt."""
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", (plain or "").encode("utf-8"), salt, _PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${_PBKDF2_ITERATIONS}${salt.hex()}${dk.hex()}"


def verify_password(plain: str, stored_hash: str) -> bool:
    """Verifies a plaintext password against a stored PBKDF2-HMAC-SHA256 hash."""
    if not plain or not stored_hash:
        return False
    try:
        parts = stored_hash.split("$")
        if len(parts) != 4 or parts[0] != "pbkdf2_sha256":
            return False
        iters = int(parts[1])
        salt = bytes.fromhex(parts[2])
        expected = bytes.fromhex(parts[3])
        dk = hashlib.pbkdf2_hmac("sha256", plain.encode("utf-8"), salt, iters)
        return hmac.compare_digest(dk, expected)
    except Exception:
        return False


def _resolve_initial_db_path() -> Path:
    env_db = os.getenv("DOCKRAFT_DB_PATH", "").strip()
    if env_db:
        return Path(env_db).expanduser().resolve()
    if "pytest" in sys.modules:
        tmp_dir = Path(tempfile.mkdtemp(prefix="dockraft_test_db_"))
        return (tmp_dir / "dockraft.db").resolve()
    env_state = os.getenv("DOCKRAFT_STATE_DIR", "").strip()
    if env_state:
        return (Path(env_state).expanduser().resolve() / "dockraft.db").resolve()
    return (Path(__file__).resolve().parent.parent.parent / ".dockraft_state" / "dockraft.db").resolve()


class DockraftDB:
    """Thread-safe SQLite persistence layer for Dockraft (WAL mode, zero external deps)."""

    def __init__(self, db_path: Optional[Path] = None):
        self._lock = threading.RLock()
        self.db_path: Path = Path(db_path).resolve() if db_path else _resolve_initial_db_path()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.init_schema()

    def rebind(self, new_path: Path) -> None:
        """Rebinds the database to a new file path (primarily for isolated tests)."""
        with self._lock:
            self.db_path = Path(new_path).resolve()
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            self.init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute("PRAGMA synchronous=NORMAL")
        return conn

    def init_schema(self) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS users (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        username TEXT NOT NULL UNIQUE COLLATE NOCASE,
                        password_hash TEXT NOT NULL,
                        role TEXT NOT NULL DEFAULT 'client' CHECK (role IN ('admin', 'client')),
                        is_active INTEGER NOT NULL DEFAULT 1,
                        token_version INTEGER NOT NULL DEFAULT 1,
                        notes TEXT NOT NULL DEFAULT '',
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS instances (
                        id TEXT PRIMARY KEY,
                        name TEXT NOT NULL,
                        owner_id INTEGER NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
                        data_dir TEXT NOT NULL,
                        backups_dir TEXT NOT NULL,
                        mc_port INTEGER NOT NULL DEFAULT 25565,
                        display_address TEXT NOT NULL DEFAULT '',
                        web_url TEXT NOT NULL DEFAULT '',
                        max_ram_mb INTEGER NOT NULL DEFAULT 2048,
                        max_cpu_cores INTEGER NOT NULL DEFAULT 2,
                        max_disk_gb REAL NOT NULL DEFAULT 10.0,
                        max_backups INTEGER NOT NULL DEFAULT 5,
                        suspended INTEGER NOT NULL DEFAULT 0,
                        runtime_config_json TEXT NOT NULL DEFAULT '{}',
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS tasks (
                        id TEXT NOT NULL,
                        instance_id TEXT NOT NULL REFERENCES instances(id) ON DELETE CASCADE,
                        name TEXT NOT NULL,
                        action TEXT NOT NULL,
                        command TEXT NOT NULL DEFAULT '',
                        schedule_type TEXT NOT NULL DEFAULT 'interval',
                        interval_value INTEGER NOT NULL DEFAULT 1,
                        interval_unit TEXT NOT NULL DEFAULT 'days',
                        cron_expression TEXT NOT NULL DEFAULT '0 4 * * *',
                        enabled INTEGER NOT NULL DEFAULT 1,
                        last_run TEXT,
                        created_at TEXT NOT NULL,
                        PRIMARY KEY (instance_id, id)
                    );

                    CREATE TABLE IF NOT EXISTS activity_logs (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        instance_id TEXT NOT NULL REFERENCES instances(id) ON DELETE CASCADE,
                        timestamp TEXT NOT NULL,
                        iso TEXT NOT NULL,
                        created_at REAL NOT NULL,
                        category TEXT NOT NULL,
                        action TEXT NOT NULL,
                        details TEXT NOT NULL DEFAULT '',
                        user TEXT NOT NULL DEFAULT 'admin',
                        status TEXT NOT NULL DEFAULT 'info'
                    );
                    CREATE INDEX IF NOT EXISTS idx_activity_inst_created
                        ON activity_logs(instance_id, created_at DESC);

                    CREATE TABLE IF NOT EXISTS webhooks (
                        instance_id TEXT PRIMARY KEY REFERENCES instances(id) ON DELETE CASCADE,
                        config_json TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS players (
                        instance_id TEXT NOT NULL REFERENCES instances(id) ON DELETE CASCADE,
                        player_key TEXT NOT NULL,
                        data_json TEXT NOT NULL,
                        last_timestamp REAL NOT NULL DEFAULT 0,
                        PRIMARY KEY (instance_id, player_key)
                    );

                    CREATE TABLE IF NOT EXISTS revoked_tokens (
                        token TEXT PRIMARY KEY,
                        expires_at REAL NOT NULL,
                        created_at REAL NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS kv_meta (
                        key TEXT PRIMARY KEY,
                        value TEXT NOT NULL
                    );
                    """
                )
                conn.commit()
            finally:
                conn.close()

    # --- KV Meta ---
    def get_meta(self, key: str, default: Optional[str] = None) -> Optional[str]:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT value FROM kv_meta WHERE key = ?", (key,)).fetchone()
                return str(row["value"]) if row else default
            finally:
                conn.close()

    def set_meta(self, key: str, value: str) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    "INSERT INTO kv_meta(key, value) VALUES(?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (key, str(value)),
                )
                conn.commit()
            finally:
                conn.close()

    # --- Users ---
    @staticmethod
    def _row_to_dict(row: Optional[sqlite3.Row]) -> Optional[Dict[str, Any]]:
        return dict(row) if row is not None else None

    def get_user_by_id(self, user_id: int) -> Optional[Dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM users WHERE id = ?", (int(user_id),)).fetchone()
                return self._row_to_dict(row)
            finally:
                conn.close()

    def get_user_by_username(self, username: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM users WHERE username = ? COLLATE NOCASE", (username.strip(),)).fetchone()
                return self._row_to_dict(row)
            finally:
                conn.close()

    def list_users(self) -> List[Dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    """
                    SELECT u.*, COUNT(i.id) AS instance_count
                    FROM users u
                    LEFT JOIN instances i ON i.owner_id = u.id
                    GROUP BY u.id
                    ORDER BY u.id ASC
                    """
                ).fetchall()
                return [dict(r) for r in rows]
            finally:
                conn.close()

    def create_user(
        self,
        username: str,
        password: str,
        role: str = "client",
        notes: str = "",
        is_active: bool = True,
    ) -> Dict[str, Any]:
        now = _now_iso()
        pwd_hash = hash_password(password)
        clean_user = username.strip()
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    """
                    INSERT INTO users(username, password_hash, role, is_active, token_version, notes, created_at, updated_at)
                    VALUES(?, ?, ?, ?, 1, ?, ?, ?)
                    """,
                    (clean_user, pwd_hash, role, 1 if is_active else 0, notes or "", now, now),
                )
                conn.commit()
                row = conn.execute("SELECT * FROM users WHERE id = ?", (cur.lastrowid,)).fetchone()
                return dict(row)
            finally:
                conn.close()

    def update_user(
        self,
        user_id: int,
        *,
        role: Optional[str] = None,
        is_active: Optional[bool] = None,
        notes: Optional[str] = None,
        password: Optional[str] = None,
        bump_token_version: bool = False,
    ) -> Optional[Dict[str, Any]]:
        now = _now_iso()
        with self._lock:
            conn = self._connect()
            try:
                existing = conn.execute("SELECT * FROM users WHERE id = ?", (int(user_id),)).fetchone()
                if not existing:
                    return None
                new_role = role if role is not None else existing["role"]
                new_active = (1 if is_active else 0) if is_active is not None else existing["is_active"]
                new_notes = notes if notes is not None else existing["notes"]
                new_hash = hash_password(password) if password else existing["password_hash"]
                new_tv = existing["token_version"] + (1 if (password or bump_token_version or (is_active is False and existing["is_active"] == 1)) else 0)
                conn.execute(
                    """
                    UPDATE users
                    SET role = ?, is_active = ?, notes = ?, password_hash = ?, token_version = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (new_role, new_active, new_notes, new_hash, new_tv, now, int(user_id)),
                )
                conn.commit()
                row = conn.execute("SELECT * FROM users WHERE id = ?", (int(user_id),)).fetchone()
                return dict(row) if row else None
            finally:
                conn.close()

    def delete_user(self, user_id: int) -> bool:
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute("DELETE FROM users WHERE id = ?", (int(user_id),))
                conn.commit()
                return cur.rowcount > 0
            finally:
                conn.close()

    def ensure_admin_user(self, username: str, password: str) -> Dict[str, Any]:
        """Ensures an admin user row exists matching settings.admin_user."""
        clean_user = (username or "admin").strip() or "admin"
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT * FROM users WHERE username = ? COLLATE NOCASE",
                    (clean_user,),
                ).fetchone()
                now = _now_iso()
                if row:
                    # Keep role='admin' and active=1; sync password hash if provided and changed
                    updates_needed = (row["role"] != "admin") or (row["is_active"] != 1)
                    new_hash = row["password_hash"]
                    if password and not verify_password(password, row["password_hash"]):
                        new_hash = hash_password(password)
                        updates_needed = True
                    if updates_needed:
                        conn.execute(
                            "UPDATE users SET role = 'admin', is_active = 1, password_hash = ?, updated_at = ? WHERE id = ?",
                            (new_hash, now, row["id"]),
                        )
                        conn.commit()
                        row = conn.execute("SELECT * FROM users WHERE id = ?", (row["id"],)).fetchone()
                    return dict(row)
                pwd_hash = hash_password(password or secrets.token_urlsafe(18))
                cur = conn.execute(
                    """
                    INSERT INTO users(username, password_hash, role, is_active, token_version, notes, created_at, updated_at)
                    VALUES(?, ?, 'admin', 1, 1, 'System administrator', ?, ?)
                    """,
                    (clean_user, pwd_hash, now, now),
                )
                conn.commit()
                row = conn.execute("SELECT * FROM users WHERE id = ?", (cur.lastrowid,)).fetchone()
                return dict(row)
            finally:
                conn.close()

    # --- Instances ---
    def get_instance(self, instance_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    """
                    SELECT i.*, u.username AS owner_username
                    FROM instances i
                    LEFT JOIN users u ON u.id = i.owner_id
                    WHERE i.id = ?
                    """,
                    (instance_id,),
                ).fetchone()
                return self._row_to_dict(row)
            finally:
                conn.close()

    def list_instances(self, owner_id: Optional[int] = None) -> List[Dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                if owner_id is not None:
                    rows = conn.execute(
                        """
                        SELECT i.*, u.username AS owner_username
                        FROM instances i
                        LEFT JOIN users u ON u.id = i.owner_id
                        WHERE i.owner_id = ?
                        ORDER BY (i.id = 'default') DESC, i.created_at ASC
                        """,
                        (int(owner_id),),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        """
                        SELECT i.*, u.username AS owner_username
                        FROM instances i
                        LEFT JOIN users u ON u.id = i.owner_id
                        ORDER BY (i.id = 'default') DESC, i.created_at ASC
                        """
                    ).fetchall()
                return [dict(r) for r in rows]
            finally:
                conn.close()

    def create_instance(
        self,
        instance_id: str,
        name: str,
        owner_id: int,
        data_dir: str,
        backups_dir: str,
        *,
        mc_port: int = 25565,
        display_address: str = "",
        web_url: str = "",
        max_ram_mb: int = 2048,
        max_cpu_cores: int = 2,
        max_disk_gb: float = 10.0,
        max_backups: int = 5,
        suspended: bool = False,
        runtime_config: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        now = _now_iso()
        cfg_json = json.dumps(runtime_config or {}, ensure_ascii=False)
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO instances(
                        id, name, owner_id, data_dir, backups_dir, mc_port, display_address, web_url,
                        max_ram_mb, max_cpu_cores, max_disk_gb, max_backups, suspended,
                        runtime_config_json, created_at, updated_at
                    )
                    VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        instance_id,
                        name,
                        int(owner_id),
                        str(data_dir),
                        str(backups_dir),
                        int(mc_port or 25565),
                        display_address or "",
                        web_url or "",
                        int(max_ram_mb),
                        int(max_cpu_cores),
                        float(max_disk_gb),
                        int(max_backups),
                        1 if suspended else 0,
                        cfg_json,
                        now,
                        now,
                    ),
                )
                conn.commit()
                return self.get_instance(instance_id)  # type: ignore
            finally:
                conn.close()

    def update_instance(self, instance_id: str, **fields: Any) -> Optional[Dict[str, Any]]:
        allowed = {
            "name", "owner_id", "data_dir", "backups_dir", "mc_port",
            "display_address", "web_url", "max_ram_mb", "max_cpu_cores",
            "max_disk_gb", "max_backups", "suspended", "runtime_config_json",
        }
        clean_fields = {k: v for k, v in fields.items() if k in allowed}
        if not clean_fields:
            return self.get_instance(instance_id)
        if "suspended" in clean_fields:
            clean_fields["suspended"] = 1 if clean_fields["suspended"] else 0
        clean_fields["updated_at"] = _now_iso()
        set_clause = ", ".join(f"{k} = ?" for k in clean_fields.keys())
        values = list(clean_fields.values()) + [instance_id]
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(f"UPDATE instances SET {set_clause} WHERE id = ?", values)
                conn.commit()
                if cur.rowcount == 0:
                    return None
                return self.get_instance(instance_id)
            finally:
                conn.close()

    def delete_instance(self, instance_id: str) -> bool:
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute("DELETE FROM instances WHERE id = ?", (instance_id,))
                conn.commit()
                return cur.rowcount > 0
            finally:
                conn.close()

    def get_instance_runtime_config(self, instance_id: str) -> Dict[str, Any]:
        inst = self.get_instance(instance_id)
        if not inst:
            return {}
        try:
            data = json.loads(inst.get("runtime_config_json") or "{}")
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def save_instance_runtime_config(self, instance_id: str, config: Dict[str, Any]) -> None:
        cfg_json = json.dumps(config, ensure_ascii=False)
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    "UPDATE instances SET runtime_config_json = ?, updated_at = ? WHERE id = ?",
                    (cfg_json, _now_iso(), instance_id),
                )
                conn.commit()
            finally:
                conn.close()

    # --- Tasks ---
    def load_tasks(self, instance_id: str) -> List[Dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT * FROM tasks WHERE instance_id = ? ORDER BY created_at ASC, id ASC",
                    (instance_id,),
                ).fetchall()
                result: List[Dict[str, Any]] = []
                for r in rows:
                    d = dict(r)
                    d["enabled"] = bool(d.get("enabled", 1))
                    d.pop("instance_id", None)
                    result.append(d)
                return result
            finally:
                conn.close()

    def replace_tasks(self, instance_id: str, tasks: List[Dict[str, Any]]) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("DELETE FROM tasks WHERE instance_id = ?", (instance_id,))
                for t in tasks:
                    conn.execute(
                        """
                        INSERT OR REPLACE INTO tasks(
                            id, instance_id, name, action, command, schedule_type,
                            interval_value, interval_unit, cron_expression, enabled, last_run, created_at
                        ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            str(t.get("id", "")),
                            instance_id,
                            str(t.get("name", "Tarea")),
                            str(t.get("action", "restart")),
                            str(t.get("command", "")),
                            str(t.get("schedule_type", "interval")),
                            int(t.get("interval_value", 1) or 1),
                            str(t.get("interval_unit", "days")),
                            str(t.get("cron_expression", "0 4 * * *")),
                            1 if t.get("enabled", True) else 0,
                            t.get("last_run"),
                            str(t.get("created_at", "")),
                        ),
                    )
                conn.commit()
            finally:
                conn.close()

    # --- Activity Logs ---
    def add_activity_log(self, instance_id: str, entry: Dict[str, Any], max_entries: int = 1500) -> int:
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    """
                    INSERT INTO activity_logs(instance_id, timestamp, iso, created_at, category, action, details, user, status)
                    VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        instance_id,
                        str(entry.get("timestamp", "")),
                        str(entry.get("iso", "")),
                        float(entry.get("created_at") or time.time()),
                        str(entry.get("category", "system")),
                        str(entry.get("action", "")),
                        str(entry.get("details", "")),
                        str(entry.get("user", "admin")),
                        str(entry.get("status", "info")),
                    ),
                )
                if max_entries and max_entries > 0:
                    conn.execute(
                        """
                        DELETE FROM activity_logs
                        WHERE instance_id = ? AND id NOT IN (
                            SELECT id FROM activity_logs WHERE instance_id = ? ORDER BY id DESC LIMIT ?
                        )
                        """,
                        (instance_id, instance_id, int(max_entries)),
                    )
                conn.commit()
                return int(cur.lastrowid)
            finally:
                conn.close()

    def load_activity_logs(self, instance_id: str) -> List[Dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT id, timestamp, iso, created_at, category, action, details, user, status "
                    "FROM activity_logs WHERE instance_id = ? ORDER BY id ASC",
                    (instance_id,),
                ).fetchall()
                return [dict(r) for r in rows]
            finally:
                conn.close()

    def clear_activity_logs(self, instance_id: str) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("DELETE FROM activity_logs WHERE instance_id = ?", (instance_id,))
                conn.commit()
            finally:
                conn.close()

    def prune_activity_logs(self, instance_id: str, cutoff_sec: float) -> int:
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    "DELETE FROM activity_logs WHERE instance_id = ? AND created_at < ?",
                    (instance_id, float(cutoff_sec)),
                )
                conn.commit()
                return cur.rowcount
            finally:
                conn.close()

    # --- Webhooks ---
    def get_webhooks(self, instance_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT config_json FROM webhooks WHERE instance_id = ?",
                    (instance_id,),
                ).fetchone()
                if not row:
                    return None
                data = json.loads(row["config_json"])
                return data if isinstance(data, dict) else None
            except Exception:
                return None
            finally:
                conn.close()

    def save_webhooks(self, instance_id: str, config: Dict[str, Any]) -> None:
        cfg_json = json.dumps(config, ensure_ascii=False)
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO webhooks(instance_id, config_json, updated_at)
                    VALUES(?, ?, ?)
                    ON CONFLICT(instance_id) DO UPDATE SET config_json = excluded.config_json, updated_at = excluded.updated_at
                    """,
                    (instance_id, cfg_json, _now_iso()),
                )
                conn.commit()
            finally:
                conn.close()

    # --- Players ---
    def load_players(self, instance_id: str) -> Dict[str, Dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT player_key, data_json FROM players WHERE instance_id = ?",
                    (instance_id,),
                ).fetchall()
                out: Dict[str, Dict[str, Any]] = {}
                for r in rows:
                    try:
                        out[str(r["player_key"])] = json.loads(r["data_json"])
                    except Exception:
                        pass
                return out
            finally:
                conn.close()

    def save_players(self, instance_id: str, player_map: Dict[str, Dict[str, Any]]) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("DELETE FROM players WHERE instance_id = ?", (instance_id,))
                for key, val in player_map.items():
                    conn.execute(
                        "INSERT INTO players(instance_id, player_key, data_json, last_timestamp) VALUES(?, ?, ?, ?)",
                        (
                            instance_id,
                            str(key),
                            json.dumps(val, ensure_ascii=False),
                            float((val or {}).get("last_timestamp", 0) or 0),
                        ),
                    )
                conn.commit()
            finally:
                conn.close()

    # --- Revoked Tokens ---
    def load_revoked_tokens(self) -> Set[str]:
        now = time.time()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("DELETE FROM revoked_tokens WHERE expires_at > 0 AND expires_at < ?", (now,))
                conn.commit()
                rows = conn.execute("SELECT token FROM revoked_tokens").fetchall()
                return {str(r["token"]) for r in rows}
            finally:
                conn.close()

    def add_revoked_token(self, token: str, expires_at: float) -> None:
        now = time.time()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    "INSERT OR REPLACE INTO revoked_tokens(token, expires_at, created_at) VALUES(?, ?, ?)",
                    (token, float(expires_at), now),
                )
                conn.commit()
            finally:
                conn.close()

    def prune_revoked_tokens(self, max_rows: int = 10000) -> None:
        now = time.time()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("DELETE FROM revoked_tokens WHERE expires_at > 0 AND expires_at < ?", (now,))
                conn.execute(
                    """
                    DELETE FROM revoked_tokens
                    WHERE token NOT IN (
                        SELECT token FROM revoked_tokens ORDER BY created_at DESC LIMIT ?
                    )
                    """,
                    (int(max_rows),),
                )
                conn.commit()
            finally:
                conn.close()

    # --- One-time Legacy JSON Migration ---
    def bootstrap_and_migrate(self, settings_obj: Any) -> None:
        """Ensures admin user + default instance exist and migrates legacy JSON files once."""
        with self._lock:
            admin = self.ensure_admin_user(
                getattr(settings_obj, "admin_user", "admin"),
                getattr(settings_obj, "admin_password", ""),
            )
            default_data_dir = Path(getattr(settings_obj, "_default_data_dir", settings_obj.data_dir)).resolve()
            default_backups_dir = Path(getattr(settings_obj, "_default_backups_dir", settings_obj.backups_dir)).resolve()
            default_label = ""
            try:
                default_label = settings_obj.get_instance_label()
            except Exception:
                default_label = "Mi Servidor Dockraft"
            mc_port = 25565
            try:
                detected_port = settings_obj.get_configured_mc_port()
                if detected_port:
                    mc_port = int(detected_port)
                else:
                    prop_file = default_data_dir / "server.properties"
                    if prop_file.is_file():
                        for raw_line in prop_file.read_text(encoding="utf-8", errors="replace").splitlines():
                            line = raw_line.strip()
                            if line.startswith("server-port="):
                                p_val = line.split("=", 1)[1].strip()
                                if p_val.isdigit() and 1 <= int(p_val) <= 65535:
                                    mc_port = int(p_val)
                                break
            except Exception:
                pass

            inst = self.get_instance("default")
            if not inst:
                def_cfg = getattr(settings_obj, "_default_runtime_config", {}) or {}
                max_cpu = int(def_cfg.get("cpu_cores", 2) or 2)
                max_disk = float(def_cfg.get("disk_limit_gb", 10.0) or 10.0)
                max_bk = int(def_cfg.get("backup_max_count", 5) or 5)
                self.create_instance(
                    instance_id="default",
                    name=default_label or "Principal",
                    owner_id=admin["id"],
                    data_dir=str(default_data_dir),
                    backups_dir=str(default_backups_dir),
                    mc_port=mc_port,
                    display_address="",
                    max_ram_mb=max(512, _parse_ram_mb_safe(str(def_cfg.get("max_ram", "2G")))),
                    max_cpu_cores=max(1, max_cpu),
                    max_disk_gb=max(0.0, max_disk),
                    max_backups=max(1, max_bk),
                    suspended=False,
                    runtime_config=def_cfg,
                )

            if self.get_meta("legacy_json_migrated") == "1":
                return

            # 1. Runtime config JSON + sync default instance specs
            for cfg_path in (default_data_dir / "dockraft_config.json", default_data_dir / "litemc_config.json"):
                if cfg_path.is_file():
                    try:
                        saved_cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
                        if isinstance(saved_cfg, dict) and saved_cfg:
                            cur_cfg = self.get_instance_runtime_config("default")
                            merged = {**cur_cfg, **saved_cfg}
                            self.save_instance_runtime_config("default", merged)
                            sync_fields: Dict[str, Any] = {"mc_port": mc_port}
                            if merged.get("server_name"):
                                sync_fields["name"] = str(merged["server_name"]).strip()
                            if merged.get("max_ram"):
                                sync_fields["max_ram_mb"] = max(512, _parse_ram_mb_safe(str(merged["max_ram"])))
                            if merged.get("cpu_cores"):
                                sync_fields["max_cpu_cores"] = max(1, int(merged["cpu_cores"]))
                            if merged.get("disk_limit_gb") is not None:
                                sync_fields["max_disk_gb"] = max(0.0, float(merged["disk_limit_gb"]))
                            if merged.get("backup_max_count"):
                                sync_fields["max_backups"] = max(1, int(merged["backup_max_count"]))
                            self.update_instance("default", **sync_fields)
                            break
                    except Exception as e:
                        logger.warning("[Dockraft DB] Error migrating %s: %s", cfg_path.name, e)

            # 2. Tasks JSON
            tasks_file = default_data_dir / "tasks.json"
            if tasks_file.is_file() and not self.load_tasks("default"):
                try:
                    tasks_data = json.loads(tasks_file.read_text(encoding="utf-8"))
                    if isinstance(tasks_data, list) and tasks_data:
                        self.replace_tasks("default", tasks_data)
                except Exception as e:
                    logger.warning("[Dockraft DB] Error migrating tasks.json: %s", e)

            # 3. Activity logs JSON
            act_file = default_data_dir / "activity_logs.json"
            if act_file.is_file() and not self.load_activity_logs("default"):
                try:
                    act_data = json.loads(act_file.read_text(encoding="utf-8"))
                    if isinstance(act_data, list):
                        for entry in act_data[-1500:]:
                            if isinstance(entry, dict):
                                try:
                                    self.add_activity_log("default", entry, max_entries=1500)
                                except Exception:
                                    pass
                except Exception as e:
                    logger.warning("[Dockraft DB] Error migrating activity_logs.json: %s", e)

            # 4. Webhooks JSON
            wh_file = default_data_dir / "webhooks.json"
            if wh_file.is_file() and self.get_webhooks("default") is None:
                try:
                    wh_data = json.loads(wh_file.read_text(encoding="utf-8"))
                    if isinstance(wh_data, dict):
                        self.save_webhooks("default", wh_data)
                except Exception as e:
                    logger.warning("[Dockraft DB] Error migrating webhooks.json: %s", e)

            # 5. Players JSON
            pl_file = default_data_dir / "dockraft_players.json"
            if pl_file.is_file() and not self.load_players("default"):
                try:
                    pl_data = json.loads(pl_file.read_text(encoding="utf-8"))
                    if isinstance(pl_data, dict) and pl_data:
                        self.save_players("default", pl_data)
                except Exception as e:
                    logger.warning("[Dockraft DB] Error migrating dockraft_players.json: %s", e)

            # 6. Revoked tokens JSON
            state_dir = getattr(settings_obj, "panel_state_dir", default_data_dir.parent / ".dockraft_state")
            rev_file = Path(state_dir) / ".revoked_tokens.json"
            if rev_file.is_file():
                try:
                    rev_data = json.loads(rev_file.read_text(encoding="utf-8"))
                    if isinstance(rev_data, list):
                        exp = time.time() + 86400 * 30
                        for tok in rev_data:
                            if isinstance(tok, str) and ":" in tok:
                                self.add_revoked_token(tok, exp)
                except Exception as e:
                    logger.warning("[Dockraft DB] Error migrating .revoked_tokens.json: %s", e)

            self.set_meta("legacy_json_migrated", "1")


def _parse_ram_mb_safe(val: str) -> int:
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
    return 2048


db = DockraftDB()
