from __future__ import annotations

import os
import subprocess
import sys
from typing import Any

from tests.support.broker import rewrite_docker_internal_host
from tests.support.env import PROJECT_ROOT

_postgres_container: Any = None


def resolve_database_url() -> str:
    """Resolve async Postgres URL: TEST_DATABASE_URL → testcontainers → DATABASE_URL → localhost."""
    global _postgres_container
    if os.environ.get("TEST_DATABASE_URL"):
        return rewrite_docker_internal_host(os.environ["TEST_DATABASE_URL"])

    try:
        from testcontainers.postgres import PostgresContainer

        _postgres_container = PostgresContainer("postgres:16-alpine")
        _postgres_container.start()
        sync_url = _postgres_container.get_connection_url()
        if "+psycopg2" in sync_url:
            return sync_url.replace("+psycopg2", "+asyncpg")
        return sync_url.replace("postgresql://", "postgresql+asyncpg://")
    except Exception:
        env_url = os.environ.get("DATABASE_URL", "")
        if env_url and not env_url.rstrip("/").endswith("payflow_test"):
            return rewrite_docker_internal_host(env_url)
        return "postgresql+asyncpg://payflow:payflow@localhost:5432/payflow"


def run_migrations(database_url: str) -> None:
    env = os.environ.copy()
    env["DATABASE_URL"] = database_url
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=PROJECT_ROOT,
        env=env,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(f"alembic upgrade failed:\n{result.stderr}")


def stop_postgres_container() -> None:
    global _postgres_container
    if _postgres_container is not None:
        _postgres_container.stop()
        _postgres_container = None
