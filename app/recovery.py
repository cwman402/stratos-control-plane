"""Native Stratos boot recovery and desired-state reconciliation.

Instances persist a ``desired_state`` (``running`` / ``stopped``). On Stratos
startup this controller:

1. Starts Windows instances marked desired=running (for example Tele2Drive).
2. Waits for any Windows drive letters required by shared-drive volumes.
3. Mounts those drives into WSL, restarts running Linux containers on them so
   their bind mounts point at the real drive (Docker may have auto-started them
   before the drive existed), and starts other desired-running instances.

After boot it keeps reconciling every 30 seconds: crashed instances are
restarted with exponential backoff, and if a required Windows drive disappears
and comes back, WSL is remounted and drive-backed containers are rebound.
"""
from __future__ import annotations

import threading
import time
from typing import Any

from . import audit, cloud, db, windows_node as win

RECONCILE_INTERVAL = 30.0
DRIVE_WAIT_TIMEOUT = 180.0
_ACTOR = "stratos-recovery"

_lock = threading.RLock()
_started = False
_boot_done = threading.Event()
_drive_available: dict[str, bool] = {}
_failures: dict[str, tuple[int, float]] = {}
_state: dict[str, Any] = {
    "started": False,
    "phase": "starting",
    "boot_done": False,
    "boot_result": None,
    "last_reconcile": None,
    "last_reconcile_result": None,
    "last_error": None,
}


def _log(msg: str, *, status: str = "ok", target: str = "boot recovery", detail: str = "", subsystem_id: str | None = None) -> None:
    print(f"[recovery] {msg}", flush=True)
    audit.log_event("system.recover", target, status, detail or msg, subsystem_id, _ACTOR)


def status() -> dict[str, Any]:
    with _lock:
        out = dict(_state)
        out["drives"] = dict(_drive_available)
        out["retry_backoff"] = {k: {"failures": v[0], "next_attempt_in_s": max(0, round(v[1] - time.time(), 1))} for k, v in _failures.items()}
        return out


def start() -> None:
    global _started
    with _lock:
        if _started:
            return
        _started = True
        _state["started"] = True
    threading.Thread(target=_loop, name="stratos-recovery", daemon=True).start()


def _drive_letters() -> list[str]:
    letters: set[str] = set()
    try:
        rows = db.q("SELECT windows_path FROM volumes WHERE driver = 'drive'")
    except Exception:
        rows = []
    for r in rows:
        try:
            letters.add(cloud.normalize_drive_letter(str(r["windows_path"] or "T")[:1]))
        except Exception:
            continue
    return sorted(letters)


def _volume_drive_letter(volume_id: str | None) -> str | None:
    if not volume_id:
        return None
    try:
        v = db.q1("SELECT driver, windows_path FROM volumes WHERE id = ?", (volume_id,))
    except Exception:
        return None
    if not v or v["driver"] != "drive":
        return None
    try:
        return cloud.normalize_drive_letter(str(v["windows_path"] or "T")[:1])
    except Exception:
        return None


def _wait_for_drives(letters: list[str], timeout: float = DRIVE_WAIT_TIMEOUT) -> tuple[list[str], list[str]]:
    ready: list[str] = []
    pending = set(letters)
    deadline = time.time() + timeout
    while pending and time.time() < deadline:
        for letter in list(pending):
            try:
                if win.drive_available(letter):
                    pending.remove(letter)
                    ready.append(letter)
                    _drive_available[letter] = True
            except Exception:
                pass
        if pending:
            time.sleep(3)
    for letter in pending:
        _drive_available[letter] = False
    return ready, sorted(pending)


def _restart_running_on_drive(letter: str, result: dict[str, list[str]]) -> None:
    rows = db.q(
        """SELECT i.id, i.name, i.subsystem_id, i.status, i.desired_state, i.volume_id
           FROM instances i WHERE i.node = 'linux' AND i.desired_state = 'running'"""
    )
    for r in rows:
        if _volume_drive_letter(r["volume_id"]) != letter:
            continue
        if r["status"] != "running":
            continue
        try:
            cloud.instance_action(r["id"], "restart", actor=_ACTOR)
            result["restarted"].append(r["name"])
        except Exception as exc:
            result["failed"].append(f"{r['name']}: {exc}")


def _boot_recover() -> dict[str, Any]:
    result: dict[str, Any] = {"started": [], "restarted": [], "failed": [], "drives_ready": [], "drives_missing": []}
    try:
        cloud._refresh_statuses()
    except Exception:
        pass

    # 1. Start desired-running Windows instances first (e.g. Tele2Drive).
    rows = db.q("SELECT * FROM instances WHERE desired_state = 'running' ORDER BY created_at ASC")
    for r in rows:
        if r["node"] != "windows" or r["status"] == "running":
            continue
        try:
            cloud.instance_action(r["id"], "start", actor=_ACTOR)
            result["started"].append(r["name"])
        except Exception as exc:
            result["failed"].append(f"{r['name']}: {exc}")

    # 2. Wait for drive letters required by shared-drive volumes.
    letters = _drive_letters()
    if letters:
        _state["phase"] = f"waiting for drive(s) {', '.join(letters)}"
        ready, missing = _wait_for_drives(letters)
        result["drives_ready"] = ready
        result["drives_missing"] = missing

    # 3. Start or rebind desired-running Linux instances in dependency order.
    _state["phase"] = "reconciling containers"
    try:
        cloud._refresh_statuses()
    except Exception:
        pass
    rows = db.q("SELECT * FROM instances WHERE desired_state = 'running' AND node = 'linux' ORDER BY created_at ASC")
    for r in rows:
        letter = _volume_drive_letter(r["volume_id"])
        try:
            if letter:
                if letter in result["drives_missing"]:
                    raise RuntimeError(f"Windows drive {letter}: is not available on the host")
                _target, remounted = cloud.ensure_drive_mount_ex(letter)
                if r["status"] == "running":
                    # Docker may have auto-started the container before drvfs was mounted.
                    if remounted:
                        cloud.instance_action(r["id"], "restart", actor=_ACTOR)
                        result["restarted"].append(r["name"])
                else:
                    cloud.instance_action(r["id"], "start", actor=_ACTOR)
                    result["started"].append(r["name"])
            elif r["status"] != "running":
                cloud.instance_action(r["id"], "start", actor=_ACTOR)
                result["started"].append(r["name"])
        except Exception as exc:
            result["failed"].append(f"{r['name']}: {exc}")
            _failures[r["id"]] = (1, time.time() + 30)
    return result


def _reconcile() -> dict[str, Any]:
    result: dict[str, Any] = {"started": [], "restarted": [], "failed": [], "drives_ready": [], "drives_missing": []}
    letters = _drive_letters()

    # Detect drive disappearance/reappearance transitions (e.g. Tele2Drive crash + restart).
    for letter in letters:
        try:
            avail = win.drive_available(letter)
        except Exception:
            avail = False
        prev = _drive_available.get(letter)
        _drive_available[letter] = avail
        if avail:
            result["drives_ready"].append(letter)
        else:
            result["drives_missing"].append(letter)
        if avail and prev is False:
            _log(f"Windows drive {letter}: came back; remounting and rebinding containers", detail=f"drive {letter}: reappeared")
            try:
                target, remounted = cloud.ensure_drive_mount_ex(letter)
                if remounted:
                    _restart_running_on_drive(letter, result)
            except Exception as exc:
                result["failed"].append(f"drive {letter}: {exc}")

    try:
        cloud._refresh_statuses()
    except Exception:
        pass
    rows = db.q("SELECT * FROM instances WHERE desired_state = 'running' AND status != 'running' ORDER BY created_at ASC")
    now = time.time()
    for r in rows:
        iid = r["id"]
        fail_info = _failures.get(iid)
        if fail_info and now < fail_info[1]:
            continue
        letter = _volume_drive_letter(r["volume_id"]) if r["node"] == "linux" else None
        try:
            if letter:
                if not win.drive_available(letter):
                    # Drive is down; Windows instance recovery (above) is responsible for bringing it back.
                    continue
                _target, _remounted = cloud.ensure_drive_mount_ex(letter)
            cloud.instance_action(iid, "start", actor=_ACTOR)
            result["started"].append(r["name"])
            _failures.pop(iid, None)
            _log(f"auto-started {r['name']} ({iid})", target=f"{r['name']} ({iid})", detail=f"recovered desired_state=running ({r['node']})", subsystem_id=r["subsystem_id"])
        except Exception as exc:
            fails = (fail_info[0] + 1) if fail_info else 1
            delay = min(300.0, 20.0 * (2 ** (fails - 1)))
            _failures[iid] = (fails, now + delay)
            result["failed"].append(f"{r['name']}: {exc}")
            if fails == 1 or fails % 5 == 0:
                _log(f"recovery failed for {r['name']} ({iid}): {exc} (attempt {fails}, retry in {int(delay)}s)",
                     status="error", target=f"{r['name']} ({iid})", subsystem_id=r["subsystem_id"])
    return result


def _loop() -> None:
    try:
        _state["phase"] = "boot recovery"
        result = _boot_recover()
        with _lock:
            _state["boot_result"] = result
            _state["boot_done"] = True
            _state["phase"] = "steady"
            _state["last_reconcile"] = db.utcnow()
            _state["last_reconcile_result"] = result
        _boot_done.set()
        summary = f"started {len(result['started'])}, restarted {len(result['restarted'])}, failed {len(result['failed'])}"
        if result["failed"]:
            _log(f"boot recovery finished with issues: {summary}: {'; '.join(result['failed'][:5])}", status="error", detail=summary)
        else:
            _log(f"boot recovery complete: {summary}", detail=summary)
    except Exception as exc:
        _state["phase"] = "steady"
        _state["last_error"] = str(exc)
        _state["boot_done"] = True
        _boot_done.set()
        _log(f"boot recovery error: {exc}", status="error", detail=str(exc)[:500])

    while True:
        time.sleep(RECONCILE_INTERVAL)
        if not _boot_done.is_set():
            continue
        try:
            res = _reconcile()
            with _lock:
                _state["last_reconcile"] = db.utcnow()
                _state["last_reconcile_result"] = res
                _state["last_error"] = None
            if res.get("started") or res.get("restarted") or res.get("failed"):
                detail = f"started={res['started']} restarted={res['restarted']} failed={res['failed']}"
                print(f"[recovery] reconcile: {detail}", flush=True)
        except Exception as exc:
            with _lock:
                _state["last_error"] = str(exc)
            print(f"[recovery] reconcile error: {exc}", flush=True)
