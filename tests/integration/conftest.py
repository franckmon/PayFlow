from __future__ import annotations

import asyncio
import contextlib
import os
from collections.abc import AsyncGenerator, Awaitable, Callable

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from app.core.config import get_settings
from app.db.session import get_session
from app.main import create_app
from tests.support.broker import resolve_rabbitmq_url, stop_rabbitmq_container
from tests.support.database import (
    resolve_database_url,
    run_migrations,
    stop_postgres_container,
)
from tests.support.rabbitmq_topology import (
    ensure_payments_topology,
    purge_payments_queue,
)

pytestmark = pytest.mark.integration

_DB_FIXTURES = frozenset(
    {
        "database_url",
        "migrated_database",
        "session_factory",
        "db_session",
        "no_autoflush_db_session",
        "api_client",
        "portfolio_api_client",
    }
)

_TRUNCATE_SQL = text(
    "TRUNCATE TABLE audit_events, dlq_fallback, webhook_outbox, "
    "outbox, payments RESTART IDENTITY CASCADE"
)


def _uses_database(request: pytest.FixtureRequest) -> bool:
    return bool(_DB_FIXTURES.intersection(request.fixturenames))


@pytest.fixture(autouse=True)
def clear_settings_cache() -> None:
    """Reset settings LRU cache before and after every integration test."""
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture(scope="session")
def database_url() -> str:
    return resolve_database_url()


@pytest.fixture(scope="session")
def migrated_database(database_url: str) -> str:
    """Apply DB URL and run migrations once per session."""
    os.environ["DATABASE_URL"] = database_url
    get_settings.cache_clear()
    run_migrations(database_url)
    get_settings.cache_clear()
    return database_url


@pytest.fixture(scope="session")
def rabbitmq_url() -> str:
    url = resolve_rabbitmq_url()
    os.environ["RABBITMQ_URL"] = url
    get_settings.cache_clear()
    return url


@pytest_asyncio.fixture
async def session_factory(
    migrated_database: str,
) -> AsyncGenerator[async_sessionmaker[AsyncSession], None]:
    """Fresh NullPool engine per test — safe in mixed unit+integration runs."""
    eng = create_async_engine(
        migrated_database,
        echo=False,
        poolclass=NullPool,
        pool_pre_ping=True,
    )
    factory = async_sessionmaker(eng, class_=AsyncSession, expire_on_commit=False)
    yield factory
    await eng.dispose()


@pytest_asyncio.fixture(autouse=True)
async def isolate_database_tables(
    request: pytest.FixtureRequest,
    migrated_database: str,
) -> AsyncGenerator[None, None]:
    """Truncate tables before each DB test — avoids teardown races with open sessions."""
    if not _uses_database(request):
        yield
        return

    eng = create_async_engine(
        migrated_database,
        echo=False,
        poolclass=NullPool,
        pool_pre_ping=True,
    )
    async with eng.begin() as conn:
        await conn.execute(_TRUNCATE_SQL)
    await eng.dispose()
    yield


@pytest_asyncio.fixture
async def db_session(
    session_factory: async_sessionmaker[AsyncSession],
) -> AsyncGenerator[AsyncSession, None]:
    """Dedicated session per test; uncommitted work is rolled back on exit."""
    async with session_factory() as session:
        yield session
        await session.rollback()


@pytest_asyncio.fixture
async def no_autoflush_db_session(db_session: AsyncSession) -> AsyncGenerator[AsyncSession, None]:
    """db_session with autoflush disabled for race-sensitive repository tests."""
    with db_session.no_autoflush:
        yield db_session


def _build_session_override(
    session_factory: async_sessionmaker[AsyncSession],
):
    async def override_get_session() -> AsyncGenerator[AsyncSession, None]:
        async with session_factory() as session:
            yield session

    return override_get_session


@pytest_asyncio.fixture
async def api_client(
    session_factory: async_sessionmaker[AsyncSession],
) -> AsyncGenerator[AsyncClient, None]:
    app = create_app()
    app.dependency_overrides[get_session] = _build_session_override(session_factory)

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client

    app.dependency_overrides.clear()


@pytest_asyncio.fixture
async def portfolio_api_client(
    monkeypatch: pytest.MonkeyPatch,
    session_factory: async_sessionmaker[AsyncSession],
) -> AsyncGenerator[AsyncClient, None]:
    monkeypatch.setenv("PORTFOLIO_EXTENSIONS_ENABLED", "true")
    monkeypatch.setenv("WEBHOOK_OUTBOX_ENABLED", "true")
    get_settings.cache_clear()
    app = create_app()
    app.dependency_overrides[get_session] = _build_session_override(session_factory)

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client

    app.dependency_overrides.clear()


@pytest.fixture
def test_settings():
    return get_settings()


@pytest_asyncio.fixture
async def clean_rabbitmq(rabbitmq_url: str) -> AsyncGenerator[str, None]:
    """Purge payments queue before tests that consume real RabbitMQ messages."""
    await ensure_payments_topology(rabbitmq_url)
    await purge_payments_queue(rabbitmq_url)
    yield rabbitmq_url


@pytest_asyncio.fixture
async def managed_background_tasks() -> AsyncGenerator[
    Callable[[Awaitable[None]], asyncio.Task[None]], None
]:
    """Schedule background worker coroutines; cancel and await on teardown."""
    tasks: list[asyncio.Task[None]] = []

    def schedule(coro: Awaitable[None]) -> asyncio.Task[None]:
        task = asyncio.create_task(coro)
        tasks.append(task)
        return task

    yield schedule

    for task in tasks:
        if not task.done():
            task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    stop_postgres_container()
    stop_rabbitmq_container()
