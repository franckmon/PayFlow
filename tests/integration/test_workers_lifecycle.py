import asyncio
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.services.payment_gateway import MockPaymentGateway
from app.services.reconciliation_service import ReconciliationResult
from app.workers.outbox_dispatcher import OutboxDispatcher
from app.workers.payment_consumer import PaymentConsumer
from app.workers.reconciliation_worker import ReconciliationWorker
from app.workers.webhook_dispatcher import WebhookDispatcher


@pytest.mark.asyncio
async def test_outbox_dispatcher_run_stops_and_recovers(
    session_factory: async_sessionmaker[AsyncSession],
    mock_publisher: AsyncMock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dispatcher = OutboxDispatcher(
        session_factory,
        mock_publisher,
        poll_interval_seconds=0.01,
        heartbeat_interval_seconds=10_000,
    )
    iterations = 0

    async def process_batch() -> bool:
        nonlocal iterations
        iterations += 1
        dispatcher.stop()
        return False

    monkeypatch.setattr(dispatcher, "_process_batch", process_batch)
    monkeypatch.setattr(
        dispatcher,
        "_recover_failed_events",
        AsyncMock(side_effect=[None, RuntimeError("recover failed")]),
    )
    monkeypatch.setattr("app.workers.outbox_dispatcher.asyncio.sleep", AsyncMock())

    await dispatcher.run()
    assert iterations >= 1


@pytest.mark.asyncio
async def test_outbox_dispatcher_heartbeat_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    dispatcher = OutboxDispatcher(AsyncMock(), AsyncMock(), heartbeat_interval_seconds=0.01)
    dispatcher._running = True
    monkeypatch.setattr(
        "app.workers.outbox_dispatcher.asyncio.sleep",
        AsyncMock(side_effect=[None, asyncio.CancelledError()]),
    )
    with pytest.raises(asyncio.CancelledError):
        await dispatcher._heartbeat_loop()


@pytest.mark.asyncio
async def test_webhook_dispatcher_run_handles_loop_errors(
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dispatcher = WebhookDispatcher(
        session_factory,
        poll_interval_seconds=0.01,
        heartbeat_interval_seconds=10_000,
    )
    calls = 0

    async def process_batch() -> bool:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("boom")
        dispatcher.stop()
        return False

    monkeypatch.setattr(dispatcher, "_process_batch", process_batch)
    monkeypatch.setattr(dispatcher, "_recover_failed_events", AsyncMock(return_value=None))
    monkeypatch.setattr("app.workers.webhook_dispatcher.asyncio.sleep", AsyncMock())

    await dispatcher.run()
    assert calls >= 2


@pytest.mark.asyncio
async def test_webhook_dispatcher_process_batch_applies_backoff(
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dispatcher = WebhookDispatcher(session_factory, batch_size=2)
    monkeypatch.setattr(
        dispatcher,
        "_process_one",
        AsyncMock(side_effect=[(True, 0.5), (False, 0.0)]),
    )
    sleep_mock = AsyncMock()
    monkeypatch.setattr("app.workers.webhook_dispatcher.asyncio.sleep", sleep_mock)

    processed = await dispatcher._process_batch()

    assert processed is True
    sleep_mock.assert_awaited_once_with(0.5)


@pytest.mark.asyncio
async def test_webhook_dispatcher_recover_failed_events_logs(
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dispatcher = WebhookDispatcher(session_factory, batch_size=1)
    with patch(
        "app.workers.webhook_dispatcher.WebhookOutboxRepository.recover_failed_events",
        new=AsyncMock(return_value=2),
    ):
        await dispatcher._recover_failed_events()


@pytest.mark.asyncio
async def test_reconciliation_worker_run_completes_cycle(
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    worker = ReconciliationWorker(
        session_factory,
        "amqp://guest:guest@localhost:5672/",
        poll_interval_seconds=0.01,
        heartbeat_interval_seconds=10_000,
    )
    result = ReconciliationResult(
        payments_retried=1,
        outbox_recovered=0,
        webhook_recovered=0,
        dlq_fallback_replayed=0,
    )

    async def run_cycle() -> ReconciliationResult:
        worker.stop()
        return result

    monkeypatch.setattr(worker, "_run_cycle", run_cycle)
    monkeypatch.setattr("app.workers.reconciliation_worker.asyncio.sleep", AsyncMock())

    await worker.run()


@pytest.mark.asyncio
async def test_reconciliation_worker_run_handles_cycle_errors(
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    worker = ReconciliationWorker(
        session_factory,
        "amqp://guest:guest@localhost:5672/",
        poll_interval_seconds=0.01,
        heartbeat_interval_seconds=10_000,
    )
    calls = 0

    async def run_cycle() -> ReconciliationResult:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("cycle failed")
        worker.stop()
        return ReconciliationResult()

    monkeypatch.setattr(worker, "_run_cycle", run_cycle)
    monkeypatch.setattr("app.workers.reconciliation_worker.asyncio.sleep", AsyncMock())

    await worker.run()
    assert calls >= 2


@pytest.mark.asyncio
async def test_payment_consumer_run_starts_faststream(
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    consumer = PaymentConsumer(
        session_factory,
        "amqp://guest:guest@localhost:5672/",
        MockPaymentGateway(),
        heartbeat_interval_seconds=10_000,
    )
    consumer._dlq_publisher.connect = AsyncMock()
    consumer._dlq_publisher.close = AsyncMock()
    consumer._app.run = AsyncMock()
    monkeypatch.setattr(consumer, "_heartbeat_loop", AsyncMock())

    await consumer.run()
    consumer._app.run.assert_awaited_once()


@pytest.mark.asyncio
async def test_payment_consumer_heartbeat_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    consumer = PaymentConsumer(
        AsyncMock(),
        "amqp://guest:guest@localhost:5672/",
        MockPaymentGateway(),
        heartbeat_interval_seconds=0.01,
    )
    consumer._running = True
    monkeypatch.setattr(
        "app.workers.payment_consumer.asyncio.sleep",
        AsyncMock(side_effect=[None, asyncio.CancelledError()]),
    )
    with pytest.raises(asyncio.CancelledError):
        await consumer._heartbeat_loop()
