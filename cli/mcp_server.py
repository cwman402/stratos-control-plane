#!/usr/bin/env python3
"""Stratos MCP server (stdio JSON-RPC, stdlib only).

Configure in an MCP client (Claude Desktop / OpenCode / Cursor etc.):
  command: python3
  args:    ["/path/to/stratos-control-plane/cli/mcp_server.py"]
  env:     STRATOS_URL=http://127.0.0.1:8080
           STRATOS_USERNAME=admin
           STRATOS_PASSWORD_FILE=/path/to/stratos/data/admin-password.txt
           (or STRATOS_PASSWORD)

The server logs only to stderr; stdout is reserved for JSON-RPC messages.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
from stratos_client import StratosClient, StratosError  # noqa: E402

VERSION = "1.0.0"
SUPPORTED_PROTOCOLS = ("2025-06-18", "2025-03-26", "2024-11-05")
_client: StratosClient | None = None


def client() -> StratosClient:
    global _client
    if _client is None:
        _client = StratosClient()
    return _client


def _resolve_subsystem(c: StratosClient, value: str) -> str:
    if value.startswith("sub-"):
        return value
    for s in c.get("/api/subsystems").get("subsystems", []):
        if s["name"] == value or s["id"] == value:
            return s["id"]
    raise StratosError(f"Subsystem not found: {value}")


def _obj(props: dict | None = None, required: list[str] | None = None) -> dict:
    return {"type": "object", "properties": props or {}, "required": required or [], "additionalProperties": False}


S = {"type": "string"}
I = {"type": "integer"}
N = {"type": "number"}
B = {"type": "boolean"}
SA = {"type": "array", "items": {"type": "string"}}
OA = {"type": "object", "additionalProperties": {"type": "string"}}


def _tool(name: str, description: str, schema: dict, fn: Callable[[StratosClient, dict], Any]) -> dict:
    return {"name": name, "description": description, "inputSchema": schema, "_fn": fn}


def t_overview(c: StratosClient, a: dict) -> Any:
    ov = c.get("/api/overview")
    return {
        "counts": ov.get("counts"),
        "nodes": [{k: n.get(k) for k in ("id", "online", "cpu_pct", "mem_pct", "disk_pct", "uptime_s", "processes")} for n in ov.get("nodes", [])],
        "subsystems": [{"id": s["id"], "name": s["name"], "usage": s.get("usage"),
                        "quota_vcpu": s.get("quota_vcpu"), "quota_memory_mb": s.get("quota_memory_mb")} for s in ov.get("subsystems", [])],
        "instances": [{k: i.get(k) for k in ("id", "name", "node", "status", "subsystem_id", "host_port", "service_slug")} for i in ov.get("instances", [])],
        "services": [{k: s.get(k) for k in ("id", "name", "subsystem_id", "target_node", "host_port", "gateway_path", "instance_status")}
                     | {"reachable": any(v.get("ok") for v in (s.get("checks") or {}).values())} for s in ov.get("services", [])],
    }


def t_list_subsystems(c: StratosClient, a: dict) -> Any:
    return c.get("/api/subsystems")


def t_list_instances(c: StratosClient, a: dict) -> Any:
    data = c.get("/api/instances").get("instances", [])
    if a.get("subsystem"):
        sid = _resolve_subsystem(c, a["subsystem"])
        data = [i for i in data if i["subsystem_id"] == sid]
    keys = ("id", "name", "subsystem_id", "subsystem_name", "node", "status", "status_detail", "image", "template",
            "host_port", "cpu", "memory_mb", "service_id", "service_slug")
    return {"instances": [{k: i.get(k) for k in keys} for i in data]}


def t_list_services(c: StratosClient, a: dict) -> Any:
    return c.get("/api/services")


def t_test_service(c: StratosClient, a: dict) -> Any:
    sid = c.resolve_service(a["service"])
    return c.post(f"/api/services/{sid}/test", {"source": "both"})


def t_instance_logs(c: StratosClient, a: dict) -> Any:
    iid = c.resolve_instance(a["instance"])
    return c.get(f"/api/instances/{iid}/logs", {"tail": int(a.get("tail") or 200)})


def t_search_logs(c: StratosClient, a: dict) -> Any:
    return c.get("/api/logs/search", {"q": a.get("query") or "", "node": a.get("node"), "source": a.get("source"),
                                     "limit": int(a.get("limit") or 100), "minutes": int(a.get("minutes") or 1440)})


def t_launch_instance(c: StratosClient, a: dict) -> Any:
    payload = {"subsystem_id": _resolve_subsystem(c, a["subsystem"]), "name": a["name"], "node": a.get("node") or "linux",
               "cpu": float(a.get("cpu") or 0.25), "memory_mb": int(a.get("memory_mb") or 256),
               "publish_service": bool(a.get("publish_service") or False)}
    for k in ("image", "command", "template", "port", "volume_id", "mount_path"):
        if a.get(k) is not None:
            payload[k] = a[k]
    if a.get("env"):
        payload["env"] = a["env"]
    if a.get("secret_ids"):
        payload["secret_ids"] = a["secret_ids"]
    return c.post("/api/instances", payload)


def t_list_blueprints(c: StratosClient, a: dict) -> Any:
    return c.get("/api/blueprints")


def t_deploy_blueprint(c: StratosClient, a: dict) -> Any:
    bp = c.resolve_blueprint(a["blueprint"])
    payload = {"subsystem_name": a["subsystem_name"]}
    if a.get("description"):
        payload["description"] = a["description"]
    return c.post(f"/api/blueprints/{bp}/deploy", payload)


def t_list_deployments(c: StratosClient, a: dict) -> Any:
    return c.get("/api/deployments", {"limit": int(a.get("limit") or 30)})


def t_rollback_deployment(c: StratosClient, a: dict) -> Any:
    return c.post(f"/api/deployments/{a['deployment_id']}/rollback")


def t_health_summary(c: StratosClient, a: dict) -> Any:
    checks = c.get("/api/health/checks").get("checks", [])
    incidents = c.get("/api/health/incidents", {"limit": 20}).get("incidents", [])
    keys = ("id", "service_name", "instance_name", "subsystem_id", "target_node", "kind", "enabled", "last_status", "last_detail",
            "consecutive_failures", "failure_threshold", "auto_restart", "last_checked_at", "last_latency_ms")
    return {"summary": {"total": len(checks), "healthy": sum(1 for h in checks if h.get("last_status") == "healthy"),
                        "failing": sum(1 for h in checks if h.get("last_status") in ("unhealthy", "degraded")),
                        "paused": sum(1 for h in checks if h.get("last_status") == "paused")},
            "checks": [{k: h.get(k) for k in keys} for h in checks], "recent_incidents": incidents[:20]}


def t_run_health_check(c: StratosClient, a: dict) -> Any:
    return c.post(f"/api/health/checks/{a['check_id']}/run")


def t_list_jobs(c: StratosClient, a: dict) -> Any:
    return c.get("/api/jobs")


def t_run_job(c: StratosClient, a: dict) -> Any:
    jid = c.resolve_job(a["job"])
    return c.post(f"/api/jobs/{jid}/run")


def t_list_backups(c: StratosClient, a: dict) -> Any:
    return c.get("/api/backups")


def t_backup_volume(c: StratosClient, a: dict) -> Any:
    vid = c.resolve_volume(a["volume"])
    return c.post(f"/api/volumes/{vid}/backup")


def t_list_builds(c: StratosClient, a: dict) -> Any:
    return c.get("/api/builds")


def t_start_build(c: StratosClient, a: dict) -> Any:
    bid = c.resolve_build(a["build"])
    res = c.post(f"/api/builds/{bid}/build")
    if a.get("wait"):
        deadline = time.time() + min(max(int(a.get("timeout_s") or 180), 10), 600)
        while time.time() < deadline:
            time.sleep(2)
            cur = c.get(f"/api/builds/{bid}")
            if cur.get("status") in ("succeeded", "failed") and not cur.get("active"):
                return cur
        cur = c.get(f"/api/builds/{bid}")
        cur["_note"] = "Build still running; call list_builds or start_build again to check."
        return cur
    return res


def t_get_metrics(c: StratosClient, a: dict) -> Any:
    text = c.request("GET", "/metrics", raw_text=True)
    if a.get("name_filter"):
        nf = str(a["name_filter"])
        lines = [ln for ln in text.splitlines() if nf in ln]
        return "\n".join(lines)
    return text


def t_access_status(c: StratosClient, a: dict) -> Any:
    return c.get("/api/access/status")


def t_list_volumes(c: StratosClient, a: dict) -> Any:
    return c.get("/api/volumes")


def t_auth_providers(c: StratosClient, a: dict) -> Any:
    return c.get("/api/auth/providers")


TOOLS = [
    _tool("stratos_overview", "High-level status of nodes, counts, subsystems, instances and services.", _obj(), t_overview),
    _tool("list_subsystems", "List subsystems with quotas and current usage.", _obj(), t_list_subsystems),
    _tool("list_instances", "List managed Linux containers and Windows processes.", _obj({"subsystem": {**S, "description": "Subsystem id or name"}}), t_list_instances),
    _tool("list_services", "List gateway services and their last reachability checks.", _obj(), t_list_services),
    _tool("test_service", "Probe a service from both Linux and Windows through the gateway targets.", _obj({"service": {**S, "description": "Service id, name or slug"}}, ["service"]), t_test_service),
    _tool("get_instance_logs", "Fetch live logs from a managed instance (container logs or Windows process logs).",
          _obj({"instance": {**S, "description": "Instance id or name"}, "tail": {**I, "minimum": 1, "maximum": 2000}}, ["instance"]), t_instance_logs),
    _tool("search_logs", "Search indexed workload logs (Docker containers, Windows processes, build logs) stored by Stratos.",
          _obj({"query": S, "node": {"type": "string", "enum": ["linux", "windows"]}, "source": S, "limit": {**I, "minimum": 1, "maximum": 300}, "minutes": {**I, "minimum": 1, "maximum": 10080}}), t_search_logs),
    _tool("launch_instance", "Launch a Linux container or supervised Windows process inside a subsystem. Use interactions with quota limits.",
          _obj({"subsystem": {**S, "description": "Subsystem id or name"}, "name": S, "node": {"type": "string", "enum": ["linux", "windows"]},
                "image": S, "command": S, "template": S, "port": {**I, "minimum": 1, "maximum": 65535}, "publish_service": B,
                "cpu": N, "memory_mb": I, "env": OA, "secret_ids": SA,
                "volume_id": {**S, "description": "Optional volume id in the same subsystem (Linux, Windows or shared drive volume)"},
                "mount_path": {**S, "description": "Mount path inside a Linux container (default /data)"}}, ["subsystem", "name"]), t_launch_instance),
    _tool("list_blueprints", "List built-in and custom blueprints.", _obj(), t_list_blueprints),
    _tool("deploy_blueprint", "Deploy a blueprint as a brand-new subsystem. Returns the deployment and the new subsystem API key (shown once).",
          _obj({"blueprint": {**S, "description": "Blueprint id or name"}, "subsystem_name": S, "description": S}, ["blueprint", "subsystem_name"]), t_deploy_blueprint),
    _tool("list_deployments", "List deployment history with status and stored results.", _obj({"limit": {**I, "minimum": 1, "maximum": 60}}), t_list_deployments),
    _tool("rollback_deployment", "Tear down a deployment's subsystem and recreate it from the stored definition. Destructive: runtime data since the deploy is lost.",
          _obj({"deployment_id": S}, ["deployment_id"]), t_rollback_deployment),
    _tool("health_summary", "Health checks with status, failures and recent incidents.", _obj(), t_health_summary),
    _tool("run_health_check", "Run a health check immediately by check id.", _obj({"check_id": S}, ["check_id"]), t_run_health_check),
    _tool("list_jobs", "List scheduled jobs.", _obj(), t_list_jobs),
    _tool("run_job", "Run a scheduled job now (backups, offsite sync, commands, restarts, cleanup). Blocks until it finishes.",
          _obj({"job": {**S, "description": "Job id or name"}}, ["job"]), t_run_job),
    _tool("list_backups", "List stored backup archives.", _obj(), t_list_backups),
    _tool("backup_volume", "Create a backup of a volume immediately.", _obj({"volume": {**S, "description": "Volume id, or name if unique"}}, ["volume"]), t_backup_volume),
    _tool("list_builds", "List Git -> Dockerfile build configurations and their status.", _obj(), t_list_builds),
    _tool("start_build", "Trigger a configured Git/Dockerfile build (and its optional automatic deployment).",
          _obj({"build": {**S, "description": "Build id or name"}, "wait": B, "timeout_s": {**I, "minimum": 10, "maximum": 600}}, ["build"]), t_start_build),
    _tool("get_metrics", "Fetch Prometheus metrics text. Optionally filter lines by substring.", _obj({"name_filter": S}), t_get_metrics),
    _tool("access_status", "Show Tailscale, Caddyfile, GitHub OAuth and metrics endpoint status.", _obj(), t_access_status),
    _tool("list_volumes", "List storage volumes.", _obj(), t_list_volumes),
    _tool("auth_providers", "Show which login providers are enabled (for example GitHub OAuth).", _obj(), t_auth_providers),
]
TOOL_MAP = {t["name"]: t for t in TOOLS}


def _public_tools() -> list[dict]:
    return [{"name": t["name"], "description": t["description"], "inputSchema": t["inputSchema"]} for t in TOOLS]


def _call_tool(name: str, arguments: dict) -> dict:
    tool = TOOL_MAP.get(name)
    if not tool:
        return {"content": [{"type": "text", "text": f"Unknown tool: {name}"}], "isError": True}
    try:
        result = tool["_fn"](client(), arguments or {})
        if isinstance(result, str):
            text = result
        else:
            text = json.dumps(result, indent=2, ensure_ascii=False, default=str)
        return {"content": [{"type": "text", "text": text}]}
    except StratosError as exc:
        return {"content": [{"type": "text", "text": f"Stratos error: {exc}"}], "isError": True}
    except Exception as exc:
        return {"content": [{"type": "text", "text": f"Tool error ({type(exc).__name__}): {exc}"}], "isError": True}


def _send(obj: dict) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _result(mid: Any, result: Any) -> None:
    _send({"jsonrpc": "2.0", "id": mid, "result": result})


def _error(mid: Any, code: int, message: str) -> None:
    _send({"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}})


def handle(msg: dict) -> None:
    mid = msg.get("id")
    method = msg.get("method")
    params = msg.get("params") or {}
    if method == "initialize":
        requested = params.get("protocolVersion") if isinstance(params, dict) else None
        version = requested if requested in SUPPORTED_PROTOCOLS else "2024-11-05"
        _result(mid, {
            "protocolVersion": version,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "stratos-mcp", "version": VERSION},
            "instructions": "Operate the Stratos infrastructure control plane: inspect nodes/subsystems/services, deploy blueprints, launch instances, read/search logs, check health, run jobs/backups and build images. Prefer read-only tools before mutations; destructive tools (rollback_deployment) require care.",
        })
        return
    if method == "ping":
        _result(mid, {})
        return
    if method == "tools/list":
        _result(mid, {"tools": _public_tools()})
        return
    if method == "tools/call":
        if not isinstance(params, dict) or not isinstance(params.get("name"), str):
            _error(mid, -32602, "Invalid params: expected {name, arguments}")
            return
        arguments = params.get("arguments") or {}
        if not isinstance(arguments, dict):
            _error(mid, -32602, "arguments must be an object")
            return
        if params["name"] not in TOOL_MAP:
            _error(mid, -32602, f"Unknown tool: {params['name']}")
            return
        _result(mid, _call_tool(params["name"], arguments))
        return
    if method in ("notifications/initialized", "notifications/cancelled", "notifications/progress"):
        return
    if mid is None:
        return  # ignore other notifications
    _error(mid, -32601, f"Method not found: {method}")


def main() -> int:
    if len(sys.argv) > 1 and sys.argv[1] in ("-h", "--help"):
        print(__doc__)
        return 0
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except Exception:
            _send({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}})
            continue
        if not isinstance(msg, dict):
            _send({"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}})
            continue
        try:
            handle(msg)
        except Exception as exc:  # never crash the stdio loop
            print(f"stratos-mcp internal error: {exc}", file=sys.stderr)
            if msg.get("id") is not None:
                _error(msg.get("id"), -32603, f"Internal error: {exc}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
