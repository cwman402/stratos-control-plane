#!/usr/bin/env python3
"""Stratos CLI — query and operate the control plane from a terminal or scripts.

Auth: STRATOS_URL (default http://127.0.0.1:8080), STRATOS_USERNAME (default admin),
STRATOS_PASSWORD or STRATOS_PASSWORD_FILE (default: ./data/admin-password.txt).
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from stratos_client import StratosClient, StratosError  # noqa: E402


def out_json(obj) -> None:
    print(json.dumps(obj, indent=2, ensure_ascii=False))


def api_path(p: str) -> str:
    if p.startswith(("/api/", "/metrics", "/gw/")):
        return p
    return "/api/" + p.lstrip("/")


def cmd_status(c: StratosClient, args) -> int:
    ov = c.get("/api/overview")
    counts = ov.get("counts", {})
    print("Stratos — local cloud status")
    print(f"  subsystems: {counts.get('subsystems', 0)} · instances: {counts.get('instances_running', 0)}/{counts.get('instances', 0)} running"
          f" · services: {counts.get('services_online', 0)}/{counts.get('services', 0)} reachable"
          f" · cross-OS links: {counts.get('cross_os_links', 0)} · volumes: {counts.get('volumes', 0)}")
    for n in ov.get("nodes", []):
        if n.get("online"):
            print(f"  node {n['id']:<7} online  cpu {n.get('cpu_pct')}%  mem {n.get('mem_pct')}%  disk {n.get('disk_pct')}%  up {n.get('uptime_s')}s  procs {n.get('processes')}")
        else:
            print(f"  node {n['id']:<7} OFFLINE {n.get('error') or ''}")
    if args.json:
        out_json(ov)
    return 0


def cmd_instances(c: StratosClient, args) -> int:
    data = c.get("/api/instances").get("instances", [])
    if args.subsystem:
        data = [i for i in data if i["subsystem_id"] == args.subsystem or i["subsystem_name"] == args.subsystem]
    if args.json:
        out_json(data)
        return 0
    if not data:
        print("No instances.")
        return 0
    print(f"{'ID':<12} {'NAME':<22} {'NODE':<8} {'STATUS':<9} {'PORT':<7} {'SUBSYSTEM':<20} IMAGE")
    for i in data:
        print(f"{i['id']:<12} {i['name']:<22} {i['node']:<8} {i['status']:<9} {str(i.get('host_port') or '-'):<7} {(i.get('subsystem_name') or '')[:20]:<20} {i.get('image') or ''}")
    return 0


def _resolve_subsystem(c: StratosClient, value: str) -> str:
    if value.startswith("sub-"):
        return value
    for sub in c.get("/api/subsystems").get("subsystems", []):
        if sub["name"] == value or sub["id"] == value:
            return sub["id"]
    raise StratosError(f"Subsystem not found: {value}")


def cmd_launch(c: StratosClient, args) -> int:
    payload: dict = {"subsystem_id": _resolve_subsystem(c, args.subsystem), "name": args.name, "node": args.node, "cpu": args.cpu, "memory_mb": args.memory,
                     "publish_service": args.publish}
    if args.image:
        payload["image"] = args.image
    if args.command:
        payload["command"] = args.command
    if args.template:
        payload["template"] = args.template
    if args.port is not None:
        payload["port"] = args.port
    env = {}
    for item in args.env or []:
        if "=" not in item:
            raise StratosError(f"--env expects KEY=value, got '{item}'")
        k, v = item.split("=", 1)
        env[k] = v
    if env:
        payload["env"] = env
    if args.secret:
        payload["secret_ids"] = args.secret
    res = c.post("/api/instances", payload)
    if args.json:
        out_json(res)
    else:
        print(f"Launched {res['name']} ({res['id']}) on {res['node']} — status={res.get('status')} port={res.get('host_port') or '-'}"
              + (f" service={res.get('service_slug')}" if res.get("service_slug") else ""))
    return 0


def cmd_services(c: StratosClient, args) -> int:
    data = c.get("/api/services").get("services", [])
    if args.json:
        out_json(data)
        return 0
    if not data:
        print("No services.")
        return 0
    print(f"{'ID':<14} {'NAME':<22} {'NODE':<8} {'PORT':<7} {'REACHABLE':<10} GATEWAY")
    for s in data:
        ok = any(v.get("ok") for v in (s.get("checks") or {}).values())
        print(f"{s['id']:<14} {s['name']:<22} {s['target_node']:<8} {s['host_port']:<7} {('yes' if ok else 'no'):<10} {s['gateway_path']}")
    return 0


def cmd_logs(c: StratosClient, args) -> int:
    if args.search is not None or (not args.instance and not args.json):
        if not args.instance and args.search is None:
            print("Provide an instance (id/name) or --search QUERY. Use `logs --help`.", file=sys.stderr)
            return 2
    if args.instance:
        iid = c.resolve_instance(args.instance)
        res = c.get(f"/api/instances/{iid}/logs", {"tail": args.tail})
        print(res.get("logs", ""))
        return 0
    res = c.get("/api/logs/search", {"q": args.search or "", "node": args.node, "source": args.source, "limit": args.limit, "minutes": args.minutes})
    if args.json:
        out_json(res)
        return 0
    for e in res.get("entries", []):
        name = e.get("instance_name") or e.get("source")
        print(f"{e['ts']}  {e['node']:<7} {str(name)[:22]:<22} {e.get('stream', ''):<6} {e['message']}")
    print(f"-- {res.get('returned', 0)} of {res.get('total', 0)} matching lines (last {res.get('minutes')} minutes) --")
    return 0


def cmd_blueprints(c: StratosClient, args) -> int:
    data = c.get("/api/blueprints").get("blueprints", [])
    if args.json:
        out_json(data)
        return 0
    for b in data:
        d = b.get("definition") or {}
        print(f"{b['id']:<34} {b['title']:<26} [{('built-in' if b.get('builtin') else 'custom')}] instances={len(d.get('instances') or [])} volumes={len(d.get('volumes') or [])}")
    return 0


def cmd_deploy(c: StratosClient, args) -> int:
    bp = c.resolve_blueprint(args.blueprint)
    payload = {}
    if args.name:
        payload["subsystem_name"] = args.name
    if args.description:
        payload["description"] = args.description
    dep = c.post(f"/api/blueprints/{bp}/deploy", payload)
    if args.json:
        out_json(dep)
    else:
        print(f"Deployed {dep.get('blueprint_title')} → subsystem {dep.get('subsystem_name')} ({dep.get('subsystem_id')}) status={dep.get('status')} deployment={dep.get('id')}")
        if dep.get("api_key"):
            print(f"API key (shown once): {dep['api_key']}")
    return 0 if dep.get("status") == "succeeded" else 1


def cmd_builds(c: StratosClient, args) -> int:
    data = c.get("/api/builds").get("builds", [])
    if args.json:
        out_json(data)
        return 0
    if not data:
        print("No builds configured.")
        return 0
    for b in data:
        print(f"{b['id']:<12} {b['name']:<20} {b['status']:<10} {str(b.get('image_ref') or '-'):<34} {b['repo_url']}@{b['ref']} deploy={b.get('last_deploy_subsystem') or '-'}")
    return 0


def cmd_build(c: StratosClient, args) -> int:
    bid = c.resolve_build(args.build)
    res = c.post(f"/api/builds/{bid}/build")
    if args.watch:
        print(f"Build {res['name']} queued...", file=sys.stderr)
        deadline = time.time() + args.timeout
        while time.time() < deadline:
            time.sleep(2)
            cur = c.get(f"/api/builds/{bid}")
            if cur.get("status") in ("succeeded", "failed") and not cur.get("active"):
                res = cur
                break
    if args.json:
        out_json(res)
    else:
        print(f"{res['name']}: {res.get('status')} — {res.get('detail') or ''}")
        if res.get("last_deploy_subsystem"):
            print(f"deployed subsystem: {res['last_deploy_subsystem']} ({res.get('last_deploy_id')})")
        if res.get("last_deploy_error"):
            print(f"deploy error: {res['last_deploy_error']}")
        if args.logs:
            print(res.get("logs") or "")
    return 0 if res.get("status") != "failed" else 1


def cmd_jobs(c: StratosClient, args) -> int:
    data = c.get("/api/jobs").get("jobs", [])
    if args.json:
        out_json(data)
        return 0
    if not data:
        print("No scheduled jobs.")
        return 0
    for j in data:
        print(f"{j['id']:<12} {j['name']:<24} {j['job_type']:<16} {j['schedule']:<16} {'enabled' if j['enabled'] else 'disabled':<8} last={j.get('last_run_at') or '-'} ({j.get('last_status') or '-'})")
    return 0


def cmd_run_job(c: StratosClient, args) -> int:
    jid = c.resolve_job(args.job)
    res = c.post(f"/api/jobs/{jid}/run")
    if args.json:
        out_json(res)
    else:
        print(f"{res.get('job_name')}: {res.get('status')} in {res.get('duration_ms')} ms")
        print(res.get("output") or "")
    return 0 if res.get("status") == "ok" else 1


def cmd_raw(c: StratosClient, args) -> int:
    path = api_path(args.path)
    if args.command == "get":
        out_json(c.get(path, {"limit": args.limit} if args.limit else None))
    elif args.command == "post":
        body = json.loads(args.body) if args.body else None
        out_json(c.post(path, body))
    elif args.command == "patch":
        out_json(c.patch(path, json.loads(args.body)))
    elif args.command == "delete":
        out_json(c.delete(path))
    return 0


def cmd_metrics(c: StratosClient, args) -> int:
    text = c.request("GET", "/metrics", raw_text=True)
    if args.json:
        out_json({"lines": len(text.splitlines()), "metrics": text})
    else:
        print(text, end="")
    return 0


def cmd_access(c: StratosClient, args) -> int:
    st = c.get("/api/access/status")
    if args.json:
        out_json(st)
        return 0
    ts = st.get("tailscale") or {}
    ca = st.get("caddy") or {}
    gh = (st.get("settings") or {}).get("github_oauth") or {}
    print(f"bind: {st['bind']['host']}:{st['bind']['port']} (loopback_only={st['bind']['loopback_only']})")
    print(f"tailscale: installed={ts.get('installed')} running={ts.get('running')} stratos_enabled={ts.get('stratos_enabled')} url={ts.get('stratos_url') or '-'}")
    print(f"caddy: installed={ca.get('caddy_installed')} valid={ca.get('valid')} domain={ca.get('domain')} file={ca.get('path')}")
    print(f"github oauth: enabled={gh.get('enabled')} users={gh.get('allowed_users')} secret_set={gh.get('client_secret_set')}")
    print(f"metrics: {st['metrics']['url']} token_required={st['metrics']['token_required']} · loki configured={st['loki']['configured']}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="stratos", description="Stratos control-plane CLI")
    p.add_argument("--url", help="Stratos base URL (default $STRATOS_URL or http://127.0.0.1:8080)")
    p.add_argument("--json", action="store_true", help="Output JSON where supported")
    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser("status", help="Show nodes and counts")
    s.set_defaults(func=cmd_status)
    s = sub.add_parser("instances", help="List instances")
    s.add_argument("--subsystem")
    s.set_defaults(func=cmd_instances)
    s = sub.add_parser("launch", help="Launch a Linux container or Windows process")
    s.add_argument("subsystem", help="Subsystem id or name")
    s.add_argument("name")
    s.add_argument("--node", choices=["linux", "windows"], default="linux")
    s.add_argument("--image")
    s.add_argument("--template")
    s.add_argument("--command")
    s.add_argument("--port", type=int)
    s.add_argument("--publish", action="store_true", help="Publish through the gateway")
    s.add_argument("--cpu", type=float, default=0.25)
    s.add_argument("--memory", type=int, default=256, help="Memory in MB")
    s.add_argument("--env", action="append", metavar="KEY=value")
    s.add_argument("--secret", action="append", metavar="SECRET_ID")
    s.set_defaults(func=cmd_launch)
    s = sub.add_parser("services", help="List gateway services")
    s.set_defaults(func=cmd_services)
    s = sub.add_parser("logs", help="Show instance logs or search indexed logs")
    s.add_argument("instance", nargs="?", help="Instance id or name (live logs)")
    s.add_argument("--search", help="Search indexed logs (omit to list recent)")
    s.add_argument("--node", choices=["linux", "windows"])
    s.add_argument("--source")
    s.add_argument("--tail", type=int, default=200)
    s.add_argument("--limit", type=int, default=100)
    s.add_argument("--minutes", type=int, default=1440)
    s.set_defaults(func=cmd_logs)
    s = sub.add_parser("blueprints", help="List blueprints")
    s.set_defaults(func=cmd_blueprints)
    s = sub.add_parser("deploy", help="Deploy a blueprint into a new subsystem")
    s.add_argument("blueprint", help="Blueprint id or name")
    s.add_argument("--name", help="New subsystem name")
    s.add_argument("--description")
    s.set_defaults(func=cmd_deploy)
    s = sub.add_parser("builds", help="List Git->Docker builds")
    s.set_defaults(func=cmd_builds)
    s = sub.add_parser("build", help="Trigger a build")
    s.add_argument("build", help="Build id or name")
    s.add_argument("--watch", action="store_true", help="Wait for the build (and deploy) to finish")
    s.add_argument("--timeout", type=int, default=900)
    s.add_argument("--logs", action="store_true", help="Print build logs")
    s.set_defaults(func=cmd_build)
    s = sub.add_parser("jobs", help="List scheduled jobs")
    s.set_defaults(func=cmd_jobs)
    s = sub.add_parser("run-job", help="Run a scheduled job now")
    s.add_argument("job", help="Job id or name")
    s.set_defaults(func=cmd_run_job)
    s = sub.add_parser("metrics", help="Print Prometheus metrics")
    s.set_defaults(func=cmd_metrics)
    s = sub.add_parser("access", help="Show remote access, OAuth, Caddy, metrics configuration")
    s.set_defaults(func=cmd_access)
    for name in ("get", "post", "patch", "delete"):
        s = sub.add_parser(name, help=f"Raw API {name.upper()} (path like /instances or /api/instances)")
        s.add_argument("path")
        if name == "get":
            s.add_argument("--limit", type=int)
        if name in ("post", "patch"):
            s.add_argument("body", nargs="?", help="JSON body")
        s.set_defaults(func=cmd_raw)
    return p


def main(argv: list[str] | None = None) -> int:
    raw_args = list(sys.argv[1:] if argv is None else argv)
    json_flag = "--json" in raw_args
    raw_args = [a for a in raw_args if a != "--json"]
    args = build_parser().parse_args(raw_args)
    args.json = json_flag or bool(getattr(args, "json", False))
    base = args.url or None
    client = StratosClient(base_url=base)
    try:
        return int(args.func(client, args) or 0)
    except StratosError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except BrokenPipeError:
        return 0
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
