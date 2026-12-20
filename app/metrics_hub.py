"""Background telemetry sampler and in-memory history ring buffers."""
from __future__ import annotations

import threading
import time
from collections import deque
from typing import Any

from . import db, linux_node, windows_node as win

SAMPLE_INTERVAL = 6.0
MAX_POINTS = 120
PERSIST_EVERY = 30.0
SAMPLE_RETENTION_DAYS = 7

_lock = threading.RLock()
_history: dict[str, deque] = {"linux": deque(maxlen=MAX_POINTS), "windows": deque(maxlen=MAX_POINTS)}
_latest: dict[str, dict[str, Any] | None] = {"linux": None, "windows": None}
_errors: dict[str, str | None] = {"linux": None, "windows": None}
_started = False
_last_persist: dict[str, float] = {"linux": 0.0, "windows": 0.0}
_last_prune = 0.0


def sample_now() -> None:
    global _last_prune
    now = time.time()
    for node, loader in (("linux", linux_node.metrics), ("windows", lambda: win.metrics(force=True))):
        try:
            data = loader()
            data["id"] = node
            with _lock:
                _latest[node] = data
                _errors[node] = None
                _history[node].append({
                    "t": int(now * 1000),
                    "cpu": float(data.get("cpu_pct") or 0),
                    "mem": float(data.get("mem_pct") or 0),
                })
            if now - _last_persist.get(node, 0.0) >= PERSIST_EVERY:
                try:
                    db.execute(
                        "INSERT INTO metric_samples (ts, node, cpu, mem, disk, processes) VALUES (?, ?, ?, ?, ?, ?)",
                        (int(now * 1000), node, float(data.get("cpu_pct") or 0), float(data.get("mem_pct") or 0),
                         float(data.get("disk_pct") or 0), int(data.get("processes") or 0)),
                    )
                    _last_persist[node] = now
                except Exception:
                    pass
        except Exception as exc:
            with _lock:
                _errors[node] = str(exc)[:300]
    if now - _last_prune > 3600:
        _last_prune = now
        try:
            cutoff = int((now - SAMPLE_RETENTION_DAYS * 86400) * 1000)
            db.execute("DELETE FROM metric_samples WHERE ts < ?", (cutoff,))
        except Exception:
            pass


def persisted_history(node: str, minutes: int = 60) -> dict:
    """Downsampled persisted telemetry from SQLite for longer ranges."""
    if node not in ("linux", "windows"):
        raise ValueError("Unknown node")
    minutes = max(5, min(int(minutes), 7 * 24 * 60))
    cutoff = int((time.time() - minutes * 60) * 1000)
    rows = db.q(
        "SELECT ts, cpu, mem, disk, processes FROM metric_samples WHERE node = ? AND ts >= ? ORDER BY ts ASC",
        (node, cutoff),
    )
    points = [{"t": int(r["ts"]), "cpu": float(r["cpu"]), "mem": float(r["mem"]),
               "disk": float(r["disk"]), "processes": int(r["processes"])} for r in rows]
    if len(points) > 400:
        step = len(points) / 400.0
        sampled = [points[int(i * step)] for i in range(400)]
        if sampled[-1]["t"] != points[-1]["t"]:
            sampled.append(points[-1])
        points = sampled
    return {"node": node, "minutes": minutes, "points": points, "count": len(points)}


def _loop() -> None:
    while True:
        time.sleep(SAMPLE_INTERVAL)
        try:
            sample_now()
        except Exception:
            pass


def start() -> None:
    global _started
    with _lock:
        if _started:
            return
        _started = True
    sample_now()
    threading.Thread(target=_loop, name="stratos-metrics", daemon=True).start()


def node_snapshot(node: str) -> dict:
    with _lock:
        latest = dict(_latest.get(node) or {})
        history = list(_history.get(node) or [])
        error = _errors.get(node)
    if not latest:
        latest = {
            "id": node, "hostname": "Linux node" if node == "linux" else "Windows node",
            "name": "linux" if node == "linux" else "windows",
            "os": "Linux" if node == "linux" else "Windows",
            "version": "", "ips": [], "disks": [], "uptime_s": 0, "cpu_pct": 0, "cpu_count": 0,
            "mem_total_mb": 0, "mem_used_mb": 0, "mem_pct": 0, "disk_total_gb": 0, "disk_used_gb": 0,
            "disk_pct": 0, "processes": 0,
        }
    latest["online"] = bool(_latest.get(node)) and not error
    latest["error"] = error
    latest["history"] = history
    latest["role"] = "Linux node" if node == "linux" else "Windows node"
    return latest


def all_nodes() -> list[dict]:
    return [node_snapshot("linux"), node_snapshot("windows")]


def history(node: str) -> list[dict]:
    with _lock:
        return list(_history.get(node) or [])
