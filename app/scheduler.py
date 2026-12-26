"""Cron-style scheduled jobs, backups / restore, and database maintenance."""
from __future__ import annotations

import functools
import json
import os
import re
import secrets
import shutil
import sqlite3
import subprocess
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from . import alerts, audit, cloud, config, crypto, db, root_helper, secrets_store, windows_node as win

BACKUP_DIR = config.DATA_DIR / "backups"
WIN_BACKUP_ROOT = win.PROGRAM_DATA + r"\backups"
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,38}[a-z0-9]$")
_lock = threading.RLock()
_started = False
_running: set[str] = set()
_last_fired: dict[str, str] = {}

JOB_TYPES: dict[str, dict] = {
    "backup_volume": {"label": "Back up one volume", "desc": "Archive a Linux Docker volume (.tar.gz) or Windows directory (.zip)", "icon": "hard-drive"},
    "backup_all_volumes": {"label": "Back up all volumes", "desc": "Archive every Linux and Windows volume in every subsystem", "icon": "hard-drive"},
    "backup_database": {"label": "Back up Stratos database", "desc": "Consistent SQLite backup plus a copy of secrets.key", "icon": "layers"},
    "cleanup_events": {"label": "Clean up history", "desc": "Trim old audit events, job runs, incidents and alert deliveries", "icon": "trash-2"},
    "prune_docker": {"label": "Prune dangling Docker images", "desc": "Runs docker image prune -f on the Linux node", "icon": "box"},
    "restart_instance": {"label": "Restart an instance", "desc": "Stop and start a Linux container or Windows process", "icon": "rotate-cw"},
    "run_command": {"label": "Run a command", "desc": "Execute a shell or PowerShell command on Linux or Windows", "icon": "terminal"},
    "offsite_backup": {"label": "Offsite backup (restic / rclone)", "desc": "Push backups and chosen paths to S3/B2/R2/SFTP/WebDAV or any rclone remote", "icon": "cloud-cog"},
}


class SchedulerError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.message = message
        self.status = status


# ---------------------------------------------------------------------------
# Cron parser (5 fields: minute hour day-of-month month day-of-week)
# ---------------------------------------------------------------------------

def _parse_field(token: str, lo: int, hi: int, label: str) -> frozenset[int]:
    vals: set[int] = set()
    if not token:
        raise SchedulerError(f"Empty {label} field in schedule", 422)
    for part in token.split(","):
        part = part.strip()
        if not part:
            raise SchedulerError(f"Invalid {label} field in schedule", 422)
        step = 1
        base = part
        if "/" in part:
            base, step_s = part.split("/", 1)
            try:
                step = int(step_s)
            except ValueError as exc:
                raise SchedulerError(f"Invalid step in {label} field", 422) from exc
            if step < 1 or step > (hi - lo + 1):
                raise SchedulerError(f"Step in {label} field must be between 1 and {hi - lo + 1}", 422)
        if base == "*":
            start, end = lo, hi
        elif "-" in base:
            a, b = base.split("-", 1)
            try:
                start, end = int(a), int(b)
            except ValueError as exc:
                raise SchedulerError(f"Invalid range in {label} field", 422) from exc
        else:
            try:
                start = end = int(base)
            except ValueError as exc:
                raise SchedulerError(f"Invalid value '{base}' in {label} field", 422) from exc
            if step != 1:
                raise SchedulerError(f"Step requires '*' or a range in {label} field", 422)
        if start < lo or end > hi or start > end:
            raise SchedulerError(f"{label} field must be within {lo}-{hi}", 422)
        for v in range(start, end + 1, step):
            if label == "day-of-week" and v == 7:
                v = 0
            vals.add(v)
    if not vals:
        raise SchedulerError(f"Invalid {label} field in schedule", 422)
    return frozenset(vals)


@functools.lru_cache(maxsize=128)
def parse_cron(expr: str):
    parts = str(expr or "").split()
    if len(parts) != 5:
        raise SchedulerError("Schedule must be a 5-field cron expression: minute hour day-of-month month day-of-week", 422)
    minute = _parse_field(parts[0], 0, 59, "minute")
    hour = _parse_field(parts[1], 0, 23, "hour")
    dom = _parse_field(parts[2], 1, 31, "day-of-month")
    month = _parse_field(parts[3], 1, 12, "month")
    dow = _parse_field(parts[4], 0, 7, "day-of-week")
    return minute, hour, dom, month, dow, parts[2] == "*", parts[4] == "*"


def validate_cron(expr: str) -> str:
    clean = " ".join(str(expr or "").split())
    parse_cron(clean)
    return clean


def cron_matches(expr: str, dt: datetime) -> bool:
    minute, hour, dom, month, dow, dom_star, dow_star = parse_cron(expr)
    if dt.minute not in minute or dt.hour not in hour or dt.month not in month:
        return False
    py_dow = (dt.weekday() + 1) % 7  # cron: Sunday=0
    if dom_star and dow_star:
        return True
    if dom_star:
        return py_dow in dow
    if dow_star:
        return dt.day in dom
    return dt.day in dom or py_dow in dow


def next_run(expr: str, after: datetime | None = None) -> str | None:
    try:
        parse_cron(expr)
    except SchedulerError:
        return None
    cur = (after or datetime.now()).replace(second=0, microsecond=0) + timedelta(minutes=1)
    for _ in range(366 * 24 * 60 + 5):
        if cron_matches(expr, cur):
            return cur.astimezone().isoformat(timespec="seconds")
        cur += timedelta(minutes=1)
    return None


# ---------------------------------------------------------------------------
# Backups
# ---------------------------------------------------------------------------

def _backup_id() -> str:
    return "bkp-" + secrets.token_hex(4)


def _safe_name(name: str) -> str:
    return re.sub(r"[^a-z0-9._-]+", "-", str(name or "volume").lower()).strip("-") or "volume"


def _win_dir(volume_id: str) -> str:
    if not re.match(r"^vol-[a-f0-9]{8}$", volume_id or ""):
        raise SchedulerError("Invalid volume id", 400)
    return win.VOLUME_ROOT + "\\" + volume_id


def _backup_dict(row: Any) -> dict:
    path = row["path"]
    exists = False
    try:
        if row["node"] == "windows":
            exists = True
        else:
            exists = Path(path).is_file()
    except Exception:
        exists = False
    return {
        "id": row["id"], "volume_id": row["volume_id"], "volume_name": row["volume_name"],
        "subsystem_id": row["subsystem_id"], "node": row["node"], "path": path,
        "size_bytes": int(row["size_bytes"]), "created_at": row["created_at"], "job_run_id": row["job_run_id"],
        "note": row["note"], "downloadable": row["node"] == "linux", "exists": exists,
        "filename": os.path.basename(path.replace("\\", "/")),
    }


def list_backups(limit: int = 60) -> list[dict]:
    limit = max(1, min(int(limit), 200))
    return [_backup_dict(r) for r in db.q("SELECT * FROM backups ORDER BY created_at DESC LIMIT ?", (limit,))]


def _backup_row(backup_id: str):
    row = db.q1("SELECT * FROM backups WHERE id = ?", (backup_id,))
    if not row:
        raise SchedulerError("Backup not found", 404)
    return row


def create_backup_for_volume(vol: Any, job_run_id: str | None = None, note: str = "") -> dict:
    """Archive one volume. ``vol`` is a volumes row (with docker_name/mountpoint/node/name/id)."""
    if vol["driver"] == "drive":
        raise SchedulerError("Shared drive volumes are not archived by Stratos backups. Copy data directly from the drive instead.", 400)
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    bid = _backup_id()
    if vol["node"] == "linux":
        filename = f"{vol['id']}-{_safe_name(vol['name'])}-{stamp}.tar.gz"
        dest = BACKUP_DIR / filename
        if not vol["docker_name"]:
            raise SchedulerError("Volume has no Docker volume name", 400)
        try:
            proc = subprocess.run(
                ["docker", "run", "--rm", "-v", f"{vol['docker_name']}:/data:ro", "-v", f"{BACKUP_DIR}:/backup",
                 "alpine:3.20", "tar", "czf", f"/backup/{filename}", "-C", "/data", "."],
                capture_output=True, text=True, timeout=300, encoding="utf-8", errors="replace",
            )
        except subprocess.TimeoutExpired as exc:
            raise SchedulerError("Volume backup timed out after 300s", 504) from exc
        except FileNotFoundError as exc:
            raise SchedulerError("Docker is not available for backups", 503) from exc
        if proc.returncode != 0:
            clean = cloud._clean_docker_error(proc.stderr or proc.stdout)
            raise SchedulerError(f"Volume backup failed: {clean}", 500)
        size = dest.stat().st_size if dest.exists() else 0
        path = str(dest)
    else:
        filename = f"{vol['id']}-{_safe_name(vol['name'])}-{stamp}.zip"
        dest = WIN_BACKUP_ROOT + "\\" + filename
        src = vol["mountpoint"]
        script = f"""
Add-Type -AssemblyName System.IO.Compression.FileSystem
New-Item -ItemType Directory -Force -Path {win.ps_quote(WIN_BACKUP_ROOT)} | Out-Null
if (Test-Path -LiteralPath {win.ps_quote(dest)}) {{ Remove-Item -LiteralPath {win.ps_quote(dest)} -Force }}
[IO.Compression.ZipFile]::CreateFromDirectory({win.ps_quote(src)}, {win.ps_quote(dest)}, [IO.Compression.CompressionLevel]::Optimal, $false)
$f = Get-Item -LiteralPath {win.ps_quote(dest)}
@{{ size = [int64]$f.Length }} | ConvertTo-Json -Compress
"""
        try:
            data = win.ps_json(script, timeout=300)
        except Exception as exc:
            raise SchedulerError(f"Windows volume backup failed: {exc}", 500) from exc
        size = int((data or {}).get("size") or 0)
        path = dest
    now = db.utcnow()
    with db.tx() as conn:
        conn.execute(
            "INSERT INTO backups (id, volume_id, volume_name, subsystem_id, node, path, size_bytes, created_at, job_run_id, note) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (bid, vol["id"], vol["name"], vol["subsystem_id"], vol["node"], path, size, now, job_run_id, note[:200]),
        )
    audit.log_event("backup.create", f"{vol['name']} ({bid})", "ok", f"{vol['node']} · {size} bytes · {path}", vol["subsystem_id"], "stratos-scheduler" if job_run_id else "admin")
    return _backup_dict(_backup_row(bid))


def backup_volume_now(volume_id: str, actor: str = "admin") -> dict:
    vol = db.q1("SELECT * FROM volumes WHERE id = ?", (volume_id,))
    if not vol:
        raise SchedulerError("Volume not found", 404)
    try:
        b = create_backup_for_volume(vol, None, "manual")
    except SchedulerError as exc:
        audit.log_event("backup.create", f"{vol['name']} ({volume_id})", "error", exc.message, vol["subsystem_id"], actor)
        raise
    audit.log_event("backup.create", f"{vol['name']} ({b['id']})", "ok", f"Manual backup · {b['size_bytes']} bytes", vol["subsystem_id"], actor)
    return b


def restore_backup(backup_id: str, actor: str = "admin") -> dict:
    row = _backup_row(backup_id)
    vol = db.q1("SELECT * FROM volumes WHERE id = ?", (row["volume_id"],)) if row["volume_id"] else None
    if not vol:
        raise SchedulerError("The volume this backup belongs to no longer exists", 404)
    if vol["node"] != row["node"]:
        raise SchedulerError("Backup and volume node types do not match", 400)
    attached = db.q("SELECT id, name, status FROM instances WHERE volume_id = ?", (vol["id"],))
    running = [i for i in attached if i["status"] == "running"]
    if running:
        raise SchedulerError(f"Volume is attached to running instance '{running[0]['name']}'. Stop or delete it before restoring.", 409)
    now = db.utcnow()
    if row["node"] == "linux":
        src = Path(row["path"])
        if not src.is_file():
            raise SchedulerError("Backup archive is missing on disk", 404)
        if src.parent.resolve() != BACKUP_DIR.resolve():
            raise SchedulerError("Backup archive is outside the backup directory", 400)
        filename = src.name
        if not re.match(r"^[A-Za-z0-9._-]+$", filename):
            raise SchedulerError("Backup filename contains unexpected characters", 400)
        try:
            proc = subprocess.run(
                ["docker", "run", "--rm", "-v", f"{vol['docker_name']}:/target", "-v", f"{BACKUP_DIR}:/backup:ro",
                 "alpine:3.20", "sh", "-c",
                 f"rm -rf /target/* /target/.[!.]* /target/..?* 2>/dev/null; tar xzf /backup/{filename} -C /target"],
                capture_output=True, text=True, timeout=300, encoding="utf-8", errors="replace",
            )
        except subprocess.TimeoutExpired as exc:
            raise SchedulerError("Restore timed out after 300s", 504) from exc
        if proc.returncode != 0:
            raise SchedulerError(f"Restore failed: {cloud._clean_docker_error(proc.stderr or proc.stdout)}", 500)
    else:
        zip_path = row["path"]
        dst = vol["mountpoint"]
        script = f"""
Add-Type -AssemblyName System.IO.Compression.FileSystem
if (-not (Test-Path -LiteralPath {win.ps_quote(zip_path)})) {{ throw 'Backup archive is missing on Windows' }}
if (Test-Path -LiteralPath {win.ps_quote(dst)}) {{ Get-ChildItem -LiteralPath {win.ps_quote(dst)} -Force | Remove-Item -Recurse -Force -ErrorAction SilentlyContinue }} else {{ New-Item -ItemType Directory -Force -Path {win.ps_quote(dst)} | Out-Null }}
[IO.Compression.ZipFile]::ExtractToDirectory({win.ps_quote(zip_path)}, {win.ps_quote(dst)})
@{{ ok = $true }} | ConvertTo-Json -Compress
"""
        try:
            win.ps_json(script, timeout=300)
        except Exception as exc:
            raise SchedulerError(f"Windows restore failed: {exc}", 500) from exc
    with db.tx() as conn:
        conn.execute("UPDATE backups SET note = ? WHERE id = ?", ((row["note"] + f" · restored {now[:19]} by {actor}")[-190:], backup_id))
    audit.log_event("backup.restore", f"{row['volume_name']} ({backup_id})", "ok", f"Restored into volume {vol['id']}", vol["subsystem_id"], actor)
    if vol["subsystem_id"]:
        alerts.dispatch("backup.restore", f"Stratos restored backup of {row['volume_name']}",
                        f"Backup {backup_id} was restored into volume {vol['name']} ({vol['id']}).")
    return {"ok": True, "id": backup_id, "volume_id": vol["id"], "volume_name": vol["name"], "restored_at": now}


def delete_backup(backup_id: str, actor: str = "admin") -> dict:
    row = _backup_row(backup_id)
    path = row["path"]
    try:
        if row["node"] == "linux":
            p = Path(path)
            if p.parent.resolve() == BACKUP_DIR.resolve() and p.is_file():
                p.unlink()
        else:
            if path.startswith(WIN_BACKUP_ROOT + "\\"):
                win.run_ps(f"Remove-Item -LiteralPath {win.ps_quote(path)} -Force -ErrorAction SilentlyContinue; Write-Output 'ok'", timeout=20)
    except Exception:
        pass
    with db.tx() as conn:
        conn.execute("DELETE FROM backups WHERE id = ?", (backup_id,))
    audit.log_event("backup.delete", f"{row['volume_name']} ({backup_id})", "ok", "Backup archive and record removed", row["subsystem_id"], actor)
    return {"ok": True, "id": backup_id}


def backup_file_for_download(backup_id: str) -> tuple[Path, str]:
    row = _backup_row(backup_id)
    if row["node"] != "linux":
        raise SchedulerError("Windows backups are stored on the Windows host and cannot be downloaded from Linux", 400)
    p = Path(row["path"])
    if p.parent.resolve() != BACKUP_DIR.resolve() or not p.is_file():
        raise SchedulerError("Backup archive not found on disk", 404)
    return p, p.name


# ---------------------------------------------------------------------------
# Job execution
# ---------------------------------------------------------------------------

def _tail(text: str, n: int = 6000) -> str:
    s = str(text or "").strip()
    return s if len(s) <= n else "…" + s[-n:]


def _job_config(job_type: str, cfg: Any, existing: dict | None = None) -> dict:
    if cfg is None:
        cfg = {}
    if not isinstance(cfg, dict):
        raise SchedulerError("config must be an object", 422)
    out: dict[str, Any] = {}
    if job_type == "backup_volume":
        vid = str(cfg.get("volume_id") or (existing or {}).get("volume_id") or "")
        vol = db.q1("SELECT id, name FROM volumes WHERE id = ?", (vid,))
        if not vol:
            raise SchedulerError("Choose an existing volume to back up", 422)
        out = {"volume_id": vid}
    elif job_type in ("backup_all_volumes", "backup_database"):
        out = {}
    elif job_type == "cleanup_events":
        try:
            keep = int(cfg.get("keep_events", 4000))
            runs = int(cfg.get("keep_runs", 500))
        except (TypeError, ValueError) as exc:
            raise SchedulerError("keep values must be integers", 422) from exc
        if not (100 <= keep <= 100000) or not (50 <= runs <= 50000):
            raise SchedulerError("keep_events must be 100–100000 and keep_runs 50–50000", 422)
        out = {"keep_events": keep, "keep_runs": runs}
    elif job_type == "prune_docker":
        out = {}
    elif job_type == "restart_instance":
        iid = str(cfg.get("instance_id") or (existing or {}).get("instance_id") or "")
        inst = db.q1("SELECT id, name FROM instances WHERE id = ?", (iid,))
        if not inst:
            raise SchedulerError("Choose an existing instance to restart", 422)
        out = {"instance_id": iid}
    elif job_type == "offsite_backup":
        tool = str(cfg.get("tool") or (existing or {}).get("tool") or "restic").lower()
        if tool not in ("restic", "rclone"):
            raise SchedulerError("Offsite tool must be restic or rclone", 422)
        target = str(cfg.get("target") or (existing or {}).get("target") or "").strip()
        if not target or len(target) > 500 or any(ord(c) < 32 for c in target):
            raise SchedulerError("Repository / destination is required (for example s3:https://…/bucket or remote:bucket/path)", 422)
        raw_env = cfg.get("env_secret_ids", (existing or {}).get("env_secret_ids", []))
        if raw_env is None:
            raw_env = []
        if isinstance(raw_env, str):
            raw_env = [x.strip() for x in raw_env.split(",") if x.strip()]
        if not isinstance(raw_env, list):
            raise SchedulerError("env_secret_ids must be a list", 422)
        env_ids: list[str] = []
        for sid in raw_env:
            row = db.q1("SELECT id, name FROM secrets WHERE id = ?", (str(sid),))
            if not row:
                raise SchedulerError(f"Environment secret '{sid}' no longer exists", 422)
            if not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", row["name"]):
                raise SchedulerError(f"Secret name '{row['name']}' is not a valid environment variable name", 422)
            env_ids.append(row["id"])
        pwd_id = str(cfg.get("password_secret_id") or (existing or {}).get("password_secret_id") or "").strip() or None
        if tool == "restic":
            if not pwd_id:
                raise SchedulerError("restic requires a password secret stored in Secrets", 422)
            if not db.q1("SELECT 1 AS x FROM secrets WHERE id = ?", (pwd_id,)):
                raise SchedulerError("The selected restic password secret no longer exists", 422)
        else:
            pwd_id = None
        raw_paths = cfg.get("paths", (existing or {}).get("paths", []))
        if isinstance(raw_paths, str):
            raw_paths = [x.strip() for x in raw_paths.splitlines() if x.strip()]
        if raw_paths is None:
            raw_paths = []
        if not isinstance(raw_paths, list) or len(raw_paths) > 20:
            raise SchedulerError("paths must be a list of at most 20 absolute paths", 422)
        paths: list[str] = []
        for pth in raw_paths:
            pt = str(pth).strip()
            if not pt:
                continue
            if not pt.startswith("/") or ".." in pt.split("/") or len(pt) > 240 or any(ord(c) < 32 for c in pt):
                raise SchedulerError(f"Offsite path '{pt}' must be absolute without '..'", 422)
            paths.append(pt)
        try:
            keep = int(cfg.get("keep_last", (existing or {}).get("keep_last", 14)) or 0)
        except (TypeError, ValueError) as exc:
            raise SchedulerError("keep_last must be an integer", 422) from exc
        if not (0 <= keep <= 365):
            raise SchedulerError("keep_last must be between 0 (no forget) and 365", 422)
        out = {"tool": tool, "target": target, "password_secret_id": pwd_id, "env_secret_ids": env_ids, "paths": paths, "keep_last": keep}
    elif job_type == "run_command":
        node = str(cfg.get("node") or (existing or {}).get("node") or "linux").lower()
        if node not in ("linux", "windows"):
            raise SchedulerError("node must be linux or windows", 422)
        command = str(cfg.get("command") or (existing or {}).get("command") or "").strip()
        if not command:
            raise SchedulerError("Command is required", 422)
        limit = 4000 if node == "linux" else 12000
        if len(command) > limit:
            raise SchedulerError(f"Command is too long (max {limit} characters)", 422)
        out = {"node": node, "command": command}
        if node == "linux":
            out["root"] = bool(cfg.get("root", (existing or {}).get("root", False)))
            cwd = str(cfg.get("cwd") or (existing or {}).get("cwd") or "")
            if cwd and (not cwd.startswith("/") or not os.path.isdir(cwd)):
                raise SchedulerError("Working directory must be an existing absolute Linux path", 422)
            out["cwd"] = cwd
        else:
            out["root"] = False
            out["cwd"] = str(cfg.get("cwd") or (existing or {}).get("cwd") or "")
    else:
        raise SchedulerError("Unknown job type", 422)
    return out


def _execute_job(job: Any, run_id: str) -> str:
    jtype = job["job_type"]
    cfg = json.loads(job["config_json"] or "{}")
    if jtype == "backup_volume":
        vol = db.q1("SELECT * FROM volumes WHERE id = ?", (cfg["volume_id"],))
        if not vol:
            raise SchedulerError("Volume no longer exists", 404)
        b = create_backup_for_volume(vol, run_id, f"scheduled job {job['name']}")
        return f"Backup {b['id']} created for volume '{vol['name']}' ({b['size_bytes']} bytes)\n{b['path']}"
    if jtype == "backup_all_volumes":
        vols = db.q("SELECT * FROM volumes ORDER BY created_at")
        if not vols:
            return "No volumes exist — nothing to back up."
        lines, errors = [], []
        for v in vols:
            if v["driver"] == "drive":
                lines.append(f"SKIP {v['name']} ({v['id']}): shared drive volume (not archived by Stratos)")
                continue
            try:
                b = create_backup_for_volume(v, run_id, f"scheduled job {job['name']}")
                lines.append(f"OK   {v['name']} ({v['id']}) -> {b['id']} · {b['size_bytes']} bytes")
            except Exception as exc:
                errors.append(f"FAIL {v['name']} ({v['id']}): {exc}")
        summary = "\n".join(lines + errors)
        if errors:
            raise SchedulerError(f"{len(errors)} of {len(vols)} backup(s) failed.\n{summary}", 500)
        return f"{len(vols)} volume(s) backed up.\n{summary}"
    if jtype == "backup_database":
        BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        dest = BACKUP_DIR / f"stratos-db-{stamp}.sqlite"
        src = db.get_conn()
        dst = sqlite3.connect(str(dest))
        try:
            src.backup(dst)
        finally:
            dst.close()
        key_src = config.DATA_DIR / "secrets.key"
        key_dst = BACKUP_DIR / f"stratos-db-{stamp}.sqlite.key"
        if key_src.exists():
            shutil.copy2(key_src, key_dst)
            try:
                os.chmod(key_dst, 0o600)
            except OSError:
                pass
        return f"Database backed up ({dest.stat().st_size} bytes):\n{dest}\nKey copy: {key_dst if key_src.exists() else '(no secrets.key yet)'}"
    if jtype == "cleanup_events":
        keep = int(cfg.get("keep_events", 4000))
        runs_keep = int(cfg.get("keep_runs", 500))
        with db.tx() as conn:
            c1 = conn.execute("DELETE FROM events WHERE id NOT IN (SELECT id FROM events ORDER BY id DESC LIMIT ?)", (keep,))
            c2 = conn.execute("DELETE FROM job_runs WHERE id NOT IN (SELECT id FROM job_runs ORDER BY started_at DESC LIMIT ?)", (runs_keep,))
            c3 = conn.execute("DELETE FROM incidents WHERE id NOT IN (SELECT id FROM incidents ORDER BY id DESC LIMIT 1000)")
            c4 = conn.execute("DELETE FROM alert_deliveries WHERE id NOT IN (SELECT id FROM alert_deliveries ORDER BY id DESC LIMIT 1000)")
            c5 = conn.execute("DELETE FROM deployments WHERE status IN ('succeeded','failed') AND id NOT IN (SELECT id FROM deployments ORDER BY created_at DESC LIMIT 100)")
        return f"Removed {c1.rowcount} event(s), {c2.rowcount} job run(s), {c3.rowcount} incident(s), {c4.rowcount} alert deliver(ies), {c5.rowcount} old deployment(s)."
    if jtype == "prune_docker":
        try:
            proc = subprocess.run(["docker", "image", "prune", "-f"], capture_output=True, text=True, timeout=120, encoding="utf-8", errors="replace")
        except FileNotFoundError as exc:
            raise SchedulerError("Docker is not available", 503) from exc
        if proc.returncode != 0:
            raise SchedulerError(f"docker image prune failed: {cloud._clean_docker_error(proc.stderr or proc.stdout)}", 500)
        return _tail(proc.stdout or "Nothing to prune.")
    if jtype == "restart_instance":
        inst = db.q1("SELECT name FROM instances WHERE id = ?", (cfg.get("instance_id", ""),))
        if not inst:
            raise SchedulerError("Instance no longer exists", 404)
        cloud.instance_action(cfg["instance_id"], "restart", "stratos-scheduler")
        return f"Instance '{inst['name']}' ({cfg['instance_id']}) restarted."
    if jtype == "offsite_backup":
        return _run_offsite(cfg)
    if jtype == "run_command":
        node = cfg["node"]
        command = cfg["command"]
        if node == "linux":
            if cfg.get("root"):
                proc = root_helper.run_root_script(command, timeout=120)
                output = ((proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")).strip()
                if proc.returncode != 0:
                    raise SchedulerError(f"Command exited with code {proc.returncode}:\n{_tail(output, 2500)}", 500)
                return _tail(output or "(no output)")
            try:
                proc = subprocess.run(["/bin/bash", "-lc", command], cwd=cfg.get("cwd") or None, capture_output=True, text=True, timeout=120, encoding="utf-8", errors="replace")
            except subprocess.TimeoutExpired as exc:
                raise SchedulerError("Command timed out after 120s", 504) from exc
            output = "\n".join(x for x in [(proc.stdout or "").strip(), (proc.stderr or "").strip()] if x)
            if proc.returncode != 0:
                raise SchedulerError(f"Command exited with code {proc.returncode}:\n{_tail(output, 2500)}", 500)
            return _tail(output or "(no output)")
        home = win.user_home()
        cwd = cfg.get("cwd") or home
        res = win.exec_command(command, cwd, timeout=120)
        output = str(res.get("output") or "").strip()
        code = int(res.get("exit_code") or 0)
        if code != 0:
            raise SchedulerError(f"PowerShell command exited with code {code}:\n{_tail(output, 2500)}", 500)
        return _tail(output or "(no output)")
    raise SchedulerError("Unknown job type", 422)


def _find_binary(name: str) -> str | None:
    found = shutil.which(name)
    if found:
        return found
    for cand in (Path.home() / ".local/bin" / name, Path.home() / "bin" / name, config.BASE_DIR / "bin" / name, Path("/usr/local/bin") / name):
        if cand.is_file() and os.access(cand, os.X_OK):
            return str(cand)
    return None


def _offsite_env(cfg: dict) -> dict[str, str]:
    env = dict(os.environ)
    for sid in cfg.get("env_secret_ids") or []:
        row = db.q1("SELECT name, value_enc FROM secrets WHERE id = ?", (str(sid),))
        if not row:
            raise SchedulerError(f"Secret {sid} no longer exists", 400)
        if not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", row["name"]):
            raise SchedulerError(f"Secret name '{row['name']}' is not a valid environment variable", 400)
        try:
            env[row["name"]] = crypto.decrypt_text(row["value_enc"])
        except crypto.CryptoError as exc:
            raise SchedulerError(str(exc), 500) from exc
    return env


def _run_offsite(cfg: dict) -> str:
    tool = cfg["tool"]
    target = cfg["target"]
    env = _offsite_env(cfg)
    paths = cfg.get("paths") or [str(BACKUP_DIR)]
    for pth in paths:
        if not os.path.exists(pth):
            raise SchedulerError(f"Offsite source path does not exist: {pth}", 400)
    timeout = 600
    if tool == "restic":
        binary = _find_binary("restic")
        if not binary:
            raise SchedulerError("restic is not installed or not on PATH (put it in ~/.local/bin or /usr/local/bin)", 500)
        pwd_row = db.q1("SELECT value_enc FROM secrets WHERE id = ?", (cfg["password_secret_id"],))
        if not pwd_row:
            raise SchedulerError("The restic password secret no longer exists", 400)
        try:
            env["RESTIC_PASSWORD"] = crypto.decrypt_text(pwd_row["value_enc"])
        except crypto.CryptoError as exc:
            raise SchedulerError(str(exc), 500) from exc
        env["RESTIC_REPOSITORY"] = target
        prefix = ""
        probe = subprocess.run([binary, "cat", "config"], capture_output=True, text=True, timeout=60, env=env, encoding="utf-8", errors="replace")
        if probe.returncode != 0:
            try:
                initp = subprocess.run([binary, "init"], capture_output=True, text=True, timeout=180, env=env, encoding="utf-8", errors="replace")
            except subprocess.TimeoutExpired as exc:
                raise SchedulerError("restic init timed out after 180s", 504) from exc
            init_out = "\n".join(x for x in [(initp.stdout or "").strip(), (initp.stderr or "").strip()] if x)
            if initp.returncode != 0:
                raise SchedulerError(f"restic repository is not initialised and init failed (exit {initp.returncode}):\n{_tail(init_out, 1800)}", 500)
            prefix = f"[restic] initialised repository at {target}\n{init_out}\n"
        try:
            proc = subprocess.run([binary, "backup", *paths, "--tag", "stratos"], capture_output=True, text=True, timeout=timeout, env=env, encoding="utf-8", errors="replace")
        except subprocess.TimeoutExpired as exc:
            raise SchedulerError(f"restic timed out after {timeout}s", 504) from exc
        output = "\n".join(x for x in [(proc.stdout or "").strip(), (proc.stderr or "").strip()] if x)
        if proc.returncode != 0:
            raise SchedulerError(f"restic backup failed (exit {proc.returncode}):\n{_tail(output, 2500)}", 500)
        summary = prefix + f"[restic] backup -> {target}\n{output}"
        keep = int(cfg.get("keep_last") or 0)
        if keep > 0:
            try:
                fp = subprocess.run([binary, "forget", "--keep-last", str(keep), "--prune"], capture_output=True, text=True, timeout=timeout, env=env, encoding="utf-8", errors="replace")
            except subprocess.TimeoutExpired as exc:
                raise SchedulerError(f"restic forget timed out after {timeout}s", 504) from exc
            fout = "\n".join(x for x in [(fp.stdout or "").strip(), (fp.stderr or "").strip()] if x)
            if fp.returncode != 0:
                raise SchedulerError(f"restic backup succeeded but forget --prune failed (exit {fp.returncode}):\n{_tail(fout, 1500)}", 500)
            summary += f"\n[restic] forget --keep-last {keep} --prune\n{fout}"
        return summary
    binary = _find_binary("rclone")
    if not binary:
        raise SchedulerError("rclone is not installed or not on PATH (put it in ~/.local/bin or /usr/local/bin)", 500)
    lines = []
    for pth in paths:
        dest = f"{target.rstrip('/')}/{os.path.basename(pth.rstrip('/')) or 'root'}"
        try:
            proc = subprocess.run([binary, "copy", pth, dest], capture_output=True, text=True, timeout=timeout, env=env, encoding="utf-8", errors="replace")
        except subprocess.TimeoutExpired as exc:
            raise SchedulerError(f"rclone timed out after {timeout}s", 504) from exc
        if proc.returncode != 0:
            out = ((proc.stderr or "") + "\n" + (proc.stdout or "")).strip()
            raise SchedulerError(f"rclone copy {pth} -> {dest} failed (exit {proc.returncode}):\n{_tail(out, 2500)}", 500)
        lines.append(f"[rclone] {pth} -> {dest}")
    return "\n".join(lines)


def run_job(job_id: str, trigger: str = "manual") -> dict:
    row = db.q1("SELECT * FROM scheduled_jobs WHERE id = ?", (job_id,))
    if not row:
        raise SchedulerError("Scheduled job not found", 404)
    run_id = "run-" + secrets.token_hex(4)
    started_at = db.utcnow()
    t0 = time.time()
    with db.tx() as conn:
        conn.execute(
            "INSERT INTO job_runs (id, job_id, job_name, job_type, trigger, started_at, status, output) VALUES (?, ?, ?, ?, ?, ?, 'running', '')",
            (run_id, row["id"], row["name"], row["job_type"], trigger, started_at),
        )
    status = "ok"
    output = ""
    try:
        output = _tail(_execute_job(row, run_id), 6000)
    except Exception as exc:
        status = "failed"
        output = _tail(exc.message if isinstance(exc, SchedulerError) else f"{exc.__class__.__name__}: {exc}", 6000)
    finished_at = db.utcnow()
    dur = int((time.time() - t0) * 1000)
    with db.tx() as conn:
        conn.execute("UPDATE job_runs SET finished_at = ?, duration_ms = ?, status = ?, output = ? WHERE id = ?", (finished_at, dur, status, output, run_id))
        conn.execute("UPDATE scheduled_jobs SET last_run_at = ?, last_status = ?, last_output = ?, updated_at = ? WHERE id = ?", (finished_at, status, output[:1500], finished_at, job_id))
    audit.log_event("job.run", f"{row['name']} ({job_id})", "ok" if status == "ok" else "error",
                    f"{trigger} · {dur} ms · {output[:300]}", None, "stratos-scheduler" if trigger == "schedule" else "admin")
    if status == "failed":
        alerts.dispatch("job.failed", f"Stratos scheduled job failed: {row['name']}", f"Job type: {row['job_type']}\nTrigger: {trigger}\n\n{output[:1500]}")
    else:
        alerts.dispatch("job.succeeded", f"Stratos job finished: {row['name']}", f"Job type: {row['job_type']}\nTrigger: {trigger} · {dur} ms\n\n{output[:800]}")
    run = db.q1("SELECT * FROM job_runs WHERE id = ?", (run_id,))
    return _run_dict(run)


def _run_dict(row: Any) -> dict:
    return {
        "id": row["id"], "job_id": row["job_id"], "job_name": row["job_name"], "job_type": row["job_type"],
        "trigger": row["trigger"], "started_at": row["started_at"], "finished_at": row["finished_at"],
        "duration_ms": row["duration_ms"], "status": row["status"], "output": row["output"],
    }


def list_runs(limit: int = 80, job_id: str | None = None) -> list[dict]:
    limit = max(1, min(int(limit), 300))
    if job_id:
        rows = db.q("SELECT * FROM job_runs WHERE job_id = ? ORDER BY started_at DESC LIMIT ?", (job_id, limit))
    else:
        rows = db.q("SELECT * FROM job_runs ORDER BY started_at DESC LIMIT ?", (limit,))
    return [_run_dict(r) for r in rows]


# ---------------------------------------------------------------------------
# Job CRUD
# ---------------------------------------------------------------------------

def _job_id() -> str:
    return "job-" + secrets.token_hex(4)


def _job_row(job_id: str):
    row = db.q1("SELECT * FROM scheduled_jobs WHERE id = ?", (job_id,))
    if not row:
        raise SchedulerError("Scheduled job not found", 404)
    return row


def _job_dict(row: Any) -> dict:
    try:
        cfg = json.loads(row["config_json"] or "{}")
    except Exception:
        cfg = {}
    meta = JOB_TYPES.get(row["job_type"], {})
    return {
        "id": row["id"], "name": row["name"], "job_type": row["job_type"],
        "type_label": meta.get("label", row["job_type"]), "type_desc": meta.get("desc", ""), "icon": meta.get("icon", "clock"),
        "schedule": row["schedule"], "enabled": bool(row["enabled"]), "config": cfg,
        "last_run_at": row["last_run_at"], "last_status": row["last_status"], "last_output": row["last_output"],
        "created_at": row["created_at"], "updated_at": row["updated_at"],
        "next_run_at": (next_run(row["schedule"]) if row["enabled"] else None),
    }


def list_jobs() -> list[dict]:
    return [_job_dict(r) for r in db.q("SELECT * FROM scheduled_jobs ORDER BY created_at DESC")]


def get_job(job_id: str) -> dict:
    return _job_dict(_job_row(job_id))


def create_job(data: dict, actor: str = "admin") -> dict:
    name = str(data.get("name") or "").strip().lower()
    if not NAME_RE.match(name):
        raise SchedulerError("Job name must be 2–40 lowercase letters, numbers or hyphens", 422)
    jtype = str(data.get("job_type") or "").strip()
    if jtype not in JOB_TYPES:
        raise SchedulerError("Unknown job type", 422)
    schedule = validate_cron(data.get("schedule"))
    cfg = _job_config(jtype, data.get("config"))
    enabled = 1 if data.get("enabled", True) else 0
    jid = _job_id()
    now = db.utcnow()
    try:
        with _lock:
            if db.q1("SELECT 1 AS x FROM scheduled_jobs WHERE name = ?", (name,)):
                raise SchedulerError(f"A job named '{name}' already exists", 409)
            with db.tx() as conn:
                conn.execute(
                    "INSERT INTO scheduled_jobs (id, name, job_type, schedule, enabled, config_json, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (jid, name, jtype, schedule, enabled, json.dumps(cfg), now, now),
                )
    except SchedulerError as exc:
        audit.log_event("job.create", name, "error", exc.message, None, actor)
        raise
    audit.log_event("job.create", f"{name} ({jid})", "ok", f"{JOB_TYPES[jtype]['label']} · cron '{schedule}' · {'enabled' if enabled else 'disabled'}", None, actor)
    return get_job(jid)


def update_job(job_id: str, data: dict, actor: str = "admin") -> dict:
    with _lock:
        row = _job_row(job_id)
        name = str(data.get("name") or row["name"]).strip().lower()
        if not NAME_RE.match(name):
            raise SchedulerError("Job name must be 2–40 lowercase letters, numbers or hyphens", 422)
        if name != row["name"] and db.q1("SELECT 1 AS x FROM scheduled_jobs WHERE name = ? AND id != ?", (name, job_id)):
            raise SchedulerError(f"A job named '{name}' already exists", 409)
        jtype = row["job_type"]
        if data.get("job_type") and data["job_type"] != jtype:
            raise SchedulerError("Job type cannot be changed; create a new job instead", 422)
        schedule = validate_cron(data["schedule"]) if "schedule" in data and data["schedule"] is not None else row["schedule"]
        existing_cfg = json.loads(row["config_json"] or "{}")
        cfg = _job_config(jtype, {**existing_cfg, **(data.get("config") or {})}) if "config" in data and data["config"] is not None else existing_cfg
        enabled = int(bool(data["enabled"])) if "enabled" in data else int(row["enabled"])
        now = db.utcnow()
        with db.tx() as conn:
            conn.execute("UPDATE scheduled_jobs SET name = ?, schedule = ?, enabled = ?, config_json = ?, updated_at = ? WHERE id = ?",
                         (name, schedule, enabled, json.dumps(cfg), now, job_id))
    audit.log_event("job.update", f"{name} ({job_id})", "ok", f"cron '{schedule}' · {'enabled' if enabled else 'disabled'}", None, actor)
    return get_job(job_id)


def delete_job(job_id: str, actor: str = "admin") -> dict:
    with _lock:
        row = _job_row(job_id)
        with db.tx() as conn:
            conn.execute("DELETE FROM scheduled_jobs WHERE id = ?", (job_id,))
    audit.log_event("job.delete", f"{row['name']} ({job_id})", "ok", "Scheduled job removed", None, actor)
    return {"ok": True, "id": job_id}


# ---------------------------------------------------------------------------
# Scheduler worker
# ---------------------------------------------------------------------------

def _fire(job_id: str, key: str) -> None:
    try:
        run_job(job_id, "schedule")
    except Exception:
        pass
    finally:
        with _lock:
            _running.discard(job_id)


def _loop() -> None:
    global _last_fired
    while True:
        try:
            time.sleep(8.0)
            now = datetime.now().replace(second=0, microsecond=0)
            key = now.strftime("%Y%m%d%H%M")
            rows = db.q("SELECT id, schedule, enabled FROM scheduled_jobs WHERE enabled = 1")
            for row in rows:
                try:
                    if not cron_matches(row["schedule"], now):
                        continue
                except Exception:
                    continue
                with _lock:
                    if _last_fired.get(row["id"]) == key or row["id"] in _running:
                        continue
                    _last_fired[row["id"]] = key
                    _running.add(row["id"])
                threading.Thread(target=_fire, args=(row["id"], key), name=f"stratos-job-{row['id']}", daemon=True).start()
            if len(_last_fired) > 200:
                _last_fired = {k: v for k, v in _last_fired.items() if v >= (now - timedelta(days=2)).strftime("%Y%m%d%H%M")}
        except Exception:
            continue


def start() -> None:
    global _started
    with _lock:
        if _started:
            return
        _started = True
    threading.Thread(target=_loop, name="stratos-scheduler", daemon=True).start()
