import os
import sys
import re
import json
import secrets
import logging
from pathlib import Path
from typing import Dict, Any, Optional

from app.core.instance_context import current_instance_id
from app.core.database import db

logger = logging.getLogger("dockraft")

if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
    BASE_DIR = Path(sys._MEIPASS).resolve()
else:
    BASE_DIR = Path(__file__).resolve().parent.parent


def _resolve_instance_dir() -> Path:
    """Resolves the active server instance directory (data, backups, state, .env)."""
    env_inst = os.getenv("DOCKRAFT_INSTANCE_DIR", "").strip()
    if env_inst:
        return Path(env_inst).expanduser().resolve()
    appimage_path = os.getenv("APPIMAGE", "").strip()
    if appimage_path:
        app_dir = Path(appimage_path).expanduser().resolve().parent
        if (app_dir / ".portable").exists() or (app_dir / ".env").exists():
            return app_dir
        return (Path.home() / "Dockraft" / "instancias" / "default").resolve()
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        if (exe_dir / ".portable").exists() or (exe_dir / ".env").exists():
            return exe_dir
        return (Path.home() / "Dockraft" / "instancias" / "default").resolve()
    return BASE_DIR


def _load_env_file(env_path: Path) -> None:
    """Loads KEY=VALUE pairs from an instance .env file without overriding process env vars."""
    if not env_path.is_file():
        return
    try:
        for raw_line in env_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip()
            if len(val) >= 2 and ((val[0] == '"' and val[-1] == '"') or (val[0] == "'" and val[-1] == "'")):
                val = val[1:-1]
            if key:
                os.environ.setdefault(key, val)
    except Exception as e:
        logger.warning("[Dockraft] Could not read .env file %s: %s", env_path, e)


INSTANCE_DIR = _resolve_instance_dir()
_load_env_file(INSTANCE_DIR / ".env")
DEFAULT_DATA_DIR = INSTANCE_DIR / "data"
if INSTANCE_DIR.parent.name.lower() == "instancias":
    DEFAULT_BACKUPS_DIR = INSTANCE_DIR.parent.parent / "backups" / f"backup-{INSTANCE_DIR.name}"
else:
    DEFAULT_BACKUPS_DIR = INSTANCE_DIR / "backups"

def _read_version_from_changelog() -> str:
    """Reads the latest version from CHANGELOG.md by finding the first ## [X.Y.Z] header."""
    env_ver = os.getenv("DOCKRAFT_VERSION") or os.getenv("APP_VERSION")
    if env_ver:
        return env_ver.strip().lstrip("v")

    candidate_paths = [
        BASE_DIR / "CHANGELOG.md",
        Path("/app/CHANGELOG.md"),
        Path.cwd() / "CHANGELOG.md",
        Path(__file__).resolve().parent.parent / "CHANGELOG.md",
    ]

    for changelog in candidate_paths:
        try:
            if changelog.is_file():
                with open(changelog, "r", encoding="utf-8") as f:
                    for line in f:
                        m = re.match(r'^##\s+\[(\d+\.\d+\.\d+(?:-[A-Za-z0-9\.\-]+)?)\]', line.strip())
                        if m:
                            return m.group(1)
        except Exception:
            pass

    return "1.6.0"

APP_VERSION = _read_version_from_changelog()

def build_default_runtime_config(session_timeout_minutes: int = 60) -> Dict[str, Any]:
    return {
        "server_name": os.getenv("SERVER_NAME", "Mi Servidor Dockraft"),
        "server_type": "paper",  # paper, purpur, vanilla, fabric, bedrock, custom
        "server_version": "1.21.4",
        "server_file": "server.jar",
        "java_path": "java",
        "min_ram": "1G",
        "max_ram": "2G",
        "aikar_flags": True,
        "custom_jvm_flags": "",
        "eula_accepted": True,
        "auto_restart": False,
        "disk_limit_gb": 10.0,
        "cpu_cores": 2,
        "auto_backup": False,
        "backup_interval_hours": 24,
        "backup_max_count": 5,
        "backup_scope": "full",
        "backup_targets": [],
        "backup_compression": True,
        "backup_stop_server": False,
        "backup_pre_command": "save-all",
        "autostart_server": False,
        "crash_detection": True,
        "crash_max_retries": 3,
        "crash_window_seconds": 900,
        "crash_restart_delay_seconds": 5,
        "session_timeout_minutes": session_timeout_minutes,
    }


def parse_port_spec(spec: str, step: int = 1, max_ports: int = 256) -> list[int]:
    """Parses a port range/list spec like '25565-25569' or '25565-25569,25580'.

    When step=2 (Bedrock IPv4+IPv6 pairs), ranges advance by 2 so '19132-19141'
    yields [19132, 19134, 19136, 19138, 19140].
    """
    ports: set[int] = set()
    step = max(1, int(step))
    for raw_token in (spec or "").split(","):
        token = raw_token.strip()
        if not token:
            continue
        # Strip optional '/tcp' or '/udp' suffix if pasted from compose
        if "/" in token:
            token = token.split("/", 1)[0].strip()
        if "-" in token:
            parts = token.split("-", 1)
            try:
                start = int(parts[0].strip())
                end = int(parts[1].strip())
            except ValueError:
                continue
            if start > end:
                start, end = end, start
            start = max(1024, start)
            end = min(65535, end)
            for p in range(start, end + 1, step):
                if step == 2 and p + 1 > 65535:
                    break
                ports.add(p)
                if len(ports) >= max_ports:
                    return sorted(ports)
        else:
            try:
                p = int(token)
            except ValueError:
                continue
            if 1024 <= p <= 65535:
                ports.add(p)
                if len(ports) >= max_ports:
                    return sorted(ports)
    return sorted(ports)


class Settings:
    def __init__(self):
        inst_dir = _resolve_instance_dir()
        def_data_dir = inst_dir / "data"
        if inst_dir.parent.name.lower() == "instancias":
            def_backups_dir = inst_dir.parent.parent / "backups" / f"backup-{inst_dir.name}"
        else:
            def_backups_dir = inst_dir / "backups"
        self.instance_dir: Path = inst_dir
        self.multi_instance: bool = True
        self.multi_user: bool = os.getenv("MULTI_USER", "false").lower() in ("true", "1", "yes")
        self.host: str = os.getenv("HOST", "0.0.0.0")
        self.port: int = int(os.getenv("PORT", "8000"))
        # Optional global resource budget dedicated exclusively to Dockraft (0 = auto-detect host)
        try:
            self.panel_max_ram_gb: float = max(0.0, float(os.getenv("DOCKRAFT_MAX_RAM_GB", "0") or 0))
        except ValueError:
            self.panel_max_ram_gb = 0.0
        try:
            self.panel_max_cpu_cores: int = max(0, int(os.getenv("DOCKRAFT_MAX_CPU_CORES", "0") or 0))
        except ValueError:
            self.panel_max_cpu_cores = 0
        try:
            self.panel_max_disk_gb: float = max(0.0, float(os.getenv("DOCKRAFT_MAX_DISK_GB", "0") or 0))
        except ValueError:
            self.panel_max_disk_gb = 0.0
        # Exposed Minecraft port pools from .env / docker-compose.yml
        self.mc_java_ports_spec: str = os.getenv("MC_JAVA_PORTS", "25565-25569").strip() or "25565-25569"
        self.mc_bedrock_ports_spec: str = os.getenv("MC_BEDROCK_PORTS", "19132-19141").strip() or "19132-19141"
        self._default_data_dir: Path = Path(os.getenv("DATA_DIR", str(def_data_dir))).resolve()
        self._default_backups_dir: Path = Path(os.getenv("BACKUPS_DIR", str(def_backups_dir))).resolve()
        env_instances_dir = os.getenv("INSTANCES_DIR", "").strip()
        if env_instances_dir:
            self.instances_dir: Path = Path(env_instances_dir).expanduser().resolve()
        else:
            self.instances_dir = (self._default_data_dir / "instances").resolve()

        self.admin_user: str = os.getenv("ADMIN_USER", os.getenv("ADMIN_USERNAME", "admin"))
        self.admin_password: str = os.getenv("ADMIN_PASSWORD", "").strip()
        if not self.admin_password and "pytest" not in sys.modules:
            self.admin_password = secrets.token_urlsafe(18)
            logger.warning(
                "[Dockraft] ADMIN_PASSWORD is not set! Generated an ephemeral password for user '%s': %s "
                "(set ADMIN_PASSWORD in your environment to configure a fixed password)",
                self.admin_user,
                self.admin_password,
            )

        # Ensure directories exist (all internal folders live inside DATA_DIR / BACKUPS_DIR)
        self._default_data_dir.mkdir(parents=True, exist_ok=True)
        self._default_backups_dir.mkdir(parents=True, exist_ok=True)
        self.instances_dir.mkdir(parents=True, exist_ok=True)
        default_state_dir = self._default_data_dir / ".dockraft_state"
        self.panel_state_dir: Path = Path(os.getenv("DOCKRAFT_STATE_DIR", str(default_state_dir))).resolve()
        self.panel_state_dir.mkdir(parents=True, exist_ok=True)
        if os.name != "nt":
            try:
                os.chmod(self.panel_state_dir, 0o700)
            except OSError:
                pass
        if "pytest" not in sys.modules and not os.getenv("DOCKRAFT_DB_PATH", "").strip():
            target_db = (self.panel_state_dir / "dockraft.db").resolve()
            if db.db_path != target_db:
                db.rebind(target_db)

        self._custom_config_file: Optional[Path] = None
        self._legacy_config_file: Path = self._default_data_dir / "litemc_config.json"
        self._secret_key_file: Path = self.panel_state_dir / ".secret_key"
        self._legacy_secret_key_file: Path = self._default_data_dir / ".secret_key"

        _provided_key = os.getenv("SECRET_KEY", "").strip()
        if _provided_key:
            self.secret_key: str = _provided_key
        else:
            self.secret_key = self._load_or_create_secret_key()

        self.login_max_attempts: int = int(os.getenv("LOGIN_MAX_ATTEMPTS", "5"))
        self.login_cooldown_seconds: int = int(os.getenv("LOGIN_COOLDOWN_SECONDS", "600"))
        try:
            _raw_sto = int(os.getenv("SESSION_TIMEOUT_MINUTES", "60"))
            self.session_timeout_minutes: int = _raw_sto if _raw_sto >= 0 else 60
        except (ValueError, TypeError):
            self.session_timeout_minutes: int = 60
        # Fix #1: Set to true when the panel is behind an HTTPS reverse proxy
        # so session cookies are marked Secure and never sent over plain HTTP.
        self.https_enabled: bool = os.getenv("HTTPS_ENABLED", "false").lower() in ("true", "1", "yes")
        self.trust_proxy_headers: bool = os.getenv("TRUST_PROXY_HEADERS", "false").lower() in ("true", "1", "yes")
        _raw_proxies = os.getenv("TRUSTED_PROXIES", "127.0.0.1,::1")
        self.trusted_proxies: list[str] = [p.strip() for p in _raw_proxies.split(",") if p.strip()]
        self._revoked_tokens_file: Path = self.panel_state_dir / ".revoked_tokens.json"
        
        # Default runtime config
        self._default_runtime_config: Dict[str, Any] = build_default_runtime_config(self.session_timeout_minutes)
        self._orig_default_data_dir: Path = self._default_data_dir
        self._orig_default_backups_dir: Path = self._default_backups_dir
        self._orig_default_runtime_config: Dict[str, Any] = self._default_runtime_config
        db.bootstrap_and_migrate(self)
        self.load_runtime_config()

    def has_panel_resource_budget(self) -> bool:
        return bool(self.panel_max_ram_gb > 0 or self.panel_max_cpu_cores > 0 or self.panel_max_disk_gb > 0)

    def get_panel_ram_limit_mb(self, host_ram_total_mb: float) -> float:
        if self.panel_max_ram_gb > 0:
            budget_mb = round(self.panel_max_ram_gb * 1024.0, 1)
            return round(min(host_ram_total_mb, budget_mb), 1) if host_ram_total_mb > 0 else budget_mb
        return round(float(host_ram_total_mb or 0.0), 1)

    def get_panel_cpu_limit_cores(self, host_cpu_cores: int) -> int:
        host_c = max(1, int(host_cpu_cores or 1))
        if self.panel_max_cpu_cores > 0:
            return max(1, min(host_c, int(self.panel_max_cpu_cores)))
        return host_c

    def get_panel_disk_limit_gb(self, host_disk_total_gb: float) -> float:
        if self.panel_max_disk_gb > 0:
            budget_gb = round(float(self.panel_max_disk_gb), 1)
            return round(min(host_disk_total_gb, budget_gb), 1) if host_disk_total_gb > 0 else budget_gb
        return round(float(host_disk_total_gb or 0.0), 1)

    @property
    def data_dir(self) -> Path:
        inst_id = current_instance_id.get()
        if inst_id == "default":
            return self._default_data_dir
        from app.core.instance_registry import instance_registry
        return instance_registry.get(inst_id).data_dir

    @data_dir.setter
    def data_dir(self, value: Path) -> None:
        inst_id = current_instance_id.get()
        if inst_id == "default":
            self._orig_default_data_dir = self._default_data_dir
            self._default_data_dir = Path(value)
        else:
            from app.core.instance_registry import instance_registry
            instance_registry.get(inst_id).data_dir = Path(value)

    @data_dir.deleter
    def data_dir(self) -> None:
        if current_instance_id.get() == "default":
            self._default_data_dir = self._orig_default_data_dir

    @property
    def backups_dir(self) -> Path:
        inst_id = current_instance_id.get()
        if inst_id == "default":
            return self._default_backups_dir
        from app.core.instance_registry import instance_registry
        return instance_registry.get(inst_id).backups_dir

    @backups_dir.setter
    def backups_dir(self, value: Path) -> None:
        inst_id = current_instance_id.get()
        if inst_id == "default":
            self._orig_default_backups_dir = self._default_backups_dir
            self._default_backups_dir = Path(value)
        else:
            from app.core.instance_registry import instance_registry
            instance_registry.get(inst_id).backups_dir = Path(value)

    @backups_dir.deleter
    def backups_dir(self) -> None:
        if current_instance_id.get() == "default":
            self._default_backups_dir = self._orig_default_backups_dir

    @property
    def config_file(self) -> Path:
        if self._custom_config_file is not None and current_instance_id.get() == "default":
            return self._custom_config_file
        return self.data_dir / "dockraft_config.json"

    @config_file.setter
    def config_file(self, value: Path) -> None:
        self._custom_config_file = Path(value)

    @config_file.deleter
    def config_file(self) -> None:
        self._custom_config_file = None

    @property
    def runtime_config(self) -> Dict[str, Any]:
        inst_id = current_instance_id.get()
        if inst_id == "default":
            return self._default_runtime_config
        from app.core.instance_registry import instance_registry
        return instance_registry.get(inst_id).runtime_config

    @runtime_config.setter
    def runtime_config(self, value: Dict[str, Any]) -> None:
        inst_id = current_instance_id.get()
        if inst_id == "default":
            self._orig_default_runtime_config = self._default_runtime_config
            self._default_runtime_config = value
        else:
            from app.core.instance_registry import instance_registry
            instance_registry.get(inst_id).runtime_config = value

    @runtime_config.deleter
    def runtime_config(self) -> None:
        if current_instance_id.get() == "default":
            self._default_runtime_config = self._orig_default_runtime_config

    def _load_or_create_secret_key(self) -> str:
        """Loads a persisted auto-generated SECRET_KEY from panel_state_dir/.secret_key, or creates one."""
        try:
            if self._secret_key_file.is_file():
                if os.name != "nt":
                    try:
                        os.chmod(self._secret_key_file, 0o600)
                    except OSError:
                        pass
                persisted = self._secret_key_file.read_text(encoding="utf-8").strip()
                if len(persisted) >= 32:
                    return persisted
        except Exception:
            pass

        # Migrate legacy secret key out of data_dir if present
        legacy_file = getattr(self, "_legacy_secret_key_file", None)
        if legacy_file and legacy_file.is_file():
            try:
                persisted = legacy_file.read_text(encoding="utf-8").strip()
                if len(persisted) >= 32:
                    if "pytest" not in sys.modules:
                        from app.core.fs_utils import atomic_write_text
                        atomic_write_text(self._secret_key_file, persisted, mode=0o600)
                        try:
                            legacy_file.unlink()
                        except OSError:
                            pass
                    return persisted
            except Exception:
                pass

        generated = secrets.token_hex(32)
        if "pytest" not in sys.modules:
            try:
                from app.core.fs_utils import atomic_write_text
                atomic_write_text(self._secret_key_file, generated, mode=0o600)
            except Exception:
                pass
        return generated

    def load_runtime_config(self) -> None:
        inst_id = current_instance_id.get()
        db_cfg = db.get_instance_runtime_config(inst_id)
        if db_cfg:
            self.runtime_config.update(db_cfg)
        target = self.config_file if self.config_file.exists() else (self._legacy_config_file if self._legacy_config_file.exists() else None)
        if target and target.exists() and (not db_cfg or "pytest" in sys.modules):
            try:
                with open(target, "r", encoding="utf-8") as f:
                    saved = json.load(f)
                    if isinstance(saved, dict):
                        self.runtime_config.update(saved)
            except Exception as e:
                logger.error("[Dockraft] Error loading config: %s", e)

        env_raw = os.getenv("SESSION_TIMEOUT_MINUTES", "").strip()
        if env_raw:
            try:
                env_val = int(env_raw)
                if env_val >= 0:
                    self.session_timeout_minutes = env_val
                    last_env = self.runtime_config.get("_last_env_session_timeout_minutes")
                    saved_val = self.runtime_config.get("session_timeout_minutes", 60)
                    # Honor env/docker-compose changes whenever SESSION_TIMEOUT_MINUTES changes
                    # (or when migrating a legacy default=60 dockraft_config.json to a custom env value).
                    if (last_env is None and saved_val == 60 and env_val != 60) or (
                        last_env is not None and int(last_env) != env_val
                    ):
                        self.runtime_config["session_timeout_minutes"] = env_val
                    self.runtime_config["_last_env_session_timeout_minutes"] = env_val
            except (ValueError, TypeError):
                pass

    def save_runtime_config(self, new_config: Dict[str, Any]) -> None:
        inst_id = current_instance_id.get()
        self.runtime_config.update(new_config)
        db.save_instance_runtime_config(inst_id, self.runtime_config)
        if "pytest" in sys.modules:
            from app.core.fs_utils import atomic_write_json
            atomic_write_json(self.config_file, self.runtime_config, indent=2)

    def get_instance_label(self) -> str:
        """Returns the display identifier for the active server instance."""
        inst_id = current_instance_id.get()
        if inst_id != "default":
            inst = db.get_instance(inst_id)
            if inst and inst.get("name"):
                return str(inst["name"])
        cfg_name = str(self.runtime_config.get("server_name") or "").strip()
        if cfg_name and cfg_name != "Mi Servidor Dockraft":
            return cfg_name
        inst_dir = getattr(self, "instance_dir", None)
        if inst_dir and inst_dir.parent.name.lower() == "instancias" and inst_dir.name:
            return inst_dir.name
        return cfg_name or "Mi Servidor Dockraft"

    def get_java_port_pool(self) -> list[int]:
        """Returns the configured Java TCP port pool from MC_JAVA_PORTS."""
        ports = parse_port_spec(self.mc_java_ports_spec, step=1)
        return ports or [25565, 25566, 25567, 25568, 25569]

    def get_bedrock_port_pool(self) -> list[int]:
        """Returns the configured Bedrock UDP IPv4 port pool (pairs with port+1 for IPv6)."""
        ports = parse_port_spec(self.mc_bedrock_ports_spec, step=2)
        return ports or [19132, 19134, 19136, 19138, 19140]

    def get_configured_mc_port(self) -> Optional[int]:
        """Returns the live MC_PORT configured for this instance (.env, DB, or env var), if set."""
        inst_id = current_instance_id.get()
        if inst_id != "default":
            inst = db.get_instance(inst_id)
            if inst and inst.get("mc_port"):
                return int(inst["mc_port"])
        from app.core.server_properties import read_instance_mc_port
        return read_instance_mc_port(self.instance_dir)

settings = Settings()
