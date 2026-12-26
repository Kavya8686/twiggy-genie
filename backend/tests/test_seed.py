import asyncio

from sqlalchemy import text

from app.core.event_loop import configure_event_loop_policy
from app.db.session import engine


async def _fetch_seed_counts() -> tuple[int, int, int, int, int, int]:
    async with engine.connect() as connection:
        result = await connection.execute(
            text(
                """
                SELECT
                    (SELECT count(*) FROM restaurants) AS restaurants,
                    (SELECT count(*) FROM dishes) AS dishes,
                    (SELECT count(*) FROM restaurants WHERE NOT is_open)
                        AS closed_restaurants,
                    (SELECT count(*) FROM restaurants
                     WHERE close_time < open_time) AS overnight_restaurants,
                    (SELECT count(*) FROM dishes
                     WHERE 'fish' = ANY(allergens)) AS fish_allergen_dishes,
                    (SELECT count(*) FROM dishes d
                     LEFT JOIN restaurants r ON r.id = d.restaurant_id
                     WHERE r.id IS NULL) AS dishes_without_restaurant
                """
            )
        )
        return result.one()


def test_seeded_database_counts() -> None:
    configure_event_loop_policy()
    counts = asyncio.run(_fetch_seed_counts())

    assert counts == (120, 3000, 9, 12, 93, 0)
