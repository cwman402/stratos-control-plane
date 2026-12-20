"""Encrypted, write-only secrets scoped to subsystems."""
from __future__ import annotations

import json
import re
import secrets
import threading
from typing import Any

from . import audit, crypto, db

NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
MAX_VALUE_BYTES = 16 * 1024
_lock = threading.RLock()


class SecretError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.message = message
        self.status = status


def _id() -> str:
    return "sec-" + secrets.token_hex(4)


def _public(row: Any, used_by: int | None = None) -> dict:
    d = {
        "id": row["id"], "subsystem_id": row["subsystem_id"],
        "subsystem_name": row["subsystem_name"] if "subsystem_name" in row.keys() else "",
        "name": row["name"], "description": row["description"],
        "created_at": row["created_at"], "updated_at": row["updated_at"], "rotated_at": row["rotated_at"],
        "masked": "••••••••",
    }
    if used_by is not None:
        d["used_by"] = used_by
    return d


def _validate_name(value: str) -> str:
    name = str(value or "").strip()
    if not NAME_RE.match(name):
        raise SecretError("Secret name must start with a letter or underscore and contain only letters, numbers and underscores (max 64).", 422)
    return name


def _validate_value(value: Any) -> str:
    if value is None or str(value) == "":
        raise SecretError("Secret value is required.", 422)
    val = str(value)
    if len(val.encode("utf-8")) > MAX_VALUE_BYTES:
        raise SecretError("Secret value is too large (16 KB limit).", 413)
    if "\x00" in val:
        raise SecretError("Secret value cannot contain NUL bytes.", 422)
    return val


def list_secrets(subsystem_id: str | None = None) -> list[dict]:
    if subsystem_id:
        rows = db.q(
            """SELECT s.*, sub.name AS subsystem_name FROM secrets s JOIN subsystems sub ON sub.id = s.subsystem_id
               WHERE s.subsystem_id = ? ORDER BY s.name COLLATE NOCASE""",
            (subsystem_id,),
        )
    else:
        rows = db.q(
            """SELECT s.*, sub.name AS subsystem_name FROM secrets s JOIN subsystems sub ON sub.id = s.subsystem_id
               ORDER BY sub.name COLLATE NOCASE, s.name COLLATE NOCASE"""
        )
    usage: dict[str, int] = {}
    for inst in db.q("SELECT secret_ids_json FROM instances WHERE secret_ids_json IS NOT NULL AND secret_ids_json != '[]'"):
        try:
            for sid in json.loads(inst["secret_ids_json"] or "[]"):
                usage[sid] = usage.get(sid, 0) + 1
        except Exception:
            continue
    return [_public(r, usage.get(r["id"], 0)) for r in rows]


def _row(secret_id: str):
    row = db.q1(
        """SELECT s.*, sub.name AS subsystem_name FROM secrets s JOIN subsystems sub ON sub.id = s.subsystem_id WHERE s.id = ?""",
        (secret_id,),
    )
    if not row:
        raise SecretError("Secret not found", 404)
    return row


def get_secret(secret_id: str) -> dict:
    return _public(_row(secret_id))


def create_secret(data: dict, actor: str = "admin") -> dict:
    sid = str(data.get("subsystem_id") or "")
    try:
        name = _validate_name(data.get("name"))
        value = _validate_value(data.get("value"))
        description = str(data.get("description") or "").strip()[:240]
        with _lock:
            sub = db.q1("SELECT * FROM subsystems WHERE id = ?", (sid,))
            if not sub:
                raise SecretError("Subsystem not found", 404)
            if db.q1("SELECT 1 AS x FROM secrets WHERE subsystem_id = ? AND name = ?", (sid, name)):
                raise SecretError(f"A secret named '{name}' already exists in this subsystem", 409)
            secret_id = _id()
            now = db.utcnow()
            enc = crypto.encrypt_text(value)
            with db.tx() as conn:
                conn.execute(
                    """INSERT INTO secrets (id, subsystem_id, name, description, value_enc, created_at, updated_at, rotated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    (secret_id, sid, name, description, enc, now, now, now),
                )
        audit.log_event("secret.create", f"{name} ({secret_id})", "ok", f"Encrypted value stored for subsystem {sub['name']}", sid, actor)
        return get_secret(secret_id)
    except SecretError as exc:
        audit.log_event("secret.create", str(data.get("name") or "secret"), "error", exc.message, sid or None, actor)
        raise
    except crypto.CryptoError as exc:
        raise SecretError(str(exc), 500) from exc


def update_secret(secret_id: str, data: dict, actor: str = "admin") -> dict:
    """Update description and/or rotate the value. Never returns the value."""
    try:
        with _lock:
            row = _row(secret_id)
            description = row["description"] if "description" not in data or data.get("description") is None else str(data.get("description") or "").strip()[:240]
            new_value = data.get("value")
            rotated = False
            enc = row["value_enc"]
            now = db.utcnow()
            rotated_at = row["rotated_at"]
            if new_value is not None:
                val = _validate_value(new_value)
                enc = crypto.encrypt_text(val)
                rotated = True
                rotated_at = now
            with db.tx() as conn:
                conn.execute(
                    "UPDATE secrets SET description = ?, value_enc = ?, updated_at = ?, rotated_at = ? WHERE id = ?",
                    (description, enc, now, rotated_at, secret_id),
                )
        audit.log_event("secret.rotate" if rotated else "secret.update", f"{row['name']} ({secret_id})", "ok",
                        "Encrypted value rotated" if rotated else "Description updated", row["subsystem_id"], actor)
        return get_secret(secret_id)
    except SecretError as exc:
        audit.log_event("secret.update", secret_id, "error", exc.message, None, actor)
        raise
    except crypto.CryptoError as exc:
        raise SecretError(str(exc), 500) from exc


def delete_secret(secret_id: str, actor: str = "admin") -> dict:
    with _lock:
        row = _row(secret_id)
        used = db.q1(
            "SELECT COUNT(*) AS n FROM instances WHERE secret_ids_json LIKE ?", (f'%"{secret_id}"%',)
        )
        with db.tx() as conn:
            conn.execute("DELETE FROM secrets WHERE id = ?", (secret_id,))
    audit.log_event("secret.delete", f"{row['name']} ({secret_id})", "ok",
                    f"Secret deleted (was injected into {int(used['n']) if used else 0} instance(s); running workloads keep their copy)", row["subsystem_id"], actor)
    return {"ok": True, "id": secret_id}


def resolve_for_launch(subsystem_id: str, secret_ids: Any) -> tuple[dict[str, str], list[str], list[str]]:
    """Validate selected secrets for a launch and return (env, ids, names)."""
    if not secret_ids:
        return {}, [], []
    if not isinstance(secret_ids, list):
        raise SecretError("secret_ids must be a list", 422)
    seen: set[str] = set()
    env: dict[str, str] = {}
    ids: list[str] = []
    names: list[str] = []
    for raw in secret_ids:
        secret_id = str(raw)
        if secret_id in seen:
            continue
        seen.add(secret_id)
        row = db.q1("SELECT * FROM secrets WHERE id = ?", (secret_id,))
        if not row:
            raise SecretError("A selected secret no longer exists", 404)
        if row["subsystem_id"] != subsystem_id:
            raise SecretError("A selected secret belongs to a different subsystem", 400)
        try:
            value = crypto.decrypt_text(row["value_enc"])
        except crypto.CryptoError as exc:
            raise SecretError(str(exc), 500) from exc
        env[row["name"]] = value
        ids.append(row["id"])
        names.append(row["name"])
    return env, ids, names
