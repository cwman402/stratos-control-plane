"""Privileged Linux helper.

Stratos runs as an unprivileged user that is a member of the ``docker`` group.
Docker group membership is root-equivalent on the host, so for operations that
explicitly need root (root shell, systemd unit control, root file access) we
run a short-lived privileged container and enter the host namespaces with
``nsenter``. This keeps the main control-plane process unprivileged while still
providing the "full access" mode the operator asked for.
"""
from __future__ import annotations

import base64
import json
import shutil
import subprocess
from typing import Any

ROOT_IMAGE = "alpine:3.20"
NSENTER = ["nsenter", "-t", "1", "-m", "-u", "-i", "-n", "-p", "--"]


class RootHelperError(RuntimeError):
    pass


def available() -> bool:
    return shutil.which("docker") is not None


def _base_docker_args(interactive: bool = False) -> list[str]:
    args = ["docker", "run", "--rm"]
    if interactive:
        args.append("-i")
    args += ["--privileged", "--pid=host", "--net=host", ROOT_IMAGE]
    return args


def run_root_python(code: str, payload: dict[str, Any] | None = None, timeout: int = 30) -> str:
    """Execute Python source on the host as root. Returns stdout."""
    cmd = _base_docker_args(interactive=True) + NSENTER + ["/usr/bin/python3", "-c", code]
    stdin = json.dumps(payload if payload is not None else {}).encode("utf-8")
    try:
        proc = subprocess.run(cmd, input=stdin, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise RootHelperError("Root helper timed out") from exc
    except FileNotFoundError as exc:
        raise RootHelperError("Docker is not available for the root helper") from exc
    except Exception as exc:
        raise RootHelperError(f"Root helper failed: {exc}") from exc
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace").strip()
        raise RootHelperError(_clean_docker_error(err) or f"Root helper exited with code {proc.returncode}")
    return proc.stdout.decode("utf-8", errors="replace")


def run_root_script(script: str, timeout: int = 30) -> subprocess.CompletedProcess[str]:
    """Run a shell script on the host as root."""
    cmd = _base_docker_args() + NSENTER + ["/bin/sh", "-c", script]
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, encoding="utf-8", errors="replace")
    except subprocess.TimeoutExpired as exc:
        raise RootHelperError("Root helper timed out") from exc
    except FileNotFoundError as exc:
        raise RootHelperError("Docker is not available for the root helper") from exc


def run_root_argv(argv: list[str], timeout: int = 30) -> subprocess.CompletedProcess[str]:
    """Run an argv on the host as root without a shell."""
    cmd = _base_docker_args() + NSENTER + argv
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, encoding="utf-8", errors="replace")
    except subprocess.TimeoutExpired as exc:
        raise RootHelperError("Root helper timed out") from exc
    except FileNotFoundError as exc:
        raise RootHelperError("Docker is not available for the root helper") from exc


def terminal_argv() -> list[str]:
    """argv for an interactive root bash shell on the host (runs on a PTY)."""
    return [
        "docker", "run", "--rm", "-it",
        "--privileged", "--pid=host", "--net=host",
        ROOT_IMAGE, *NSENTER, "/bin/bash", "-l",
    ]


def encode_powershell(script: str) -> str:
    """Utility also used for passing scripts safely (not root-specific)."""
    return base64.b64encode(script.encode("utf-16le")).decode("ascii")


def _clean_docker_error(err: str) -> str:
    lines = [ln for ln in err.splitlines() if not ln.startswith("Unable to find image") and not ln.startswith("Pulling from")]
    return "\n".join(lines[-12:]).strip()
