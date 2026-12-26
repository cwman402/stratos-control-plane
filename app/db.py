"""SQLite state store for Stratos."""
from __future__ import annotations

import hashlib
import hmac
import secrets
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterable

from . import config

_local = threading.local()
_write_lock = threading.RLock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    username TEXT PRIMARY KEY,
    password_hash TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    username TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    expires_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS subsystems (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    description TEXT NOT NULL DEFAULT '',
    cidr TEXT NOT NULL UNIQUE,
    color TEXT NOT NULL DEFAULT 'teal',
    status TEXT NOT NULL DEFAULT 'active',
    api_key_hash TEXT,
    api_key_prefix TEXT,
    api_key_created_at TEXT,
    quota_vcpu REAL NOT NULL DEFAULT 4.0,
    quota_memory_mb INTEGER NOT NULL DEFAULT 4096,
    quota_instances INTEGER NOT NULL DEFAULT 10,
    quota_volumes INTEGER NOT NULL DEFAULT 10,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS volumes (
    id TEXT PRIMARY KEY,
    subsystem_id TEXT NOT NULL,
    name TEXT NOT NULL,
    node TEXT NOT NULL DEFAULT 'linux',
    driver TEXT NOT NULL DEFAULT 'local',
    docker_name TEXT,
    mountpoint TEXT,
    windows_path TEXT,
    created_at TEXT NOT NULL,
    UNIQUE (subsystem_id, name)
);

CREATE TABLE IF NOT EXISTS instances (
    id TEXT PRIMARY KEY,
    subsystem_id TEXT NOT NULL,
    name TEXT NOT NULL,
    node TEXT NOT NULL,
    kind TEXT NOT NULL,
    image TEXT,
    command TEXT,
    template TEXT,
    cpu REAL NOT NULL DEFAULT 0.25,
    memory_mb INTEGER NOT NULL DEFAULT 256,
    env_json TEXT NOT NULL DEFAULT '{}',
    secret_ids_json TEXT NOT NULL DEFAULT '[]',
    volume_id TEXT,
    mount_path TEXT,
    host_port INTEGER,
    container_port INTEGER,
    container_id TEXT,
    pid INTEGER,
    host_network INTEGER NOT NULL DEFAULT 0,
    command_mode TEXT NOT NULL DEFAULT 'shell',
    status TEXT NOT NULL DEFAULT 'provisioning',
    status_detail TEXT,
    desired_state TEXT NOT NULL DEFAULT 'running',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (subsystem_id, name)
);

CREATE TABLE IF NOT EXISTS services (
    id TEXT PRIMARY KEY,
    subsystem_id TEXT NOT NULL,
    name TEXT NOT NULL,
    slug TEXT NOT NULL,
    instance_id TEXT NOT NULL UNIQUE,
    protocol TEXT NOT NULL DEFAULT 'http',
    host_port INTEGER NOT NULL,
    target_node TEXT NOT NULL,
    checks_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    UNIQUE (subsystem_id, slug)
);

CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    actor TEXT NOT NULL DEFAULT 'admin',
    subsystem_id TEXT,
    action TEXT NOT NULL,
    target TEXT,
    status TEXT NOT NULL DEFAULT 'ok',
    detail TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_events_ts ON events (ts DESC);
CREATE INDEX IF NOT EXISTS idx_events_subsystem ON events (subsystem_id);

CREATE TABLE IF NOT EXISTS secrets (
    id TEXT PRIMARY KEY,
    subsystem_id TEXT NOT NULL,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    value_enc TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    rotated_at TEXT,
    UNIQUE (subsystem_id, name)
);

CREATE TABLE IF NOT EXISTS blueprints (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL DEFAULT 'Custom',
    icon TEXT NOT NULL DEFAULT 'blocks',
    definition_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS deployments (
    id TEXT PRIMARY KEY,
    blueprint_id TEXT,
    blueprint_name TEXT,
    blueprint_title TEXT,
    subsystem_id TEXT,
    subsystem_name TEXT NOT NULL,
    definition_json TEXT NOT NULL,
    result_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL,
    error TEXT NOT NULL DEFAULT '',
    rollback_of TEXT,
    rolled_back INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    finished_at TEXT,
    duration_ms INTEGER
);

CREATE TABLE IF NOT EXISTS health_checks (
    id TEXT PRIMARY KEY,
    service_id TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL DEFAULT 'http',
    path TEXT NOT NULL DEFAULT '/',
    expected_status TEXT NOT NULL DEFAULT '2xx',
    interval_s INTEGER NOT NULL DEFAULT 15,
    timeout_s INTEGER NOT NULL DEFAULT 5,
    failure_threshold INTEGER NOT NULL DEFAULT 3,
    auto_restart INTEGER NOT NULL DEFAULT 0,
    restart_cooldown_s INTEGER NOT NULL DEFAULT 60,
    enabled INTEGER NOT NULL DEFAULT 1,
    last_status TEXT NOT NULL DEFAULT 'pending',
    last_detail TEXT NOT NULL DEFAULT '',
    last_checked_at TEXT,
    last_code INTEGER,
    last_latency_ms REAL,
    consecutive_failures INTEGER NOT NULL DEFAULT 0,
    last_restart_at TEXT,
    total_checks INTEGER NOT NULL DEFAULT 0,
    total_failures INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS incidents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    service_id TEXT,
    service_name TEXT,
    subsystem_id TEXT,
    instance_id TEXT,
    kind TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_incidents_ts ON incidents (ts DESC);

CREATE TABLE IF NOT EXISTS alert_channels (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    type TEXT NOT NULL,
    config_enc TEXT NOT NULL,
    events_json TEXT NOT NULL DEFAULT '["all"]',
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS alert_deliveries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    channel_id TEXT,
    channel_name TEXT,
    channel_type TEXT,
    event TEXT,
    title TEXT,
    status TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_alert_deliveries_ts ON alert_deliveries (ts DESC);

CREATE TABLE IF NOT EXISTS scheduled_jobs (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    job_type TEXT NOT NULL,
    schedule TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    config_json TEXT NOT NULL DEFAULT '{}',
    last_run_at TEXT,
    last_status TEXT,
    last_output TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS job_runs (
    id TEXT PRIMARY KEY,
    job_id TEXT,
    job_name TEXT,
    job_type TEXT,
    trigger TEXT NOT NULL DEFAULT 'schedule',
    started_at TEXT NOT NULL,
    finished_at TEXT,
    duration_ms INTEGER,
    status TEXT NOT NULL,
    output TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_job_runs_started ON job_runs (started_at DESC);

CREATE TABLE IF NOT EXISTS backups (
    id TEXT PRIMARY KEY,
    volume_id TEXT,
    volume_name TEXT,
    subsystem_id TEXT,
    node TEXT NOT NULL,
    path TEXT NOT NULL,
    size_bytes INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    job_run_id TEXT,
    note TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_backups_created ON backups (created_at DESC);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value_enc TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS metric_samples (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts INTEGER NOT NULL,
    node TEXT NOT NULL,
    cpu REAL NOT NULL DEFAULT 0,
    mem REAL NOT NULL DEFAULT 0,
    disk REAL NOT NULL DEFAULT 0,
    processes INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_metric_samples_node_ts ON metric_samples (node, ts);

CREATE TABLE IF NOT EXISTS log_entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    node TEXT NOT NULL DEFAULT 'linux',
    source TEXT NOT NULL,
    instance_id TEXT,
    subsystem_id TEXT,
    subsystem_name TEXT,
    instance_name TEXT,
    stream TEXT NOT NULL DEFAULT 'stdout',
    message TEXT NOT NULL,
    fingerprint TEXT NOT NULL UNIQUE
);
CREATE INDEX IF NOT EXISTS idx_log_entries_ts ON log_entries (ts DESC);
CREATE INDEX IF NOT EXISTS idx_log_entries_source ON log_entries (source);

CREATE TABLE IF NOT EXISTS builds (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    repo_url TEXT NOT NULL,
    ref TEXT NOT NULL DEFAULT 'main',
    dockerfile TEXT NOT NULL DEFAULT 'Dockerfile',
    context_dir TEXT NOT NULL DEFAULT '.',
    image_tag TEXT NOT NULL,
    image_ref TEXT,
    build_number INTEGER NOT NULL DEFAULT 0,
    commit_sha TEXT,
    status TEXT NOT NULL DEFAULT 'idle',
    detail TEXT NOT NULL DEFAULT '',
    logs TEXT NOT NULL DEFAULT '',
    webhook_secret_enc TEXT NOT NULL,
    deploy_blueprint_id TEXT,
    deploy_subsystem_prefix TEXT,
    last_build_at TEXT,
    last_deploy_id TEXT,
    last_deploy_subsystem TEXT,
    last_deploy_error TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""


def utcnow() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def get_conn() -> sqlite3.Connection:
    conn: sqlite3.Connection | None = getattr(_local, "conn", None)
    if conn is None:
        config.DATA_DIR.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(config.DB_PATH), timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA busy_timeout=8000")
        _local.conn = conn
    return conn


@contextmanager
def tx():
    """Serialised write transaction."""
    with _write_lock:
        conn = get_conn()
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise


def q(sql: str, params: Iterable[Any] = ()) -> list[sqlite3.Row]:
    return get_conn().execute(sql, tuple(params)).fetchall()


def q1(sql: str, params: Iterable[Any] = ()) -> sqlite3.Row | None:
    return get_conn().execute(sql, tuple(params)).fetchone()


def execute(sql: str, params: Iterable[Any] = ()) -> None:
    with tx() as conn:
        conn.execute(sql, tuple(params))


# ---------------------------------------------------------------------------
# Password + session helpers
# ---------------------------------------------------------------------------

def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    iterations = 210_000
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), iterations)
    return f"pbkdf2_sha256${iterations}${salt}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, iter_s, salt, digest = stored.split("$")
        if algo != "pbkdf2_sha256":
            return False
        calc = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), int(iter_s))
        return hmac.compare_digest(calc.hex(), digest)
    except Exception:
        return False


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_session(username: str) -> tuple[str, int]:
    token = secrets.token_urlsafe(32)
    now = int(time.time())
    expires = now + config.SESSION_TTL_SECONDS
    with tx() as conn:
        conn.execute("DELETE FROM sessions WHERE expires_at < ?", (now,))
        conn.execute(
            "INSERT INTO sessions (token_hash, username, created_at, expires_at) VALUES (?, ?, ?, ?)",
            (token_hash(token), username, now, expires),
        )
    return token, expires


def session_user(token: str | None) -> str | None:
    if not token:
        return None
    row = q1("SELECT username, expires_at FROM sessions WHERE token_hash = ?", (token_hash(token),))
    if not row or int(row["expires_at"]) < int(time.time()):
        return None
    return str(row["username"])


def revoke_session(token: str | None) -> None:
    if token:
        execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash(token),))


def revoke_all_sessions(username: str) -> None:
    execute("DELETE FROM sessions WHERE username = ?", (username,))


def ensure_column(conn: sqlite3.Connection, table: str, column: str, ddl: str) -> None:
    cols = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    if column not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")


def init_db() -> None:
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    config.INSTANCES_DIR.mkdir(parents=True, exist_ok=True)
    with tx() as conn:
        conn.executescript(SCHEMA)
        # Lightweight in-place migrations for databases created by earlier versions.
        ensure_column(conn, "instances", "secret_ids_json", "TEXT NOT NULL DEFAULT '[]'")
        ensure_column(conn, "instances", "host_network", "INTEGER NOT NULL DEFAULT 0")
        ensure_column(conn, "instances", "command_mode", "TEXT NOT NULL DEFAULT 'shell'")
        inst_cols = {r["name"] for r in conn.execute("PRAGMA table_info(instances)").fetchall()}
        if "desired_state" not in inst_cols:
            conn.execute("ALTER TABLE instances ADD COLUMN desired_state TEXT NOT NULL DEFAULT 'running'")
            # Preserve the intent that existed at migration time: running instances recover, stopped ones stay stopped.
            conn.execute("UPDATE instances SET desired_state = CASE WHEN status = 'running' THEN 'running' ELSE 'stopped' END")
        ensure_column(conn, "volumes", "windows_path", "TEXT")
        ensure_column(conn, "deployments", "rollback_of", "TEXT")
        ensure_column(conn, "backups", "note", "TEXT NOT NULL DEFAULT ''")
        row = conn.execute("SELECT COUNT(*) AS n FROM users").fetchone()
        if not row or row["n"] == 0:
            pw = config.admin_password()
            conn.execute(
                "INSERT INTO users (username, password_hash, created_at) VALUES (?, ?, ?)",
                (config.ADMIN_USERNAME, hash_password(pw), utcnow()),
            )


def prune_events(keep: int = 4000) -> None:
    try:
        with tx() as conn:
            conn.execute(
                "DELETE FROM events WHERE id NOT IN (SELECT id FROM events ORDER BY id DESC LIMIT ?)",
                (keep,),
            )
    except Exception:
        pass
