"""ASGI middleware. Plain ASGI rather than BaseHTTPMiddleware, which buffers streamed responses
and would hold back the server-sent events of /ask."""

import logging
import re
from collections.abc import MutableMapping
from typing import Any

from dbsay.ids import new_id
from starlette.datastructures import Headers, MutableHeaders
from starlette.exceptions import HTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

logger = logging.getLogger(__name__)

REQUEST_ID_HEADER = "x-request-id"
# A caller's id is kept only if it is short and plain, so it can't smuggle text into logs.
SAFE_REQUEST_ID = re.compile(r"[A-Za-z0-9._-]{1,64}")


class RequestId:
    """Give every request an id: the caller's `X-Request-ID` if it is safe, else a new one.

    The id is in `scope["state"]["request_id"]` and in the response header.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        given = Headers(scope=scope).get(REQUEST_ID_HEADER, "")
        request_id = given if SAFE_REQUEST_ID.fullmatch(given) else new_id()
        state: MutableMapping[str, Any] = scope.setdefault("state", {})
        state["request_id"] = request_id

        async def send_with_id(message: Message) -> None:
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message)[REQUEST_ID_HEADER] = request_id
            await send(message)

        await self.app(scope, receive, send_with_id)


# Answers hold a tenant's schema, SQL and rows: no cache keeps them, no page frames them, no
# browser guesses their type, and no link from the dashboard sends their address anywhere.
SECURITY_HEADERS = {
    "x-content-type-options": "nosniff",
    "cache-control": "no-store",
    "referrer-policy": "no-referrer",
    "x-frame-options": "DENY",
}


class SecurityHeaders:
    """Add `SECURITY_HEADERS` to every answer that doesn't set its own value."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name, value in SECURITY_HEADERS.items():
                    if name not in headers:
                        headers[name] = value
            await send(message)

        await self.app(scope, receive, send_with_headers)


class BodyLimit:
    """Refuse a request body over `max_bytes` with 413, whether or not it declares its length."""

    def __init__(self, app: ASGIApp, max_bytes: int) -> None:
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        declared = Headers(scope=scope).get("content-length")
        if declared is not None and declared.isdigit() and int(declared) > self.max_bytes:
            await self._too_large(scope, send)
            return
        received = 0

        async def counted() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_bytes:
                    raise HTTPException(413, self._message)
            return message

        await self.app(scope, counted, send)

    @property
    def _message(self) -> str:
        return f"the request body is over {self.max_bytes} bytes"

    async def _too_large(self, scope: Scope, send: Send) -> None:
        from fastapi.responses import JSONResponse

        from dbsay_api.errors import error_body

        response = JSONResponse(error_body("request_too_large", self._message), status_code=413)
        await response(scope, _no_body, send)


async def _no_body() -> Message:
    return {"type": "http.request", "body": b"", "more_body": False}


class CatchUnexpected:
    """Answer any unhandled exception with `internal_error`, and stop it there.

    Starlette's own catch-all handler re-raises after answering, so the server logs the
    traceback, and the text of an unexpected error may quote a DSN or a row. This logs the
    type and the path only.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = False

        async def watched(message: Message) -> None:
            nonlocal started
            started = started or message["type"] == "http.response.start"
            await send(message)

        try:
            await self.app(scope, receive, watched)
        except Exception as error:
            logger.error("unhandled error %s on %s", type(error).__name__, scope.get("path", ""))
            if started:
                return  # too late for a status code; the client sees a cut response
            await self._answer(scope, send)

    async def _answer(self, scope: Scope, send: Send) -> None:
        from fastapi.responses import JSONResponse

        from dbsay_api.errors import error_body

        body = error_body("internal_error", "something went wrong on our side; try again later")
        await JSONResponse(body, status_code=500)(scope, _no_body, send)
