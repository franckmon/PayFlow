from unittest.mock import AsyncMock, patch

from app.workers import healthcheck


def _run_and_close_coroutine(coro):
    coro.close()
    return True


def _run_and_close_coroutine_false(coro):
    coro.close()
    return False


def test_worker_healthcheck_database_success() -> None:
    with (
        patch(
            "app.core.health.checks.check_database",
            new=AsyncMock(return_value=True),
        ),
        patch(
            "app.core.health.checks.check_rabbitmq",
            new=AsyncMock(return_value=True),
        ),
    ):
        assert __import__("asyncio").run(healthcheck._run_checks()) is True


def test_worker_healthcheck_fails_when_rabbitmq_down() -> None:
    with (
        patch(
            "app.core.health.checks.check_database",
            new=AsyncMock(return_value=True),
        ),
        patch(
            "app.core.health.checks.check_rabbitmq",
            new=AsyncMock(return_value=False),
        ),
    ):
        assert __import__("asyncio").run(healthcheck._run_checks()) is False


def test_worker_healthcheck_main_exits_zero() -> None:
    with (
        patch(
            "app.workers.healthcheck.asyncio.run",
            side_effect=_run_and_close_coroutine,
        ) as run_mock,
        patch("app.workers.healthcheck.sys.exit") as exit_mock,
    ):
        healthcheck.main()
    run_mock.assert_called_once()
    exit_mock.assert_called_once_with(0)


def test_worker_healthcheck_main_exits_one_on_failure() -> None:
    with (
        patch(
            "app.workers.healthcheck.asyncio.run",
            side_effect=_run_and_close_coroutine_false,
        ),
        patch("app.workers.healthcheck.sys.exit") as exit_mock,
    ):
        healthcheck.main()
    exit_mock.assert_called_once_with(1)
