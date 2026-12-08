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
from typing import Any, Dict, List, Optional, Set, Tuple

logger = logging.getLogger("dockraft.database")

_PBKDF2_ITERATIONS = 260_000

VALID_INSTANCE_PERMISSIONS = (
    "console",
    "power",
    "players",
    "files",
    "backups",
    "tasks",
    "settings",
    "installer",
)


def _get_db_secret_key() -> str:
    try:
        from app.config import settings
        return str(getattr(settings, "secret_key", "") or "")
    except Exception:
        return os.getenv("SECRET_KEY", "")


def _derive_enc_keys(secret_key: str) -> Tuple[bytes, bytes]:
    base = secret_key.encode("utf-8")
    enc_key = hashlib.sha256(b"dockraft:db-enc:v1:" + base).digest()
    mac_key = hashlib.sha256(b"dockraft:db-mac:v1:" + base).digest()
    return enc_key, mac_key


def _encrypt_secret(plain: str) -> str:
    val = str(plain or "")
    if not val:
        return ""
    if val.startswith("enc1$"):
        return val
    secret_key = _get_db_secret_key()
    if not secret_key:
        return val
    enc_key, mac_key = _derive_enc_keys(secret_key)
    nonce = secrets.token_bytes(16)
    pt = val.encode("utf-8")
    ct = bytearray(len(pt))
    counter = 0
    offset = 0
    while offset < len(pt):
        block = hmac.new(enc_key, nonce + counter.to_bytes(4, "big"), hashlib.sha256).digest()
        take = min(len(block), len(pt) - offset)
        for i in range(take):
            ct[offset + i] = pt[offset + i] ^ block[i]
        offset += take
        counter += 1
    ct_bytes = bytes(ct)
    tag = hmac.new(mac_key, b"enc1:" + nonce + ct_bytes, hashlib.sha256).hexdigest()
    return f"enc1${nonce.hex()}${ct_bytes.hex()}${tag}"


def _decrypt_secret(stored: str) -> str:
    val = str(stored or "")
    if not val:
        return ""
    if not val.startswith("enc1$"):
        return val
    secret_key = _get_db_secret_key()
    if not secret_key:
        return ""
    try:
        parts = val.split("$")
        if len(parts) != 4 or parts[0] != "enc1":
            return ""
        nonce = bytes.fromhex(parts[1])
        ct_bytes = bytes.fromhex(parts[2])
        tag = parts[3]
        enc_key, mac_key = _derive_enc_keys(secret_key)
        expected_tag = hmac.new(mac_key, b"enc1:" + nonce + ct_bytes, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(tag, expected_tag):
            logger.warning("[Dockraft] Secret decryption MAC mismatch in kv_meta.")
            return ""
        pt = bytearray(len(ct_bytes))
        counter = 0
        offset = 0
        while offset < len(ct_bytes):
            block = hmac.new(enc_key, nonce + counter.to_bytes(4, "big"), hashlib.sha256).digest()
            take = min(len(block), len(ct_bytes) - offset)
            for i in range(take):
                pt[offset + i] = ct_bytes[offset + i] ^ block[i]
            offset += take
            counter += 1
        return bytes(pt).decode("utf-8")
    except Exception:
        logger.warning("[Dockraft] Failed to decrypt secret in kv_meta.")
        return ""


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
                        full_name TEXT NOT NULL DEFAULT '',
                        email TEXT NOT NULL DEFAULT '',
                        phone TEXT NOT NULL DEFAULT '',
                        billing_cycle TEXT NOT NULL DEFAULT 'none',
                        billing_amount REAL NOT NULL DEFAULT 0.0,
                        billing_currency TEXT NOT NULL DEFAULT 'USD',
                        next_billing_date TEXT NOT NULL DEFAULT '',
                        billing_status TEXT NOT NULL DEFAULT 'active',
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
                        server_edition TEXT NOT NULL DEFAULT 'java',
                        bedrock_port INTEGER DEFAULT NULL,
                        display_address TEXT NOT NULL DEFAULT '',
                        bedrock_display_address TEXT NOT NULL DEFAULT '',
                        web_url TEXT NOT NULL DEFAULT '',
                        max_ram_mb INTEGER NOT NULL DEFAULT 2048,
                        max_cpu_cores INTEGER NOT NULL DEFAULT 2,
                        max_disk_gb REAL NOT NULL DEFAULT 10.0,
                        max_backups INTEGER NOT NULL DEFAULT 5,
                        suspended INTEGER NOT NULL DEFAULT 0,
                        runtime_config_json TEXT NOT NULL DEFAULT '{}',
                        plan_id TEXT NOT NULL DEFAULT '',
                        plan_name TEXT NOT NULL DEFAULT '',
                        billing_type TEXT NOT NULL DEFAULT 'recurring',
                        billing_cycle TEXT NOT NULL DEFAULT 'monthly',
                        billing_amount REAL NOT NULL DEFAULT 0.0,
                        billing_currency TEXT NOT NULL DEFAULT 'USD',
                        next_billing_date TEXT NOT NULL DEFAULT '',
                        billing_status TEXT NOT NULL DEFAULT 'active',
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS tasks (
                        id TEXT NOT NULL,
                        instance_id TEXT NOT NULL REFERENCES instances(id) ON DELETE CASCADE,
                        name TEXT NOT NULL,
                        action TEXT NOT NULL,
                        command TEXT NOT NULL DEFAULT '',
                        pre_command TEXT NOT NULL DEFAULT '',
                        pre_command_delay_seconds INTEGER NOT NULL DEFAULT 0,
                        post_command TEXT NOT NULL DEFAULT '',
                        backup_policy_id TEXT,
                        system_managed INTEGER NOT NULL DEFAULT 0,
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

                    CREATE TABLE IF NOT EXISTS plans (
                        id TEXT PRIMARY KEY,
                        name TEXT NOT NULL,
                        description TEXT NOT NULL DEFAULT '',
                        server_edition TEXT NOT NULL DEFAULT 'java',
                        max_ram_mb INTEGER NOT NULL DEFAULT 2048,
                        max_cpu_cores INTEGER NOT NULL DEFAULT 2,
                        max_disk_gb REAL NOT NULL DEFAULT 10.0,
                        max_backups INTEGER NOT NULL DEFAULT 5,
                        billing_type TEXT NOT NULL DEFAULT 'recurring',
                        billing_cycle TEXT NOT NULL DEFAULT 'monthly',
                        price REAL NOT NULL DEFAULT 0.0,
                        currency TEXT NOT NULL DEFAULT 'USD',
                        is_active INTEGER NOT NULL DEFAULT 1,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS billing_payments (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        instance_id TEXT NOT NULL,
                        instance_name TEXT NOT NULL DEFAULT '',
                        owner_username TEXT NOT NULL DEFAULT '',
                        plan_name TEXT NOT NULL DEFAULT '',
                        billing_cycle TEXT NOT NULL DEFAULT 'monthly',
                        amount REAL NOT NULL DEFAULT 0.0,
                        currency TEXT NOT NULL DEFAULT 'USD',
                        previous_due_date TEXT NOT NULL DEFAULT '',
                        new_due_date TEXT NOT NULL DEFAULT '',
                        recorded_by TEXT NOT NULL DEFAULT 'admin',
                        created_at TEXT NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_billing_payments_created
                        ON billing_payments(created_at DESC);

                    CREATE TABLE IF NOT EXISTS notification_logs (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        channel TEXT NOT NULL,
                        recipient TEXT NOT NULL DEFAULT '',
                        subject TEXT NOT NULL DEFAULT '',
                        status TEXT NOT NULL DEFAULT 'ok',
                        detail TEXT NOT NULL DEFAULT '',
                        created_at TEXT NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_notif_logs_created
                        ON notification_logs(created_at DESC);

                    CREATE TABLE IF NOT EXISTS instance_alerts (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        instance_id TEXT NOT NULL,
                        alert_type TEXT NOT NULL,
                        severity TEXT NOT NULL DEFAULT 'warning',
                        title TEXT NOT NULL,
                        message TEXT NOT NULL,
                        dismissed INTEGER NOT NULL DEFAULT 0,
                        created_at TEXT NOT NULL,
                        dismissed_at TEXT NOT NULL DEFAULT ''
                    );
                    CREATE INDEX IF NOT EXISTS idx_instance_alerts_active
                        ON instance_alerts(instance_id, dismissed, id DESC);

                    CREATE TABLE IF NOT EXISTS instance_members (
                        instance_id TEXT NOT NULL REFERENCES instances(id) ON DELETE CASCADE,
                        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                        permissions_json TEXT NOT NULL DEFAULT '[]',
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL,
                        PRIMARY KEY (instance_id, user_id)
                    );
                    CREATE INDEX IF NOT EXISTS idx_instance_members_user
                        ON instance_members(user_id);

                    CREATE TABLE IF NOT EXISTS user_passkeys (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                        credential_id TEXT NOT NULL UNIQUE,
                        public_key_b64 TEXT NOT NULL,
                        sign_count INTEGER NOT NULL DEFAULT 0,
                        name TEXT NOT NULL DEFAULT 'Passkey',
                        transports_json TEXT NOT NULL DEFAULT '[]',
                        created_at TEXT NOT NULL,
                        last_used_at TEXT NOT NULL DEFAULT ''
                    );
                    CREATE INDEX IF NOT EXISTS idx_user_passkeys_user
                        ON user_passkeys(user_id);

                    CREATE TABLE IF NOT EXISTS user_sessions (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                        token_hash TEXT NOT NULL UNIQUE,
                        method TEXT NOT NULL DEFAULT 'password',
                        ip_address TEXT NOT NULL DEFAULT '',
                        user_agent TEXT NOT NULL DEFAULT '',
                        created_at TEXT NOT NULL,
                        last_seen_at TEXT NOT NULL,
                        revoked INTEGER NOT NULL DEFAULT 0,
                        revoked_at TEXT NOT NULL DEFAULT ''
                    );
                    CREATE INDEX IF NOT EXISTS idx_user_sessions_user
                        ON user_sessions(user_id, created_at DESC);
                    """
                )
                existing_user_cols = {
                    row["name"] for row in conn.execute("PRAGMA table_info(users)").fetchall()
                }
                user_migrations = [
                    ("full_name", "TEXT NOT NULL DEFAULT ''"),
                    ("email", "TEXT NOT NULL DEFAULT ''"),
                    ("phone", "TEXT NOT NULL DEFAULT ''"),
                    ("billing_cycle", "TEXT NOT NULL DEFAULT 'none'"),
                    ("billing_amount", "REAL NOT NULL DEFAULT 0.0"),
                    ("billing_currency", "TEXT NOT NULL DEFAULT 'USD'"),
                    ("next_billing_date", "TEXT NOT NULL DEFAULT ''"),
                    ("billing_status", "TEXT NOT NULL DEFAULT 'active'"),
                    ("totp_secret_enc", "TEXT NOT NULL DEFAULT ''"),
                    ("totp_enabled", "INTEGER NOT NULL DEFAULT 0"),
                    ("totp_backup_codes_json", "TEXT NOT NULL DEFAULT '[]'"),
                    ("totp_last_step", "INTEGER NOT NULL DEFAULT 0"),
                ]
                for col_name, col_def in user_migrations:
                    if col_name not in existing_user_cols:
                        conn.execute(f"ALTER TABLE users ADD COLUMN {col_name} {col_def}")

                existing_inst_cols = {
                    row["name"] for row in conn.execute("PRAGMA table_info(instances)").fetchall()
                }
                inst_migrations = [
                    ("server_edition", "TEXT NOT NULL DEFAULT 'java'"),
                    ("bedrock_port", "INTEGER DEFAULT NULL"),
                    ("bedrock_display_address", "TEXT NOT NULL DEFAULT ''"),
                    ("plan_id", "TEXT NOT NULL DEFAULT ''"),
                    ("plan_name", "TEXT NOT NULL DEFAULT ''"),
                    ("billing_type", "TEXT NOT NULL DEFAULT 'recurring'"),
                    ("billing_cycle", "TEXT NOT NULL DEFAULT 'monthly'"),
                    ("billing_amount", "REAL NOT NULL DEFAULT 0.0"),
                    ("billing_currency", "TEXT NOT NULL DEFAULT 'USD'"),
                    ("next_billing_date", "TEXT NOT NULL DEFAULT ''"),
                    ("billing_status", "TEXT NOT NULL DEFAULT 'active'"),
                    ("totp_secret_enc", "TEXT NOT NULL DEFAULT ''"),
                    ("totp_enabled", "INTEGER NOT NULL DEFAULT 0"),
                    ("totp_backup_codes_json", "TEXT NOT NULL DEFAULT '[]'"),
                    ("totp_last_step", "INTEGER NOT NULL DEFAULT 0"),
                ]
                for col_name, col_def in inst_migrations:
                    if col_name not in existing_inst_cols:
                        conn.execute(f"ALTER TABLE instances ADD COLUMN {col_name} {col_def}")

                existing_plan_cols = {
                    row["name"] for row in conn.execute("PRAGMA table_info(plans)").fetchall()
                }
                plan_migrations = [
                    ("server_edition", "TEXT NOT NULL DEFAULT 'java'"),
                ]
                for col_name, col_def in plan_migrations:
                    if col_name not in existing_plan_cols:
                        conn.execute(f"ALTER TABLE plans ADD COLUMN {col_name} {col_def}")

                existing_task_cols = {
                    row["name"] for row in conn.execute("PRAGMA table_info(tasks)").fetchall()
                }
                task_migrations = [
                    ("pre_command", "TEXT NOT NULL DEFAULT ''"),
                    ("pre_command_delay_seconds", "INTEGER NOT NULL DEFAULT 0"),
                    ("post_command", "TEXT NOT NULL DEFAULT ''"),
                    ("backup_policy_id", "TEXT"),
                    ("system_managed", "INTEGER NOT NULL DEFAULT 0"),
                ]
                for col_name, col_def in task_migrations:
                    if col_name not in existing_task_cols:
                        conn.execute(f"ALTER TABLE tasks ADD COLUMN {col_name} {col_def}")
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

    def get_user_by_email(self, email: str) -> Optional[Dict[str, Any]]:
        clean = (email or "").strip()
        if not clean or "@" not in clean:
            return None
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT * FROM users WHERE email = ? COLLATE NOCASE AND is_active = 1 ORDER BY id ASC LIMIT 1",
                    (clean,),
                ).fetchone()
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

    @staticmethod
    def _sanitize_permissions(permissions: Optional[List[str]]) -> List[str]:
        raw = {str(p or "").strip().lower() for p in (permissions or [])}
        return [p for p in VALID_INSTANCE_PERMISSIONS if p in raw]

    def get_instance_membership(self, instance_id: str, user_id: int) -> Optional[Dict[str, Any]]:
        """Returns {'role': 'owner'|'member', 'permissions': [...]} for user_id on instance_id, or None."""
        with self._lock:
            conn = self._connect()
            try:
                inst = conn.execute(
                    "SELECT owner_id FROM instances WHERE id = ?",
                    (instance_id,),
                ).fetchone()
                if not inst:
                    return None
                if int(inst["owner_id"]) == int(user_id):
                    return {"role": "owner", "permissions": list(VALID_INSTANCE_PERMISSIONS)}
                row = conn.execute(
                    "SELECT permissions_json FROM instance_members WHERE instance_id = ? AND user_id = ?",
                    (instance_id, int(user_id)),
                ).fetchone()
                if not row:
                    return None
                try:
                    perms = json.loads(row["permissions_json"] or "[]")
                except Exception:
                    perms = []
                return {"role": "member", "permissions": self._sanitize_permissions(perms)}
            finally:
                conn.close()

    def list_instances_for_user(self, user_id: int) -> List[Dict[str, Any]]:
        """Lists all owned and shared instances for user_id, annotated with access_role & permissions."""
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    """
                    SELECT i.*, u.username AS owner_username,
                           CASE WHEN i.owner_id = ? THEN 'owner' ELSE 'member' END AS access_role,
                           m.permissions_json AS member_permissions_json
                    FROM instances i
                    LEFT JOIN users u ON u.id = i.owner_id
                    LEFT JOIN instance_members m ON m.instance_id = i.id AND m.user_id = ?
                    WHERE i.owner_id = ? OR m.user_id = ?
                    ORDER BY (i.id = 'default') DESC, i.created_at ASC
                    """,
                    (int(user_id), int(user_id), int(user_id), int(user_id)),
                ).fetchall()
                result: List[Dict[str, Any]] = []
                for r in rows:
                    d = dict(r)
                    role = d.get("access_role") or "owner"
                    raw_pj = d.pop("member_permissions_json", None)
                    if role == "owner":
                        d["permissions"] = list(VALID_INSTANCE_PERMISSIONS)
                    else:
                        try:
                            parsed = json.loads(raw_pj or "[]")
                        except Exception:
                            parsed = []
                        d["permissions"] = self._sanitize_permissions(parsed)
                    result.append(d)
                return result
            finally:
                conn.close()

    def list_instance_members(self, instance_id: str) -> List[Dict[str, Any]]:
        """Lists all sub-users with delegated access to instance_id."""
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    """
                    SELECT m.user_id, m.permissions_json, m.created_at, m.updated_at,
                           u.username, u.full_name, u.email, u.is_active
                    FROM instance_members m
                    JOIN users u ON u.id = m.user_id
                    WHERE m.instance_id = ?
                    ORDER BY u.username ASC
                    """,
                    (instance_id,),
                ).fetchall()
                out: List[Dict[str, Any]] = []
                for r in rows:
                    try:
                        perms = json.loads(r["permissions_json"] or "[]")
                    except Exception:
                        perms = []
                    out.append({
                        "user_id": int(r["user_id"]),
                        "username": r["username"],
                        "full_name": r["full_name"] or "",
                        "email": r["email"] or "",
                        "is_active": bool(r["is_active"]),
                        "permissions": self._sanitize_permissions(perms),
                        "created_at": r["created_at"],
                        "updated_at": r["updated_at"],
                    })
                return out
            finally:
                conn.close()

    def upsert_instance_member(
        self,
        instance_id: str,
        user_id: int,
        permissions: List[str],
    ) -> Dict[str, Any]:
        clean_perms = self._sanitize_permissions(permissions)
        now = _now_iso()
        pj = json.dumps(clean_perms)
        with self._lock:
            conn = self._connect()
            try:
                existing = conn.execute(
                    "SELECT created_at FROM instance_members WHERE instance_id = ? AND user_id = ?",
                    (instance_id, int(user_id)),
                ).fetchone()
                created_at = existing["created_at"] if existing else now
                conn.execute(
                    """
                    INSERT OR REPLACE INTO instance_members(
                        instance_id, user_id, permissions_json, created_at, updated_at
                    ) VALUES(?, ?, ?, ?, ?)
                    """,
                    (instance_id, int(user_id), pj, created_at, now),
                )
                conn.commit()
            finally:
                conn.close()
        members = self.list_instance_members(instance_id)
        return next((m for m in members if m["user_id"] == int(user_id)), {
            "user_id": int(user_id),
            "permissions": clean_perms,
            "created_at": now,
            "updated_at": now,
        })

    def remove_instance_member(self, instance_id: str, user_id: int) -> bool:
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    "DELETE FROM instance_members WHERE instance_id = ? AND user_id = ?",
                    (instance_id, int(user_id)),
                )
                conn.commit()
                return cur.rowcount > 0
            finally:
                conn.close()

    # --- MFA (2FA TOTP) & Passkeys ---
    def get_user_mfa_state(self, user_id: int) -> Dict[str, Any]:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT totp_secret_enc, totp_enabled, totp_backup_codes_json, totp_last_step FROM users WHERE id = ?",
                    (int(user_id),),
                ).fetchone()
                pk_cnt_row = conn.execute(
                    "SELECT COUNT(*) AS c FROM user_passkeys WHERE user_id = ?",
                    (int(user_id),),
                ).fetchone()
                if not row:
                    return {
                        "totp_enabled": False,
                        "totp_secret": "",
                        "backup_code_hashes": [],
                        "totp_last_step": 0,
                        "passkeys_count": 0,
                    }
                try:
                    hashes = json.loads(row["totp_backup_codes_json"] or "[]")
                    if not isinstance(hashes, list):
                        hashes = []
                except Exception:
                    hashes = []
                return {
                    "totp_enabled": bool(row["totp_enabled"]),
                    "totp_secret": _decrypt_secret(row["totp_secret_enc"] or ""),
                    "backup_code_hashes": [str(h) for h in hashes],
                    "totp_last_step": int(row["totp_last_step"] or 0),
                    "passkeys_count": int(pk_cnt_row["c"]) if pk_cnt_row else 0,
                }
            finally:
                conn.close()

    def enable_user_totp(self, user_id: int, secret: str, backup_code_hashes: List[str]) -> None:
        enc = _encrypt_secret(secret)
        now = _now_iso()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    UPDATE users
                    SET totp_secret_enc = ?, totp_enabled = 1, totp_backup_codes_json = ?, totp_last_step = 0, updated_at = ?
                    WHERE id = ?
                    """,
                    (enc, json.dumps(list(backup_code_hashes or [])), now, int(user_id)),
                )
                conn.commit()
            finally:
                conn.close()

    def disable_user_totp(self, user_id: int) -> None:
        now = _now_iso()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    UPDATE users
                    SET totp_secret_enc = '', totp_enabled = 0, totp_backup_codes_json = '[]', totp_last_step = 0, updated_at = ?
                    WHERE id = ?
                    """,
                    (now, int(user_id)),
                )
                conn.commit()
            finally:
                conn.close()

    def update_user_totp_last_step(self, user_id: int, step: int) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    "UPDATE users SET totp_last_step = ? WHERE id = ?",
                    (int(step), int(user_id)),
                )
                conn.commit()
            finally:
                conn.close()

    def replace_user_backup_codes(self, user_id: int, hashes: List[str]) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    "UPDATE users SET totp_backup_codes_json = ? WHERE id = ?",
                    (json.dumps(list(hashes or [])), int(user_id)),
                )
                conn.commit()
            finally:
                conn.close()

    def list_user_passkeys(self, user_id: int) -> List[Dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT id, user_id, credential_id, public_key_b64, sign_count, name, transports_json, created_at, last_used_at FROM user_passkeys WHERE user_id = ? ORDER BY id DESC",
                    (int(user_id),),
                ).fetchall()
                out: List[Dict[str, Any]] = []
                for r in rows:
                    try:
                        transports = json.loads(r["transports_json"] or "[]")
                    except Exception:
                        transports = []
                    out.append({
                        "id": int(r["id"]),
                        "user_id": int(r["user_id"]),
                        "credential_id": r["credential_id"],
                        "public_key_b64": r["public_key_b64"],
                        "sign_count": int(r["sign_count"] or 0),
                        "name": r["name"] or "Passkey",
                        "transports": transports,
                        "created_at": r["created_at"],
                        "last_used_at": r["last_used_at"] or "",
                    })
                return out
            finally:
                conn.close()

    def get_passkey_by_credential_id(self, credential_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                r = conn.execute(
                    "SELECT id, user_id, credential_id, public_key_b64, sign_count, name, transports_json, created_at, last_used_at FROM user_passkeys WHERE credential_id = ?",
                    (str(credential_id or ""),),
                ).fetchone()
                if not r:
                    return None
                try:
                    transports = json.loads(r["transports_json"] or "[]")
                except Exception:
                    transports = []
                return {
                    "id": int(r["id"]),
                    "user_id": int(r["user_id"]),
                    "credential_id": r["credential_id"],
                    "public_key_b64": r["public_key_b64"],
                    "sign_count": int(r["sign_count"] or 0),
                    "name": r["name"] or "Passkey",
                    "transports": transports,
                    "created_at": r["created_at"],
                    "last_used_at": r["last_used_at"] or "",
                }
            finally:
                conn.close()

    def add_user_passkey(
        self,
        user_id: int,
        credential_id: str,
        public_key_b64: str,
        sign_count: int,
        name: str,
        transports: List[str],
    ) -> Dict[str, Any]:
        now = _now_iso()
        clean_name = (str(name or "").strip() or "Passkey")[:64]
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    """
                    INSERT INTO user_passkeys(user_id, credential_id, public_key_b64, sign_count, name, transports_json, created_at, last_used_at)
                    VALUES(?, ?, ?, ?, ?, ?, ?, '')
                    """,
                    (int(user_id), credential_id, public_key_b64, int(sign_count or 0), clean_name, json.dumps(list(transports or [])), now),
                )
                pk_id = int(cur.lastrowid)
                conn.commit()
            finally:
                conn.close()
        return {
            "id": pk_id,
            "user_id": int(user_id),
            "credential_id": credential_id,
            "sign_count": int(sign_count or 0),
            "name": clean_name,
            "transports": list(transports or []),
            "created_at": now,
            "last_used_at": "",
        }

    def update_passkey_usage(self, credential_id: str, sign_count: int) -> None:
        now = _now_iso()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    "UPDATE user_passkeys SET sign_count = ?, last_used_at = ? WHERE credential_id = ?",
                    (int(sign_count or 0), now, str(credential_id or "")),
                )
                conn.commit()
            finally:
                conn.close()

    def delete_user_passkey(self, user_id: int, passkey_id: int) -> bool:
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    "DELETE FROM user_passkeys WHERE id = ? AND user_id = ?",
                    (int(passkey_id), int(user_id)),
                )
                conn.commit()
                return cur.rowcount > 0
            finally:
                conn.close()

    # --- User Sessions & Login History ---
    @staticmethod
    def _hash_session_token(token: str) -> str:
        return hashlib.sha256(str(token or "").encode("utf-8")).hexdigest()

    def record_user_session(
        self,
        user_id: int,
        token: str,
        *,
        method: str = "password",
        ip_address: str = "",
        user_agent: str = "",
    ) -> int:
        now = _now_iso()
        tok_hash = self._hash_session_token(token)
        clean_ua = str(user_agent or "").strip()[:240]
        clean_ip = str(ip_address or "").strip()[:64]
        clean_method = str(method or "password").strip()[:24]
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    """
                    INSERT OR REPLACE INTO user_sessions(
                        user_id, token_hash, method, ip_address, user_agent,
                        created_at, last_seen_at, revoked, revoked_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, 0, '')
                    """,
                    (int(user_id), tok_hash, clean_method, clean_ip, clean_ua, now, now),
                )
                sid = int(cur.lastrowid or 0)
                # Keep the most recent 30 sessions per user
                conn.execute(
                    """
                    DELETE FROM user_sessions
                    WHERE user_id = ?
                      AND id NOT IN (
                          SELECT id FROM user_sessions WHERE user_id = ? ORDER BY id DESC LIMIT 30
                      )
                    """,
                    (int(user_id), int(user_id)),
                )
                conn.commit()
                return sid
            finally:
                conn.close()

    def list_user_sessions(self, user_id: int, limit: int = 20) -> List[Dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    """
                    SELECT id, user_id, token_hash, method, ip_address, user_agent,
                           created_at, last_seen_at, revoked, revoked_at
                    FROM user_sessions
                    WHERE user_id = ?
                    ORDER BY id DESC
                    LIMIT ?
                    """,
                    (int(user_id), max(1, min(50, int(limit)))),
                ).fetchall()
                return [
                    {
                        "id": int(r["id"]),
                        "user_id": int(r["user_id"]),
                        "token_hash": r["token_hash"],
                        "method": r["method"] or "password",
                        "ip_address": r["ip_address"] or "",
                        "user_agent": r["user_agent"] or "",
                        "created_at": r["created_at"] or "",
                        "last_seen_at": r["last_seen_at"] or "",
                        "revoked": bool(r["revoked"]),
                        "revoked_at": r["revoked_at"] or "",
                    }
                    for r in rows
                ]
            finally:
                conn.close()

    def is_session_revoked_by_token(self, token: str) -> bool:
        if not token:
            return False
        tok_hash = self._hash_session_token(token)
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT revoked FROM user_sessions WHERE token_hash = ? LIMIT 1",
                    (tok_hash,),
                ).fetchone()
                return bool(row and row["revoked"])
            finally:
                conn.close()

    def revoke_user_session(self, user_id: int, session_id: int) -> Optional[str]:
        now = _now_iso()
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT token_hash FROM user_sessions WHERE id = ? AND user_id = ?",
                    (int(session_id), int(user_id)),
                ).fetchone()
                if not row:
                    return None
                conn.execute(
                    "UPDATE user_sessions SET revoked = 1, revoked_at = ? WHERE id = ? AND user_id = ?",
                    (now, int(session_id), int(user_id)),
                )
                conn.commit()
                return str(row["token_hash"])
            finally:
                conn.close()

    def revoke_session_by_token(self, token: str) -> None:
        if not token:
            return
        now = _now_iso()
        tok_hash = self._hash_session_token(token)
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    "UPDATE user_sessions SET revoked = 1, revoked_at = ? WHERE token_hash = ?",
                    (now, tok_hash),
                )
                conn.commit()
            finally:
                conn.close()

    def revoke_other_user_sessions(self, user_id: int, current_token: str) -> int:
        now = _now_iso()
        cur_hash = self._hash_session_token(current_token) if current_token else ""
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    """
                    UPDATE user_sessions
                    SET revoked = 1, revoked_at = ?
                    WHERE user_id = ? AND revoked = 0 AND token_hash != ?
                    """,
                    (now, int(user_id), cur_hash),
                )
                conn.commit()
                return int(cur.rowcount or 0)
            finally:
                conn.close()

    def update_session_token_on_refresh(self, old_token: str, new_token: str) -> None:
        if not old_token or not new_token:
            return
        now = _now_iso()
        old_hash = self._hash_session_token(old_token)
        new_hash = self._hash_session_token(new_token)
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    UPDATE user_sessions
                    SET token_hash = ?, last_seen_at = ?
                    WHERE token_hash = ? AND revoked = 0
                    """,
                    (new_hash, now, old_hash),
                )
                conn.commit()
            finally:
                conn.close()

    def reset_user_mfa(self, user_id: int) -> None:
        self.disable_user_totp(user_id)
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("DELETE FROM user_passkeys WHERE user_id = ?", (int(user_id),))
                conn.commit()
            finally:
                conn.close()

    def create_user(
        self,
        username: str,
        password: str,
        role: str = "client",
        notes: str = "",
        is_active: bool = True,
        *,
        full_name: str = "",
        email: str = "",
        phone: str = "",
        billing_cycle: str = "none",
        billing_amount: float = 0.0,
        billing_currency: str = "USD",
        next_billing_date: str = "",
        billing_status: str = "active",
    ) -> Dict[str, Any]:
        now = _now_iso()
        pwd_hash = hash_password(password)
        clean_user = username.strip()
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    """
                    INSERT INTO users(
                        username, password_hash, role, is_active, token_version, notes,
                        full_name, email, phone, billing_cycle, billing_amount,
                        billing_currency, next_billing_date, billing_status,
                        created_at, updated_at
                    )
                    VALUES(?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        clean_user,
                        pwd_hash,
                        role,
                        1 if is_active else 0,
                        notes or "",
                        full_name or "",
                        email or "",
                        phone or "",
                        billing_cycle or "none",
                        float(billing_amount or 0.0),
                        (billing_currency or "USD").upper(),
                        next_billing_date or "",
                        billing_status or "active",
                        now,
                        now,
                    ),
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
        username: Optional[str] = None,
        role: Optional[str] = None,
        is_active: Optional[bool] = None,
        notes: Optional[str] = None,
        password: Optional[str] = None,
        bump_token_version: bool = False,
        full_name: Optional[str] = None,
        email: Optional[str] = None,
        phone: Optional[str] = None,
        billing_cycle: Optional[str] = None,
        billing_amount: Optional[float] = None,
        billing_currency: Optional[str] = None,
        next_billing_date: Optional[str] = None,
        billing_status: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        now = _now_iso()
        with self._lock:
            conn = self._connect()
            try:
                existing = conn.execute("SELECT * FROM users WHERE id = ?", (int(user_id),)).fetchone()
                if not existing:
                    return None
                new_username = username.strip() if username is not None else existing["username"]
                username_changed = new_username != existing["username"]
                new_role = role if role is not None else existing["role"]
                new_active = (1 if is_active else 0) if is_active is not None else existing["is_active"]
                new_notes = notes if notes is not None else existing["notes"]
                new_hash = hash_password(password) if password else existing["password_hash"]
                new_tv = existing["token_version"] + (1 if (password or username_changed or bump_token_version or (is_active is False and existing["is_active"] == 1)) else 0)
                new_full_name = full_name if full_name is not None else (existing["full_name"] or "")
                new_email = email if email is not None else (existing["email"] or "")
                new_phone = phone if phone is not None else (existing["phone"] or "")
                new_cycle = billing_cycle if billing_cycle is not None else (existing["billing_cycle"] or "none")
                new_amount = float(billing_amount) if billing_amount is not None else float(existing["billing_amount"] or 0.0)
                new_currency = (billing_currency or "USD").upper() if billing_currency is not None else (existing["billing_currency"] or "USD")
                new_next_date = next_billing_date if next_billing_date is not None else (existing["next_billing_date"] or "")
                new_bstatus = billing_status if billing_status is not None else (existing["billing_status"] or "active")
                conn.execute(
                    """
                    UPDATE users
                    SET username = ?, role = ?, is_active = ?, notes = ?, password_hash = ?, token_version = ?,
                        full_name = ?, email = ?, phone = ?, billing_cycle = ?, billing_amount = ?,
                        billing_currency = ?, next_billing_date = ?, billing_status = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        new_username,
                        new_role,
                        new_active,
                        new_notes,
                        new_hash,
                        new_tv,
                        new_full_name,
                        new_email,
                        new_phone,
                        new_cycle,
                        new_amount,
                        new_currency,
                        new_next_date,
                        new_bstatus,
                        now,
                        int(user_id),
                    ),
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
        server_edition: str = "java",
        bedrock_port: Optional[int] = None,
        display_address: str = "",
        bedrock_display_address: str = "",
        web_url: str = "",
        max_ram_mb: int = 2048,
        max_cpu_cores: int = 2,
        max_disk_gb: float = 10.0,
        max_backups: int = 5,
        suspended: bool = False,
        runtime_config: Optional[Dict[str, Any]] = None,
        plan_id: str = "",
        plan_name: str = "",
        billing_type: str = "recurring",
        billing_cycle: str = "monthly",
        billing_amount: float = 0.0,
        billing_currency: str = "USD",
        next_billing_date: str = "",
        billing_status: str = "active",
    ) -> Dict[str, Any]:
        now = _now_iso()
        cfg_json = json.dumps(runtime_config or {}, ensure_ascii=False)
        norm_edition = (server_edition or "java").strip().lower()
        if norm_edition not in ("java", "bedrock", "geyser"):
            norm_edition = "java"
        norm_bedrock_port = int(bedrock_port) if (norm_edition == "geyser" and bedrock_port) else None
        norm_bedrock_addr = (bedrock_display_address or "").strip() if norm_edition == "geyser" else ""
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO instances(
                        id, name, owner_id, data_dir, backups_dir, mc_port, server_edition, bedrock_port,
                        display_address, bedrock_display_address, web_url,
                        max_ram_mb, max_cpu_cores, max_disk_gb, max_backups, suspended,
                        runtime_config_json, plan_id, plan_name, billing_type, billing_cycle,
                        billing_amount, billing_currency, next_billing_date, billing_status,
                        created_at, updated_at
                    )
                    VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        instance_id,
                        name,
                        int(owner_id),
                        str(data_dir),
                        str(backups_dir),
                        int(mc_port or 25565),
                        norm_edition,
                        norm_bedrock_port,
                        display_address or "",
                        norm_bedrock_addr,
                        web_url or "",
                        int(max_ram_mb),
                        int(max_cpu_cores),
                        float(max_disk_gb),
                        int(max_backups),
                        1 if suspended else 0,
                        cfg_json,
                        (plan_id or "").strip(),
                        (plan_name or "").strip(),
                        (billing_type or "recurring").strip() or "recurring",
                        (billing_cycle or "monthly").strip() or "monthly",
                        float(billing_amount or 0.0),
                        ((billing_currency or "USD").strip().upper() or "USD")[:10],
                        (next_billing_date or "").strip(),
                        (billing_status or "active").strip() or "active",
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
            "server_edition", "bedrock_port",
            "display_address", "bedrock_display_address", "web_url", "max_ram_mb", "max_cpu_cores",
            "max_disk_gb", "max_backups", "suspended", "runtime_config_json",
            "plan_id", "plan_name", "billing_type", "billing_cycle",
            "billing_amount", "billing_currency", "next_billing_date", "billing_status",
        }
        clean_fields = {k: v for k, v in fields.items() if k in allowed}
        if not clean_fields:
            return self.get_instance(instance_id)
        if "server_edition" in clean_fields:
            ed = str(clean_fields["server_edition"] or "java").strip().lower()
            clean_fields["server_edition"] = ed if ed in ("java", "bedrock", "geyser") else "java"
            if clean_fields["server_edition"] != "geyser":
                if "bedrock_port" not in clean_fields:
                    clean_fields["bedrock_port"] = None
                if "bedrock_display_address" not in clean_fields:
                    clean_fields["bedrock_display_address"] = ""
        if "bedrock_port" in clean_fields:
            bp = clean_fields["bedrock_port"]
            clean_fields["bedrock_port"] = int(bp) if bp else None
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
                    d["pre_command"] = str(d.get("pre_command") or "")
                    try:
                        d["pre_command_delay_seconds"] = max(0, min(3600, int(d.get("pre_command_delay_seconds") or 0)))
                    except (TypeError, ValueError):
                        d["pre_command_delay_seconds"] = 0
                    d["post_command"] = str(d.get("post_command") or "")
                    if d.get("system_managed"):
                        d["system_managed"] = True
                    else:
                        d.pop("system_managed", None)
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
                    try:
                        pre_delay = max(0, min(3600, int(t.get("pre_command_delay_seconds") or 0)))
                    except (TypeError, ValueError):
                        pre_delay = 0
                    conn.execute(
                        """
                        INSERT OR REPLACE INTO tasks(
                            id, instance_id, name, action, command, pre_command,
                            pre_command_delay_seconds, post_command, backup_policy_id,
                            system_managed, schedule_type, interval_value, interval_unit,
                            cron_expression, enabled, last_run, created_at
                        ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            str(t.get("id", "")),
                            instance_id,
                            str(t.get("name", "Tarea")),
                            str(t.get("action", "restart")),
                            str(t.get("command", "")),
                            str(t.get("pre_command", "") or ""),
                            pre_delay,
                            str(t.get("post_command", "") or ""),
                            t.get("backup_policy_id") or None,
                            1 if t.get("system_managed") else 0,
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

            def _has_legacy_default_server(data_dir: Path) -> bool:
                if not data_dir.is_dir():
                    return False
                markers = (
                    "dockraft_config.json",
                    "litemc_config.json",
                    "server.properties",
                    "velocity.toml",
                    "tasks.json",
                    "activity_log.json",
                    "webhooks.json",
                    "players_cache.json",
                    "server.jar",
                    "bedrock_server",
                    "bedrock_server.exe",
                )
                return any((data_dir / m).is_file() for m in markers)

            inst = self.get_instance("default")
            has_legacy = _has_legacy_default_server(default_data_dir)
            if not inst and self.get_meta("default_instance_deleted") != "1" and has_legacy:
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

            if self.get_meta("legacy_json_migrated") == "1" or not has_legacy:
                if self.get_meta("legacy_json_migrated") != "1":
                    self.set_meta("legacy_json_migrated", "1")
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

    # --- Plans ---
    def list_plans(self, active_only: bool = False) -> List[Dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                if active_only:
                    rows = conn.execute(
                        "SELECT * FROM plans WHERE is_active = 1 ORDER BY price ASC, created_at ASC"
                    ).fetchall()
                else:
                    rows = conn.execute(
                        "SELECT * FROM plans ORDER BY is_active DESC, price ASC, created_at ASC"
                    ).fetchall()
                return [dict(r) for r in rows]
            finally:
                conn.close()

    def get_plan(self, plan_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM plans WHERE id = ?", (plan_id,)).fetchone()
                return self._row_to_dict(row)
            finally:
                conn.close()

    def create_plan(
        self,
        plan_id: str,
        name: str,
        *,
        description: str = "",
        server_edition: str = "java",
        max_ram_mb: int = 2048,
        max_cpu_cores: int = 2,
        max_disk_gb: float = 10.0,
        max_backups: int = 5,
        billing_type: str = "recurring",
        billing_cycle: str = "monthly",
        price: float = 0.0,
        currency: str = "USD",
        is_active: bool = True,
    ) -> Dict[str, Any]:
        now = _now_iso()
        norm_edition = (server_edition or "java").strip().lower()
        if norm_edition not in ("java", "bedrock", "geyser"):
            norm_edition = "java"
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO plans(
                        id, name, description, server_edition, max_ram_mb, max_cpu_cores, max_disk_gb, max_backups,
                        billing_type, billing_cycle, price, currency, is_active, created_at, updated_at
                    )
                    VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        plan_id,
                        name.strip(),
                        (description or "").strip(),
                        norm_edition,
                        int(max_ram_mb),
                        int(max_cpu_cores),
                        float(max_disk_gb),
                        int(max_backups),
                        (billing_type or "recurring").strip() or "recurring",
                        (billing_cycle or "monthly").strip() or "monthly",
                        float(price or 0.0),
                        ((currency or "USD").strip().upper() or "USD")[:10],
                        1 if is_active else 0,
                        now,
                        now,
                    ),
                )
                conn.commit()
                return self.get_plan(plan_id)  # type: ignore
            finally:
                conn.close()

    def update_plan(self, plan_id: str, **fields: Any) -> Optional[Dict[str, Any]]:
        allowed = {
            "name", "description", "server_edition", "max_ram_mb", "max_cpu_cores", "max_disk_gb",
            "max_backups", "billing_type", "billing_cycle", "price", "currency", "is_active",
        }
        clean_fields = {k: v for k, v in fields.items() if k in allowed}
        if not clean_fields:
            return self.get_plan(plan_id)
        if "server_edition" in clean_fields and clean_fields["server_edition"] is not None:
            ed = str(clean_fields["server_edition"]).strip().lower()
            clean_fields["server_edition"] = ed if ed in ("java", "bedrock", "geyser") else "java"
        if "is_active" in clean_fields:
            clean_fields["is_active"] = 1 if clean_fields["is_active"] else 0
        if "currency" in clean_fields and clean_fields["currency"] is not None:
            clean_fields["currency"] = (str(clean_fields["currency"]).strip().upper() or "USD")[:10]
        clean_fields["updated_at"] = _now_iso()
        set_clause = ", ".join(f"{k} = ?" for k in clean_fields.keys())
        values = list(clean_fields.values()) + [plan_id]
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(f"UPDATE plans SET {set_clause} WHERE id = ?", values)
                conn.commit()
                if cur.rowcount == 0:
                    return None
                return self.get_plan(plan_id)
            finally:
                conn.close()

    def delete_plan(self, plan_id: str) -> bool:
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute("DELETE FROM plans WHERE id = ?", (plan_id,))
                conn.commit()
                return cur.rowcount > 0
            finally:
                conn.close()

    # --- Global SMTP Configuration ---
    def get_smtp_config(self) -> Dict[str, Any]:
        raw = self.get_meta("smtp_config", "")
        defaults: Dict[str, Any] = {
            "enabled": False,
            "host": "",
            "port": 587,
            "username": "",
            "password": "",
            "from_addr": "",
            "from_name": "Dockraft",
            "use_tls": True,
            "panel_url": "",
            "support_contact": "",
        }
        if not raw:
            return defaults
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                defaults.update(parsed)
        except Exception:
            pass
        defaults["password"] = _decrypt_secret(str(defaults.get("password") or ""))
        return defaults

    def save_smtp_config(self, cfg: Dict[str, Any]) -> Dict[str, Any]:
        current = self.get_smtp_config()
        plain_pwd = str(cfg.get("password", current.get("password", "")) or "")
        merged = {
            "enabled": bool(cfg.get("enabled", current.get("enabled", False))),
            "host": str(cfg.get("host", current.get("host", "")) or "").strip(),
            "port": int(cfg.get("port", current.get("port", 587)) or 587),
            "username": str(cfg.get("username", current.get("username", "")) or "").strip(),
            "password": plain_pwd,
            "from_addr": str(cfg.get("from_addr", current.get("from_addr", "")) or "").strip(),
            "from_name": str(cfg.get("from_name", current.get("from_name", "Dockraft")) or "Dockraft").strip() or "Dockraft",
            "use_tls": bool(cfg.get("use_tls", current.get("use_tls", True))),
            "panel_url": str(cfg.get("panel_url", current.get("panel_url", "")) or "").strip(),
            "support_contact": str(cfg.get("support_contact", current.get("support_contact", "")) or "").strip(),
        }
        stored = dict(merged)
        stored["password"] = _encrypt_secret(plain_pwd)
        self.set_meta("smtp_config", json.dumps(stored, ensure_ascii=False))
        return merged

    # --- Global Admin Telegram Configuration ---
    def get_telegram_config(self) -> Dict[str, Any]:
        raw = self.get_meta("admin_telegram_config", "")
        defaults: Dict[str, Any] = {
            "enabled": False,
            "bot_token": "",
            "chat_id": "",
            "notify_crashes": True,
            "notify_failures": True,
            "notify_renewals": True,
            "notify_expirations": True,
        }
        if not raw:
            return defaults
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                defaults.update(parsed)
        except Exception:
            pass
        defaults["bot_token"] = _decrypt_secret(str(defaults.get("bot_token") or ""))
        return defaults

    def save_telegram_config(self, cfg: Dict[str, Any]) -> Dict[str, Any]:
        current = self.get_telegram_config()
        plain_tok = str(cfg.get("bot_token", current.get("bot_token", "")) or "").strip()
        merged = {
            "enabled": bool(cfg.get("enabled", current.get("enabled", False))),
            "bot_token": plain_tok,
            "chat_id": str(cfg.get("chat_id", current.get("chat_id", "")) or "").strip(),
            "notify_crashes": bool(cfg.get("notify_crashes", current.get("notify_crashes", True))),
            "notify_failures": bool(cfg.get("notify_failures", current.get("notify_failures", True))),
            "notify_renewals": bool(cfg.get("notify_renewals", current.get("notify_renewals", True))),
            "notify_expirations": bool(cfg.get("notify_expirations", current.get("notify_expirations", True))),
        }
        stored = dict(merged)
        stored["bot_token"] = _encrypt_secret(plain_tok)
        self.set_meta("admin_telegram_config", json.dumps(stored, ensure_ascii=False))
        return merged

    # --- Billing Automation & Lifecycle State ---
    def get_billing_automation_config(self) -> Dict[str, Any]:
        raw = self.get_meta("billing_automation_config", "")
        defaults: Dict[str, Any] = {
            "enabled": True,
            "remind_days_before": 3,
            "suspend_after_days": 1,
            "grace_days_before_delete": 7,
            "auto_suspend": True,
            "auto_delete": True,
        }
        if not raw:
            return defaults
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                defaults.update(parsed)
        except Exception:
            pass
        return defaults

    def save_billing_automation_config(self, cfg: Dict[str, Any]) -> Dict[str, Any]:
        current = self.get_billing_automation_config()
        merged = {
            "enabled": bool(cfg.get("enabled", current.get("enabled", True))),
            "remind_days_before": max(1, min(30, int(cfg.get("remind_days_before", current.get("remind_days_before", 3))))),
            "suspend_after_days": max(1, min(14, int(cfg.get("suspend_after_days", current.get("suspend_after_days", 1))))),
            "grace_days_before_delete": max(1, min(60, int(cfg.get("grace_days_before_delete", current.get("grace_days_before_delete", 7))))),
            "auto_suspend": bool(cfg.get("auto_suspend", current.get("auto_suspend", True))),
            "auto_delete": bool(cfg.get("auto_delete", current.get("auto_delete", True))),
        }
        self.set_meta("billing_automation_config", json.dumps(merged, ensure_ascii=False))
        return merged

    def get_billing_lifecycle_state(self) -> Dict[str, Any]:
        raw = self.get_meta("billing_lifecycle_state", "")
        if not raw:
            return {}
        try:
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else {}
        except Exception:
            return {}

    def save_billing_lifecycle_state(self, state: Dict[str, Any]) -> None:
        self.set_meta("billing_lifecycle_state", json.dumps(state, ensure_ascii=False))

    # --- Billing Payments History ---
    def record_billing_payment(
        self,
        *,
        instance_id: str,
        instance_name: str = "",
        owner_username: str = "",
        plan_name: str = "",
        billing_cycle: str = "monthly",
        amount: float = 0.0,
        currency: str = "USD",
        previous_due_date: str = "",
        new_due_date: str = "",
        recorded_by: str = "admin",
    ) -> int:
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    """
                    INSERT INTO billing_payments (
                        instance_id, instance_name, owner_username, plan_name,
                        billing_cycle, amount, currency, previous_due_date,
                        new_due_date, recorded_by, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(instance_id),
                        str(instance_name or ""),
                        str(owner_username or ""),
                        str(plan_name or ""),
                        str(billing_cycle or "monthly"),
                        float(amount or 0.0),
                        str(currency or "USD"),
                        str(previous_due_date or ""),
                        str(new_due_date or ""),
                        str(recorded_by or "admin"),
                        _now_iso(),
                    ),
                )
                conn.commit()
                return int(cur.lastrowid or 0)
            finally:
                conn.close()

    def list_billing_payments(self, limit: int = 50) -> List[Dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT * FROM billing_payments ORDER BY id DESC LIMIT ?",
                    (max(1, min(200, int(limit))),),
                ).fetchall()
                return [dict(r) for r in rows]
            finally:
                conn.close()

    # --- Notification Delivery Logs ---
    def record_notification_log(
        self,
        channel: str,
        recipient: str = "",
        subject: str = "",
        status: str = "ok",
        detail: str = "",
    ) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO notification_logs (channel, recipient, subject, status, detail, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(channel or ""),
                        str(recipient or "")[:200],
                        str(subject or "")[:240],
                        str(status or "ok")[:32],
                        str(detail or "")[:400],
                        _now_iso(),
                    ),
                )
                conn.execute(
                    """
                    DELETE FROM notification_logs
                    WHERE id NOT IN (
                        SELECT id FROM notification_logs ORDER BY id DESC LIMIT 150
                    )
                    """
                )
                conn.commit()
            finally:
                conn.close()

    def list_notification_logs(self, limit: int = 50) -> List[Dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT * FROM notification_logs ORDER BY id DESC LIMIT ?",
                    (max(1, min(150, int(limit))),),
                ).fetchall()
                return [dict(r) for r in rows]
            finally:
                conn.close()

    def create_backup_file(self, dest_path: Path) -> Path:
        """Creates a consistent WAL-safe SQLite backup at dest_path."""
        dest = Path(dest_path).resolve()
        dest.parent.mkdir(parents=True, exist_ok=True)
        with self._lock:
            src_conn = self._connect()
            dst_conn = sqlite3.connect(str(dest), timeout=10.0)
            try:
                src_conn.backup(dst_conn)
                dst_conn.commit()
            finally:
                dst_conn.close()
                src_conn.close()
        return dest

    # --- Persistent Per-Instance Panel Alerts ---
    def create_instance_alert(
        self,
        instance_id: str,
        alert_type: str,
        severity: str,
        title: str,
        message: str,
    ) -> int:
        iid = str(instance_id or "default")
        atype = str(alert_type or "info")
        sev = str(severity or "warning")
        ttl = str(title or "")
        msg = str(message or "")
        now = _now_iso()
        with self._lock:
            conn = self._connect()
            try:
                existing = conn.execute(
                    "SELECT id FROM instance_alerts WHERE instance_id = ? AND alert_type = ? AND dismissed = 0 ORDER BY id DESC LIMIT 1",
                    (iid, atype),
                ).fetchone()
                if existing:
                    alert_id = int(existing["id"])
                    conn.execute(
                        "UPDATE instance_alerts SET severity = ?, title = ?, message = ?, created_at = ? WHERE id = ?",
                        (sev, ttl, msg, now, alert_id),
                    )
                    conn.commit()
                    return alert_id
                cur = conn.execute(
                    """
                    INSERT INTO instance_alerts (instance_id, alert_type, severity, title, message, dismissed, created_at, dismissed_at)
                    VALUES (?, ?, ?, ?, ?, 0, ?, '')
                    """,
                    (iid, atype, sev, ttl, msg, now),
                )
                conn.commit()
                return int(cur.lastrowid or 0)
            finally:
                conn.close()

    def list_active_instance_alerts(self, instance_id: str) -> List[Dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT * FROM instance_alerts WHERE instance_id = ? AND dismissed = 0 ORDER BY id DESC",
                    (str(instance_id or "default"),),
                ).fetchall()
                return [dict(r) for r in rows]
            finally:
                conn.close()

    def dismiss_instance_alert(self, instance_id: str, alert_id: int) -> bool:
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    "UPDATE instance_alerts SET dismissed = 1, dismissed_at = ? WHERE id = ? AND instance_id = ? AND dismissed = 0",
                    (_now_iso(), int(alert_id), str(instance_id or "default")),
                )
                conn.commit()
                return int(cur.rowcount or 0) > 0
            finally:
                conn.close()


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
