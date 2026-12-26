"""Prometheus text exposition for Stratos (no third-party client needed)."""
from __future__ import annotations

import json
import time
from typing import Iterable

from . import config, db, metrics_hub

_START = time.time()


def _esc(value: object) -> str:
    return str(value).replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


class _Writer:
    def __init__(self) -> None:
        self.lines: list[str] = []

    def metric(self, name: str, help_text: str, mtype: str, samples: Iterable[tuple[dict[str, object] | None, float | int]]) -> None:
        rows = list(samples)
        if not rows:
            return
        self.lines.append(f"# HELP {name} {help_text}")
        self.lines.append(f"# TYPE {name} {mtype}")
        for labels, value in rows:
            if labels:
                lab = ",".join(f'{k}="{_esc(v)}"' for k, v in labels.items())
                self.lines.append(f"{name}{{{lab}}} {value}")
            else:
                self.lines.append(f"{name} {value}")


def _num(v: object) -> float:
    try:
        x = float(v)
        return x if x == x else 0.0
    except Exception:
        return 0.0


def render_metrics() -> str:
    w = _Writer()
    w.metric("stratos_info", "Stratos build information", "gauge", [({"version": config.VERSION}, 1)])
    w.metric("stratos_up", "Always 1 while the control plane is serving metrics", "gauge", [(None, 1)])
    w.metric("stratos_uptime_seconds", "Seconds since this Stratos process started", "gauge", [(None, round(time.time() - _START, 1))])

    # ---- nodes -----------------------------------------------------------
    nodes = metrics_hub.all_nodes()
    online = [({"node": n.get("id")}, 1 if n.get("online") else 0) for n in nodes]
    w.metric("stratos_node_online", "1 when the node is reporting telemetry", "gauge", online)
    w.metric("stratos_node_cpu_percent", "Node CPU usage percentage", "gauge",
             [({"node": n.get("id")}, _num(n.get("cpu_pct"))) for n in nodes if n.get("online")])
    w.metric("stratos_node_memory_percent", "Node memory usage percentage", "gauge",
             [({"node": n.get("id")}, _num(n.get("mem_pct"))) for n in nodes if n.get("online")])
    w.metric("stratos_node_memory_used_bytes", "Node used memory in bytes", "gauge",
             [({"node": n.get("id")}, int(_num(n.get("mem_used_mb")) * 1024 * 1024)) for n in nodes if n.get("online")])
    w.metric("stratos_node_disk_percent", "Node root/primary disk usage percentage", "gauge",
             [({"node": n.get("id")}, _num(n.get("disk_pct"))) for n in nodes if n.get("online")])
    w.metric("stratos_node_disk_used_bytes", "Node primary disk used bytes", "gauge",
             [({"node": n.get("id")}, int(_num(n.get("disk_used_gb")) * 1024 ** 3)) for n in nodes if n.get("online")])
    w.metric("stratos_node_uptime_seconds", "Node uptime", "gauge",
             [({"node": n.get("id")}, _num(n.get("uptime_s"))) for n in nodes if n.get("online")])
    w.metric("stratos_node_processes", "Processes reported by the node", "gauge",
             [({"node": n.get("id")}, _num(n.get("processes"))) for n in nodes if n.get("online")])
    w.metric("stratos_node_cpu_count", "Logical CPU count", "gauge",
             [({"node": n.get("id")}, _num(n.get("cpu_count"))) for n in nodes if n.get("online")])
    w.metric("stratos_node_services_running", "Running Windows services (Windows node only)", "gauge",
             [({"node": n.get("id")}, _num(n.get("services_running"))) for n in nodes if n.get("id") == "windows" and n.get("online")])
    fs_total, fs_used, fs_free, fs_pct = [], [], [], []
    for n in nodes:
        if not n.get("online"):
            continue
        for d in n.get("disks") or []:
            labels = {
                "node": n.get("id") or "",
                "disk": d.get("name") or d.get("mount") or "",
                "mount": d.get("mount") or "",
                "fs": d.get("fs") or "",
            }
            total = _num(d.get("total_gb")) * 1024 ** 3
            used = _num(d.get("used_gb")) * 1024 ** 3
            free = _num(d.get("free_gb")) * 1024 ** 3
            fs_total.append((labels, int(total)))
            fs_used.append((labels, int(used)))
            fs_free.append((labels, int(free)))
            fs_pct.append((labels, _num(d.get("pct"))))
    w.metric("stratos_node_filesystem_total_bytes", "Filesystem total capacity in bytes", "gauge", fs_total)
    w.metric("stratos_node_filesystem_used_bytes", "Filesystem used bytes", "gauge", fs_used)
    w.metric("stratos_node_filesystem_free_bytes", "Filesystem free bytes", "gauge", fs_free)
    w.metric("stratos_node_filesystem_used_percent", "Filesystem used percentage", "gauge", fs_pct)

    # ---- subsystems / quotas --------------------------------------------
    subs = db.q("SELECT * FROM subsystems")
    w.metric("stratos_subsystems_total", "Number of subsystems", "gauge", [(None, len(subs))])
    rows = db.q(
        """SELECT subsystem_id, COUNT(*) AS n, COALESCE(SUM(cpu), 0) AS vcpu, COALESCE(SUM(memory_mb), 0) AS mem
           FROM instances GROUP BY subsystem_id"""
    )
    usage = {r["subsystem_id"]: r for r in rows}
    vol_rows = {r["subsystem_id"]: int(r["n"]) for r in db.q("SELECT subsystem_id, COUNT(*) AS n FROM volumes GROUP BY subsystem_id")}
    svc_rows = {r["subsystem_id"]: int(r["n"]) for r in db.q("SELECT subsystem_id, COUNT(*) AS n FROM services GROUP BY subsystem_id")}
    w.metric("stratos_subsystem_instances_used", "Instances allocated in a subsystem", "gauge",
             [({"subsystem": s["id"], "name": s["name"]}, int(usage[s["id"]]["n"]) if s["id"] in usage else 0) for s in subs])
    w.metric("stratos_subsystem_vcpu_used", "vCPU allocated in a subsystem", "gauge",
             [({"subsystem": s["id"], "name": s["name"]}, _num(usage[s["id"]]["vcpu"]) if s["id"] in usage else 0) for s in subs])
    w.metric("stratos_subsystem_memory_used_mb", "Memory MB allocated in a subsystem", "gauge",
             [({"subsystem": s["id"], "name": s["name"]}, _num(usage[s["id"]]["mem"]) if s["id"] in usage else 0) for s in subs])
    w.metric("stratos_subsystem_vcpu_quota", "vCPU quota per subsystem", "gauge",
             [({"subsystem": s["id"], "name": s["name"]}, _num(s["quota_vcpu"])) for s in subs])
    w.metric("stratos_subsystem_memory_quota_mb", "Memory MB quota per subsystem", "gauge",
             [({"subsystem": s["id"], "name": s["name"]}, _num(s["quota_memory_mb"])) for s in subs])
    w.metric("stratos_subsystem_volumes_used", "Volumes in a subsystem", "gauge",
             [({"subsystem": s["id"], "name": s["name"]}, vol_rows.get(s["id"], 0)) for s in subs])
    w.metric("stratos_subsystem_services", "Gateway services in a subsystem", "gauge",
             [({"subsystem": s["id"], "name": s["name"]}, svc_rows.get(s["id"], 0)) for s in subs])

    # ---- instances / services -------------------------------------------
    inst_rows = db.q("SELECT node, status, COUNT(*) AS n FROM instances GROUP BY node, status")
    w.metric("stratos_instances", "Managed instances by node and status", "gauge",
             [({"node": r["node"], "status": r["status"]}, int(r["n"])) for r in inst_rows])
    w.metric("stratos_instances_total", "Total managed instances", "gauge",
             [(None, sum(int(r["n"]) for r in inst_rows))])
    svcs = db.q("SELECT s.target_node, s.checks_json FROM services s")
    reachable = 0
    by_node = {"linux": 0, "windows": 0}
    for r in svcs:
        try:
            checks = json.loads(r["checks_json"] or "{}")
        except Exception:
            checks = {}
        if any(isinstance(v, dict) and v.get("ok") for v in checks.values()):
            reachable += 1
            by_node[r["target_node"]] = by_node.get(r["target_node"], 0) + 1
    w.metric("stratos_services_total", "Registered gateway services", "gauge", [(None, len(svcs))])
    w.metric("stratos_services_reachable", "Gateway services reachable from at least one node", "gauge", [(None, reachable)])
    w.metric("stratos_services_reachable_by_target", "Reachable services by target node", "gauge",
             [({"node": k}, v) for k, v in by_node.items()])

    # ---- health checks / incidents --------------------------------------
    checks = db.q(
        """SELECT h.*, s.name AS service_name, s.target_node, s.subsystem_id FROM health_checks h
           JOIN services s ON s.id = h.service_id"""
    )
    healthy = [({"service": c["service_name"], "node": c["target_node"], "subsystem": c["subsystem_id"]},
                1 if (c["enabled"] and c["last_status"] == "healthy") else 0) for c in checks]
    w.metric("stratos_health_check_healthy", "1 when the health check is enabled and its last probe was healthy", "gauge", healthy)
    w.metric("stratos_health_check_consecutive_failures", "Consecutive failed probes per health check", "gauge",
             [({"service": c["service_name"], "node": c["target_node"], "subsystem": c["subsystem_id"]}, int(c["consecutive_failures"] or 0)) for c in checks])
    w.metric("stratos_health_check_last_latency_ms", "Latency of the last health probe in milliseconds", "gauge",
             [({"service": c["service_name"], "node": c["target_node"], "subsystem": c["subsystem_id"]}, _num(c["last_latency_ms"])) for c in checks if c["last_checked_at"] and c["last_latency_ms"] is not None])
    w.metric("stratos_health_checks_total", "Health checks by last status", "gauge",
             [({"status": st}, int(n)) for st, n in _group(checks, lambda c: c["last_status"] or "pending")])
    w.metric("stratos_health_auto_restart_enabled", "Enabled health checks with auto-restart armed", "gauge",
             [(None, sum(1 for c in checks if c["enabled"] and c["auto_restart"]))])
    inc = db.q("SELECT COUNT(*) AS n, MAX(ts) AS latest FROM incidents")
    w.metric("stratos_incidents_total", "Incidents recorded (retained history)", "gauge", [(None, int(inc[0]["n"]) if inc else 0)])
    if inc and inc[0]["latest"]:
        w.metric("stratos_incident_latest_timestamp_seconds", "Timestamp of the latest incident", "gauge", [(None, _iso_epoch(inc[0]["latest"]))])

    # ---- jobs / backups / builds ----------------------------------------
    jobs = db.q("SELECT * FROM scheduled_jobs")
    w.metric("stratos_jobs_total", "Scheduled jobs", "gauge", [(None, len(jobs))])
    w.metric("stratos_jobs_enabled", "Enabled scheduled jobs", "gauge", [(None, sum(1 for j in jobs if j["enabled"]))])
    w.metric("stratos_job_last_run_success", "1 if the job's last run succeeded, 0 if it failed", "gauge",
             [({"job": j["name"], "type": j["job_type"]}, 1 if j["last_status"] == "ok" else 0) for j in jobs if j["last_status"]])
    w.metric("stratos_job_last_run_timestamp_seconds", "Unix timestamp of the last job run", "gauge",
             [({"job": j["name"], "type": j["job_type"]}, _iso_epoch(j["last_run_at"])) for j in jobs if j["last_run_at"]])
    runs = db.q("SELECT status, COUNT(*) AS n FROM job_runs GROUP BY status")
    w.metric("stratos_job_runs_total", "Recorded job runs by status", "gauge",
             [({"status": r["status"]}, int(r["n"])) for r in runs])
    bks = db.q("SELECT node, COUNT(*) AS n, COALESCE(SUM(size_bytes), 0) AS bytes, MAX(created_at) AS latest FROM backups GROUP BY node")
    w.metric("stratos_backups_total", "Stored backups", "gauge", [(None, sum(int(r["n"]) for r in bks))])
    w.metric("stratos_backups_bytes", "Total bytes of stored backup archives", "gauge", [(None, sum(int(r["bytes"]) for r in bks))])
    w.metric("stratos_backups_by_node", "Stored backups by node", "gauge", [({"node": r["node"]}, int(r["n"])) for r in bks])
    latest_bk = db.q1("SELECT MAX(created_at) AS latest FROM backups")
    if latest_bk and latest_bk["latest"]:
        w.metric("stratos_backup_latest_timestamp_seconds", "Timestamp of the newest backup", "gauge", [(None, _iso_epoch(latest_bk["latest"]))])
    builds = db.q("SELECT * FROM builds")
    w.metric("stratos_build_success", "1 if the build's last run succeeded", "gauge",
             [({"build": b["name"]}, 1 if b["status"] == "succeeded" else 0) for b in builds if b["status"] in ("succeeded", "failed")])
    w.metric("stratos_build_info", "Build target information", "gauge",
             [({"build": b["name"], "image": b["image_ref"] or "", "commit": (b["commit_sha"] or "")[:12]}, 1) for b in builds])
    w.metric("stratos_build_last_timestamp_seconds", "Timestamp of the last build attempt", "gauge",
             [({"build": b["name"]}, _iso_epoch(b["last_build_at"])) for b in builds if b["last_build_at"]])

    # ---- deployments / alerts / logs ------------------------------------
    deps = db.q("SELECT status, COUNT(*) AS n FROM deployments GROUP BY status")
    w.metric("stratos_deployments_total", "Deployments by status", "gauge", [({"status": d["status"]}, int(d["n"])) for d in deps])
    alerts_rows = db.q("SELECT status, COUNT(*) AS n FROM alert_deliveries GROUP BY status")
    w.metric("stratos_alert_deliveries_total", "Alert delivery attempts by status", "gauge", [({"status": a["status"]}, int(a["n"])) for a in alerts_rows])
    chans = db.q("SELECT COUNT(*) AS n, COALESCE(SUM(enabled), 0) AS en FROM alert_channels")
    w.metric("stratos_alert_channels", "Configured alert channels", "gauge", [(None, int(chans[0]["n"]) if chans else 0)])
    w.metric("stratos_alert_channels_enabled", "Enabled alert channels", "gauge", [(None, int(chans[0]["en"]) if chans else 0)])
    logs = db.q1("SELECT COUNT(*) AS n, MAX(ts) AS latest FROM log_entries")
    w.metric("stratos_log_entries_total", "Indexed log lines", "gauge", [(None, int(logs["n"]) if logs else 0)])
    if logs and logs["latest"]:
        w.metric("stratos_log_latest_timestamp_seconds", "Timestamp of the latest indexed log line", "gauge", [(None, _iso_epoch(logs["latest"]))])
    return "\n".join(w.lines) + "\n"


def _group(rows: list, key) -> list[tuple[str, int]]:
    out: dict[str, int] = {}
    for r in rows:
        k = str(key(r))
        out[k] = out.get(k, 0) + 1
    return list(out.items())


def _iso_epoch(value: str | None) -> float:
    if not value:
        return 0.0
    try:
        from datetime import datetime, timezone
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except Exception:
        return 0.0
