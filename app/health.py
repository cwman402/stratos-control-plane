"""Scheduled health checks, incident log and optional self-healing restarts."""
from __future__ import annotations

import json
import re
import secrets
import socket
import subprocess
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from . import alerts, audit, config, db

_lock = threading.RLock()
_started = False
_re_expected = re.compile(r"^([1-5]xx|[1-5]\d\d)(,([1-5]xx|[1-5]\d\d))*$")


class HealthError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.message = message
        self.status = status


def _id() -> str:
    return "hc-" + secrets.token_hex(4)


def _parse_iso(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except Exception:
        return None


def insert_default_check(conn, service_id: str, now: str, *, path: str = "/", kind: str = "http",
                         expected_status: str = "2xx", interval_s: int = 15, timeout_s: int = 5,
                         failure_threshold: int = 3, auto_restart: bool = False,
                         restart_cooldown_s: int = 60, enabled: bool = True) -> str:
    """Create a health check row inside an existing transaction."""
    cid = _id()
    conn.execute(
        """INSERT OR IGNORE INTO health_checks
           (id, service_id, kind, path, expected_status, interval_s, timeout_s, failure_threshold, auto_restart,
            restart_cooldown_s, enabled, last_status, created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?)""",
        (cid, service_id, kind, path or "/", expected_status or "2xx", int(interval_s), int(timeout_s),
         int(failure_threshold), 1 if auto_restart else 0, int(restart_cooldown_s), 1 if enabled else 0, now, now),
    )
    row = conn.execute("SELECT id FROM health_checks WHERE service_id = ?", (service_id,)).fetchone()
    return row["id"] if row else cid


def ensure_checks() -> int:
    """Backfill checks for services registered before health monitoring existed."""
    created = 0
    with _lock:
        rows = db.q(
            """SELECT s.id, s.created_at FROM services s LEFT JOIN health_checks h ON h.service_id = s.id WHERE h.id IS NULL"""
        )
        if not rows:
            return 0
        with db.tx() as conn:
            for r in rows:
                insert_default_check(conn, r["id"], r["created_at"])
                created += 1
    return created


_CHECK_SELECT = """
SELECT h.*, s.name AS service_name, s.slug AS service_slug, s.subsystem_id AS subsystem_id,
       s.instance_id AS instance_id, s.target_node AS target_node, s.host_port AS host_port,
       i.name AS instance_name, i.status AS instance_status, sub.name AS subsystem_name
FROM health_checks h
JOIN services s ON s.id = h.service_id
JOIN instances i ON i.id = s.instance_id
JOIN subsystems sub ON sub.id = s.subsystem_id
"""


def _check_dict(row: Any) -> dict:
    return {
        "id": row["id"], "service_id": row["service_id"], "service_name": row["service_name"],
        "service_slug": row["service_slug"], "subsystem_id": row["subsystem_id"],
        "subsystem_name": row["subsystem_name"], "instance_id": row["instance_id"],
        "instance_name": row["instance_name"], "instance_status": row["instance_status"],
        "target_node": row["target_node"], "host_port": int(row["host_port"]),
        "kind": row["kind"], "path": row["path"], "expected_status": row["expected_status"],
        "interval_s": int(row["interval_s"]), "timeout_s": int(row["timeout_s"]),
        "failure_threshold": int(row["failure_threshold"]), "auto_restart": bool(row["auto_restart"]),
        "restart_cooldown_s": int(row["restart_cooldown_s"]), "enabled": bool(row["enabled"]),
        "last_status": row["last_status"], "last_detail": row["last_detail"],
        "last_checked_at": row["last_checked_at"], "last_code": row["last_code"],
        "last_latency_ms": row["last_latency_ms"], "consecutive_failures": int(row["consecutive_failures"]),
        "last_restart_at": row["last_restart_at"], "total_checks": int(row["total_checks"]),
        "total_failures": int(row["total_failures"]), "created_at": row["created_at"], "updated_at": row["updated_at"],
    }


def _row(check_id: str):
    row = db.q1(_CHECK_SELECT + " WHERE h.id = ?", (check_id,))
    if not row:
        raise HealthError("Health check not found", 404)
    return row


def list_checks() -> list[dict]:
    ensure_checks()
    rows = db.q(_CHECK_SELECT + " ORDER BY CASE h.last_status WHEN 'unhealthy' THEN 0 WHEN 'degraded' THEN 1 WHEN 'restarting' THEN 2 WHEN 'paused' THEN 3 ELSE 4 END, s.name")
    return [_check_dict(r) for r in rows]


def get_check(check_id: str) -> dict:
    return _check_dict(_row(check_id))


def _validate_update(data: dict, current: Any) -> dict:
    out = {
        "kind": current["kind"], "path": current["path"], "expected_status": current["expected_status"],
        "interval_s": int(current["interval_s"]), "timeout_s": int(current["timeout_s"]),
        "failure_threshold": int(current["failure_threshold"]), "auto_restart": bool(current["auto_restart"]),
        "restart_cooldown_s": int(current["restart_cooldown_s"]), "enabled": bool(current["enabled"]),
    }
    if "kind" in data and data["kind"] is not None:
        if data["kind"] not in ("http", "tcp"):
            raise HealthError("kind must be 'http' or 'tcp'", 422)
        out["kind"] = data["kind"]
    if "path" in data and data["path"] is not None:
        path = str(data["path"]).strip() or "/"
        if not path.startswith("/") or any(ord(c) < 32 for c in path) or len(path) > 300:
            raise HealthError("HTTP path must start with / and be at most 300 characters", 422)
        out["path"] = path
    if "expected_status" in data and data["expected_status"] is not None:
        exp = str(data["expected_status"]).strip().lower().replace(" ", "")
        if not _re_expected.match(exp):
            raise HealthError("expected_status must look like 2xx, 200, or 2xx,3xx", 422)
        out["expected_status"] = exp
    ranges = {"interval_s": (5, 3600), "timeout_s": (1, 30), "failure_threshold": (1, 20), "restart_cooldown_s": (10, 7200)}
    for key, (lo, hi) in ranges.items():
        if key in data and data[key] is not None:
            try:
                val = int(data[key])
            except (TypeError, ValueError) as exc:
                raise HealthError(f"{key} must be an integer", 422) from exc
            if not (lo <= val <= hi):
                raise HealthError(f"{key} must be between {lo} and {hi}", 422)
            out[key] = val
    for key in ("auto_restart", "enabled"):
        if key in data and data[key] is not None:
            out[key] = bool(data[key])
    return out


def update_check(check_id: str, data: dict, actor: str = "admin") -> dict:
    with _lock:
        row = _row(check_id)
        vals = _validate_update(data, row)
        now = db.utcnow()
        reset_probe = (vals["kind"] != row["kind"] or vals["path"] != row["path"] or vals["expected_status"] != row["expected_status"])
        with db.tx() as conn:
            if reset_probe:
                conn.execute(
                    """UPDATE health_checks SET kind=?, path=?, expected_status=?, interval_s=?, timeout_s=?, failure_threshold=?,
                       auto_restart=?, restart_cooldown_s=?, enabled=?, last_status='pending', last_detail='', last_checked_at=NULL,
                       consecutive_failures=0, updated_at=? WHERE id=?""",
                    (vals["kind"], vals["path"], vals["expected_status"], vals["interval_s"], vals["timeout_s"],
                     vals["failure_threshold"], int(vals["auto_restart"]), vals["restart_cooldown_s"], int(vals["enabled"]), now, check_id),
                )
            else:
                conn.execute(
                    """UPDATE health_checks SET interval_s=?, timeout_s=?, failure_threshold=?, auto_restart=?, restart_cooldown_s=?,
                       enabled=?, updated_at=? WHERE id=?""",
                    (vals["interval_s"], vals["timeout_s"], vals["failure_threshold"], int(vals["auto_restart"]),
                     vals["restart_cooldown_s"], int(vals["enabled"]), now, check_id),
                )
                if not vals["enabled"]:
                    conn.execute("UPDATE health_checks SET last_status='paused', last_detail='Monitoring disabled', consecutive_failures=0 WHERE id=?", (check_id,))
                elif row["last_status"] == "paused":
                    conn.execute("UPDATE health_checks SET last_status='pending', last_detail='', last_checked_at=NULL, consecutive_failures=0 WHERE id=?", (check_id,))
                if "interval_s" in data:
                    conn.execute("UPDATE health_checks SET last_checked_at=NULL WHERE id=? AND enabled=1", (check_id,))
    desc = f"{vals['kind'].upper()} {vals['path'] if vals['kind'] == 'http' else 'tcp'} · every {vals['interval_s']}s · threshold {vals['failure_threshold']} · auto-restart {'on' if vals['auto_restart'] else 'off'} · {'enabled' if vals['enabled'] else 'disabled'}"
    audit.log_event("health.update", f"{row['service_name']} ({row['id']})", "ok", desc, row["subsystem_id"], actor)
    return get_check(check_id)


def list_incidents(limit: int = 100) -> list[dict]:
    limit = max(1, min(int(limit), 500))
    rows = db.q("SELECT * FROM incidents ORDER BY id DESC LIMIT ?", (limit,))
    return [{
        "id": r["id"], "ts": r["ts"], "service_id": r["service_id"], "service_name": r["service_name"],
        "subsystem_id": r["subsystem_id"], "instance_id": r["instance_id"], "kind": r["kind"], "detail": r["detail"],
    } for r in rows]


def _incident(service: Any, kind: str, detail: str) -> None:
    try:
        with db.tx() as conn:
            conn.execute(
                "INSERT INTO incidents (ts, service_id, service_name, subsystem_id, instance_id, kind, detail) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (db.utcnow(), service["id"], service["name"], service["subsystem_id"], service["instance_id"], kind, detail[:500]),
            )
    except Exception:
        pass


def _expected(code: int, expr: str) -> bool:
    if not code:
        return False
    s = str(int(code))
    for part in str(expr or "2xx").lower().split(","):
        part = part.strip()
        if not part:
            continue
        if part.endswith("xx") and len(part) == 3 and s[0] == part[0]:
            return True
        if part == s:
            return True
    return False


def _probe(check: Any, service: Any) -> tuple[bool, int, float, str]:
    """Run a single HTTP or TCP probe from the Linux node to the target."""
    from . import cloud  # local import avoids a module cycle
    host = cloud.windows_host_ip() if service["target_node"] == "windows" else "127.0.0.1"
    port = int(service["host_port"])
    timeout = int(check["timeout_s"])
    if check["kind"] == "tcp":
        t0 = time.perf_counter()
        try:
            with socket.create_connection((host, port), timeout=timeout):
                pass
            ms = round((time.perf_counter() - t0) * 1000, 1)
            return True, 0, ms, f"TCP {host}:{port} connected"
        except Exception as exc:
            ms = round((time.perf_counter() - t0) * 1000, 1)
            detail = "Connection refused" if isinstance(exc, ConnectionRefusedError) else (str(exc) or exc.__class__.__name__)
            return False, 0, ms, f"TCP connect failed: {detail}"[:200]
    path = str(check["path"] or "/")
    if not path.startswith("/"):
        path = "/" + path
    url = f"http://{host}:{port}{path}"
    t0 = time.perf_counter()
    try:
        proc = subprocess.run(
            ["curl", "-sS", "-o", "/dev/null", "-w", "%{http_code}", "--max-time", str(timeout), url],
            capture_output=True, text=True, timeout=timeout + 3, encoding="utf-8", errors="replace",
        )
    except subprocess.TimeoutExpired:
        return False, 0, float(timeout * 1000), f"Timed out after {timeout}s"
    except FileNotFoundError:
        import urllib.error
        import urllib.request
        try:
            with urllib.request.urlopen(url, timeout=timeout) as resp:
                code = resp.status
            ms = round((time.perf_counter() - t0) * 1000, 1)
            return _expected(code, check["expected_status"]), code, ms, f"HTTP {code}"
        except urllib.error.HTTPError as exc:
            code = exc.code
            ms = round((time.perf_counter() - t0) * 1000, 1)
            return _expected(code, check["expected_status"]), code, ms, f"HTTP {code}"
        except Exception as exc:
            ms = round((time.perf_counter() - t0) * 1000, 1)
            return False, 0, ms, str(exc)[:200]
    ms = round((time.perf_counter() - t0) * 1000, 1)
    if proc.returncode != 0:
        detail = (proc.stderr or "").strip() or "Connection failed"
        low = detail.lower()
        if "refused" in low or "could not connect" in low:
            detail = f"Connection refused on port {port}"
        elif "timed out" in low:
            detail = f"Timed out after {timeout}s"
        elif "resolve" in low:
            detail = "DNS lookup failed"
        return False, 0, ms, detail[:200]
    try:
        code = int((proc.stdout or "0").strip().split()[0])
    except Exception:
        code = 0
    ok = _expected(code, check["expected_status"])
    return ok, code, ms, f"HTTP {code}" + ("" if ok else f" (expected {check['expected_status']})")


def _seconds_since(iso: str | None) -> float:
    d = _parse_iso(iso)
    if not d:
        return 1e9
    return (datetime.now(timezone.utc) - d).total_seconds()


def _attempt_restart(check: Any, service: Any, reason: str) -> None:
    from . import cloud  # local import
    now = db.utcnow()
    with db.tx() as conn:
        conn.execute("UPDATE health_checks SET last_restart_at = ?, updated_at = ? WHERE id = ?", (now, now, check["id"]))
    audit.log_event("health.auto_restart", f"{service['name']} ({service['instance_name']})", "ok",
                    f"Health check failed {reason}; restarting instance", service["subsystem_id"], "stratos-health")
    try:
        cloud.instance_action(service["instance_id"], "restart", "stratos-health")
        _incident(service, "auto.restart", f"Auto-restarted instance '{service['instance_name']}' after health check failure ({reason})")
        with db.tx() as conn:
            conn.execute(
                "UPDATE health_checks SET consecutive_failures = 0, last_status = 'restarting', last_detail = ?, updated_at = ? WHERE id = ?",
                ("Instance auto-restarted — waiting for the next probe", db.utcnow(), check["id"]),
            )
        alerts.dispatch("auto.restart", f"Stratos auto-restarted {service['name']}",
                        f"Service '{service['name']}' ({service['instance_name']} on {service['target_node']}) failed its health check and Stratos restarted the instance.\nReason: {reason}")
    except Exception as exc:
        _incident(service, "auto.restart_failed", f"Auto-restart failed: {exc}"[:450])
        with db.tx() as conn:
            conn.execute("UPDATE health_checks SET last_status = 'unhealthy', last_detail = ?, updated_at = ? WHERE id = ?",
                         (f"Auto-restart failed: {str(exc)[:180]}", db.utcnow(), check["id"]))
        audit.log_event("health.auto_restart", f"{service['name']} ({service['instance_name']})", "error", str(exc)[:400], service["subsystem_id"], "stratos-health")
        alerts.dispatch("auto.restart", f"Stratos failed to auto-restart {service['name']}", f"Reason: {reason}\nRestart error: {exc}")


def _execute_check(row: Any) -> dict:
    """Probe once and update state/incidents/alerts/auto-restart. Safe to call from worker or API."""
    service = db.q1(
        """SELECT s.*, i.name AS instance_name, i.status AS instance_status, sub.name AS subsystem_name
           FROM services s JOIN instances i ON i.id = s.instance_id JOIN subsystems sub ON sub.id = s.subsystem_id
           WHERE s.id = ?""",
        (row["service_id"],),
    )
    if not service:
        return _check_dict(row)
    now = db.utcnow()
    # Pause only for an intentional stop. Crashed containers/processes ('exited', 'failed', 'missing')
    # still get probed so self-healing can bring them back.
    if service["instance_status"] in ("stopped", "provisioning"):
        with db.tx() as conn:
            conn.execute(
                """UPDATE health_checks SET last_status='paused', last_detail=?, last_checked_at=?, last_code=0,
                   last_latency_ms=0, consecutive_failures=0, updated_at=? WHERE id=?""",
                (f"Instance '{service['instance_name']}' is {service['instance_status']} — monitoring paused", now, now, row["id"]),
            )
        return _check_dict(db.q1(_CHECK_SELECT + " WHERE h.id = ?", (row["id"],)))

    ok, code, ms, detail = _probe(row, service)
    prev_status = row["last_status"]
    prev_consecutive = int(row["consecutive_failures"] or 0)
    threshold = int(row["failure_threshold"])
    new_consecutive = 0 if ok else prev_consecutive + 1
    last_status = "healthy" if ok else ("unhealthy" if new_consecutive >= threshold else "degraded")
    with db.tx() as conn:
        conn.execute(
            """UPDATE health_checks SET last_status=?, last_detail=?, last_checked_at=?, last_code=?, last_latency_ms=?,
               consecutive_failures=?, total_checks=total_checks+1, total_failures=total_failures+?, updated_at=? WHERE id=?""",
            (last_status, detail, now, int(code), float(ms), new_consecutive, 0 if ok else 1, now, row["id"]),
        )

    label = f"{service['name']} ({service['instance_name']} · {service['target_node']})"
    if ok:
        if prev_status in ("unhealthy", "restarting"):
            _incident(service, "service.recovered", f"Recovered: {detail} in {ms:g} ms after {prev_status} state")
            audit.log_event("health.recovered", label, "ok", f"{detail} · {ms:g} ms", service["subsystem_id"], "stratos-health")
            alerts.dispatch("service.recovered", f"Stratos: {service['name']} recovered",
                            f"Service '{service['name']}' ({service['instance_name']}) is healthy again.\nProbe: {detail} · {ms:g} ms")
        return _check_dict(db.q1(_CHECK_SELECT + " WHERE h.id = ?", (row["id"],)))

    # Failure path
    if new_consecutive == threshold:
        msg = f"{threshold} consecutive failed probes · last: {detail}"
        _incident(service, "service.down", msg)
        audit.log_event("health.down", label, "error", msg, service["subsystem_id"], "stratos-health")
        alerts.dispatch("service.down", f"Stratos: {service['name']} is DOWN",
                        f"Service '{service['name']}' ({service['instance_name']} on {service['target_node']}) failed {threshold} consecutive health checks.\nLast probe: {detail}\nEndpoint: {service['target_node']} port {service['host_port']}")
    if row["auto_restart"] and new_consecutive >= threshold:
        cooldown = int(row["restart_cooldown_s"] or 60)
        if _seconds_since(row["last_restart_at"]) >= cooldown:
            _attempt_restart(row, service, detail)
    return _check_dict(db.q1(_CHECK_SELECT + " WHERE h.id = ?", (row["id"],)))


def run_check_now(check_id: str, actor: str = "admin") -> dict:
    with _lock:
        row = _row(check_id)
    if not row["enabled"]:
        raise HealthError("Health check is disabled — enable it before running.", 400)
    res = _execute_check(row)
    audit.log_event("health.run", f"{row['service_name']} ({row['id']})", "ok" if res["last_status"] == "healthy" else "error", res["last_detail"] or res["last_status"], row["subsystem_id"], actor)
    return res


def _loop() -> None:
    ensure_checks()
    last_backfill = time.time()
    while True:
        try:
            time.sleep(2.0)
            if time.time() - last_backfill > 30:
                ensure_checks()
                last_backfill = time.time()
            now_utc = datetime.now(timezone.utc)
            rows = db.q(_CHECK_SELECT + " WHERE h.enabled = 1")
            for row in rows:
                last = _parse_iso(row["last_checked_at"])
                if last is not None and (now_utc - last).total_seconds() < max(3, int(row["interval_s"])):
                    continue
                try:
                    with _lock:
                        # Re-read under the lock so a config edit/disable is respected mid-cycle.
                        fresh = db.q1(_CHECK_SELECT + " WHERE h.id = ?", (row["id"],))
                        if not fresh or not fresh["enabled"]:
                            continue
                        _execute_check(fresh)
                except Exception:
                    continue
        except Exception:
            continue


def start() -> None:
    global _started
    with _lock:
        if _started:
            return
        _started = True
    try:
        ensure_checks()
    except Exception:
        pass
    threading.Thread(target=_loop, name="stratos-health", daemon=True).start()
