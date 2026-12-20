"""Extra read/control surfaces for the Linux and Windows node toolkits."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
import time
from typing import Any, Callable

from . import root_helper, windows_node as win

_cache: dict[str, tuple[float, Any]] = {}
_cache_lock = threading.Lock()


def _cached(key: str, ttl: float, loader: Callable[[], Any], force: bool = False) -> Any:
    now = time.time()
    with _cache_lock:
        hit = _cache.get(key)
        if hit and not force and now - hit[0] < ttl:
            return hit[1]
    value = loader()
    with _cache_lock:
        _cache[key] = (time.time(), value)
    return value


# ===========================================================================
# Linux
# ===========================================================================

def linux_ports() -> dict:
    def load() -> dict:
        raw = ""
        source = "ss (user)"
        ss_bin = shutil.which("ss") or "/usr/bin/ss"
        if root_helper.available():
            try:
                proc = root_helper.run_root_argv([ss_bin, "-ltnpH"], timeout=15)
                if proc.stdout.strip():
                    raw = proc.stdout
                    source = "ss (root via helper)"
            except Exception:
                raw = ""
        if not raw:
            try:
                proc = subprocess.run([ss_bin, "-ltnpH"], capture_output=True, text=True, timeout=8, encoding="utf-8", errors="replace")
                raw = proc.stdout or ""
            except Exception as exc:
                return {"ports": [], "error": str(exc)[:200], "source": source}
        ports: list[dict] = []
        seen: set[tuple[str, int]] = set()
        for line in raw.splitlines():
            parts = line.split()
            if len(parts) < 5 or parts[0] != "LISTEN":
                continue
            local = parts[3]
            if ":" not in local:
                continue
            addr, _, port_s = local.rpartition(":")
            try:
                port = int(port_s)
            except ValueError:
                continue
            addr = addr.strip("[]")
            proc_m = re.search(r'\("([^"]+)",pid=(\d+)', line)
            procname, pid = (proc_m.group(1), int(proc_m.group(2))) if proc_m else ("", None)
            key = (addr, port)
            if key in seen:
                continue
            seen.add(key)
            ports.append({"address": addr or "*", "port": port, "pid": pid, "process": procname, "exposure": "loopback" if addr in ("127.0.0.1", "::1") else ("all interfaces" if addr in ("0.0.0.0", "::", "*") else "interface")})
        ports.sort(key=lambda p: (p["port"], p["address"]))
        return {"ports": ports[:200], "source": source, "total": len(ports)}
    return _cached("linux_ports", 8.0, load)


def linux_firewall() -> dict:
    def load() -> dict:
        ufw_bin = shutil.which("ufw")
        if ufw_bin and root_helper.available():
            try:
                proc = root_helper.run_root_argv([ufw_bin, "status", "verbose"], timeout=20)
                out = ((proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")).strip()
                if out and "Status:" in out:
                    active = "Status: active" in out
                    lines = out.splitlines()
                    rules = []
                    in_rules = False
                    for ln in lines:
                        s = ln.rstrip()
                        if s.startswith("--") and "------" in s:
                            in_rules = True
                            continue
                        if in_rules and s.strip():
                            rules.append(s.strip())
                    meta = [x.strip() for x in lines if x.strip().startswith(("Logging:", "Default:", "New profiles:"))]
                    return {"tool": "ufw", "active": active, "status": lines[0] if lines else out[:120], "meta": meta, "rules": rules[:120], "raw": out[:12000]}
            except Exception as exc:
                return {"tool": "ufw", "active": False, "status": f"Could not read firewall: {exc}", "meta": [], "rules": [], "raw": ""}
        # Fallback: iptables -S
        ipt_bin = shutil.which("iptables")
        if ipt_bin and root_helper.available():
            try:
                proc = root_helper.run_root_argv([ipt_bin, "-S"], timeout=20)
                lines = [l for l in (proc.stdout or "").splitlines() if l.strip()]
                return {"tool": "iptables", "active": bool(lines), "status": f"{len(lines)} iptables rules loaded", "meta": [], "rules": lines[:160], "raw": "\n".join(lines)[:16000]}
            except Exception as exc:
                return {"tool": "iptables", "active": False, "status": f"Could not read firewall: {exc}", "meta": [], "rules": [], "raw": ""}
        return {"tool": "firewall", "active": False, "status": "No firewall tool (ufw / iptables) or root helper available", "meta": [], "rules": [], "raw": ""}
    return _cached("linux_firewall", 12.0, load)


def _parse_timers(raw: str) -> list[dict]:
    timers: list[dict] = []
    for line in (raw or "").splitlines():
        s = line.strip()
        if not s or s.startswith("NEXT") or "timers listed" in s or "timer listed" in s:
            continue
        m = re.search(r"\s+(\S+\.timer)\s+(\S+)\s*$", s)
        if not m:
            continue
        unit, activates = m.group(1), m.group(2)
        prefix = s[:m.start()]
        tokens = prefix.split()
        # Layout: <dow> <date> <time> <tz> <left...> <dow> <date> <time> <tz> <passed...>
        dow_names = {"Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"}
        last_idx = None
        for i, t in enumerate(tokens):
            if i >= 4 and t in dow_names:
                last_idx = i
                break
        if last_idx is not None and last_idx >= 4:
            nxt = " ".join(tokens[0:4])
            left = " ".join(tokens[4:last_idx]) or "—"
            last = " ".join(tokens[last_idx:last_idx + 4])
            passed = " ".join(tokens[last_idx + 4:]) or "—"
        else:
            nxt, left, last, passed = prefix.strip(), "", "", ""
        timers.append({"unit": unit, "activates": activates, "next": nxt, "left": left, "last": last, "passed": passed, "raw": s})
    return timers


_CRON_READER = r'''
import glob, json, os
out = []
def add(source, user, sched, command):
    out.append({"source": source, "user": user, "schedule": sched, "command": command[:400]})

def read_system_file(path, tagged_user):
    try:
        with open(path, "r", errors="replace") as f:
            for raw in f:
                line = raw.strip()
                if not line or line.startswith("#"):
                    continue
                if "=" in line.split()[0] and not re.match(r"^[\d*]", line):
                    continue
                parts = line.split(None, 5)
                if len(parts) < 6:
                    continue
                if tagged_user:
                    rest = parts[5].split(None, 1)
                    if len(rest) < 2:
                        continue
                    add(path, rest[0], " ".join(parts[:5]), rest[1])
                else:
                    add(path, os.path.basename(path), " ".join(parts[:5]), parts[5])
    except OSError:
        pass
import re
for p in ["/etc/crontab"] + sorted(glob.glob("/etc/cron.d/*")):
    if os.path.isfile(p):
        read_system_file(p, True)
for p in sorted(glob.glob("/var/spool/cron/crontabs/*")):
    if os.path.isfile(p):
        read_system_file(p, False)
print(json.dumps({"cron": out[:250]}))
'''

_TIMER_LINUX_FALLBACK = r'''
import json, subprocess
try:
    p = subprocess.run(["/usr/bin/systemctl", "list-timers", "--all", "--no-legend", "--no-pager"], capture_output=True, text=True, timeout=10)
    print(json.dumps({"raw": p.stdout or ""}))
except Exception as e:
    print(json.dumps({"raw": "", "error": str(e)}))
'''


def linux_automation() -> dict:
    def load() -> dict:
        timers: list[dict] = []
        raw_timers = ""
        sys_bin = shutil.which("systemctl") or "/usr/bin/systemctl"
        if root_helper.available():
            try:
                proc = root_helper.run_root_argv([sys_bin, "list-timers", "--all", "--no-legend", "--no-pager"], timeout=20)
                raw_timers = proc.stdout or ""
            except Exception:
                raw_timers = ""
        if not raw_timers.strip():
            try:
                proc = subprocess.run([sys_bin, "list-timers", "--all", "--no-legend", "--no-pager"], capture_output=True, text=True, timeout=8, encoding="utf-8", errors="replace")
                raw_timers = proc.stdout or ""
                if not raw_timers.strip():
                    proc = subprocess.run([sys_bin, "list-timers", "--all", "--no-pager"], capture_output=True, text=True, timeout=8, encoding="utf-8", errors="replace")
                    raw_timers = proc.stdout or ""
            except Exception:
                raw_timers = ""
        timers = _parse_timers(raw_timers)
        cron: list[dict] = []
        try:
            if root_helper.available():
                raw = root_helper.run_root_python(_CRON_READER, {}, timeout=20)
                cron = json.loads(raw.strip().splitlines()[-1]).get("cron", [])
            else:
                tmp = subprocess.run(["python3", "-c", _CRON_READER], capture_output=True, text=True, timeout=10, encoding="utf-8", errors="replace")
                cron = json.loads((tmp.stdout or "{}").strip().splitlines()[-1]).get("cron", []) if tmp.stdout.strip() else []
        except Exception:
            cron = []
        return {"timers": timers[:80], "cron": cron[:120], "timer_count": len(timers), "cron_count": len(cron)}
    return _cached("linux_automation", 20.0, load)


def linux_updates(force: bool = False) -> dict:
    def load() -> dict:
        updates: list[dict] = []
        err = ""
        try:
            proc = subprocess.run(["apt", "list", "--upgradable"], capture_output=True, text=True, timeout=30, encoding="utf-8", errors="replace")
            pat = re.compile(r"^(\S+)/(\S+)\s+(\S+)\s+(\S+)(?:\s+\[upgradable from:\s+([^\]]+)\])?")
            for line in (proc.stdout or "").splitlines():
                m = pat.match(line.strip())
                if not m:
                    continue
                name, repo, version, arch, current = m.groups()
                updates.append({
                    "name": name, "repo": repo, "version": version, "arch": arch, "current": current or "",
                    "security": "security" in repo.lower(),
                })
            updates.sort(key=lambda u: (not u["security"], u["name"].lower()))
        except FileNotFoundError:
            err = "apt is not available on this host"
        except Exception as exc:
            err = str(exc)[:200]
        return {
            "count": len(updates), "updates": updates[:150], "security_count": sum(1 for u in updates if u["security"]),
            "reboot_required": os.path.exists("/var/run/reboot-required"), "error": err,
            "note": "Based on the local apt package cache. Run 'sudo apt update' in a terminal to refresh it.",
        }
    return _cached("linux_updates", 45.0, load, force=force)


_USERS_READER = r'''
import grp, json, os, pwd, stat
users = []
for p in pwd.getpwall():
    if p.pw_uid != 0 and not (p.pw_uid >= 1000 and p.pw_shell not in ("/usr/sbin/nologin", "/bin/false", "/sbin/nologin")):
        continue
    try:
        gids = os.getgrouplist(p.pw_name, p.pw_gid)
        groups = sorted({grp.getgrgid(g).gr_name for g in gids})
    except Exception:
        groups = []
    keys_file = os.path.join(p.pw_dir, ".ssh", "authorized_keys")
    key_count = 0
    keys_mtime = None
    try:
        with open(keys_file, "r", errors="replace") as f:
            for line in f:
                s = line.strip()
                if s and not s.startswith("#"):
                    key_count += 1
        keys_mtime = os.stat(keys_file).st_mtime
    except OSError:
        pass
    users.append({
        "username": p.pw_name, "uid": p.pw_uid, "home": p.pw_dir, "shell": p.pw_shell, "gecos": p.pw_gecos.split(",")[0],
        "groups": groups, "sudo": "sudo" in groups or "wheel" in groups, "docker": "docker" in groups,
        "ssh_keys": key_count, "ssh_keys_mtime": keys_mtime, "has_password": p.pw_passwd not in ("x", "*", "!", "!!", ""),
    })
users.sort(key=lambda u: u["uid"])
print(json.dumps({"users": users}))
'''


def linux_users() -> dict:
    def load() -> dict:
        try:
            if root_helper.available():
                raw = root_helper.run_root_python(_USERS_READER, {}, timeout=20)
                return json.loads(raw.strip().splitlines()[-1])
            proc = subprocess.run(["python3", "-c", _USERS_READER], capture_output=True, text=True, timeout=10, encoding="utf-8", errors="replace")
            return json.loads(proc.stdout.strip().splitlines()[-1])
        except Exception as exc:
            return {"users": [], "error": str(exc)[:200]}
    return _cached("linux_users", 25.0, load)


def linux_disk_usage(path: str, force: bool = False) -> dict:
    path = str(path or os.path.expanduser("~")).strip()
    if not path.startswith("/") or ".." in path.split("/") or len(path) > 200 or any(ord(c) < 32 for c in path):
        raise ValueError("Path must be an absolute Linux path without '..'")
    def load() -> dict:
        du_bin = shutil.which("du") or "/usr/bin/du"
        entries: list[dict] = []
        err = ""
        total_bytes = 0
        timeout_bin = shutil.which("timeout") or "/usr/bin/timeout"
        try:
            if root_helper.available():
                proc = root_helper.run_root_argv([timeout_bin, "25", du_bin, "-x", "-k", "--max-depth=1", path], timeout=32)
                out = proc.stdout or ""
                if proc.returncode == 124 and not out.strip():
                    err = "Scan took longer than 25s — try a smaller folder."
                elif proc.returncode not in (0, 1) and not out.strip():
                    err = (proc.stderr or "du failed").strip()[:200]
            else:
                proc = subprocess.run([timeout_bin, "25", du_bin, "-x", "-k", "--max-depth=1", path], capture_output=True, text=True, timeout=32, encoding="utf-8", errors="replace")
                out = proc.stdout or ""
                if proc.returncode == 124 and not out.strip():
                    err = "Scan took longer than 25s — try a smaller folder."
        except Exception as exc:
            return {"path": path, "entries": [], "total_bytes": 0, "error": str(exc)[:200], "scanned_at": time.time()}
        by_path: dict[str, int] = {}
        for line in out.splitlines():
            parts = line.split("\t", 1)
            if len(parts) != 2:
                continue
            try:
                kb = int(parts[0].strip())
            except ValueError:
                continue
            p = parts[1].strip()
            by_path[p] = kb * 1024
        total = by_path.get(path, 0)
        for p, size in by_path.items():
            if p == path:
                continue
            entries.append({"name": os.path.basename(p.rstrip("/")) or p, "path": p, "bytes": size, "pct": round((size / total * 100), 1) if total else 0})
        entries.sort(key=lambda e: e["bytes"], reverse=True)
        return {"path": path, "entries": entries[:25], "total_bytes": total, "error": err, "scanned_at": time.time(), "child_count": len(entries)}
    return _cached("linux_disk:" + path, 25.0, load, force=force)


# ===========================================================================
# Windows
# ===========================================================================

def _as_list(v: Any) -> list:
    if v is None:
        return []
    if isinstance(v, list):
        return v
    if isinstance(v, dict):
        return [v]
    return list(v)


def windows_ports() -> dict:
    def load() -> dict:
        script = r"""
$conns = @(Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue | Sort-Object LocalPort)
$ids = @($conns | Select-Object -ExpandProperty OwningProcess -Unique)
$procs = @{}
Get-Process -Id $ids -ErrorAction SilentlyContinue | ForEach-Object { $procs[[int]$_.Id] = $_.ProcessName }
$out = @($conns | ForEach-Object {
  $op = [int]$_.OwningProcess
  $pn = ''
  if ($procs.ContainsKey($op)) { $pn = [string]$procs[$op] }
  @{ address = [string]$_.LocalAddress; port = [int]$_.LocalPort; pid = $op; process = $pn }
})
ConvertTo-Json -InputObject @($out) -Depth 3 -Compress
"""
        try:
            data = win.ps_json(script, timeout=25)
            ports = []
            for p in _as_list(data):
                if not isinstance(p, dict):
                    continue
                addr = str(p.get("address") or "")
                ports.append({
                    "address": addr, "port": int(p.get("port") or 0), "pid": int(p.get("pid") or 0),
                    "process": str(p.get("process") or ""),
                    "exposure": "loopback" if addr.startswith("127.") else ("all interfaces" if addr in ("0.0.0.0", "::") else "interface"),
                })
            ports.sort(key=lambda p: (p["port"], p["address"]))
            return {"ports": ports[:200], "total": len(ports), "source": "Get-NetTCPConnection"}
        except Exception as exc:
            return {"ports": [], "total": 0, "error": str(exc)[:250]}
    return _cached("win_ports", 8.0, load)


def windows_tasks(force: bool = False) -> dict:
    def load() -> dict:
        script = r"""
$tasks = @(Get-ScheduledTask -ErrorAction SilentlyContinue | ForEach-Object {
  @{ name = [string]$_.TaskName; path = [string]$_.TaskPath; state = [string]$_.State; author = [string]$_.Author; description = [string]$_.Description }
} | Sort-Object path, name)
ConvertTo-Json -InputObject @($tasks) -Depth 3 -Compress
"""
        try:
            data = win.ps_json(script, timeout=40)
            tasks = [{
                "name": str(t.get("name") or ""), "path": str(t.get("path") or "\\"), "state": str(t.get("state") or ""),
                "author": str(t.get("author") or ""), "description": str(t.get("description") or ""),
            } for t in _as_list(data) if isinstance(t, dict) and t.get("name")]
            return {"tasks": tasks, "total": len(tasks)}
        except Exception as exc:
            return {"tasks": [], "total": 0, "error": str(exc)[:250]}
    return _cached("win_tasks", 25.0, load, force=force)


def windows_task_action(path: str, name: str, action: str) -> dict:
    if action not in ("run", "enable", "disable"):
        raise ValueError("Unsupported action")
    if not name or len(name) > 260 or not path or len(path) > 260 or "\x00" in name or "\x00" in path:
        raise ValueError("Invalid task name or path")
    verb = {"run": "Start-ScheduledTask", "enable": "Enable-ScheduledTask", "disable": "Disable-ScheduledTask"}[action]
    script = f"$null = {verb} -TaskName {win.ps_quote(name)} -TaskPath {win.ps_quote(path)} -ErrorAction Stop; @{{ ok = $true; name = {win.ps_quote(name)}; path = {win.ps_quote(path)}; action = {win.ps_quote(action)} }} | ConvertTo-Json -Compress"
    res = win.ps_json(script, timeout=30)
    _cache.pop("win_tasks", None)
    return res or {"ok": True, "name": name, "path": path, "action": action}


def windows_events(log: str = "System", level: str = "error", limit: int = 60, force: bool = False) -> dict:
    log = log if log in ("System", "Application") else "System"
    level = level if level in ("error", "warn", "all") else "error"
    limit = max(1, min(int(limit), 150))

    def load() -> dict:
        levels = "@(1,2)" if level == "error" else "@(1,2,3)"
        script = f"""
$levels = {levels}
$ev = @()
try {{
  $ev = @(Get-WinEvent -FilterHashtable @{{ LogName = {win.ps_quote(log)}; Level = $levels }} -MaxEvents {limit} -ErrorAction Stop)
}} catch {{
  $msg = [string]$_.Exception.Message
  if ($msg -notmatch 'No events were found') {{ throw }}
}}
$out = @($ev | Sort-Object TimeCreated -Descending | Select-Object -First {limit} | ForEach-Object {{
  $lvl = [int]$_.Level
  if ($lvl -eq 1) {{ $lvlName = 'Critical' }} elseif ($lvl -eq 2) {{ $lvlName = 'Error' }} elseif ($lvl -eq 3) {{ $lvlName = 'Warning' }} else {{ $lvlName = [string]$_.LevelDisplayName }}
  $msg = ''
  if ($_.Message) {{ $msg = [string]$_.Message }}
  @{{ time = $_.TimeCreated.ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ'); id = [int]$_.Id; level = $lvlName; level_num = $lvl; provider = [string]$_.ProviderName; message = $msg }}
}})
ConvertTo-Json -InputObject @($out) -Depth 3 -Compress
"""
        try:
            data = win.ps_json(script, timeout=35)
            items = []
            for e in _as_list(data):
                if not isinstance(e, dict):
                    continue
                msg = re.sub(r"\s+", " ", str(e.get("message") or "")).strip()
                items.append({
                    "time": str(e.get("time") or ""), "id": int(e.get("id") or 0), "level": str(e.get("level") or ""),
                    "level_num": int(e.get("level_num") or 0), "provider": str(e.get("provider") or ""), "message": msg[:700],
                })
            return {"log": log, "level": level, "events": items, "total": len(items), "error": ""}
        except Exception as exc:
            return {"log": log, "level": level, "events": [], "total": 0, "error": str(exc)[:250]}
    return _cached(f"win_events:{log}:{level}:{limit}", 12.0, load, force=force)


def windows_firewall(force: bool = False) -> dict:
    def load() -> dict:
        script = r"""
$profiles = @(Get-NetFirewallProfile -ErrorAction Stop | ForEach-Object {
  @{ name = [string]$_.Name; enabled = [bool]$_.Enabled; inbound = [string]$_.DefaultInboundAction; outbound = [string]$_.DefaultOutboundAction }
})
$rules = @(Get-NetFirewallRule -Direction Inbound -ErrorAction SilentlyContinue | ForEach-Object {
  @{ name = [string]$_.Name; display_name = [string]$_.DisplayName; enabled = ([string]$_.Enabled -eq 'True'); action = [string]$_.Action; profile = [string]$_.Profile }
} | Sort-Object @{ Expression = { if ($_.display_name -like '@{*') { 1 } else { 0 } } }, display_name | Select-Object -First 240)
@{ profiles = $profiles; rules = $rules } | ConvertTo-Json -Depth 4 -Compress
"""
        try:
            data = win.ps_json(script, timeout=35) or {}
            profiles = [{
                "name": str(p.get("name") or ""), "enabled": bool(p.get("enabled")),
                "inbound": str(p.get("inbound") or ""), "outbound": str(p.get("outbound") or ""),
            } for p in _as_list(data.get("profiles")) if isinstance(p, dict)]
            rules = [{
                "name": str(r.get("name") or ""), "display_name": str(r.get("display_name") or ""),
                "enabled": bool(r.get("enabled")), "action": str(r.get("action") or ""), "profile": str(r.get("profile") or ""),
            } for r in _as_list(data.get("rules")) if isinstance(r, dict)]
            return {"profiles": profiles, "rules": rules, "error": ""}
        except Exception as exc:
            return {"profiles": [], "rules": [], "error": str(exc)[:250]}
    return _cached("win_firewall", 20.0, load, force=force)


def windows_firewall_action(name: str, action: str) -> dict:
    if action not in ("enable", "disable"):
        raise ValueError("Unsupported action")
    if not name or len(name) > 200 or not re.match(r"^[A-Za-z0-9_{}.\-]+$", name):
        raise ValueError("Invalid firewall rule name")
    verb = "Enable-NetFirewallRule" if action == "enable" else "Disable-NetFirewallRule"
    script = f"{verb} -Name {win.ps_quote(name)} -ErrorAction Stop; @{{ ok = $true; name = {win.ps_quote(name)}; action = {win.ps_quote(action)} }} | ConvertTo-Json -Compress"
    res = win.ps_json(script, timeout=30)
    _cache.pop("win_firewall", None)
    return res or {"ok": True, "name": name, "action": action}


def windows_startup(force: bool = False) -> dict:
    def load() -> dict:
        script = r"""
$items = @(Get-CimInstance Win32_StartupCommand -ErrorAction SilentlyContinue | Sort-Object Name | ForEach-Object {
  @{ name = [string]$_.Name; command = [string]$_.Command; location = [string]$_.Location; user = [string]$_.User }
})
ConvertTo-Json -InputObject @($items) -Depth 3 -Compress
"""
        try:
            data = win.ps_json(script, timeout=25)
            items = [{
                "name": str(x.get("name") or ""), "command": str(x.get("command") or ""),
                "location": str(x.get("location") or ""), "user": str(x.get("user") or ""),
            } for x in _as_list(data) if isinstance(x, dict)]
            return {"items": items, "total": len(items), "error": ""}
        except Exception as exc:
            return {"items": [], "total": 0, "error": str(exc)[:250]}
    return _cached("win_startup", 30.0, load, force=force)


def windows_updates(force: bool = False) -> dict:
    def load() -> dict:
        script = r"""
$hot = @(Get-HotFix -ErrorAction SilentlyContinue | Sort-Object @{ Expression = { if ($_.InstalledOn) { $_.InstalledOn } else { [datetime]::MinValue } } } -Descending | Select-Object -First 40 | ForEach-Object {
  $d = ''
  if ($_.InstalledOn) { $d = $_.InstalledOn.ToUniversalTime().ToString('yyyy-MM-dd') }
  @{ id = [string]$_.HotFixID; description = [string]$_.Description; installed_on = $d; installed_by = [string]$_.InstalledBy }
})
ConvertTo-Json -InputObject @($hot) -Depth 3 -Compress
"""
        try:
            data = win.ps_json(script, timeout=30)
            items = [{
                "id": str(x.get("id") or ""), "description": str(x.get("description") or ""),
                "installed_on": str(x.get("installed_on") or ""), "installed_by": str(x.get("installed_by") or ""),
            } for x in _as_list(data) if isinstance(x, dict)]
            return {"updates": items, "total": len(items), "error": "",
                    "note": "Recent hotfixes installed on the Windows host (Get-HotFix). Windows Update pending downloads are managed by the OS."}
        except Exception as exc:
            return {"updates": [], "total": 0, "error": str(exc)[:250]}
    return _cached("win_updates", 60.0, load, force=force)
