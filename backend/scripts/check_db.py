import asyncio

from sqlalchemy import text

from app.core.event_loop import configure_event_loop_policy
from app.db.session import engine


async def check_database() -> int:
    async with engine.connect() as connection:
        result = await connection.execute(text("SELECT 1"))
        return result.scalar_one()


async def main() -> None:
    try:
        print(await check_database())
    finally:
        await engine.dispose()


if __name__ == "__main__":
    configure_event_loop_policy()
    asyncio.run(main())
