"""OS discovery + one-click launch ("Discovery & Create").

Scans the local Linux node (systemd services, Docker containers/images, desktop
apps, snap/flatpak) and the Windows node (services, installed applications),
then turns launchable candidates into Stratos instances or whole subsystems.

Native host services/apps are reported with empty defaults; Docker containers
and images are pre-filled with image/command/network settings, and common
services get a sensible container-image hint.
"""
from __future__ import annotations

import concurrent.futures
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

from . import audit, cloud, db, windows_node as win

_lock = threading.RLock()
_cache: tuple[float, dict] | None = None
_CACHE_TTL = 20.0
_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,28}[a-z0-9]$")

# Sensible container defaults for common host services / Docker images.
_SERVICE_RULES: list[tuple[str, dict[str, Any]]] = [
    (r"^(nginx|openresty)", {"image": "nginx:alpine", "port": 80, "publish_service": True}),
    (r"^(apache2|httpd)", {"image": "httpd:alpine", "port": 80, "publish_service": True}),
    (r"^(caddy)", {"image": "caddy:alpine", "port": 80, "publish_service": True}),
    (r"^(redis-server|redis)", {"image": "redis:7-alpine", "port": 6379}),
    (r"^(postgresql|postgres)", {"image": "postgres:16-alpine", "port": 5432}),
    (r"^(mysql|mysqld)", {"image": "mysql:8", "port": 3306}),
    (r"^(mariadb)", {"image": "mariadb:11", "port": 3306}),
    (r"^(mongod|mongodb)", {"image": "mongo:7", "port": 27017}),
    (r"^(ollama)", {"image": "ollama/ollama:latest", "port": 11434}),
    (r"^(jellyfin)", {"image": "jellyfin/jellyfin:latest", "port": 8096, "publish_service": True}),
    (r"^(rustdesk|hbbs|hbbr)", {"image": "rustdesk/rustdesk-server:latest", "command": "hbbs",
                                  "command_mode": "argv", "host_network": True}),
]

_IMAGE_RULES: list[tuple[str, dict[str, Any]]] = [
    (r"nginx", {"port": 80, "publish_service": True}),
    (r"apache|httpd", {"port": 80, "publish_service": True}),
    (r"caddy", {"port": 80, "publish_service": True}),
    (r"redis|valkey", {"port": 6379}),
    (r"postgres", {"port": 5432}),
    (r"mysql", {"port": 3306}),
    (r"mariadb", {"port": 3306}),
    (r"mongo", {"port": 27017}),
    (r"ollama", {"port": 11434}),
    (r"uptime-kuma", {"port": 3001, "publish_service": True}),
    (r"jellyfin", {"port": 8096, "publish_service": True}),
    (r"rustdesk/rustdesk-server", {"command": "hbbs", "command_mode": "argv", "host_network": True}),
]

_HTTP_PORTS = {80, 443, 3000, 3001, 5000, 8000, 8080, 8081, 8888, 8096, 8443}


def _hint_for(name: str, rules: list[tuple[str, dict[str, Any]]]) -> dict[str, Any]:
    low = (name or "").lower()
    for pattern, hint in rules:
        if re.search(pattern, low):
            return dict(hint)
    return {}


def _slug(value: Any, fallback: str = "discovered") -> str:
    s = re.sub(r"[^a-z0-9]+", "-", str(value or "").lower()).strip("-")
    s = re.sub(r"-{2,}", "-", s)[:28].strip("-")
    if len(s) < 2:
        s = (s + "-app")[:30].strip("-") or fallback
    if not _NAME_RE.match(s):
        s = ("app-" + s)[:30].strip("-")
    return s


def _run(cmd: list[str], timeout: float = 12.0) -> subprocess.CompletedProcess[str] | None:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                              encoding="utf-8", errors="replace")
    except Exception:
        return None


def _item(*, item_id: str, name: str, display_name: str | None = None, node: str, kind: str, source: str,
          state: str = "", description: str = "", version: str = "", path: str = "", detail: str = "",
          image: str = "", managed: bool = False, managed_instance_id: str | None = None,
          managed_subsystem_id: str | None = None, defaults: dict[str, Any] | None = None,
          notes: list[str] | None = None, ports: list[str] | None = None,
          mounts: list[str] | None = None, tags: list[str] | None = None) -> dict[str, Any]:
    d = {
        "node": node, "kind": "container" if node == "linux" else "process",
        "image": "", "command": "", "command_mode": "shell", "template": "custom",
        "host_network": False, "publish_service": False, "port": None,
        "cpu": 0.25, "memory_mb": 256,
    }
    if defaults:
        d.update(defaults)
    return {
        "id": item_id, "name": name, "display_name": display_name or name,
        "suggested_name": _slug(display_name or name),
        "node": node, "kind": kind, "source": source, "state": state,
        "description": description, "version": version, "path": path, "detail": detail,
        "image": image, "managed": bool(managed),
        "managed_instance_id": managed_instance_id, "managed_subsystem_id": managed_subsystem_id,
        "defaults": d, "notes": notes or [], "ports": ports or [], "mounts": mounts or [],
        "tags": tags or [],
    }


# ---------------------------------------------------------------------------
# Linux discovery
# ---------------------------------------------------------------------------

def _linux_systemd() -> list[dict]:
    proc = _run(["systemctl", "list-units", "--type=service", "--all", "--plain", "--no-legend", "--no-pager"], timeout=10)
    if not proc or proc.returncode != 0:
        return []
    out: list[dict] = []
    for raw in (proc.stdout or "").splitlines():
        s = raw.strip()
        if not s:
            continue
        parts = s.split(None, 4)
        if parts and parts[0] in ("●", "*", "×", "○"):
            parts = s.split(None, 5)[1:]
        if len(parts) < 4:
            continue
        unit, load, active, sub = parts[0], parts[1], parts[2], parts[3]
        desc = parts[4] if len(parts) > 4 else ""
        if not unit.endswith(".service"):
            continue
        base = unit[:-8] if unit.endswith(".service") else unit
        state = "active" if active == "active" else (active or sub or "unknown")
        if active == "active" and sub and sub not in ("running", "exited"):
            state = f"active ({sub})"
        hint = _hint_for(base, _SERVICE_RULES)
        defaults = {"node": "linux", **_hint(hint)}
        notes: list[str] = []
        if hint:
            notes.append(f"Suggested container image: {hint.get('image')}")
        else:
            notes.append("Native host service — enter a container image or command to launch a Stratos copy")
        out.append(_item(
            item_id=f"linux:service:systemd:{unit}", name=base, display_name=unit, node="linux",
            kind="service", source="systemd", state=state, description=desc,
            detail=f"systemd · {active}/{sub} · {load}", defaults=defaults, notes=notes,
            tags=["systemd", active or ""],
        ))
    return out


def _hint(hint: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k in ("image", "command", "command_mode", "template", "host_network", "publish_service", "port"):
        if k in hint:
            out[k] = hint[k]
    return out


def _linux_containers() -> list[dict]:
    proc = _run(["docker", "ps", "-a", "--no-trunc", "--format", "{{json .}}"], timeout=12)
    if not proc or proc.returncode != 0:
        return []
    rows: list[dict] = []
    for line in (proc.stdout or "").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except Exception:
            continue
    if not rows:
        return []
    ids = [str(r.get("ID") or r.get("Id") or "") for r in rows if r.get("ID") or r.get("Id")]
    inspect_by_id: dict[str, dict] = {}
    if ids:
        ip = _run(["docker", "inspect", *ids], timeout=20)
        if ip and ip.returncode == 0:
            try:
                for obj in json.loads(ip.stdout or "[]"):
                    inspect_by_id[str(obj.get("Id") or "")[:12]] = obj
            except Exception:
                pass
    out: list[dict] = []
    for r in rows:
        cid = str(r.get("ID") or r.get("Id") or "")
        short = cid[:12]
        insp = inspect_by_id.get(short) or {}
        cfg = insp.get("Config") or {}
        hc = insp.get("HostConfig") or {}
        state_obj = insp.get("State") or {}
        name = str(insp.get("Name") or r.get("Names") or short).lstrip("/").split(",")[0]
        image = str(cfg.get("Image") or r.get("Image") or "")
        labels = cfg.get("Labels") or {}
        managed = str(labels.get("stratos.managed", "")).lower() == "true"
        managed_iid = labels.get("stratos.instance")
        managed_sid = labels.get("stratos.subsystem")
        netmode = str(hc.get("NetworkMode") or "")
        host_network = netmode == "host"
        cmd_list = cfg.get("Cmd") or []
        command = shlex.join([str(x) for x in cmd_list]) if isinstance(cmd_list, list) and cmd_list else ""
        command_mode = "argv" if command else "shell"
        entry = cfg.get("Entrypoint") or []
        exposed = cfg.get("ExposedPorts") or {}
        port: int | None = None
        for key in exposed.keys():
            try:
                pnum = int(str(key).split("/")[0])
            except Exception:
                continue
            port = pnum
            if pnum in _HTTP_PORTS:
                break
        publish = bool(not host_network and port in _HTTP_PORTS)
        mounts = insp.get("Mounts") or []
        mount_str = []
        for m in mounts:
            src = m.get("Name") or m.get("Source") or ""
            dst = m.get("Destination") or ""
            if dst:
                mount_str.append(f"{src} → {dst}")
        running = bool(state_obj.get("Running"))
        state = "running" if running else str(state_obj.get("Status") or r.get("State") or "stopped")
        ports = [p for p in str(r.get("Ports") or "").split(",") if p.strip()]
        notes: list[str] = []
        if managed:
            notes.append(f"Managed by Stratos as instance {managed_iid or '?'}")
        if entry:
            notes.append(f"Container entrypoint: {shlex.join([str(x) for x in entry]) if isinstance(entry, list) else entry}")
        if mounts:
            notes.append("Existing mounts are not copied automatically — attach a Stratos volume on launch")
        defaults = {
            "node": "linux", "image": image, "command": command, "command_mode": command_mode,
            "template": "custom", "host_network": host_network, "publish_service": publish, "port": port,
        }
        out.append(_item(
            item_id=f"linux:container:{name}", name=name, display_name=name, node="linux", kind="container",
            source="docker", state=state, description=f"Docker container · {image}",
            detail=str(r.get("Status") or state), image=image, managed=managed,
            managed_instance_id=managed_iid, managed_subsystem_id=managed_sid,
            defaults=defaults, notes=notes, ports=ports, mounts=mount_str,
            tags=["docker", "running" if running else "stopped", "host-network" if host_network else ""],
        ))
    return out


def _linux_images() -> list[dict]:
    proc = _run(["docker", "images", "--format", "{{json .}}"], timeout=12)
    if not proc or proc.returncode != 0:
        return []
    out: list[dict] = []
    seen: set[str] = set()
    for line in (proc.stdout or "").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            r = json.loads(line)
        except Exception:
            continue
        repo = str(r.get("Repository") or "")
        tag = str(r.get("Tag") or "")
        if not repo or repo == "<none>":
            continue
        ref = f"{repo}:{tag}" if tag and tag != "<none>" else repo
        if ref in seen:
            continue
        seen.add(ref)
        hint = _hint_for(ref, _IMAGE_RULES)
        defaults = {"node": "linux", "image": ref, **_hint(hint)}
        out.append(_item(
            item_id=f"linux:image:{ref}", name=ref, display_name=ref, node="linux", kind="image",
            source="docker-image", state="available",
            description=f"Docker image · {r.get('Size') or ''} · {r.get('CreatedSince') or ''}",
            detail=f"image {r.get('ID') or ''}", image=ref, defaults=defaults,
            notes=["Image defaults to its built-in command unless you set one"] if not hint else [],
            tags=["docker", "image"],
        ))
    return out


def _parse_desktop_file(path: Path) -> dict[str, str]:
    data: dict[str, str] = {}
    section = ""
    try:
        with path.open("r", encoding="utf-8", errors="replace") as f:
            for raw in f:
                line = raw.strip()
                if not line or line.startswith("#"):
                    continue
                if line.startswith("[") and line.endswith("]"):
                    section = line[1:-1]
                    continue
                if section != "Desktop Entry" or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k = k.strip()
                if "[" in k:  # skip localized keys like Name[zh_CN]
                    continue
                data.setdefault(k, v.strip())
    except Exception:
        return {}
    return data


def _linux_apps() -> list[dict]:
    out: list[dict] = []
    seen: set[str] = set()
    dirs = [Path("/usr/share/applications"), Path("/usr/local/share/applications"),
            Path.home() / ".local/share/applications"]
    for d in dirs:
        try:
            files = sorted(d.glob("*.desktop"))
        except Exception:
            continue
        for p in files:
            info = _parse_desktop_file(p)
            if not info:
                continue
            if info.get("NoDisplay", "").lower() == "true" or info.get("Hidden", "").lower() == "true":
                continue
            if info.get("Type", "Application") != "Application":
                continue
            name = info.get("Name") or p.stem
            key = "desktop:" + p.stem
            if key in seen:
                continue
            seen.add(key)
            exec_raw = info.get("Exec", "")
            exec_clean = re.sub(r"%(?:[fFuUdDnNickvm]|%[^\s])", "", exec_raw).strip()
            notes = ["Native host application — no container image inferred; enter one manually if you want a Stratos copy"]
            out.append(_item(
                item_id=f"linux:app:{key}", name=p.stem, display_name=name, node="linux", kind="app",
                source="desktop", state="installed", description=info.get("Comment") or " · ".join(
                    x for x in [info.get("Categories", "").replace(";", ", ").strip(", ")] if x),
                path=exec_clean, detail=exec_clean or str(p),
                defaults={"node": "linux"}, notes=notes, tags=["desktop"],
            ))
    # snap packages
    sp = _run(["snap", "list"], timeout=8)
    if sp and sp.returncode == 0:
        for line in (sp.stdout or "").splitlines()[1:]:
            parts = line.split()
            if len(parts) < 5:
                continue
            nm, ver, rev, tracking, publisher = parts[0], parts[1], parts[2], parts[3], parts[4]
            out.append(_item(
                item_id=f"linux:app:snap:{nm}", name=nm, display_name=nm, node="linux", kind="app",
                source="snap", state="installed", version=ver,
                description=f"Snap package · {tracking} · {publisher}",
                detail=f"snap · rev {rev}", defaults={"node": "linux"},
                notes=["Native snap application — enter a container image manually to launch a Stratos copy"],
                tags=["snap"],
            ))
    # flatpak apps
    fp = _run(["flatpak", "list", "--app", "--columns=application,name,version"], timeout=8)
    if fp and fp.returncode == 0:
        for line in (fp.stdout or "").splitlines():
            parts = [x.strip() for x in line.split("\t")]
            if len(parts) < 2 or not parts[0]:
                continue
            app_id, nm = parts[0], parts[1] or parts[0]
            ver = parts[2] if len(parts) > 2 else ""
            out.append(_item(
                item_id=f"linux:app:flatpak:{app_id}", name=nm, display_name=nm, node="linux", kind="app",
                source="flatpak", state="installed", version=ver,
                description=f"Flatpak application · {app_id}", detail=app_id, defaults={"node": "linux"},
                notes=["Native Flatpak application — enter a container image manually to launch a Stratos copy"],
                tags=["flatpak"],
            ))
    return out


# ---------------------------------------------------------------------------
# Windows discovery
# ---------------------------------------------------------------------------

WINDOWS_APPS_SCRIPT = r"""
$paths = @(
  'HKLM:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*',
  'HKLM:\Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*',
  'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*'
)
$apps = @(Get-ItemProperty $paths -ErrorAction SilentlyContinue | Where-Object { $_.DisplayName } | Sort-Object DisplayName | ForEach-Object {
  @{ name = [string]$_.DisplayName; version = [string]$_.DisplayVersion; publisher = [string]$_.Publisher;
     location = [string]$_.InstallLocation; icon = [string]$_.DisplayIcon; uninstall = [string]$_.UninstallString }
})
ConvertTo-Json -InputObject @($apps) -Depth 3 -Compress
"""


def _windows_items() -> tuple[list[dict], str | None]:
    if not win.available():
        return [], "Windows interoperability is unavailable"
    out: list[dict] = []
    error = None
    try:
        svcs = win.windows_services()
        for s in svcs:
            if not isinstance(s, dict):
                continue
            name = str(s.get("name") or "")
            if not name:
                continue
            disp = str(s.get("display_name") or name)
            status = str(s.get("status") or "")
            out.append(_item(
                item_id=f"windows:service:{name}", name=name, display_name=disp, node="windows",
                kind="service", source="windows-service", state=status.lower() or "unknown",
                description=f"Windows service · {s.get('start_type') or 'start type ?'}",
                detail=f"{disp} · {status}", defaults={"node": "windows", "template": "custom", "command": ""},
                notes=["Native Windows service — enter a PowerShell command to launch a supervised Stratos copy"],
                tags=["windows-service"],
            ))
    except Exception as exc:
        error = f"Windows services scan failed: {str(exc)[:180]}"
    try:
        data = win.ps_json(WINDOWS_APPS_SCRIPT, timeout=25)
        for a in win._as_list(data):
            if not isinstance(a, dict):
                continue
            nm = str(a.get("name") or "").strip()
            if not nm:
                continue
            version = str(a.get("version") or "")
            publisher = str(a.get("publisher") or "")
            location = str(a.get("location") or "")
            icon = str(a.get("icon") or "")
            path = location or icon
            key = hashlib.sha1(f"{nm}|{publisher}|{version}".encode("utf-8")).hexdigest()[:12]
            out.append(_item(
                item_id=f"windows:app:{key}", name=nm, display_name=nm, node="windows",
                kind="app", source="windows-app", state="installed", version=version,
                description=" · ".join(x for x in ["Windows application", publisher, version] if x),
                path=path, detail=path or publisher,
                defaults={"node": "windows", "template": "custom", "command": ""},
                notes=["Native Windows application — enter a PowerShell command to launch a supervised Stratos copy"],
                tags=["windows-app"],
            ))
    except Exception as exc:
        err2 = f"Windows applications scan failed: {str(exc)[:180]}"
        error = f"{error}; {err2}" if error else err2
    return out, error


# ---------------------------------------------------------------------------
# Aggregated scan
# ---------------------------------------------------------------------------

def _sort_key(i: dict) -> tuple:
    kind = i.get("kind")
    state = str(i.get("state") or "").lower()
    managed = bool(i.get("managed"))
    node = i.get("node")
    # Most useful launchable items first.
    if kind == "container":
        p = 0 if (state == "running" and not managed) else (2 if managed else 1)
    elif kind == "image":
        p = 3
    elif kind == "service" and node == "linux":
        p = 4 if state == "active" else 6
    elif kind == "service" and node == "windows":
        p = 5 if state == "running" else 7
    elif kind == "app" and i.get("source") in ("desktop", "snap", "flatpak"):
        p = 8 if node == "linux" else 10
    else:
        p = 9 if node == "linux" else 10
    return (p, str(i.get("display_name") or i.get("name") or "").lower())


def scan(force: bool = False) -> dict:
    global _cache
    with _lock:
        now = time.time()
        if _cache and not force and now - _cache[0] < _CACHE_TTL:
            return _cache[1]
        linux_svcs: list[dict] = []
        linux_containers: list[dict] = []
        linux_images: list[dict] = []
        linux_apps: list[dict] = []
        win_items: list[dict] = []
        win_error: str | None = None
        with concurrent.futures.ThreadPoolExecutor(max_workers=5) as ex:
            f_svc = ex.submit(_linux_systemd)
            f_cont = ex.submit(_linux_containers)
            f_img = ex.submit(_linux_images)
            f_app = ex.submit(_linux_apps)
            f_win = ex.submit(_windows_items)
            for fut, key in ((f_svc, "svc"), (f_cont, "cont"), (f_img, "img"), (f_app, "app"), (f_win, "win")):
                try:
                    res = fut.result(timeout=35)
                except Exception as exc:
                    res = [] if key != "win" else ([], f"Windows discovery failed: {str(exc)[:180]}")
                if key == "svc":
                    linux_svcs = res
                elif key == "cont":
                    linux_containers = res
                elif key == "img":
                    linux_images = res
                elif key == "app":
                    linux_apps = res
                else:
                    win_items, win_error = res
        items = linux_svcs + linux_containers + linux_images + linux_apps + win_items
        items.sort(key=_sort_key)
        summary = {
            "total": len(items),
            "linux": {
                "services": len(linux_svcs) + sum(1 for i in linux_containers if i.get("state") == "running"),
                "systemd": len(linux_svcs),
                "containers": len(linux_containers),
                "images": len(linux_images),
                "apps": len(linux_apps),
            },
            "windows": {
                "services": sum(1 for i in win_items if i.get("kind") == "service"),
                "apps": sum(1 for i in win_items if i.get("kind") == "app"),
            },
            "managed": sum(1 for i in items if i.get("managed")),
            "launch_ready": sum(1 for i in items if i.get("defaults", {}).get("image") and not i.get("managed")),
        }
        result = {
            "generated_at": db.utcnow(),
            "summary": summary,
            "items": items,
            "windows_error": win_error,
        }
        _cache = (time.time(), result)
        return result


def invalidate() -> None:
    global _cache
    with _lock:
        _cache = None


# ---------------------------------------------------------------------------
# Launch discovered item
# ---------------------------------------------------------------------------

def _pick(payload: dict, defaults: dict, key: str, fallback: Any = None, *, allow_none: bool = False) -> Any:
    if key in payload and (payload[key] is not None or allow_none):
        return payload[key]
    if key in defaults:
        return defaults[key]
    return fallback


def _unique_subsystem_name(base: str) -> str:
    name = _slug(base, "discovered")
    if not db.q1("SELECT 1 AS x FROM subsystems WHERE name = ?", (name,)):
        return name
    for n in range(2, 100):
        suffix = f"-{n}"
        cand = (name[:30 - len(suffix)] + suffix).strip("-")
        if _NAME_RE.match(cand) and not db.q1("SELECT 1 AS x FROM subsystems WHERE name = ?", (cand,)):
            return cand
    raise cloud.CloudError("Could not pick a unique subsystem name", 409)


def _unique_instance_name(sid: str, base: str) -> str:
    name = _slug(base, "app")
    if not db.q1("SELECT 1 AS x FROM instances WHERE subsystem_id = ? AND name = ?", (sid, name)):
        return name
    for n in range(2, 100):
        suffix = f"-{n}"
        cand = (name[:30 - len(suffix)] + suffix).strip("-")
        if _NAME_RE.match(cand) and not db.q1("SELECT 1 AS x FROM instances WHERE subsystem_id = ? AND name = ?", (sid, cand)):
            return cand
    raise cloud.CloudError("Could not pick a unique instance name", 409)


def launch(payload: dict, actor: str = "admin") -> dict:
    """Create an instance or a whole subsystem from a discovered OS item."""
    mode = str(payload.get("mode") or "instance").lower()
    if mode not in ("instance", "subsystem"):
        raise cloud.CloudError("mode must be 'instance' or 'subsystem'", 422)
    item_id = str(payload.get("item_id") or "").strip()
    if not item_id:
        raise cloud.CloudError("item_id is required", 422)
    data = scan(force=False)
    item = next((x for x in data.get("items", []) if x.get("id") == item_id), None)
    if not item:
        raise cloud.CloudError("Discovered item not found — refresh Discovery and try again", 404)
    if item.get("managed"):
        raise cloud.CloudError("That item is already managed by Stratos", 409)
    d = item.get("defaults") or {}
    node = str(_pick(payload, d, "node", item.get("node") or "linux")).lower()
    if node not in ("linux", "windows"):
        raise cloud.CloudError("node must be linux or windows", 422)
    image = str(_pick(payload, d, "image", "") or "").strip()
    command = str(_pick(payload, d, "command", "") or "")
    command_mode = str(_pick(payload, d, "command_mode", "shell") or "shell").lower()
    template = str(_pick(payload, d, "template", "custom") or "custom")
    host_network = bool(_pick(payload, d, "host_network", False))
    publish = bool(_pick(payload, d, "publish_service", False))
    port = payload.get("port") if payload.get("port") is not None else d.get("port")
    try:
        cpu = float(payload.get("cpu") if payload.get("cpu") is not None else d.get("cpu", 0.25))
        memory_mb = int(payload.get("memory_mb") if payload.get("memory_mb") is not None else d.get("memory_mb", 256))
    except (TypeError, ValueError) as exc:
        raise cloud.CloudError("cpu and memory_mb must be numbers", 422) from exc
    env = payload.get("env") or {}

    def build_instance_payload(sid: str, instance_name: str) -> dict:
        tpl = template if template in ("echo", "custom") else "custom"
        lp: dict[str, Any] = {
            "subsystem_id": sid, "name": instance_name, "node": node,
            "cpu": cpu, "memory_mb": memory_mb, "env": env, "template": tpl,
            "publish_service": publish,
        }
        if node == "linux":
            if not image:
                raise cloud.CloudError("An image is required to launch a Linux instance", 422)
            lp.update({
                "image": image, "command": command, "command_mode": command_mode,
                "host_network": host_network,
            })
            if publish:
                if port in (None, ""):
                    raise cloud.CloudError("A port is required when publishing a service", 422)
                try:
                    lp["port"] = int(port)
                except (TypeError, ValueError) as exc:
                    raise cloud.CloudError("port must be an integer", 422) from exc
            if payload.get("volume_id"):
                lp["volume_id"] = payload["volume_id"]
                lp["mount_path"] = payload.get("mount_path") or "/data"
            if payload.get("secret_ids"):
                lp["secret_ids"] = payload["secret_ids"]
        else:
            if tpl == "custom" and not command.strip():
                raise cloud.CloudError("A PowerShell command is required to launch a Windows process", 422)
            lp["command"] = command
            if payload.get("volume_id"):
                lp["volume_id"] = payload["volume_id"]
            if payload.get("port") not in (None, ""):
                try:
                    lp["port"] = int(payload["port"])
                except (TypeError, ValueError) as exc:
                    raise cloud.CloudError("port must be an integer", 422) from exc
        return lp

    if mode == "instance":
        sid = str(payload.get("subsystem_id") or "")
        if not sid:
            raise cloud.CloudError("Choose a subsystem for the new instance", 422)
        # Ensure the subsystem exists before launch for a clearer error.
        if not db.q1("SELECT 1 AS x FROM subsystems WHERE id = ?", (sid,)):
            raise cloud.CloudError("Subsystem not found", 404)
        instance_name = _unique_instance_name(sid, str(payload.get("name") or item.get("suggested_name") or item.get("name")))
        inst = cloud.launch_instance(build_instance_payload(sid, instance_name), actor)
        invalidate()
        audit.log_event("discovery.launch", f"{item.get('display_name')} → {inst['name']} ({inst['id']})", "ok",
                        f"Instance in {sid}", sid, actor)
        return {"mode": "instance", "instance": inst}

    # mode == "subsystem": create subsystem, then launch item inside it when possible.
    sub_name = _unique_subsystem_name(str(payload.get("subsystem_name") or item.get("suggested_name") or item.get("name")))
    description = str(payload.get("subsystem_description") or "").strip()
    if not description:
        description = f"Created by Discovery & Create from {node} {item.get('kind')} '{item.get('display_name') or item.get('name')}'."[:280]
    quotas = {}
    for key, default, caster in (
        ("quota_vcpu", 2.0, float), ("quota_memory_mb", 2048, int),
        ("quota_instances", 10, int), ("quota_volumes", 10, int),
    ):
        val = payload.get(key)
        quotas[key] = caster(val) if val is not None else default
    sub = cloud.create_subsystem({
        "name": sub_name, "description": description, **quotas,
    }, actor)
    sid = sub["id"]
    inst = None
    note = ""
    can_launch = (node == "linux" and bool(image)) or (node == "windows" and bool(command.strip()))
    if can_launch:
        instance_name = _unique_instance_name(sid, str(payload.get("name") or item.get("suggested_name") or item.get("name")))
        try:
            inst = cloud.launch_instance(build_instance_payload(sid, instance_name), actor)
        except Exception:
            try:
                cloud.delete_subsystem(sid, force=True, actor=actor)
            except Exception:
                pass
            raise
    else:
        note = "Subsystem created. No container image / PowerShell command was inferred for this native item, so no instance was launched."
    invalidate()
    audit.log_event("discovery.create", f"{item.get('display_name')} → subsystem {sub_name} ({sid})", "ok",
                    "Subsystem + instance" if inst else "Subsystem only", sid, actor)
    return {"mode": "subsystem", "subsystem": sub, "api_key": sub.get("api_key"), "instance": inst, "note": note}
