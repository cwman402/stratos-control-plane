"""Log shipping: indexes managed workload logs into SQLite, searchable locally, optionally pushed to Loki."""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

from . import config, db

RETENTION_DAYS = 7
DOCKER_TS_RE = re.compile(r"^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2}))\s?(.*)$")
_started = False
_lock = threading.Lock()
_started_at = 0.0


def _fp(*parts: str) -> str:
    return hashlib.sha1("\x1f".join(parts).encode("utf-8", errors="replace")).hexdigest()


def _norm_docker_ts(token: str) -> str:
    s = token.strip()
    try:
        if s.endswith("Z"):
            s2 = s[:-1] + "+00:00"
        else:
            s2 = s
        # Python's fromisoformat supports up to microseconds; truncate longer fractions.
        s2 = re.sub(r"(\.\d{6})\d+", r"\1", s2)
        dt = datetime.fromisoformat(s2).astimezone(timezone.utc)
        return dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}Z"
    except Exception:
        return db.utcnow()


def _iso_to_ns(ts: str) -> str:
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone(timezone.utc)
        return str(int(dt.timestamp() * 1_000_000_000))
    except Exception:
        return str(int(time.time() * 1_000_000_000))


def _insert(entries: list[dict]) -> list[dict]:
    if not entries:
        return []
    new: list[dict] = []
    with db.tx() as conn:
        for e in entries:
            cur = conn.execute(
                """INSERT OR IGNORE INTO log_entries
                   (ts, node, source, instance_id, subsystem_id, subsystem_name, instance_name, stream, message, fingerprint)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (e["ts"], e["node"], e["source"], e.get("instance_id"), e.get("subsystem_id"),
                 e.get("subsystem_name"), e.get("instance_name"), e.get("stream", "stdout"),
                 e["message"][:4000], e["fingerprint"]),
            )
            if cur.rowcount:
                new.append(e)
    return new


def index_plain(source: str, text: str, node: str = "linux", instance_name: str | None = None,
                subsystem_id: str | None = None, subsystem_name: str | None = None,
                instance_id: str | None = None, stream: str = "stdout") -> int:
    """Index already-captured text (build logs, etc.) line by line."""
    ts = db.utcnow()
    entries = []
    for i, line in enumerate(str(text or "").splitlines()):
        if not line.strip():
            continue
        entries.append({
            "ts": ts, "node": node, "source": source, "instance_id": instance_id,
            "subsystem_id": subsystem_id, "subsystem_name": subsystem_name,
            "instance_name": instance_name, "stream": stream, "message": line[:4000],
            "fingerprint": _fp(source, ts, str(i), line[:4000]),
        })
    new = _insert(entries)
    _push_loki(new)
    return len(new)


def _poll_linux() -> list[dict]:
    rows = db.q(
        """SELECT i.id, i.name, i.subsystem_id, s.name AS subsystem_name, i.container_id
           FROM instances i JOIN subsystems s ON s.id = i.subsystem_id
           WHERE i.node = 'linux' AND i.container_id IS NOT NULL AND i.container_id != ''"""
    )
    entries: list[dict] = []
    for r in rows:
        try:
            proc = subprocess.run(
                ["docker", "logs", "--tail", "300", "--timestamps", r["container_id"]],
                capture_output=True, text=True, timeout=10, encoding="utf-8", errors="replace",
            )
        except Exception:
            continue
        raw = (proc.stdout or "") + "\n" + (proc.stderr or "")
        source = f"instance:{r['id']}"
        seen: set[str] = set()
        for line in raw.splitlines():
            line = line.rstrip("\r")
            if not line.strip():
                continue
            m = DOCKER_TS_RE.match(line)
            if m:
                ts = _norm_docker_ts(m.group(1))
                msg = m.group(2).strip() or "(blank)"
            else:
                ts = db.utcnow()
                msg = line.strip()
            fp = _fp("docker", source, ts, msg[:4000])
            if fp in seen:
                continue
            seen.add(fp)
            entries.append({
                "ts": ts, "node": "linux", "source": source, "instance_id": r["id"],
                "subsystem_id": r["subsystem_id"], "subsystem_name": r["subsystem_name"],
                "instance_name": r["name"], "stream": "log", "message": msg[:4000], "fingerprint": fp,
            })
    return _insert(entries)


def _poll_windows() -> list[dict]:
    from . import windows_node as win
    rows = db.q(
        """SELECT i.id, i.name, i.subsystem_id, s.name AS subsystem_name
           FROM instances i JOIN subsystems s ON s.id = i.subsystem_id
           WHERE i.node = 'windows'"""
    )
    entries: list[dict] = []
    for r in rows:
        try:
            txt = win.instance_logs(r["id"], 120)
        except Exception:
            continue
        if not txt or txt == "(no output yet)":
            continue
        source = f"instance:{r['id']}"
        stream = "stdout"
        seen: set[str] = set()
        for line in txt.splitlines():
            line = line.rstrip("\r")
            if line.strip() == "--- stderr ---":
                stream = "stderr"
                continue
            if not line.strip():
                continue
            msg = line[:4000]
            fp = _fp("winlog", source, stream, msg)
            if fp in seen:
                continue
            seen.add(fp)
            entries.append({
                "ts": db.utcnow(), "node": "windows", "source": source, "instance_id": r["id"],
                "subsystem_id": r["subsystem_id"], "subsystem_name": r["subsystem_name"],
                "instance_name": r["name"], "stream": stream, "message": msg, "fingerprint": fp,
            })
    return _insert(entries)


def _push_loki(entries: list[dict]) -> None:
    url = config.loki_url()
    if not url or not entries:
        return
    streams: dict[tuple, dict] = {}
    for e in entries:
        labels = {
            "job": "stratos", "node": e.get("node") or "linux", "source": e.get("source") or "unknown",
            "stream": e.get("stream") or "stdout",
        }
        if e.get("subsystem_id"):
            labels["subsystem"] = e["subsystem_id"]
        if e.get("instance_name"):
            labels["instance"] = e["instance_name"]
        key = tuple(sorted(labels.items()))
        st = streams.setdefault(key, {"stream": labels, "values": []})
        st["values"].append([_iso_to_ns(e["ts"]), e.get("message") or ""])
    # Loki expects each stream with its own entries; group in chunks.
    payload_streams = []
    for st in streams.values():
        for i in range(0, len(st["values"]), 200):
            payload_streams.append({"stream": st["stream"], "values": st["values"][i:i + 200]})
    try:
        with httpx.Client(timeout=httpx.Timeout(5.0, connect=2.0), trust_env=False) as client:
            client.post(url + "/loki/api/v1/push", json={"streams": payload_streams})
    except Exception:
        pass


def prune(max_age_days: int = RETENTION_DAYS) -> int:
    cutoff = (datetime.now(timezone.utc) - timedelta(days=max_age_days)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    with db.tx() as conn:
        cur = conn.execute("DELETE FROM log_entries WHERE ts < ?", (cutoff,))
        return cur.rowcount


def _loop() -> None:
    last_win = 0.0
    last_prune = 0.0
    while True:
        try:
            new = _poll_linux()
            _push_loki(new)
        except Exception:
            pass
        try:
            now = time.time()
            if now - last_win >= 20:
                last_win = now
                _push_loki(_poll_windows())
            if now - last_prune >= 1800:
                last_prune = now
                prune()
        except Exception:
            pass
        time.sleep(8.0)


def start() -> None:
    global _started, _started_at
    with _lock:
        if _started:
            return
        _started = True
        _started_at = time.time()
    threading.Thread(target=_loop, name="stratos-logs", daemon=True).start()


def search(q: str = "", node: str | None = None, source: str | None = None, instance_id: str | None = None,
           subsystem_id: str | None = None, limit: int = 100, minutes: int = 1440) -> dict:
    limit = max(1, min(int(limit), 300))
    minutes = max(1, min(int(minutes), 7 * 24 * 60))
    q = str(q or "").strip()[:200]
    cutoff = (datetime.now(timezone.utc) - timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    where = ["ts >= ?"]
    params: list[Any] = [cutoff]
    if node in ("linux", "windows"):
        where.append("node = ?")
        params.append(node)
    if source:
        where.append("source = ?")
        params.append(source)
    if instance_id:
        where.append("instance_id = ?")
        params.append(instance_id)
    if subsystem_id:
        where.append("subsystem_id = ?")
        params.append(subsystem_id)
    if q:
        esc = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        where.append("message LIKE ? ESCAPE '\\'")
        params.append(f"%{esc}%")
    clause = " AND ".join(where)
    total = db.q1(f"SELECT COUNT(*) AS n FROM log_entries WHERE {clause}", params)["n"]
    rows = db.q(
        f"""SELECT id, ts, node, source, instance_id, subsystem_id, subsystem_name, instance_name, stream, message
            FROM log_entries WHERE {clause} ORDER BY ts DESC, id DESC LIMIT ?""",
        [*params, limit],
    )
    return {
        "query": q, "minutes": minutes, "limit": limit, "total": int(total), "returned": len(rows),
        "entries": [{
            "id": r["id"], "ts": r["ts"], "node": r["node"], "source": r["source"],
            "instance_id": r["instance_id"], "subsystem_id": r["subsystem_id"],
            "subsystem_name": r["subsystem_name"], "instance_name": r["instance_name"],
            "stream": r["stream"], "message": r["message"],
        } for r in rows],
    }


def sources() -> list[dict]:
    rows = db.q(
        """SELECT source, node, MAX(instance_name) AS instance_name, MAX(subsystem_id) AS subsystem_id,
                  MAX(subsystem_name) AS subsystem_name, COUNT(*) AS lines, MAX(ts) AS last_ts
           FROM log_entries GROUP BY source, node ORDER BY source"""
    )
    return [{
        "source": r["source"], "node": r["node"], "instance_name": r["instance_name"],
        "subsystem_id": r["subsystem_id"], "subsystem_name": r["subsystem_name"],
        "lines": int(r["lines"]), "last_ts": r["last_ts"],
    } for r in rows]
