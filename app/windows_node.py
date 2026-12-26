"""Windows host adapter.

Stratos reaches the Windows host through WSL interoperability
(``powershell.exe``). Every call is passed as a base64 UTF-16LE encoded script so
arguments can never break out into a shell. The Windows account running this
control plane is an Administrator, which gives us control over services,
processes, files and managed instances on the Windows side.
"""
from __future__ import annotations

import base64
import json
import re
import shutil
import subprocess
import threading
import time
from typing import Any

NODE_ID = "windows"
PROGRAM_DATA = r"C:\ProgramData\Stratos"
INSTANCE_ROOT = PROGRAM_DATA + r"\instances"
SUBSYSTEM_ROOT = PROGRAM_DATA + r"\subsystems"
VOLUME_ROOT = PROGRAM_DATA + r"\volumes"
FALLBACK_HOME = r"C:\Users\Public"

_cache: dict[str, tuple[float, Any]] = {}
_cache_lock = threading.Lock()
_home_cache: str | None = None
ENV_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class WindowsUnavailable(RuntimeError):
    pass


def available() -> bool:
    return shutil.which("powershell.exe") is not None


def _require() -> None:
    if not available():
        raise WindowsUnavailable("Windows interoperability (powershell.exe) is not available from this host")


def ps_quote(value: str) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def _prefix(strict: bool = True) -> str:
    base = "[Console]::OutputEncoding=[Text.Encoding]::UTF8;$OutputEncoding=[Text.Encoding]::UTF8;$ProgressPreference='SilentlyContinue';"
    if strict:
        base += "$ErrorActionPreference='Stop';"
    else:
        base += "$ErrorActionPreference='Continue';"
    return base


def run_ps(script: str, timeout: int = 30, strict: bool = True, input_text: str | None = None) -> subprocess.CompletedProcess[str]:
    """Run a PowerShell script on the Windows host and return the completed process."""
    _require()
    encoded = base64.b64encode((_prefix(strict) + script).encode("utf-16le")).decode("ascii")
    cmd = [
        "powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive",
        "-ExecutionPolicy", "Bypass", "-EncodedCommand", encoded,
    ]
    try:
        return subprocess.run(
            cmd, input=input_text, capture_output=True, text=True, timeout=timeout,
            encoding="utf-8", errors="replace",
        )
    except subprocess.TimeoutExpired as exc:
        raise TimeoutError(f"Windows host did not respond within {timeout}s") from exc


def ps_json(script: str, timeout: int = 30, strict: bool = True) -> Any:
    proc = run_ps(script, timeout=timeout, strict=strict)
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip()
        raise RuntimeError(_clean_ps_error(err) or f"PowerShell exited with code {proc.returncode}")
    text = (proc.stdout or "").strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Unexpected response from Windows host: {text[:300]}") from exc


def _clean_ps_error(text: str) -> str:
    text = text.replace("\r", "")
    if "#< CLIXML" in text:
        text = _decode_clixml(text)
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    # Prefer the most informative part of a PowerShell error record.
    useful = [ln for ln in lines if not ln.startswith(("At line:", "+ CategoryInfo", "+ FullyQualifiedErrorId", "+ "))]
    return " | ".join(useful[-3:])[:700] if useful else " | ".join(lines[-3:])[:700]


def _cached(key: str, ttl: float, loader, force: bool = False) -> Any:
    now = time.time()
    with _cache_lock:
        hit = _cache.get(key)
        if hit and not force and now - hit[0] < ttl:
            return hit[1]
    value = loader()
    with _cache_lock:
        _cache[key] = (time.time(), value)
    return value


def invalidate(*keys: str) -> None:
    with _cache_lock:
        if not keys:
            _cache.clear()
        for k in keys:
            _cache.pop(k, None)


def _as_list(value: Any) -> list:
    if value is None:
        return []
    if isinstance(value, list):
        return value
    if isinstance(value, dict):
        return [value]
    return list(value)


# ---------------------------------------------------------------------------
# Telemetry
# ---------------------------------------------------------------------------

METRICS_SCRIPT = r"""
$os = Get-CimInstance Win32_OperatingSystem
$cpu = $null
try {
  $perf = Get-CimInstance Win32_PerfFormattedData_PerfOS_Processor -Filter "Name='_Total'" -ErrorAction SilentlyContinue
  if ($perf) { $cpu = [double]$perf.PercentProcessorTime }
} catch { }
if ($null -eq $cpu) {
  $cpu = (Get-CimInstance Win32_Processor | Measure-Object -Property LoadPercentage -Average).Average
}
$disks = @(Get-CimInstance Win32_LogicalDisk -Filter "DriveType=3" | ForEach-Object {
  $total = [double]$_.Size
  $free = [double]$_.FreeSpace
  $pct = 0; if ($total -gt 0) { $pct = [math]::Round((($total - $free) / $total) * 100, 1) }
  @{ name = [string]$_.DeviceID; mount = [string]$_.DeviceID + '\'; fs = [string]$_.FileSystem; total_gb = [math]::Round($total / 1GB, 1); used_gb = [math]::Round(($total - $free) / 1GB, 1); free_gb = [math]::Round($free / 1GB, 1); pct = $pct }
})
$sys = $disks | Where-Object { $_.name -eq 'C:' } | Select-Object -First 1
if (-not $sys) { $sys = $disks | Select-Object -First 1 }
$ips = @(Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue | Where-Object { $_.IPAddress -notlike '127.*' -and $_.IPAddress -notlike '169.254*' } | ForEach-Object { @{ ip = $_.IPAddress; iface = [string]$_.InterfaceAlias } })
$uptime = ((Get-Date) - $os.LastBootUpTime).TotalSeconds
$svcs = @(Get-Service -ErrorAction SilentlyContinue)
$gw = $null
try { $gw = (Get-NetRoute -DestinationPrefix '0.0.0.0/0' -ErrorAction SilentlyContinue | Sort-Object RouteMetric | Select-Object -First 1 -ExpandProperty NextHop) } catch { }
$totalMb = [double]$os.TotalVisibleMemorySize / 1024
$usedMb = ([double]$os.TotalVisibleMemorySize - [double]$os.FreePhysicalMemory) / 1024
$memPct = 0; if ($totalMb -gt 0) { $memPct = [math]::Round(($usedMb / $totalMb) * 100, 1) }
$out = [ordered]@{
  id = 'windows'; hostname = $env:COMPUTERNAME; name = $env:COMPUTERNAME;
  os = [string]$os.Caption; version = ('Build ' + $os.BuildNumber); kernel = ''; arch = [string]$os.OSArchitecture;
  ips = $ips; gateway = $gw; uptime_s = [math]::Round($uptime); updated = [double]([DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds() / 1000);
  cpu_pct = if ($null -ne $cpu) { [math]::Round([double]$cpu, 1) } else { 0 }; cpu_count = [int]$env:NUMBER_OF_PROCESSORS; load_avg = @();
  mem_total_mb = [math]::Round($totalMb); mem_used_mb = [math]::Round($usedMb); mem_pct = $memPct;
  disk_total_gb = if ($sys) { [double]$sys.total_gb } else { 0 }; disk_used_gb = if ($sys) { [double]$sys.used_gb } else { 0 }; disk_pct = if ($sys) { [double]$sys.pct } else { 0 };
  disks = $disks; processes = @(Get-Process -ErrorAction SilentlyContinue).Count;
  services_running = @($svcs | Where-Object { $_.Status -eq 'Running' }).Count; services_total = $svcs.Count;
  root_helper = $false
}
$out | ConvertTo-Json -Depth 6 -Compress
"""


def metrics(force: bool = False) -> dict:
    return _cached("metrics", 3.0, lambda: ps_json(METRICS_SCRIPT, timeout=25), force=force)


DRIVES_SCRIPT = r"""
$drives = @(Get-CimInstance Win32_LogicalDisk | Where-Object { $_.DeviceID -match '^[A-Za-z]:$' -and $_.Size -gt 0 } | ForEach-Object {
  $total = [double]$_.Size
  $free = [double]$_.FreeSpace
  $pct = 0; if ($total -gt 0) { $pct = [math]::Round((($total - $free) / $total) * 100, 1) }
  @{ letter = ([string]$_.DeviceID).TrimEnd(':'); name = [string]$_.DeviceID; mount = [string]$_.DeviceID + '\'; label = [string]$_.VolumeName; fs = [string]$_.FileSystem;
     drive_type = if ($null -ne $_.DriveType) { [int]$_.DriveType } else { 0 };
     total_gb = [math]::Round($total / 1GB, 1); used_gb = [math]::Round(($total - $free) / 1GB, 1); free_gb = [math]::Round($free / 1GB, 1); pct = $pct }
})
ConvertTo-Json -InputObject @($drives) -Depth 3 -Compress
"""


def windows_drives(force: bool = False) -> list[dict]:
    """List mounted Windows drive letters (including WinFsp/rclone virtual drives such as T:)."""
    data = _cached("drives", 8.0, lambda: ps_json(DRIVES_SCRIPT, timeout=25), force=force)
    return _as_list(data)


def drive_available(letter: str) -> bool:
    clean = str(letter or "").strip().rstrip(":\\/").upper()
    if not re.match(r"^[A-Z]$", clean):
        raise ValueError("Drive letter must be a single letter A-Z")
    proc = run_ps(
        f"if (Test-Path -LiteralPath {ps_quote(clean + ':\\')}) {{ Write-Output 'true' }} else {{ Write-Output 'false' }}",
        timeout=10, strict=False,
    )
    return (proc.stdout or "").strip().lower() == "true"


def path_exists(path: str) -> bool:
    proc = run_ps(
        f"if (Test-Path -LiteralPath {ps_quote(path)}) {{ Write-Output 'true' }} else {{ Write-Output 'false' }}",
        timeout=10, strict=False,
    )
    return (proc.stdout or "").strip().lower() == "true"


def create_dir_at(path: str) -> str:
    ps_json(
        f"New-Item -ItemType Directory -Force -Path {ps_quote(path)} | Out-Null; @{{ path = {ps_quote(path)} }} | ConvertTo-Json -Compress",
        timeout=20,
    )
    return path


def user_home() -> str:
    global _home_cache
    if _home_cache:
        return _home_cache
    try:
        proc = run_ps("Write-Output $env:USERPROFILE", timeout=10)
        home = (proc.stdout or "").strip()
        if home and re.match(r"^[A-Za-z]:\\", home):
            _home_cache = home
            return home
    except Exception:
        pass
    return FALLBACK_HOME


def ensure_base_dirs() -> None:
    try:
        script = (
            f"foreach ($d in @({ps_quote(INSTANCE_ROOT)}, {ps_quote(SUBSYSTEM_ROOT)}, {ps_quote(VOLUME_ROOT)})) "
            "{ New-Item -ItemType Directory -Force -Path $d | Out-Null }; Write-Output 'ok'"
        )
        run_ps(script, timeout=15)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Services
# ---------------------------------------------------------------------------

SERVICES_SCRIPT = r"""
$svcs = @(Get-Service | Sort-Object @{ Expression = { if ($_.Status -eq 'Running') { 0 } else { 1 } } }, DisplayName | ForEach-Object {
  $st = ''; try { $st = [string]$_.StartType } catch { }
  @{ name = [string]$_.Name; display_name = [string]$_.DisplayName; status = [string]$_.Status; start_type = $st }
})
ConvertTo-Json -InputObject @($svcs) -Depth 3 -Compress
"""


def windows_services(force: bool = False) -> list[dict]:
    data = _cached("services", 8.0, lambda: ps_json(SERVICES_SCRIPT, timeout=35), force=force)
    return _as_list(data)


def service_action(name: str, action: str) -> dict:
    if not re.match(r"^[A-Za-z0-9_.\-]{1,120}$", name or ""):
        raise ValueError("Invalid Windows service name")
    if action not in ("start", "stop", "restart"):
        raise ValueError("Unsupported action")
    verb = {"start": "Start-Service", "stop": "Stop-Service", "restart": "Restart-Service"}[action]
    force = " -Force" if action in ("stop", "restart") else ""
    script = (
        f"{verb} -Name {ps_quote(name)}{force} -ErrorAction Stop; Start-Sleep -Milliseconds 300; "
        f"$s = Get-Service -Name {ps_quote(name)} -ErrorAction Stop; "
        "@{ name = [string]$s.Name; status = [string]$s.Status; display_name = [string]$s.DisplayName } | ConvertTo-Json -Compress"
    )
    result = ps_json(script, timeout=40)
    invalidate("services", "metrics")
    return result


# ---------------------------------------------------------------------------
# Processes
# ---------------------------------------------------------------------------

PROCESSES_SCRIPT = r"""
$procs = @(Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.Id -gt 0 -and $_.ProcessName -ne 'Idle' } | Sort-Object -Property @{ Expression = { [double]$_.CPU } } -Descending | Select-Object -First {limit} | ForEach-Object {
  $mem = 0.0; try { $mem = [math]::Round([double]$_.WorkingSet64 / 1MB, 1) } catch { }
  $cpu = 0.0; try { $cpu = [math]::Round([double]$_.CPU, 1) } catch { }
  @{ pid = [int]$_.Id; name = [string]$_.ProcessName; cpu = $cpu; mem_mb = $mem; protected = ($_.Id -le 4 -or $_.ProcessName -in @('csrss','wininit','winlogon','smss','services','lsass')) }
})
ConvertTo-Json -InputObject @($procs) -Depth 3 -Compress
"""


def top_processes(limit: int = 12) -> list[dict]:
    limit = max(1, min(int(limit), 50))
    data = _cached(f"processes:{limit}", 3.0, lambda: ps_json(PROCESSES_SCRIPT.replace("{limit}", str(limit)), timeout=25))
    out = _as_list(data)
    for p in out:
        p.setdefault("cmd", p.get("name", ""))
        p["user"] = "Windows"
    return out


def kill_process(pid: int) -> dict:
    if pid <= 4:
        raise ValueError("That process is protected and cannot be killed")
    try:
        proc = ps_json(
            f"$p = Get-Process -Id {int(pid)} -ErrorAction Stop; Stop-Process -Id {int(pid)} -Force -ErrorAction Stop; @{{ pid = {int(pid)}; name = [string]$p.ProcessName; ok = $true }} | ConvertTo-Json -Compress",
            timeout=15,
        )
        return proc or {"pid": pid, "ok": True}
    except RuntimeError as exc:
        if "Cannot find a process" in str(exc) or "not found" in str(exc).lower():
            return {"pid": pid, "ok": True, "detail": "Process already exited"}
        raise


# ---------------------------------------------------------------------------
# Managed Windows instances (process supervisors)
# ---------------------------------------------------------------------------

def _instance_dir(instance_id: str) -> str:
    if not re.match(r"^i-[a-f0-9]{8}$", instance_id or ""):
        raise ValueError("Invalid instance id")
    return INSTANCE_ROOT + "\\" + instance_id


def instance_paths(instance_id: str) -> dict[str, str]:
    d = _instance_dir(instance_id)
    return {
        "dir": d, "script": d + r"\start.ps1", "bootstrap": d + r"\bootstrap.ps1",
        "launcher": d + r"\run_hidden.vbs",
        "result": d + r"\result.json", "stdout": d + r"\stdout.log", "stderr": d + r"\stderr.log",
    }


def _echo_script(instance_name: str, subsystem_id: str, port: int) -> str:
    name_q = ps_quote(instance_name)
    sub_q = ps_quote(subsystem_id)
    return f"""$ErrorActionPreference = 'Stop'
$port = {int(port)}
$listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Any, $port)
$listener.Start()
Write-Output "[stratos] windows-echo listening on 0.0.0.0:$port"
try {{
  while ($true) {{
    $client = $listener.AcceptTcpClient()
    try {{
      $stream = $client.GetStream()
      $stream.ReadTimeout = 3000
      $reader = New-Object System.IO.StreamReader($stream, [Text.Encoding]::ASCII, $false, 1024, $true)
      $requestLine = $reader.ReadLine()
      while ($true) {{
        $line = $reader.ReadLine()
        if ($null -eq $line -or $line -eq '') {{ break }}
      }}
      $parts = "$requestLine".Split(' ')
      $path = if ($parts.Length -ge 2) {{ $parts[1] }} else {{ '/' }}
      $payload = [ordered]@{{
        service = 'windows-echo'; instance = {name_q}; subsystem = {sub_q}; node = 'windows';
        host = $env:COMPUTERNAME; path = $path; time = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')
      }}
      $body = $payload | ConvertTo-Json -Compress
      $bytes = [Text.Encoding]::UTF8.GetBytes($body)
      $header = "HTTP/1.1 200 OK`r`nContent-Type: application/json`r`nContent-Length: $($bytes.Length)`r`nConnection: close`r`nServer: Stratos-Windows`r`n`r`n"
      $hb = [Text.Encoding]::ASCII.GetBytes($header)
      $stream.Write($hb, 0, $hb.Length)
      $stream.Write($bytes, 0, $bytes.Length)
      $stream.Flush()
    }} catch {{ }} finally {{ $client.Close() }}
  }}
}} finally {{ $listener.Stop() }}
"""


def build_start_script(instance_id: str, name: str, subsystem_id: str, template: str, command: str, port: int | None, env: dict[str, str] | None,
                       workdir: str | None = None) -> str:
    if template == "echo":
        body = _echo_script(name, subsystem_id, int(port or 0))
    else:
        body = command or ""
        if not body.strip():
            raise ValueError("A PowerShell command is required for a custom Windows instance")
    env_lines = []
    for k, v in (env or {}).items():
        if not ENV_KEY_RE.match(k):
            raise ValueError(f"Invalid environment variable name: {k}")
        env_lines.append(f"$env:{k} = {ps_quote(str(v))}")
    if workdir:
        env_lines.append(f"Set-Location -LiteralPath {ps_quote(workdir)}")
    header = "\n".join(env_lines)
    return (header + "\n" if header else "") + body.rstrip() + "\n"


BOOTSTRAP_PS1 = r"""$ErrorActionPreference = 'Stop'
$dir = $PSScriptRoot
$result = Join-Path $dir 'result.json'
Remove-Item -LiteralPath $result -Force -ErrorAction SilentlyContinue
try {
  $script = Join-Path $dir 'start.ps1'
  if (-not (Test-Path -LiteralPath $script)) { throw 'Instance start script is missing' }
  $args = @('-NoLogo','-NoProfile','-NonInteractive','-ExecutionPolicy','Bypass','-File',$script)
  $out = Join-Path $dir 'stdout.log'
  $err = Join-Path $dir 'stderr.log'
  Remove-Item -LiteralPath $out, $err -Force -ErrorAction SilentlyContinue
  $p = Start-Process -FilePath 'powershell.exe' -ArgumentList $args -WorkingDirectory $dir -WindowStyle Hidden -RedirectStandardOutput $out -RedirectStandardError $err -PassThru
  Start-Sleep -Milliseconds 1200
  if ($p.HasExited) {
    $errText = ''
    if (Test-Path -LiteralPath $err) { $errText = (Get-Content -LiteralPath $err -Raw -ErrorAction SilentlyContinue) }
    $res = @{ ok = $false; exit_code = $p.ExitCode; error = [string]$errText }
  } else {
    $res = @{ ok = $true; pid = [int]$p.Id }
  }
} catch {
  $res = @{ ok = $false; exit_code = -1; error = [string]$_.Exception.Message }
}
$tmp = Join-Path $dir 'result.tmp'
[IO.File]::WriteAllText($tmp, ($res | ConvertTo-Json -Compress), [Text.Encoding]::ASCII)
Move-Item -LiteralPath $tmp -Destination $result -Force
"""


HIDDEN_LAUNCHER_VBS = r'''Option Explicit
Dim shell, ps1, cmd
Set shell = CreateObject("WScript.Shell")
ps1 = WScript.Arguments(0)
cmd = "powershell.exe -NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -File """ & ps1 & """"
WScript.Quit shell.Run(cmd, 0, True)
'''


def _write_instance_files(paths: dict[str, str], files: dict[str, str]) -> None:
    """Write small text files into an instance directory with one PowerShell call."""
    lines = [f"New-Item -ItemType Directory -Force -Path {ps_quote(paths['dir'])} | Out-Null"]
    for key, content in files.items():
        b64 = base64.b64encode(content.encode("utf-8")).decode("ascii")
        lines.append(f"[IO.File]::WriteAllBytes({ps_quote(paths[key])}, [Convert]::FromBase64String({ps_quote(b64)}))")
    run_ps("\n".join(lines), timeout=25)


def _wmi_start_and_wait(paths: dict[str, str]) -> dict:
    """Start bootstrap.ps1 detached via WMI, then read the JSON result it writes.

    Launching through Win32_Process.Create means the supervisor is not a child of
    the PowerShell call made by Python, so inherited stdout handles can never
    block subprocess completion. The supervisor itself exits after spawning the
    real instance process and writing result.json.
    """
    # Launch through wscript.exe (a GUI-subsystem binary) with the PowerShell
    # child hidden, so WMI process creation never flashes a console window.
    cmdline = r'C:\Windows\System32\wscript.exe //B //Nologo "' + paths["launcher"] + r'" "' + paths["bootstrap"] + '"'
    start_script = f"""
Remove-Item -LiteralPath {ps_quote(paths['result'])}, {ps_quote(paths['dir'] + r'\result.tmp')} -Force -ErrorAction SilentlyContinue
$r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{{ CommandLine = {ps_quote(cmdline)}; CurrentDirectory = {ps_quote(paths['dir'])} }}
if ($r.ReturnValue -ne 0) {{ throw "Win32_Process.Create failed with code $($r.ReturnValue)" }}
Write-Output ([int]$r.ProcessId)
"""
    ps_json(start_script, timeout=20)
    result_q = paths["result"]
    wait_script = f"""
$r = {ps_quote(result_q)}
for ($i = 0; $i -lt 180; $i++) {{
  if (Test-Path -LiteralPath $r) {{ break }}
  Start-Sleep -Milliseconds 100
}}
if (-not (Test-Path -LiteralPath $r)) {{ throw 'Timed out waiting for the Windows instance launcher' }}
Start-Sleep -Milliseconds 80
[Console]::Out.Write((Get-Content -LiteralPath $r -Raw -ErrorAction Stop))
"""
    data = ps_json(wait_script, timeout=30, strict=False)
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except Exception:
            data = None
    if not isinstance(data, dict):
        raise RuntimeError("Windows launcher did not return a valid result")
    return data


def launch_process(instance_id: str, name: str, subsystem_id: str, template: str, command: str, port: int | None, env: dict[str, str] | None = None,
                   workdir: str | None = None) -> int:
    paths = instance_paths(instance_id)
    script = build_start_script(instance_id, name, subsystem_id, template, command, port, env, workdir=workdir)
    _write_instance_files(paths, {"script": script, "bootstrap": BOOTSTRAP_PS1, "launcher": HIDDEN_LAUNCHER_VBS})
    result = _wmi_start_and_wait(paths)
    if not result.get("ok"):
        err = _clean_ps_error(str(result.get("error", ""))) or "Windows process exited immediately"
        raise RuntimeError(err[:800])
    return int(result["pid"])


def running_pids(pids: list[int]) -> set[int]:
    clean = [int(p) for p in pids if p]
    if not clean:
        return set()
    script = (
        f"$ids = @({','.join(str(p) for p in clean)}); "
        "$running = @(Get-Process -Id $ids -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Id); "
        "ConvertTo-Json -InputObject @($running) -Compress"
    )
    try:
        data = ps_json(script, timeout=15)
    except Exception:
        return set()
    return {int(x) for x in _as_list(data) if str(x).isdigit()}


def start_script_process(instance_id: str) -> int:
    """Start an existing instance's start.ps1 (used for start/restart)."""
    paths = instance_paths(instance_id)
    _write_instance_files(paths, {"bootstrap": BOOTSTRAP_PS1, "launcher": HIDDEN_LAUNCHER_VBS})
    result = _wmi_start_and_wait(paths)
    if not result.get("ok"):
        err = _clean_ps_error(str(result.get("error", "")))
        raise RuntimeError(err[:800] or "Windows process exited immediately")
    return int(result["pid"])


def stop_process(pid: int | None) -> None:
    if not pid:
        return
    proc = run_ps(
        f"$p = Get-Process -Id {int(pid)} -ErrorAction SilentlyContinue; if ($p) {{ Stop-Process -Id {int(pid)} -Force -ErrorAction SilentlyContinue; Write-Output 'stopped' }} else {{ Write-Output 'absent' }}",
        timeout=15, strict=False,
    )
    # Make sure child processes started by the instance are gone too.
    try:
        subprocess.run(["taskkill.exe", "/PID", str(int(pid)), "/T", "/F"], capture_output=True, timeout=10)
    except Exception:
        pass


def instance_logs(instance_id: str, tail: int = 300) -> str:
    paths = instance_paths(instance_id)
    tail = max(1, min(int(tail), 2000))
    script = f"""
$out = ''; $err = ''
if (Test-Path -LiteralPath {ps_quote(paths['stdout'])}) {{ $out = ((Get-Content -LiteralPath {ps_quote(paths['stdout'])} -Tail {tail} -ErrorAction SilentlyContinue) -join "`n") }}
if (Test-Path -LiteralPath {ps_quote(paths['stderr'])}) {{ $err = ((Get-Content -LiteralPath {ps_quote(paths['stderr'])} -Tail {tail} -ErrorAction SilentlyContinue) -join "`n") }}
@{{ stdout = [string]$out; stderr = [string]$err }} | ConvertTo-Json -Compress
"""
    data = ps_json(script, timeout=25)
    out = (data or {}).get("stdout") or ""
    err = (data or {}).get("stderr") or ""
    parts = []
    if out.strip():
        parts.append(out.rstrip())
    if err.strip():
        parts.append("--- stderr ---\n" + err.rstrip())
    return "\n".join(parts) if parts else "(no output yet)"


def delete_instance_dir(instance_id: str) -> None:
    paths = instance_paths(instance_id)
    try:
        run_ps(f"Remove-Item -LiteralPath {ps_quote(paths['dir'])} -Recurse -Force -ErrorAction SilentlyContinue; Write-Output 'ok'", timeout=20)
    except Exception:
        pass


def create_subsystem_dir(subsystem_id: str) -> str:
    path = SUBSYSTEM_ROOT + "\\" + subsystem_id
    ps_json(
        f"New-Item -ItemType Directory -Force -Path {ps_quote(path)} | Out-Null; @{{ path = {ps_quote(path)} }} | ConvertTo-Json -Compress",
        timeout=15,
    )
    return path


def remove_subsystem_dir(subsystem_id: str) -> None:
    path = SUBSYSTEM_ROOT + "\\" + subsystem_id
    try:
        run_ps(f"Remove-Item -LiteralPath {ps_quote(path)} -Recurse -Force -ErrorAction SilentlyContinue; Write-Output 'ok'", timeout=20)
    except Exception:
        pass


def create_volume_dir(volume_id: str) -> str:
    path = VOLUME_ROOT + "\\" + volume_id
    ps_json(
        f"New-Item -ItemType Directory -Force -Path {ps_quote(path)} | Out-Null; @{{ path = {ps_quote(path)} }} | ConvertTo-Json -Compress",
        timeout=15,
    )
    return path


def remove_volume_dir(volume_id: str) -> None:
    path = VOLUME_ROOT + "\\" + volume_id
    try:
        run_ps(f"Remove-Item -LiteralPath {ps_quote(path)} -Recurse -Force -ErrorAction SilentlyContinue; Write-Output 'ok'", timeout=20)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Line-mode PowerShell execution for the web terminal
# ---------------------------------------------------------------------------

def exec_command(command: str, cwd: str, timeout: int = 45) -> dict:
    """Execute a PowerShell command. Returns {output, cwd, exit_code}."""
    cwd_q = ps_quote(cwd)
    # cd is handled by the caller for persistence; everything else runs here.
    script = f"""
Set-Location -LiteralPath {cwd_q}
$global:LASTEXITCODE = 0
$__result = & {{
{command}
}}
if ($null -ne $__result) {{ $__result | Out-String -Stream | ForEach-Object {{ $_ }} }}
$__code = 0
if ($null -ne $LASTEXITCODE) {{ $__code = [int]$LASTEXITCODE }}
@{{
  output = ((@($__result) | Out-String).TrimEnd());
  cwd = (Get-Location).Path;
  exit_code = $__code
}} | ConvertTo-Json -Compress
"""
    proc = run_ps(script, timeout=timeout, strict=False)
    out = proc.stdout or ""
    err = proc.stderr or ""
    # Under -NonInteractive, PowerShell may emit CLIXML for error streams; strip it best-effort.
    err = _decode_clixml(err)
    combined = "\n".join(x for x in (out.strip(), err.strip()) if x)
    parsed = None
    if out.strip():
        try:
            parsed = json.loads(out.strip().splitlines()[-1])
        except Exception:
            parsed = None
    if parsed:
        output = parsed.get("output") or ""
        if err.strip() and err.strip() not in output:
            output = (output + "\n" + err.strip()).strip()
        return {"output": output, "cwd": parsed.get("cwd") or cwd, "exit_code": parsed.get("exit_code", 0)}
    return {"output": combined, "cwd": cwd, "exit_code": proc.returncode}


def change_dir(target: str, cwd: str) -> dict:
    script = f"""
Set-Location -LiteralPath {ps_quote(cwd)}
Set-Location -LiteralPath {ps_quote(target)} -ErrorAction Stop
(Get-Location).Path | ConvertTo-Json -Compress
"""
    new_cwd = ps_json(script, timeout=15)
    return {"cwd": str(new_cwd) if new_cwd else cwd}


_CLIXML_RE = re.compile(r"#<\s*CLIXML(.*?)</Objs>", re.S)


def _decode_clixml(text: str) -> str:
    if "#< CLIXML" not in text:
        return text
    # Very small CLIXML decoder: pull <S S="Error">…</S> fragments.
    import html
    parts = re.findall(r'<S S="Error">(.*?)</S>', text)
    if not parts:
        return _CLIXML_RE.sub("", text).strip()
    decoded = html.unescape("".join(parts)).replace("_x000D__x000A_", "\n").replace("_x000A_", "\n")
    return decoded.strip()
