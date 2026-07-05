# PayFlow

**English** | [Русский](README.ru.md)

Async payment backend: accepts payments via REST, processes them through a message queue, notifies merchants via webhook.

[![CI](https://github.com/usgor/PayFlow/actions/workflows/ci.yml/badge.svg)](https://github.com/usgor/PayFlow/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/python-3.12+-blue)](https://www.python.org/)

## Tech stack

| Layer | Technologies |
|-------|-------------|
| **API** | Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2 async |
| **Messaging** | RabbitMQ, FastStream |
| **Database** | PostgreSQL 16, Alembic |
| **Workers** | Outbox dispatcher, payment consumer |
| **Testing** | pytest, pytest-asyncio, testcontainers |
| **Quality** | ruff (lint + format), mypy, GitHub Actions, Docker |

## Architecture

```text
HTTP (routers)
    -> services        orchestration, idempotency, webhooks
    -> repositories    SQLAlchemy queries
    -> models          ORM mapping
workers/              outbox dispatcher, consumer, optional workers
infrastructure/       RabbitMQ topology, FastStream broker, HTTP client
```

| Directory | Responsibility |
|-----------|----------------|
| `app/api/` | Routes, auth, OpenAPI |
| `app/services/` | Payment creation and processing, webhooks, idempotency |
| `app/repositories/` | Outbox, payments |
| `app/workers/` | Dispatcher, consumer |
| `app/infrastructure/` | RabbitMQ, FastStream |
| `app/core/` | Config, logging, health checks |

## Features

### Core requirements

- Payment entity (id, amount, currency, description, metadata, status)
- Currencies RUB / USD / EUR
- Statuses pending / succeeded / failed
- Idempotency key (`X-Idempotency-Key`)
- Webhook URL
- `created_at`, `processed_at`
- `POST /api/v1/payments` → 202 for new payment, 200 on idempotent replay
- `GET /api/v1/payments/{id}`
- Authentication (`X-API-Key`)
- Outbox pattern
- RabbitMQ event `payments.new`
- Consumer: processing + webhook delivery
- Retry logic (gateway + webhook + consumer)
- DLQ after 3 failures
- PostgreSQL + Alembic migrations
- FastAPI + Pydantic v2
- SQLAlchemy 2.0 async
- Docker Compose environment

### Optional extensions (optional mode)

Disabled by default (`PORTFOLIO_EXTENSIONS_ENABLED=false`).

| Area | Description |
|------|-------------|
| Ops API | Metrics, queues, DLQ inspection/replay, payment trace |
| Reconciliation worker | Recovery of stale / ambiguous payments |
| Webhook outbox | Separate delivery worker |
| Observability | Prometheus `/metrics`, structured logging, correlation id |
| Reliability | DLQ fallback storage, retry policies, idempotency scopes |
| Security | HMAC webhooks, SSRF protection, API/Ops auth separation |
| Infrastructure | Redis rate limiting, config hardening |
| CI/CD | lint, mypy, tests, security scan, docker smoke tests |
| Testing | unit/integration tests |

```bash
# .env
PORTFOLIO_EXTENSIONS_ENABLED=true
WEBHOOK_OUTBOX_ENABLED=true   # optional

docker compose -f docker-compose.yml -f docker-compose.extensions.yml up --build -d
```

## Security

| Area | Implementation |
|------|----------------|
| **API authentication** | `X-API-Key` on all payment endpoints; keys validated at startup |
| **Ops access** | `X-Ops-Key` for `/api/v1/ops/*` and `/metrics`; in production also `OPS_ALLOWED_IPS` or `OPS_MTLS_HEADER` |
| **Idempotency** | `X-Idempotency-Key` + unique DB constraint; scope bound to API key hash |
| **Validation** | Pydantic v2 on all inputs; structured errors (`401`, `409`, `422`) |
| **Currencies** | `RUB`, `USD`, `EUR` (`Currency` enum) |
| **Webhook SSRF** | `webhook_url` checks: block private IPs, DNS rebinding, optional domain allowlist |
| **HMAC webhooks** | Payload signing (`X-PayFlow-Signature`) when `WEBHOOK_SIGNING_SECRET` is set |
| **Rate limiting** | Sliding-window limits via Redis (`RATE_LIMIT_ENABLED=true` in optional mode) |
| **Tracing** | `X-Correlation-Id` on every request/response |
| **Security headers** | HSTS, CSP, etc. in production (`APP_ENV=prod`) |
| **Secrets** | CI checks that `.env` is not tracked and `.env.example` has no placeholder keys |

## Installation

- Requires Python **3.12+**
- Choose pip or [uv](https://docs.astral.sh/uv/)

### Quick start

```bash
git clone https://github.com/franckmon/payflow.git
cd payflow
cp .env.example .env
docker compose up --build -d
```

### Local development

#### Option 1: pip

```bash
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate
cp .env.example .env
pip install -r requirements-dev.lock
docker compose up -d postgres rabbitmq
docker compose run --rm migrate
uvicorn app.main:app --reload
python -m app.workers.outbox_dispatcher  # separate terminal
python -m app.workers.payment_consumer   # separate terminal
```

#### Option 2: uv

```bash
# Install uv
# or use the installer
curl -LsSf https://astral.sh/uv/install.sh | sh
# bootstrap local environment via uv
./scripts/uv-dev-setup.sh
cp .env.example .env
docker compose up -d postgres rabbitmq
docker compose run --rm migrate
uv run uvicorn app.main:app --reload
uv run python -m app.workers.outbox_dispatcher  # separate terminal
uv run python -m app.workers.payment_consumer   # separate terminal
```

Create a payment:

```bash
curl -X POST http://localhost:8000/api/v1/payments \
  -H "X-API-Key: pk_payflow_docker_dev_api_key_32chars_v1ab" \
  -H "X-Idempotency-Key: demo-$(uuidgen)" \
  -H "Content-Type: application/json" \
  -d '{
    "amount": "100.00",
    "currency": "USD",
    "description": "demo payment",
    "metadata": {},
    "webhook_url": "https://httpbin.org/post"
  }'
```

Get payment status:

```bash
curl http://localhost:8000/api/v1/payments/{id} \
  -H "X-API-Key: pk_payflow_docker_dev_api_key_32chars_v1ab"
```

## CI pipeline

Triggered on push and pull request to `main`:

| Job | Checks |
|-----|--------|
| **lint** | `ruff check`, `ruff format`, `mypy`, `verify_lockfile.py`, import safety, secret/env safety, `pip-audit` |
| **test** | Alembic migrations + `pytest` with **90%** coverage gate (314 tests: unit + integration) |
| **docker** | Docker build + Trivy (CRITICAL/HIGH) + dev compose smoke + prod compose network isolation smoke |

- CI sets `TEST_DATABASE_URL` and `TEST_RABBITMQ_URL` for integration tests
- Locally, `pytest tests/unit` runs without Docker/Postgres

### Local quality checks

```bash
uv run ruff check app tests
uv run ruff format --check app tests
uv run mypy app
uv run bandit -r app -ll        # recommended before release; not run in CI
uv run pytest tests/unit -q          # no Docker/Postgres required
uv run pytest tests/integration -q   # requires Docker or TEST_DATABASE_URL
uv run pytest -q                     # full suite
```

## API

### Core endpoints

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| `POST` | `/api/v1/payments` | `X-API-Key`, `X-Idempotency-Key` | Create payment |
| `GET` | `/api/v1/payments/{id}` | `X-API-Key` | Get payment status |
| `GET` | `/live` | — | Liveness check |
| `GET` | `/ready` | — | Readiness check (DB + RabbitMQ + Redis in optional mode) |
| `GET` | `/health` | — | Health check without dependency checks |

### Optional endpoints (optional mode)

- Available when `PORTFOLIO_EXTENSIONS_ENABLED=true`
- Auth: `X-Ops-Key` header

| Method | Path | Description |
|--------|------|-------------|
| `GET` | `/api/v1/ops/metrics` | Aggregated operational metrics |
| `GET` | `/api/v1/ops/outbox` | Outbox status counts |
| `GET` | `/api/v1/ops/queues` | RabbitMQ queue depths |
| `GET` | `/api/v1/ops/dlq` | Inspect DLQ messages |
| `POST` | `/api/v1/ops/dlq/replay` | Replay messages from DLQ |
| `GET` | `/api/v1/ops/payments/{id}/trace` | End-to-end payment trace |
| `POST` | `/api/v1/ops/outbox/replay-failed` | Reset failed outbox → pending |
| `GET` | `/api/v1/ops/webhook-outbox` | Webhook outbox status counts |
| `POST` | `/api/v1/ops/webhook-outbox/replay-failed` | Reset failed webhook outbox → pending |
| `GET` | `/metrics` | Prometheus text exposition (`X-Ops-Key`) |

POST replay endpoints are protected by cooldown (`OPS_ACTION_COOLDOWN_SECONDS`, default 60 s)

Documentation: `http://localhost:8000/docs`

## Project layout

```text
payflow/
├── app/                           # FastAPI application + workers
│   ├── api/                       # Routes, schemas, deps
│   ├── services/                  # Business logic
│   ├── repositories/              # SQLAlchemy queries (payments, outbox)
│   ├── models/                    # ORM models
│   ├── workers/                   # Dispatcher, consumer, optional workers
│   ├── infrastructure/            # RabbitMQ, FastStream, HTTP client
│   ├── extras/                    # Optional mode: PSP gateway, reconciliation
│   └── core/                      # Config, logging, security, health
├── tests/
│   ├── unit/                      # Isolated tests (mocks, no DB)
│   ├── integration/               # Tests with Postgres/RabbitMQ fixtures
│   └── support/                   # Test helpers (env, broker, database)
├── alembic/                       # Database migrations
├── scripts/
│   ├── uv-dev-setup.sh            # uv local dev bootstrap
│   └── verify_lockfile.py         # CI: lockfile consistency check
├── docker-compose.yml             # Default stack (test assignment)
├── docker-compose.extensions.yml  # Optional mode: Redis, webhook-dispatcher, reconciliation
├── docker-compose.prod.yml        # Production stack (no published DB/broker ports)
├── pyproject.toml                 # ruff, mypy, pytest, coverage, uv metadata
├── .python-version                # Python 3.12 for uv / pyenv
├── requirements.txt
├── requirements-dev.txt
├── requirements.lock
├── requirements-dev.lock
└── .github/workflows/ci.yml       # CI pipeline
```

## License

MIT
