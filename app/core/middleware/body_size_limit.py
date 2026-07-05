from __future__ import annotations

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

MAX_REQUEST_BODY_BYTES = 64 * 1024

_BODY_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


class BodySizeLimitMiddleware:
    """Pure ASGI middleware — runs before FastAPI route handling."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        max_body_bytes: int = MAX_REQUEST_BODY_BYTES,
    ) -> None:
        self.app = app
        self.max_body_bytes = max_body_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        method = scope.get("method", "GET").upper()
        headers = dict(scope.get("headers", []))
        raw_content_length = headers.get(b"content-length")

        if raw_content_length is not None:
            try:
                content_length = int(raw_content_length)
            except ValueError:
                pass
            else:
                if content_length < 0:
                    await self._respond_400(scope, receive, send)
                    return
                if content_length > self.max_body_bytes:
                    await self._respond_413(scope, receive, send)
                    return
                await self.app(scope, receive, send)
                return

        if method not in _BODY_METHODS:
            await self.app(scope, receive, send)
            return

        buffered_messages: list[Message] = []
        total_bytes = 0
        while True:
            message = await receive()
            if message["type"] == "http.request":
                total_bytes += len(message.get("body", b""))
                if total_bytes > self.max_body_bytes:
                    await self._respond_413(scope, receive, send)
                    return
                buffered_messages.append(message)
                if not message.get("more_body", False):
                    break
                continue
            if message["type"] == "http.disconnect":
                buffered_messages.append(message)
                break
            buffered_messages.append(message)
            break

        message_index = 0

        async def replay_receive() -> Message:
            nonlocal message_index
            message = buffered_messages[message_index]
            message_index += 1
            return message

        await self.app(scope, replay_receive, send)

    async def _respond_400(self, scope: Scope, receive: Receive, send: Send) -> None:
        response = JSONResponse(
            status_code=400,
            content={"detail": "Invalid Content-Length header"},
        )
        await response(scope, receive, send)

    async def _respond_413(self, scope: Scope, receive: Receive, send: Send) -> None:
        response = JSONResponse(
            status_code=413,
            content={"detail": "Request body too large"},
        )
        await response(scope, receive, send)
