"""Audit/activity log helpers."""
from __future__ import annotations

from typing import Any

from . import db


def log_event(
    action: str,
    target: str = "",
    status: str = "ok",
    detail: str = "",
    subsystem_id: str | None = None,
    actor: str = "admin",
) -> None:
    try:
        with db.tx() as conn:
            conn.execute(
                "INSERT INTO events (ts, actor, subsystem_id, action, target, status, detail) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (db.utcnow(), actor or "admin", subsystem_id, action, str(target)[:300], status, str(detail)[:1000]),
            )
    except Exception:
        # Audit logging must never break the requested operation.
        pass


def event_dict(row: Any) -> dict:
    return {
        "id": row["id"],
        "ts": row["ts"],
        "actor": row["actor"],
        "subsystem_id": row["subsystem_id"],
        "action": row["action"],
        "target": row["target"],
        "status": row["status"],
        "detail": row["detail"],
    }
