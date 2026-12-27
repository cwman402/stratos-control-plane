"""Unified HTTP gateway: /gw/<subsystem>/<service>/... routes to Linux or Windows targets."""
from __future__ import annotations

import os
from typing import Any

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, StreamingResponse

from . import auth, cloud, db

router = APIRouter()

HOP_BY_HOP = {
    "connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailers",
    "transfer-encoding", "upgrade", "host", "content-length",
}
STRIP_REQUEST = HOP_BY_HOP | {"cookie", "x-api-key", "authorization", "accept-encoding"}
STRIP_RESPONSE = HOP_BY_HOP | {"content-encoding"}

METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"]

# Ordinary gateway calls keep a bounded wait; OpenAI/Anthropic-compatible LLM routes can
# legitimately take minutes for a single non-streamed completion.
GATEWAY_READ_TIMEOUT = float(os.environ.get("STRATOS_GATEWAY_READ_TIMEOUT", "300"))
AI_READ_TIMEOUT = float(os.environ.get("STRATOS_GATEWAY_AI_READ_TIMEOUT", "1800"))


def _read_timeout(rest: str) -> float:
    clean = rest.lstrip("/")
    if clean == "v1" or clean.startswith("v1/") or clean == "api" or clean.startswith("api/"):
        return AI_READ_TIMEOUT
    return GATEWAY_READ_TIMEOUT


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


async def _proxy(request: Request, sid: str, slug: str, rest: str = "") -> StreamingResponse | JSONResponse:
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

    body = await request.body()
    timeout = httpx.Timeout(connect=5.0, read=_read_timeout(rest), write=60.0, pool=5.0)
    client = httpx.AsyncClient(timeout=timeout, follow_redirects=False, trust_env=False)
    try:
        upstream_req = client.build_request(
            request.method, url, headers=headers, params=params, content=body if body else None,
        )
        upstream_resp = await client.send(upstream_req, stream=True)
    except httpx.TimeoutException:
        await client.aclose()
        return JSONResponse({"detail": "Upstream timed out", "gateway": "stratos", "upstream": upstream}, status_code=504)
    except httpx.HTTPError as exc:
        await client.aclose()
        return JSONResponse(
            {"detail": f"Upstream unreachable: {exc.__class__.__name__}", "gateway": "stratos", "upstream": upstream},
            status_code=502,
        )
    except Exception as exc:
        await client.aclose()
        return JSONResponse({"detail": f"Gateway error: {exc}", "gateway": "stratos"}, status_code=500)

    out_headers = {k: v for k, v in upstream_resp.headers.items() if k.lower() not in STRIP_RESPONSE}
    out_headers["X-Stratos-Gateway"] = f"{row['subsystem_id']}/{row['slug']}"
    out_headers["X-Stratos-Auth"] = via
    if (upstream_resp.headers.get("content-type") or "").lower().startswith("text/event-stream"):
        out_headers["Cache-Control"] = "no-cache"
        out_headers["X-Accel-Buffering"] = "no"

    async def stream_body():
        try:
            # aiter_bytes() decodes any content-encoding; we stripped the header above.
            async for chunk in upstream_resp.aiter_bytes():
                if chunk:
                    yield chunk
        finally:
            await upstream_resp.aclose()
            await client.aclose()

    # StreamingResponse works for buffered JSON too, and passes SSE chunks through as they arrive.
    return StreamingResponse(stream_body(), status_code=upstream_resp.status_code, headers=out_headers)


@router.api_route("/gw/{sid}/{slug}", methods=METHODS)
async def gateway_root(request: Request, sid: str, slug: str):
    return await _proxy(request, sid, slug, "")


@router.api_route("/gw/{sid}/{slug}/{rest:path}", methods=METHODS)
async def gateway_path(request: Request, sid: str, slug: str, rest: str):
    return await _proxy(request, sid, slug, rest)
