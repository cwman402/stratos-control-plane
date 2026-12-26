"""Blueprints (one-click cross-OS stacks), deployments and rollback."""
from __future__ import annotations

import copy
import json
import re
import secrets
import shlex
import threading
import time
from typing import Any

from . import alerts, audit, cloud, config, db, health

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,28}[a-z0-9]$")
IMAGE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/:@-]{0,180}$")
BUILD_PLACEHOLDER_RE = re.compile(r"^\{\{build:([a-z0-9][a-z0-9-]{0,28}[a-z0-9])\}\}$")
ENV_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
COLORS = ("teal", "violet", "blue", "amber", "rose", "lime", "cyan", "orange")
ICONS = ("blocks", "globe", "app-window", "terminal", "layers", "box", "server", "cloud-cog", "workflow", "router")
_lock = threading.RLock()


class BlueprintError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.message = message
        self.status = status


def _id() -> str:
    return "bp-" + secrets.token_hex(4)


def _now() -> str:
    return db.utcnow()


def _default_health(**kw) -> dict:
    h = {"kind": "http", "path": "/", "expected_status": "2xx", "interval_s": 15, "timeout_s": 5,
         "failure_threshold": 3, "auto_restart": True, "restart_cooldown_s": 60}
    h.update(kw)
    return h


def _health_off() -> dict:
    return {"kind": "http", "path": "/", "expected_status": "2xx", "interval_s": 20, "timeout_s": 5,
            "failure_threshold": 3, "auto_restart": False, "restart_cooldown_s": 60}


# ---------------------------------------------------------------------------
# Built-in blueprints
# ---------------------------------------------------------------------------

_BUILTINS: list[dict] = [
    {
        "name": "cross-os-starter",
        "title": "Cross-OS Starter",
        "description": "Nginx on Linux plus an HTTP echo API on Windows, each behind the gateway, auto-restarted by health checks, with a shared data volume.",
        "category": "Starter",
        "icon": "globe",
        "definition": {
            "description": "Cross-OS starter stack — Nginx on Linux and an echo API on Windows, health-monitored and wired through the gateway.",
            "color": "teal",
            "quota": {"quota_vcpu": 4, "quota_memory_mb": 4096, "quota_instances": 10, "quota_volumes": 6},
            "volumes": [{"name": "app-data", "node": "linux"}],
            "instances": [
                {"name": "web", "node": "linux", "template": "nginx", "image": "nginx:alpine", "command": "", "cpu": 0.25, "memory_mb": 256,
                 "port": 80, "publish_service": True, "volume": "app-data", "mount_path": "/usr/share/nginx/html", "env": {},
                 "health": _default_health()},
                {"name": "win-api", "node": "windows", "template": "echo", "command": "", "cpu": 0.25, "memory_mb": 256,
                 "publish_service": True, "env": {}, "health": _default_health()},
            ],
        },
    },
    {
        "name": "nginx-site",
        "title": "Nginx Site",
        "description": "A single health-monitored Nginx container on Linux with persistent web-root storage and an automatic gateway route.",
        "category": "Linux",
        "icon": "server",
        "definition": {
            "description": "Nginx site — Linux container with a persistent web root and health-check auto-restart.",
            "color": "amber",
            "quota": {"quota_vcpu": 2, "quota_memory_mb": 2048, "quota_instances": 5, "quota_volumes": 3},
            "volumes": [{"name": "site-data", "node": "linux"}],
            "instances": [
                {"name": "site", "node": "linux", "template": "nginx", "image": "nginx:alpine", "command": "", "cpu": 0.25, "memory_mb": 256,
                 "port": 80, "publish_service": True, "volume": "site-data", "mount_path": "/usr/share/nginx/html", "env": {"SITE_MODE": "static"},
                 "health": _default_health(path="/", failure_threshold=3, auto_restart=True)},
            ],
        },
    },
    {
        "name": "linux-api-stack",
        "title": "Linux API + Worker",
        "description": "A Python HTTP API container with persistent /app data and an Alpine background worker. The API is health-monitored and published on the gateway.",
        "category": "Linux",
        "icon": "terminal",
        "definition": {
            "description": "Linux API stack — Python HTTP server plus an Alpine worker sharing persistent storage.",
            "color": "violet",
            "quota": {"quota_vcpu": 2, "quota_memory_mb": 2048, "quota_instances": 8, "quota_volumes": 4},
            "volumes": [{"name": "api-data", "node": "linux"}],
            "instances": [
                {"name": "api", "node": "linux", "template": "custom", "image": "python:3.12-alpine",
                 "command": "python3 -m http.server 8000 --directory /app", "cpu": 0.25, "memory_mb": 256,
                 "port": 8000, "publish_service": True, "volume": "api-data", "mount_path": "/app",
                 "env": {"APP_ENV": "production", "SERVICE_ROLE": "api"}, "health": _default_health()},
                {"name": "worker", "node": "linux", "template": "alpine", "image": "alpine:3.20",
                 "command": "while true; do echo \"$SERVICE_ROLE heartbeat $(date -u +%FT%TZ)\"; sleep 30; done",
                 "cpu": 0.25, "memory_mb": 128, "publish_service": False, "env": {"SERVICE_ROLE": "worker"}},
            ],
        },
    },
    {
        "name": "windows-automation",
        "title": "Windows Automation Lab",
        "description": "A Windows HTTP echo API on the gateway plus a supervised PowerShell heartbeat worker writing to its log every few seconds.",
        "category": "Windows",
        "icon": "app-window",
        "definition": {
            "description": "Windows automation lab — echo API and a scheduled PowerShell heartbeat worker, both supervised by Stratos.",
            "color": "blue",
            "quota": {"quota_vcpu": 2, "quota_memory_mb": 2048, "quota_instances": 8, "quota_volumes": 2},
            "volumes": [],
            "instances": [
                {"name": "win-api", "node": "windows", "template": "echo", "command": "", "cpu": 0.25, "memory_mb": 256,
                 "publish_service": True, "env": {}, "health": _default_health()},
                {"name": "win-ticker", "node": "windows", "template": "custom",
                 "command": "$n = 0\nwhile ($true) { $n++; Write-Output (\"heartbeat {0} at {1}\" -f $n, (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')); Start-Sleep -Seconds 5 }",
                 "cpu": 0.25, "memory_mb": 256, "publish_service": False, "env": {"SERVICE_ROLE": "ticker"}},
            ],
        },
    },
]


def _builtin_public(bp: dict) -> dict:
    return {
        "id": "bp-builtin-" + bp["name"], "name": bp["name"], "title": bp["title"],
        "description": bp["description"], "category": bp["category"], "icon": bp["icon"],
        "builtin": True, "definition": bp["definition"], "created_at": None,
    }


# ---------------------------------------------------------------------------
# Definition validation / normalisation
# ---------------------------------------------------------------------------

def _norm_name(value: Any, field: str) -> str:
    name = str(value or "").strip().lower()
    if not NAME_RE.match(name):
        raise BlueprintError(f"{field} must be 2–30 lowercase letters, numbers or hyphens, starting and ending with a letter or number", 422)
    return name


def _norm_health(raw: Any) -> dict:
    if not isinstance(raw, dict):
        raise BlueprintError("health must be an object", 422)
    h = _health_off()
    h.update(raw)
    if h.get("kind") not in ("http", "tcp"):
        raise BlueprintError("health.kind must be http or tcp", 422)
    path = str(h.get("path") or "/")
    if h["kind"] == "http" and (not path.startswith("/") or len(path) > 300):
        raise BlueprintError("health.path must start with /", 422)
    exp = str(h.get("expected_status") or "2xx").lower().replace(" ", "")
    if not re.match(r"^([1-5]xx|[1-5]\d\d)(,([1-5]xx|[1-5]\d\d))*$", exp):
        raise BlueprintError("health.expected_status must look like 2xx, 200 or 2xx,3xx", 422)
    ranges = {"interval_s": (5, 3600), "timeout_s": (1, 30), "failure_threshold": (1, 20), "restart_cooldown_s": (10, 7200)}
    out = {"kind": h["kind"], "path": path, "expected_status": exp}
    for key, (lo, hi) in ranges.items():
        try:
            val = int(h.get(key))
        except (TypeError, ValueError) as exc:
            raise BlueprintError(f"health.{key} must be an integer", 422) from exc
        if not (lo <= val <= hi):
            raise BlueprintError(f"health.{key} must be between {lo} and {hi}", 422)
        out[key] = val
    out["auto_restart"] = bool(h.get("auto_restart"))
    return out


def normalize_definition(raw: Any) -> dict:
    if not isinstance(raw, dict):
        raise BlueprintError("Blueprint definition must be a JSON object", 422)
    color = str(raw.get("color") or "teal").lower()
    if color not in COLORS:
        raise BlueprintError("definition.color is unknown", 422)
    quotas_in = raw.get("quota") if isinstance(raw.get("quota"), dict) else {}
    quota = {
        "quota_vcpu": float(quotas_in.get("quota_vcpu", config.DEFAULT_QUOTA["quota_vcpu"])),
        "quota_memory_mb": int(quotas_in.get("quota_memory_mb", config.DEFAULT_QUOTA["quota_memory_mb"])),
        "quota_instances": int(quotas_in.get("quota_instances", config.DEFAULT_QUOTA["quota_instances"])),
        "quota_volumes": int(quotas_in.get("quota_volumes", config.DEFAULT_QUOTA["quota_volumes"])),
    }
    if not (0.25 <= quota["quota_vcpu"] <= 128):
        raise BlueprintError("quota_vcpu must be between 0.25 and 128", 422)
    if not (128 <= quota["quota_memory_mb"] <= 262144):
        raise BlueprintError("quota_memory_mb must be between 128 and 262144", 422)
    if not (1 <= quota["quota_instances"] <= 200):
        raise BlueprintError("quota_instances must be between 1 and 200", 422)
    if not (0 <= quota["quota_volumes"] <= 200):
        raise BlueprintError("quota_volumes must be between 0 and 200", 422)

    volumes_out: list[dict] = []
    vol_names: dict[str, str] = {}
    for v in raw.get("volumes") or []:
        if not isinstance(v, dict):
            raise BlueprintError("Each volume must be an object", 422)
        name = _norm_name(v.get("name"), "Volume name")
        node = str(v.get("node") or "linux").lower()
        if node not in ("linux", "windows", "shared"):
            raise BlueprintError("Volume node must be linux, windows or shared", 422)
        if name in vol_names:
            raise BlueprintError(f"Duplicate volume name '{name}' in blueprint", 422)
        vol_names[name] = node
        entry = {"name": name, "node": node}
        if node == "shared":
            drive = str(v.get("drive") or "T").strip().rstrip(":\\/").upper()
            if not re.match(r"^[A-Z]$", drive):
                raise BlueprintError(f"Volume '{name}': shared drive must be a single Windows drive letter", 422)
            entry["drive"] = drive
        volumes_out.append(entry)
    if len(volumes_out) > quota["quota_volumes"]:
        raise BlueprintError(f"Blueprint defines {len(volumes_out)} volume(s) but quota_volumes is {quota['quota_volumes']}", 422)

    instances_out: list[dict] = []
    names: set[str] = set()
    for inst in raw.get("instances") or []:
        if not isinstance(inst, dict):
            raise BlueprintError("Each instance must be an object", 422)
        if "secret_ids" in inst or "secrets" in inst:
            raise BlueprintError("Secrets are managed per subsystem and are not embedded in blueprints", 422)
        name = _norm_name(inst.get("name"), "Instance name")
        if name in names:
            raise BlueprintError(f"Duplicate instance name '{name}' in blueprint", 422)
        names.add(name)
        node = str(inst.get("node") or "linux").lower()
        if node not in ("linux", "windows"):
            raise BlueprintError(f"Instance '{name}': node must be linux or windows", 422)
        try:
            cpu = float(inst.get("cpu", 0.25))
            memory_mb = int(inst.get("memory_mb", 256))
        except (TypeError, ValueError) as exc:
            raise BlueprintError(f"Instance '{name}': cpu and memory_mb must be numbers", 422) from exc
        if not (0.05 <= cpu <= 64) or not (32 <= memory_mb <= 131072):
            raise BlueprintError(f"Instance '{name}': cpu/memory out of range", 422)
        env_in = inst.get("env") or {}
        if not isinstance(env_in, dict):
            raise BlueprintError(f"Instance '{name}': env must be an object", 422)
        env: dict[str, str] = {}
        for k, v in env_in.items():
            key = str(k)
            if not ENV_RE.match(key):
                raise BlueprintError(f"Instance '{name}': invalid env key '{key}'", 422)
            val = str(v)
            if len(val) > 4000:
                raise BlueprintError(f"Instance '{name}': env value for {key} is too long", 422)
            env[key] = val
        publish = bool(inst.get("publish_service", False))
        port = inst.get("port")
        if port in ("", 0, "0"):
            port = None
        if port is not None:
            try:
                port = int(port)
            except (TypeError, ValueError) as exc:
                raise BlueprintError(f"Instance '{name}': port must be an integer", 422) from exc
            if not (1 <= port <= 65535):
                raise BlueprintError(f"Instance '{name}': port must be 1–65535", 422)
        item: dict[str, Any] = {
            "name": name, "node": node, "cpu": cpu, "memory_mb": memory_mb, "env": env,
            "publish_service": publish, "port": port,
        }
        if node == "linux":
            image = str(inst.get("image") or "").strip()
            if not (IMAGE_RE.match(image) or BUILD_PLACEHOLDER_RE.match(image)):
                raise BlueprintError(f"Instance '{name}': a valid container image (or {{build:<name>}} placeholder) is required", 422)
            command = str(inst.get("command") or "")
            if len(command) > 4000:
                raise BlueprintError(f"Instance '{name}': command is too long", 422)
            if publish and port is None:
                raise BlueprintError(f"Instance '{name}': a container port is required when publish_service is true", 422)
            host_network = bool(inst.get("host_network", False))
            command_mode = str(inst.get("command_mode") or "shell").lower()
            if command_mode not in ("shell", "argv"):
                raise BlueprintError(f"Instance '{name}': command_mode must be shell or argv", 422)
            if command_mode == "argv" and command.strip():
                try:
                    if not shlex.split(command):
                        raise ValueError("empty command")
                except ValueError as exc:
                    raise BlueprintError(f"Instance '{name}': command could not be parsed as argv: {exc}", 422) from exc
            volume = inst.get("volume")
            if volume:
                volume = str(volume)
                if volume not in vol_names:
                    raise BlueprintError(f"Instance '{name}': volume '{volume}' is not declared in volumes", 422)
                if vol_names[volume] not in ("linux", "shared"):
                    raise BlueprintError(f"Instance '{name}': only Linux or shared-drive volumes can be attached to Linux containers", 422)
            mount_path = str(inst.get("mount_path") or "/data")
            if volume and (not mount_path.startswith("/") or mount_path == "/" or ".." in mount_path.split("/") or ":" in mount_path):
                raise BlueprintError(f"Instance '{name}': mount_path must be a safe absolute path", 422)
            item.update({"kind": "container", "image": image, "template": str(inst.get("template") or "custom")[:40], "command": command,
                         "command_mode": command_mode, "host_network": host_network})
            if volume:
                item.update({"volume": volume, "mount_path": mount_path})
        else:
            template = str(inst.get("template") or "echo").lower()
            if template not in ("echo", "custom"):
                raise BlueprintError(f"Instance '{name}': template must be echo or custom for Windows", 422)
            command = str(inst.get("command") or "")
            if template == "custom" and not command.strip():
                raise BlueprintError(f"Instance '{name}': custom Windows instances need a PowerShell command", 422)
            if len(command) > 14000:
                raise BlueprintError(f"Instance '{name}': PowerShell command is too long", 422)
            if publish and template == "echo" and port is None:
                item["port"] = None  # auto-assigned at deploy time
            elif publish and port is None:
                raise BlueprintError(f"Instance '{name}': a listen port is required to publish a custom Windows command", 422)
            volume = inst.get("volume")
            if volume:
                volume = str(volume)
                if volume not in vol_names:
                    raise BlueprintError(f"Instance '{name}': volume '{volume}' is not declared in volumes", 422)
                if vol_names[volume] not in ("windows", "shared"):
                    raise BlueprintError(f"Instance '{name}': only Windows or shared-drive volumes can be attached to Windows processes", 422)
                item["volume"] = volume
            item.update({"kind": "process", "image": "powershell-http-echo" if template == "echo" else "powershell", "template": template, "command": command})
        if inst.get("health") is not None:
            if not publish:
                raise BlueprintError(f"Instance '{name}': health checks require a published service", 422)
            item["health"] = _norm_health(inst.get("health"))
        instances_out.append(item)

    if len(instances_out) > quota["quota_instances"]:
        raise BlueprintError(f"Blueprint defines {len(instances_out)} instance(s) but quota_instances is {quota['quota_instances']}", 422)
    if sum(i["cpu"] for i in instances_out) > quota["quota_vcpu"] + 1e-9:
        raise BlueprintError("Blueprint instances exceed quota_vcpu", 422)
    if sum(i["memory_mb"] for i in instances_out) > quota["quota_memory_mb"]:
        raise BlueprintError("Blueprint instances exceed quota_memory_mb", 422)
    return {
        "description": str(raw.get("description") or "").strip()[:280],
        "color": color,
        "quota": quota,
        "volumes": volumes_out,
        "instances": instances_out,
    }


# ---------------------------------------------------------------------------
# Blueprint CRUD
# ---------------------------------------------------------------------------

def _custom_row(bp_id: str):
    row = db.q1("SELECT * FROM blueprints WHERE id = ?", (bp_id,))
    if not row:
        raise BlueprintError("Blueprint not found", 404)
    return row


def _custom_public(row: Any) -> dict:
    try:
        definition = json.loads(row["definition_json"])
    except Exception:
        definition = {}
    return {
        "id": row["id"], "name": row["name"], "title": row["title"], "description": row["description"],
        "category": row["category"], "icon": row["icon"], "builtin": False, "definition": definition,
        "created_at": row["created_at"],
    }


def list_blueprints() -> list[dict]:
    out = [_builtin_public(bp) for bp in _BUILTINS]
    out += [_custom_public(r) for r in db.q("SELECT * FROM blueprints ORDER BY created_at DESC")]
    return out


def get_blueprint(bp_id: str) -> dict:
    for bp in _BUILTINS:
        if "bp-builtin-" + bp["name"] == bp_id or bp["name"] == bp_id:
            return _builtin_public(bp)
    return _custom_public(_custom_row(bp_id))


def create_blueprint(data: dict, actor: str = "admin") -> dict:
    name = _norm_name(data.get("name"), "Blueprint name")
    title = str(data.get("title") or name).strip()[:70] or name
    description = str(data.get("description") or "").strip()[:280]
    category = str(data.get("category") or "Custom").strip()[:30] or "Custom"
    icon = str(data.get("icon") or "blocks").strip()
    if icon not in ICONS:
        icon = "blocks"
    definition = normalize_definition(data.get("definition"))
    bid = _id()
    now = _now()
    try:
        with _lock:
            if any(bp["name"] == name for bp in _BUILTINS) or db.q1("SELECT 1 AS x FROM blueprints WHERE name = ?", (name,)):
                raise BlueprintError(f"A blueprint named '{name}' already exists", 409)
            with db.tx() as conn:
                conn.execute(
                    "INSERT INTO blueprints (id, name, title, description, category, icon, definition_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (bid, name, title, description, category, icon, json.dumps(definition), now),
                )
    except BlueprintError as exc:
        audit.log_event("blueprint.create", name, "error", exc.message, None, actor)
        raise
    audit.log_event("blueprint.create", f"{title} ({bid})", "ok", f"Custom blueprint · {len(definition['instances'])} instance(s)", None, actor)
    return _custom_public(_custom_row(bid))


def delete_blueprint(bp_id: str, actor: str = "admin") -> dict:
    if bp_id.startswith("bp-builtin-"):
        raise BlueprintError("Built-in blueprints cannot be deleted", 403)
    with _lock:
        row = _custom_row(bp_id)
        with db.tx() as conn:
            conn.execute("DELETE FROM blueprints WHERE id = ?", (bp_id,))
    audit.log_event("blueprint.delete", f"{row['title']} ({bp_id})", "ok", "Custom blueprint deleted", None, actor)
    return {"ok": True, "id": bp_id}


def save_from_subsystem(sid: str, data: dict, actor: str = "admin") -> dict:
    sub = db.q1("SELECT * FROM subsystems WHERE id = ?", (sid,))
    if not sub:
        raise BlueprintError("Subsystem not found", 404)
    name = _norm_name(data.get("name") or f"{sub['name']}-blueprint"[:30].rstrip("-"), "Blueprint name")
    title = str(data.get("title") or f"{sub['name']} blueprint").strip()[:70]
    description = str(data.get("description") or f"Saved from subsystem '{sub['name']}'.").strip()[:280]
    icon = str(data.get("icon") or "blocks")
    if icon not in ICONS:
        icon = "blocks"
    vols = {v["id"]: v for v in db.q("SELECT * FROM volumes WHERE subsystem_id = ? ORDER BY created_at", (sid,))}
    definition: dict[str, Any] = {
        "description": sub["description"],
        "color": sub["color"],
        "quota": {"quota_vcpu": float(sub["quota_vcpu"]), "quota_memory_mb": int(sub["quota_memory_mb"]),
                  "quota_instances": int(sub["quota_instances"]), "quota_volumes": int(sub["quota_volumes"])},
        "volumes": [
            ({"name": v["name"], "node": v["node"]} |
             ({"drive": str(v["windows_path"] or "T")[0].upper()} if v["node"] == "shared" else {}))
            for v in vols.values()
        ],
        "instances": [],
    }
    for inst in db.q("SELECT * FROM instances WHERE subsystem_id = ? ORDER BY created_at", (sid,)):
        try:
            env = json.loads(inst["env_json"] or "{}")
        except Exception:
            env = {}
        # Instances launched with secrets must not leak secret values into blueprints.
        secret_ids = []
        try:
            secret_ids = json.loads(inst["secret_ids_json"] or "[]")
        except Exception:
            pass
        if secret_ids:
            names = [r["name"] for r in db.q("SELECT name FROM secrets WHERE id IN (%s)" % ",".join("?" * len(secret_ids)), secret_ids)]
            for nm in names:
                env.pop(nm, None)
        svc = db.q1("SELECT * FROM services WHERE instance_id = ?", (inst["id"],))
        item: dict[str, Any] = {
            "name": inst["name"], "node": inst["node"], "cpu": float(inst["cpu"]), "memory_mb": int(inst["memory_mb"]),
            "env": env, "publish_service": bool(svc), "template": inst["template"] or "custom",
        }
        if inst["node"] == "linux":
            item["image"] = inst["image"]
            item["command"] = inst["command"] or ""
            item["command_mode"] = inst["command_mode"] if "command_mode" in inst.keys() else "shell"
            if "host_network" in inst.keys() and inst["host_network"]:
                item["host_network"] = True
            if inst["volume_id"] and inst["volume_id"] in vols:
                item["volume"] = vols[inst["volume_id"]]["name"]
                item["mount_path"] = inst["mount_path"] or "/data"
            if inst["container_port"] is not None:
                item["port"] = int(inst["container_port"])
        else:
            if inst["command"]:
                item["command"] = inst["command"]
            if inst["volume_id"] and inst["volume_id"] in vols:
                item["volume"] = vols[inst["volume_id"]]["name"]
            if inst["host_port"] is not None and item["publish_service"]:
                item["port"] = int(inst["host_port"])
        if svc:
            hc = db.q1("SELECT * FROM health_checks WHERE service_id = ?", (svc["id"],))
            if hc:
                item["health"] = {
                    "kind": hc["kind"], "path": hc["path"], "expected_status": hc["expected_status"],
                    "interval_s": int(hc["interval_s"]), "timeout_s": int(hc["timeout_s"]),
                    "failure_threshold": int(hc["failure_threshold"]), "auto_restart": bool(hc["auto_restart"]),
                    "restart_cooldown_s": int(hc["restart_cooldown_s"]),
                }
        definition["instances"].append(item)
    normalized = normalize_definition(definition)
    return create_blueprint({
        "name": name, "title": title, "description": description, "category": "Custom", "icon": icon, "definition": normalized,
    }, actor)


# ---------------------------------------------------------------------------
# Deployments
# ---------------------------------------------------------------------------

def _dep_id() -> str:
    return "dep-" + secrets.token_hex(4)


def _dep_dict(row: Any, full: bool = True) -> dict:
    d = {
        "id": row["id"], "blueprint_id": row["blueprint_id"], "blueprint_name": row["blueprint_name"],
        "blueprint_title": row["blueprint_title"], "subsystem_id": row["subsystem_id"], "subsystem_name": row["subsystem_name"],
        "status": row["status"], "error": row["error"], "rollback_of": row["rollback_of"],
        "rolled_back": bool(row["rolled_back"]), "created_at": row["created_at"], "finished_at": row["finished_at"],
        "duration_ms": row["duration_ms"],
    }
    if full:
        try:
            d["definition"] = json.loads(row["definition_json"])
        except Exception:
            d["definition"] = {}
        try:
            d["result"] = json.loads(row["result_json"] or "{}")
        except Exception:
            d["result"] = {}
    return d


def list_deployments(limit: int = 60) -> list[dict]:
    limit = max(1, min(int(limit), 200))
    return [_dep_dict(r) for r in db.q("SELECT * FROM deployments ORDER BY created_at DESC LIMIT ?", (limit,))]


def get_deployment(dep_id: str) -> dict:
    row = db.q1("SELECT * FROM deployments WHERE id = ?", (dep_id,))
    if not row:
        raise BlueprintError("Deployment not found", 404)
    return _dep_dict(row)


def _fail_deployment(dep_id: str, started: float, error: str, bp_title: str, sub_name: str, actor: str) -> None:
    finished = _now()
    dur = int((time.time() - started) * 1000)
    with db.tx() as conn:
        conn.execute(
            "UPDATE deployments SET status = 'failed', error = ?, finished_at = ?, duration_ms = ? WHERE id = ?",
            (error[:1500], finished, dur, dep_id),
        )
    audit.log_event("deployment.failed", f"{bp_title} → {sub_name}", "error", error[:500], None, actor)
    alerts.dispatch("deployment.failed", f"Stratos deployment failed: {bp_title}",
                    f"Blueprint '{bp_title}' could not be deployed as subsystem '{sub_name}'.\nError: {error[:600]}")


def _deploy(bp_id: str | None, bp_name: str | None, bp_title: str, definition: dict, sub_name: str,
            description: str, actor: str, rollback_of: str | None = None, cidr: str | None = None) -> dict:
    """Create a subsystem and apply a validated blueprint definition to it."""
    dep_id = _dep_id()
    started = time.time()
    created_at = _now()
    defn = copy.deepcopy(definition)
    defn["description"] = str(description or defn.get("description") or "")[:280]
    with db.tx() as conn:
        conn.execute(
            """INSERT INTO deployments (id, blueprint_id, blueprint_name, blueprint_title, subsystem_name, definition_json, status, rollback_of, created_at)
               VALUES (?, ?, ?, ?, ?, ?, 'deploying', ?, ?)""",
            (dep_id, bp_id, bp_name, bp_title, sub_name, json.dumps(defn), rollback_of, created_at),
        )
    created = False
    sid = None
    api_key = None
    result: dict[str, Any] = {"volumes": [], "instances": [], "services": [], "warnings": []}
    try:
        if db.q1("SELECT 1 AS x FROM subsystems WHERE name = ?", (sub_name,)):
            raise BlueprintError(f"A subsystem named '{sub_name}' already exists. Choose a different name.", 409)
        payload = {"name": sub_name, "description": defn["description"], "color": defn["color"], **defn["quota"]}
        if cidr:
            payload["cidr"] = cidr
        sub = cloud.create_subsystem(payload, actor)
        created = True
        sid = sub["id"]
        api_key = sub.get("api_key")
        vol_ids: dict[str, str] = {}
        for v in defn.get("volumes", []):
            vol_payload = {"subsystem_id": sid, "name": v["name"], "node": v["node"]}
            if v.get("drive"):
                vol_payload["drive"] = v["drive"]
            vol = cloud.create_volume(vol_payload, actor)
            vol_ids[v["name"]] = vol["id"]
            result["volumes"].append({"name": v["name"], "id": vol["id"], "node": v["node"]})
        for item in defn.get("instances", []):
            lp = {
                "subsystem_id": sid, "name": item["name"], "node": item["node"], "cpu": item["cpu"],
                "memory_mb": item["memory_mb"], "env": item.get("env") or {}, "publish_service": bool(item.get("publish_service")),
                "template": item.get("template") or "custom",
            }
            if item.get("port") is not None:
                lp["port"] = item["port"]
            if item["node"] == "linux":
                lp["image"] = item["image"]
                lp["command"] = item.get("command") or ""
                lp["command_mode"] = item.get("command_mode") or "shell"
                if item.get("host_network"):
                    lp["host_network"] = True
                if item.get("volume"):
                    lp["volume_id"] = vol_ids[item["volume"]]
                    lp["mount_path"] = item.get("mount_path") or "/data"
            else:
                lp["command"] = item.get("command") or ""
                if item.get("volume"):
                    lp["volume_id"] = vol_ids[item["volume"]]
            inst = cloud.launch_instance(lp, actor)
            rec = {
                "id": inst["id"], "name": inst["name"], "node": inst["node"], "status": inst["status"],
                "port": inst.get("host_port"), "service_id": inst.get("service_id"), "service_slug": inst.get("service_slug"),
            }
            result["instances"].append(rec)
            if rec["service_id"]:
                result["services"].append({"id": rec["service_id"], "slug": rec["service_slug"], "instance": rec["name"]})
                if item.get("health"):
                    try:
                        hc = db.q1("SELECT id FROM health_checks WHERE service_id = ?", (rec["service_id"],))
                        if hc:
                            health.update_check(hc["id"], {**item["health"], "enabled": True}, actor)
                    except Exception as exc:
                        result["warnings"].append(f"{item['name']}: health settings not applied ({exc})")
        finished = _now()
        dur = int((time.time() - started) * 1000)
        result["subsystem_id"] = sid
        with db.tx() as conn:
            conn.execute(
                "UPDATE deployments SET subsystem_id = ?, status = 'succeeded', result_json = ?, finished_at = ?, duration_ms = ? WHERE id = ?",
                (sid, json.dumps(result), finished, dur, dep_id),
            )
        audit.log_event("deployment.succeeded", f"{bp_title} → {sub_name} ({sid})", "ok",
                        f"{len(result['instances'])} instance(s), {len(result['volumes'])} volume(s), {len(result['services'])} service(s) in {dur} ms", sid, actor)
        alerts.dispatch("deployment.succeeded", f"Stratos deployed {bp_title}",
                        f"Subsystem '{sub_name}' ({sid}) is ready with {len(result['instances'])} instance(s) and {len(result['services'])} gateway service(s).")
        out = get_deployment(dep_id)
        out["api_key"] = api_key
        return out
    except Exception as exc:
        err = exc.message if isinstance(exc, (BlueprintError, cloud.CloudError)) else str(exc)
        if created and sid:
            try:
                cloud.delete_subsystem(sid, force=True, actor=actor)
            except Exception as cleanup_exc:
                result["warnings"].append(f"Cleanup issue: {cleanup_exc}")
                err += f" (cleanup issue: {cleanup_exc})"
        with db.tx() as conn:
            conn.execute("UPDATE deployments SET subsystem_id = NULL, result_json = ?, error = ? WHERE id = ?", (json.dumps(result), err[:1500], dep_id))
        _fail_deployment(dep_id, started, err, bp_title, sub_name, actor)
        status = exc.status if isinstance(exc, (BlueprintError, cloud.CloudError)) else 500
        raise BlueprintError(f"Deployment failed: {err}", status) from exc


def resolve_build_images(definition: dict, overrides: dict[str, str] | None = None) -> dict:
    """Replace {{build:<name>}} Linux image placeholders with built image tags."""
    overrides = overrides or {}
    defn = copy.deepcopy(definition)
    for inst in defn.get("instances") or []:
        if inst.get("node") != "linux":
            continue
        m = BUILD_PLACEHOLDER_RE.match(str(inst.get("image") or ""))
        if not m:
            continue
        bname = m.group(1)
        tag = overrides.get(bname)
        if not tag:
            row = db.q1(
                "SELECT image_ref FROM builds WHERE name = ? AND status = 'succeeded' AND image_ref IS NOT NULL AND image_ref != ''",
                (bname,),
            )
            tag = row["image_ref"] if row else None
        if not tag:
            raise BlueprintError(f"Blueprint needs build '{bname}' before it can be deployed. Create it under Builds and run it once.", 422)
        if not IMAGE_RE.match(str(tag)):
            raise BlueprintError(f"Built image tag for '{bname}' is invalid", 500)
        inst["image"] = str(tag)
    return defn


def deploy_blueprint(bp_id: str, data: dict, actor: str = "admin", image_override: dict[str, str] | None = None) -> dict:
    bp = get_blueprint(bp_id)
    sub_name = cloud.validate_name(data.get("subsystem_name") or bp["name"], "Subsystem name")
    description = str(data.get("description") if data.get("description") is not None else bp["description"])[:280]
    cidr = data.get("cidr") or None
    definition = resolve_build_images(bp["definition"], image_override)
    result = _deploy(bp["id"], bp["name"], bp["title"], definition, sub_name, description, actor, cidr=cidr)
    audit.log_event("blueprint.deploy", f"{bp['title']} ({bp['id']})", "ok", f"Deployed as subsystem {sub_name}", result.get("subsystem_id"), actor)
    return result


def rollback_deployment(dep_id: str, actor: str = "admin") -> dict:
    """Tear down the deployment's subsystem and recreate it from the stored blueprint definition."""
    row = db.q1("SELECT * FROM deployments WHERE id = ?", (dep_id,))
    if not row:
        raise BlueprintError("Deployment not found", 404)
    if row["status"] != "succeeded":
        raise BlueprintError("Only successful deployments can be rolled back / redeployed", 400)
    sub_name = row["subsystem_name"]
    try:
        definition = json.loads(row["definition_json"])
    except Exception as exc:
        raise BlueprintError("Stored deployment definition is unreadable", 500) from exc
    existing = db.q1("SELECT * FROM subsystems WHERE name = ?", (sub_name,))
    if existing:
        if existing["id"] != row["subsystem_id"]:
            raise BlueprintError(f"A different subsystem named '{sub_name}' now exists. Delete or rename it before rolling back.", 409)
        cloud.delete_subsystem(existing["id"], force=True, actor=actor)
    with db.tx() as conn:
        conn.execute("UPDATE deployments SET rolled_back = 1 WHERE id = ?", (dep_id,))
    new_dep = _deploy(row["blueprint_id"], row["blueprint_name"], row["blueprint_title"], definition, sub_name,
                      definition.get("description") or "", actor, rollback_of=dep_id)
    audit.log_event("deployment.rollback", f"{row['blueprint_title']} → {sub_name}", "ok",
                    f"Redeployed from {dep_id} as {new_dep['id']}", new_dep.get("subsystem_id"), actor)
    alerts.dispatch("deployment.rollback", f"Stratos rollback complete: {sub_name}", f"Subsystem '{sub_name}' was torn down and recreated from blueprint '{row['blueprint_title']}' (deployment {new_dep['id']}).")
    return new_dep
