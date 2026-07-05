# PayFlow

[English](README.md) | **Русский**

Асинхронный платёжный backend: принимает платежи через REST, обрабатывает их через очередь сообщений, уведомляет мерчанта через webhook

[![CI](https://github.com/usgor/PayFlow/actions/workflows/ci.yml/badge.svg)](https://github.com/usgor/PayFlow/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/python-3.12+-blue)](https://www.python.org/)

## Стек

| Слой | Технологии |
|------|------------|
| **API** | Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2 async |
| **Messaging** | RabbitMQ, FastStream |
| **БД** | PostgreSQL 16, Alembic |
| **Workers** | Outbox dispatcher, payment consumer |
| **Тесты** | pytest, pytest-asyncio, testcontainers |
| **Качество** | ruff (lint + format), mypy, GitHub Actions, Docker |

## Архитектура

```text
HTTP (routers)
    -> services        оркестрация, идемпотентность, webhooks
    -> repositories    SQLAlchemy запросы
    -> models          ORM-маппинг
workers/              outbox dispatcher, consumer, optional workers
infrastructure/       RabbitMQ topology, FastStream broker, HTTP client
```

| Каталог | Назначение |
|---------|------------|
| `app/api/` | Роуты, auth, OpenAPI |
| `app/services/` | Создание и обработка платежей, webhooks, идемпотентность |
| `app/repositories/` | Outbox, payments |
| `app/workers/` | Dispatcher, consumer |
| `app/infrastructure/` | RabbitMQ, FastStream |
| `app/core/` | Конфиг, логирование, health checks |

## Возможности

### Основные требования

- Payment сущность (id, amount, currency, description, metadata, status)
- Валюты RUB / USD / EUR
- Статусы pending / succeeded / failed
- Idempotency key (X-Idempotency-Key)
- Webhook URL
- created_at, processed_at
- POST /api/v1/payments -> 202 для нового платежа и 200 при идемпотентном повторе
- GET /api/v1/payments/{id}
- Аутентификация (X-API-Key)
- Outbox pattern
- RabbitMQ event payments.new
- Consumer: обработка + webhook delivery
- Retry логика (gateway + webhook + consumer)
- DLQ после 3 ошибок
- PostgreSQL + Alembic migrations
- FastAPI + Pydantic v2
- SQLAlchemy 2.0 async
- Docker Compose окружение

### Расширенные возможности (optional mode)

Отключены по умолчанию (PORTFOLIO_EXTENSIONS_ENABLED=false)

| Область | Описание |
|---------|------------|
| Ops API | метрики, очереди, DLQ inspection/replay, payment trace |
| Reconciliation worker | обработка stale / ambiguous платежей |
| Webhook outbox | отдельный delivery worker |
| Observability | Prometheus /metrics, structured logging, correlation id |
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

## Безопасность

| Область | Реализация |
|---------|------------|
| **Аутентификация API** | `X-API-Key` для всех payment endpoints; ключи валидируются при старте |
| **Ops-доступ** | `X-Ops-Key` для `/api/v1/ops/*` и `/metrics`; в production дополнительно `OPS_ALLOWED_IPS` или `OPS_MTLS_HEADER` |
| **Идемпотентность** | `X-Idempotency-Key` + unique constraint в БД; scope привязан к hash API-ключа |
| **Валидация** | Pydantic v2 на всех входах; структурированные ошибки (`401`, `409`, `422`) |
| **Валюты** | `RUB`, `USD`, `EUR` (enum `Currency`) |
| **Webhook SSRF** | Проверка `webhook_url`: запрет private IP, DNS rebinding, опциональный allowlist доменов |
| **HMAC webhooks** | Подпись payload (`X-PayFlow-Signature`) при `WEBHOOK_SIGNING_SECRET` |
| **Rate limiting** | Sliding-window лимиты через Redis (`RATE_LIMIT_ENABLED=true` в optional mode) |
| **Трассировка** | `X-Correlation-Id` на каждом запросе/ответе |
| **Security headers** | HSTS, CSP и др. в production (`APP_ENV=prod`) |
| **Секреты** | CI проверяет отсутствие `.env` в git и placeholder-ключей в `.env.example` |

## Установка

- Требуется Python **3.12+**
- Выберите pip или [uv](https://docs.astral.sh/uv/)

### Запуск проекта

```bash
git clone https://github.com/franckmon/payflow.git
cd payflow
cp .env.example .env
docker compose up --build -d
```

### Локальный запуск

#### Вариант 1: pip

```bash
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate
cp .env.example .env
pip install -r requirements-dev.lock
docker compose up -d postgres rabbitmq
docker compose run --rm migrate
uvicorn app.main:app --reload
python -m app.workers.outbox_dispatcher  # в отдельном терминале
python -m app.workers.payment_consumer  # в отдельном терминале
```

#### Вариант 2: uv

```bash
# Установите uv
# или использовать установщик
curl -LsSf https://astral.sh/uv/install.sh | sh
# настройка локального окружения через uv
./scripts/uv-dev-setup.sh
cp .env.example .env
docker compose up -d postgres rabbitmq
docker compose run --rm migrate
uv run uvicorn app.main:app --reload
uv run python -m app.workers.outbox_dispatcher  # в отдельном терминале
uv run python -m app.workers.payment_consumer  # в отдельном терминале
```

Создать платёж:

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

Получить статус платежа:

```bash
curl http://localhost:8000/api/v1/payments/{id} \
  -H "X-API-Key: pk_payflow_docker_dev_api_key_32chars_v1ab"
```

## CI pipeline

Запускается при push и pull request в `main`:

| Job | Проверки |
|-----|----------|
| **lint** | `ruff check`, `ruff format`, `mypy`, `verify_lockfile.py`, import safety, secret/env safety, `pip-audit` |
| **test** | Alembic migrations + `pytest` с покрытием **90%** coverage (314 тестов: unit + integration) |
| **docker** | Docker build + Trivy (CRITICAL/HIGH) + dev compose smoke + prod compose network isolation smoke |

- CI задаёт `TEST_DATABASE_URL` и `TEST_RABBITMQ_URL` для integration-тестов
- Локально `pytest tests/unit` работает без Docker/Postgres

### Локальные проверки качества

```bash
uv run ruff check app tests
uv run ruff format --check app tests
uv run mypy app
uv run bandit -r app -ll        # рекомендуется перед релизом; не запускается в CI
uv run pytest tests/unit -q          # без Docker/Postgres
uv run pytest tests/integration -q   # нужен Docker или TEST_DATABASE_URL
uv run pytest -q                     # полный suite
```

## API

### Основные эндпойнты

| Метод | Путь | Auth | Описание |
|-------|------|------|----------|
| `POST` | `/api/v1/payments` | `X-API-Key`, `X-Idempotency-Key` | Создать платёж |
| `GET` | `/api/v1/payments/{id}` | `X-API-Key` | Получить статус платежа |
| `GET` | `/live` | — | Liveness check |
| `GET` | `/ready` | — | Readiness check (DB + RabbitMQ + Redis в optional mode) |
| `GET` | `/health` | — | Health check без проверки зависимостей |

### Расширенные эндпойнты (optional mode)

- Доступны при `PORTFOLIO_EXTENSIONS_ENABLED=true`
- Auth: заголовок `X-Ops-Key`

| Метод | Путь | Описание |
|-------|------|----------|
| `GET` | `/api/v1/ops/metrics` | Агрегированные операционные метрики |
| `GET` | `/api/v1/ops/outbox` | Счётчики outbox по статусам |
| `GET` | `/api/v1/ops/queues` | Глубина очередей RabbitMQ |
| `GET` | `/api/v1/ops/dlq` | Просмотр сообщений в DLQ |
| `POST` | `/api/v1/ops/dlq/replay` | Replay сообщений из DLQ |
| `GET` | `/api/v1/ops/payments/{id}/trace` | End-to-end trace платежа |
| `POST` | `/api/v1/ops/outbox/replay-failed` | Сброс failed outbox → pending |
| `GET` | `/api/v1/ops/webhook-outbox` | Счётчики webhook outbox |
| `POST` | `/api/v1/ops/webhook-outbox/replay-failed` | Сброс failed webhook outbox → pending |
| `GET` | `/metrics` | Prometheus text exposition (`X-Ops-Key`) |

POST replay-эндпойнты защищены cooldown (`OPS_ACTION_COOLDOWN_SECONDS`, по умолчанию 60 с)

Документация: `http://localhost:8000/docs`

## Структура проекта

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
│   ├── unit/                      # Изолированные тесты (моки, без БД)
│   ├── integration/               # Тесты с Postgres/RabbitMQ fixtures
│   └── support/                   # Test helpers (env, broker, database)
├── alembic/                       # Database migrations
├── scripts/
│   ├── uv-dev-setup.sh            # Bootstrap локального окружения через uv
│   └── verify_lockfile.py         # CI: проверка актуальности lock-файлов
├── docker-compose.yml             # Default stack (test assignment)
├── docker-compose.extensions.yml  # Optional mode: Redis, webhook-dispatcher, reconciliation
├── docker-compose.prod.yml        # Production stack (без публикации портов БД/broker)
├── pyproject.toml                 # ruff, mypy, pytest, coverage, uv metadata
├── .python-version                # Python 3.12 для uv / pyenv
├── requirements.txt
├── requirements-dev.txt
├── requirements.lock
├── requirements-dev.lock
└── .github/workflows/ci.yml       # CI pipeline
```

## Лицензия

MIT
