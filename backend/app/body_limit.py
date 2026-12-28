"""Limits how much of a request the app will hold in memory."""

from fastapi import HTTPException
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers
from starlette.requests import Request
from starlette.responses import JSONResponse

from app.database import get_db_context
from app.services.auth import get_current_principal

MAX_BODY_BYTES = 25 * 1024 * 1024
# Plenty for signing in or choosing a password, the only things to send without an account.
MAX_SIGNED_OUT_BODY_BYTES = 64 * 1024


def _sign_in_problem(scope):
    """The reply for a request that isn't allowed a >64 KB body, or None if it is."""
    try:
        with get_db_context() as conn:
            principal = get_current_principal(Request(scope), conn)
    except HTTPException as exc:
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})
    if principal.role == "viewer":
        return JSONResponse(
            status_code=413,
            content={"detail": "Viewer accounts cannot send requests larger than 64 KB."},
        )
    return None


class BodyLimitMiddleware:
    """FastAPI reads a JSON body before it checks who sent it, so without this anybody could fill the memory.

    The size is checked as the body arrives, because the length a sender declares can be missing."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        headers = Headers(scope=scope) if scope["type"] == "http" else {}
        if "content-length" not in headers and "transfer-encoding" not in headers:
            await self.app(scope, receive, send)
            return

        declared = headers.get("content-length", "")
        size = int(declared) if declared.isdigit() else 0
        allowed, arrived, chunks, more = MAX_SIGNED_OUT_BODY_BYTES, 0, [], True
        while True:
            refusal = None
            if size > MAX_BODY_BYTES:
                refusal = JSONResponse(status_code=413, content={"detail": "That is too large to send. The limit is 25 MB."})
            elif size > allowed:
                refusal = await run_in_threadpool(_sign_in_problem, scope)
                allowed = MAX_BODY_BYTES
            if refusal:
                await refusal(scope, receive, send)
                return
            if not more:
                break
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            chunks.append(message.get("body", b""))
            arrived += len(chunks[-1])
            size = max(size, arrived)
            more = message.get("more_body", False)

        waiting = [{"type": "http.request", "body": b"".join(chunks), "more_body": False}]
        chunks.clear()

        async def receive_again():
            return waiting.pop() if waiting else await receive()

        await self.app(scope, receive_again, send)
