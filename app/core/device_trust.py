"""
app/core/device_trust.py - Persistent Companion Pairing, Device Trust & Isolation Registry.

Provides desktop-authorized single-use pairing challenges, SHA-256 hashed
per-device credentials, immediate device revocation, explicit cross-channel
session grants, and unified principal policy enforcement backed by SQLite WAL.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger("jarvis.device_trust")
_SERVER_BOOT_ID = secrets.token_hex(8)
MAX_IDEMPOTENCY_ROWS = 2000

_DEVICE_ID_RE = re.compile(r"^[a-zA-Z0-9._:-]{4,64}$")

DEFAULT_PAIRING_TTL_SECONDS = 300
MIN_PAIRING_TTL_SECONDS = 30
MAX_PAIRING_TTL_SECONDS = 900
DEFAULT_MAX_CHALLENGE_ATTEMPTS = 5
MAX_RATE_WINDOW_FAILURES = 10
RATE_WINDOW_SECONDS = 300

# Default scopes granted to a newly paired companion device.
# Note: "sessions:desktop" and "tools:confirm:desktop" are NOT enabled by default
# unless explicitly authorized by the desktop operator or granted per-session.
DEFAULT_COMPANION_SCOPES: List[str] = [
    "chat",
    "voice",
    "sessions",
    "tools:confirm",
    "workflows",
]

ALL_VALID_SCOPES = {
    "chat",
    "voice",
    "sessions",
    "sessions:desktop",
    "tools:confirm",
    "tools:confirm:desktop",
    "workflows",
    "notes",
    "reminders",
    "*",
}


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _utc_iso(dt: Optional[datetime] = None) -> str:
    return (dt or _utcnow()).isoformat()


def _parse_iso(raw: Optional[str]) -> Optional[datetime]:
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except Exception:
        return None


def _hash_secret(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _hash_challenge_key(token: str) -> str:
    return hashlib.sha256(f"jarvis_challenge:{token}".encode("utf-8")).hexdigest()


def _resolve_db_path() -> str:
    env_db = os.getenv("JARVIS_DB_PATH", "").strip()
    if env_db:
        return env_db
    try:
        from app.memory import memory as mem_mod
        return getattr(mem_mod, "DB_PATH", "jarvis_memory.db")
    except Exception:
        import app.config as cfg
        return getattr(cfg, "DB_PATH", "jarvis_memory.db")


def _file_identity(path: str) -> Optional[tuple[str, int, int]]:
    abs_p = os.path.abspath(path)
    try:
        st = os.stat(abs_p)
        if st.st_size <= 0:
            return None
        return (abs_p, int(st.st_dev), int(st.st_ino))
    except OSError:
        return None


import threading

_SCHEMA_INIT_LOCK = threading.Lock()
_SCHEMA_INITIALIZED_DBS: dict[tuple[str, int, int], int] = {}
_WAL_CONFIGURED_DBS: set[tuple[str, int, int]] = set()


def _get_connection() -> sqlite3.Connection:
    """Resolve the active SQLite DB path respecting JARVIS_DB_PATH and test monkeypatches."""
    db_path = _resolve_db_path()
    conn = sqlite3.connect(db_path, check_same_thread=False, timeout=10.0)
    conn.row_factory = sqlite3.Row
    _configure_sqlite(conn, db_path=db_path)
    ident = _file_identity(db_path)
    if ident is not None and ident in _SCHEMA_INITIALIZED_DBS:
        try:
            sv = conn.execute("PRAGMA schema_version").fetchone()[0]
            if sv == 0 or sv != _SCHEMA_INITIALIZED_DBS.get(ident):
                _SCHEMA_INITIALIZED_DBS.pop(ident, None)
                conn.close()
                init_device_trust_tables()
                conn = sqlite3.connect(db_path, check_same_thread=False, timeout=10.0)
                conn.row_factory = sqlite3.Row
                _configure_sqlite(conn, db_path=db_path)
        except Exception:
            pass
    return conn


def _configure_sqlite(conn: sqlite3.Connection, *, db_path: Optional[str] = None) -> None:
    try:
        ident = _file_identity(db_path) if db_path else None
        if ident is None or ident not in _WAL_CONFIGURED_DBS:
            conn.execute("PRAGMA journal_mode = WAL;")
            post_wal = _file_identity(db_path) if db_path else None
            if post_wal is not None:
                _WAL_CONFIGURED_DBS.add(post_wal)
        conn.execute("PRAGMA synchronous = NORMAL;")
        conn.execute("PRAGMA busy_timeout = 5000;")
    except Exception:
        pass


def init_device_trust_tables() -> None:
    """Ensure SQLite tables for companion pairing, trusted devices, and session grants exist."""
    db_path = _resolve_db_path()
    ident = _file_identity(db_path)
    if ident is not None and ident in _SCHEMA_INITIALIZED_DBS:
        return

    with _SCHEMA_INIT_LOCK:
        ident = _file_identity(db_path)
        if ident is not None and ident in _SCHEMA_INITIALIZED_DBS:
            return
        conn = _get_connection()
        try:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS companion_pairing_challenges (
                    challenge_id TEXT PRIMARY KEY,
                    code_hash TEXT NOT NULL,
                    created_by_principal TEXT NOT NULL,
                    device_label TEXT,
                    allowed_scopes_json TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    max_attempts INTEGER NOT NULL DEFAULT 5,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    invalidated INTEGER NOT NULL DEFAULT 0,
                    used_at TEXT,
                    used_by_device_id TEXT,
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_pairing_code_hash
                ON companion_pairing_challenges(code_hash)
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS companion_devices (
                    device_id TEXT PRIMARY KEY,
                    principal_id TEXT NOT NULL UNIQUE,
                    token_hash TEXT NOT NULL,
                    challenge_key TEXT,
                    device_name TEXT NOT NULL,
                    platform TEXT NOT NULL DEFAULT 'android',
                    scopes_json TEXT NOT NULL,
                    paired_by_principal TEXT NOT NULL,
                    paired_at TEXT NOT NULL,
                    last_seen_at TEXT,
                    revoked_at TEXT,
                    revoked_reason TEXT,
                    revoked_by TEXT
                )
                """
            )
            # Forward-compatible migration if companion_devices predated challenge_key
            cols = {r[1] for r in conn.execute("PRAGMA table_info(companion_devices)").fetchall()}
            if "challenge_key" not in cols:
                conn.execute("ALTER TABLE companion_devices ADD COLUMN challenge_key TEXT")
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_companion_token_hash
                ON companion_devices(token_hash)
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS session_principal_registry (
                    session_id TEXT PRIMARY KEY,
                    owner_principal_id TEXT NOT NULL,
                    isolated INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS session_access_grants (
                    session_id TEXT NOT NULL,
                    principal_id TEXT NOT NULL,
                    granted_by TEXT NOT NULL,
                    granted_at TEXT NOT NULL,
                    PRIMARY KEY (session_id, principal_id)
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS pairing_rate_limits (
                    source_key TEXT PRIMARY KEY,
                    failure_count INTEGER NOT NULL DEFAULT 0,
                    window_start TEXT NOT NULL,
                    blocked_until TEXT
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS device_trust_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS request_idempotency (
                    principal_id TEXT NOT NULL,
                    endpoint TEXT NOT NULL,
                    request_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    response_json TEXT,
                    payload_hash TEXT DEFAULT '',
                    device_id TEXT DEFAULT '',
                    session_id TEXT DEFAULT '',
                    logical_operation TEXT DEFAULT '',
                    is_mutating INTEGER NOT NULL DEFAULT 1,
                    boot_id TEXT DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (principal_id, endpoint, request_id)
                )
                """
            )
            idem_cols = {r[1] for r in conn.execute("PRAGMA table_info(request_idempotency)").fetchall()}
            for col_name, col_ddl in (
                ("payload_hash", "TEXT DEFAULT ''"),
                ("device_id", "TEXT DEFAULT ''"),
                ("session_id", "TEXT DEFAULT ''"),
                ("logical_operation", "TEXT DEFAULT ''"),
                ("is_mutating", "INTEGER NOT NULL DEFAULT 1"),
                ("boot_id", "TEXT DEFAULT ''"),
            ):
                if col_name not in idem_cols:
                    conn.execute(f"ALTER TABLE request_idempotency ADD COLUMN {col_name} {col_ddl}")
            conn.commit()
            post_ident = _file_identity(db_path)
            if post_ident is not None:
                sv = conn.execute("PRAGMA schema_version").fetchone()[0]
                if sv:
                    _SCHEMA_INITIALIZED_DBS[post_ident] = int(sv)
                _WAL_CONFIGURED_DBS.add(post_ident)
        finally:
            conn.close()


@dataclass
class TrustedDevice:
    """Authenticated non-secret view of an enrolled companion device."""

    device_id: str
    principal_id: str
    device_name: str
    platform: str
    scopes: List[str] = field(default_factory=list)
    paired_by_principal: str = "desktop:loopback"
    paired_at: str = ""
    last_seen_at: Optional[str] = None
    revoked_at: Optional[str] = None
    revoked_reason: Optional[str] = None

    @property
    def is_revoked(self) -> bool:
        return bool(self.revoked_at)

    def has_scope(self, scope: str) -> bool:
        return "*" in self.scopes or scope in self.scopes

    def to_public_dict(self) -> Dict[str, Any]:
        return {
            "device_id": self.device_id,
            "principal_id": self.principal_id,
            "device_name": self.device_name,
            "platform": self.platform,
            "scopes": list(self.scopes),
            "paired_by_principal": self.paired_by_principal,
            "paired_at": self.paired_at,
            "last_seen_at": self.last_seen_at,
            "revoked": self.is_revoked,
            "revoked_at": self.revoked_at,
            "revoked_reason": self.revoked_reason,
        }


def sanitize_device_id(raw_device_id: Optional[str]) -> Optional[str]:
    """Validate and normalize a companion device identifier."""
    if not raw_device_id:
        return None
    cleaned = raw_device_id.strip()
    if _DEVICE_ID_RE.match(cleaned):
        return cleaned
    return None


def extract_device_id_from_principal(principal_id: Optional[str]) -> Optional[str]:
    """Return the device_id suffix for device:companion:<id> principals."""
    if not principal_id or not principal_id.startswith("device:companion:"):
        return None
    suffix = principal_id[len("device:companion:") :].strip()
    return suffix or None


def create_pairing_challenge(
    *,
    created_by_principal: str = "desktop:loopback",
    device_label: str = "Android Companion",
    scopes: Optional[List[str]] = None,
    ttl_seconds: int = DEFAULT_PAIRING_TTL_SECONDS,
    max_attempts: int = DEFAULT_MAX_CHALLENGE_ATTEMPTS,
) -> Dict[str, Any]:
    """
    Create a single-use, short-lived, cryptographically random pairing challenge.

    Only hashes are stored in SQLite; the plaintext pairing code is returned once
    to the authorized desktop operator.
    """
    init_device_trust_tables()
    ttl = max(MIN_PAIRING_TTL_SECONDS, min(MAX_PAIRING_TTL_SECONDS, int(ttl_seconds)))
    attempts_cap = max(1, min(10, int(max_attempts)))

    requested_scopes = scopes if scopes is not None else list(DEFAULT_COMPANION_SCOPES)
    clean_scopes = [s for s in requested_scopes if s in ALL_VALID_SCOPES]
    if not clean_scopes:
        clean_scopes = list(DEFAULT_COMPANION_SCOPES)

    challenge_id = f"pair_{secrets.token_hex(12)}"
    # High-entropy single-use code (>=16 URL-safe chars, ~120 bits entropy)
    pairing_code = f"JRV-{secrets.token_urlsafe(15)}"
    code_hash = _hash_secret(pairing_code)

    now = _utcnow()
    expires_dt = now + timedelta(seconds=ttl)

    conn = _get_connection()
    try:
        conn.execute(
            """
            INSERT INTO companion_pairing_challenges (
                challenge_id, code_hash, created_by_principal, device_label,
                allowed_scopes_json, expires_at, max_attempts, attempts,
                invalidated, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 0, 0, ?)
            """,
            (
                challenge_id,
                code_hash,
                created_by_principal,
                (device_label or "Android Companion")[:100],
                json.dumps(clean_scopes),
                expires_dt.isoformat(),
                attempts_cap,
                now.isoformat(),
            ),
        )
        conn.commit()
    finally:
        conn.close()

    return {
        "challenge_id": challenge_id,
        "pairing_code": pairing_code,
        "device_label": (device_label or "Android Companion")[:100],
        "scopes": clean_scopes,
        "expires_at": expires_dt.isoformat(),
        "ttl_seconds": ttl,
    }


def _check_and_record_rate_limit(
    conn: sqlite3.Connection, source_key: str, *, failed: bool = False, reset: bool = False
) -> Tuple[bool, Optional[str]]:
    """Enforce brute-force lockout across pairing attempts inside an open transaction."""
    now = _utcnow()
    row = conn.execute(
        "SELECT failure_count, window_start, blocked_until FROM pairing_rate_limits WHERE source_key = ?",
        (source_key,),
    ).fetchone()

    if reset:
        conn.execute("DELETE FROM pairing_rate_limits WHERE source_key = ?", (source_key,))
        return True, None

    if row:
        blocked_dt = _parse_iso(row["blocked_until"])
        if blocked_dt and blocked_dt > now:
            return False, f"Too many pairing attempts. Retry after {blocked_dt.isoformat()}."

        window_dt = _parse_iso(row["window_start"]) or now
        count = int(row["failure_count"] or 0)
        if (now - window_dt).total_seconds() > RATE_WINDOW_SECONDS:
            count = 0
            window_dt = now

        if failed:
            count += 1
            blocked_iso = None
            if count >= MAX_RATE_WINDOW_FAILURES:
                blocked_iso = (now + timedelta(seconds=RATE_WINDOW_SECONDS)).isoformat()
            conn.execute(
                """
                UPDATE pairing_rate_limits
                SET failure_count = ?, window_start = ?, blocked_until = ?
                WHERE source_key = ?
                """,
                (count, window_dt.isoformat(), blocked_iso, source_key),
            )
            if blocked_iso:
                return False, "Too many failed pairing attempts; pairing temporarily locked."
    elif failed:
        conn.execute(
            """
            INSERT INTO pairing_rate_limits (source_key, failure_count, window_start, blocked_until)
            VALUES (?, 1, ?, NULL)
            """,
            (source_key, now.isoformat()),
        )
    return True, None


def complete_pairing(
    *,
    pairing_code: str,
    device_id: Optional[str] = None,
    device_name: str = "Android Companion",
    platform: str = "android",
    client_ip: str = "unknown",
    challenge_id: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Atomically validate a single-use pairing code and enroll a companion device.

    Returns either an enrollment payload (with one-time plaintext `device_token`)
    or a structured error dict containing `http_status` and `error_code`.
    """
    init_device_trust_tables()
    code_clean = (pairing_code or "").strip()
    if not code_clean or len(code_clean) < 12:
        return {
            "ok": False,
            "http_status": 400,
            "error_code": "invalid_pairing_code",
            "detail": "Pairing code is missing or malformed.",
        }

    sanitized_id = sanitize_device_id(device_id) if device_id else None
    if device_id and not sanitized_id:
        return {
            "ok": False,
            "http_status": 400,
            "error_code": "invalid_device_id",
            "detail": "device_id contains disallowed characters or invalid length.",
        }
    resolved_device_id = sanitized_id or f"android_{secrets.token_hex(8)}"
    principal_id = f"device:companion:{resolved_device_id}"
    rate_key = f"ip:{client_ip or 'unknown'}"
    code_hash = _hash_secret(code_clean)
    now = _utcnow()

    conn = _get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE;")
        allowed, rl_msg = _check_and_record_rate_limit(conn, rate_key, failed=False)
        if not allowed:
            conn.commit()
            return {
                "ok": False,
                "http_status": 429,
                "error_code": "pairing_rate_limited",
                "detail": rl_msg or "Rate limit exceeded.",
            }

        row = None
        if challenge_id:
            row = conn.execute(
                "SELECT * FROM companion_pairing_challenges WHERE challenge_id = ?",
                (challenge_id,),
            ).fetchone()
        if row is None:
            row = conn.execute(
                "SELECT * FROM companion_pairing_challenges WHERE code_hash = ?",
                (code_hash,),
            ).fetchone()

        if row is None:
            _, _ = _check_and_record_rate_limit(conn, rate_key, failed=True)
            conn.commit()
            return {
                "ok": False,
                "http_status": 401,
                "error_code": "invalid_pairing_code",
                "detail": "Invalid or unknown pairing code.",
            }

        # Constant-time hash check
        if not hmac.compare_digest(str(row["code_hash"]), code_hash):
            new_attempts = int(row["attempts"] or 0) + 1
            invalidate_now = 1 if new_attempts >= int(row["max_attempts"] or DEFAULT_MAX_CHALLENGE_ATTEMPTS) else 0
            conn.execute(
                """
                UPDATE companion_pairing_challenges
                SET attempts = ?, invalidated = MAX(invalidated, ?)
                WHERE challenge_id = ?
                """,
                (new_attempts, invalidate_now, row["challenge_id"]),
            )
            _check_and_record_rate_limit(conn, rate_key, failed=True)
            conn.commit()
            return {
                "ok": False,
                "http_status": 401,
                "error_code": "invalid_pairing_code",
                "detail": "Pairing code verification failed.",
            }

        if int(row["invalidated"] or 0) != 0:
            conn.commit()
            return {
                "ok": False,
                "http_status": 401,
                "error_code": "pairing_challenge_invalidated",
                "detail": "Pairing challenge has been invalidated.",
            }

        if row["used_at"] is not None:
            conn.commit()
            return {
                "ok": False,
                "http_status": 409,
                "error_code": "pairing_code_replayed",
                "detail": "Pairing code has already been used.",
            }

        expires_dt = _parse_iso(row["expires_at"])
        if expires_dt is None or expires_dt <= now:
            conn.execute(
                "UPDATE companion_pairing_challenges SET invalidated = 1 WHERE challenge_id = ?",
                (row["challenge_id"],),
            )
            conn.commit()
            return {
                "ok": False,
                "http_status": 401,
                "error_code": "pairing_code_expired",
                "detail": "Pairing code has expired.",
            }

        # Atomic consume + mint unique device credential
        cur = conn.execute(
            """
            UPDATE companion_pairing_challenges
            SET used_at = ?, used_by_device_id = ?
            WHERE challenge_id = ? AND used_at IS NULL AND invalidated = 0
            """,
            (now.isoformat(), resolved_device_id, row["challenge_id"]),
        )
        if cur.rowcount != 1:
            conn.commit()
            return {
                "ok": False,
                "http_status": 409,
                "error_code": "pairing_code_replayed",
                "detail": "Pairing code has already been consumed.",
            }

        device_token = f"jarvis_dev_{secrets.token_urlsafe(32)}"
        token_hash = _hash_secret(device_token)
        challenge_key = _hash_challenge_key(device_token)
        scopes = json.loads(row["allowed_scopes_json"] or "[]")
        clean_name = (device_name or row["device_label"] or "Android Companion")[:80]
        clean_platform = (platform or "android")[:24]

        conn.execute(
            """
            INSERT INTO companion_devices (
                device_id, principal_id, token_hash, challenge_key, device_name, platform,
                scopes_json, paired_by_principal, paired_at, last_seen_at,
                revoked_at, revoked_reason, revoked_by
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL, NULL)
            ON CONFLICT(device_id) DO UPDATE SET
                principal_id = excluded.principal_id,
                token_hash = excluded.token_hash,
                challenge_key = excluded.challenge_key,
                device_name = excluded.device_name,
                platform = excluded.platform,
                scopes_json = excluded.scopes_json,
                paired_by_principal = excluded.paired_by_principal,
                paired_at = excluded.paired_at,
                last_seen_at = excluded.last_seen_at,
                revoked_at = NULL,
                revoked_reason = NULL,
                revoked_by = NULL
            """,
            (
                resolved_device_id,
                principal_id,
                token_hash,
                challenge_key,
                clean_name,
                clean_platform,
                json.dumps(scopes),
                row["created_by_principal"],
                now.isoformat(),
                now.isoformat(),
            ),
        )
        _check_and_record_rate_limit(conn, rate_key, reset=True)
        conn.commit()
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        raise
    finally:
        conn.close()

    return {
        "ok": True,
        "device_id": resolved_device_id,
        "principal_id": principal_id,
        "device_token": device_token,
        "device_name": clean_name,
        "platform": clean_platform,
        "scopes": scopes,
        "paired_at": now.isoformat(),
    }


def _row_to_device(row: sqlite3.Row) -> TrustedDevice:
    return TrustedDevice(
        device_id=row["device_id"],
        principal_id=row["principal_id"],
        device_name=row["device_name"],
        platform=row["platform"],
        scopes=json.loads(row["scopes_json"] or "[]"),
        paired_by_principal=row["paired_by_principal"],
        paired_at=row["paired_at"],
        last_seen_at=row["last_seen_at"],
        revoked_at=row["revoked_at"],
        revoked_reason=row["revoked_reason"],
    )


def verify_device_token(
    token: Optional[str],
    device_id: Optional[str] = None,
    *,
    touch: bool = True,
) -> Optional[TrustedDevice]:
    """
    Validate a per-device Bearer token against SQLite device trust store.

    Fails closed (returns None) when token is missing, unknown, revoked,
    or does not match a supplied device_id header.
    """
    if not token or not token.strip():
        return None
    init_device_trust_tables()
    token_hash = _hash_secret(token.strip())
    conn = _get_connection()
    try:
        row = conn.execute(
            "SELECT * FROM companion_devices WHERE token_hash = ?",
            (token_hash,),
        ).fetchone()
        if row is None:
            return None
        if not hmac.compare_digest(str(row["token_hash"]), token_hash):
            return None
        if row["revoked_at"] is not None:
            return None
        if device_id and device_id.strip() != row["device_id"]:
            return None
        dev = _row_to_device(row)
        if touch:
            now_iso = _utc_iso()
            conn.execute(
                "UPDATE companion_devices SET last_seen_at = ? WHERE device_id = ?",
                (now_iso, dev.device_id),
            )
            conn.commit()
            dev.last_seen_at = now_iso
        return dev
    finally:
        conn.close()


def get_device(device_id: Optional[str]) -> Optional[TrustedDevice]:
    """Fetch a device record by ID without exposing credential hashes."""
    if not device_id:
        return None
    init_device_trust_tables()
    conn = _get_connection()
    try:
        row = conn.execute(
            "SELECT * FROM companion_devices WHERE device_id = ?",
            (device_id.strip(),),
        ).fetchone()
        return _row_to_device(row) if row else None
    finally:
        conn.close()


def get_device_challenge_key(device_id: Optional[str]) -> Optional[str]:
    """Fetch the non-bearer domain-separated HMAC challenge key for an active paired device."""
    if not device_id:
        return None
    init_device_trust_tables()
    conn = _get_connection()
    try:
        row = conn.execute(
            "SELECT challenge_key, revoked_at FROM companion_devices WHERE device_id = ?",
            (device_id.strip(),),
        ).fetchone()
        if not row or row["revoked_at"] is not None:
            return None
        return row["challenge_key"]
    finally:
        conn.close()


def is_device_revoked(device_id: Optional[str]) -> bool:
    """Return True if the specified device_id exists in the registry and is revoked."""
    if not device_id:
        return False
    dev = get_device(device_id)
    return bool(dev and dev.is_revoked)


def list_devices(include_revoked: bool = True) -> List[Dict[str, Any]]:
    """List paired companion devices (sanitized metadata only)."""
    init_device_trust_tables()
    conn = _get_connection()
    try:
        sql = "SELECT * FROM companion_devices"
        if not include_revoked:
            sql += " WHERE revoked_at IS NULL"
        sql += " ORDER BY paired_at DESC"
        rows = conn.execute(sql).fetchall()
        return [_row_to_device(r).to_public_dict() for r in rows]
    finally:
        conn.close()


def revoke_device(
    device_id: str,
    *,
    reason: str = "revoked_by_owner",
    revoked_by: str = "desktop:loopback",
) -> Optional[TrustedDevice]:
    """Immediately revoke a paired companion device and purge its explicit session grants."""
    init_device_trust_tables()
    clean_id = (device_id or "").strip()
    if not clean_id:
        return None
    now_iso = _utc_iso()
    conn = _get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE;")
        row = conn.execute(
            "SELECT * FROM companion_devices WHERE device_id = ?",
            (clean_id,),
        ).fetchone()
        if row is None:
            conn.commit()
            return None
        principal_id = row["principal_id"]
        conn.execute(
            """
            UPDATE companion_devices
            SET revoked_at = ?, revoked_reason = ?, revoked_by = ?
            WHERE device_id = ?
            """,
            (now_iso, reason[:120], revoked_by[:80], clean_id),
        )
        conn.execute(
            "DELETE FROM session_access_grants WHERE principal_id = ?",
            (principal_id,),
        )
        conn.commit()
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        raise
    finally:
        conn.close()
    return get_device(clean_id)


def register_session_owner(
    session_id: str,
    principal_id: str,
    *,
    isolated: bool = False,
) -> None:
    """Bind a newly seen session_id to its originating principal in SQLite (first-writer wins)."""
    if not session_id or not principal_id:
        return
    init_device_trust_tables()
    now_iso = _utc_iso()
    conn = _get_connection()
    try:
        conn.execute(
            """
            INSERT OR IGNORE INTO session_principal_registry (
                session_id, owner_principal_id, isolated, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?)
            """,
            (session_id, principal_id, 1 if isolated else 0, now_iso, now_iso),
        )
        conn.commit()
    finally:
        conn.close()


def get_session_owner(session_id: Optional[str]) -> Optional[Tuple[str, bool]]:
    """Return (owner_principal_id, isolated) for a session if registered."""
    if not session_id:
        return None
    init_device_trust_tables()
    conn = _get_connection()
    try:
        row = conn.execute(
            "SELECT owner_principal_id, isolated FROM session_principal_registry WHERE session_id = ?",
            (session_id,),
        ).fetchone()
        if not row:
            return None
        return row["owner_principal_id"], bool(row["isolated"])
    finally:
        conn.close()


def grant_session_access(
    session_id: str,
    principal_id: str,
    *,
    granted_by: str = "desktop:loopback",
) -> None:
    """Explicitly grant an enrolled companion principal access to a specific session."""
    if not session_id or not principal_id:
        return
    init_device_trust_tables()
    conn = _get_connection()
    try:
        conn.execute(
            """
            INSERT OR REPLACE INTO session_access_grants (
                session_id, principal_id, granted_by, granted_at
            ) VALUES (?, ?, ?, ?)
            """,
            (session_id, principal_id, granted_by, _utc_iso()),
        )
        conn.commit()
    finally:
        conn.close()


def has_explicit_session_grant(session_id: Optional[str], principal_id: Optional[str]) -> bool:
    if not session_id or not principal_id:
        return False
    init_device_trust_tables()
    conn = _get_connection()
    try:
        row = conn.execute(
            "SELECT 1 FROM session_access_grants WHERE session_id = ? AND principal_id = ?",
            (session_id, principal_id),
        ).fetchone()
        return row is not None
    finally:
        conn.close()


def check_principal_device_policy(
    principal_id: Optional[str],
    *,
    target_owner: Optional[str] = None,
    session_id: Optional[str] = None,
    required_scope: Optional[str] = None,
    target_isolated: bool = False,
) -> Tuple[bool, str]:
    """
    Unified authorization check across REST, WebSocket, confirmations, and workflows.

    Rules enforced:
    1. Empty or untrusted principals fail closed.
    2. Enrolled companion devices that have been revoked fail closed everywhere.
    3. Enrolled companion devices respect their granted scopes and do NOT inherit
       sensitive desktop sessions unless explicitly granted `"sessions:desktop"` (or
       `"tools:confirm:desktop"` for confirmations) or an explicit session grant.
    4. Distinct companion devices cannot access each other's sessions or approvals.
    5. Loopback desktop (`desktop:loopback`) can access non-isolated desktop/system
       sessions and non-isolated sessions unless marked `target_isolated=True`.
    """
    if not principal_id:
        return False, "missing_principal"

    dev_id = extract_device_id_from_principal(principal_id)
    dev_record = get_device(dev_id) if dev_id else None

    if dev_id and dev_record and dev_record.is_revoked:
        return False, "device_revoked"

    if dev_record and required_scope and not dev_record.has_scope(required_scope):
        # Explicit session grant still only satisfies session access if scope allows
        return False, f"missing_scope:{required_scope}"

    if not target_owner:
        # No existing owner conflict; check if principal itself is valid
        if principal_id == "desktop:loopback" or principal_id.startswith("device:companion") or principal_id.startswith("user"):
            return True, "ok"
        return False, "untrusted_principal"

    if principal_id == target_owner:
        return True, "owner_match"

    # Cross-principal checks
    if target_isolated:
        if has_explicit_session_grant(session_id, principal_id):
            return True, "explicit_grant"
        return False, "session_isolated"

    # Loopback desktop accessing companion or system session
    if principal_id == "desktop:loopback":
        if target_owner.startswith("device:companion") or target_owner == "desktop:loopback":
            return True, "desktop_owner"
        return False, "cross_user_forbidden"

    # Companion device accessing desktop session
    if principal_id.startswith("device:companion") and target_owner == "desktop:loopback":
        if has_explicit_session_grant(session_id, principal_id):
            return True, "explicit_grant"
        if dev_record is not None:
            # Enrolled companion device must have explicit desktop authority!
            desktop_scope = "tools:confirm:desktop" if required_scope == "tools:confirm" else "sessions:desktop"
            if dev_record.has_scope(desktop_scope) or dev_record.has_scope("sessions:desktop"):
                return True, "desktop_scope_authorized"
            return False, "desktop_session_not_authorized"
        # Legacy synthetic unit-test companion principal without enrollment restriction
        return True, "companion_sync_allowed"

    # Distinct companion devices cannot hijack each other's sessions
    if principal_id.startswith("device:companion") and target_owner.startswith("device:companion"):
        if has_explicit_session_grant(session_id, principal_id):
            return True, "explicit_grant"
        return False, "cross_device_forbidden"

    return False, "unauthorized_principal"


def authorize_sessions_batch(
    principal_id: Optional[str],
    session_ids: Any,
    *,
    required_scope: Optional[str] = "sessions",
) -> set[str]:
    """
    Batch-evaluate session authorization for a single request using a single SQLite connection.
    Never caches revocations across requests; preserves exact check_principal_device_policy() semantics.
    """
    unique_ids = [s for s in dict.fromkeys(session_ids or []) if s]
    if not principal_id or not unique_ids:
        return set()

    dev_id = extract_device_id_from_principal(principal_id)
    init_device_trust_tables()
    conn = _get_connection()
    try:
        dev_record: Optional[TrustedDevice] = None
        if dev_id:
            drow = conn.execute("SELECT * FROM companion_devices WHERE device_id = ?", (dev_id,)).fetchone()
            if drow is not None:
                dev_record = _row_to_device(drow)
                if dev_record.is_revoked:
                    return set()
                if required_scope and not dev_record.has_scope(required_scope):
                    return set()

        if not (
            principal_id == "desktop:loopback"
            or principal_id.startswith("device:companion")
            or principal_id.startswith("user")
        ):
            return set()

        owners: dict[str, tuple[str, bool]] = {}
        grants: set[str] = set()
        chunk_size = 400
        for idx in range(0, len(unique_ids), chunk_size):
            chunk = unique_ids[idx:idx + chunk_size]
            placeholders = ",".join("?" for _ in chunk)
            for row in conn.execute(
                f"SELECT session_id, owner_principal_id, isolated FROM session_principal_registry WHERE session_id IN ({placeholders})",
                chunk,
            ).fetchall():
                owners[row["session_id"]] = (row["owner_principal_id"], bool(row["isolated"]))
            for row in conn.execute(
                f"SELECT session_id FROM session_access_grants WHERE principal_id = ? AND session_id IN ({placeholders})",
                [principal_id, *chunk],
            ).fetchall():
                grants.add(row["session_id"])

        allowed: set[str] = set()
        is_comp = principal_id.startswith("device:companion")
        has_desktop_scope = bool(
            dev_record is not None
            and (
                dev_record.has_scope("tools:confirm:desktop" if required_scope == "tools:confirm" else "sessions:desktop")
                or dev_record.has_scope("sessions:desktop")
            )
        )
        for sid in unique_ids:
            owner_info = owners.get(sid)
            target_owner = owner_info[0] if owner_info else "desktop:loopback"
            target_isolated = owner_info[1] if owner_info else False

            if sid in grants or principal_id == target_owner:
                allowed.add(sid)
            elif target_isolated:
                continue
            elif principal_id == "desktop:loopback":
                if target_owner.startswith("device:companion") or target_owner == "desktop:loopback":
                    allowed.add(sid)
            elif is_comp and target_owner == "desktop:loopback":
                if dev_record is None or has_desktop_scope:
                    allowed.add(sid)
        return allowed
    finally:
        conn.close()


def compute_idempotency_payload_hash(
    logical_operation: str,
    payload: Any = None,
    *,
    session_id: Optional[str] = None,
) -> str:
    """Compute a deterministic SHA-256 fingerprint over canonical operation, session, and payload."""
    normalized = {
        "op": (logical_operation or "").strip(),
        "session_id": (session_id or "").strip(),
        "payload": payload if payload is not None else {},
    }
    encoded = json.dumps(normalized, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def build_idempotency_scope_key(
    logical_operation: str,
    *,
    device_id: Optional[str] = None,
    session_id: Optional[str] = None,
) -> str:
    """Build canonical cross-transport scope key bound to operation, device, and session."""
    op = (logical_operation or "").strip() or "op"
    dev = (device_id or "").strip() or "-"
    sess = (session_id or "").strip() or "-"
    return f"{op}|{dev}|{sess}"


def _prune_idempotency_on_conn(
    conn: sqlite3.Connection,
    *,
    max_rows: int = MAX_IDEMPOTENCY_ROWS,
    retention_seconds: int = 86400,
) -> int:
    """Prune expired terminal idempotency rows without ever removing 'running' or 'indeterminate' records."""
    cutoff = (_utcnow() - timedelta(seconds=max(3600, int(retention_seconds)))).isoformat()
    max_evicted_ts: Optional[str] = None
    row_ts1 = conn.execute(
        """
        SELECT MAX(updated_at) FROM request_idempotency
        WHERE status IN ('completed', 'failed', 'cancelled') AND updated_at < ?
        """,
        (cutoff,),
    ).fetchone()
    if row_ts1 and row_ts1[0]:
        max_evicted_ts = str(row_ts1[0])

    cur = conn.execute(
        """
        DELETE FROM request_idempotency
        WHERE status IN ('completed', 'failed', 'cancelled')
          AND updated_at < ?
        """,
        (cutoff,),
    )
    deleted = int(cur.rowcount or 0)
    total = conn.execute("SELECT COUNT(*) FROM request_idempotency").fetchone()[0]
    if total > max_rows:
        excess = int(total - max_rows)
        row_ts2 = conn.execute(
            """
            SELECT MAX(updated_at) FROM (
                SELECT updated_at FROM request_idempotency
                WHERE status IN ('completed', 'failed', 'cancelled')
                ORDER BY updated_at ASC
                LIMIT ?
            )
            """,
            (excess,),
        ).fetchone()
        if row_ts2 and row_ts2[0]:
            cand = str(row_ts2[0])
            if max_evicted_ts is None or cand > max_evicted_ts:
                max_evicted_ts = cand
        cur2 = conn.execute(
            """
            DELETE FROM request_idempotency
            WHERE rowid IN (
                SELECT rowid FROM request_idempotency
                WHERE status IN ('completed', 'failed', 'cancelled')
                ORDER BY updated_at ASC
                LIMIT ?
            )
            """,
            (excess,),
        )
        deleted += int(cur2.rowcount or 0)

    if deleted > 0 and max_evicted_ts:
        now_iso = _utc_iso()
        conn.execute(
            """
            INSERT INTO device_trust_meta (key, value, updated_at)
            VALUES ('idempotency_prune_watermark', ?, ?)
            ON CONFLICT(key) DO UPDATE SET
                value = CASE WHEN excluded.value > device_trust_meta.value THEN excluded.value ELSE device_trust_meta.value END,
                updated_at = excluded.updated_at
            """,
            (max_evicted_ts, now_iso),
        )
    return deleted


def get_idempotency_retention_status() -> Dict[str, Any]:
    """Inspect current idempotency table size, indeterminate backlog, and LRU prune watermark."""
    init_device_trust_tables()
    conn = _get_connection()
    try:
        total = int(conn.execute("SELECT COUNT(*) FROM request_idempotency").fetchone()[0])
        indet = int(conn.execute("SELECT COUNT(*) FROM request_idempotency WHERE status = 'indeterminate'").fetchone()[0])
        running = int(conn.execute("SELECT COUNT(*) FROM request_idempotency WHERE status IN ('running', 'in_flight')").fetchone()[0])
        wm_row = conn.execute("SELECT value FROM device_trust_meta WHERE key = 'idempotency_prune_watermark'").fetchone()
        return {
            "max_rows": MAX_IDEMPOTENCY_ROWS,
            "total_rows": total,
            "indeterminate_rows": indet,
            "running_rows": running,
            "prune_watermark": wm_row[0] if wm_row else None,
        }
    finally:
        conn.close()


def prune_idempotency_records(max_rows: int = MAX_IDEMPOTENCY_ROWS, retention_seconds: int = 86400) -> int:
    """Bounded cleanup of terminal idempotency records."""
    init_device_trust_tables()
    conn = _get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE;")
        removed = _prune_idempotency_on_conn(conn, max_rows=max_rows, retention_seconds=retention_seconds)
        conn.commit()
        return removed
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        raise
    finally:
        conn.close()


def recover_stale_idempotency_records(stale_seconds: int = 300) -> int:
    """
    On startup/recovery, mark unfinished running mutating rows from earlier boots or
    exceeded execution timeouts as 'indeterminate' so uncertain side effects never auto-replay.
    """
    init_device_trust_tables()
    now_dt = _utcnow()
    stale_cutoff = (now_dt - timedelta(seconds=max(30, int(stale_seconds)))).isoformat()
    conn = _get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE;")
        cur = conn.execute(
            """
            UPDATE request_idempotency
            SET status = 'indeterminate',
                updated_at = ?
            WHERE status IN ('running', 'in_flight')
              AND is_mutating = 1
              AND ((boot_id != '' AND boot_id != ?) OR updated_at < ?)
            """,
            (now_dt.isoformat(), _SERVER_BOOT_ID, stale_cutoff),
        )
        updated = int(cur.rowcount or 0)
        _prune_idempotency_on_conn(conn)
        conn.commit()
        return updated
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        raise
    finally:
        conn.close()


def begin_idempotent_request(
    principal_id: str,
    endpoint: str,
    request_id: Optional[str],
    *,
    ttl_seconds: int = 3600,
    payload_hash: Optional[str] = None,
    device_id: Optional[str] = None,
    session_id: Optional[str] = None,
    logical_operation: Optional[str] = None,
    is_mutating: bool = True,
    stale_running_seconds: int = 300,
) -> Tuple[str, Optional[Dict[str, Any]]]:
    """
    Atomically claim or inspect a durable per-(principal, scope, request_id) slot.

    Returns:
      ("new", None)              -> caller owns execution and must call complete/abort.
      ("in_flight", None)        -> active duplicate request currently running on live boot.
      ("completed", payload)     -> cached JSON payload from prior completed execution.
      ("payload_conflict", info) -> request_id reused with differing canonical payload/session.
      ("indeterminate", info)    -> prior mutating attempt crashed/restarted mid-flight; do NOT replay.
      ("cancelled", info)        -> prior attempt was explicitly cancelled.
      ("failed", info)           -> prior attempt failed safely with recorded failure state.
    """
    clean_id = (request_id or "").strip()[:128]
    if not clean_id:
        return "new", None

    init_device_trust_tables()
    eff_principal = principal_id or "desktop:loopback"
    eff_device = (device_id or extract_device_id_from_principal(eff_principal) or "").strip()
    eff_session = (session_id or "").strip()
    eff_op = (logical_operation or endpoint or "").strip()
    eff_hash = (payload_hash or "").strip()
    now = _utcnow()
    cutoff = now - timedelta(seconds=max(60, int(ttl_seconds)))
    stale_running_cutoff = now - timedelta(seconds=max(30, int(stale_running_seconds)))

    conn = _get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE;")
        row = conn.execute(
            """
            SELECT status, response_json, payload_hash, boot_id, is_mutating, updated_at
            FROM request_idempotency
            WHERE principal_id = ? AND endpoint = ? AND request_id = ?
            """,
            (eff_principal, endpoint, clean_id),
        ).fetchone()
        if row is not None:
            stored_hash = (row["payload_hash"] or "").strip()
            if eff_hash and stored_hash and not hmac.compare_digest(stored_hash, eff_hash):
                conn.commit()
                return "payload_conflict", {
                    "reason": "request_id_reused_with_modified_payload",
                    "status": row["status"],
                }

            status = row["status"]
            upd = _parse_iso(row["updated_at"])
            row_boot = (row["boot_id"] or "").strip()
            row_mut = bool(row["is_mutating"]) if row["is_mutating"] is not None else True

            if status in ("running", "in_flight"):
                stale_boot = bool(row_boot and row_boot != _SERVER_BOOT_ID)
                stale_time = bool(upd is not None and upd < stale_running_cutoff)
                if stale_boot or stale_time:
                    if row_mut:
                        conn.execute(
                            """
                            UPDATE request_idempotency
                            SET status = 'indeterminate', updated_at = ?
                            WHERE principal_id = ? AND endpoint = ? AND request_id = ?
                            """,
                            (now.isoformat(), eff_principal, endpoint, clean_id),
                        )
                        conn.commit()
                        return "indeterminate", {"reason": "prior_attempt_interrupted_or_restarted"}
                    conn.execute(
                        "DELETE FROM request_idempotency WHERE principal_id = ? AND endpoint = ? AND request_id = ?",
                        (eff_principal, endpoint, clean_id),
                    )
                else:
                    conn.commit()
                    return "in_flight", None
            elif status == "indeterminate":
                # Uncertain external side effects NEVER silently expire back into 'new' on replay;
                # caller must inspect state and issue a fresh request_id.
                cached_meta = json.loads(row["response_json"]) if row["response_json"] else {"reason": "prior_attempt_indeterminate"}
                conn.commit()
                return "indeterminate", cached_meta
            elif upd is not None and upd < cutoff:
                conn.execute(
                    """
                    DELETE FROM request_idempotency
                    WHERE principal_id = ? AND endpoint = ? AND request_id = ?
                    """,
                    (eff_principal, endpoint, clean_id),
                )
            elif status == "completed" and row["response_json"]:
                cached = json.loads(row["response_json"])
                conn.commit()
                return "completed", cached
            elif status == "cancelled":
                cached_meta = json.loads(row["response_json"]) if row["response_json"] else {"reason": "prior_attempt_cancelled"}
                conn.commit()
                return "cancelled", cached_meta
            elif status == "failed":
                cached_meta = json.loads(row["response_json"]) if row["response_json"] else {"reason": "prior_attempt_failed"}
                conn.commit()
                return "failed", cached_meta

        conn.execute(
            """
            INSERT INTO request_idempotency (
                principal_id, endpoint, request_id, status, response_json,
                payload_hash, device_id, session_id, logical_operation, is_mutating, boot_id,
                created_at, updated_at
            ) VALUES (?, ?, ?, 'running', NULL, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                eff_principal,
                endpoint,
                clean_id,
                eff_hash,
                eff_device,
                eff_session,
                eff_op,
                1 if is_mutating else 0,
                _SERVER_BOOT_ID,
                now.isoformat(),
                now.isoformat(),
            ),
        )
        _prune_idempotency_on_conn(conn)
        conn.commit()
        return "new", None
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        raise
    finally:
        conn.close()


def complete_idempotent_request(
    principal_id: str,
    endpoint: str,
    request_id: Optional[str],
    response_payload: Dict[str, Any],
) -> None:
    """Persist completed response JSON so subsequent duplicates replay without re-executing."""
    clean_id = (request_id or "").strip()[:128]
    if not clean_id:
        return
    init_device_trust_tables()
    eff_principal = principal_id or "desktop:loopback"
    conn = _get_connection()
    try:
        conn.execute(
            """
            UPDATE request_idempotency
            SET status = 'completed', response_json = ?, updated_at = ?
            WHERE principal_id = ? AND endpoint = ? AND request_id = ?
            """,
            (json.dumps(response_payload, default=str), _utc_iso(), eff_principal, endpoint, clean_id),
        )
        conn.commit()
    finally:
        conn.close()


def abort_idempotent_request(
    principal_id: str,
    endpoint: str,
    request_id: Optional[str],
    *,
    outcome: str = "failed",
    pre_execution: bool = True,
    detail: Optional[str] = None,
) -> None:
    """
    Transition an in-progress idempotency slot on abort/error/cancel.
    - pre_execution=True & outcome='failed': deletes reservation so safe pre-dispatch retries work cleanly.
    - outcome='cancelled' | 'indeterminate' | 'failed' (when pre_execution=False): preserves terminal/indeterminate state so uncertain mutations never silently auto-replay.
    """
    clean_id = (request_id or "").strip()[:128]
    if not clean_id:
        return
    init_device_trust_tables()
    eff_principal = principal_id or "desktop:loopback"
    norm_outcome = outcome if outcome in ("failed", "cancelled", "indeterminate") else "indeterminate"
    conn = _get_connection()
    try:
        if pre_execution and norm_outcome == "failed":
            conn.execute(
                """
                DELETE FROM request_idempotency
                WHERE principal_id = ? AND endpoint = ? AND request_id = ? AND status IN ('running', 'in_flight')
                """,
                (eff_principal, endpoint, clean_id),
            )
        else:
            payload = json.dumps({"status": norm_outcome, "reason": detail or norm_outcome})
            conn.execute(
                """
                UPDATE request_idempotency
                SET status = ?, response_json = ?, updated_at = ?
                WHERE principal_id = ? AND endpoint = ? AND request_id = ? AND status IN ('running', 'in_flight')
                """,
                (norm_outcome, payload, _utc_iso(), eff_principal, endpoint, clean_id),
            )
        conn.commit()
    finally:
        conn.close()
