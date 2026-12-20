"""Linux host adapter: telemetry, processes, systemd and root controls."""
from __future__ import annotations

import os
import platform
import re
import shutil
import socket
import subprocess
import time
from pathlib import Path

import psutil

from . import root_helper

NODE_ID = "linux"
UNIT_RE = re.compile(r"^[A-Za-z0-9@_.:\\-]{1,120}$")
PROTECTED_PIDS = {1}


def _init() -> None:
    try:
        psutil.cpu_percent(interval=None)
    except Exception:
        pass


_init()

_os_cache: dict | None = None
_docker_version_cache: tuple[float, str | None] | None = None


def _os_pretty() -> str:
    try:
        for line in Path("/etc/os-release").read_text(encoding="utf-8").splitlines():
            if line.startswith("PRETTY_NAME="):
                return line.split("=", 1)[1].strip().strip('"')
    except Exception:
        pass
    return platform.system()


def _static_info() -> dict:
    global _os_cache
    if _os_cache is None:
        _os_cache = {
            "os": _os_pretty(),
            "kernel": platform.release(),
            "arch": platform.machine(),
        }
    return _os_cache


def _ips() -> list[dict]:
    out: list[dict] = []
    try:
        for iface, addrs in psutil.net_if_addrs().items():
            for addr in addrs:
                if addr.family == socket.AF_INET and not addr.address.startswith("127.") and not addr.address.startswith("169.254."):
                    out.append({"ip": addr.address, "iface": iface})
    except Exception:
        pass
    out.sort(key=lambda x: (x["iface"].startswith("docker") or x["iface"].startswith("br-"), x["iface"] != "eth0"))
    return out


def docker_version() -> str | None:
    global _docker_version_cache
    now = time.time()
    if _docker_version_cache and now - _docker_version_cache[0] < 30:
        return _docker_version_cache[1]
    version: str | None = None
    if shutil.which("docker"):
        try:
            proc = subprocess.run(
                ["docker", "version", "--format", "{{.Server.Version}}"],
                capture_output=True, text=True, timeout=4, encoding="utf-8", errors="replace",
            )
            if proc.returncode == 0 and proc.stdout.strip():
                version = proc.stdout.strip()
        except Exception:
            version = None
    _docker_version_cache = (now, version)
    return version


def metrics() -> dict:
    static = _static_info()
    vm = psutil.virtual_memory()
    du = psutil.disk_usage("/")
    try:
        load = [round(x, 2) for x in os.getloadavg()]
    except Exception:
        load = []
    disks = [{
        "name": "/",
        "mount": "/",
        "fs": "overlay",
        "total_gb": round(du.total / (1024 ** 3), 1),
        "used_gb": round(du.used / (1024 ** 3), 1),
        "free_gb": round(du.free / (1024 ** 3), 1),
        "pct": round(du.percent, 1),
    }]
    return {
        "id": NODE_ID,
        "hostname": socket.gethostname(),
        "name": socket.gethostname(),
        "os": static["os"],
        "version": f"kernel {static['kernel']}",
        "kernel": static["kernel"],
        "arch": static["arch"],
        "ips": _ips(),
        "uptime_s": int(time.time() - psutil.boot_time()),
        "cpu_pct": round(psutil.cpu_percent(interval=None), 1),
        "cpu_count": psutil.cpu_count(logical=True) or 1,
        "load_avg": load,
        "mem_total_mb": int(vm.total / (1024 ** 2)),
        "mem_used_mb": int((vm.total - vm.available) / (1024 ** 2)),
        "mem_pct": round(vm.percent, 1),
        "disk_total_gb": disks[0]["total_gb"],
        "disk_used_gb": disks[0]["used_gb"],
        "disk_pct": disks[0]["pct"],
        "disks": disks,
        "processes": len(psutil.pids()),
        "docker_version": docker_version(),
        "root_helper": root_helper.available(),
        "updated": time.time(),
    }


def top_processes(limit: int = 12) -> list[dict]:
    procs: list[psutil.Process] = []
    for p in psutil.process_iter():
        procs.append(p)
    for p in procs:
        try:
            p.cpu_percent(interval=None)
        except Exception:
            pass
    time.sleep(0.25)
    out: list[dict] = []
    me = os.getpid()
    for p in procs:
        try:
            with p.oneshot():
                pid = p.pid
                cpu = p.cpu_percent(interval=None)
                mem_mb = p.memory_info().rss / (1024 ** 2)
                name = p.name()
                try:
                    user = p.username()
                except Exception:
                    user = ""
                try:
                    cmd = " ".join(p.cmdline())[:180]
                except Exception:
                    cmd = name
            out.append({
                "pid": pid, "name": name, "user": user, "cpu": round(cpu, 1),
                "mem_mb": round(mem_mb, 1), "cmd": cmd,
                "protected": pid in PROTECTED_PIDS or pid == me,
            })
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue
    out.sort(key=lambda x: (x["cpu"], x["mem_mb"]), reverse=True)
    return out[:limit]


def kill_process(pid: int) -> dict:
    if pid <= 1 or pid == os.getpid():
        raise ValueError("That process is protected and cannot be killed")
    try:
        proc = psutil.Process(pid)
        name = proc.name()
    except psutil.NoSuchProcess:
        return {"pid": pid, "ok": True, "detail": "Process already exited"}
    try:
        proc.terminate()
        try:
            proc.wait(timeout=1.5)
        except psutil.TimeoutExpired:
            proc.kill()
        return {"pid": pid, "name": name, "ok": True, "detail": "Terminated"}
    except psutil.AccessDenied:
        # Fall back to the privileged helper so the operator really has full control.
        proc_res = root_helper.run_root_argv(["/bin/kill", "-9", str(pid)], timeout=10)
        if proc_res.returncode != 0:
            raise RuntimeError((proc_res.stderr or proc_res.stdout or "Permission denied").strip())
        return {"pid": pid, "name": name, "ok": True, "detail": "Terminated with root helper"}
    except psutil.NoSuchProcess:
        return {"pid": pid, "ok": True, "detail": "Process already exited"}


def systemd_state() -> str:
    try:
        proc = subprocess.run(
            ["systemctl", "is-system-running"], capture_output=True, text=True, timeout=3,
            encoding="utf-8", errors="replace",
        )
        return (proc.stdout or proc.stderr or "unknown").strip() or "unknown"
    except Exception:
        return "unavailable"


def list_systemd_units() -> dict:
    state = systemd_state()
    units: list[dict] = []
    try:
        proc = subprocess.run(
            ["systemctl", "list-units", "--type=service", "--all", "--plain", "--no-legend", "--no-pager"],
            capture_output=True, text=True, timeout=8, encoding="utf-8", errors="replace",
        )
        for raw in proc.stdout.splitlines():
            line = raw.strip()
            if not line:
                continue
            parts = line.split(None, 4)
            if parts and parts[0] in ("●", "×", "*"):
                parts = line.split(None, 5)[1:]
            if len(parts) < 4:
                continue
            unit, load, active, sub = parts[0], parts[1], parts[2], parts[3]
            desc = parts[4] if len(parts) > 4 else ""
            if not unit.endswith(".service"):
                continue
            units.append({
                "unit": unit, "load": load, "active": active, "sub": sub,
                "state": active if active != "inactive" else sub,
                "description": desc,
            })
    except Exception as exc:
        return {"state": state, "units": [], "error": str(exc)}
    units.sort(key=lambda u: (0 if u["active"] == "active" else 1 if u["active"] == "failed" else 2, u["unit"]))
    return {"state": state, "units": units}


def systemd_action(unit: str, action: str) -> dict:
    if not UNIT_RE.match(unit or "") or not unit.endswith(".service"):
        raise ValueError("Invalid unit name")
    if action not in ("start", "stop", "restart", "enable", "disable"):
        raise ValueError("Unsupported action")
    proc = root_helper.run_root_argv(["/bin/systemctl", action, "--no-pager", unit], timeout=40)
    output = "\n".join(x for x in [(proc.stdout or "").strip(), (proc.stderr or "").strip()] if x).strip()
    if proc.returncode != 0:
        raise RuntimeError(output or f"systemctl {action} failed with exit code {proc.returncode}")
    return {"unit": unit, "action": action, "ok": True, "output": output[:1000]}
