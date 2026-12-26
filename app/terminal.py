"""WebSocket terminals: a real PTY bash on Linux and line-mode PowerShell on Windows."""
from __future__ import annotations

import asyncio
import fcntl
import json
import os
import pty
import re
import shutil
import signal
import struct
import termios
from typing import Any

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from . import auth, config, db, root_helper, windows_node as win

router = APIRouter()


def _clamp(v: Any, lo: int, hi: int, default: int) -> int:
    try:
        n = int(v)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


async def _send(ws: WebSocket, payload: dict) -> bool:
    try:
        await ws.send_text(json.dumps(payload))
        return True
    except Exception:
        return False


@router.websocket("/ws/terminal")
async def terminal_ws(ws: WebSocket) -> None:
    await ws.accept()
    user = auth.ws_user(ws, ws.query_params.get("token"))
    if not user:
        await _send(ws, {"type": "error", "message": "Not authenticated. Sign in again.", "code": 401})
        try:
            await ws.close(code=4401)
        except Exception:
            pass
        return
    node = (ws.query_params.get("node") or "linux").lower()
    root = (ws.query_params.get("root") or "0").lower() in ("1", "true", "yes")
    instance = (ws.query_params.get("instance") or "").strip()
    cols = _clamp(ws.query_params.get("cols"), 20, 400, 120)
    rows = _clamp(ws.query_params.get("rows"), 5, 200, 36)
    try:
        if node == "windows":
            await _windows_terminal(ws, cols, rows)
        elif node == "linux":
            await _linux_terminal(ws, cols, rows, root, instance)
        else:
            await _send(ws, {"type": "error", "message": "Unknown node"})
            await ws.close()
    except WebSocketDisconnect:
        pass
    except Exception as exc:  # pragma: no cover - defensive socket handling
        try:
            await _send(ws, {"type": "error", "message": f"Terminal error: {exc}"})
            await ws.close(code=1011)
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Linux PTY terminal
# ---------------------------------------------------------------------------

async def _linux_terminal(ws: WebSocket, cols: int, rows: int, root: bool, instance_id: str = "") -> None:
    loop = asyncio.get_running_loop()
    instance_row = None
    if instance_id and not root:
        instance_row = db.q1("SELECT id, name, node, container_id, status FROM instances WHERE id = ?", (instance_id,))
        if not instance_row:
            await _send(ws, {"type": "error", "message": "Instance not found"})
            await ws.close()
            return
        if instance_row["node"] != "linux" or not instance_row["container_id"]:
            await _send(ws, {"type": "error", "message": "This instance has no container shell"})
            await ws.close()
            return
        if instance_row["status"] != "running":
            await _send(ws, {"type": "output", "data": f"Instance '{instance_row['name']}' is not running. Start it first, then open the terminal again.\r\n"})
            await _send(ws, {"type": "exit", "code": 1})
            return
        docker_bin = shutil.which("docker") or "docker"
        argv = [docker_bin, "exec", "-it", str(instance_row["container_id"]), "sh"]
    elif root:
        if not root_helper.available():
            await _send(ws, {"type": "output", "data": "Root shell is unavailable: docker was not found.\r\n"})
            await _send(ws, {"type": "exit", "code": 127})
            return
        argv = root_helper.terminal_argv()
    else:
        shell = "/bin/bash" if os.path.exists("/bin/bash") else "/bin/sh"
        argv = [shell, "-l"]

    env = os.environ.copy()
    env.update({"TERM": "xterm-256color", "COLORTERM": "truecolor", "LANG": env.get("LANG") or "C.UTF-8"})
    if root:
        env["TERM"] = "xterm-256color"

    pid, fd = pty.fork()
    if pid == 0:
        # Child: become the shell (or the docker client for a root shell / container shell).
        try:
            os.execvpe(argv[0], argv, env)
        except Exception:
            os._exit(127)

    def set_winsize(c: int, r: int) -> None:
        try:
            fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", r, c, 0, 0))
        except OSError:
            pass

    set_winsize(cols, rows)
    queue: asyncio.Queue[str | None] = asyncio.Queue()

    def on_readable() -> None:
        try:
            data = os.read(fd, 16384)
        except OSError:
            data = b""
        if not data:
            try:
                loop.remove_reader(fd)
            except Exception:
                pass
            queue.put_nowait(None)
        else:
            queue.put_nowait(data.decode("utf-8", errors="replace"))

    loop.add_reader(fd, on_readable)

    if instance_row is not None:
        await _send(ws, {"type": "output", "data": f"\x1b[38;2;94;234;212m[Stratos]\x1b[0m Shell inside container '{instance_row['name']}' ({instance_row['id']}). Type exit to close.\r\n"})
    if root:
        await _send(ws, {"type": "output", "data": "\x1b[38;2;251;191;36m[Stratos]\x1b[0m Root shell on the Linux host via privileged helper. This shell has unrestricted access.\r\n"})

    async def reader() -> None:
        while True:
            data = await queue.get()
            if data is None:
                break
            if not await _send(ws, {"type": "output", "data": data}):
                return
        # Reap the child and tell the browser.
        code = await asyncio.to_thread(_reap, pid)
        await _send(ws, {"type": "exit", "code": code})

    async def receiver() -> None:
        while True:
            raw = await ws.receive_text()
            try:
                msg = json.loads(raw)
            except Exception:
                continue
            mtype = msg.get("type")
            if mtype == "input":
                data = msg.get("data") or ""
                if data:
                    try:
                        os.write(fd, data.encode("utf-8"))
                    except OSError:
                        return
            elif mtype == "resize":
                set_winsize(_clamp(msg.get("cols"), 20, 400, cols), _clamp(msg.get("rows"), 5, 200, rows))

    reader_task = asyncio.create_task(reader())
    receiver_task = asyncio.create_task(receiver())
    try:
        done, pending = await asyncio.wait({reader_task, receiver_task}, return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        for task in done:
            try:
                task.result()
            except (WebSocketDisconnect, asyncio.CancelledError, RuntimeError):
                pass
    finally:
        try:
            loop.remove_reader(fd)
        except Exception:
            pass
        try:
            os.close(fd)
        except OSError:
            pass
        # Hang up the child if it is still alive (closing the PTY usually does it).
        try:
            wpid, _ = os.waitpid(pid, os.WNOHANG)
            if wpid == 0:
                os.kill(pid, signal.SIGHUP)
                await asyncio.sleep(0.15)
                wpid, _ = os.waitpid(pid, os.WNOHANG)
                if wpid == 0:
                    os.kill(pid, signal.SIGTERM)
                    await asyncio.sleep(0.15)
                    wpid, _ = os.waitpid(pid, os.WNOHANG)
                    if wpid == 0:
                        os.kill(pid, signal.SIGKILL)
                        os.waitpid(pid, 0)
        except (ProcessLookupError, ChildProcessError, OSError):
            pass


def _reap(pid: int) -> int:
    try:
        _, status = os.waitpid(pid, 0)
        if os.WIFEXITED(status):
            return os.WEXITSTATUS(status)
        if os.WIFSIGNALED(status):
            return 128 + os.WTERMSIG(status)
        return 0
    except (ChildProcessError, OSError):
        return 0


# ---------------------------------------------------------------------------
# Windows line-mode terminal
# ---------------------------------------------------------------------------

async def _windows_terminal(ws: WebSocket, cols: int, rows: int) -> None:
    if not win.available():
        await _send(ws, {"type": "output", "data": "Windows host is unavailable (powershell.exe not reachable).\r\n"})
        await _send(ws, {"type": "exit", "code": 127})
        return
    try:
        home = win.user_home()
        host = "Windows"
        try:
            host = str(win.metrics().get("hostname") or "Windows")
        except Exception:
            pass
    except Exception as exc:
        await _send(ws, {"type": "output", "data": f"Could not reach the Windows host: {exc}\r\n"})
        await _send(ws, {"type": "exit", "code": 1})
        return

    cwd = home
    buf = ""

    async def out(text: str) -> bool:
        if not text:
            return True
        return await _send(ws, {"type": "output", "data": text})

    def prompt_text() -> str:
        return f"\x1b[38;2;125;211;252mPS {cwd}>\x1b[0m "

    await out(
        "\x1b[38;2;125;211;252m[Stratos]\x1b[0m Windows PowerShell · " + host + "\r\n"
        "Line-mode session on the Windows host. Type commands and press Enter. Use `cd` to change folder, `exit` to close.\r\n\r\n"
    )
    await out(prompt_text())

    while True:
        try:
            raw = await ws.receive_text()
        except WebSocketDisconnect:
            return
        try:
            msg = json.loads(raw)
        except Exception:
            continue
        if msg.get("type") != "input":
            continue
        data = msg.get("data") or ""
        i = 0
        while i < len(data):
            ch = data[i]
            i += 1
            if ch in ("\r", "\n"):
                if ch == "\r" and i < len(data) and data[i] == "\n":
                    i += 1
                await out("\r\n")
                line = buf.strip()
                buf = ""
                if not line:
                    await out(prompt_text())
                    continue
                low = line.lower()
                if low in ("exit", "quit"):
                    await out("Closing Windows session.\r\n")
                    await _send(ws, {"type": "exit", "code": 0})
                    return
                if low in ("clear", "cls"):
                    await out("\x1b[2J\x1b[H")
                    await out(prompt_text())
                    continue
                cd_match = re.match(r"^cd(?:\s+(.*))?$", line, re.IGNORECASE)
                if cd_match:
                    target = (cd_match.group(1) or "").strip()
                    if target.lower() in ("/", "\\"):
                        target = "C:\\"
                    if target.startswith('"') and target.endswith('"') and len(target) >= 2:
                        target = target[1:-1]
                    if not target:
                        target = "~"
                    try:
                        res = await asyncio.to_thread(win.change_dir, target, cwd)
                        cwd = res.get("cwd") or cwd
                    except Exception as exc:
                        await out(f"\x1b[31m{_one_line(str(exc))}\x1b[0m\r\n")
                    await out(prompt_text())
                    continue
                # Regular command.
                try:
                    res = await asyncio.to_thread(win.exec_command, line, cwd, 45)
                    output = (res.get("output") or "").replace("\r\n", "\n").replace("\n", "\r\n")
                    if output:
                        if not output.endswith("\r\n"):
                            output += "\r\n"
                        await out(output)
                    if res.get("cwd"):
                        cwd = res["cwd"]
                except Exception as exc:
                    await out(f"\x1b[31m{_one_line(str(exc))}\x1b[0m\r\n")
                await out(prompt_text())
            elif ch in ("\x7f", "\b"):
                if buf:
                    buf = buf[:-1]
                    await out("\b \b")
            elif ch == "\x03":
                buf = ""
                await out("^C\r\n" + prompt_text())
            elif ch == "\x0c":
                await out("\x1b[2J\x1b[H" + prompt_text() + buf)
            elif ch == "\x15":
                buf = ""
                await out("\r\x1b[K" + prompt_text())
            elif ch == "\t":
                # No PSReadLine in line mode; insert a space instead of a tab.
                buf += "    "
                await out("    ")
            elif ch >= " ":
                buf += ch
                await out(ch)


def _one_line(text: str) -> str:
    return " ".join(str(text).replace("\r", " ").replace("\n", " ").split())[:400]
