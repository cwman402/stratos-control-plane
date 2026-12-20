"""Background telemetry sampler and in-memory history ring buffers."""
from __future__ import annotations

import threading
import time
from collections import deque
from typing import Any

from . import linux_node, windows_node as win

SAMPLE_INTERVAL = 6.0
MAX_POINTS = 120

_lock = threading.RLock()
_history: dict[str, deque] = {"linux": deque(maxlen=MAX_POINTS), "windows": deque(maxlen=MAX_POINTS)}
_latest: dict[str, dict[str, Any] | None] = {"linux": None, "windows": None}
_errors: dict[str, str | None] = {"linux": None, "windows": None}
_started = False


def sample_now() -> None:
    for node, loader in (("linux", linux_node.metrics), ("windows", lambda: win.metrics(force=True))):
        try:
            data = loader()
            data["id"] = node
            with _lock:
                _latest[node] = data
                _errors[node] = None
                _history[node].append({
                    "t": int(time.time() * 1000),
                    "cpu": float(data.get("cpu_pct") or 0),
                    "mem": float(data.get("mem_pct") or 0),
                })
        except Exception as exc:
            with _lock:
                _errors[node] = str(exc)[:300]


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
