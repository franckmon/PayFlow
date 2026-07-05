#!/usr/bin/env bash
# One-time local dev setup with uv — syncs requirements-dev.lock.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

VENV_DIR="${UV_PROJECT_ENVIRONMENT:-.venv}"

if ! command -v uv >/dev/null 2>&1; then
  echo "uv is not installed."
  echo "Install: https://docs.astral.sh/uv/getting-started/installation/"
  echo "  macOS: brew install uv"
  echo "  curl:  curl -LsSf https://astral.sh/uv/install.sh | sh"
  exit 1
fi

echo "Creating virtualenv at ${VENV_DIR} (Python 3.12)..."
uv venv --python 3.12 --allow-existing "${VENV_DIR}"

echo "Syncing dependencies from requirements-dev.lock..."
uv pip sync requirements-dev.lock

cat <<EOF

Done. PayFlow dev environment is ready.

Run API (after docker compose up + migrate):
  uv run uvicorn app.main:app --reload

Workers (separate terminals):
  uv run python -m app.workers.outbox_dispatcher
  uv run python -m app.workers.payment_consumer

Tests / lint:
  uv run pytest -q
  uv run ruff check app tests
  uv run mypy app

Tip: 'uv run' uses .venv automatically — no need to source activate.
EOF
