from __future__ import annotations

import asyncio
import sys


async def _run_checks() -> bool:
    from app.core.health.checks import check_database, check_rabbitmq

    db_ok = await check_database()
    rabbitmq_ok = await check_rabbitmq()
    return db_ok and rabbitmq_ok


def main() -> None:
    ok = asyncio.run(_run_checks())
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
