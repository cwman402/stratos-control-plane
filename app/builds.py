"""Git-backed Dockerfile builds and deployment pipelines."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import posixpath
import re
import secrets
import shutil
import subprocess
import threading
import time
from datetime import datetime
from typing import Any
from urllib.parse import urlparse

from . import alerts, audit, blueprints, config, crypto, db, logs_store

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,28}[a-z0-9]$")
REF_RE = re.compile(r"^[A-Za-z0-9._/-]{1,100}$")
PLACEHOLDER_RE = re.compile(r"^\{\{build:([a-z0-9][a-z0-9-]{0,28}[a-z0-9])\}\}$")
_lock = threading.RLock()
_active: set[str] = set()


class BuildError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.message = message
        self.status = status


def _id() -> str:
    return "bld-" + secrets.token_hex(4)


def _now() -> str:
    return db.utcnow()


def _validate_name(value: Any) -> str:
    name = str(value or "").strip().lower()
    if not NAME_RE.match(name):
        raise BuildError("Build name must be 2–30 lowercase letters, numbers or hyphens, starting and ending with a letter or number", 422)
    return name


def _validate_repo(value: Any) -> str:
    url = str(value or "").strip()
    if not url or len(url) > 500 or any(ord(c) < 33 for c in url) or url.startswith("-"):
        raise BuildError("A valid Git repository URL or file:// path is required", 422)
    p = urlparse(url)
    ok = False
    if p.scheme in ("https", "http", "ssh", "file"):
        ok = bool(p.netloc) or (p.scheme == "file" and bool(p.path))
    elif re.match(r"^git@[A-Za-z0-9._-]+:[A-Za-z0-9._/-]+$", url):
        ok = True
    if not ok:
        raise BuildError("Repository must be an https://, ssh://, git@host:owner/repo or file:// URL", 422)
    return url


def _validate_ref(value: Any) -> str:
    ref = str(value or "").strip() or "main"
    if not REF_RE.match(ref) or ".." in ref or ref.startswith(("-", "/")):
        raise BuildError("Git ref/branch must contain only letters, numbers, '.', '_', '-' and '/' and cannot start with '-' or '/'", 422)
    return ref


def _rel_path(value: Any, field: str) -> str:
    raw = str(value or "").strip().replace("\\", "/")
    if not raw:
        raw = "."
    if raw.startswith("/") or "\x00" in raw or any(ord(c) < 32 for c in raw):
        raise BuildError(f"{field} must be a relative path inside the repository", 422)
    norm = posixpath.normpath(raw)
    if norm == ".." or norm.startswith("../"):
        raise BuildError(f"{field} cannot escape the repository", 422)
    return norm


def _validate_deploy_target(bp_id: Any, prefix: Any) -> tuple[str | None, str | None]:
    bp = str(bp_id or "").strip() or None
    pref = str(prefix or "").strip().lower() or None
    if bp:
        blueprints.get_blueprint(bp)  # raises BlueprintError (handled by main) if missing
    if pref and not NAME_RE.match(pref):
        raise BuildError("Subsystem prefix must be 2–30 lowercase letters, numbers or hyphens", 422)
    return bp, pref


def _row(build_id: str):
    row = db.q1("SELECT * FROM builds WHERE id = ?", (build_id,))
    if not row:
        raise BuildError("Build not found", 404)
    return row


def _public(row: Any) -> dict:
    return {
        "id": row["id"], "name": row["name"], "repo_url": row["repo_url"], "ref": row["ref"],
        "dockerfile": row["dockerfile"], "context_dir": row["context_dir"], "image_tag": row["image_tag"],
        "image_ref": row["image_ref"], "commit_sha": row["commit_sha"], "build_number": int(row["build_number"] or 0),
        "status": row["status"], "detail": row["detail"], "logs": row["logs"] or "",
        "webhook_path": f"/api/hooks/github/{row['id']}", "active": row["id"] in _active,
        "deploy_blueprint_id": row["deploy_blueprint_id"], "deploy_subsystem_prefix": row["deploy_subsystem_prefix"],
        "last_build_at": row["last_build_at"], "last_deploy_id": row["last_deploy_id"],
        "last_deploy_subsystem": row["last_deploy_subsystem"], "last_deploy_error": row["last_deploy_error"] or "",
        "created_at": row["created_at"], "updated_at": row["updated_at"],
    }


def list_builds() -> list[dict]:
    return [_public(r) for r in db.q("SELECT * FROM builds ORDER BY created_at DESC")]


def get_build(build_id: str) -> dict:
    return _public(_row(build_id))


def create_build(data: dict, actor: str = "admin") -> dict:
    name = _validate_name(data.get("name"))
    repo_url = _validate_repo(data.get("repo_url"))
    ref = _validate_ref(data.get("ref"))
    dockerfile = _rel_path(data.get("dockerfile") or "Dockerfile", "Dockerfile")
    context_dir = _rel_path(data.get("context_dir") or ".", "Build context")
    bp_id, prefix = _validate_deploy_target(data.get("deploy_blueprint_id"), data.get("deploy_subsystem_prefix"))
    bid = _id()
    secret = secrets.token_urlsafe(24)
    now = _now()
    image_tag = f"stratos/{name}"
    try:
        with _lock:
            if db.q1("SELECT 1 AS x FROM builds WHERE name = ?", (name,)):
                raise BuildError(f"A build named '{name}' already exists", 409)
            with db.tx() as conn:
                conn.execute(
                    """INSERT INTO builds (id, name, repo_url, ref, dockerfile, context_dir, image_tag, status,
                           webhook_secret_enc, deploy_blueprint_id, deploy_subsystem_prefix, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, 'idle', ?, ?, ?, ?, ?)""",
                    (bid, name, repo_url, ref, dockerfile, context_dir, image_tag,
                     crypto.encrypt_text(secret), bp_id, prefix, now, now),
                )
    except crypto.CryptoError as exc:
        raise BuildError(str(exc), 500) from exc
    audit.log_event("build.create", f"{name} ({bid})", "ok", f"{repo_url} @ {ref} · Dockerfile {dockerfile} · context {context_dir}", None, actor)
    out = get_build(bid)
    out["webhook_secret"] = secret
    return out


def update_build(build_id: str, data: dict, actor: str = "admin") -> dict:
    with _lock:
        row = _row(build_id)
        name = _validate_name(data.get("name")) if data.get("name") is not None else row["name"]
        if name != row["name"] and db.q1("SELECT 1 AS x FROM builds WHERE name = ? AND id != ?", (name, build_id)):
            raise BuildError(f"A build named '{name}' already exists", 409)
        repo_url = _validate_repo(data.get("repo_url")) if data.get("repo_url") is not None else row["repo_url"]
        ref = _validate_ref(data.get("ref")) if data.get("ref") is not None else row["ref"]
        dockerfile = _rel_path(data.get("dockerfile"), "Dockerfile") if data.get("dockerfile") is not None else row["dockerfile"]
        context_dir = _rel_path(data.get("context_dir"), "Build context") if data.get("context_dir") is not None else row["context_dir"]
        bp_id = row["deploy_blueprint_id"]
        prefix = row["deploy_subsystem_prefix"]
        if "deploy_blueprint_id" in data:
            bp_id, _ = _validate_deploy_target(data.get("deploy_blueprint_id"), None)
        if "deploy_subsystem_prefix" in data:
            _, prefix = _validate_deploy_target(None, data.get("deploy_subsystem_prefix"))
        now = _now()
        with db.tx() as conn:
            conn.execute(
                """UPDATE builds SET name=?, repo_url=?, ref=?, dockerfile=?, context_dir=?, image_tag=?, deploy_blueprint_id=?,
                   deploy_subsystem_prefix=?, updated_at=? WHERE id=?""",
                (name, repo_url, ref, dockerfile, context_dir, f"stratos/{name}", bp_id, prefix, now, build_id),
            )
    audit.log_event("build.update", f"{name} ({build_id})", "ok", f"{repo_url} @ {ref}", None, actor)
    return get_build(build_id)


def rotate_webhook_secret(build_id: str, actor: str = "admin") -> dict:
    with _lock:
        row = _row(build_id)
        secret = secrets.token_urlsafe(24)
        with db.tx() as conn:
            conn.execute("UPDATE builds SET webhook_secret_enc = ?, updated_at = ? WHERE id = ?", (crypto.encrypt_text(secret), _now(), build_id))
    audit.log_event("build.rotate_webhook", f"{row['name']} ({build_id})", "ok", "Webhook secret rotated", None, actor)
    out = get_build(build_id)
    out["webhook_secret"] = secret
    return out


def delete_build(build_id: str, actor: str = "admin") -> dict:
    with _lock:
        row = _row(build_id)
        if build_id in _active:
            raise BuildError("This build is running. Wait for it to finish before deleting it.", 409)
        with db.tx() as conn:
            conn.execute("DELETE FROM builds WHERE id = ?", (build_id,))
    audit.log_event("build.delete", f"{row['name']} ({build_id})", "ok", "Build configuration removed (images stay in Docker)", None, actor)
    return {"ok": True, "id": build_id}


def mark_interrupted() -> None:
    try:
        with db.tx() as conn:
            conn.execute("UPDATE builds SET status = 'failed', detail = 'Interrupted by Stratos restart', updated_at = ? WHERE status IN ('queued', 'building')", (_now(),))
    except Exception:
        pass


def start_build(build_id: str, trigger: str = "manual", actor: str = "admin") -> dict:
    with _lock:
        _row(build_id)
        if build_id in _active:
            raise BuildError("This build is already running.", 409)
        _active.add(build_id)
        updated = _now()
        with db.tx() as conn:
            conn.execute("UPDATE builds SET status = 'queued', detail = ?, last_deploy_error = '', updated_at = ? WHERE id = ?",
                         (f"Queued via {trigger}", updated, build_id))
    threading.Thread(target=_run_build, args=(build_id, trigger, actor), name=f"stratos-build-{build_id}", daemon=True).start()
    return get_build(build_id)


def verify_webhook_secret(row: Any, secret: str | None) -> bool:
    if not secret:
        return False
    try:
        real = crypto.decrypt_text(row["webhook_secret_enc"])
    except Exception:
        return False
    return hmac.compare_digest(str(secret), real)


def handle_github_webhook(build_id: str, headers: dict, raw_body: bytes) -> dict:
    row = _row(build_id)
    sig = (headers.get("x-hub-signature-256") or "").strip()
    token = (headers.get("x-stratos-token") or "").strip()
    if sig:
        try:
            real = crypto.decrypt_text(row["webhook_secret_enc"])
        except Exception as exc:
            raise BuildError("Webhook secret unavailable", 500) from exc
        expected = "sha256=" + hmac.new(real.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig.lower(), expected.lower()):
            raise BuildError("Invalid X-Hub-Signature-256", 401)
    elif token:
        if not verify_webhook_secret(row, token):
            raise BuildError("Invalid X-Stratos-Token", 401)
    else:
        raise BuildError("Provide X-Hub-Signature-256 or X-Stratos-Token", 401)

    event = (headers.get("x-github-event") or "push").strip().lower()
    payload: dict = {}
    if raw_body:
        try:
            payload = json.loads(raw_body.decode("utf-8", errors="replace")) or {}
        except Exception:
            payload = {}
    if event == "ping":
        return {"ok": True, "pong": True, "build": row["name"]}
    if event not in ("push", "workflow_dispatch") and not token:
        return {"ok": True, "ignored": True, "reason": f"event '{event}' is not handled"}
    if event == "push" and isinstance(payload, dict) and payload.get("ref") and row["ref"]:
        ref = str(payload.get("ref"))
        if ref not in (f"refs/heads/{row['ref']}", row["ref"]) and not ref.endswith("/" + row["ref"]):
            return {"ok": True, "ignored": True, "reason": f"push ref {ref} does not match configured ref {row['ref']}"}
    started = start_build(build_id, "webhook", "github-webhook")
    return {"ok": True, "queued": True, "build": started}


def _tail_log(text: str, n: int = 9000) -> str:
    s = str(text or "")
    return s if len(s) <= n else "…\n" + s[-n:]


def _run_build(build_id: str, trigger: str, actor: str) -> None:
    row = _row(build_id)
    name = row["name"]
    t0 = time.time()
    logs: list[str] = []
    work_root = config.DATA_DIR / "builds" / build_id
    repo_dir = work_root / "repo"

    def log(msg: str) -> None:
        logs.append(msg)

    def tail() -> str:
        return _tail_log("\n".join(logs))

    def finish_fail(message: str) -> None:
        finished = _now()
        text = tail()
        with db.tx() as conn:
            conn.execute("UPDATE builds SET status='failed', detail=?, logs=?, last_build_at=?, updated_at=? WHERE id=?",
                         (message[:600], text, finished, finished, build_id))
        try:
            logs_store.index_plain(f"build:{name}", text, node="linux", instance_name=name)
        except Exception:
            pass
        audit.log_event("build.failed", f"{name} ({build_id})", "error", message[:500], None, actor)
        alerts.dispatch("build.failed", f"Stratos build failed: {name}", f"Build {name} failed: {message[:800]}")
        with _lock:
            _active.discard(build_id)
        shutil.rmtree(work_root, ignore_errors=True)

    try:
        start_iso = _now()
        log(f"[{start_iso}] Build {name} #{int(row['build_number'] or 0) + 1} started ({trigger})")
        log(f"Repository: {row['repo_url']} · ref: {row['ref'] or '(default)'} · Dockerfile: {row['dockerfile']} · context: {row['context_dir']}")
        with db.tx() as conn:
            conn.execute("UPDATE builds SET status='building', detail=?, logs=?, updated_at=? WHERE id=?",
                         ("Cloning repository…", tail(), start_iso, build_id))
        shutil.rmtree(work_root, ignore_errors=True)
        work_root.mkdir(parents=True, exist_ok=True)
        env = dict(os.environ)
        env["GIT_TERMINAL_PROMPT"] = "0"
        clone_cmd = ["git", "clone", "--depth", "1"]
        if row["ref"]:
            clone_cmd += ["--branch", row["ref"]]
        clone_cmd += ["--", row["repo_url"], str(repo_dir)]
        try:
            p = subprocess.run(clone_cmd, capture_output=True, text=True, timeout=240, env=env, encoding="utf-8", errors="replace")
        except FileNotFoundError as exc:
            raise BuildError("git is not installed on this host", 500) from exc
        except subprocess.TimeoutExpired as exc:
            raise BuildError("git clone timed out after 240s", 504) from exc
        log((p.stdout or "") + (p.stderr or ""))
        if p.returncode != 0:
            raise BuildError("git clone failed: " + _tail_log((p.stderr or p.stdout or "").strip(), 700))
        p = subprocess.run(["git", "-C", str(repo_dir), "rev-parse", "HEAD"], capture_output=True, text=True, timeout=20, encoding="utf-8", errors="replace")
        sha = (p.stdout or "").strip()
        log(f"Commit: {sha}")
        try:
            repo_res = repo_dir.resolve()
            dockerfile = (repo_dir / row["dockerfile"]).resolve()
            context = (repo_dir / row["context_dir"]).resolve()
        except Exception as exc:
            raise BuildError(f"Invalid build paths: {exc}", 400) from exc
        if not dockerfile.is_relative_to(repo_res) or not context.is_relative_to(repo_res):
            raise BuildError("Dockerfile/context escapes the repository", 400)
        if not dockerfile.is_file():
            raise BuildError(f"Dockerfile not found at '{row['dockerfile']}' in {row['ref']}", 400)
        if not context.is_dir():
            raise BuildError(f"Build context directory '{row['context_dir']}' not found", 400)
        num = int(row["build_number"] or 0) + 1
        tag = f"{row['image_tag']}:v{num}"
        latest = f"{row['image_tag']}:latest"
        with db.tx() as conn:
            conn.execute("UPDATE builds SET detail=?, logs=?, updated_at=? WHERE id=?", (f"Building {tag}…", tail(), _now(), build_id))
        log(f"$ docker build -t {tag} -f {row['dockerfile']} {row['context_dir']}")
        try:
            p = subprocess.run(["docker", "build", "-t", tag, "-f", str(dockerfile), str(context)],
                               capture_output=True, text=True, timeout=900, env=env, encoding="utf-8", errors="replace")
        except subprocess.TimeoutExpired as exc:
            raise BuildError("docker build timed out after 900s", 504) from exc
        log((p.stdout or "") + (p.stderr or ""))
        if p.returncode != 0:
            raise BuildError("docker build failed: " + _tail_log((p.stderr or p.stdout or "").strip(), 700))
        subprocess.run(["docker", "tag", tag, latest], capture_output=True, timeout=30)
        p = subprocess.run(["docker", "image", "inspect", "--format", "{{.Id}}", tag], capture_output=True, text=True, timeout=20, encoding="utf-8", errors="replace")
        image_id = (p.stdout or "").strip()
        finished = _now()
        dur = int((time.time() - t0) * 1000)
        log(f"Built {tag} ({image_id[:19]}…) in {dur} ms")
        text = tail()
        with db.tx() as conn:
            conn.execute(
                """UPDATE builds SET status='succeeded', detail=?, logs=?, build_number=?, image_ref=?, commit_sha=?,
                   last_build_at=?, updated_at=? WHERE id=?""",
                (f"Built {tag} from {sha[:7]} in {dur / 1000:.1f}s", text, num, tag, sha, finished, finished, build_id),
            )
        try:
            logs_store.index_plain(f"build:{name}", text, node="linux", instance_name=name)
        except Exception:
            pass
        audit.log_event("build.succeeded", f"{name} ({build_id})", "ok", f"{tag} · {sha[:7]} · {dur} ms", None, actor)
        alerts.dispatch("build.succeeded", f"Stratos build succeeded: {name}", f"Built {tag} from {row['repo_url']}@{row['ref']} ({sha[:7]}).")

        # Optional versioned deployment of the linked blueprint using this build's image.
        bp_id = row["deploy_blueprint_id"]
        if bp_id:
            try:
                bp = blueprints.get_blueprint(bp_id)
                prefix = row["deploy_subsystem_prefix"] or bp["name"]
                count = db.q1("SELECT COUNT(*) AS n FROM deployments WHERE blueprint_id = ?", (bp_id,))["n"]
                ver = int(count) + 1
                sub_name = f"{prefix}-v{ver}"[:30].rstrip("-")
                while db.q1("SELECT 1 AS x FROM subsystems WHERE name = ?", (sub_name,)):
                    ver += 1
                    sub_name = f"{prefix}-v{ver}"[:30].rstrip("-")
                log(f"Deploying {bp['title']} as subsystem '{sub_name}' with {tag}…")
                dep = blueprints.deploy_blueprint(
                    bp["id"], {"subsystem_name": sub_name, "description": f"{bp['title']} — built from {row['repo_url']}@{row['ref']} ({sha[:7]})"},
                    actor, image_override={name: tag},
                )
                with db.tx() as conn:
                    conn.execute("UPDATE builds SET last_deploy_id=?, last_deploy_subsystem=?, last_deploy_error='', logs=?, updated_at=? WHERE id=?",
                                 (dep["id"], sub_name, _tail_log("\n".join(logs) + f"\nDeployed {dep['id']} → subsystem {sub_name} ({dep.get('subsystem_id')})"), _now(), build_id))
                audit.log_event("build.deploy", f"{name} ({build_id}) → {sub_name}", "ok", f"Deployment {dep['id']} · {tag}", dep.get("subsystem_id"), actor)
            except Exception as exc:
                msg = str(getattr(exc, "message", ""))[:1000] or str(exc)[:1000]
                log(f"Deployment failed: {msg}")
                with db.tx() as conn:
                    conn.execute("UPDATE builds SET last_deploy_error=?, logs=?, updated_at=? WHERE id=?", (msg, _tail_log("\n".join(logs)), _now(), build_id))
                audit.log_event("build.deploy", f"{name} ({build_id})", "error", msg[:500], None, actor)
        with _lock:
            _active.discard(build_id)
    except Exception as exc:
        msg = getattr(exc, "message", "") or str(exc)
        finish_fail(msg[:900] or "Build failed")
    finally:
        with _lock:
            _active.discard(build_id)
        shutil.rmtree(work_root, ignore_errors=True)

