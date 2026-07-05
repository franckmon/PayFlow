import aio_pika
from sqlalchemy import text

from app.core.config import get_settings
from app.db.session import engine
from app.infrastructure.redis_client import check_redis as check_redis


async def check_database() -> bool:
    try:
        async with engine.connect() as connection:
            await connection.execute(text("SELECT 1"))
        return True
    except Exception:
        return False


async def check_rabbitmq() -> bool:
    settings = get_settings()
    connection = None
    try:
        connection = await aio_pika.connect_robust(settings.RABBITMQ_URL)
        return True
    except Exception:
        return False
    finally:
        if connection is not None and not connection.is_closed:
            await connection.close()
