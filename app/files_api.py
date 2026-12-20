"""File browser backend for Linux (user or root mode) and Windows."""
from __future__ import annotations

import base64
import json
import ntpath
import os
import posixpath
import re
import shutil
import stat
from datetime import datetime, timezone
from pathlib import Path

from . import config, root_helper, windows_node as win

TEXT_LIMIT = 512 * 1024
WRITE_LIMIT = 5 * 1024 * 1024
DOWNLOAD_LIMIT = 6 * 1024 * 1024
WINDOWS_UNREADABLE = "This file cannot be read"


class FileError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.message = message
        self.status = status


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------------------
# Path normalisation / safety
# ---------------------------------------------------------------------------

def _lin_norm(path: str) -> str:
    if not isinstance(path, str) or "\x00" in path or not path.strip():
        raise FileError("Invalid path", 400)
    p = posixpath.normpath(path)
    if not p.startswith("/"):
        raise FileError("Linux paths must be absolute (start with /)", 400)
    if p.startswith("//"):
        p = "/" + p.lstrip("/")
    return p


def _win_norm(path: str) -> str:
    if not isinstance(path, str) or "\x00" in path or not path.strip():
        raise FileError("Invalid path", 400)
    p = path.strip().replace("/", "\\")
    if not re.match(r"^[A-Za-z]:\\", p):
        raise FileError("Windows paths must be absolute (for example C:\\Users)", 400)
    p = ntpath.normpath(p)
    if re.match(r"^[A-Za-z]:$", p):
        p += "\\"
    return p


_LIN_PROTECTED = {
    "/", "/bin", "/boot", "/dev", "/etc", "/home", "/lib", "/lib32", "/lib64", "/libx32",
    "/media", "/mnt", "/opt", "/proc", "/root", "/run", "/sbin", "/srv", "/sys", "/tmp",
    "/usr", "/var",
}

_WIN_PROTECTED = {
    "c:\\windows", "c:\\program files", "c:\\program files (x86)", "c:\\programdata",
    "c:\\programdata\\stratos", "c:\\users", "c:\\",
}


def _is_protected(node: str, path: str) -> bool:
    if node == "linux":
        protected = set(_LIN_PROTECTED)
        try:
            protected.add(str(Path.home()))
            protected.add(str(Path(config.BASE_DIR).resolve()))
        except Exception:
            pass
        return path in protected
    norm = path.rstrip("\\").lower() or "c:\\"
    if re.match(r"^[a-z]:$", norm):
        norm += "\\"
    protected = set(_WIN_PROTECTED)
    try:
        protected.add(win.user_home().rstrip("\\").lower())
    except Exception:
        pass
    return norm in protected


def default_path(node: str) -> str:
    if node == "linux":
        return os.path.expanduser("~")
    return win.user_home()


def _check_node(node: str) -> None:
    if node not in ("linux", "windows"):
        raise FileError("Unknown node", 400)


# ---------------------------------------------------------------------------
# Linux user-mode operations
# ---------------------------------------------------------------------------

def _lin_parent(path: str) -> str | None:
    return None if path == "/" else posixpath.dirname(path)


def _describe_linux(path: str, entry=None) -> dict:
    name = entry.name if entry is not None else os.path.basename(path)
    full = entry.path if entry is not None else path
    st = entry.stat(follow_symlinks=False) if entry is not None else os.lstat(path)
    is_link = stat.S_ISLNK(st.st_mode)
    try:
        is_dir = entry.is_dir(follow_symlinks=True) if entry is not None else os.path.isdir(path)
    except OSError:
        is_dir = False
    kind = "symlink" if is_link else ("dir" if is_dir else "file")
    return {
        "name": name,
        "path": full,
        "is_dir": bool(is_dir),
        "size": 0 if is_dir else int(st.st_size),
        "modified": _iso(st.st_mtime),
        "kind": kind,
        "hidden": name.startswith("."),
    }


def _sort_entries(entries: list[dict]) -> list[dict]:
    entries.sort(key=lambda e: (not e["is_dir"], e["name"].lower()))
    return entries


def _lin_list(path: str) -> dict:
    if not os.path.exists(path):
        raise FileError("Folder not found", 404)
    if not os.path.isdir(path):
        raise FileError("Path is not a folder", 400)
    entries: list[dict] = []
    try:
        with os.scandir(path) as it:
            for entry in it:
                try:
                    entries.append(_describe_linux(path, entry))
                except OSError:
                    continue
    except PermissionError as exc:
        raise FileError(f"Permission denied: {path}", 403) from exc
    except OSError as exc:
        raise FileError(str(exc), 400) from exc
    return {"node": "linux", "path": path, "parent": _lin_parent(path), "entries": _sort_entries(entries), "root_mode": False}


def _lin_read(path: str, limit: int) -> tuple[bytes, int, bool]:
    try:
        st = os.stat(path)
    except FileNotFoundError as exc:
        raise FileError("File not found", 404) from exc
    except PermissionError as exc:
        raise FileError("Permission denied", 403) from exc
    if stat.S_ISDIR(st.st_mode):
        raise FileError("Path is a folder", 400)
    try:
        with open(path, "rb") as fh:
            data = fh.read(limit + 1)
    except PermissionError as exc:
        raise FileError("Permission denied. Try root mode.", 403) from exc
    except OSError as exc:
        raise FileError(str(exc), 400) from exc
    truncated = len(data) > limit
    return data[:limit], int(st.st_size), truncated


def _lin_write(path: str, data: bytes) -> dict:
    if len(data) > WRITE_LIMIT:
        raise FileError("File is too large (5 MB limit)", 413)
    if os.path.isdir(path):
        raise FileError("Path is a folder", 400)
    parent = posixpath.dirname(path)
    if not os.path.isdir(parent):
        raise FileError("Parent folder does not exist", 404)
    try:
        with open(path, "wb") as fh:
            fh.write(data)
    except PermissionError as exc:
        raise FileError("Permission denied. Enable root mode to write here.", 403) from exc
    except OSError as exc:
        raise FileError(str(exc), 400) from exc
    return {"ok": True, "path": path, "size": len(data)}


def _lin_mkdir(path: str) -> dict:
    if os.path.exists(path):
        raise FileError("A file or folder with that name already exists", 409)
    try:
        os.mkdir(path)
    except PermissionError as exc:
        raise FileError("Permission denied. Enable root mode to create this folder.", 403) from exc
    except FileNotFoundError as exc:
        raise FileError("Parent folder does not exist", 404) from exc
    except OSError as exc:
        raise FileError(str(exc), 400) from exc
    return {"ok": True, "path": path}


def _lin_delete(path: str, recursive: bool) -> dict:
    try:
        st = os.lstat(path)
    except FileNotFoundError as exc:
        raise FileError("File or folder not found", 404) from exc
    try:
        if stat.S_ISDIR(st.st_mode) and not stat.S_ISLNK(st.st_mode):
            if recursive:
                shutil.rmtree(path)
            else:
                try:
                    os.rmdir(path)
                except OSError as exc:
                    raise FileError("Folder is not empty. Delete it recursively to remove everything inside.", 409) from exc
        else:
            os.remove(path)
    except PermissionError as exc:
        raise FileError("Permission denied. Enable root mode to delete this.", 403) from exc
    except FileError:
        raise
    except OSError as exc:
        raise FileError(str(exc), 400) from exc
    return {"ok": True}


# ---------------------------------------------------------------------------
# Linux root-mode script (runs inside host mount namespace as uid 0)
# ---------------------------------------------------------------------------

ROOT_FILE_SCRIPT = r'''
import base64, json, os, posixpath, shutil, stat, sys
from datetime import datetime, timezone

def iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')

def out(obj):
    print(json.dumps(obj))
    sys.exit(0)

def fail(msg, status=400):
    out({'ok': False, 'status': status, 'error': msg})

TEXT_LIMIT = 512 * 1024
DOWNLOAD_LIMIT = 6 * 1024 * 1024

try:
    req = json.loads(sys.stdin.read() or '{}')
    op = req.get('op')
    path = req.get('path')
    if not isinstance(path, str) or not path.startswith('/'):
        fail('Path must be absolute', 400)
    if op == 'list':
        entries = []
        with os.scandir(path) as it:
            for e in it:
                try:
                    st = e.stat(follow_symlinks=False)
                    is_link = stat.S_ISLNK(st.st_mode)
                    is_dir = e.is_dir(follow_symlinks=True)
                    entries.append({
                        'name': e.name, 'path': e.path, 'is_dir': bool(is_dir),
                        'size': 0 if is_dir else int(st.st_size),
                        'modified': iso(st.st_mtime),
                        'kind': 'symlink' if is_link else ('dir' if is_dir else 'file'),
                        'hidden': e.name.startswith('.'),
                    })
                except OSError:
                    continue
        out({'ok': True, 'entries': entries, 'path': path})
    elif op in ('read', 'download'):
        limit = TEXT_LIMIT if op == 'read' else DOWNLOAD_LIMIT
        st = os.stat(path)
        if stat.S_ISDIR(st.st_mode):
            fail('Path is a folder', 400)
        with open(path, 'rb') as f:
            data = f.read(limit + 1)
        truncated = len(data) > limit
        data = data[:limit]
        if op == 'read':
            if b'\x00' in data:
                fail('Binary file. Download it instead.', 415)
            out({'ok': True, 'content': data.decode('utf-8', errors='replace'), 'size': int(st.st_size), 'truncated': truncated})
        else:
            out({'ok': True, 'b64': base64.b64encode(data).decode('ascii'), 'size': int(st.st_size), 'truncated': truncated})
    elif op == 'write':
        if os.path.isdir(path):
            fail('Path is a folder', 400)
        if not os.path.isdir(os.path.dirname(path)):
            fail('Parent folder does not exist', 404)
        data = base64.b64decode(req.get('b64', ''))
        with open(path, 'wb') as f:
            f.write(data)
        try:
            os.chmod(path, 0o644)
        except OSError:
            pass
        out({'ok': True, 'size': len(data)})
    elif op == 'mkdir':
        if os.path.lexists(path):
            fail('A file or folder with that name already exists', 409)
        os.mkdir(path)
        out({'ok': True})
    elif op == 'delete':
        st = os.lstat(path)
        if stat.S_ISDIR(st.st_mode) and not stat.S_ISLNK(st.st_mode):
            if req.get('recursive'):
                shutil.rmtree(path)
            else:
                try:
                    os.rmdir(path)
                except OSError:
                    fail('Folder is not empty. Delete it recursively to remove everything inside.', 409)
        else:
            os.remove(path)
        out({'ok': True})
    else:
        fail('Unknown operation', 400)
except FileNotFoundError:
    fail('File or folder not found', 404)
except PermissionError as e:
    fail('Permission denied: ' + str(e), 403)
except IsADirectoryError:
    fail('Path is a folder', 400)
except OSError as e:
    fail(str(e), 400)
except Exception as e:
    fail(str(e), 400)
'''


def _root_op(payload: dict, timeout: int = 30) -> dict:
    try:
        raw = root_helper.run_root_python(ROOT_FILE_SCRIPT, payload, timeout=timeout)
    except root_helper.RootHelperError as exc:
        raise FileError(str(exc), 500) from exc
    try:
        res = json.loads((raw or "").strip().splitlines()[-1])
    except Exception as exc:
        raise FileError("Root helper returned an unexpected response", 500) from exc
    if not res.get("ok"):
        raise FileError(str(res.get("error") or "Operation failed"), int(res.get("status") or 400))
    return res


def _root_list(path: str) -> dict:
    res = _root_op({"op": "list", "path": path})
    entries = _sort_entries(res.get("entries") or [])
    return {"node": "linux", "path": res.get("path", path), "parent": _lin_parent(path), "entries": entries, "root_mode": True}


# ---------------------------------------------------------------------------
# Windows operations
# ---------------------------------------------------------------------------

def _win_file_error(exc: Exception) -> FileError:
    msg = str(exc)
    low = msg.lower()
    if "cannot find path" in low or "could not find" in low or "does not exist" in low or "not found" in low:
        return FileError("File or folder not found", 404)
    if "access is denied" in low or "access to the path" in low or "unauthorizedaccess" in low:
        return FileError("Access denied by Windows", 403)
    if "already exists" in low:
        return FileError("A file or folder with that name already exists", 409)
    if "not empty" in low:
        return FileError("Folder is not empty. Delete it recursively to remove everything inside.", 409)
    if "is a folder" in low or "folder" in low and "container" in low:
        return FileError("Path is a folder", 400)
    return FileError(msg[:500] or "Windows file operation failed", 400)


def _win_parent(path: str) -> str | None:
    parent = ntpath.dirname(path)
    if parent == path or parent == "":
        return None
    return parent


def _win_list(path: str) -> dict:
    script = f"""
$p = {win.ps_quote(path)}
$resolved = (Resolve-Path -LiteralPath $p -ErrorAction Stop).Path
$items = @(Get-ChildItem -LiteralPath $p -Force -ErrorAction Stop | ForEach-Object {{
  $isDir = [bool]$_.PSIsContainer
  $size = 0
  if (-not $isDir) {{ $size = [int64]$_.Length }}
  $kind = 'file'
  if ($isDir) {{ $kind = 'dir' }} elseif ($_.LinkType) {{ $kind = 'symlink' }}
  $hidden = [bool]($_.Attributes -band [IO.FileAttributes]::Hidden)
  @{{ name = [string]$_.Name; path = [string]$_.FullName; is_dir = $isDir; size = $size; modified = $_.LastWriteTimeUtc.ToString('yyyy-MM-ddTHH:mm:ssZ'); kind = $kind; hidden = ($hidden -or $_.Name.StartsWith('.')) }}
}})
@{{ path = [string]$resolved; entries = $items }} | ConvertTo-Json -Depth 4 -Compress
"""
    try:
        res = win.ps_json(script, timeout=30)
    except Exception as exc:
        raise _win_file_error(exc) from exc
    entries = []
    for item in (res or {}).get("entries") or []:
        if isinstance(item, dict):
            entries.append({
                "name": str(item.get("name", "")),
                "path": str(item.get("path", "")),
                "is_dir": bool(item.get("is_dir")),
                "size": int(item.get("size") or 0),
                "modified": str(item.get("modified") or ""),
                "kind": str(item.get("kind") or "file"),
                "hidden": bool(item.get("hidden")),
            })
    real_path = str((res or {}).get("path") or path)
    return {"node": "windows", "path": real_path, "parent": _win_parent(real_path), "entries": _sort_entries(entries), "root_mode": True}


def _win_read(path: str, limit: int) -> tuple[bytes, int, bool]:
    script = f"""
$p = {win.ps_quote(path)}
$fi = Get-Item -LiteralPath $p -Force -ErrorAction Stop
if ($fi.PSIsContainer) {{ throw 'Path is a folder' }}
$len = [int64]$fi.Length
$count = [int][Math]::Min($len, [int64]({limit + 1}))
$buf = New-Object byte[] $count
$read = 0
if ($count -gt 0) {{
  $fs = [IO.File]::Open($p, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::ReadWrite)
  try {{
    while ($read -lt $count) {{
      $n = $fs.Read($buf, $read, $count - $read)
      if ($n -le 0) {{ break }}
      $read += $n
    }}
  }} finally {{ $fs.Close() }}
}}
if ($count -eq 0) {{ $buf = New-Object byte[] 0 }}
elseif ($read -lt $count) {{ $buf = $buf[0..($read - 1)] }}
else {{ $buf = $buf[0..($count - 1)] }}
@{{ size = $len; b64 = [Convert]::ToBase64String($buf); truncated = ($len -gt {limit}) }} | ConvertTo-Json -Compress
"""
    try:
        res = win.ps_json(script, timeout=40)
    except Exception as exc:
        raise _win_file_error(exc) from exc
    data = base64.b64decode((res or {}).get("b64") or "")
    return data, int((res or {}).get("size") or len(data)), bool((res or {}).get("truncated"))


def _win_write(path: str, data: bytes) -> dict:
    if len(data) > WRITE_LIMIT:
        raise FileError("File is too large (5 MB limit)", 413)
    b64 = base64.b64encode(data).decode("ascii")
    script = f"""
$p = {win.ps_quote(path)}
$b64 = [Console]::In.ReadToEnd()
$bytes = [Convert]::FromBase64String($b64.Trim())
if (Test-Path -LiteralPath $p -PathType Container) {{ throw 'Path is a folder' }}
$parent = [IO.Path]::GetDirectoryName($p)
if ($parent -and -not (Test-Path -LiteralPath $parent -PathType Container)) {{ throw 'Parent folder does not exist' }}
[IO.File]::WriteAllBytes($p, $bytes)
@{{ ok = $true; size = $bytes.Length }} | ConvertTo-Json -Compress
"""
    try:
        proc = win.run_ps(script, timeout=60, input_text=b64)
        if proc.returncode != 0:
            raise RuntimeError(win._clean_ps_error(proc.stderr or proc.stdout or ""))
    except Exception as exc:
        raise _win_file_error(exc) from exc
    return {"ok": True, "path": path, "size": len(data)}


def _win_mkdir(path: str) -> dict:
    script = f"""
$p = {win.ps_quote(path)}
if (Test-Path -LiteralPath $p) {{ throw 'A file or folder with that name already exists' }}
$parent = [IO.Path]::GetDirectoryName($p)
if ($parent -and -not (Test-Path -LiteralPath $parent -PathType Container)) {{ throw 'Parent folder does not exist' }}
New-Item -ItemType Directory -Path $p -ErrorAction Stop | Out-Null
@{{ ok = $true }} | ConvertTo-Json -Compress
"""
    try:
        win.ps_json(script, timeout=25)
    except Exception as exc:
        raise _win_file_error(exc) from exc
    return {"ok": True, "path": path}


def _win_delete(path: str, recursive: bool) -> dict:
    rec = "$true" if recursive else "$false"
    script = f"""
$p = {win.ps_quote(path)}
if (-not (Test-Path -LiteralPath $p)) {{ throw 'File or folder not found' }}
$item = Get-Item -LiteralPath $p -Force -ErrorAction Stop
if ($item.PSIsContainer) {{
  if ({rec}) {{ Remove-Item -LiteralPath $p -Recurse -Force -ErrorAction Stop }}
  else {{
    $children = @(Get-ChildItem -LiteralPath $p -Force -ErrorAction SilentlyContinue)
    if ($children.Count -gt 0) {{ throw 'Folder is not empty' }}
    Remove-Item -LiteralPath $p -Force -ErrorAction Stop
  }}
}} else {{ Remove-Item -LiteralPath $p -Force -ErrorAction Stop }}
@{{ ok = $true }} | ConvertTo-Json -Compress
"""
    try:
        win.ps_json(script, timeout=40)
    except Exception as exc:
        raise _win_file_error(exc) from exc
    return {"ok": True}


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def list_dir(node: str, path: str, root: bool = False) -> dict:
    _check_node(node)
    if node == "linux":
        p = _lin_norm(path)
        if root:
            return _root_list(p)
        return _lin_list(p)
    p = _win_norm(path)
    return _win_list(p)


def read_text(node: str, path: str, root: bool = False) -> dict:
    _check_node(node)
    if node == "linux":
        p = _lin_norm(path)
        if root:
            res = _root_op({"op": "read", "path": p})
            return {"node": node, "path": p, "content": res.get("content", ""), "size": int(res.get("size") or 0), "truncated": bool(res.get("truncated"))}
        data, size, truncated = _lin_read(p, TEXT_LIMIT)
        if b"\x00" in data:
            raise FileError("Binary file. Download it instead.", 415)
        return {"node": node, "path": p, "content": data.decode("utf-8", errors="replace"), "size": size, "truncated": truncated}
    p = _win_norm(path)
    data, size, truncated = _win_read(p, TEXT_LIMIT)
    if b"\x00" in data:
        raise FileError("Binary file. Download it instead.", 415)
    return {"node": node, "path": p, "content": data.decode("utf-8", errors="replace"), "size": size, "truncated": truncated}


def read_download(node: str, path: str, root: bool = False) -> tuple[bytes, int]:
    _check_node(node)
    if node == "linux":
        p = _lin_norm(path)
        if root:
            res = _root_op({"op": "download", "path": p}, timeout=45)
            data = base64.b64decode(res.get("b64") or "")
            if res.get("truncated"):
                raise FileError("File is larger than the 6 MB download limit", 413)
            return data, int(res.get("size") or len(data))
        data, size, truncated = _lin_read(p, DOWNLOAD_LIMIT)
        if truncated:
            raise FileError("File is larger than the 6 MB download limit", 413)
        return data, size
    p = _win_norm(path)
    data, size, truncated = _win_read(p, DOWNLOAD_LIMIT)
    if truncated:
        raise FileError("File is larger than the 6 MB download limit", 413)
    return data, size


def write_bytes(node: str, path: str, data: bytes, root: bool = False) -> dict:
    _check_node(node)
    if len(data) > WRITE_LIMIT:
        raise FileError("File is too large (5 MB limit)", 413)
    if node == "linux":
        p = _lin_norm(path)
        if root:
            return _root_op({"op": "write", "path": p, "b64": base64.b64encode(data).decode("ascii")})
        return _lin_write(p, data)
    p = _win_norm(path)
    return _win_write(p, data)


def make_dir(node: str, path: str, root: bool = False) -> dict:
    _check_node(node)
    if node == "linux":
        p = _lin_norm(path)
        if root:
            return _root_op({"op": "mkdir", "path": p})
        return _lin_mkdir(p)
    p = _win_norm(path)
    return _win_mkdir(p)


def delete_path(node: str, path: str, recursive: bool = False, root: bool = False) -> dict:
    _check_node(node)
    p = _lin_norm(path) if node == "linux" else _win_norm(path)
    if _is_protected(node, p):
        raise FileError("This system path is protected from deletion", 403)
    if node == "linux":
        if root:
            return _root_op({"op": "delete", "path": p, "recursive": bool(recursive)})
        return _lin_delete(p, recursive)
    return _win_delete(p, recursive)
