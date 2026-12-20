"""Remote access: GitHub OAuth login, Tailscale Serve and Caddyfile generation."""
from __future__ import annotations

import hmac
import json
import os
import re
import secrets
import shutil
import subprocess
import time
from copy import deepcopy
from typing import Any
from urllib.parse import quote, urlencode

import httpx
from fastapi.responses import RedirectResponse

from . import audit, auth, config, crypto, db

SETTINGS_KEY = "access"
DEFAULT = {
    "public_domain": "",
    "github_oauth": {"enabled": False, "client_id": "", "client_secret": "", "allowed_users": []},
}
TAILSCALE_PORT = 8443
GH_USER_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")
DOMAIN_RE = re.compile(r"^(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,}$")
_oauth_lock = False


class AccessError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.message = message
        self.status = status


def _gh_oauth_base() -> str:
    return os.environ.get("STRATOS_GITHUB_OAUTH_BASE", "https://github.com").rstrip("/")


def _gh_api_base() -> str:
    return os.environ.get("STRATOS_GITHUB_API_BASE", "https://api.github.com").rstrip("/")


def _load() -> dict:
    cfg = deepcopy(DEFAULT)
    row = db.q1("SELECT value_enc FROM settings WHERE key = ?", (SETTINGS_KEY,))
    if row:
        try:
            stored = json.loads(crypto.decrypt_text(row["value_enc"]))
            if isinstance(stored, dict):
                cfg["public_domain"] = str(stored.get("public_domain") or "")
                gh = stored.get("github_oauth") or {}
                cfg["github_oauth"] = {
                    "enabled": bool(gh.get("enabled")),
                    "client_id": str(gh.get("client_id") or ""),
                    "client_secret": str(gh.get("client_secret") or ""),
                    "allowed_users": [str(u) for u in (gh.get("allowed_users") or []) if str(u).strip()],
                }
        except Exception:
            pass
    return cfg


def _save(cfg: dict) -> None:
    enc = crypto.encrypt_text(json.dumps(cfg))
    now = db.utcnow()
    with db.tx() as conn:
        conn.execute(
            "INSERT INTO settings (key, value_enc, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value_enc = excluded.value_enc, updated_at = excluded.updated_at",
            (SETTINGS_KEY, enc, now),
        )


def _base_url(request) -> str:
    if config.public_url():
        return config.public_url()
    try:
        return str(request.base_url).rstrip("/")
    except Exception:
        return f"http://127.0.0.1:{config.PORT}"


def _callback_url(request) -> str:
    return _base_url(request) + "/api/auth/oauth/github/callback"


def _oauth_ready(gh: dict) -> bool:
    return bool(gh.get("enabled") and gh.get("client_id") and gh.get("client_secret") and gh.get("allowed_users"))


def public_view(request) -> dict:
    cfg = _load()
    gh = cfg["github_oauth"]
    return {
        "base_url": _base_url(request),
        "public_domain": cfg.get("public_domain", ""),
        "github_oauth": {
            "enabled": _oauth_ready(gh),
            "client_id": gh["client_id"],
            "client_secret_set": bool(gh["client_secret"]),
            "allowed_users": gh["allowed_users"],
            "callback_url": _callback_url(request),
        },
    }


def oauth_public_enabled() -> bool:
    return _oauth_ready(_load()["github_oauth"])


def _parse_users(value: Any) -> list[str]:
    if isinstance(value, str):
        parts = re.split(r"[\s,]+", value.strip())
    elif isinstance(value, (list, tuple)):
        parts = [str(v).strip() for v in value]
    else:
        parts = []
    out: list[str] = []
    seen: set[str] = set()
    for p in parts:
        p = p.lstrip("@").strip()
        if not p:
            continue
        if not GH_USER_RE.match(p):
            raise AccessError(f"Invalid GitHub username: {p}", 422)
        if p.lower() not in seen:
            seen.add(p.lower())
            out.append(p)
    return out


def update_settings(data: dict, request, actor: str = "admin") -> dict:
    with _oauth_lock_ctx():
        cfg = _load()
        if "public_domain" in data and data["public_domain"] is not None:
            dom = str(data["public_domain"]).strip().lower()
            dom = re.sub(r"^https?://", "", dom).split("/")[0].rstrip(".")
            if dom and not DOMAIN_RE.match(dom):
                raise AccessError("Public domain must look like stratos.example.com", 422)
            cfg["public_domain"] = dom
        if isinstance(data.get("github_oauth"), dict):
            inc = data["github_oauth"]
            gh = cfg["github_oauth"]
            if "client_id" in inc and inc["client_id"] is not None:
                cid = str(inc["client_id"]).strip()
                if len(cid) > 120 or any(ord(c) < 33 for c in cid):
                    raise AccessError("Invalid GitHub OAuth client id", 422)
                gh["client_id"] = cid
            if inc.get("clear_client_secret"):
                gh["client_secret"] = ""
            elif inc.get("client_secret"):
                sec = str(inc["client_secret"]).strip()
                if len(sec) > 200 or any(ord(c) < 33 for c in sec):
                    raise AccessError("Invalid GitHub OAuth client secret", 422)
                gh["client_secret"] = sec
            if "allowed_users" in inc and inc["allowed_users"] is not None:
                gh["allowed_users"] = _parse_users(inc["allowed_users"])
            if "enabled" in inc and inc["enabled"] is not None:
                gh["enabled"] = bool(inc["enabled"])
            if gh["enabled"] and not (gh["client_id"] and gh["client_secret"] and gh["allowed_users"]):
                raise AccessError("To enable GitHub OAuth, set a client id, client secret and at least one allowed GitHub username.", 422)
        _save(cfg)
        caddyfile(cfg)
    audit.log_event("access.update", "access settings", "ok",
                    f"OAuth {'enabled' if _oauth_ready(cfg['github_oauth']) else 'disabled'} · public_domain={cfg.get('public_domain') or '(unset)'}", None, actor)
    return public_view(request)


class _oauth_lock_ctx:
    def __enter__(self):
        global _oauth_lock
        deadline = time.time() + 3
        while _oauth_lock and time.time() < deadline:
            time.sleep(0.02)
        _oauth_lock = True
        return self

    def __exit__(self, *exc):
        global _oauth_lock
        _oauth_lock = False
        return False


# ---------------------------------------------------------------------------
# GitHub OAuth
# ---------------------------------------------------------------------------

def oauth_start(request) -> RedirectResponse:
    cfg = _load()
    gh = cfg["github_oauth"]
    if not _oauth_ready(gh):
        raise AccessError("GitHub OAuth is not enabled. Configure it under Access & SSO first.", 400)
    state = secrets.token_urlsafe(24)
    params = urlencode({
        "client_id": gh["client_id"],
        "redirect_uri": _callback_url(request),
        "scope": "read:user",
        "state": state,
        "allow_signup": "false",
    })
    resp = RedirectResponse(f"{_gh_oauth_base()}/login/oauth/authorize?{params}", status_code=302)
    resp.set_cookie("stratos_oauth_state", state, max_age=600, httponly=True, samesite="lax", path="/api/auth/oauth/github", secure=_base_url(request).startswith("https://"))
    audit.log_event("auth.oauth.start", "admin", "ok", "Redirected to GitHub OAuth", None, "github-oauth")
    return resp


def _oauth_fail(code: str) -> RedirectResponse:
    resp = RedirectResponse("/?oauth_error=" + quote(code), status_code=302)
    resp.delete_cookie("stratos_oauth_state", path="/api/auth/oauth/github")
    return resp


def oauth_callback(request, code: str | None, state: str | None, error: str | None) -> RedirectResponse:
    cookie_state = request.cookies.get("stratos_oauth_state")
    if error:
        audit.log_event("auth.login", config.ADMIN_USERNAME, "error", f"GitHub OAuth error: {error[:80]}", None, "github-oauth")
        return _oauth_fail("oauth_denied")
    if not state or not cookie_state or not hmac.compare_digest(str(state), str(cookie_state)):
        audit.log_event("auth.login", config.ADMIN_USERNAME, "error", "GitHub OAuth state mismatch", None, "github-oauth")
        return _oauth_fail("invalid_state")
    if not code:
        return _oauth_fail("missing_code")
    cfg = _load()
    gh = cfg["github_oauth"]
    if not _oauth_ready(gh):
        return _oauth_fail("disabled")
    redirect_uri = _callback_url(request)
    try:
        with httpx.Client(timeout=httpx.Timeout(15.0, connect=5.0), trust_env=False) as client:
            tok_resp = client.post(
                f"{_gh_oauth_base()}/login/oauth/access_token",
                headers={"Accept": "application/json", "User-Agent": "Stratos"},
                data={"client_id": gh["client_id"], "client_secret": gh["client_secret"], "code": code, "redirect_uri": redirect_uri},
            )
            tok_data = tok_resp.json() if tok_resp.status_code < 500 else {}
            access_token = str(tok_data.get("access_token") or "")
            if not access_token:
                raise RuntimeError(f"token exchange failed ({tok_resp.status_code})")
            user_resp = client.get(
                f"{_gh_api_base()}/user",
                headers={"Authorization": f"Bearer {access_token}", "Accept": "application/vnd.github+json", "User-Agent": "Stratos"},
            )
            user = user_resp.json() if user_resp.status_code == 200 else {}
            login = str(user.get("login") or "")
            if not login:
                raise RuntimeError(f"user lookup failed ({user_resp.status_code})")
    except Exception as exc:
        audit.log_event("auth.login", config.ADMIN_USERNAME, "error", f"GitHub OAuth exchange failed: {exc}"[:200], None, "github-oauth")
        return _oauth_fail("exchange_failed")
    allowed = {u.lower() for u in gh["allowed_users"]}
    if login.lower() not in allowed:
        audit.log_event("auth.login", config.ADMIN_USERNAME, "error", f"GitHub @{login} is not in the allowlist", None, "github-oauth")
        return _oauth_fail("not_allowed")
    admin = config.ADMIN_USERNAME
    row = db.q1("SELECT username FROM users ORDER BY username = ? DESC LIMIT 1", (admin,))
    if row:
        admin = row["username"]
    token, _ = db.create_session(admin)
    audit.log_event("auth.login", admin, "ok", f"GitHub OAuth @{login}", None, admin)
    resp = RedirectResponse("/#/overview", status_code=302)
    auth.set_session_cookie(resp, token)
    resp.delete_cookie("stratos_oauth_state", path="/api/auth/oauth/github")
    return resp


# ---------------------------------------------------------------------------
# Tailscale Serve (tailnet-only, dedicated HTTPS port; never touches other mappings)
# ---------------------------------------------------------------------------

def _run(cmd: list[str], timeout: int = 15) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, encoding="utf-8", errors="replace")


def _serve_entries(serve_cfg: dict) -> list[dict]:
    out: list[dict] = []
    allow_funnel = serve_cfg.get("AllowFunnel") or {}
    for host, body in (serve_cfg.get("Web") or {}).items():
        port_s = host.rsplit(":", 1)[-1]
        try:
            port = int(port_s)
        except ValueError:
            port = port_s
        for path, handler in ((body or {}).get("Handlers") or {}).items():
            out.append({
                "host": host, "port": port, "path": path, "proxy": str((handler or {}).get("Proxy") or ""),
                "funnel": bool(allow_funnel.get(host, False)),
            })
    return out


def tailscale_status() -> dict:
    binary = shutil.which("tailscale")
    result: dict[str, Any] = {
        "installed": bool(binary), "running": False, "hostname": "", "dns_name": "", "ipv4": "",
        "serve": [], "stratos_enabled": False, "stratos_url": "", "port": TAILSCALE_PORT, "error": "",
    }
    if not binary:
        return result
    try:
        p = _run([binary, "status", "--json"], timeout=10)
        data = json.loads(p.stdout or "{}")
        me = data.get("Self") or {}
        result["running"] = data.get("BackendState") == "Running"
        result["hostname"] = str(me.get("HostName") or "")
        result["dns_name"] = str(me.get("DNSName") or "").rstrip(".")
        for ip in me.get("TailscaleIPs") or []:
            if ":" not in str(ip):
                result["ipv4"] = str(ip)
                break
    except Exception as exc:
        result["error"] = f"Could not read Tailscale status: {exc}"[:200]
    try:
        p = _run([binary, "serve", "status", "--json"], timeout=10)
        serve_cfg = json.loads(p.stdout or "{}") if (p.stdout or "").strip() else {}
        entries = _serve_entries(serve_cfg)
        result["serve"] = entries
        ours = [e for e in entries if e["port"] == TAILSCALE_PORT and e["path"] == "/" and e["proxy"].rstrip("/") in (f"http://127.0.0.1:{config.PORT}", f"http://localhost:{config.PORT}")]
        if ours:
            result["stratos_enabled"] = True
            if result["dns_name"]:
                result["stratos_url"] = f"https://{result['dns_name']}:{TAILSCALE_PORT}"
    except Exception as exc:
        result["error"] = (result["error"] + f"; serve status: {exc}").strip("; ")[:260]
    return result


def tailscale_enable(actor: str = "admin") -> dict:
    binary = shutil.which("tailscale")
    if not binary:
        raise AccessError("Tailscale CLI is not installed on this host.", 400)
    st = tailscale_status()
    if not st["running"]:
        raise AccessError("Tailscale is not running or not logged in.", 400)
    for e in st["serve"]:
        if e["port"] == TAILSCALE_PORT and e["path"] == "/" and e["proxy"].rstrip("/") not in (f"http://127.0.0.1:{config.PORT}", f"http://localhost:{config.PORT}"):
            raise AccessError(f"Tailscale Serve port {TAILSCALE_PORT} is already used by another service ({e['proxy']}). Not changing it.", 409)
    if not st["stratos_enabled"]:
        try:
            p = _run([binary, "serve", "--bg", "--yes", f"--https={TAILSCALE_PORT}", f"http://127.0.0.1:{config.PORT}"], timeout=25)
        except Exception as exc:
            raise AccessError(f"Tailscale serve failed: {exc}", 500) from exc
        if p.returncode != 0:
            raise AccessError(f"Tailscale serve failed: {(p.stderr or p.stdout or '').strip()[:400]}", 500)
    st = tailscale_status()
    if not st["stratos_enabled"]:
        raise AccessError("Tailscale serve did not register the Stratos mapping.", 500)
    audit.log_event("access.tailscale_enable", f"https://{st['dns_name']}:{TAILSCALE_PORT}", "ok", f"Tailnet-only HTTPS proxy to 127.0.0.1:{config.PORT}", None, actor)
    return st


def tailscale_disable(actor: str = "admin") -> dict:
    binary = shutil.which("tailscale")
    if not binary:
        raise AccessError("Tailscale CLI is not installed on this host.", 400)
    st = tailscale_status()
    if not st["stratos_enabled"]:
        return st
    errors = []
    for args in (["serve", f"--https={TAILSCALE_PORT}", "off"], ["serve", "--https", str(TAILSCALE_PORT), "off"]):
        try:
            p = _run([binary, *args], timeout=20)
            if p.returncode == 0:
                errors = []
                break
            errors.append((p.stderr or p.stdout or "").strip()[:200])
        except Exception as exc:
            errors.append(str(exc)[:200])
    st = tailscale_status()
    if st["stratos_enabled"]:
        raise AccessError("Could not remove the Stratos Tailscale mapping: " + " | ".join(errors)[:300], 500)
    audit.log_event("access.tailscale_disable", "tailscale serve", "ok", f"Removed HTTPS port {TAILSCALE_PORT} mapping for Stratos", None, actor)
    return st


# ---------------------------------------------------------------------------
# Caddy
# ---------------------------------------------------------------------------

def caddyfile(cfg: dict | None = None) -> dict:
    cfg = cfg or _load()
    domain = str(cfg.get("public_domain") or "").strip() or "stratos.example.com"
    upstream = f"127.0.0.1:{config.PORT}"
    content = f"""# Stratos reverse proxy — generated by Stratos.
# Put your server's DNS A/AAAA record on this domain, allow inbound 80/443,
# then run:  caddy run --config data/Caddyfile
{domain} {{
    encode zstd gzip
    reverse_proxy {upstream} {{
        header_up X-Forwarded-Proto https
        header_up X-Forwarded-Host {{host}}
    }}
    header {{
        Strict-Transport-Security "max-age=31536000; includeSubDomains"
        X-Content-Type-Options nosniff
        X-Frame-Options DENY
        Referrer-Policy no-referrer
        -Server
    }}
}}
"""
    path = config.DATA_DIR / "Caddyfile"
    try:
        path.write_text(content, encoding="utf-8")
        os.chmod(path, 0o644)
    except OSError:
        pass
    binary = shutil.which("caddy")
    valid = None
    validation = "Caddy binary not found; syntax was generated but not validated."
    if binary:
        try:
            p = _run([binary, "validate", "--config", str(path), "--adapter", "caddyfile"], timeout=15)
            valid = p.returncode == 0
            validation = ((p.stdout or "") + (p.stderr or "")).strip()[-500:] or ("valid" if valid else "invalid")
            if valid:
                validation = "Caddyfile is valid."
        except Exception as exc:
            valid = False
            validation = str(exc)[:300]
    return {"domain": domain, "upstream": upstream, "content": content, "path": str(path), "caddy_installed": bool(binary), "valid": valid, "validation": validation}


def access_status(request) -> dict:
    cfg = _load()
    return {
        "bind": {"host": config.HOST, "port": config.PORT, "loopback_only": config.HOST in ("127.0.0.1", "localhost", "::1")},
        "base_url": _base_url(request),
        "settings": public_view(request),
        "tailscale": tailscale_status(),
        "caddy": caddyfile(cfg),
        "metrics": {"url": _base_url(request) + "/metrics", "token_required": bool(config.metrics_token())},
        "loki": {"configured": bool(config.loki_url())},
    }
