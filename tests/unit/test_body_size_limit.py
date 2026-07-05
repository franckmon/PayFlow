from unittest.mock import AsyncMock

import pytest
from httpx import ASGITransport, AsyncClient
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from app.core.middleware.body_size_limit import (
    MAX_REQUEST_BODY_BYTES,
    BodySizeLimitMiddleware,
)


async def _echo(request: Request) -> Response:
    body = await request.body()
    return JSONResponse({"size": len(body)})


def _build_test_app(*, max_body_bytes: int = MAX_REQUEST_BODY_BYTES) -> Starlette:
    app = Starlette(routes=[Route("/echo", _echo, methods=["POST"])])
    return BodySizeLimitMiddleware(app, max_body_bytes=max_body_bytes)


@pytest.mark.asyncio
async def test_body_smaller_than_limit_allowed() -> None:
    body = b"x" * (MAX_REQUEST_BODY_BYTES - 1)
    app = _build_test_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post("/echo", content=body)
    assert response.status_code == 200
    assert response.json()["size"] == len(body)


@pytest.mark.asyncio
async def test_body_exactly_at_limit_allowed() -> None:
    body = b"x" * MAX_REQUEST_BODY_BYTES
    app = _build_test_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post("/echo", content=body)
    assert response.status_code == 200
    assert response.json()["size"] == MAX_REQUEST_BODY_BYTES


@pytest.mark.asyncio
async def test_body_larger_than_limit_rejected() -> None:
    body = b"x" * (MAX_REQUEST_BODY_BYTES + 1)
    app = _build_test_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post("/echo", content=body)
    assert response.status_code == 413
    assert response.json() == {"detail": "Request body too large"}


@pytest.mark.asyncio
async def test_body_larger_than_limit_rejected_without_content_length() -> None:
    body = b"x" * (MAX_REQUEST_BODY_BYTES + 1)
    app = _build_test_app()

    async def send_without_content_length() -> None:
        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "POST",
            "path": "/echo",
            "raw_path": b"/echo",
            "query_string": b"",
            "headers": [(b"host", b"test")],
            "client": ("testclient", 50000),
            "server": ("testserver", 80),
            "scheme": "http",
            "root_path": "",
        }
        sent_messages: list[dict] = []

        async def receive():
            return {"type": "http.request", "body": body, "more_body": False}

        async def send(message):
            sent_messages.append(message)

        await app(scope, receive, send)
        assert sent_messages[0]["type"] == "http.response.start"
        assert sent_messages[0]["status"] == 413

    await send_without_content_length()


@pytest.mark.asyncio
async def test_non_http_scope_passes_through() -> None:
    passed = False

    async def inner_app(scope, receive, send):
        nonlocal passed
        passed = True

    middleware = BodySizeLimitMiddleware(inner_app)
    await middleware({"type": "websocket"}, AsyncMock(), AsyncMock())
    assert passed is True


@pytest.mark.asyncio
async def test_invalid_content_length_header_falls_back_to_buffering() -> None:
    body = b"hello"
    app = _build_test_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(
            "/echo",
            content=body,
            headers={"content-length": "not-a-number"},
        )
    assert response.status_code == 200
    assert response.json()["size"] == len(body)


@pytest.mark.asyncio
async def test_negative_content_length_rejected() -> None:
    app = _build_test_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(
            "/echo",
            content=b"hello",
            headers={"content-length": "-1"},
        )
    assert response.status_code == 400
    assert response.json() == {"detail": "Invalid Content-Length header"}


@pytest.mark.asyncio
async def test_get_request_without_content_length_passes_through() -> None:
    app = Starlette(
        routes=[Route("/ping", lambda _request: JSONResponse({"ok": True}), methods=["GET"])]
    )
    app = BodySizeLimitMiddleware(app)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/ping")
    assert response.status_code == 200


@pytest.mark.asyncio
async def test_streaming_body_replayed_to_downstream_app() -> None:
    body = b"chunked-body"
    app = _build_test_app(max_body_bytes=1024)

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "path": "/echo",
        "raw_path": b"/echo",
        "query_string": b"",
        "headers": [(b"host", b"test")],
        "client": ("testclient", 50000),
        "server": ("testserver", 80),
        "scheme": "http",
        "root_path": "",
    }
    sent_messages: list[dict] = []
    chunks = [
        {"type": "http.request", "body": body[:5], "more_body": True},
        {"type": "http.request", "body": body[5:], "more_body": False},
    ]
    chunk_index = 0

    async def receive():
        nonlocal chunk_index
        message = chunks[chunk_index]
        chunk_index += 1
        return message

    async def send(message):
        sent_messages.append(message)

    await app(scope, receive, send)
    assert sent_messages[0]["status"] == 200


@pytest.mark.asyncio
async def test_streaming_body_exceeding_limit_rejected() -> None:
    app = _build_test_app(max_body_bytes=8)
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "path": "/echo",
        "raw_path": b"/echo",
        "query_string": b"",
        "headers": [(b"host", b"test")],
        "client": ("testclient", 50000),
        "server": ("testserver", 80),
        "scheme": "http",
        "root_path": "",
    }
    sent_messages: list[dict] = []

    async def receive():
        return {"type": "http.request", "body": b"x" * 16, "more_body": False}

    async def send(message):
        sent_messages.append(message)

    await app(scope, receive, send)
    assert sent_messages[0]["status"] == 413
