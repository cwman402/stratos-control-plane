"""Tiny stdlib-only client for the Stratos control-plane API (used by CLI and MCP server)."""
from __future__ import annotations

import http.cookiejar
import json
import os
import ssl
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_URL = "http://127.0.0.1:8080"


class StratosError(RuntimeError):
    def __init__(self, message: str, status: int | None = None, data: Any = None):
        super().__init__(message)
        self.message = message
        self.status = status
        self.data = data


def _password_from_env() -> str:
    pw = os.environ.get("STRATOS_PASSWORD")
    if pw:
        return pw
    pfile = os.environ.get("STRATOS_PASSWORD_FILE")
    if pfile:
        try:
            val = Path(pfile).expanduser().read_text(encoding="utf-8").strip()
            if val:
                return val
        except OSError as exc:
            raise StratosError(f"Could not read STRATOS_PASSWORD_FILE: {exc}") from exc
    local = ROOT / "data" / "admin-password.txt"
    if local.is_file():
        val = local.read_text(encoding="utf-8").strip()
        if val:
            return val
    raise StratosError("No Stratos password available. Set STRATOS_PASSWORD or STRATOS_PASSWORD_FILE.")


class StratosClient:
    def __init__(self, base_url: str | None = None, username: str | None = None, password: str | None = None, timeout: float = 120.0):
        self.base_url = (base_url or os.environ.get("STRATOS_URL") or DEFAULT_URL).rstrip("/")
        self.username = username or os.environ.get("STRATOS_USERNAME") or "admin"
        self._password = password
        self.timeout = timeout
        self._cookies = http.cookiejar.CookieJar()
        ctx = ssl.create_default_context()
        handlers: list[Any] = [urllib.request.HTTPCookieProcessor(self._cookies)]
        if self.base_url.startswith("https://"):
            handlers.append(urllib.request.HTTPSHandler(context=ctx))
        self._opener = urllib.request.build_opener(*handlers)
        self._logged_in = False
        self._login_lock = __import__("threading").Lock()

    def _raw(self, method: str, url: str, body: bytes | None = None, headers: dict[str, str] | None = None) -> tuple[int, bytes, dict[str, str]]:
        req = urllib.request.Request(url, data=body, method=method, headers=headers or {})
        req.add_header("Accept", "application/json, text/plain, */*")
        req.add_header("User-Agent", "Stratos-CLI/1.0")
        try:
            with self._opener.open(req, timeout=self.timeout) as resp:
                return resp.status, resp.read(), dict(resp.headers.items())
        except urllib.error.HTTPError as exc:
            try:
                data = exc.read()
            except Exception:
                data = b""
            return exc.code, data, dict(exc.headers.items()) if exc.headers else {}
        except urllib.error.URLError as exc:
            raise StratosError(f"Cannot reach Stratos at {self.base_url}: {exc.reason}") from exc
        except Exception as exc:
            raise StratosError(f"Request failed: {exc}") from exc

    def login(self) -> None:
        with self._login_lock:
            if self._logged_in:
                return
            pw = self._password if self._password is not None else _password_from_env()
            body = json.dumps({"username": self.username, "password": pw}).encode("utf-8")
            status, raw, _ = self._raw("POST", self.base_url + "/api/auth/login", body, {"Content-Type": "application/json"})
            if status != 200:
                raise StratosError(_error_message(status, raw, "Login failed"), status)
            self._logged_in = True

    def request(self, method: str, path: str, body: Any = None, params: dict[str, Any] | None = None, raw_text: bool = False) -> Any:
        self.login()
        url = self.base_url + (path if path.startswith("/") else "/" + path)
        if params:
            clean = {k: v for k, v in params.items() if v is not None and v != ""}
            if clean:
                url += ("&" if "?" in url else "?") + urllib.parse.urlencode(clean)
        data = None
        headers: dict[str, str] = {}
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        for attempt in range(2):
            status, raw, _ = self._raw(method, url, data, headers)
            if status == 401 and attempt == 0:
                # Session expired or cookie was lost; sign in again once.
                with self._login_lock:
                    self._logged_in = False
                self.login()
                continue
            break
        if status >= 400:
            raise StratosError(_error_message(status, raw, f"HTTP {status}"), status, _maybe_json(raw))
        if raw_text:
            return raw.decode("utf-8", errors="replace")
        if not raw:
            return None
        try:
            return json.loads(raw.decode("utf-8"))
        except Exception:
            return raw.decode("utf-8", errors="replace")

    def get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        return self.request("GET", path, params=params)

    def post(self, path: str, body: Any = None) -> Any:
        return self.request("POST", path, body=body)

    def patch(self, path: str, body: Any = None) -> Any:
        return self.request("PATCH", path, body=body)

    def delete(self, path: str) -> Any:
        return self.request("DELETE", path)

    def resolve_instance(self, name_or_id: str) -> str:
        for i in self.get("/api/instances").get("instances", []):
            if i["id"] == name_or_id or i["name"] == name_or_id:
                return i["id"]
        raise StratosError(f"Instance not found: {name_or_id}")

    def resolve_service(self, name_or_id: str) -> str:
        for s in self.get("/api/services").get("services", []):
            if s["id"] == name_or_id or s["name"] == name_or_id or s["slug"] == name_or_id:
                return s["id"]
        raise StratosError(f"Service not found: {name_or_id}")

    def resolve_job(self, name_or_id: str) -> str:
        for j in self.get("/api/jobs").get("jobs", []):
            if j["id"] == name_or_id or j["name"] == name_or_id:
                return j["id"]
        raise StratosError(f"Job not found: {name_or_id}")

    def resolve_build(self, name_or_id: str) -> str:
        for b in self.get("/api/builds").get("builds", []):
            if b["id"] == name_or_id or b["name"] == name_or_id:
                return b["id"]
        raise StratosError(f"Build not found: {name_or_id}")

    def resolve_blueprint(self, name_or_id: str) -> str:
        for b in self.get("/api/blueprints").get("blueprints", []):
            if b["id"] == name_or_id or b["name"] == name_or_id:
                return b["id"]
        raise StratosError(f"Blueprint not found: {name_or_id}")

    def resolve_volume(self, name_or_id: str) -> str:
        vols = self.get("/api/volumes").get("volumes", [])
        exact = [v for v in vols if v["id"] == name_or_id]
        if exact:
            return exact[0]["id"]
        matches = [v for v in vols if v["name"] == name_or_id]
        if len(matches) == 1:
            return matches[0]["id"]
        if len(matches) > 1:
            raise StratosError(f"Multiple volumes named '{name_or_id}'; use the volume id.")
        raise StratosError(f"Volume not found: {name_or_id}")


def _maybe_json(raw: bytes) -> Any:
    try:
        return json.loads(raw.decode("utf-8"))
    except Exception:
        return None


def _error_message(status: int, raw: bytes, fallback: str) -> str:
    data = _maybe_json(raw)
    if isinstance(data, dict) and data.get("detail"):
        return f"HTTP {status}: {data['detail']}"
    text = raw.decode("utf-8", errors="replace").strip()
    return f"HTTP {status}: {text[:400]}" if text else fallback
