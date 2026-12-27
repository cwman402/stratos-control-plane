"""Core "local cloud" logic: subsystems, volumes, instances and gateway services.

Everything here maps one-to-one onto real resources:
  * Linux subsystem  -> Docker bridge network ``stratos-<sub_id>`` + labels
  * Windows subsystem -> ``C:\\ProgramData\\Stratos\\subsystems\\<sub_id>`` workspace
  * Linux instance   -> Docker container on the subsystem network
  * Windows instance -> supervised PowerShell process (HTTP echo template or custom command)
  * Volume           -> Docker volume (Linux) or directory (Windows)
  * Service          -> named HTTP route through the Stratos gateway
"""
from __future__ import annotations

import base64
import concurrent.futures
import hashlib
import hmac
import ipaddress
import json
import os
import posixpath
import random
import re
import secrets
import shlex
import socket
import subprocess
import threading
import time
from typing import Any, Callable

from . import audit, config, db, health as health_mod, root_helper, secrets_store, windows_node as win

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,28}[a-z0-9]$")
IMAGE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/:@-]{0,180}$")
ENV_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
COLORS = ["teal", "violet", "blue", "amber", "rose", "lime", "cyan", "orange"]
ID_ALPHABET = "0123456789abcdef"

_state_lock = threading.RLock()
_checks_lock = threading.RLock()
_win_ip_cache: tuple[float, str] | None = None


class CloudError(Exception):
    def __init__(self, message: str, status: int = 400, detail: str | None = None):
        super().__init__(message)
        self.message = message
        self.status = status
        self.detail = detail or message


# ---------------------------------------------------------------------------
# Generic helpers
# ---------------------------------------------------------------------------

def _hex(n: int) -> str:
    return "".join(secrets.choice(ID_ALPHABET) for _ in range(n))


def _vid(prefix: str, n: int = 8) -> str:
    return f"{prefix}-{_hex(n)}"


def validate_name(value: Any, field: str = "Name") -> str:
    name = str(value or "").strip().lower()
    if not name:
        raise CloudError(f"{field} is required", 422)
    if not NAME_RE.match(name):
        raise CloudError(
            f"{field} must be 2-30 characters: lowercase letters, numbers and hyphens, starting and ending with a letter or number",
            422,
        )
    return name


def _clean_docker_error(text: str) -> str:
    noise = (
        "Unable to find image", "Pulling from", "Pulling fs layer", "Waiting", "Verifying Checksum",
        "Download complete", "Extracting", "Pull complete", "Digest:", "Status: Downloaded",
        "Status: Image is up to date", "Already exists", "Pulling ", "Downloading", "Verifying",
    )
    lines = []
    for raw in (text or "").replace("\r", "").splitlines():
        line = raw.strip()
        if not line or any(line.startswith(n) for n in noise):
            continue
        lines.append(line)
    if not lines:
        return (text or "").strip()[-500:]
    return " | ".join(lines[-4:])[:900]


def docker(args: list[str], timeout: int = 60) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            ["docker", *args], capture_output=True, text=True, timeout=timeout,
            encoding="utf-8", errors="replace",
        )
    except FileNotFoundError as exc:
        raise CloudError("Docker is not installed on the Linux node", 503) from exc
    except subprocess.TimeoutExpired as exc:
        raise CloudError("Docker command timed out", 504, f"Docker command timed out after {timeout}s") from exc


def _docker_check(args: list[str], timeout: int = 60, action: str = "Docker operation") -> str:
    proc = docker(args, timeout=timeout)
    if proc.returncode != 0:
        msg = _clean_docker_error(proc.stderr or proc.stdout)
        raise CloudError(f"{action} failed: {msg}", 400, msg)
    return (proc.stdout or "").strip()


def windows_host_ip() -> str:
    """IPv4 address of the Windows host as seen from the Linux node."""
    global _win_ip_cache
    now = time.time()
    if _win_ip_cache and now - _win_ip_cache[0] < 60:
        return _win_ip_cache[1]
    ip = ""
    try:
        proc = subprocess.run(["ip", "-4", "route", "show", "default"], capture_output=True, text=True, timeout=5)
        m = re.search(r"default via (\d+\.\d+\.\d+\.\d+)", proc.stdout or "")
        if m:
            ip = m.group(1)
    except Exception:
        pass
    if not ip:
        try:
            ip = str(win.metrics(force=True).get("gateway") or "")
        except Exception:
            ip = ""
    if not ip:
        ip = "127.0.0.1"
    _win_ip_cache = (now, ip)
    return ip


def _tcp_up(host: str, port: int, timeout: float = 0.35) -> bool:
    if not port:
        return False
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except OSError:
        return False


def _port_reserved(port: int) -> bool:
    row = db.q1("SELECT 1 AS x FROM instances WHERE host_port = ? UNION SELECT 1 AS x FROM services WHERE host_port = ? LIMIT 1", (port, port))
    return row is not None


def _linux_port_free(port: int) -> bool:
    if _port_reserved(port):
        return False
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("127.0.0.1", port))
        return True
    except OSError:
        return False
    finally:
        s.close()


def _allocate_linux_port() -> int:
    for _ in range(200):
        port = random.randint(config.HOST_PORT_MIN, config.HOST_PORT_MAX)
        if _linux_port_free(port):
            return port
    for port in range(config.HOST_PORT_MIN, config.HOST_PORT_MAX + 1):
        if _linux_port_free(port):
            return port
    raise CloudError("No free host ports available in the Stratos range", 503)


def _win_port_in_use(port: int) -> bool:
    try:
        data = win.ps_json(
            f"$n = @(Get-NetTCPConnection -State Listen -LocalPort {int(port)} -ErrorAction SilentlyContinue).Count; ConvertTo-Json -InputObject $n -Compress",
            timeout=12,
        )
        return int(data or 0) > 0
    except Exception:
        # If we cannot inspect the Windows port table, let Start-Process surface the error.
        return False


def _win_port_ok(port: int) -> bool:
    return not _port_reserved(port) and not _win_port_in_use(port)


def _allocate_win_port() -> int:
    for _ in range(10):
        port = random.randint(config.WIN_PORT_MIN, config.WIN_PORT_MAX)
        if _win_port_ok(port):
            return port
    for port in range(config.WIN_PORT_MIN, config.WIN_PORT_MAX + 1):
        if _win_port_ok(port):
            return port
    raise CloudError("No free listening ports available on the Windows host", 503)


def _validate_env(env: Any) -> dict[str, str]:
    if env in (None, ""):
        return {}
    if not isinstance(env, dict):
        raise CloudError("env must be an object of KEY: value pairs", 422)
    if len(env) > 50:
        raise CloudError("At most 50 environment variables are allowed", 422)
    out: dict[str, str] = {}
    for k, v in env.items():
        key = str(k).strip()
        if not key:
            continue
        if not ENV_KEY_RE.match(key):
            raise CloudError(f"Invalid environment variable name: {key}", 422)
        val = "" if v is None else str(v)
        if len(val) > 4000:
            raise CloudError(f"Environment variable {key} is too long", 422)
        out[key] = val
    return out


def _validate_mount_path(path: str) -> str:
    p = (path or "").strip() or "/data"
    if not p.startswith("/") or "\x00" in p or p == "/":
        raise CloudError("mount_path must be an absolute path other than /", 422)
    if ".." in p.split("/"):
        raise CloudError("mount_path cannot contain '..'", 422)
    if ":" in p or any(ord(ch) < 32 for ch in p):
        raise CloudError("mount_path cannot contain ':' or control characters", 422)
    return p


def normalize_drive_letter(value: Any) -> str:
    s = str(value or "T").strip().rstrip(":\\/").upper()
    if not re.match(r"^[A-Z]$", s):
        raise CloudError("Drive must be a single Windows drive letter (for example T)", 422)
    return s


def drive_linux_mountpoint(letter: str) -> str:
    return f"/mnt/{letter.lower()}"


def ensure_drive_mount_ex(letter: str) -> tuple[str, bool]:
    """Make a Windows drive letter available inside WSL at /mnt/<letter> via drvfs.

    Returns (mountpoint, remounted) where remounted is True when the drvfs mount
    was created or recreated by this call (callers must then rebind containers).
    """
    letter = normalize_drive_letter(letter)
    try:
        present = win.drive_available(letter)
    except ValueError as exc:
        raise CloudError(str(exc), 422) from exc
    except Exception as exc:
        raise CloudError(f"Could not check Windows drive {letter}: on the Windows host: {exc}", 503) from exc
    if not present:
        raise CloudError(f"Windows drive {letter}: is not mounted on the Windows host", 422)
    target = drive_linux_mountpoint(letter)
    if not root_helper.available():
        raise CloudError("The privileged Linux root helper is unavailable; cannot mount Windows drives into Linux", 503)
    uid, gid = os.getuid(), os.getgid()
    script = (
        f"target={shlex.quote(target)}; letter={shlex.quote(letter)}; "
        'mkdir -p "$target"; '
        'ok=0; '
        'if mountpoint -q "$target" && timeout 5 ls "$target" >/dev/null 2>&1; then ok=1; fi; '
        'if [ "$ok" = "1" ]; then echo ok; exit 0; fi; '
        'if mountpoint -q "$target"; then umount -l "$target" 2>/dev/null || true; fi; '
        f'mount -t drvfs "$letter:" "$target" -o uid={int(uid)},gid={int(gid)},noatime || exit 1; '
        'timeout 5 ls "$target" >/dev/null 2>&1 || exit 1; '
        'echo remounted'
    )
    try:
        proc = root_helper.run_root_script(script, timeout=35)
    except Exception as exc:
        raise CloudError(f"Could not mount Windows drive {letter}: into WSL at {target}: {exc}", 503) from exc
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        raise CloudError(f"Windows drive {letter}: is mounted on Windows but could not be accessed in WSL at {target}: {detail[:300]}", 503)
    return target, "remounted" in (proc.stdout or "")


def ensure_drive_mount(letter: str) -> str:
    return ensure_drive_mount_ex(letter)[0]


def _validate_drive_subpath(value: str) -> str:
    """Optional relative folder on the drive where per-subsystem volumes are created."""
    raw = str(value or "Stratos").strip().strip("\\/")
    if not raw or len(raw) > 120:
        raise CloudError("Drive base folder must be 1-120 characters", 422)
    parts = re.split(r"[\\/]+", raw)
    clean: list[str] = []
    for part in parts:
        if not part or part in (".", "..") or not re.match(r"^[A-Za-z0-9._ -]{1,64}$", part):
            raise CloudError("Drive base folder contains an invalid path segment", 422)
        clean.append(part)
    return "\\".join(clean)


def _api_key_for(sub_id: str) -> str:
    return f"stk_{sub_id.split('-')[1]}_{secrets.token_urlsafe(24)}"


def _hash_key(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def _key_prefix(key: str) -> str:
    return key[:13]


# ---------------------------------------------------------------------------
# Subsystems
# ---------------------------------------------------------------------------

def _subsystem_usage(sid: str) -> dict:
    row = db.q1(
        """SELECT COUNT(*) AS instances,
                  COALESCE(SUM(CASE WHEN status = 'running' THEN 1 ELSE 0 END), 0) AS running,
                  COALESCE(SUM(cpu), 0) AS vcpu, COALESCE(SUM(memory_mb), 0) AS memory_mb
           FROM instances WHERE subsystem_id = ?""",
        (sid,),
    )
    vols = db.q1("SELECT COUNT(*) AS n FROM volumes WHERE subsystem_id = ?", (sid,))
    svcs = db.q1("SELECT COUNT(*) AS n FROM services WHERE subsystem_id = ?", (sid,))
    return {
        "instances": int(row["instances"]), "instances_running": int(row["running"]),
        "vcpu": round(float(row["vcpu"]), 2), "memory_mb": int(row["memory_mb"]),
        "volumes": int(vols["n"]), "services": int(svcs["n"]),
    }


def _subsystem_dict(row: Any, include_usage: bool = True) -> dict:
    d = {
        "id": row["id"], "name": row["name"], "description": row["description"],
        "cidr": row["cidr"], "color": row["color"], "status": row["status"],
        "api_key_prefix": row["api_key_prefix"], "api_key_created_at": row["api_key_created_at"],
        "quota_vcpu": float(row["quota_vcpu"]), "quota_memory_mb": int(row["quota_memory_mb"]),
        "quota_instances": int(row["quota_instances"]), "quota_volumes": int(row["quota_volumes"]),
        "created_at": row["created_at"],
        "network": f"stratos-{row['id']}",
        "windows_workspace": win.SUBSYSTEM_ROOT + "\\" + row["id"],
    }
    if include_usage:
        d["usage"] = _subsystem_usage(row["id"])
    return d


def _get_subsystem_row(sid: str):
    row = db.q1("SELECT * FROM subsystems WHERE id = ?", (sid,))
    if not row:
        raise CloudError("Subsystem not found", 404)
    return row


def list_subsystems() -> list[dict]:
    return [_subsystem_dict(r) for r in db.q("SELECT * FROM subsystems ORDER BY created_at DESC")]


def get_subsystem(sid: str) -> dict:
    return _subsystem_dict(_get_subsystem_row(sid))


def _validate_quota(data: dict, existing: dict | None = None) -> dict:
    base = {
        "quota_vcpu": float(existing["quota_vcpu"]) if existing else config.DEFAULT_QUOTA["quota_vcpu"],
        "quota_memory_mb": int(existing["quota_memory_mb"]) if existing else config.DEFAULT_QUOTA["quota_memory_mb"],
        "quota_instances": int(existing["quota_instances"]) if existing else config.DEFAULT_QUOTA["quota_instances"],
        "quota_volumes": int(existing["quota_volumes"]) if existing else config.DEFAULT_QUOTA["quota_volumes"],
    }
    limits = {"quota_vcpu": (0.25, 128.0), "quota_memory_mb": (128, 262144), "quota_instances": (1, 200), "quota_volumes": (0, 200)}
    for key, (lo, hi) in limits.items():
        if key in data and data[key] is not None:
            try:
                val = float(data[key]) if key == "quota_vcpu" else int(data[key])
            except (TypeError, ValueError) as exc:
                raise CloudError(f"{key} must be a number", 422) from exc
            if not (lo <= val <= hi):
                raise CloudError(f"{key} must be between {lo} and {hi}", 422)
            base[key] = val
    return base


def create_subsystem(data: dict, actor: str = "admin") -> dict:
    name = validate_name(data.get("name"), "Subsystem name")
    description = str(data.get("description") or "").strip()[:280]
    color = str(data.get("color") or "").strip().lower()
    quotas = _validate_quota(data)
    if not color:
        with _state_lock:
            color = COLORS[db.q1("SELECT COUNT(*) AS n FROM subsystems")["n"] % len(COLORS)]
    if color not in COLORS:
        raise CloudError("Unknown color", 422)
    target_sid = ""
    try:
        with _state_lock:
            if db.q1("SELECT 1 AS x FROM subsystems WHERE name = ?", (name,)):
                raise CloudError(f"A subsystem named '{name}' already exists", 409)
            if data.get("cidr"):
                raw_cidr = str(data["cidr"]).strip()
                try:
                    net = ipaddress.ip_network(raw_cidr, strict=True)
                except ValueError as exc:
                    raise CloudError("CIDR must be a valid IPv4 network such as 172.30.5.0/24", 422) from exc
                if net.version != 4 or not (16 <= net.prefixlen <= 28):
                    raise CloudError("CIDR must be IPv4 with a prefix between /16 and /28", 422)
                cidr = str(net)
            else:
                cidr = ""
            existing = db.q("SELECT cidr, name FROM subsystems")
            if cidr:
                cand = ipaddress.ip_network(cidr)
                for row in existing:
                    if cand.overlaps(ipaddress.ip_network(row["cidr"])):
                        raise CloudError(f"CIDR {cidr} overlaps subsystem '{row['name']}' ({row['cidr']})", 409)
            else:
                for n in range(1, 255):
                    cand = ipaddress.ip_network(f"172.30.{n}.0/24")
                    if not any(cand.overlaps(ipaddress.ip_network(r["cidr"])) for r in existing):
                        cidr = str(cand)
                        break
                if not cidr:
                    raise CloudError("No free automatic CIDR blocks remain", 409)

            # Loop in the unlikely event the generated id already exists.
            for _ in range(5):
                sid = _vid("sub", 6)
                if not db.q1("SELECT 1 AS x FROM subsystems WHERE id = ?", (sid,)):
                    break
            else:
                raise CloudError("Could not allocate a subsystem id", 500)

            network = f"stratos-{sid}"
            proc = docker(
                ["network", "create", "--driver", "bridge", "--subnet", cidr,
                 "--label", config.LABEL_MANAGED, "--label", f"{config.LABEL_SUBSYSTEM}={sid}", network],
                timeout=30,
            )
            if proc.returncode != 0:
                raise CloudError(f"Could not create isolated network: {_clean_docker_error(proc.stderr or proc.stdout)}", 502)

            api_key = _api_key_for(sid)
            now = db.utcnow()
            try:
                with db.tx() as conn:
                    conn.execute(
                        """INSERT INTO subsystems (id, name, description, cidr, color, status, api_key_hash, api_key_prefix,
                               api_key_created_at, quota_vcpu, quota_memory_mb, quota_instances, quota_volumes, created_at)
                           VALUES (?, ?, ?, ?, ?, 'active', ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (sid, name, description, cidr, color, _hash_key(api_key), _key_prefix(api_key), now,
                         quotas["quota_vcpu"], quotas["quota_memory_mb"], quotas["quota_instances"], quotas["quota_volumes"], now),
                    )
            except Exception:
                docker(["network", "rm", network], timeout=20)
                raise
            target_sid = sid
            try:
                win.create_subsystem_dir(sid)
            except Exception:
                pass
        audit.log_event("subsystem.create", f"{name} ({sid})", "ok", f"CIDR {cidr}", sid, actor)
        result = get_subsystem(sid)
        result["api_key"] = api_key
        return result
    except CloudError as exc:
        audit.log_event("subsystem.create", name, "error", exc.message, target_sid or None, actor)
        raise


def update_subsystem(sid: str, data: dict, actor: str = "admin") -> dict:
    with _state_lock:
        row = _get_subsystem_row(sid)
        quotas = _validate_quota(data, dict(row))
        usage = _subsystem_usage(sid)
        if quotas["quota_instances"] < usage["instances"]:
            raise CloudError(f"quota_instances ({quotas['quota_instances']}) is below current usage ({usage['instances']})", 409)
        if quotas["quota_vcpu"] + 1e-9 < usage["vcpu"]:
            raise CloudError(f"quota_vcpu ({quotas['quota_vcpu']}) is below current usage ({usage['vcpu']})", 409)
        if quotas["quota_memory_mb"] < usage["memory_mb"]:
            raise CloudError(f"quota_memory_mb ({quotas['quota_memory_mb']}) is below current usage ({usage['memory_mb']})", 409)
        if quotas["quota_volumes"] < usage["volumes"]:
            raise CloudError(f"quota_volumes ({quotas['quota_volumes']}) is below current usage ({usage['volumes']})", 409)
        description = str(data.get("description", row["description"]) or "").strip()[:280]
        with db.tx() as conn:
            conn.execute(
                """UPDATE subsystems SET description = ?, quota_vcpu = ?, quota_memory_mb = ?, quota_instances = ?, quota_volumes = ? WHERE id = ?""",
                (description, quotas["quota_vcpu"], quotas["quota_memory_mb"], quotas["quota_instances"], quotas["quota_volumes"], sid),
            )
    audit.log_event("subsystem.update", f"{row['name']} ({sid})", "ok", "Updated description/quotas", sid, actor)
    return get_subsystem(sid)


def rotate_api_key(sid: str, actor: str = "admin") -> dict:
    with _state_lock:
        row = _get_subsystem_row(sid)
        key = _api_key_for(sid)
        now = db.utcnow()
        with db.tx() as conn:
            conn.execute(
                "UPDATE subsystems SET api_key_hash = ?, api_key_prefix = ?, api_key_created_at = ? WHERE id = ?",
                (_hash_key(key), _key_prefix(key), now, sid),
            )
    audit.log_event("subsystem.rotate_key", f"{row['name']} ({sid})", "ok", "API key rotated; previous key revoked", sid, actor)
    result = get_subsystem(sid)
    result["api_key"] = key
    return result


def delete_subsystem(sid: str, force: bool = False, actor: str = "admin") -> dict:
    with _state_lock:
        row = _get_subsystem_row(sid)
        name = row["name"]
        usage = _subsystem_usage(sid)
        if not force and (usage["instances"] or usage["volumes"] or usage["services"]):
            raise CloudError(
                f"Subsystem is not empty ({usage['instances']} instances, {usage['volumes']} volumes, {usage['services']} services). "
                "Confirm force teardown to delete everything inside it.",
                409,
            )
        if force:
            for inst in db.q("SELECT id FROM instances WHERE subsystem_id = ?", (sid,)):
                try:
                    _delete_instance_unlocked(inst["id"], "admin", quiet=True)
                except CloudError:
                    pass
            for vol in db.q("SELECT id FROM volumes WHERE subsystem_id = ?", (sid,)):
                try:
                    _delete_volume_unlocked(vol["id"], "admin", quiet=True)
                except CloudError:
                    pass
            with db.tx() as conn:
                conn.execute("DELETE FROM services WHERE subsystem_id = ?", (sid,))
        network = f"stratos-{sid}"
        try:
            docker(["network", "rm", network], timeout=25)
        except CloudError:
            pass
        try:
            win.remove_subsystem_dir(sid)
        except Exception:
            pass
        with db.tx() as conn:
            conn.execute("DELETE FROM secrets WHERE subsystem_id = ?", (sid,))
            conn.execute("DELETE FROM subsystems WHERE id = ?", (sid,))
    audit.log_event("subsystem.delete", f"{name} ({sid})", "ok", "Torn down with all resources" if force else "Deleted", sid, actor)
    return {"ok": True, "id": sid}


def verify_api_key(sid: str, key: str | None) -> bool:
    if not key:
        return False
    row = db.q1("SELECT api_key_hash FROM subsystems WHERE id = ?", (sid,))
    if not row or not row["api_key_hash"]:
        return False
    return hmac.compare_digest(str(row["api_key_hash"]), _hash_key(key))


# ---------------------------------------------------------------------------
# Volumes
# ---------------------------------------------------------------------------

def _volume_dict(row: Any) -> dict:
    attached = None
    inst = db.q1("SELECT id, name FROM instances WHERE volume_id = ? LIMIT 1", (row["id"],))
    if inst:
        attached = {"id": inst["id"], "name": inst["name"]}
    return {
        "id": row["id"], "subsystem_id": row["subsystem_id"], "subsystem_name": row["subsystem_name"],
        "name": row["name"], "node": row["node"], "driver": row["driver"], "docker_name": row["docker_name"],
        "mountpoint": row["mountpoint"],
        "windows_path": row["windows_path"] if "windows_path" in row.keys() else None,
        "shared": row["driver"] == "drive",
        "attached_to": attached, "created_at": row["created_at"],
    }


def list_volumes() -> list[dict]:
    rows = db.q(
        """SELECT v.*, s.name AS subsystem_name FROM volumes v JOIN subsystems s ON s.id = v.subsystem_id
           ORDER BY v.created_at DESC"""
    )
    return [_volume_dict(r) for r in rows]


def _volume_row(vid: str):
    row = db.q1(
        """SELECT v.*, s.name AS subsystem_name FROM volumes v JOIN subsystems s ON s.id = v.subsystem_id WHERE v.id = ?""",
        (vid,),
    )
    if not row:
        raise CloudError("Volume not found", 404)
    return row


def create_volume(data: dict, actor: str = "admin") -> dict:
    sid = str(data.get("subsystem_id") or "")
    name = validate_name(data.get("name"), "Volume name")
    node = str(data.get("node") or "linux").lower()
    if node not in ("linux", "windows", "shared"):
        raise CloudError("node must be 'linux', 'windows' or 'shared'", 422)
    vid = ""
    try:
        with _state_lock:
            sub = _get_subsystem_row(sid)
            if db.q1("SELECT 1 AS x FROM volumes WHERE subsystem_id = ? AND name = ?", (sid, name)):
                raise CloudError(f"A volume named '{name}' already exists in this subsystem", 409)
            usage = _subsystem_usage(sid)
            if usage["volumes"] + 1 > int(sub["quota_volumes"]):
                raise CloudError(f"Volume quota reached ({sub['quota_volumes']}). Increase the subsystem quota to add more.", 409)
            vid = _vid("vol")
            docker_name = None
            windows_path = None
            if node == "linux":
                docker_name = f"stratos-{sid}-{name}"
                _docker_check(
                    ["volume", "create", "--label", config.LABEL_MANAGED, "--label", f"{config.LABEL_SUBSYSTEM}={sid}",
                     "--label", f"{config.LABEL_VOLUME}={vid}", docker_name],
                    action="Volume creation",
                )
                mountpoint = _docker_check(["volume", "inspect", "--format", "{{.Mountpoint}}", docker_name], action="Volume inspection")
                driver = "local"
            elif node == "shared":
                letter = normalize_drive_letter(data.get("drive") or data.get("drive_letter") or "T")
                base = _validate_drive_subpath(str(data.get("base_path") or data.get("base") or "Stratos"))
                linux_root = ensure_drive_mount(letter)
                windows_path = f"{letter}:\\{base}\\{sid}\\{name}"
                mountpoint = posixpath.join(linux_root, *base.replace("\\", "/").split("/"), sid, name)
                try:
                    win.create_dir_at(windows_path)
                except Exception as exc:
                    raise CloudError(f"Could not create folder {windows_path} on Windows drive {letter}: {exc}", 502) from exc
                try:
                    os.makedirs(mountpoint, exist_ok=True)
                except Exception:
                    pass
                driver = "drive"
            else:
                mountpoint = win.create_volume_dir(vid)
                windows_path = mountpoint
                driver = "directory"
            try:
                with db.tx() as conn:
                    conn.execute(
                        """INSERT INTO volumes (id, subsystem_id, name, node, driver, docker_name, mountpoint, windows_path, created_at)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (vid, sid, name, node, driver, docker_name, mountpoint, windows_path, db.utcnow()),
                    )
            except Exception:
                if node == "linux" and docker_name:
                    docker(["volume", "rm", "-f", docker_name], timeout=20)
                elif node == "windows":
                    try:
                        win.remove_volume_dir(vid)
                    except Exception:
                        pass
                raise
        audit.log_event("volume.create", f"{name} ({vid})", "ok", f"{node} · {driver}", sid, actor)
        return _volume_dict(_volume_row(vid))
    except CloudError as exc:
        audit.log_event("volume.create", name, "error", exc.message, sid or None, actor)
        raise


def _delete_volume_unlocked(vid: str, actor: str, quiet: bool = False) -> dict:
    row = _volume_row(vid)
    used = db.q1("SELECT id, name FROM instances WHERE volume_id = ? LIMIT 1", (vid,))
    if used:
        raise CloudError(f"Volume is attached to instance '{used['name']}'. Delete that instance first.", 409)
    if row["driver"] == "drive":
        # External/shared drive volumes: only remove the Stratos registration; data on the drive is never deleted.
        pass
    elif row["node"] == "linux" and row["docker_name"]:
        try:
            proc = docker(["volume", "rm", row["docker_name"]], timeout=25)
            if proc.returncode != 0 and "no such volume" not in (proc.stderr or "").lower():
                raise CloudError(f"Could not remove Docker volume: {_clean_docker_error(proc.stderr or proc.stdout)}", 502)
        except CloudError:
            raise
    else:
        try:
            win.remove_volume_dir(vid)
        except Exception:
            pass
    with db.tx() as conn:
        conn.execute("DELETE FROM volumes WHERE id = ?", (vid,))
    if not quiet:
        detail = "Registration removed; data kept on drive" if row["driver"] == "drive" else "Volume deleted"
        audit.log_event("volume.delete", f"{row['name']} ({vid})", "ok", detail, row["subsystem_id"], actor)
    return {"ok": True, "id": vid}


def delete_volume(vid: str, actor: str = "admin") -> dict:
    with _state_lock:
        try:
            return _delete_volume_unlocked(vid, actor)
        except CloudError as exc:
            audit.log_event("volume.delete", vid, "error", exc.message, None, actor)
            raise


# ---------------------------------------------------------------------------
# Services (model helpers; probe logic lives below)
# ---------------------------------------------------------------------------

def upstream_url(node: str, host_port: int) -> str:
    base = f"http://{windows_host_ip()}:{host_port}/" if node == "windows" else f"http://127.0.0.1:{host_port}/"
    return base


def service_local_url(node: str, host_port: int) -> str:
    """URL as seen from the node that hosts the target."""
    return f"http://localhost:{host_port}/"


def _service_dict(row: Any) -> dict:
    try:
        checks = json.loads(row["checks_json"] or "{}")
    except Exception:
        checks = {}
    gw_path = f"/gw/{row['subsystem_id']}/{row['slug']}/"
    return {
        "id": row["id"], "subsystem_id": row["subsystem_id"],
        "subsystem_name": row["subsystem_name"] if "subsystem_name" in row.keys() else "",
        "name": row["name"], "slug": row["slug"], "instance_id": row["instance_id"],
        "instance_name": row["instance_name"] if "instance_name" in row.keys() else "",
        "target_node": row["target_node"], "host_port": int(row["host_port"]), "protocol": row["protocol"],
        "upstream_url": upstream_url(row["target_node"], int(row["host_port"])),
        "local_url": service_local_url(row["target_node"], int(row["host_port"])),
        "gateway_path": gw_path, "checks": checks, "created_at": row["created_at"],
        "instance_status": row["instance_status"] if "instance_status" in row.keys() else "unknown",
    }


_SERVICE_SELECT = """
SELECT s.*, sub.name AS subsystem_name, i.name AS instance_name, i.status AS instance_status
FROM services s
JOIN subsystems sub ON sub.id = s.subsystem_id
JOIN instances i ON i.id = s.instance_id
"""


def list_services() -> list[dict]:
    return [_service_dict(r) for r in db.q(_SERVICE_SELECT + " ORDER BY s.created_at DESC")]


def _service_row(svc_id: str):
    row = db.q1(_SERVICE_SELECT + " WHERE s.id = ?", (svc_id,))
    if not row:
        raise CloudError("Service not found", 404)
    return row


def get_service(svc_id: str) -> dict:
    return _service_dict(_service_row(svc_id))


def _insert_service(conn, sid: str, instance_row: Any, name: str) -> tuple[str, str]:
    """Insert a service row inside an existing transaction. Returns (service_id, name)."""
    if db.q1("SELECT 1 AS x FROM services WHERE instance_id = ?", (instance_row["id"],)):
        raise CloudError("This instance already has a registered service", 409)
    existing = conn.execute("SELECT 1 AS x FROM services WHERE subsystem_id = ? AND slug = ?", (sid, name)).fetchone()
    if existing:
        raise CloudError(f"A service named '{name}' already exists in this subsystem", 409)
    if not instance_row["host_port"]:
        raise CloudError("Instance has no published port. Relaunch it with a published port to register a service.", 400)
    svc_id = _vid("svc")
    now = db.utcnow()
    conn.execute(
        """INSERT INTO services (id, subsystem_id, name, slug, instance_id, protocol, host_port, target_node, checks_json, created_at)
           VALUES (?, ?, ?, ?, ?, 'http', ?, ?, '{}', ?)""",
        (svc_id, sid, name, name, instance_row["id"], int(instance_row["host_port"]), instance_row["node"], now),
    )
    health_mod.insert_default_check(conn, svc_id, now)
    return svc_id, name


def create_service(data: dict, actor: str = "admin") -> dict:
    sid = str(data.get("subsystem_id") or "")
    inst_id = str(data.get("instance_id") or "")
    name = validate_name(data.get("name"), "Service name")
    svc_id = ""
    try:
        with _state_lock:
            _get_subsystem_row(sid)
            inst = db.q1("SELECT * FROM instances WHERE id = ?", (inst_id,))
            if not inst:
                raise CloudError("Instance not found", 404)
            if inst["subsystem_id"] != sid:
                raise CloudError("Instance does not belong to that subsystem", 400)
            with db.tx() as conn:
                svc_id, _ = _insert_service(conn, sid, inst, name)
        audit.log_event("service.register", f"{name} ({svc_id})", "ok", f"→ {inst['name']} on {inst['node']}:{inst['host_port']}", sid, actor)
        start_background_test(svc_id)
        return get_service(svc_id)
    except CloudError as exc:
        audit.log_event("service.register", name, "error", exc.message, sid or None, actor)
        raise


def delete_service(svc_id: str, actor: str = "admin") -> dict:
    with _state_lock:
        row = _service_row(svc_id)
        with db.tx() as conn:
            conn.execute("DELETE FROM health_checks WHERE service_id = ?", (svc_id,))
            conn.execute("DELETE FROM services WHERE id = ?", (svc_id,))
    audit.log_event("service.delete", f"{row['name']} ({svc_id})", "ok", "Route removed from gateway", row["subsystem_id"], actor)
    return {"ok": True, "id": svc_id}


def get_service_by_route(sid: str, slug: str):
    return db.q1(
        """SELECT s.*, sub.name AS subsystem_name, i.name AS instance_name, i.status AS instance_status
           FROM services s JOIN subsystems sub ON sub.id = s.subsystem_id JOIN instances i ON i.id = s.instance_id
           WHERE s.subsystem_id = ? AND s.slug = ?""",
        (sid, slug),
    )


# ---------------------------------------------------------------------------
# Instance helpers
# ---------------------------------------------------------------------------

_INSTANCE_SELECT = """
SELECT i.*, sub.name AS subsystem_name,
       (SELECT id FROM services WHERE instance_id = i.id) AS service_id,
       (SELECT slug FROM services WHERE instance_id = i.id) AS service_slug
FROM instances i JOIN subsystems sub ON sub.id = i.subsystem_id
"""


def _instance_dict(row: Any) -> dict:
    try:
        env = json.loads(row["env_json"] or "{}")
    except Exception:
        env = {}
    try:
        secret_ids = json.loads(row["secret_ids_json"] or "[]")
    except Exception:
        secret_ids = []
    return {
        "id": row["id"], "subsystem_id": row["subsystem_id"], "subsystem_name": row["subsystem_name"],
        "host_network": bool(row["host_network"]) if "host_network" in row.keys() else False,
        "command_mode": (row["command_mode"] if "command_mode" in row.keys() else "shell") or "shell",
        "name": row["name"], "node": row["node"], "kind": row["kind"], "image": row["image"],
        "command": row["command"], "template": row["template"], "cpu": float(row["cpu"]),
        "memory_mb": int(row["memory_mb"]), "env": env, "secret_ids": secret_ids, "volume_id": row["volume_id"],
        "mount_path": row["mount_path"], "host_port": row["host_port"], "container_port": row["container_port"],
        "status": row["status"], "status_detail": row["status_detail"],
        "desired_state": (row["desired_state"] if "desired_state" in row.keys() else ("running" if row["status"] == "running" else "stopped")) or "running",
        "service_id": row["service_id"] if "service_id" in row.keys() else None,
        "service_slug": row["service_slug"] if "service_slug" in row.keys() else None,
        "created_at": row["created_at"], "updated_at": row["updated_at"],
    }


def _instance_row(iid: str):
    row = db.q1(_INSTANCE_SELECT + " WHERE i.id = ?", (iid,))
    if not row:
        raise CloudError("Instance not found", 404)
    return row


def _compute_quota(conn, sid: str, cpu: float, memory_mb: int) -> None:
    sub = conn.execute("SELECT * FROM subsystems WHERE id = ?", (sid,)).fetchone()
    if not sub:
        raise CloudError("Subsystem not found", 404)
    row = conn.execute(
        "SELECT COUNT(*) AS n, COALESCE(SUM(cpu), 0) AS vcpu, COALESCE(SUM(memory_mb), 0) AS mem FROM instances WHERE subsystem_id = ?",
        (sid,),
    ).fetchone()
    if int(row["n"]) + 1 > int(sub["quota_instances"]):
        raise CloudError(f"Instance quota reached ({sub['quota_instances']}). Increase the subsystem quota to launch more.", 409)
    if float(row["vcpu"]) + cpu > float(sub["quota_vcpu"]) + 1e-9:
        raise CloudError(
            f"vCPU quota exceeded: using {float(row['vcpu']):g} of {float(sub['quota_vcpu']):g} vCPU, requested {cpu:g} vCPU.", 409
        )
    if int(row["mem"]) + memory_mb > int(sub["quota_memory_mb"]):
        raise CloudError(
            f"Memory quota exceeded: using {int(row['mem'])} of {int(sub['quota_memory_mb'])} MB, requested {memory_mb} MB.", 409
        )


def _refresh_statuses() -> None:
    """Reconcile stored instance status with the real runtime state."""
    # Linux containers
    linux_rows = db.q("SELECT id, container_id, status FROM instances WHERE node = 'linux' AND container_id IS NOT NULL")
    if linux_rows:
        ids = [r["container_id"] for r in linux_rows]
        try:
            proc = docker(["inspect", "--format", "{{.Id}}|{{.State.Status}}|{{.State.Running}}|{{.State.ExitCode}}", *ids], timeout=20)
            state_map: dict[str, tuple[str, bool, int]] = {}
            for line in (proc.stdout or "").splitlines():
                parts = line.strip().split("|")
                if len(parts) == 4:
                    state_map[parts[0][:12]] = (parts[1], parts[2].lower() == "true", int(parts[3] or 0))
            now = db.utcnow()
            for r in linux_rows:
                if r["status"] not in ("running",):
                    continue
                st = state_map.get(r["container_id"][:12])
                if st is None:
                    with db.tx() as conn:
                        conn.execute("UPDATE instances SET status = 'missing', status_detail = ?, updated_at = ? WHERE id = ?",
                                     ("Container no longer exists on the Linux node", now, r["id"]))
                elif not st[1]:
                    detail = f"Exited with code {st[2]}" if st[0] in ("exited", "dead") else f"Container is {st[0]}"
                    with db.tx() as conn:
                        conn.execute("UPDATE instances SET status = 'exited', status_detail = ?, updated_at = ? WHERE id = ?",
                                     (detail, now, r["id"]))
        except CloudError:
            pass
    # Host services (e.g. Colibri): status follows a local TCP listener on the configured port.
    host_rows = db.q("SELECT id, host_port, status, desired_state FROM instances WHERE node = 'linux' AND kind = 'host'")
    if host_rows:
        now = db.utcnow()
        for r in host_rows:
            if r["status"] == "stopped":
                continue
            port = int(r["host_port"] or 0)
            up = _tcp_up("127.0.0.1", port)
            if up and r["status"] != "running":
                with db.tx() as conn:
                    conn.execute("UPDATE instances SET status = 'running', status_detail = NULL, updated_at = ? WHERE id = ?", (now, r["id"]))
            elif not up and r["status"] == "running":
                with db.tx() as conn:
                    conn.execute("UPDATE instances SET status = 'exited', status_detail = ?, updated_at = ? WHERE id = ?",
                                 (f"No process listening on port {port}", now, r["id"]))
    # Windows processes
    win_rows = db.q("SELECT id, pid, status FROM instances WHERE node = 'windows' AND status = 'running'")
    if win_rows:
        pids = [int(r["pid"]) for r in win_rows if r["pid"]]
        alive = win.running_pids(pids) if pids else set()
        now = db.utcnow()
        for r in win_rows:
            if r["pid"] and int(r["pid"]) in alive:
                continue
            with db.tx() as conn:
                conn.execute("UPDATE instances SET status = 'exited', status_detail = ?, updated_at = ? WHERE id = ?",
                             ("Process is no longer running", now, r["id"]))


def list_instances(refresh: bool = True) -> list[dict]:
    if refresh:
        try:
            _refresh_statuses()
        except Exception:
            pass
    return [_instance_dict(r) for r in db.q(_INSTANCE_SELECT + " ORDER BY i.created_at DESC")]


def get_instance(iid: str, refresh: bool = True) -> dict:
    if refresh:
        try:
            _refresh_statuses()
        except Exception:
            pass
    return _instance_dict(_instance_row(iid))


def _infer_node_kind(data: dict) -> tuple[str, str]:
    node = str(data.get("node") or "linux").lower()
    if node not in ("linux", "windows"):
        raise CloudError("node must be 'linux' or 'windows'", 422)
    kind = str(data.get("kind") or ("container" if node == "linux" else "process")).lower()
    if node == "linux" and kind != "container":
        raise CloudError("Linux instances must be containers", 422)
    if node == "windows" and kind != "process":
        raise CloudError("Windows instances are supervised processes", 422)
    return node, kind


def launch_instance(data: dict, actor: str = "admin") -> dict:
    node, kind = _infer_node_kind(data)
    sid = str(data.get("subsystem_id") or "")
    name = validate_name(data.get("name"), "Instance name")
    try:
        with _state_lock:
            sub = _get_subsystem_row(sid)
            if db.q1("SELECT 1 AS x FROM instances WHERE subsystem_id = ? AND name = ?", (sid, name)):
                raise CloudError(f"An instance named '{name}' already exists in this subsystem", 409)
            try:
                cpu = float(data.get("cpu", 0.25))
                memory_mb = int(data.get("memory_mb", 256))
            except (TypeError, ValueError) as exc:
                raise CloudError("cpu and memory_mb must be numbers", 422) from exc
            if not (0.05 <= cpu <= 64):
                raise CloudError("cpu must be between 0.05 and 64", 422)
            if not (32 <= memory_mb <= 131072):
                raise CloudError("memory_mb must be between 32 and 131072", 422)
            env_explicit = _validate_env(data.get("env"))
            try:
                secret_env, secret_ids, secret_names = secrets_store.resolve_for_launch(sid, data.get("secret_ids") or [])
            except secrets_store.SecretError as exc:
                raise CloudError(exc.message, exc.status) from exc
            env = {**secret_env, **env_explicit}  # explicit env vars override secrets of the same name
            stored_env = env_explicit  # only non-secret env is stored on the instance row
            publish = bool(data.get("publish_service", False))
            port_in = data.get("port")
            port: int | None = None
            if port_in not in (None, "", 0, "0"):
                try:
                    port = int(port_in)
                except (TypeError, ValueError) as exc:
                    raise CloudError("port must be an integer", 422) from exc
                if not (1 <= port <= 65535):
                    raise CloudError("port must be between 1 and 65535", 422)

            host_network = bool(data.get("host_network", False))
            if host_network and node != "linux":
                raise CloudError("host_network is only supported for Linux containers", 422)
            command_mode = str(data.get("command_mode") or "shell").lower()
            if command_mode not in ("shell", "argv"):
                raise CloudError("command_mode must be 'shell' or 'argv'", 422)

            if node == "linux":
                result = _launch_linux(data, sub, name, cpu, memory_mb, env, publish, port, actor, secret_ids, stored_env,
                                       host_network=host_network, command_mode=command_mode)
            else:
                result = _launch_windows(data, sub, name, cpu, memory_mb, env, publish, port, actor, secret_ids, stored_env)
        return result
    except CloudError as exc:
        audit.log_event("instance.launch", name, "error", exc.message, sid or None, actor)
        raise


def _launch_linux(data: dict, sub: Any, name: str, cpu: float, memory_mb: int, env: dict[str, str],
                  publish: bool, port: int | None, actor: str, secret_ids: list[str] | None = None,
                  stored_env: dict[str, str] | None = None, host_network: bool = False,
                  command_mode: str = "shell") -> dict:
    secret_ids = secret_ids or []
    if stored_env is None:
        stored_env = env
    sid = sub["id"]
    image = str(data.get("image") or "").strip()
    if not image or not IMAGE_RE.match(image) or image.startswith("-"):
        raise CloudError("A valid container image is required (for example nginx:alpine)", 422)
    command = str(data.get("command") or "").strip()
    if len(command) > 4000:
        raise CloudError("command is too long", 422)
    template = str(data.get("template") or "custom")[:40]
    host_network = bool(host_network)
    command_mode = "argv" if command_mode == "argv" else "shell"
    argv: list[str] = []
    if command and command_mode == "argv":
        try:
            argv = shlex.split(command)
        except ValueError as exc:
            raise CloudError(f"command could not be parsed as argv: {exc}", 422) from exc
        if not argv:
            raise CloudError("command is empty", 422)

    # Volume validation
    volume = None
    mount_path = None
    volume_source = None
    if data.get("volume_id"):
        volume = db.q1("SELECT * FROM volumes WHERE id = ?", (str(data["volume_id"]),))
        if not volume:
            raise CloudError("Volume not found", 404)
        if volume["subsystem_id"] != sid:
            raise CloudError("Volume belongs to a different subsystem", 400)
        if volume["driver"] == "drive":
            letter = normalize_drive_letter(str(volume["windows_path"] or "T")[:1])
            ensure_drive_mount(letter)
            volume_source = str(volume["mountpoint"] or "")
            if not volume_source or not os.path.isdir(volume_source):
                raise CloudError(f"Shared drive volume path is not available inside WSL: {volume_source}", 503)
        elif volume["node"] != "linux":
            raise CloudError("Only Linux or shared-drive volumes can be attached to Linux containers", 400)
        else:
            volume_source = f"{volume['docker_name']}"
        mount_path = _validate_mount_path(str(data.get("mount_path") or "/data"))

    with _state_lock:
        with db.tx() as conn:
            _compute_quota(conn, sid, cpu, memory_mb)
        if publish:
            if port is None:
                raise CloudError("A container port is required to publish a service", 422)
            existing_svc = db.q1("SELECT 1 AS x FROM services WHERE subsystem_id = ? AND slug = ?", (sid, name))
            if existing_svc:
                raise CloudError(f"A service named '{name}' already exists. Choose a different instance name or turn off service publishing.", 409)
            if volume and existing_svc:
                pass

        iid = _vid("i")
        container_name = f"stratos-{sid}-{iid}"
        if host_network:
            host_port = port if (publish and port is not None) else None
        else:
            host_port = _allocate_linux_port() if port is not None else None
        args = [
            "run", "-d", "--name", container_name,
            "--label", config.LABEL_MANAGED,
            "--label", f"{config.LABEL_SUBSYSTEM}={sid}",
            "--label", f"{config.LABEL_INSTANCE}={iid}",
            "--label", f"stratos.name={name}",
            "--network", "host" if host_network else f"stratos-{sid}",
            "--cpus", f"{cpu:g}", "--memory", f"{memory_mb}m",
            "--restart", "unless-stopped",
        ]
        if host_port is not None and port is not None and not host_network:
            args += ["-p", f"127.0.0.1:{host_port}:{port}"]
        for k, v in env.items():
            args += ["-e", f"{k}={v}"]
        if volume:
            args += ["-v", f"{volume_source}:{mount_path}"]
        args.append(image)
        if command:
            if command_mode == "argv":
                args += argv
            else:
                args += ["sh", "-c", command]

        try:
            container_id = _docker_check(args, timeout=300, action="Container launch")
            container_id = container_id.strip().splitlines()[-1].strip()
            time.sleep(0.6)
            insp = docker(["inspect", "--format", "{{.State.Status}}|{{.State.Running}}|{{.State.ExitCode}}", container_id], timeout=15)
            parts = (insp.stdout or "").strip().split("|") if insp.returncode == 0 else ["unknown", "false", "?"]
            state = parts[0] if parts else "unknown"
            running = len(parts) > 1 and parts[1] == "true"
            exit_code = parts[2] if len(parts) > 2 else "?"
            if not running:
                logs_proc = docker(["logs", "--tail", "25", container_id], timeout=10)
                logs = _clean_docker_error((logs_proc.stderr or "") + "\n" + (logs_proc.stdout or ""))
                docker(["rm", "-f", container_id], timeout=20)
                raise CloudError(f"Container exited immediately (exit code {exit_code}). {logs[:600]}", 400)
        except CloudError:
            raise

        now = db.utcnow()
        try:
            with db.tx() as conn:
                conn.execute(
                    """INSERT INTO instances (id, subsystem_id, name, node, kind, image, command, template, cpu, memory_mb, env_json,
                           secret_ids_json, volume_id, mount_path, host_port, container_port, container_id, pid, status, status_detail,
                           host_network, command_mode, created_at, updated_at)
                       VALUES (?, ?, ?, 'linux', 'container', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, 'running', NULL, ?, ?, ?, ?)""",
                    (iid, sid, name, image, command, template, cpu, memory_mb, json.dumps(stored_env), json.dumps(secret_ids),
                     volume["id"] if volume else None, mount_path, host_port, port, container_id,
                     1 if host_network else 0, command_mode, now, now),
                )
                svc_id = None
                if publish:
                    row = conn.execute("SELECT * FROM instances WHERE id = ?", (iid,)).fetchone()
                    svc_id, _ = _insert_service(conn, sid, row, name)
        except Exception:
            try:
                docker(["rm", "-f", container_id], timeout=20)
            except Exception:
                pass
            raise

    detail = f"{image}" + (" · host network" if host_network else (f" · :{host_port}→{port}" if host_port else ""))
    audit.log_event("instance.launch", f"{name} ({iid})", "ok", f"Linux container · {detail}", sid, actor)
    if svc_id:
        audit.log_event("service.register", f"{name} ({svc_id})", "ok", f"→ {name} on linux:{host_port}", sid, actor)
        start_background_test(svc_id)
    return get_instance(iid, refresh=False)


def _launch_windows(data: dict, sub: Any, name: str, cpu: float, memory_mb: int, env: dict[str, str],
                    publish: bool, port: int | None, actor: str, secret_ids: list[str] | None = None,
                    stored_env: dict[str, str] | None = None) -> dict:
    secret_ids = secret_ids or []
    if stored_env is None:
        stored_env = env
    sid = sub["id"]
    template = str(data.get("template") or "").strip().lower()
    command = str(data.get("command") or "").strip()
    if template not in ("echo", "custom"):
        template = "echo" if data.get("image") in ("powershell-http-echo", "echo") else "custom"
    if len(command) > 14000:
        raise CloudError("PowerShell command is too long (14,000 character limit)", 422)
    if template == "custom" and not command:
        raise CloudError("A PowerShell command is required for a custom Windows instance", 422)

    # Optional volume attachment (Windows directory or shared drive volume)
    volume = None
    volume_path = None
    if data.get("volume_id"):
        volume = db.q1("SELECT * FROM volumes WHERE id = ?", (str(data["volume_id"]),))
        if not volume:
            raise CloudError("Volume not found", 404)
        if volume["subsystem_id"] != sid:
            raise CloudError("Volume belongs to a different subsystem", 400)
        if volume["node"] == "linux":
            raise CloudError("Linux volumes cannot be attached to Windows processes", 400)
        if volume["driver"] == "drive":
            letter = normalize_drive_letter(str(volume["windows_path"] or "T")[:1])
            try:
                present = win.drive_available(letter)
            except Exception as exc:
                raise CloudError(f"Could not check Windows drive {letter}: {exc}", 503) from exc
            if not present:
                raise CloudError(f"Windows drive {letter}: is not mounted on the Windows host", 422)
            volume_path = str(volume["windows_path"] or "")
        else:
            volume_path = str(volume["mountpoint"] or "")
        try:
            exists = win.path_exists(volume_path) if volume_path else False
        except Exception as exc:
            raise CloudError(f"Could not check Windows volume path {volume_path}: {exc}", 503) from exc
        if not exists:
            raise CloudError(f"Windows volume path is not available: {volume_path}", 400)
        env = dict(env)
        env.setdefault("STRATOS_VOLUME_PATH", volume_path)

    with _state_lock:
        with db.tx() as conn:
            _compute_quota(conn, sid, cpu, memory_mb)
        if publish:
            existing_svc = db.q1("SELECT 1 AS x FROM services WHERE subsystem_id = ? AND slug = ?", (sid, name))
            if existing_svc:
                raise CloudError(f"A service named '{name}' already exists. Choose a different instance name or turn off service publishing.", 409)

        listen_port: int | None = None
        if port is not None:
            if not _win_port_ok(port):
                raise CloudError(f"Port {port} is already in use on the Windows host (or reserved in Stratos)", 409)
            listen_port = port
        elif template == "echo":
            listen_port = _allocate_win_port()
        elif publish:
            raise CloudError("A listen port is required to publish a custom PowerShell command as a service", 422)

        iid = _vid("i")
        try:
            pid = win.launch_process(iid, name, sid, template, command, listen_port, env, workdir=volume_path)
        except CloudError:
            raise
        except Exception as exc:
            raise CloudError(f"Could not start Windows process: {exc}", 500) from exc

        now = db.utcnow()
        image = "powershell-http-echo" if template == "echo" else "powershell"
        try:
            with db.tx() as conn:
                _compute_quota(conn, sid, cpu, memory_mb)
                conn.execute(
                    """INSERT INTO instances (id, subsystem_id, name, node, kind, image, command, template, cpu, memory_mb, env_json,
                           secret_ids_json, volume_id, mount_path, host_port, container_port, container_id, pid, status, status_detail, created_at, updated_at)
                       VALUES (?, ?, ?, 'windows', 'process', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL, ?, 'running', NULL, ?, ?)""",
                    (iid, sid, name, image, command, template, cpu, memory_mb, json.dumps(stored_env), json.dumps(secret_ids),
                     volume["id"] if volume else None, volume_path, listen_port, pid, now, now),
                )
                svc_id = None
                if publish:
                    row = conn.execute("SELECT * FROM instances WHERE id = ?", (iid,)).fetchone()
                    try:
                        svc_id, _ = _insert_service(conn, sid, row, name)
                    except CloudError:
                        raise
        except Exception:
            try:
                win.stop_process(pid)
                win.delete_instance_dir(iid)
            except Exception:
                pass
            raise

    detail = f"Windows {template}" + (f" · port {listen_port}" if listen_port else "") + f" · pid {pid}"
    audit.log_event("instance.launch", f"{name} ({iid})", "ok", detail, sid, actor)
    if svc_id:
        audit.log_event("service.register", f"{name} ({svc_id})", "ok", f"→ {name} on windows:{listen_port}", sid, actor)
        start_background_test(svc_id)
    return get_instance(iid, refresh=False)


def instance_action(iid: str, action: str, actor: str = "admin") -> dict:
    if action not in ("start", "stop", "restart"):
        raise CloudError("Unsupported action", 422)
    with _state_lock:
        row = _instance_row(iid)
        name = row["name"]
        sid = row["subsystem_id"]
        node = row["node"]
        svc = db.q1("SELECT id FROM services WHERE instance_id = ?", (iid,))
        svc_id = svc["id"] if svc else None
        now = db.utcnow()
        # Persist intent first so boot/crash recovery knows what this instance should be doing.
        with db.tx() as conn:
            conn.execute("UPDATE instances SET desired_state = ?, updated_at = ? WHERE id = ?",
                         ("stopped" if action == "stop" else "running", now, iid))
        try:
            if row["kind"] == "host":
                from . import colibri  # local import avoids a module cycle
                if action == "stop":
                    try:
                        colibri.engine_action("stop")
                    except colibri.ColibriError as exc:
                        raise CloudError(exc.message, exc.status) from exc
                    with db.tx() as conn:
                        conn.execute("UPDATE instances SET status = 'stopped', status_detail = NULL, updated_at = ? WHERE id = ?", (now, iid))
                        if svc_id:
                            conn.execute("UPDATE services SET checks_json = '{}' WHERE id = ?", (svc_id,))
                            conn.execute("UPDATE health_checks SET last_status = 'paused', last_detail = 'Instance stopped — monitoring paused', consecutive_failures = 0, last_checked_at = ?, updated_at = ? WHERE service_id = ?", (now, now, svc_id))
                else:
                    try:
                        colibri.engine_action("restart" if action == "restart" else "start")
                    except colibri.ColibriError as exc:
                        with db.tx() as conn:
                            conn.execute("UPDATE instances SET status = 'exited', status_detail = ?, updated_at = ? WHERE id = ?", (exc.message[:400], now, iid))
                        raise CloudError(exc.message, exc.status) from exc
                    with db.tx() as conn:
                        conn.execute("UPDATE instances SET status = 'running', status_detail = NULL, updated_at = ? WHERE id = ?", (now, iid))
                        if svc_id:
                            conn.execute("UPDATE health_checks SET last_status = 'pending', last_detail = 'Waiting for first probe', consecutive_failures = 0, last_checked_at = NULL, updated_at = ? WHERE service_id = ?", (now, svc_id))
            elif node == "linux":
                cid = row["container_id"]
                if not cid:
                    raise CloudError("Instance has no container", 400)
                if action == "stop":
                    proc = docker(["stop", "-t", "8", cid], timeout=30)
                    if proc.returncode != 0 and "no such container" not in (proc.stderr or "").lower():
                        raise CloudError(f"Could not stop container: {_clean_docker_error(proc.stderr or proc.stdout)}", 400)
                    with db.tx() as conn:
                        conn.execute("UPDATE instances SET status = 'stopped', status_detail = NULL, updated_at = ? WHERE id = ?", (now, iid))
                        if svc_id:
                            conn.execute("UPDATE services SET checks_json = '{}' WHERE id = ?", (svc_id,))
                            conn.execute("UPDATE health_checks SET last_status = 'paused', last_detail = 'Instance stopped — monitoring paused', consecutive_failures = 0, last_checked_at = ?, updated_at = ? WHERE service_id = ?", (now, now, svc_id))
                else:
                    if action in ("start", "restart") and row["volume_id"]:
                        vrow = db.q1("SELECT * FROM volumes WHERE id = ?", (row["volume_id"],))
                        if vrow and vrow["driver"] == "drive":
                            letter = normalize_drive_letter(str(vrow["windows_path"] or "T")[:1])
                            ensure_drive_mount(letter)
                    if action == "start":
                        proc = docker(["start", cid], timeout=35)
                        verb = "start"
                    else:
                        proc = docker(["restart", "-t", "8", cid], timeout=40)
                        verb = "restart"
                    if proc.returncode != 0:
                        raise CloudError(f"Could not {verb} container: {_clean_docker_error(proc.stderr or proc.stdout)}", 400)
                    time.sleep(0.5)
                    insp = docker(["inspect", "--format", "{{.State.Status}}|{{.State.Running}}|{{.State.ExitCode}}", cid], timeout=15)
                    parts = (insp.stdout or "").strip().split("|")
                    running = len(parts) > 1 and parts[1] == "true"
                    if not running:
                        detail = f"Exited with code {parts[2]}" if len(parts) > 2 else "Not running"
                        with db.tx() as conn:
                            conn.execute("UPDATE instances SET status = 'exited', status_detail = ?, updated_at = ? WHERE id = ?", (detail, now, iid))
                        raise CloudError(f"Container failed to stay running ({detail})", 400)
                    with db.tx() as conn:
                        conn.execute("UPDATE instances SET status = 'running', status_detail = NULL, updated_at = ? WHERE id = ?", (now, iid))
                        if svc_id:
                            conn.execute("UPDATE health_checks SET last_status = 'pending', last_detail = 'Waiting for first probe', consecutive_failures = 0, last_checked_at = NULL, updated_at = ? WHERE service_id = ?", (now, svc_id))
            else:
                if action in ("stop", "restart"):
                    if row["pid"]:
                        win.stop_process(int(row["pid"]))
                    with db.tx() as conn:
                        conn.execute("UPDATE instances SET status = 'stopped', pid = NULL, status_detail = NULL, updated_at = ? WHERE id = ?", (now, iid))
                        if svc_id:
                            conn.execute("UPDATE services SET checks_json = '{}' WHERE id = ?", (svc_id,))
                            conn.execute("UPDATE health_checks SET last_status = 'paused', last_detail = 'Instance stopped — monitoring paused', consecutive_failures = 0, last_checked_at = ?, updated_at = ? WHERE service_id = ?", (now, now, svc_id))
                if action in ("start", "restart"):
                    time.sleep(0.3)
                    try:
                        pid = win.start_script_process(iid)
                    except Exception as exc:
                        with db.tx() as conn:
                            conn.execute("UPDATE instances SET status = 'failed', pid = NULL, status_detail = ?, updated_at = ? WHERE id = ?", (str(exc)[:400], now, iid))
                        raise CloudError(f"Could not start Windows process: {exc}", 500) from exc
                    with db.tx() as conn:
                        conn.execute("UPDATE instances SET status = 'running', pid = ?, status_detail = NULL, updated_at = ? WHERE id = ?", (pid, now, iid))
                        if svc_id:
                            conn.execute("UPDATE health_checks SET last_status = 'pending', last_detail = 'Waiting for first probe', consecutive_failures = 0, last_checked_at = NULL, updated_at = ? WHERE service_id = ?", (now, svc_id))
        except CloudError as exc:
            audit.log_event(f"instance.{action}", f"{name} ({iid})", "error", exc.message, sid, actor)
            raise
    audit.log_event(f"instance.{action}", f"{name} ({iid})", "ok", f"{action} on {node}", sid, actor)
    if svc_id and action in ("start", "restart"):
        start_background_test(svc_id)
    return get_instance(iid, refresh=False)


def _delete_instance_unlocked(iid: str, actor: str, quiet: bool = False) -> dict:
    row = _instance_row(iid)
    name, sid, node = row["name"], row["subsystem_id"], row["node"]
    if node == "linux" and row["container_id"]:
        try:
            docker(["rm", "-f", row["container_id"]], timeout=30)
        except CloudError:
            pass
    elif node == "windows":
        if row["pid"]:
            try:
                win.stop_process(int(row["pid"]))
            except Exception:
                pass
        win.delete_instance_dir(iid)
    now = db.utcnow()
    with db.tx() as conn:
        conn.execute("DELETE FROM health_checks WHERE service_id IN (SELECT id FROM services WHERE instance_id = ?)", (iid,))
        conn.execute("DELETE FROM services WHERE instance_id = ?", (iid,))
        conn.execute("DELETE FROM instances WHERE id = ?", (iid,))
    if not quiet:
        audit.log_event("instance.delete", f"{name} ({iid})", "ok", f"Removed from {node}", sid, actor)
    return {"ok": True, "id": iid, "updated_at": now}


def delete_instance(iid: str, actor: str = "admin") -> dict:
    with _state_lock:
        try:
            return _delete_instance_unlocked(iid, actor)
        except CloudError as exc:
            audit.log_event("instance.delete", iid, "error", exc.message, None, actor)
            raise


def instance_logs(iid: str, tail: int = 300) -> dict:
    row = _instance_row(iid)
    tail = max(1, min(int(tail), 2000))
    if row["kind"] == "host":
        from . import colibri  # local import avoids a module cycle
        return {"id": iid, "logs": colibri.tail_logs(tail)[-120000:]}
    if row["node"] == "linux":
        cid = row["container_id"]
        if not cid:
            return {"id": iid, "logs": "(no container)"}
        proc = docker(["logs", "--tail", str(tail), cid], timeout=20)
        if proc.returncode != 0:
            msg = (proc.stderr or proc.stdout or "").strip()
            if "no such container" in msg.lower():
                return {"id": iid, "logs": "(container no longer exists)"}
            raise CloudError(f"Could not read logs: {_clean_docker_error(msg)}", 400)
        logs = "\n".join(part for part in [(proc.stdout or "").rstrip(), (proc.stderr or "").rstrip()] if part)
        return {"id": iid, "logs": (logs or "(no output yet)")[-120000:]}
    try:
        logs = win.instance_logs(iid, tail)
    except Exception as exc:
        raise CloudError(f"Could not read Windows logs: {exc}", 500) from exc
    return {"id": iid, "logs": logs[-120000:]}


# ---------------------------------------------------------------------------
# Service probes and gateway helpers
# ---------------------------------------------------------------------------

def _probe_linux(url: str) -> dict:
    start = time.perf_counter()
    try:
        proc = subprocess.run(
            ["curl", "-sS", "-o", "/dev/null", "-w", "%{http_code} %{time_total}", "--max-time", "5", url],
            capture_output=True, text=True, timeout=8, encoding="utf-8", errors="replace",
        )
    except FileNotFoundError:
        # Fall back to a tiny Python probe if curl is missing.
        import urllib.request, urllib.error
        try:
            with urllib.request.urlopen(url, timeout=5) as resp:
                code = resp.status
            return {"ok": True, "status_code": code, "latency_ms": round((time.perf_counter() - start) * 1000, 1), "detail": f"HTTP {code}"}
        except urllib.error.HTTPError as e:
            return {"ok": True, "status_code": e.code, "latency_ms": round((time.perf_counter() - start) * 1000, 1), "detail": f"HTTP {e.code}"}
        except Exception as e:
            return {"ok": False, "status_code": 0, "latency_ms": 0.0, "detail": str(e)[:200]}
    except subprocess.TimeoutExpired:
        return {"ok": False, "status_code": 0, "latency_ms": 5000.0, "detail": "Probe timed out"}
    latency = round((time.perf_counter() - start) * 1000, 1)
    if proc.returncode != 0:
        detail = (proc.stderr or "").strip() or "Connection failed"
        replacements = {
            "Connection refused": "Connection refused", "Could not connect": "Connection refused",
            "timed out": "Timed out after 5s", "Could not resolve host": "DNS lookup failed",
        }
        for k, v in replacements.items():
            if k.lower() in detail.lower():
                detail = v
                break
        return {"ok": False, "status_code": 0, "latency_ms": latency, "detail": detail[:200]}
    parts = (proc.stdout or "").strip().split()
    try:
        code = int(parts[0])
    except Exception:
        code = 0
    return {"ok": code > 0, "status_code": code, "latency_ms": latency, "detail": f"HTTP {code}"}


def _probe_windows(url: str) -> dict:
    script = f"""
$url = {win.ps_quote(url)}
$sw = [Diagnostics.Stopwatch]::StartNew()
try {{
  $req = [System.Net.HttpWebRequest]::Create($url)
  $req.Timeout = 5000; $req.ReadWriteTimeout = 5000; $req.Method = 'GET'; $req.AllowAutoRedirect = $false
  $req.Proxy = $null; $req.UserAgent = 'Stratos-Probe/1.0'; $req.KeepAlive = $false
  $resp = $null
  try {{ $resp = $req.GetResponse() }}
  catch [System.Net.WebException] {{
    if ($_.Exception.Response) {{ $resp = $_.Exception.Response }} else {{ throw }}
  }}
  $sw.Stop()
  $code = [int]$resp.StatusCode
  $resp.Close()
  @{{ ok = $true; status_code = $code; latency_ms = [math]::Round($sw.Elapsed.TotalMilliseconds, 1); detail = ('HTTP ' + $code) }} | ConvertTo-Json -Compress
}} catch {{
  $sw.Stop()
  $msg = $_.Exception.Message
  if ($_.Exception.InnerException -and $_.Exception.InnerException.Message) {{ $msg = $_.Exception.InnerException.Message }}
  @{{ ok = $false; status_code = 0; latency_ms = [math]::Round($sw.Elapsed.TotalMilliseconds, 1); detail = [string]$msg }} | ConvertTo-Json -Compress
}}
"""
    try:
        res = win.ps_json(script, timeout=15, strict=False)
        if isinstance(res, dict):
            return {
                "ok": bool(res.get("ok")), "status_code": int(res.get("status_code") or 0),
                "latency_ms": float(res.get("latency_ms") or 0), "detail": str(res.get("detail") or "")[:200],
            }
        return {"ok": False, "status_code": 0, "latency_ms": 0.0, "detail": "No response from probe"}
    except Exception as exc:
        return {"ok": False, "status_code": 0, "latency_ms": 0.0, "detail": str(exc)[:200]}


def probe_target_for(source: str, target_node: str, host_port: int) -> str:
    if source == "windows":
        return f"http://localhost:{host_port}/"
    if target_node == "windows":
        return f"http://{windows_host_ip()}:{host_port}/"
    return f"http://127.0.0.1:{host_port}/"


def _probe(source: str, row: Any) -> dict:
    url = probe_target_for(source, row["target_node"], int(row["host_port"]))
    res = _probe_windows(url) if source == "windows" else _probe_linux(url)
    res.update({"source": source, "target_url": url, "at": db.utcnow()})
    return res


def test_service(svc_id: str, sources: list[str] | str = "both") -> dict:
    if isinstance(sources, str):
        sources = ["linux", "windows"] if sources == "both" else [sources]
    sources = [s for s in sources if s in ("linux", "windows")]
    if not sources:
        raise CloudError("Specify 'linux', 'windows' or 'both'", 422)
    row = _service_row(svc_id)
    probes: dict[str, dict] = {}
    try:
        if len(sources) == 1:
            probes[sources[0]] = _probe(sources[0], row)
        else:
            # The Windows probe is slower (PowerShell startup), so run both concurrently.
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                futures = {pool.submit(_probe, s, row): s for s in sources}
                for fut in concurrent.futures.as_completed(futures):
                    s = futures[fut]
                    try:
                        probes[s] = fut.result()
                    except Exception as exc:
                        probes[s] = {"source": s, "ok": False, "status_code": 0, "latency_ms": 0.0, "detail": str(exc)[:200], "at": db.utcnow(), "target_url": ""}
    except Exception as exc:
        raise CloudError(f"Reachability test failed: {exc}", 500) from exc
    with _checks_lock:
        fresh = db.q1("SELECT checks_json FROM services WHERE id = ?", (svc_id,))
        if not fresh:
            raise CloudError("Service not found", 404)
        try:
            checks = json.loads(fresh["checks_json"] or "{}")
        except Exception:
            checks = {}
        checks.update(probes)
        with db.tx() as conn:
            conn.execute("UPDATE services SET checks_json = ? WHERE id = ?", (json.dumps(checks), svc_id))
    return get_service(svc_id)


def start_background_test(svc_id: str) -> None:
    def _run() -> None:
        try:
            test_service(svc_id, "both")
        except Exception:
            pass
    threading.Thread(target=_run, name=f"stratos-probe-{svc_id}", daemon=True).start()


def topology() -> dict:
    """Lightweight graph data for the dashboard/service fabric visual."""
    subs = list_subsystems()
    svcs = list_services()
    insts = list_instances(refresh=False)
    return {
        "subsystems": [{"id": s["id"], "name": s["name"], "color": s["color"], "cidr": s["cidr"]} for s in subs],
        "instances": [{"id": i["id"], "name": i["name"], "node": i["node"], "subsystem_id": i["subsystem_id"], "status": i["status"], "host_port": i["host_port"]} for i in insts],
        "services": [{"id": s["id"], "name": s["name"], "slug": s["slug"], "subsystem_id": s["subsystem_id"], "target_node": s["target_node"], "host_port": s["host_port"], "checks": s["checks"], "instance_status": s["instance_status"]} for s in svcs],
    }
