"""Alert channels and delivery (generic webhook, Slack, Discord, Telegram, ntfy)."""
from __future__ import annotations

import json
import re
import secrets
import threading
import time
from typing import Any
from urllib.parse import urlparse

import httpx

from . import audit, crypto, db

CHANNEL_TYPES = ("webhook", "slack", "discord", "telegram", "ntfy")
ALERT_EVENTS = (
    "all", "service.down", "service.recovered", "auto.restart", "job.failed", "job.succeeded",
    "deployment.succeeded", "deployment.failed", "deployment.rollback", "backup.restore",
    "build.succeeded", "build.failed",
)
_lock = threading.RLock()


class AlertError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.message = message
        self.status = status


def _id() -> str:
    return "al-" + secrets.token_hex(4)


def _mask_url(url: str) -> str:
    try:
        p = urlparse(url)
        host = p.hostname or ""
        path = p.path or ""
        tail = path[-6:] if len(path) > 8 else ""
        return f"{p.scheme}://{host}/…{tail}"
    except Exception:
        return "••••••••"


def _public(row: Any) -> dict:
    try:
        config = json.loads(crypto.decrypt_text(row["config_enc"]))
    except Exception:
        config = {}
    ctype = row["type"]
    if ctype == "telegram":
        masked = {"bot_token": "••••" + str(config.get("bot_token", ""))[-4:], "chat_id": str(config.get("chat_id", ""))}
    else:
        masked = {"url": _mask_url(str(config.get("url", "")))}
    try:
        events = json.loads(row["events_json"] or '["all"]')
    except Exception:
        events = ["all"]
    return {
        "id": row["id"], "name": row["name"], "type": ctype, "config_masked": masked, "events": events,
        "enabled": bool(row["enabled"]), "created_at": row["created_at"], "updated_at": row["updated_at"],
    }


def _validate_url(url: str, label: str = "URL") -> str:
    u = str(url or "").strip()
    p = urlparse(u)
    if p.scheme not in ("http", "https") or not p.netloc:
        raise AlertError(f"{label} must be a valid http(s) URL", 422)
    return u


def _validate_config(ctype: str, config: dict, existing: dict | None = None) -> dict:
    existing = existing or {}
    if ctype not in CHANNEL_TYPES:
        raise AlertError("Unknown channel type", 422)
    if ctype in ("webhook", "slack", "discord", "ntfy"):
        url = str(config.get("url") or "").strip() or str(existing.get("url") or "").strip()
        if not url:
            raise AlertError("A URL is required for this channel", 422)
        return {"url": _validate_url(url)}
    if ctype == "telegram":
        token = str(config.get("bot_token") or "").strip() or str(existing.get("bot_token") or "").strip()
        chat_id = str(config.get("chat_id") or "").strip() or str(existing.get("chat_id") or "").strip()
        if not token or not chat_id:
            raise AlertError("Telegram requires bot_token and chat_id", 422)
        if not re.match(r"^[A-Za-z0-9:_\-]{10,120}$", token):
            raise AlertError("Telegram bot_token looks invalid", 422)
        return {"bot_token": token, "chat_id": chat_id}
    raise AlertError("Unknown channel type", 422)


def _validate_events(events: Any) -> list[str]:
    if not events:
        return ["all"]
    if isinstance(events, str):
        events = [e.strip() for e in events.split(",") if e.strip()]
    if not isinstance(events, list):
        raise AlertError("events must be a list", 422)
    out = []
    for e in events:
        e = str(e)
        if e not in ALERT_EVENTS:
            raise AlertError(f"Unknown alert event '{e}'", 422)
        if e not in out:
            out.append(e)
    return out or ["all"]


def _row(channel_id: str):
    row = db.q1("SELECT * FROM alert_channels WHERE id = ?", (channel_id,))
    if not row:
        raise AlertError("Alert channel not found", 404)
    return row


def list_channels() -> list[dict]:
    return [_public(r) for r in db.q("SELECT * FROM alert_channels ORDER BY created_at DESC")]


def create_channel(data: dict, actor: str = "admin") -> dict:
    name = str(data.get("name") or "").strip()
    if len(name) < 2 or len(name) > 50:
        raise AlertError("Channel name must be 2–50 characters", 422)
    ctype = str(data.get("type") or "").lower()
    if ctype not in CHANNEL_TYPES:
        raise AlertError("Type must be one of: " + ", ".join(CHANNEL_TYPES), 422)
    config = _validate_config(ctype, data.get("config") if isinstance(data.get("config"), dict) else {})
    events = _validate_events(data.get("events"))
    enabled = 1 if data.get("enabled", True) else 0
    cid = _id()
    now = db.utcnow()
    try:
        enc = crypto.encrypt_text(json.dumps(config))
        with _lock:
            with db.tx() as conn:
                conn.execute(
                    "INSERT INTO alert_channels (id, name, type, config_enc, events_json, enabled, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (cid, name, ctype, enc, json.dumps(events), enabled, now, now),
                )
    except crypto.CryptoError as exc:
        raise AlertError(str(exc), 500) from exc
    audit.log_event("alert.create", f"{name} ({cid})", "ok", f"{ctype} channel · events: {', '.join(events)}", None, actor)
    return _public(_row(cid))


def update_channel(channel_id: str, data: dict, actor: str = "admin") -> dict:
    with _lock:
        row = _row(channel_id)
        ctype = row["type"]
        try:
            existing = json.loads(crypto.decrypt_text(row["config_enc"]))
        except crypto.CryptoError as exc:
            raise AlertError(str(exc), 500) from exc
        config = existing
        if isinstance(data.get("config"), dict):
            config = _validate_config(ctype, data["config"], existing)
        name = row["name"] if not data.get("name") else str(data.get("name")).strip()
        if len(name) < 2 or len(name) > 50:
            raise AlertError("Channel name must be 2–50 characters", 422)
        events = _validate_events(data["events"]) if "events" in data else _validate_events(json.loads(row["events_json"] or '["all"]'))
        enabled = int(bool(data["enabled"])) if "enabled" in data else int(row["enabled"])
        now = db.utcnow()
        try:
            enc = crypto.encrypt_text(json.dumps(config))
        except crypto.CryptoError as exc:
            raise AlertError(str(exc), 500) from exc
        with db.tx() as conn:
            conn.execute(
                "UPDATE alert_channels SET name = ?, config_enc = ?, events_json = ?, enabled = ?, updated_at = ? WHERE id = ?",
                (name, enc, json.dumps(events), enabled, now, channel_id),
            )
    audit.log_event("alert.update", f"{name} ({channel_id})", "ok", f"enabled={bool(enabled)} · events: {', '.join(events)}", None, actor)
    return _public(_row(channel_id))


def delete_channel(channel_id: str, actor: str = "admin") -> dict:
    with _lock:
        row = _row(channel_id)
        with db.tx() as conn:
            conn.execute("DELETE FROM alert_channels WHERE id = ?", (channel_id,))
    audit.log_event("alert.delete", f"{row['name']} ({channel_id})", "ok", "Alert channel removed", None, actor)
    return {"ok": True, "id": channel_id}


def _build_request(ctype: str, config: dict, title: str, message: str) -> tuple[str, dict, dict | str]:
    text = f"{title}\n{message}" if message else title
    if ctype == "webhook":
        return config["url"], {"Content-Type": "application/json"}, {
            "source": "stratos", "title": title, "message": message, "text": text, "time": db.utcnow(),
        }
    if ctype == "slack":
        return config["url"], {"Content-Type": "application/json"}, {"text": f"*{title}*\n{message}"}
    if ctype == "discord":
        return config["url"], {"Content-Type": "application/json"}, {"content": f"**{title}**\n{message}"[:1900]}
    if ctype == "telegram":
        url = f"https://api.telegram.org/bot{config['bot_token']}/sendMessage"
        return url, {"Content-Type": "application/json"}, {"chat_id": config["chat_id"], "text": text[:3900], "disable_web_page_preview": True}
    if ctype == "ntfy":
        return config["url"], {"Title": title[:200], "Priority": "3", "Tags": "warning", "Content-Type": "text/plain; charset=utf-8"}, text
    raise AlertError("Unknown channel type", 422)


def _log_delivery(channel: Any, event: str, title: str, status: str, detail: str) -> None:
    try:
        with db.tx() as conn:
            conn.execute(
                "INSERT INTO alert_deliveries (ts, channel_id, channel_name, channel_type, event, title, status, detail) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (db.utcnow(), channel["id"], channel["name"], channel["type"], event, title[:200], status, detail[:400]),
            )
    except Exception:
        pass


def _send_sync(channel: dict | Any, event: str, title: str, message: str) -> dict:
    ctype = channel["type"]
    cname = channel["name"]
    cid = channel["id"]
    try:
        config = json.loads(crypto.decrypt_text(channel["config_enc"]))
        url, headers, payload = _build_request(ctype, config, title, message)
        with httpx.Client(timeout=httpx.Timeout(8.0, connect=4.0), trust_env=False, follow_redirects=False) as client:
            if isinstance(payload, str):
                resp = client.post(url, headers=headers, content=payload.encode("utf-8"))
            else:
                resp = client.post(url, headers=headers, json=payload)
        ok = 200 <= resp.status_code < 300
        detail = f"HTTP {resp.status_code}" + ("" if ok else f" · {resp.text[:180]}")
        status = "ok" if ok else "failed"
    except Exception as exc:
        status = "failed"
        detail = f"{exc.__class__.__name__}: {exc}"[:300]
    _log_delivery({"id": cid, "name": cname, "type": ctype}, event, title, status, detail)
    return {"ok": status == "ok", "status": status, "detail": detail}


def dispatch(event: str, title: str, message: str = "") -> None:
    """Send an alert to every enabled channel subscribed to this event (non-blocking)."""
    try:
        rows = db.q("SELECT * FROM alert_channels WHERE enabled = 1")
    except Exception:
        return
    targets = []
    for row in rows:
        try:
            events = json.loads(row["events_json"] or '["all"]')
        except Exception:
            events = ["all"]
        if "all" in events or event in events:
            targets.append(row)
    for row in targets:
        ch = {"id": row["id"], "name": row["name"], "type": row["type"], "config_enc": row["config_enc"]}
        threading.Thread(target=_send_sync, args=(ch, event, title, message), name=f"stratos-alert-{ch['id']}", daemon=True).start()


def test_channel(channel_id: str, actor: str = "admin") -> dict:
    row = _row(channel_id)
    res = _send_sync(row, "test", "Stratos test alert", "This is a test notification from your Stratos control plane. Alerts are wired correctly.")
    audit.log_event("alert.test", f"{row['name']} ({channel_id})", "ok" if res["ok"] else "error", res["detail"], None, actor)
    return res


def list_deliveries(limit: int = 80) -> list[dict]:
    limit = max(1, min(int(limit), 300))
    rows = db.q("SELECT * FROM alert_deliveries ORDER BY id DESC LIMIT ?", (limit,))
    return [{
        "id": r["id"], "ts": r["ts"], "channel_id": r["channel_id"], "channel_name": r["channel_name"],
        "channel_type": r["channel_type"], "event": r["event"], "title": r["title"], "status": r["status"], "detail": r["detail"],
    } for r in rows]
