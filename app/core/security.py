import os
import sys
import json
import hmac
import hashlib
import ipaddress
import secrets
import time
from typing import Optional, Dict, Any, Tuple, Set, List
from fastapi import Depends, HTTPException, Security, Request, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from app.config import settings
from app.core.database import db, verify_password
from app.core.instance_context import set_current_user_ctx

# --- Token Revocation Store ---
# Persisted set of revoked token strings (bounded to prevent DoS memory exhaustion).
_MAX_REVOKED_TOKENS = 10000
_CLOCK_SKEW_SECONDS = 60


def _load_revoked_tokens() -> Set[str]:
    try:
        tokens = db.load_revoked_tokens()
    except Exception:
        tokens = set()
    revoked_file = getattr(settings, "_revoked_tokens_file", None)
    if revoked_file and revoked_file.is_file():
        try:
            data = json.loads(revoked_file.read_text(encoding="utf-8"))
            if isinstance(data, list):
                tokens.update(str(tok) for tok in data if isinstance(tok, str) and ":" in tok)
        except Exception:
            pass
    return tokens


def _save_revoked_tokens() -> None:
    try:
        db.prune_revoked_tokens(_MAX_REVOKED_TOKENS)
    except Exception:
        pass
    if "pytest" in sys.modules:
        revoked_file = getattr(settings, "_revoked_tokens_file", None)
        if revoked_file:
            try:
                from app.core.fs_utils import atomic_write_text
                atomic_write_text(revoked_file, json.dumps(sorted(_revoked_tokens)), mode=0o600)
            except Exception:
                pass


_revoked_tokens: Set[str] = _load_revoked_tokens()
_superseded_tokens: Dict[str, str] = {}

security_bearer = HTTPBearer(auto_error=False)

class LoginRateLimiter:
    """
    In-memory rate limiter for login attempts per client IP.
    Enforces maximum consecutive failed attempts and cooldown period.
    """
    def __init__(self, max_attempts: int = 5, cooldown_seconds: int = 600):
        self.max_attempts = max_attempts
        self.cooldown_seconds = cooldown_seconds
        self.records: Dict[str, Dict[str, Any]] = {}
        self._cleanup_counter: int = 0

    def is_locked(self, ip: str) -> Tuple[bool, int]:
        now = time.time()
        # Periodic cleanup every 50 calls to avoid memory leak
        self._cleanup_counter += 1
        if self._cleanup_counter >= 50:
            self.cleanup_expired()
            self._cleanup_counter = 0

        record = self.records.get(ip)
        if not record:
            return False, 0
        
        lockout_until = record.get("lockout_until", 0)
        if now < lockout_until:
            remaining = int(lockout_until - now)
            return True, max(1, remaining)
        
        # If lockout period has expired, reset failures
        if lockout_until > 0 and now >= lockout_until:
            del self.records[ip]
            return False, 0

        # If attempts never triggered lockout but have gone stale (> cooldown_seconds), prune
        stale_threshold = max(self.cooldown_seconds, 900)
        if lockout_until == 0 and (now - record.get("last_attempt", 0)) > stale_threshold:
            del self.records[ip]
            return False, 0
        
        return False, 0

    def cleanup_expired(self) -> None:
        """Removes all records whose lockout has expired or whose attempts have gone stale, preventing memory leak."""
        now = time.time()
        stale_threshold = max(self.cooldown_seconds, 900)
        expired = [
            ip for ip, rec in self.records.items()
            if (rec.get("lockout_until", 0) > 0 and now >= rec["lockout_until"])
            or (rec.get("lockout_until", 0) == 0 and (now - rec.get("last_attempt", 0)) > stale_threshold)
        ]
        for ip in expired:
            del self.records[ip]

        # Safety cap: If records still exceed 2000 (e.g. massive distributed bot flood), drop oldest entries
        if len(self.records) > 2000:
            sorted_ips = sorted(self.records.items(), key=lambda item: item[1].get("last_attempt", 0))
            to_remove = len(self.records) - 1500
            for ip, _ in sorted_ips[:to_remove]:
                del self.records[ip]

    def record_failure(self, ip: str) -> Tuple[int, int]:
        now = time.time()
        # Periodic cleanup check
        self._cleanup_counter += 1
        if self._cleanup_counter >= 50:
            self.cleanup_expired()
            self._cleanup_counter = 0

        stale_threshold = max(self.cooldown_seconds, 900)
        record = self.records.setdefault(ip, {
            "attempts": 0,
            "lockout_until": 0,
            "last_attempt": now
        })

        # If previous lockout expired, reset
        if record["lockout_until"] > 0 and now >= record["lockout_until"]:
            record["attempts"] = 0
            record["lockout_until"] = 0
        elif record["lockout_until"] == 0 and (now - record.get("last_attempt", 0)) > stale_threshold:
            record["attempts"] = 0

        record["attempts"] += 1
        record["last_attempt"] = now

        if record["attempts"] >= self.max_attempts:
            record["lockout_until"] = now + self.cooldown_seconds
            return 0, self.cooldown_seconds

        remaining_attempts = max(0, self.max_attempts - record["attempts"])
        return remaining_attempts, 0

    def record_success(self, ip: str) -> None:
        if ip in self.records:
            del self.records[ip]

login_limiter = LoginRateLimiter(
    max_attempts=getattr(settings, "login_max_attempts", 5),
    cooldown_seconds=getattr(settings, "login_cooldown_seconds", 600)
)

def get_configured_session_timeout_minutes() -> int:
    """
    Returns configured session timeout in minutes (0 = idle timeout disabled).
    Reads runtime_config['session_timeout_minutes'] first, falling back to settings/env.
    """
    try:
        raw = settings.runtime_config.get(
            "session_timeout_minutes",
            getattr(settings, "session_timeout_minutes", 60),
        )
        minutes = int(raw)
        if minutes < 0:
            return 60
        return minutes
    except (ValueError, TypeError):
        return 60


def get_session_max_age() -> int:
    """
    Returns the session cookie/token max age in seconds.
    Default is 60 minutes (3600 seconds). If configured as 0 (idle auto-logout disabled),
    uses a 30-day token ceiling so browsers keep the session valid until manual logout.
    """
    minutes = get_configured_session_timeout_minutes()
    if minutes == 0:
        return 30 * 86400
    return minutes * 60

def _extract_token_timestamp(token: str) -> Optional[int]:
    if not token or ":" not in token:
        return None
    try:
        if token.startswith("v2:"):
            parts = token.split(":")
            if len(parts) >= 6:
                return int(parts[4])
            return None
        timestamp_str, _ = token.split(":", 1)
        return int(timestamp_str)
    except Exception:
        return None


def get_token_age(token: str) -> Optional[int]:
    """Returns the age in seconds of a given token, or None if invalid."""
    ts = _extract_token_timestamp(token)
    if ts is None:
        return None
    return int(time.time()) - ts

def _password_fingerprint() -> str:
    """Returns a short fingerprint of the active admin_password so rotation invalidates prior tokens."""
    return hashlib.sha256((settings.admin_password or "").encode()).hexdigest()[:12]


def _user_password_fingerprint(password_hash: str) -> str:
    return hashlib.sha256((password_hash or "").encode("utf-8")).hexdigest()[:12]


def create_session_token(user: Optional[Dict[str, Any]] = None) -> str:
    """Generates an HMAC session token (legacy 3-part for default admin, v2 for multi-user)."""
    timestamp = str(int(time.time()))
    nonce = secrets.token_hex(8)
    if user is not None and (settings.multi_user or user.get("role") != "admin"):
        uid = int(user["id"])
        role = str(user.get("role", "client"))
        tv = int(user.get("token_version", 1))
        pwd_fp = _user_password_fingerprint(str(user.get("password_hash", "")))
        payload = f"v2:{uid}:{role}:{tv}:{timestamp}:{nonce}:{pwd_fp}"
    else:
        payload = f"{timestamp}:{nonce}:{_password_fingerprint()}"
    signature = hmac.new(
        settings.secret_key.encode(),
        payload.encode(),
        hashlib.sha256
    ).hexdigest()
    return f"{payload}:{signature}"


def decode_session_token(token: str, max_age_seconds: Optional[int] = None) -> Optional[Dict[str, Any]]:
    """Verifies session token and returns the authenticated user dict, or None if invalid/revoked."""
    if not token or ":" not in token:
        return None
    if token in _revoked_tokens:
        return None
    try:
        if db.is_session_revoked_by_token(token):
            return None
    except Exception:
        pass
    if max_age_seconds is None:
        max_age_seconds = get_session_max_age()
    try:
        payload, signature = token.rsplit(":", 1)
        expected_sig = hmac.new(
            settings.secret_key.encode(),
            payload.encode(),
            hashlib.sha256
        ).hexdigest()
        if not hmac.compare_digest(signature, expected_sig):
            return None

        parts = payload.split(":")
        now = time.time()

        if parts[0] == "v2":
            if len(parts) != 7:
                return None
            _, uid_s, role, tv_s, timestamp_str, _nonce, pwd_fp = parts
            token_time = int(timestamp_str)
            if token_time - now > _CLOCK_SKEW_SECONDS or (now - token_time > max_age_seconds):
                return None
            user = db.get_user_by_id(int(uid_s))
            if not user or not user.get("is_active"):
                return None
            if int(user.get("token_version", 1)) != int(tv_s):
                return None
            if not hmac.compare_digest(pwd_fp, _user_password_fingerprint(str(user.get("password_hash", "")))):
                return None
            return user

        if not settings.admin_password or len(parts) != 3:
            return None
        timestamp_str, _nonce, pwd_fp = parts
        token_time = int(timestamp_str)
        if token_time - now > _CLOCK_SKEW_SECONDS or (now - token_time > max_age_seconds):
            return None
        if not hmac.compare_digest(pwd_fp, _password_fingerprint()):
            return None
        admin_row = db.get_user_by_username(getattr(settings, "admin_user", "admin"))
        if admin_row:
            return admin_row
        return {
            "id": 1,
            "username": getattr(settings, "admin_user", "admin"),
            "role": "admin",
            "is_active": 1,
            "token_version": 1,
            "password_hash": "",
        }
    except Exception:
        return None


def verify_session_token(token: str, max_age_seconds: Optional[int] = None) -> bool:
    """Verifies the authenticity, password epoch, and expiration of the session token.
    Returns False if the token has been explicitly revoked via revoke_token().
    """
    return decode_session_token(token, max_age_seconds=max_age_seconds) is not None


def revoke_token(token: str) -> None:
    """Adds a verified, non-expired token to the persisted revocation set.
    Ignores forged, future-dated, or already-expired tokens and bounds memory size.
    """
    if not token or not verify_session_token(token):
        return
    _revoked_tokens.add(token)
    tok_ts = _extract_token_timestamp(token) or int(time.time())
    expires_at = tok_ts + get_session_max_age() + _CLOCK_SKEW_SECONDS
    try:
        db.add_revoked_token(token, expires_at)
    except Exception:
        pass
    _cleanup_revoked_tokens()
    if len(_revoked_tokens) > _MAX_REVOKED_TOKENS:
        newest = sorted(_revoked_tokens, key=lambda t: _extract_token_timestamp(t) or 0, reverse=True)[:_MAX_REVOKED_TOKENS]
        _revoked_tokens.clear()
        _revoked_tokens.update(newest)
    _save_revoked_tokens()


def _cleanup_revoked_tokens() -> None:
    """Removes tokens from the revocation set that have already expired naturally or are future-dated."""
    now = time.time()
    max_age = get_session_max_age()
    to_remove: Set[str] = set()
    for tok in _revoked_tokens:
        token_time = _extract_token_timestamp(tok)
        if token_time is None:
            to_remove.add(tok)
        elif (now - token_time > max_age) or (token_time - now > _CLOCK_SKEW_SECONDS):
            to_remove.add(tok)
    _revoked_tokens.difference_update(to_remove)


def mark_token_refreshed(old_token: str, new_token: str) -> None:
    """Links a rotated session token to its replacement for live WebSocket continuity."""
    if not old_token or not new_token or old_token == new_token:
        return
    _superseded_tokens[old_token] = new_token
    if len(_superseded_tokens) > _MAX_REVOKED_TOKENS:
        for k in list(_superseded_tokens.keys())[: len(_superseded_tokens) - _MAX_REVOKED_TOKENS]:
            _superseded_tokens.pop(k, None)


def clear_token_refresh_chain(token: str) -> None:
    """Revokes an entire token refresh chain upon explicit logout."""
    cur = token
    visited: Set[str] = set()
    while cur and cur not in visited:
        visited.add(cur)
        nxt = _superseded_tokens.pop(cur, None)
        if cur not in _revoked_tokens and ":" in cur:
            _revoked_tokens.add(cur)
        cur = nxt


def resolve_active_ws_token(token: str) -> Optional[str]:
    """Promotes an already-authenticated WebSocket token across /api/auth/refresh rotations."""
    cur = token
    visited: Set[str] = set()
    while cur and cur not in visited:
        visited.add(cur)
        if verify_session_token(cur):
            return cur
        cur = _superseded_tokens.get(cur)
        if len(visited) >= 64:
            break
    return None

def verify_admin_credentials(username: Optional[str], password: str) -> bool:
    """Validates provided username and password using constant-time comparison."""
    if not settings.admin_password:
        return False
    
    # Check username if configured
    expected_user = getattr(settings, "admin_user", "admin")
    if expected_user:
        input_user = (username or "").strip()
        if not hmac.compare_digest(input_user.encode(), expected_user.encode()):
            return False

    return hmac.compare_digest((password or "").encode(), settings.admin_password.encode())

def verify_admin_password(password: str) -> bool:
    """Validates provided password against settings.admin_password (compatibility alias)."""
    return verify_admin_credentials(getattr(settings, "admin_user", "admin"), password)

def authenticate_user(username: Optional[str], password: str) -> Optional[Dict[str, Any]]:
    """Authenticates env admin or SQLite user (when MULTI_USER=true). Returns user dict or None."""
    if verify_admin_credentials(username, password):
        return db.ensure_admin_user(getattr(settings, "admin_user", "admin"), settings.admin_password)
    if settings.multi_user and username and password:
        user = db.get_user_by_username(username)
        if user and user.get("is_active") and verify_password(password, str(user.get("password_hash", ""))):
            return user
    return None


def _extract_bearer_or_cookie_token(
    request: Request,
    auth: Optional[HTTPAuthorizationCredentials] = None,
) -> Optional[str]:
    if auth and auth.credentials:
        return auth.credentials
    auth_header = request.headers.get("Authorization")
    if auth_header and auth_header.startswith("Bearer "):
        return auth_header[7:].strip()
    for cookie_name in ("dockraft_token", "dockraft_session", "litemc_token"):
        if cookie_name in request.cookies:
            return request.cookies.get(cookie_name)
    return None


async def get_current_user_info(
    request: Request,
    auth: Optional[HTTPAuthorizationCredentials] = Security(security_bearer),
) -> Dict[str, Any]:
    """Authenticates request and returns the user dict, binding current_user_ctx."""
    if not settings.admin_password and not settings.multi_user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
            headers={"WWW-Authenticate": "Bearer"},
        )
    token = _extract_bearer_or_cookie_token(request, auth)
    user = decode_session_token(token) if token else None
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
            headers={"WWW-Authenticate": "Bearer"},
        )
    set_current_user_ctx(user)
    return user


async def get_current_user(
    request: Request,
    auth: Optional[HTTPAuthorizationCredentials] = Security(security_bearer),
) -> bool:
    """Dependency that authenticates REST API requests and returns True for backward compatibility."""
    await get_current_user_info(request, auth)
    return True


async def require_admin(user: Dict[str, Any] = Depends(get_current_user_info)) -> Dict[str, Any]:
    """Dependency that restricts an endpoint to users with role == 'admin'."""
    if user.get("role") != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Se requieren permisos de administrador para esta acción.",
        )
    return user

def is_authenticated(request: Request) -> bool:
    """
    Checks if a request has a valid session token without raising an exception.
    Useful for page route redirects (e.g. GET / and GET /login).
    Fix #2: '?token=' query param removed — tokens must not appear in URLs.
    """
    if not settings.admin_password:
        return False

    token = None
    auth_header = request.headers.get("Authorization")
    if auth_header and auth_header.startswith("Bearer "):
        token = auth_header[7:].strip()
    elif "dockraft_token" in request.cookies:
        token = request.cookies.get("dockraft_token")
    elif "dockraft_session" in request.cookies:
        token = request.cookies.get("dockraft_session")
    elif "litemc_token" in request.cookies:
        token = request.cookies.get("litemc_token")

    return bool(token and verify_session_token(token))


def get_all_tokens_from_request(request: Request) -> List[str]:
    """Extracts all distinct session tokens from Authorization header and session cookies."""
    tokens: List[str] = []
    seen: Set[str] = set()
    auth_header = request.headers.get("Authorization")
    if auth_header and auth_header.startswith("Bearer "):
        tok = auth_header[7:].strip()
        if tok and tok not in seen:
            seen.add(tok)
            tokens.append(tok)
    for cookie_name in ("dockraft_token", "dockraft_session", "litemc_token"):
        tok = request.cookies.get(cookie_name)
        if tok and tok not in seen:
            seen.add(tok)
            tokens.append(tok)
    return tokens


def get_token_from_request(request: Request) -> Optional[str]:
    """Helper to extract the active session token from a request.
    Used by the logout endpoint to revoke the token server-side.
    """
    tokens = get_all_tokens_from_request(request)
    return tokens[0] if tokens else None


def _is_trusted_proxy(ip_str: str) -> bool:
    """Returns True if ip_str matches any IP or CIDR in settings.trusted_proxies."""
    if not ip_str:
        return False
    try:
        addr = ipaddress.ip_address(ip_str.strip())
    except ValueError:
        return False
    for entry in getattr(settings, "trusted_proxies", ["127.0.0.1", "::1"]):
        try:
            if addr in ipaddress.ip_network(entry, strict=False):
                return True
        except ValueError:
            continue
    return False


def get_client_ip(request: Request) -> str:
    """Extracts the client IP, honoring X-Forwarded-For / X-Real-IP only from trusted proxies."""
    peer_ip = request.client.host if request.client else "unknown"
    if getattr(settings, "trust_proxy_headers", False) and _is_trusted_proxy(peer_ip):
        xff = request.headers.get("X-Forwarded-For", "").strip()
        if xff:
            hops = [h.strip() for h in xff.split(",") if h.strip()]
            # Walk right-to-left, skipping trusted proxies, to find the rightmost untrusted client IP
            for hop in reversed(hops):
                try:
                    ipaddress.ip_address(hop)
                except ValueError:
                    continue
                if not _is_trusted_proxy(hop):
                    return hop
            # All hops were trusted proxies; return leftmost valid IP if any
            for hop in hops:
                try:
                    ipaddress.ip_address(hop)
                    return hop
                except ValueError:
                    continue
        x_real_ip = request.headers.get("X-Real-IP", "").strip()
        if x_real_ip:
            try:
                ipaddress.ip_address(x_real_ip)
                return x_real_ip
            except ValueError:
                pass
    return peer_ip


_SAFE_SUBPROCESS_ENV_KEYS = frozenset({
    "PATH",
    "HOME",
    "USER",
    "LOGNAME",
    "SHELL",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "TZ",
    "TERM",
    "TMPDIR",
    "TEMP",
    "TMP",
    "JAVA_HOME",
    "JRE_HOME",
    "LD_LIBRARY_PATH",
    "SYSTEMROOT",
    "COMSPEC",
    "WINDIR",
    "PATHEXT",
    "NUMBER_OF_PROCESSORS",
    "PROCESSOR_ARCHITECTURE",
    "OS",
    "PROGRAMFILES",
    "PROGRAMFILES(X86)",
    "COMMONPROGRAMFILES",
    "LOCALAPPDATA",
    "APPDATA",
})


def build_sanitized_subprocess_env(extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    """Returns a minimal subprocess environment without panel secrets or Dockraft credentials."""
    env = {
        k: v
        for k, v in os.environ.items()
        if k.upper() in _SAFE_SUBPROCESS_ENV_KEYS
    }
    if os.name != "nt" and getattr(sys, "frozen", False):
        orig_ld = os.environ.get("LD_LIBRARY_PATH_ORIG")
        if orig_ld is not None:
            if orig_ld:
                env["LD_LIBRARY_PATH"] = orig_ld
            else:
                env.pop("LD_LIBRARY_PATH", None)
        elif "LD_LIBRARY_PATH" in env:
            bundle_roots = [p for p in (getattr(sys, "_MEIPASS", ""), os.environ.get("APPDIR", "")) if p]
            kept = [
                part for part in env["LD_LIBRARY_PATH"].split(":")
                if part and not any(part.startswith(root) for root in bundle_roots)
            ]
            if kept:
                env["LD_LIBRARY_PATH"] = ":".join(kept)
            else:
                env.pop("LD_LIBRARY_PATH", None)
    if extra:
        env.update(extra)
    return env
