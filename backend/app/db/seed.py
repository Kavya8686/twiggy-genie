import asyncio
import json
import re
from datetime import time
from pathlib import Path

from pydantic import BaseModel, ConfigDict, ValidationError, field_validator
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.event_loop import configure_event_loop_policy
from app.db.models import Dish, Restaurant
from app.db.session import async_session_factory, engine

DATA_DIR = Path(__file__).resolve().parents[2] / "data"
BATCH_SIZE = 500


class RestaurantRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    name: str
    city: str
    cuisine: str
    lat: float
    lng: float
    rating: float
    price_band: int
    is_open: bool
    open_hours: str
    description: str

    @field_validator("open_hours")
    @classmethod
    def validate_open_hours(cls, value: str) -> str:
        if not re.fullmatch(
            r"(?:[01]\d|2[0-3]):[0-5]\d-(?:[01]\d|2[0-3]):[0-5]\d",
            value,
        ):
            raise ValueError("must use HH:MM-HH:MM in 24-hour time")
        return value


class DishRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    restaurant_id: str
    name: str
    price: int
    veg_type: str
    jain_friendly: bool
    spice_level: int
    allergens: list[str]
    prep_minutes: int
    rating: float


def _read_records(filename: str) -> list[object]:
    records = json.loads((DATA_DIR / filename).read_text(encoding="utf-8"))
    if not isinstance(records, list):
        raise TypeError(f"{filename} must contain a JSON array")
    return records


def _validate_records[ModelT: BaseModel](
    records: list[object],
    model: type[ModelT],
    entity: str,
) -> list[ModelT]:
    validated = []
    for record in records:
        try:
            validated.append(model.model_validate(record))
        except ValidationError as error:
            record_id = (
                record.get("id", "<missing>")
                if isinstance(record, dict)
                else "<missing>"
            )
            details = "; ".join(
                f"{'.'.join(str(part) for part in item['loc'])}: {item['msg']}"
                for item in error.errors(include_input=False)
            )
            raise ValueError(
                f"Invalid {entity} record id={record_id!r}: {details}"
            ) from None
    return validated


def _restaurant_rows(records: list[RestaurantRecord]) -> list[dict[str, object]]:
    rows = []
    for record in records:
        row = record.model_dump(exclude={"open_hours"})
        opening, closing = record.open_hours.split("-")
        row["open_time"] = time.fromisoformat(opening)
        row["close_time"] = time.fromisoformat(closing)
        rows.append(row)
    return rows


def _dish_rows(records: list[DishRecord]) -> list[dict[str, object]]:
    rows = []
    for record in records:
        row = record.model_dump()
        if "fish" in record.name.casefold() and "fish" not in record.allergens:
            row["allergens"].append("fish")
        rows.append(row)
    return rows


async def _upsert_batches(
    session: AsyncSession,
    model: type[Restaurant] | type[Dish],
    rows: list[dict[str, object]],
) -> None:
    table = model.__table__
    for start in range(0, len(rows), BATCH_SIZE):
        statement = insert(table).values(rows[start : start + BATCH_SIZE])
        updates = {
            column.name: getattr(statement.excluded, column.name)
            for column in table.columns
            if column.name != "id"
        }
        await session.execute(
            statement.on_conflict_do_update(
                index_elements=[table.c.id],
                set_=updates,
            )
        )


async def seed() -> None:
    restaurants = _validate_records(
        _read_records("restaurants.json"),
        RestaurantRecord,
        "restaurant",
    )
    dishes = _validate_records(
        _read_records("dishes.json"),
        DishRecord,
        "dish",
    )

    async with async_session_factory.begin() as session:
        await _upsert_batches(session, Restaurant, _restaurant_rows(restaurants))
        await _upsert_batches(session, Dish, _dish_rows(dishes))


async def main() -> None:
    try:
        await seed()
    finally:
        await engine.dispose()


if __name__ == "__main__":
    configure_event_loop_policy()
    asyncio.run(main())
