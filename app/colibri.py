"""Colibri local-LLM integration: config discovery, host-service registration and control proxy.

Colibri runs on the Linux host as ``coli web`` / ``coli serve``: an OpenAI-compatible gateway
(``/v1/*``) plus a loopback-only UI/control server (``port + 790``) that serves the model
catalog, download jobs and the switch-model endpoint.  Stratos registers the gateway as a
host instance + service (with health check and self-healing restart), and proxies the
control server server-side because its page-only routes only accept loopback requests.
"""
from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
from pathlib import Path
from typing import Any

import httpx

from . import audit, db

_lock = threading.RLock()

_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,28}[a-z0-9]$")
_JOB_RE = re.compile(r"^[0-9a-f]{4,64}$")
_UI_POST_HEADERS = {"X-Colibri-UI": "1", "Content-Type": "application/json"}


class ColibriError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.message = message
        self.status = status


# ---------------------------------------------------------------------------
# Configuration discovery
# ---------------------------------------------------------------------------

def setup_home() -> Path:
    return Path(os.environ.get("COLIBRI_HOME") or os.path.expanduser("~/.local/share/colibri"))


def _load_setup() -> dict[str, Any]:
    for path in (setup_home() / "setup.json", setup_home() / "config.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if isinstance(data, dict):
            return data
    return {}


def _valid_name(value: str | None, fallback: str) -> str:
    s = str(value or "").strip().lower()
    return s if _NAME_RE.match(s) else fallback


def subsystem_name() -> str:
    return _valid_name(os.environ.get("STRATOS_COLIBRI_SUBSYSTEM"), "ai")


def instance_name() -> str:
    return _valid_name(os.environ.get("STRATOS_COLIBRI_INSTANCE"), "colibri")


def service_name() -> str:
    return _valid_name(os.environ.get("STRATOS_COLIBRI_SERVICE"), "colibri")


def launcher_path() -> str | None:
    setup = _load_setup()
    cands = [
        os.environ.get("COLIBRI_LAUNCHER"),
        setup.get("launcher") if isinstance(setup.get("launcher"), str) else None,
        "/home/cman/colibri/c/coli",
        os.path.expanduser("~/colibri/c/coli"),
    ]
    for cand in cands:
        if cand and os.path.isfile(os.path.expanduser(cand)):
            return os.path.expanduser(cand)
    return None


def config_info() -> dict[str, Any]:
    setup = _load_setup()
    host = str(setup.get("host") or os.environ.get("COLIBRI_HOST") or "127.0.0.1")
    shown = "127.0.0.1" if host in ("0.0.0.0", "", "::") else host
    try:
        port = int(setup.get("port") or os.environ.get("COLIBRI_PORT") or 8000)
    except (TypeError, ValueError):
        port = 8000
    urls = setup.get("urls") if isinstance(setup.get("urls"), dict) else {}
    gateway_url = (os.environ.get("STRATOS_COLIBRI_GATEWAY_URL") or f"http://{shown}:{port}").rstrip("/")
    ui_url = (os.environ.get("STRATOS_COLIBRI_UI_URL") or str(urls.get("browser") or "") or f"http://{shown}:{port + 790}").rstrip("/")
    parsed = urllib.parse.urlparse(ui_url)
    try:
        ui_port = int(parsed.port or (443 if parsed.scheme == "https" else 80))
    except ValueError:
        ui_port = port + 790
    model = setup.get("model") if isinstance(setup.get("model"), dict) else {}
    configured = bool(setup) or bool(os.environ.get("STRATOS_COLIBRI_GATEWAY_URL")) or setup_home().is_dir()
    return {
        "configured": configured,
        "setup_home": str(setup_home()),
        "setup_path": str(setup_home() / "setup.json"),
        "host": shown,
        "gateway_url": gateway_url,
        "gateway_port": port,
        "ui_url": ui_url,
        "ui_port": ui_port,
        "model_dir": setup.get("model_dir") or os.environ.get("COLIBRI_MODEL_DIR"),
        "model": {
            "id": model.get("id"),
            "name": model.get("name"),
            "repo": model.get("repo"),
            "family": setup.get("family"),
            "backend": setup.get("backend"),
            "gpu": setup.get("gpu"),
            "engine": setup.get("engine"),
        },
        "launcher": launcher_path(),
        "subsystem": subsystem_name(),
        "instance": instance_name(),
        "service": service_name(),
        "env": {
            "subsystem": "STRATOS_COLIBRI_SUBSYSTEM",
            "gateway_url": "STRATOS_COLIBRI_GATEWAY_URL",
            "ui_url": "STRATOS_COLIBRI_UI_URL",
        },
    }


def _error_text(body: Any, fallback: str) -> str:
    if isinstance(body, dict):
        err = body.get("error")
        if isinstance(err, dict):
            return str(err.get("message") or err.get("detail") or fallback)
        if isinstance(err, str) and err:
            return err
        detail = body.get("detail")
        if isinstance(detail, str) and detail:
            return detail
    if isinstance(body, str) and body.strip():
        return body.strip()[:300]
    return fallback


def _read_json_response(resp: httpx.Response) -> Any:
    try:
        return resp.json()
    except Exception:
        return resp.text[:2000]


def _probe_json(client: httpx.Client, url: str) -> dict[str, Any]:
    try:
        resp = client.get(url)
    except Exception as exc:
        return {"ok": False, "status": 0, "body": None, "error": f"{exc.__class__.__name__}: {exc}"}
    body = _read_json_response(resp)
    if resp.status_code >= 400:
        return {"ok": False, "status": resp.status_code, "body": body,
                "error": _error_text(body, f"HTTP {resp.status_code}")}
    return {"ok": True, "status": resp.status_code, "body": body, "error": None}


def _control_request(method: str, path: str, payload: dict[str, Any] | None = None, timeout: float = 12.0) -> Any:
    cfg = config_info()
    base = cfg["ui_url"]
    url = base + path
    parsed = urllib.parse.urlparse(base)
    headers: dict[str, str] = {"Accept": "application/json"}
    if method != "GET":
        # The Colibri control server requires loopback + its own Host/Origin and X-Colibri-UI on POST.
        headers.update(_UI_POST_HEADERS)
        headers["Origin"] = f"{parsed.scheme or 'http'}://{parsed.netloc}"
    try:
        with httpx.Client(timeout=timeout, trust_env=False) as client:
            if method == "GET":
                resp = client.get(url, headers=headers)
            else:
                resp = client.post(url, headers=headers, json=payload or {})
    except httpx.TimeoutException as exc:
        raise ColibriError(f"Colibri control server timed out at {base}", 504) from exc
    except httpx.HTTPError as exc:
        raise ColibriError(f"Colibri control server is not reachable at {base} ({exc.__class__.__name__})", 502) from exc
    body = _read_json_response(resp)
    if resp.status_code >= 400:
        raise ColibriError(_error_text(body, f"Colibri control request failed (HTTP {resp.status_code})"),
                           resp.status_code if resp.status_code in (400, 404, 409, 422, 429) else 502)
    return body


# ---------------------------------------------------------------------------
# State aggregation for the AI models page
# ---------------------------------------------------------------------------

def _subsystem_row():
    return db.q1("SELECT * FROM subsystems WHERE name = ?", (subsystem_name(),))


def registration() -> dict[str, Any]:
    """Current Stratos registration (subsystem -> host instance -> service -> health check)."""
    from . import cloud, health as health_mod

    sub = _subsystem_row()
    if not sub:
        return {"registered": False, "subsystem": None, "instance": None, "service": None, "health_check": None}
    inst = db.q1("SELECT id FROM instances WHERE subsystem_id = ? AND name = ?", (sub["id"], instance_name()))
    svc = db.q1("SELECT id FROM services WHERE instance_id = ?", (inst["id"],)) if inst else None
    hc = db.q1("SELECT id FROM health_checks WHERE service_id = ?", (svc["id"],)) if svc else None
    out: dict[str, Any] = {"registered": bool(inst and svc), "subsystem": cloud.get_subsystem(sub["id"]),
                           "instance": None, "service": None, "health_check": None}
    if inst:
        try:
            out["instance"] = cloud.get_instance(inst["id"])
        except Exception:
            out["instance"] = None
    if svc:
        try:
            out["service"] = cloud.get_service(svc["id"])
        except Exception:
            out["service"] = None
    if hc:
        try:
            out["health_check"] = health_mod.get_check(hc["id"])
        except Exception:
            out["health_check"] = None
    return out


def overview() -> dict[str, Any]:
    cfg = config_info()
    gw = cfg["gateway_url"]
    ui = cfg["ui_url"]
    timeout = httpx.Timeout(10.0, connect=3.0)
    with httpx.Client(timeout=timeout, trust_env=False) as client:
        health = _probe_json(client, gw + "/health")
        models = _probe_json(client, gw + "/v1/models")
        profile = _probe_json(client, gw + "/profile")
    with httpx.Client(timeout=timeout, trust_env=False) as client:
        machine = _probe_json(client, ui + "/models/machine")
        catalog = _probe_json(client, ui + "/models/catalog")
        jobs = _probe_json(client, ui + "/models/jobs")

    gateway_ok = health["ok"] or models["ok"]
    control_ok = machine["ok"] or catalog["ok"] or jobs["ok"]
    reg = registration()
    if reg.get("service"):
        reg["api_base_path"] = reg["service"]["gateway_path"] + "v1"
    return {
        "config": cfg,
        "gateway": {
            "reachable": gateway_ok,
            "health": health["body"] if health["ok"] else None,
            "models": models["body"] if models["ok"] else None,
            "profile": profile["body"] if profile["ok"] else None,
            "errors": {k: v["error"] for k, v in {"health": health, "models": models, "profile": profile}.items() if not v["ok"]},
        },
        "control": {
            "reachable": control_ok,
            "machine": machine["body"] if machine["ok"] else None,
            "catalog": catalog["body"] if catalog["ok"] else None,
            "jobs": (jobs["body"] or {}).get("jobs", []) if jobs["ok"] else [],
            "errors": {k: v["error"] for k, v in {"machine": machine, "catalog": catalog, "jobs": jobs}.items() if not v["ok"]},
        },
        "registration": reg,
    }


# ---------------------------------------------------------------------------
# Model / job control (proxied to the Colibri control server)
# ---------------------------------------------------------------------------

def model_use(data: dict[str, Any], actor: str = "admin") -> dict[str, Any]:
    path = str(data.get("path") or "").strip()
    if not path:
        raise ColibriError("Model path is required", 422)
    tier = data.get("tier")
    if tier not in (None, "", "ram", "gpu"):
        raise ColibriError("tier must be 'ram' or 'gpu'", 422)
    payload = {"path": path, "force": bool(data.get("force")), "tier": tier or None}
    job = _control_request("POST", "/models/use", payload)
    audit.log_event("ai.model.use", os.path.basename(path), "ok", f"switch requested · tier {tier or 'auto'}", None, actor)
    return job if isinstance(job, dict) else {"job": job}


def model_download(data: dict[str, Any], actor: str = "admin") -> dict[str, Any]:
    payload: dict[str, Any] = {}
    if data.get("id"):
        payload["id"] = str(data["id"])
    elif data.get("repo"):
        payload["repo"] = str(data["repo"])
        if data.get("stem"):
            payload["stem"] = str(data["stem"])
    else:
        raise ColibriError("Provide a catalog model id or a Hugging Face repo", 422)
    job = _control_request("POST", "/models/download", payload)
    audit.log_event("ai.model.download", payload.get("id") or payload.get("repo") or "model", "ok", "download requested", None, actor)
    return job if isinstance(job, dict) else {"job": job}


def job_cancel(job_id: str, actor: str = "admin") -> dict[str, Any]:
    if not _JOB_RE.match(str(job_id or "")):
        raise ColibriError("Invalid job id", 422)
    res = _control_request("POST", f"/models/jobs/{job_id}/cancel", {})
    audit.log_event("ai.model.cancel", job_id, "ok", "cancel requested", None, actor)
    return res if isinstance(res, dict) else {"result": res}


def measure() -> dict[str, Any]:
    res = _control_request("POST", "/models/machine/measure", {}, timeout=60.0)
    return res if isinstance(res, dict) else {"result": res}


def model_search(q: str) -> dict[str, Any]:
    res = _control_request("GET", "/models/search?" + urllib.parse.urlencode({"q": str(q or "")}))
    return res if isinstance(res, dict) else {"results": []}


def model_files(repo: str) -> dict[str, Any]:
    if not repo:
        raise ColibriError("repo is required", 422)
    res = _control_request("GET", "/models/files?" + urllib.parse.urlencode({"repo": repo}), timeout=30.0)
    return res if isinstance(res, dict) else {"variants": []}


# ---------------------------------------------------------------------------
# Engine lifecycle (coli CLI)
# ---------------------------------------------------------------------------

def _tail(proc: subprocess.CompletedProcess[str], limit: int = 500) -> str:
    text = "\n".join(part for part in ((proc.stdout or "").strip(), (proc.stderr or "").strip()) if part)
    return text[-limit:].strip()


def _run_cli(args: list[str], timeout: float = 120.0) -> subprocess.CompletedProcess[str]:
    cfg = config_info()
    launcher = cfg["launcher"]
    if not launcher:
        raise ColibriError("Colibri launcher not found; set COLIBRI_LAUNCHER or check its setup.json", 500)
    cmd = [launcher, *args]
    if not os.access(launcher, os.X_OK):
        cmd = [sys.executable, launcher, *args]
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                              encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL,
                              cwd=os.path.dirname(launcher) or None)
    except subprocess.TimeoutExpired as exc:
        raise ColibriError(f"coli {' '.join(args)} timed out after {int(timeout)}s", 504) from exc
    except OSError as exc:
        raise ColibriError(f"Could not run coli: {exc}", 500) from exc


def tcp_up(port: int, host: str = "127.0.0.1", timeout: float = 0.4) -> bool:
    if not port:
        return False
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except OSError:
        return False


def wait_for_gateway(port: int, timeout: float = 25.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if tcp_up(port):
            return True
        time.sleep(0.5)
    return tcp_up(port)


def engine_action(action: str) -> dict[str, Any]:
    """Start, stop or restart the configured Colibri gateway through the `coli` CLI."""
    cfg = config_info()
    if action == "stop":
        proc = _run_cli(["stop"], timeout=75)
        if proc.returncode != 0:
            raise ColibriError(_tail(proc) or "coli stop failed", 502)
        deadline = time.time() + 10.0
        while time.time() < deadline and tcp_up(cfg["gateway_port"]):
            time.sleep(0.3)
        return {"ok": True, "action": "stop", "output": _tail(proc)}
    if action in ("start", "restart"):
        if action == "restart":
            try:
                _run_cli(["stop"], timeout=75)
            except ColibriError:
                pass
            deadline = time.time() + 10.0
            while time.time() < deadline and tcp_up(cfg["gateway_port"]):
                time.sleep(0.3)
        proc = _run_cli(["start", "--background", "--no-browser"], timeout=120)
        if proc.returncode != 0:
            raise ColibriError(_tail(proc) or "coli start failed", 502)
        if not wait_for_gateway(cfg["gateway_port"], timeout=25.0):
            raise ColibriError("Colibri did not open its gateway port; check its logs (`coli logs`)", 502)
        return {"ok": True, "action": action, "output": _tail(proc)}
    raise ColibriError("Unsupported action", 422)


def tail_logs(lines: int = 200) -> str:
    log = setup_home() / "logs" / "serve.log"
    try:
        text = log.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return "(no Colibri serve log yet)"
    rows = text.splitlines()
    return "\n".join(rows[-max(1, min(int(lines), 1000)):]) or "(log is empty)"


# ---------------------------------------------------------------------------
# Registration: subsystem + host instance + gateway service + health check
# ---------------------------------------------------------------------------

def _ensure_host_instance(sid: str, port: int, up: bool, actor: str) -> Any:
    from . import cloud

    now = db.utcnow()
    name = instance_name()
    inst = db.q1("SELECT * FROM instances WHERE subsystem_id = ? AND name = ?", (sid, name))
    if not inst:
        iid = cloud._vid("i")
        status = "running" if up else "exited"
        detail = None if up else f"No process listening on port {port}"
        with db.tx() as conn:
            conn.execute(
                """INSERT INTO instances (id, subsystem_id, name, node, kind, image, command, template, cpu, memory_mb,
                       env_json, secret_ids_json, host_port, status, status_detail, desired_state, created_at, updated_at)
                   VALUES (?, ?, ?, 'linux', 'host', 'colibri', 'coli', 'host', 0, 0, '{}', '[]', ?, ?, ?, 'running', ?, ?)""",
                (iid, sid, name, port, status, detail, now, now),
            )
        audit.log_event("instance.launch", f"{name} ({iid})", "ok", f"host process · Colibri gateway on port {port}", sid, actor)
        return db.q1("SELECT * FROM instances WHERE id = ?", (iid,))
    # Keep registration in sync with the configured port / live state without overriding an intentional stop.
    sets: list[str] = []
    vals: list[Any] = []
    if int(inst["host_port"] or 0) != port:
        sets.append("host_port = ?")
        vals.append(port)
    if inst["kind"] != "host":
        raise ColibriError("An instance named 'colibri' in the AI subsystem is not the managed host service", 409)
    if inst["desired_state"] == "running":
        if up and inst["status"] != "running":
            sets.extend(["status = 'running'", "status_detail = NULL"])
        elif not up and inst["status"] == "running":
            sets.extend(["status = 'exited'", "status_detail = ?"])
            vals.append(f"No process listening on port {port}")
    if sets:
        sets.append("updated_at = ?")
        vals.append(now)
        with db.tx() as conn:
            conn.execute(f"UPDATE instances SET {', '.join(sets)} WHERE id = ?", (*vals, inst["id"]))
    return db.q1("SELECT * FROM instances WHERE id = ?", (inst["id"],))


def ensure_registration(actor: str = "stratos-colibri") -> dict[str, Any]:
    """Idempotently register Colibri as an AI subsystem host service with a health check."""
    cfg = config_info()
    if not cfg["configured"]:
        return {"configured": False, "registered": False}
    from . import cloud, health as health_mod

    port = int(cfg["gateway_port"])
    up = tcp_up(port)
    with _lock:
        sub = _subsystem_row()
        if not sub:
            created = cloud.create_subsystem({
                "name": subsystem_name(),
                "description": "Local AI models served by Colibri — OpenAI-compatible API published through the Stratos gateway.",
                "color": "violet",
            }, actor=actor)
            sub = db.q1("SELECT * FROM subsystems WHERE id = ?", (created["id"],))
        sid = sub["id"]
        inst = _ensure_host_instance(sid, port, up, actor)
        now = db.utcnow()
        svc = db.q1("SELECT * FROM services WHERE instance_id = ?", (inst["id"],))
        if not svc:
            svc_id = cloud._vid("svc")
            with db.tx() as conn:
                conn.execute(
                    """INSERT INTO services (id, subsystem_id, name, slug, instance_id, protocol, host_port, target_node, checks_json, created_at)
                       VALUES (?, ?, ?, ?, ?, 'http', ?, 'linux', '{}', ?)""",
                    (svc_id, sid, service_name(), service_name(), inst["id"], port, now),
                )
                health_mod.insert_default_check(
                    conn, svc_id, now, path="/health", kind="http", expected_status="200",
                    interval_s=15, timeout_s=5, failure_threshold=3, auto_restart=True, restart_cooldown_s=120,
                )
            audit.log_event("service.register", f"{service_name()} ({svc_id})", "ok",
                            f"→ {inst['name']} on linux:{port}", sid, actor)
        else:
            svc_id = svc["id"]
            if int(svc["host_port"] or 0) != port:
                with db.tx() as conn:
                    conn.execute("UPDATE services SET host_port = ? WHERE id = ?", (port, svc_id))
            hc = db.q1("SELECT * FROM health_checks WHERE service_id = ?", (svc_id,))
            if not hc:
                with db.tx() as conn:
                    health_mod.insert_default_check(
                        conn, svc_id, now, path="/health", kind="http", expected_status="200",
                        interval_s=15, timeout_s=5, failure_threshold=3, auto_restart=True, restart_cooldown_s=120,
                    )
            elif (hc["path"] != "/health" or hc["kind"] != "http" or hc["expected_status"] != "200"
                  or not hc["auto_restart"]):
                with db.tx() as conn:
                    conn.execute(
                        """UPDATE health_checks SET kind='http', path='/health', expected_status='200',
                           auto_restart=1, updated_at=? WHERE id=?""",
                        (now, hc["id"]),
                    )
    return {"configured": True, "registered": True, "subsystem_id": sid, "instance_id": inst["id"], "service_id": svc_id}
