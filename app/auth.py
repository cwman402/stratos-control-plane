"""Authentication helpers: cookie sessions and dependency guards."""
from __future__ import annotations

import time
from collections import defaultdict, deque
from http.cookies import SimpleCookie

from fastapi import HTTPException, Request, WebSocket

from . import config, db

_login_failures: dict[str, deque] = defaultdict(lambda: deque(maxlen=20))


def extract_token(request: Request) -> str | None:
    token = request.cookies.get(config.SESSION_COOKIE)
    if token:
        return token
    auth = request.headers.get("authorization") or ""
    if auth.lower().startswith("bearer "):
        return auth[7:].strip() or None
    return None


def require_user(request: Request) -> str:
    user = db.session_user(extract_token(request))
    if not user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    return user


def ws_user(websocket: WebSocket, token: str | None = None) -> str | None:
    cand = token
    if not cand:
        raw = websocket.cookies.get(config.SESSION_COOKIE)
        if not raw:
            header = websocket.headers.get("cookie") or ""
            cookie = SimpleCookie()
            try:
                cookie.load(header)
                if config.SESSION_COOKIE in cookie:
                    raw = cookie[config.SESSION_COOKIE].value
            except Exception:
                raw = None
        cand = raw
    return db.session_user(cand)


def client_key(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for")
    if fwd:
        return fwd.split(",")[0].strip()
    return request.client.host if request.client else "local"


def login_allowed(ip: str) -> bool:
    now = time.time()
    dq = _login_failures[ip]
    while dq and now - dq[0] > 300:
        dq.popleft()
    return len(dq) < 10


def record_login_failure(ip: str) -> None:
    _login_failures[ip].append(time.time())


def clear_login_failures(ip: str) -> None:
    _login_failures.pop(ip, None)


def set_session_cookie(response, token: str) -> None:
    response.set_cookie(
        key=config.SESSION_COOKIE,
        value=token,
        max_age=config.SESSION_TTL_SECONDS,
        httponly=True,
        samesite="lax",
        secure=False,
        path="/",
    )


def clear_session_cookie(response) -> None:
    response.delete_cookie(config.SESSION_COOKIE, path="/")
