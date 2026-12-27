"""Stratos control plane — FastAPI application and HTTP API."""
from __future__ import annotations

import hmac
import json
import os
import re
import sys
import traceback
from contextlib import asynccontextmanager
from typing import Any, Literal
from urllib.parse import quote

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import (
    access, alerts, audit, auth, blueprints, builds, cloud, colibri, config, db, discovery, files_api, gateway,
    health as health_mod, linux_node, logs_store, metrics_exporter, metrics_hub, node_extras, recovery, root_helper,
    scheduler, secrets_store, terminal, windows_node as win,
)

# ---------------------------------------------------------------------------
# Pydantic request models
# ---------------------------------------------------------------------------

class LoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=1, max_length=300)


class PasswordChangeIn(BaseModel):
    current_password: str = Field(min_length=1, max_length=300)
    new_password: str = Field(min_length=8, max_length=300)


class SubsystemIn(BaseModel):
    name: str
    description: str = ""
    cidr: str | None = None
    color: str | None = None
    quota_vcpu: float | None = None
    quota_memory_mb: int | None = None
    quota_instances: int | None = None
    quota_volumes: int | None = None


class SubsystemPatch(BaseModel):
    description: str | None = None
    quota_vcpu: float | None = None
    quota_memory_mb: int | None = None
    quota_instances: int | None = None
    quota_volumes: int | None = None


class VolumeIn(BaseModel):
    subsystem_id: str
    name: str
    node: str = "linux"
    drive: str | None = None
    base_path: str | None = None


class InstanceIn(BaseModel):
    subsystem_id: str
    name: str
    node: str = "linux"
    kind: str | None = None
    image: str | None = None
    command: str | None = None
    template: str | None = None
    cpu: float = 0.25
    memory_mb: int = 256
    env: dict[str, Any] | None = None
    secret_ids: list[str] | None = None
    port: int | None = None
    publish_service: bool = False
    volume_id: str | None = None
    mount_path: str | None = None
    host_network: bool = False
    command_mode: str = "shell"


class DiscoveryLaunchIn(BaseModel):
    item_id: str
    mode: str = "instance"
    subsystem_id: str | None = None
    subsystem_name: str | None = None
    subsystem_description: str | None = None
    name: str | None = None
    node: str | None = None
    image: str | None = None
    command: str | None = None
    command_mode: str | None = None
    template: str | None = None
    host_network: bool | None = None
    publish_service: bool | None = None
    port: int | None = None
    cpu: float | None = None
    memory_mb: int | None = None
    env: dict[str, Any] | None = None
    volume_id: str | None = None
    mount_path: str | None = None
    secret_ids: list[str] | None = None
    quota_vcpu: float | None = None
    quota_memory_mb: int | None = None
    quota_instances: int | None = None
    quota_volumes: int | None = None


class SecretIn(BaseModel):
    subsystem_id: str
    name: str
    value: str
    description: str = ""


class SecretPatch(BaseModel):
    value: str | None = None
    description: str | None = None


class BlueprintIn(BaseModel):
    name: str
    title: str | None = None
    description: str = ""
    category: str | None = None
    icon: str | None = None
    definition: dict[str, Any]


class BlueprintFromSubsystemIn(BaseModel):
    name: str | None = None
    title: str | None = None
    description: str | None = None
    icon: str | None = None


class DeployIn(BaseModel):
    subsystem_name: str | None = None
    description: str | None = None
    cidr: str | None = None


class HealthCheckPatch(BaseModel):
    kind: str | None = None
    path: str | None = None
    expected_status: str | None = None
    interval_s: int | None = None
    timeout_s: int | None = None
    failure_threshold: int | None = None
    auto_restart: bool | None = None
    restart_cooldown_s: int | None = None
    enabled: bool | None = None


class AlertChannelIn(BaseModel):
    name: str
    type: str
    config: dict[str, Any] = Field(default_factory=dict)
    events: list[str] | None = None
    enabled: bool = True


class AlertChannelPatch(BaseModel):
    name: str | None = None
    config: dict[str, Any] | None = None
    events: list[str] | None = None
    enabled: bool | None = None


class JobIn(BaseModel):
    name: str
    job_type: str
    schedule: str
    enabled: bool = True
    config: dict[str, Any] = Field(default_factory=dict)


class JobPatch(BaseModel):
    name: str | None = None
    schedule: str | None = None
    enabled: bool | None = None
    config: dict[str, Any] | None = None


class TaskActionIn(BaseModel):
    path: str
    name: str
    action: Literal["run", "enable", "disable"]


class FirewallActionIn(BaseModel):
    name: str
    action: Literal["enable", "disable"]


class BuildIn(BaseModel):
    name: str
    repo_url: str
    ref: str = "main"
    dockerfile: str = "Dockerfile"
    context_dir: str = "."
    deploy_blueprint_id: str | None = None
    deploy_subsystem_prefix: str | None = None


class BuildPatch(BaseModel):
    name: str | None = None
    repo_url: str | None = None
    ref: str | None = None
    dockerfile: str | None = None
    context_dir: str | None = None
    deploy_blueprint_id: str | None = None
    deploy_subsystem_prefix: str | None = None


class ActionIn(BaseModel):
    action: Literal["start", "stop", "restart"]


class ServiceIn(BaseModel):
    subsystem_id: str
    instance_id: str
    name: str


class ServiceTestIn(BaseModel):
    source: Literal["linux", "windows", "both"] = "both"


class AIModelUseIn(BaseModel):
    path: str = Field(min_length=1, max_length=1024)
    force: bool = False
    tier: Literal["ram", "gpu"] | None = None


class AIModelDownloadIn(BaseModel):
    id: str | None = None
    repo: str | None = None
    stem: str | None = None


class AIEngineActionIn(BaseModel):
    action: Literal["start", "stop", "restart"]


class SystemdActionIn(BaseModel):
    unit: str
    action: str


class WindowsServiceActionIn(BaseModel):
    name: str
    action: str


class FileWriteIn(BaseModel):
    node: str
    path: str
    content: str | None = None
    content_b64: str | None = None
    root: bool = False


class FilePathIn(BaseModel):
    node: str
    path: str
    root: bool = False
    recursive: bool = False


# ---------------------------------------------------------------------------
# Application lifecycle
# ---------------------------------------------------------------------------

@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init_db()
    win.ensure_base_dirs()
    try:
        colibri.ensure_registration()
    except Exception as exc:
        print(f"  [colibri] registration skipped: {exc}")
    metrics_hub.start()
    health_mod.start()
    scheduler.start()
    builds.mark_interrupted()
    logs_store.start()
    recovery.start()
    print("\n  STRATOS control plane is ready")
    print(f"  URL: {config.HOST}:{config.PORT}  ·  admin password file: {config.PASSWORD_FILE}")
    print("  Log in with user 'admin' and the password stored in that file.\n")
    yield


app = FastAPI(title="Stratos Control Plane", version=config.VERSION, docs_url="/api/docs", redoc_url=None, lifespan=lifespan)
app.mount("/assets", StaticFiles(directory=str(config.WEB_DIR / "assets")), name="assets")
app.include_router(terminal.router)
app.include_router(gateway.router)


# ---------------------------------------------------------------------------
# Exception handlers
# ---------------------------------------------------------------------------

def _friendly_validation(exc: RequestValidationError) -> str:
    parts = []
    for err in exc.errors():
        loc = ".".join(str(x) for x in err.get("loc", []) if x not in ("body", "query"))
        msg = str(err.get("msg", "Invalid value")).replace("Value error, ", "")
        parts.append(f"{loc}: {msg}" if loc else msg)
    return "; ".join(parts) or "Invalid request"


@app.exception_handler(RequestValidationError)
async def validation_handler(request: Request, exc: RequestValidationError):
    return JSONResponse({"detail": _friendly_validation(exc), "errors": exc.errors()}, status_code=422)


@app.exception_handler(cloud.CloudError)
async def cloud_error_handler(request: Request, exc: cloud.CloudError):
    return JSONResponse({"detail": exc.message, "error": "cloud_error"}, status_code=exc.status)


@app.exception_handler(files_api.FileError)
async def file_error_handler(request: Request, exc: files_api.FileError):
    return JSONResponse({"detail": exc.message, "error": "file_error"}, status_code=exc.status)


@app.exception_handler(secrets_store.SecretError)
async def secret_error_handler(request: Request, exc: secrets_store.SecretError):
    return JSONResponse({"detail": exc.message, "error": "secret_error"}, status_code=exc.status)


@app.exception_handler(blueprints.BlueprintError)
async def blueprint_error_handler(request: Request, exc: blueprints.BlueprintError):
    return JSONResponse({"detail": exc.message, "error": "blueprint_error"}, status_code=exc.status)


@app.exception_handler(health_mod.HealthError)
async def health_error_handler(request: Request, exc: health_mod.HealthError):
    return JSONResponse({"detail": exc.message, "error": "health_error"}, status_code=exc.status)


@app.exception_handler(alerts.AlertError)
async def alert_error_handler(request: Request, exc: alerts.AlertError):
    return JSONResponse({"detail": exc.message, "error": "alert_error"}, status_code=exc.status)


@app.exception_handler(scheduler.SchedulerError)
async def scheduler_error_handler(request: Request, exc: scheduler.SchedulerError):
    return JSONResponse({"detail": exc.message, "error": "scheduler_error"}, status_code=exc.status)


@app.exception_handler(builds.BuildError)
async def build_error_handler(request: Request, exc: builds.BuildError):
    return JSONResponse({"detail": exc.message, "error": "build_error"}, status_code=exc.status)


@app.exception_handler(access.AccessError)
async def access_error_handler(request: Request, exc: access.AccessError):
    return JSONResponse({"detail": exc.message, "error": "access_error"}, status_code=exc.status)


@app.exception_handler(colibri.ColibriError)
async def colibri_error_handler(request: Request, exc: colibri.ColibriError):
    return JSONResponse({"detail": exc.message}, status_code=exc.status)


@app.exception_handler(Exception)
async def unhandled_error_handler(request: Request, exc: Exception):
    traceback.print_exc(file=sys.stderr)
    return JSONResponse({"detail": f"Internal error: {exc}"}, status_code=500)


# ---------------------------------------------------------------------------
# Auth routes
# ---------------------------------------------------------------------------

@app.post("/api/auth/login")
def login(body: LoginIn, request: Request) -> JSONResponse:
    ip = auth.client_key(request)
    if not auth.login_allowed(ip):
        raise HTTPException(status_code=429, detail="Too many failed attempts. Try again in a few minutes.")
    row = db.q1("SELECT * FROM users WHERE username = ?", (body.username.strip(),))
    if not row or not db.verify_password(body.password, row["password_hash"]):
        auth.record_login_failure(ip)
        audit.log_event("auth.login", body.username.strip(), "error", f"Invalid credentials from {ip}", None, body.username.strip() or "unknown")
        raise HTTPException(status_code=401, detail="Invalid username or password")
    auth.clear_login_failures(ip)
    token, _ = db.create_session(row["username"])
    resp = JSONResponse({"username": row["username"]})
    auth.set_session_cookie(resp, token)
    audit.log_event("auth.login", row["username"], "ok", f"Signed in from {ip}", None, row["username"])
    return resp


@app.post("/api/auth/logout")
def logout(request: Request) -> JSONResponse:
    token = auth.extract_token(request)
    user = db.session_user(token)
    db.revoke_session(token)
    resp = JSONResponse({"ok": True})
    auth.clear_session_cookie(resp)
    if user:
        audit.log_event("auth.logout", user, "ok", "Signed out", None, user)
    return resp


@app.get("/api/auth/me")
def me(user: str = Depends(auth.require_user)) -> dict:
    return {"username": user, "role": "owner"}


@app.post("/api/auth/change-password")
def change_password(body: PasswordChangeIn, request: Request, user: str = Depends(auth.require_user)) -> JSONResponse:
    row = db.q1("SELECT * FROM users WHERE username = ?", (user,))
    if not row or not db.verify_password(body.current_password, row["password_hash"]):
        raise HTTPException(status_code=400, detail="Current password is incorrect")
    if len(body.new_password) < 8:
        raise HTTPException(status_code=422, detail="New password must be at least 8 characters")
    new_hash = db.hash_password(body.new_password)
    with db.tx() as conn:
        conn.execute("UPDATE users SET password_hash = ? WHERE username = ?", (new_hash, user))
    try:
        config.write_password_file(body.new_password)
    except OSError:
        pass
    db.revoke_all_sessions(user)
    token, _ = db.create_session(user)
    resp = JSONResponse({"ok": True, "username": user})
    auth.set_session_cookie(resp, token)
    audit.log_event("auth.password", user, "ok", "Password changed; other sessions revoked", None, user)
    return resp


# ---------------------------------------------------------------------------
# Health + overview
# ---------------------------------------------------------------------------

@app.get("/api/health")
def health() -> dict:
    return {
        "ok": True, "name": config.APP_NAME, "version": config.VERSION,
        "docker": linux_node.docker_version() is not None,
        "windows_interop": win.available(),
    }


@app.get("/api/overview")
def overview(user: str = Depends(auth.require_user)) -> dict:
    try:
        instances = cloud.list_instances(refresh=True)
    except Exception:
        instances = cloud.list_instances(refresh=False)
    services = cloud.list_services()
    subsystems = cloud.list_subsystems()
    volumes = cloud.list_volumes()
    events = [audit.event_dict(r) for r in db.q("SELECT * FROM events ORDER BY id DESC LIMIT 10")]
    nodes = metrics_hub.all_nodes()
    online_services = 0
    cross_os = 0
    for s in services:
        checks = s.get("checks") or {}
        if (checks.get("linux") or {}).get("ok") or (checks.get("windows") or {}).get("ok"):
            online_services += 1
        if (s["target_node"] == "windows" and (checks.get("linux") or {}).get("ok")) or (
            s["target_node"] == "linux" and (checks.get("windows") or {}).get("ok")
        ):
            cross_os += 1
    counts = {
        "subsystems": len(subsystems),
        "instances": len(instances),
        "instances_running": sum(1 for i in instances if i["status"] == "running"),
        "services": len(services),
        "services_online": online_services,
        "cross_os_links": cross_os,
        "volumes": len(volumes),
        "nodes_online": sum(1 for n in nodes if n.get("online")),
    }
    return {
        "nodes": nodes, "counts": counts, "subsystems": subsystems, "instances": instances,
        "services": services, "volumes": volumes, "events": events,
        "topology": cloud.topology(),
    }


# ---------------------------------------------------------------------------
# Node routes
# ---------------------------------------------------------------------------

def _check_node(node: str) -> str:
    if node not in ("linux", "windows"):
        raise HTTPException(status_code=404, detail="Unknown node")
    return node


@app.get("/api/topology")
def get_topology(user: str = Depends(auth.require_user)) -> dict:
    return cloud.topology()


@app.get("/api/nodes")
def nodes(user: str = Depends(auth.require_user)) -> dict:
    return {"nodes": metrics_hub.all_nodes()}


@app.get("/api/nodes/{node}")
def node_detail(node: str, user: str = Depends(auth.require_user)) -> dict:
    _check_node(node)
    snap = metrics_hub.node_snapshot(node)
    if node == "linux":
        snap["systemd_state"] = linux_node.systemd_state()
    return snap


@app.get("/api/nodes/{node}/processes")
def node_processes(node: str, limit: int = Query(12, ge=1, le=50), user: str = Depends(auth.require_user)) -> dict:
    _check_node(node)
    try:
        procs = linux_node.top_processes(limit) if node == "linux" else win.top_processes(limit)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Could not read processes: {exc}") from exc
    return {"node": node, "processes": procs}


@app.post("/api/nodes/{node}/processes/{pid}/kill")
def node_kill_process(node: str, pid: int, user: str = Depends(auth.require_user)) -> dict:
    _check_node(node)
    if pid <= 1:
        raise HTTPException(status_code=400, detail="That process is protected and cannot be killed")
    try:
        res = linux_node.kill_process(pid) if node == "linux" else win.kill_process(pid)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        audit.log_event("process.kill", f"{node}:{pid}", "error", str(exc), None, user)
        raise HTTPException(status_code=502, detail=f"Could not kill process: {exc}") from exc
    audit.log_event("process.kill", f"{node}:{pid} {res.get('name', '')}", "ok", res.get("detail", "Terminated"), None, user)
    return res


@app.get("/api/nodes/linux/systemd")
def systemd_units(user: str = Depends(auth.require_user)) -> dict:
    return linux_node.list_systemd_units()


@app.post("/api/nodes/linux/systemd/action")
def systemd_action(body: SystemdActionIn, user: str = Depends(auth.require_user)) -> dict:
    try:
        res = linux_node.systemd_action(body.unit, body.action)
    except (ValueError, RuntimeError) as exc:
        audit.log_event("systemd.action", f"{body.action} {body.unit}", "error", str(exc)[:300], None, user)
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    audit.log_event("systemd.action", body.unit, "ok", f"systemctl {body.action}", None, user)
    return res


@app.get("/api/nodes/windows/drives")
def windows_drives(user: str = Depends(auth.require_user)) -> dict:
    try:
        return {"drives": win.windows_drives(force=True)}
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Could not list Windows drives: {exc}") from exc


@app.get("/api/nodes/windows/services")
def windows_services(refresh: bool = False, user: str = Depends(auth.require_user)) -> dict:
    try:
        data = win.windows_services(force=refresh)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Could not list Windows services: {exc}") from exc
    return {"services": data}


@app.post("/api/nodes/windows/services/action")
def windows_service_action(body: WindowsServiceActionIn, user: str = Depends(auth.require_user)) -> dict:
    try:
        res = win.service_action(body.name, body.action)
    except (ValueError, RuntimeError) as exc:
        audit.log_event("win_service.action", f"{body.action} {body.name}", "error", str(exc)[:300], None, user)
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    audit.log_event("win_service.action", body.name, "ok", f"{body.action} → {res.get('status', '')}", None, user)
    return res


# ---------------------------------------------------------------------------
# Subsystem routes
# ---------------------------------------------------------------------------

@app.get("/api/subsystems")
def get_subsystems(user: str = Depends(auth.require_user)) -> dict:
    return {"subsystems": cloud.list_subsystems()}


@app.post("/api/subsystems")
def post_subsystem(body: SubsystemIn, user: str = Depends(auth.require_user)) -> dict:
    return cloud.create_subsystem(body.model_dump(exclude_none=True), user)


@app.get("/api/subsystems/{sid}")
def get_one_subsystem(sid: str, user: str = Depends(auth.require_user)) -> dict:
    return cloud.get_subsystem(sid)


@app.patch("/api/subsystems/{sid}")
def patch_subsystem(sid: str, body: SubsystemPatch, user: str = Depends(auth.require_user)) -> dict:
    return cloud.update_subsystem(sid, body.model_dump(exclude_none=True), user)


@app.post("/api/subsystems/{sid}/rotate-key")
def rotate_subsystem_key(sid: str, user: str = Depends(auth.require_user)) -> dict:
    return cloud.rotate_api_key(sid, user)


@app.delete("/api/subsystems/{sid}")
def remove_subsystem(sid: str, force: bool = False, user: str = Depends(auth.require_user)) -> dict:
    return cloud.delete_subsystem(sid, force=force, actor=user)


# ---------------------------------------------------------------------------
# Volume routes
# ---------------------------------------------------------------------------

@app.get("/api/recovery")
def get_recovery(user: str = Depends(auth.require_user)) -> dict:
    return recovery.status()


@app.get("/api/volumes")
def get_volumes(user: str = Depends(auth.require_user)) -> dict:
    return {"volumes": cloud.list_volumes()}


@app.post("/api/volumes")
def post_volume(body: VolumeIn, user: str = Depends(auth.require_user)) -> dict:
    return cloud.create_volume(body.model_dump(), user)


@app.delete("/api/volumes/{vid}")
def remove_volume(vid: str, user: str = Depends(auth.require_user)) -> dict:
    return cloud.delete_volume(vid, user)


# ---------------------------------------------------------------------------
# Instance routes
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Discovery & Create
# ---------------------------------------------------------------------------

@app.get("/api/discovery")
def get_discovery(force: bool = False, user: str = Depends(auth.require_user)) -> dict:
    return discovery.scan(force=force)


@app.post("/api/discovery/launch")
def post_discovery_launch(body: DiscoveryLaunchIn, user: str = Depends(auth.require_user)) -> dict:
    return discovery.launch(body.model_dump(exclude_none=True), user)


@app.get("/api/instances")
def get_instances(user: str = Depends(auth.require_user)) -> dict:
    return {"instances": cloud.list_instances(refresh=True)}


@app.post("/api/instances")
def post_instance(body: InstanceIn, user: str = Depends(auth.require_user)) -> dict:
    return cloud.launch_instance(body.model_dump(exclude_none=True), user)


@app.get("/api/instances/{iid}")
def get_one_instance(iid: str, user: str = Depends(auth.require_user)) -> dict:
    return cloud.get_instance(iid)


@app.post("/api/instances/{iid}/action")
def instance_action(iid: str, body: ActionIn, user: str = Depends(auth.require_user)) -> dict:
    return cloud.instance_action(iid, body.action, user)


@app.delete("/api/instances/{iid}")
def remove_instance(iid: str, user: str = Depends(auth.require_user)) -> dict:
    return cloud.delete_instance(iid, user)


@app.get("/api/instances/{iid}/logs")
def instance_logs(iid: str, tail: int = Query(300, ge=1, le=2000), user: str = Depends(auth.require_user)) -> dict:
    return cloud.instance_logs(iid, tail)


# ---------------------------------------------------------------------------
# Service routes
# ---------------------------------------------------------------------------

@app.get("/api/services")
def get_services(user: str = Depends(auth.require_user)) -> dict:
    return {"services": cloud.list_services()}


@app.post("/api/services")
def post_service(body: ServiceIn, user: str = Depends(auth.require_user)) -> dict:
    return cloud.create_service(body.model_dump(), user)


@app.delete("/api/services/{svc_id}")
def remove_service(svc_id: str, user: str = Depends(auth.require_user)) -> dict:
    return cloud.delete_service(svc_id, user)


@app.post("/api/services/{svc_id}/test")
def test_service_route(svc_id: str, body: ServiceTestIn, user: str = Depends(auth.require_user)) -> dict:
    svc = cloud.test_service(svc_id, body.source)
    checks = svc.get("checks", {})
    summary = []
    for src in ("linux", "windows"):
        if body.source in (src, "both") and src in checks:
            c = checks[src]
            summary.append(f"{src}→{'up' if c.get('ok') else 'down'}")
    audit.log_event("service.test", f"{svc['name']} ({svc_id})", "ok" if any(
        checks.get(s, {}).get("ok") for s in ("linux", "windows")
    ) else "error", ", ".join(summary) or f"source={body.source}", svc["subsystem_id"], user)
    return svc


# ---------------------------------------------------------------------------
# Events
# ---------------------------------------------------------------------------

@app.get("/api/events")
def get_events(limit: int = Query(100, ge=1, le=500), subsystem_id: str | None = None, user: str = Depends(auth.require_user)) -> dict:
    if subsystem_id:
        rows = db.q("SELECT * FROM events WHERE subsystem_id = ? ORDER BY id DESC LIMIT ?", (subsystem_id, limit))
    else:
        rows = db.q("SELECT * FROM events ORDER BY id DESC LIMIT ?", (limit,))
    return {"events": [audit.event_dict(r) for r in rows]}


# ---------------------------------------------------------------------------
# File routes
# ---------------------------------------------------------------------------

def _node_file(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except files_api.FileError:
        raise
    except Exception as exc:
        raise files_api.FileError(str(exc)[:500], 500) from exc


@app.get("/api/files/defaults")
def file_defaults(user: str = Depends(auth.require_user)) -> dict:
    return {"linux": files_api.default_path("linux"), "windows": files_api.default_path("windows")}


@app.get("/api/files/list")
def file_list(node: str, path: str = "", root: bool = False, user: str = Depends(auth.require_user)) -> dict:
    if node not in ("linux", "windows"):
        raise HTTPException(status_code=404, detail="Unknown node")
    p = path or files_api.default_path(node)
    return _node_file(files_api.list_dir, node, p, root)


@app.get("/api/files/read")
def file_read(node: str, path: str, root: bool = False, user: str = Depends(auth.require_user)) -> dict:
    if node not in ("linux", "windows"):
        raise HTTPException(status_code=404, detail="Unknown node")
    return _node_file(files_api.read_text, node, path, root)


@app.get("/api/files/download")
def file_download(node: str, path: str, root: bool = False, user: str = Depends(auth.require_user)) -> Response:
    if node not in ("linux", "windows"):
        raise HTTPException(status_code=404, detail="Unknown node")
    data, size = _node_file(files_api.read_download, node, path, root)
    name = path.replace("\\", "/").rstrip("/").split("/")[-1] or "download"
    headers = {
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}",
        "Content-Length": str(len(data)),
        "X-Stratos-Size": str(size),
        "Cache-Control": "no-store",
    }
    return Response(content=data, media_type="application/octet-stream", headers=headers)


@app.post("/api/files/write")
def file_write(body: FileWriteIn, user: str = Depends(auth.require_user)) -> dict:
    if body.node not in ("linux", "windows"):
        raise HTTPException(status_code=404, detail="Unknown node")
    if body.content_b64 is not None:
        import base64
        try:
            data = base64.b64decode(body.content_b64, validate=False)
        except Exception as exc:
            raise HTTPException(status_code=400, detail="content_b64 is not valid base64") from exc
    else:
        data = (body.content or "").encode("utf-8")
    res = _node_file(files_api.write_bytes, body.node, body.path, data, body.root)
    audit.log_event("file.write", f"{body.node}:{body.path}", "ok", f"{len(data)} bytes" + (" · root mode" if body.root and body.node == "linux" else ""), None, user)
    return res


@app.post("/api/files/mkdir")
def file_mkdir(body: FilePathIn, user: str = Depends(auth.require_user)) -> dict:
    res = _node_file(files_api.make_dir, body.node, body.path, body.root)
    audit.log_event("file.mkdir", f"{body.node}:{body.path}", "ok", "Folder created", None, user)
    return res


@app.post("/api/files/delete")
def file_delete(body: FilePathIn, user: str = Depends(auth.require_user)) -> dict:
    try:
        res = files_api.delete_path(body.node, body.path, body.recursive, body.root)
    except files_api.FileError as exc:
        audit.log_event("file.delete", f"{body.node}:{body.path}", "error", exc.message[:300], None, user)
        raise
    audit.log_event("file.delete", f"{body.node}:{body.path}", "ok", "Deleted" + (" recursively" if body.recursive else ""), None, user)
    return res


# ---------------------------------------------------------------------------
# Secrets
# ---------------------------------------------------------------------------

@app.get("/api/secrets")
def get_secrets(subsystem_id: str | None = None, user: str = Depends(auth.require_user)) -> dict:
    return {"secrets": secrets_store.list_secrets(subsystem_id)}


@app.post("/api/secrets")
def post_secret(body: SecretIn, user: str = Depends(auth.require_user)) -> dict:
    return secrets_store.create_secret(body.model_dump(), user)


@app.patch("/api/secrets/{secret_id}")
def patch_secret(secret_id: str, body: SecretPatch, user: str = Depends(auth.require_user)) -> dict:
    return secrets_store.update_secret(secret_id, body.model_dump(exclude_none=True), user)


@app.delete("/api/secrets/{secret_id}")
def remove_secret(secret_id: str, user: str = Depends(auth.require_user)) -> dict:
    return secrets_store.delete_secret(secret_id, user)


# ---------------------------------------------------------------------------
# Blueprints & deployments
# ---------------------------------------------------------------------------

@app.get("/api/blueprints")
def get_blueprints(user: str = Depends(auth.require_user)) -> dict:
    return {"blueprints": blueprints.list_blueprints()}


@app.post("/api/blueprints")
def post_blueprint(body: BlueprintIn, user: str = Depends(auth.require_user)) -> dict:
    return blueprints.create_blueprint(body.model_dump(), user)


@app.post("/api/blueprints/from-subsystem/{sid}")
def blueprint_from_subsystem(sid: str, body: BlueprintFromSubsystemIn | None = None, user: str = Depends(auth.require_user)) -> dict:
    return blueprints.save_from_subsystem(sid, body.model_dump(exclude_none=True) if body else {}, user)


@app.get("/api/blueprints/{bp_id}")
def get_one_blueprint(bp_id: str, user: str = Depends(auth.require_user)) -> dict:
    return blueprints.get_blueprint(bp_id)


@app.delete("/api/blueprints/{bp_id}")
def remove_blueprint(bp_id: str, user: str = Depends(auth.require_user)) -> dict:
    return blueprints.delete_blueprint(bp_id, user)


@app.post("/api/blueprints/{bp_id}/deploy")
def deploy_blueprint(bp_id: str, body: DeployIn | None = None, user: str = Depends(auth.require_user)) -> dict:
    return blueprints.deploy_blueprint(bp_id, body.model_dump(exclude_none=True) if body else {}, user)


@app.get("/api/deployments")
def get_deployments(limit: int = Query(60, ge=1, le=200), user: str = Depends(auth.require_user)) -> dict:
    return {"deployments": blueprints.list_deployments(limit)}


@app.get("/api/deployments/{dep_id}")
def get_one_deployment(dep_id: str, user: str = Depends(auth.require_user)) -> dict:
    return blueprints.get_deployment(dep_id)


@app.post("/api/deployments/{dep_id}/rollback")
def rollback_deployment(dep_id: str, user: str = Depends(auth.require_user)) -> dict:
    return blueprints.rollback_deployment(dep_id, user)


# ---------------------------------------------------------------------------
# Health checks, incidents and alerts
# ---------------------------------------------------------------------------

@app.get("/api/health/checks")
def get_health_checks(user: str = Depends(auth.require_user)) -> dict:
    return {"checks": health_mod.list_checks()}


@app.patch("/api/health/checks/{check_id}")
def patch_health_check(check_id: str, body: HealthCheckPatch, user: str = Depends(auth.require_user)) -> dict:
    return health_mod.update_check(check_id, body.model_dump(exclude_none=True), user)


@app.post("/api/health/checks/{check_id}/run")
def run_health_check(check_id: str, user: str = Depends(auth.require_user)) -> dict:
    return health_mod.run_check_now(check_id, user)


@app.get("/api/health/incidents")
def get_health_incidents(limit: int = Query(80, ge=1, le=500), user: str = Depends(auth.require_user)) -> dict:
    return {"incidents": health_mod.list_incidents(limit)}


# ---------------------------------------------------------------------------
# AI models (Colibri integration)
# ---------------------------------------------------------------------------

@app.get("/api/ai/overview")
def get_ai_overview(user: str = Depends(auth.require_user)) -> dict:
    return colibri.overview()


@app.post("/api/ai/register")
def post_ai_register(user: str = Depends(auth.require_user)) -> dict:
    res = colibri.ensure_registration(user)
    return {"result": res, "registration": colibri.registration()}


@app.post("/api/ai/models/use")
def post_ai_model_use(body: AIModelUseIn, user: str = Depends(auth.require_user)) -> dict:
    return colibri.model_use(body.model_dump(), user)


@app.post("/api/ai/models/download")
def post_ai_model_download(body: AIModelDownloadIn, user: str = Depends(auth.require_user)) -> dict:
    return colibri.model_download(body.model_dump(), user)


@app.post("/api/ai/models/jobs/{job_id}/cancel")
def post_ai_job_cancel(job_id: str, user: str = Depends(auth.require_user)) -> dict:
    return colibri.job_cancel(job_id, user)


@app.get("/api/ai/models/search")
def get_ai_model_search(q: str = Query(""), user: str = Depends(auth.require_user)) -> dict:
    return colibri.model_search(q)


@app.get("/api/ai/models/files")
def get_ai_model_files(repo: str = Query(...), user: str = Depends(auth.require_user)) -> dict:
    return colibri.model_files(repo)


@app.post("/api/ai/measure")
def post_ai_measure(user: str = Depends(auth.require_user)) -> dict:
    return colibri.measure()


@app.post("/api/ai/engine/action")
def post_ai_engine_action(body: AIEngineActionIn, user: str = Depends(auth.require_user)) -> dict:
    reg = colibri.ensure_registration(user)
    if not reg.get("registered"):
        raise HTTPException(status_code=400, detail="Colibri is not configured or could not be registered")
    cloud.instance_action(reg["instance_id"], body.action, user)
    return {"ok": True, "action": body.action, "registration": colibri.registration()}


@app.get("/api/alerts/channels")
def get_alert_channels(user: str = Depends(auth.require_user)) -> dict:
    return {"channels": alerts.list_channels(), "events": list(alerts.ALERT_EVENTS), "types": list(alerts.CHANNEL_TYPES)}


@app.post("/api/alerts/channels")
def post_alert_channel(body: AlertChannelIn, user: str = Depends(auth.require_user)) -> dict:
    return alerts.create_channel(body.model_dump(), user)


@app.patch("/api/alerts/channels/{channel_id}")
def patch_alert_channel(channel_id: str, body: AlertChannelPatch, user: str = Depends(auth.require_user)) -> dict:
    return alerts.update_channel(channel_id, body.model_dump(exclude_none=True), user)


@app.delete("/api/alerts/channels/{channel_id}")
def remove_alert_channel(channel_id: str, user: str = Depends(auth.require_user)) -> dict:
    return alerts.delete_channel(channel_id, user)


@app.post("/api/alerts/channels/{channel_id}/test")
def test_alert_channel(channel_id: str, user: str = Depends(auth.require_user)) -> dict:
    return alerts.test_channel(channel_id, user)


@app.get("/api/alerts/deliveries")
def get_alert_deliveries(limit: int = Query(80, ge=1, le=300), user: str = Depends(auth.require_user)) -> dict:
    return {"deliveries": alerts.list_deliveries(limit)}


# ---------------------------------------------------------------------------
# Scheduled jobs and backups
# ---------------------------------------------------------------------------

@app.get("/api/jobs")
def get_jobs(user: str = Depends(auth.require_user)) -> dict:
    types = [{"key": k, **v} for k, v in scheduler.JOB_TYPES.items()]
    return {"jobs": scheduler.list_jobs(), "types": types}


@app.post("/api/jobs")
def post_job(body: JobIn, user: str = Depends(auth.require_user)) -> dict:
    return scheduler.create_job(body.model_dump(), user)


@app.patch("/api/jobs/{job_id}")
def patch_job(job_id: str, body: JobPatch, user: str = Depends(auth.require_user)) -> dict:
    return scheduler.update_job(job_id, body.model_dump(exclude_none=True), user)


@app.delete("/api/jobs/{job_id}")
def remove_job(job_id: str, user: str = Depends(auth.require_user)) -> dict:
    return scheduler.delete_job(job_id, user)


@app.post("/api/jobs/{job_id}/run")
def run_job_now(job_id: str, user: str = Depends(auth.require_user)) -> dict:
    return scheduler.run_job(job_id, "manual")


@app.get("/api/job-runs")
def get_job_runs(limit: int = Query(80, ge=1, le=300), job_id: str | None = None, user: str = Depends(auth.require_user)) -> dict:
    return {"runs": scheduler.list_runs(limit, job_id)}


@app.get("/api/backups")
def get_backups(limit: int = Query(60, ge=1, le=200), user: str = Depends(auth.require_user)) -> dict:
    return {"backups": scheduler.list_backups(limit)}


@app.post("/api/volumes/{volume_id}/backup")
def backup_volume_now(volume_id: str, user: str = Depends(auth.require_user)) -> dict:
    return scheduler.backup_volume_now(volume_id, user)


@app.post("/api/backups/{backup_id}/restore")
def restore_backup(backup_id: str, user: str = Depends(auth.require_user)) -> dict:
    return scheduler.restore_backup(backup_id, user)


@app.delete("/api/backups/{backup_id}")
def remove_backup(backup_id: str, user: str = Depends(auth.require_user)) -> dict:
    return scheduler.delete_backup(backup_id, user)


@app.get("/api/backups/{backup_id}/download")
def download_backup(backup_id: str, user: str = Depends(auth.require_user)) -> FileResponse:
    path, filename = scheduler.backup_file_for_download(backup_id)
    return FileResponse(path, media_type="application/gzip", filename=filename)


# ---------------------------------------------------------------------------
# Node toolkit (ports, firewall, automation, events, updates, users, disk)
# ---------------------------------------------------------------------------

@app.get("/api/nodes/linux/ports")
def linux_ports(user: str = Depends(auth.require_user)) -> dict:
    return node_extras.linux_ports()


@app.get("/api/nodes/linux/firewall")
def linux_firewall(user: str = Depends(auth.require_user)) -> dict:
    return node_extras.linux_firewall()


@app.get("/api/nodes/linux/automation")
def linux_automation(user: str = Depends(auth.require_user)) -> dict:
    return node_extras.linux_automation()


@app.get("/api/nodes/linux/updates")
def linux_updates(refresh: bool = False, user: str = Depends(auth.require_user)) -> dict:
    return node_extras.linux_updates(force=refresh)


@app.get("/api/nodes/linux/users")
def linux_users(user: str = Depends(auth.require_user)) -> dict:
    return node_extras.linux_users()


@app.get("/api/nodes/linux/disk")
def linux_disk(path: str | None = Query(None), refresh: bool = False, user: str = Depends(auth.require_user)) -> dict:
    try:
        return node_extras.linux_disk_usage(path or os.path.expanduser("~"), force=refresh)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/nodes/windows/ports")
def windows_ports(user: str = Depends(auth.require_user)) -> dict:
    return node_extras.windows_ports()


@app.get("/api/nodes/windows/tasks")
def windows_tasks(refresh: bool = False, user: str = Depends(auth.require_user)) -> dict:
    return node_extras.windows_tasks(force=refresh)


@app.post("/api/nodes/windows/tasks/action")
def windows_task_action(body: TaskActionIn, user: str = Depends(auth.require_user)) -> dict:
    try:
        res = node_extras.windows_task_action(body.path, body.name, body.action)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        audit.log_event("win_task.action", f"{body.action} {body.path}{body.name}", "error", str(exc)[:300], None, user)
        raise HTTPException(status_code=502, detail=f"Windows Task Scheduler: {exc}") from exc
    audit.log_event("win_task.action", f"{body.path}{body.name}", "ok", f"Task {body.action}", None, user)
    return res


@app.get("/api/nodes/windows/events")
def windows_events(log: str = "System", level: str = "error", limit: int = Query(60, ge=1, le=150), refresh: bool = False, user: str = Depends(auth.require_user)) -> dict:
    return node_extras.windows_events(log, level, limit, force=refresh)


@app.get("/api/nodes/windows/firewall")
def windows_firewall(refresh: bool = False, user: str = Depends(auth.require_user)) -> dict:
    return node_extras.windows_firewall(force=refresh)


@app.post("/api/nodes/windows/firewall/action")
def windows_firewall_action(body: FirewallActionIn, user: str = Depends(auth.require_user)) -> dict:
    try:
        res = node_extras.windows_firewall_action(body.name, body.action)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        audit.log_event("win_firewall.action", f"{body.action} {body.name}", "error", str(exc)[:300], None, user)
        raise HTTPException(status_code=502, detail=f"Windows Firewall: {exc}") from exc
    audit.log_event("win_firewall.action", body.name, "ok", f"Firewall rule {body.action}d", None, user)
    return res


@app.get("/api/nodes/windows/startup")
def windows_startup(refresh: bool = False, user: str = Depends(auth.require_user)) -> dict:
    return node_extras.windows_startup(force=refresh)


@app.get("/api/nodes/windows/updates")
def windows_updates(refresh: bool = False, user: str = Depends(auth.require_user)) -> dict:
    return node_extras.windows_updates(force=refresh)


# ---------------------------------------------------------------------------
# Builds, webhooks, metrics, logs and remote access
# ---------------------------------------------------------------------------

@app.get("/api/builds")
def get_builds(user: str = Depends(auth.require_user)) -> dict:
    return {"builds": builds.list_builds()}


@app.post("/api/builds")
def post_build(body: BuildIn, user: str = Depends(auth.require_user)) -> dict:
    return builds.create_build(body.model_dump(), user)


@app.patch("/api/builds/{build_id}")
def patch_build(build_id: str, body: BuildPatch, user: str = Depends(auth.require_user)) -> dict:
    return builds.update_build(build_id, body.model_dump(exclude_unset=True), user)


@app.delete("/api/builds/{build_id}")
def remove_build(build_id: str, user: str = Depends(auth.require_user)) -> dict:
    return builds.delete_build(build_id, user)


@app.get("/api/builds/{build_id}")
def get_one_build(build_id: str, user: str = Depends(auth.require_user)) -> dict:
    return builds.get_build(build_id)


@app.post("/api/builds/{build_id}/build")
def run_build(build_id: str, user: str = Depends(auth.require_user)) -> dict:
    return builds.start_build(build_id, "manual", user)


@app.post("/api/builds/{build_id}/rotate-webhook")
def rotate_build_webhook(build_id: str, user: str = Depends(auth.require_user)) -> dict:
    return builds.rotate_webhook_secret(build_id, user)


@app.post("/api/hooks/github/{build_id}")
async def github_webhook(build_id: str, request: Request) -> dict:
    raw = await request.body()
    return builds.handle_github_webhook(build_id, request.headers, raw)


@app.get("/metrics")
def prometheus_metrics(request: Request) -> Response:
    token = config.metrics_token()
    if token:
        supplied = ""
        authz = request.headers.get("authorization") or ""
        if authz.lower().startswith("bearer "):
            supplied = authz[7:].strip()
        if not supplied:
            supplied = request.query_params.get("token") or ""
        if not hmac.compare_digest(supplied, token):
            return JSONResponse({"detail": "Metrics token required"}, status_code=401, headers={"WWW-Authenticate": "Bearer"})
    return Response(metrics_exporter.render_metrics(), media_type="text/plain; version=0.0.4; charset=utf-8")


@app.get("/api/metrics/history")
def metrics_history(node: str = "linux", minutes: int = Query(60, ge=5, le=10080), user: str = Depends(auth.require_user)) -> dict:
    try:
        return metrics_hub.persisted_history(node, minutes)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/logs/search")
def search_logs(q: str = "", node: str | None = None, source: str | None = None, instance_id: str | None = None,
                subsystem_id: str | None = None, limit: int = Query(100, ge=1, le=300), minutes: int = Query(1440, ge=1, le=10080),
                user: str = Depends(auth.require_user)) -> dict:
    return logs_store.search(q=q, node=node, source=source, instance_id=instance_id, subsystem_id=subsystem_id, limit=limit, minutes=minutes)


@app.get("/api/logs/sources")
def log_sources(user: str = Depends(auth.require_user)) -> dict:
    return {"sources": logs_store.sources()}


@app.get("/api/auth/providers")
def auth_providers() -> dict:
    return {"github_oauth": access.oauth_public_enabled()}


@app.get("/api/auth/oauth/github/start")
def github_oauth_start(request: Request) -> RedirectResponse:
    return access.oauth_start(request)


@app.get("/api/auth/oauth/github/callback")
def github_oauth_callback(request: Request, code: str | None = None, state: str | None = None, error: str | None = None) -> RedirectResponse:
    return access.oauth_callback(request, code, state, error)


@app.get("/api/access/status")
def access_status(request: Request, user: str = Depends(auth.require_user)) -> dict:
    return access.access_status(request)


@app.get("/api/access/settings")
def access_settings_get(request: Request, user: str = Depends(auth.require_user)) -> dict:
    return access.public_view(request)


@app.patch("/api/access/settings")
def access_settings_patch(body: dict[str, Any], request: Request, user: str = Depends(auth.require_user)) -> dict:
    return access.update_settings(body, request, user)


@app.post("/api/access/tailscale/serve")
def tailscale_serve_enable(user: str = Depends(auth.require_user)) -> dict:
    return access.tailscale_enable(user)


@app.delete("/api/access/tailscale/serve")
def tailscale_serve_disable(user: str = Depends(auth.require_user)) -> dict:
    return access.tailscale_disable(user)


@app.get("/api/access/caddyfile")
def access_caddyfile(user: str = Depends(auth.require_user)) -> dict:
    return access.caddyfile()


# ---------------------------------------------------------------------------
# SPA + docs helpers
# ---------------------------------------------------------------------------

@app.get("/favicon.ico", include_in_schema=False)
def favicon() -> FileResponse:
    return FileResponse(config.WEB_DIR / "assets" / "favicon.svg", media_type="image/svg+xml")


@app.get("/", include_in_schema=False)
def index() -> FileResponse:
    return FileResponse(config.WEB_DIR / "index.html", headers={"Cache-Control": "no-store"})


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("app.main:app", host=config.HOST, port=config.PORT, log_level="info")
