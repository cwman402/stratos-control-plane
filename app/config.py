"""Runtime configuration for Stratos."""
from __future__ import annotations

import os
import secrets
from pathlib import Path

APP_NAME = "Stratos"
VERSION = "1.1.0"

BASE_DIR = Path(__file__).resolve().parent.parent
WEB_DIR = BASE_DIR / "web"
DATA_DIR = Path(os.environ.get("STRATOS_DATA_DIR", str(BASE_DIR / "data")))
DATA_DIR.mkdir(parents=True, exist_ok=True)

DB_PATH = DATA_DIR / "stratos.db"
PASSWORD_FILE = DATA_DIR / "admin-password.txt"
INSTANCES_DIR = DATA_DIR / "instances"

HOST = os.environ.get("STRATOS_HOST", "127.0.0.1")
PORT = int(os.environ.get("STRATOS_PORT", "8080"))

SESSION_COOKIE = "stratos_session"
SESSION_TTL_SECONDS = 7 * 24 * 3600

# Default subsystem quotas (an AWS-style "account" starts with a modest allowance).
DEFAULT_QUOTA = {
    "quota_vcpu": 4.0,
    "quota_memory_mb": 4096,
    "quota_instances": 10,
    "quota_volumes": 10,
}

HOST_PORT_MIN = 20000
HOST_PORT_MAX = 29999
WIN_PORT_MIN = 8100
WIN_PORT_MAX = 8999

# Docker labels used to mark everything Stratos owns.
LABEL_MANAGED = "stratos.managed=true"
LABEL_SUBSYSTEM = "stratos.subsystem"
LABEL_INSTANCE = "stratos.instance"
LABEL_VOLUME = "stratos.volume"
LABEL_SERVICE = "stratos.service"

ADMIN_USERNAME = os.environ.get("STRATOS_ADMIN_USERNAME", "admin")


def metrics_token() -> str:
    """Optional bearer token for /metrics (empty means unauthenticated local scrape)."""
    return os.environ.get("STRATOS_METRICS_TOKEN", "")


def loki_url() -> str:
    """Optional Loki base URL; when set, new log lines are also pushed to Loki."""
    return os.environ.get("STRATOS_LOKI_URL", "").rstrip("/")


def public_url() -> str:
    """Optional public base URL (e.g. https://stratos.example.com) used for OAuth callbacks."""
    return os.environ.get("STRATOS_PUBLIC_URL", "").rstrip("/")


def admin_password() -> str:
    """Return the admin password, generating and persisting one on first boot."""
    env_pw = os.environ.get("STRATOS_ADMIN_PASSWORD")
    if env_pw:
        return env_pw
    if PASSWORD_FILE.exists():
        pw = PASSWORD_FILE.read_text(encoding="utf-8").strip()
        if pw:
            return pw
    pw = secrets.token_urlsafe(9)
    write_password_file(pw)
    return pw


def write_password_file(password: str) -> None:
    """Persist the current admin password (0600) so the operator can always find it."""
    PASSWORD_FILE.parent.mkdir(parents=True, exist_ok=True)
    PASSWORD_FILE.write_text(password + "\n", encoding="utf-8")
    try:
        os.chmod(PASSWORD_FILE, 0o600)
    except OSError:
        pass
