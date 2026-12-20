"""Unified HTTP gateway: /gw/<subsystem>/<service>/... routes to Linux or Windows targets."""
from __future__ import annotations

from typing import Any

import httpx
from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse

from . import auth, cloud, db

router = APIRouter()

HOP_BY_HOP = {
    "connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailers",
    "transfer-encoding", "upgrade", "host", "content-length",
}
STRIP_REQUEST = HOP_BY_HOP | {"cookie", "x-api-key", "authorization", "accept-encoding"}
STRIP_RESPONSE = HOP_BY_HOP | {"content-encoding"}

METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"]


def _bearer(request: Request) -> str | None:
    raw = request.headers.get("authorization") or ""
    if raw.lower().startswith("bearer "):
        return raw[7:].strip() or None
    return None


def _authorized(request: Request, sid: str) -> tuple[bool, str]:
    if db.session_user(auth.extract_token(request)):
        return True, "session"
    key = request.headers.get("x-api-key") or _bearer(request)
    if key and cloud.verify_api_key(sid, key):
        return True, "api_key"
    return False, ""


async def _proxy(request: Request, sid: str, slug: str, rest: str = "") -> Response:
    ok, via = _authorized(request, sid)
    if not ok:
        return JSONResponse(
            {"detail": "Unauthorized. Provide a Stratos session or the subsystem API key in X-API-Key."},
            status_code=401,
            headers={"WWW-Authenticate": "Bearer"},
        )
    row = cloud.get_service_by_route(sid, slug)
    if not row:
        return JSONResponse({"detail": f"No service '{slug}' in subsystem '{sid}'"}, status_code=404)
    if row["instance_status"] not in ("running",):
        return JSONResponse(
            {"detail": f"Upstream instance '{row['instance_name']}' is not running (status: {row['instance_status']})", "gateway": "stratos"},
            status_code=503,
        )
    upstream = cloud.upstream_url(row["target_node"], int(row["host_port"]))
    url = upstream.rstrip("/") + "/" + rest.lstrip("/")
    headers = {k: v for k, v in request.headers.items() if k.lower() not in STRIP_REQUEST}
    headers["X-Stratos-Service"] = row["slug"]
    headers["X-Forwarded-Prefix"] = f"/gw/{sid}/{slug}"
    headers.setdefault("User-Agent", "Stratos-Gateway/1.0")
    params: list[tuple[str, Any]] = list(request.query_params.multi_items())

    try:
        body = await request.body()
        async with httpx.AsyncClient(timeout=httpx.Timeout(30.0, connect=5.0), follow_redirects=False, trust_env=False) as client:
            upstream_resp = await client.request(
                request.method, url, headers=headers, params=params, content=body if body else None,
            )
    except httpx.TimeoutException:
        return JSONResponse({"detail": "Upstream timed out", "gateway": "stratos", "upstream": upstream}, status_code=504)
    except httpx.HTTPError as exc:
        return JSONResponse(
            {"detail": f"Upstream unreachable: {exc.__class__.__name__}", "gateway": "stratos", "upstream": upstream},
            status_code=502,
        )
    except Exception as exc:
        return JSONResponse({"detail": f"Gateway error: {exc}", "gateway": "stratos"}, status_code=500)

    out_headers = {k: v for k, v in upstream_resp.headers.items() if k.lower() not in STRIP_RESPONSE}
    out_headers["X-Stratos-Gateway"] = f"{row['subsystem_id']}/{row['slug']}"
    out_headers["X-Stratos-Auth"] = via
    return Response(content=upstream_resp.content, status_code=upstream_resp.status_code, headers=out_headers)


@router.api_route("/gw/{sid}/{slug}", methods=METHODS)
async def gateway_root(request: Request, sid: str, slug: str) -> Response:
    return await _proxy(request, sid, slug, "")


@router.api_route("/gw/{sid}/{slug}/{rest:path}", methods=METHODS)
async def gateway_path(request: Request, sid: str, slug: str, rest: str) -> Response:
    return await _proxy(request, sid, slug, rest)
