"""Safe, city-scoped dish search."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.eta import estimate_eta_minutes
from app.core.policy import (
    Profile,
    get_block_reason,
    normalize_allergens,
    restaurant_block_reason,
)
from app.db.models import Dish, Restaurant
from app.db.session import async_session_factory


@asynccontextmanager
async def _session_scope(session: AsyncSession | None) -> AsyncIterator[AsyncSession]:
    if session is not None:
        yield session
        return

    async with async_session_factory() as owned_session:
        yield owned_session


class SearchFilters(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str | None = None
    cuisine: str | None = None
    max_price: float | None = Field(default=None, ge=0)
    min_rating: float | None = Field(default=None, ge=0, le=5)
    max_eta: int | None = Field(default=None, ge=0)
    spice_min: int | None = Field(default=None, ge=0, le=5)
    spice_max: int | None = Field(default=None, ge=0, le=5)
    exclude_allergens: list[str] = Field(default_factory=list)

    @field_validator("text", "cuisine", mode="before")
    @classmethod
    def normalize_text_filter(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip() or None
        return value

    @field_validator("exclude_allergens", mode="before")
    @classmethod
    def normalize_excluded_allergens(cls, value: object) -> list[str]:
        if value is None:
            return []
        if isinstance(value, str):
            value = [value]
        if not isinstance(value, (list, tuple, set, frozenset)):
            raise TypeError("exclude_allergens must be a list of allergen names")
        return sorted(normalize_allergens(value))

    @model_validator(mode="after")
    def validate_spice_range(self) -> SearchFilters:
        if (
            self.spice_min is not None
            and self.spice_max is not None
            and self.spice_min > self.spice_max
        ):
            raise ValueError("spice_min cannot exceed spice_max")
        return self


class SearchResult(BaseModel):
    dish_id: str
    dish_name: str
    restaurant_id: str
    restaurant_name: str
    price: int
    eta: int
    spice_level: int
    veg_type: str
    allergens: list[str]


class SearchResponse(BaseModel):
    results: list[SearchResult]
    reason: str | None = None


class MenuDish(BaseModel):
    dish_id: str
    dish_name: str
    price: int
    eta: int
    spice_level: int
    veg_type: str
    jain_friendly: bool
    allergens: list[str]
    is_safe: bool
    block_reason: str | None


class MenuResponse(BaseModel):
    restaurant_id: str | None = None
    restaurant_name: str | None = None
    cuisine: str | None = None
    is_open: bool = False
    dishes: list[MenuDish]
    reason: str | None = None


@dataclass(frozen=True)
class _Candidate:
    dish_id: str
    dish_name: str
    restaurant_id: str
    restaurant_name: str
    cuisine: str
    restaurant_lat: float
    restaurant_lng: float
    restaurant_is_open: bool
    open_time: object
    close_time: object
    price: int
    veg_type: str
    jain_friendly: bool
    spice_level: int
    allergens: list[str] | None
    prep_minutes: int
    dish_rating: float


def _candidate_from_row(row: Mapping[str, object]) -> _Candidate:
    return _Candidate(
        dish_id=row["dish_id"],
        dish_name=row["dish_name"],
        restaurant_id=row["restaurant_id"],
        restaurant_name=row["restaurant_name"],
        cuisine=row["cuisine"],
        restaurant_lat=row["restaurant_lat"],
        restaurant_lng=row["restaurant_lng"],
        restaurant_is_open=row["restaurant_is_open"],
        open_time=row["open_time"],
        close_time=row["close_time"],
        price=row["price"],
        veg_type=row["veg_type"],
        jain_friendly=row["jain_friendly"],
        spice_level=row["spice_level"],
        allergens=row["allergens"],
        prep_minutes=row["prep_minutes"],
        dish_rating=row["dish_rating"],
    )


def _text_match_rank(candidate: _Candidate, text: str | None) -> int:
    if text is None:
        return 0

    query = text.casefold()
    dish_name = candidate.dish_name.casefold()
    restaurant_name = candidate.restaurant_name.casefold()
    cuisine = candidate.cuisine.casefold()

    if dish_name == query:
        return 0
    if query in dish_name:
        return 1
    if query in restaurant_name:
        return 2
    return 3 if query in cuisine else 4


def _matches_text(candidate: _Candidate, text: str | None) -> bool:
    if text is None:
        return True

    query = text.casefold()
    return any(
        query in value.casefold()
        for value in (candidate.dish_name, candidate.restaurant_name, candidate.cuisine)
    )


def _dish_payload(candidate: _Candidate) -> dict[str, object]:
    return {
        "veg_type": candidate.veg_type,
        "jain_friendly": candidate.jain_friendly,
        "allergens": candidate.allergens,
    }


def _restaurant_payload(candidate: _Candidate) -> dict[str, object]:
    return {
        "is_open": candidate.restaurant_is_open,
        "open_time": candidate.open_time,
        "close_time": candidate.close_time,
    }


def _profile_with_excluded_allergens(
    profile: Profile,
    excluded_allergens: list[str],
) -> Profile:
    combined = normalize_allergens(profile.allergens) | normalize_allergens(
        excluded_allergens,
    )
    return profile.model_copy(update={"allergens": sorted(combined)})


def _no_results_reason(
    city: str,
    removals: list[tuple[str, int, bool]],
) -> str:
    if not removals:
        return f"No restaurants found in {city}."

    label, count, is_safety = max(removals, key=lambda item: item[1])
    if is_safety:
        return (
            f"No results. {label} removed the most ({count} dishes); "
            "safety rules are not relaxed."
        )
    return f"No results. {label} removed the most ({count} dishes)."


async def city_exists(city: str, session: AsyncSession | None = None) -> bool:
    """Return whether the database contains a restaurant in the supplied city."""

    city_key = city.strip().casefold()
    if not city_key:
        return False

    query = (
        select(Restaurant.id)
        .where(func.lower(Restaurant.city) == city_key)
        .limit(1)
    )
    async with _session_scope(session) as db_session:
        return (await db_session.execute(query)).scalar_one_or_none() is not None


async def get_menu(
    profile: Profile,
    restaurant_id: str,
    now: datetime,
    session: AsyncSession | None = None,
) -> MenuResponse:
    """Return a restaurant's menu with diet, allergen, opening, and ETA details."""

    city = profile.city.strip()
    city_key = city.casefold()
    async with _session_scope(session) as db_session:
        restaurant = (
            await db_session.execute(
                select(
                    Restaurant.id.label("restaurant_id"),
                    Restaurant.name.label("restaurant_name"),
                    Restaurant.cuisine.label("cuisine"),
                    Restaurant.lat.label("restaurant_lat"),
                    Restaurant.lng.label("restaurant_lng"),
                    Restaurant.is_open.label("restaurant_is_open"),
                    Restaurant.open_time.label("open_time"),
                    Restaurant.close_time.label("close_time"),
                ).where(
                    Restaurant.id == restaurant_id,
                    func.lower(Restaurant.city) == city_key,
                )
            )
        ).mappings().one_or_none()

        if restaurant is None:
            return MenuResponse(
                dishes=[],
                reason=f"Restaurant {restaurant_id} not found in {city}.",
            )

        dish_rows = (
            await db_session.execute(
                select(
                    Dish.id.label("dish_id"),
                    Dish.name.label("dish_name"),
                    Dish.price.label("price"),
                    Dish.veg_type.label("veg_type"),
                    Dish.jain_friendly.label("jain_friendly"),
                    Dish.spice_level.label("spice_level"),
                    Dish.allergens.label("allergens"),
                    Dish.prep_minutes.label("prep_minutes"),
                )
                .where(Dish.restaurant_id == restaurant_id)
                .order_by(Dish.id)
            )
        ).mappings().all()

        if profile.lat is None or profile.lng is None:
            average_latitude, average_longitude = (
                await db_session.execute(
                    select(func.avg(Restaurant.lat), func.avg(Restaurant.lng)).where(
                        func.lower(Restaurant.city) == city_key,
                    )
                )
            ).one()
            if average_latitude is None or average_longitude is None:
                return MenuResponse(
                    restaurant_id=restaurant["restaurant_id"],
                    restaurant_name=restaurant["restaurant_name"],
                    cuisine=restaurant["cuisine"],
                    dishes=[],
                    reason=f"No restaurant coordinates found in {city}.",
                )
            customer_lat, customer_lng = average_latitude, average_longitude
        else:
            customer_lat, customer_lng = profile.lat, profile.lng

    restaurant_reason = restaurant_block_reason(
        {
            "is_open": restaurant["restaurant_is_open"],
            "open_time": restaurant["open_time"],
            "close_time": restaurant["close_time"],
        },
        now,
        enforce_hours=settings.enforce_hours,
    )
    dishes = []
    for row in dish_rows:
        block_reason = restaurant_reason or get_block_reason(row, profile)
        dishes.append(
            MenuDish(
                dish_id=row["dish_id"],
                dish_name=row["dish_name"],
                price=row["price"],
                eta=estimate_eta_minutes(
                    row["prep_minutes"],
                    restaurant["restaurant_lat"],
                    restaurant["restaurant_lng"],
                    customer_lat,
                    customer_lng,
                ),
                spice_level=row["spice_level"],
                veg_type=row["veg_type"],
                jain_friendly=row["jain_friendly"],
                allergens=row["allergens"] or [],
                is_safe=block_reason is None,
                block_reason=block_reason,
            ),
        )

    return MenuResponse(
        restaurant_id=restaurant["restaurant_id"],
        restaurant_name=restaurant["restaurant_name"],
        cuisine=restaurant["cuisine"],
        is_open=restaurant_reason is None,
        dishes=dishes,
        reason=restaurant_reason
        or (f"No dishes found in {restaurant['restaurant_name']}." if not dishes else None),
    )


async def search(
    profile: Profile,
    filters: SearchFilters,
    now: datetime,
    session: AsyncSession | None = None,
) -> SearchResponse:
    """Search safe dishes in the profile's city using read-only queries."""

    city = profile.city.strip()
    city_key = city.casefold()
    query = (
        select(
            Dish.id.label("dish_id"),
            Dish.name.label("dish_name"),
            Dish.price.label("price"),
            Dish.veg_type.label("veg_type"),
            Dish.jain_friendly.label("jain_friendly"),
            Dish.spice_level.label("spice_level"),
            Dish.allergens.label("allergens"),
            Dish.prep_minutes.label("prep_minutes"),
            Dish.rating.label("dish_rating"),
            Restaurant.id.label("restaurant_id"),
            Restaurant.name.label("restaurant_name"),
            Restaurant.cuisine.label("cuisine"),
            Restaurant.lat.label("restaurant_lat"),
            Restaurant.lng.label("restaurant_lng"),
            Restaurant.is_open.label("restaurant_is_open"),
            Restaurant.open_time.label("open_time"),
            Restaurant.close_time.label("close_time"),
        )
        .join(Restaurant, Dish.restaurant_id == Restaurant.id)
        .where(func.lower(Restaurant.city) == city_key)
    )
    city_coordinates = select(
        func.avg(Restaurant.lat),
        func.avg(Restaurant.lng),
    ).where(func.lower(Restaurant.city) == city_key)

    async with _session_scope(session) as db_session:
        rows = (await db_session.execute(query)).mappings().all()
        average_latitude, average_longitude = (
            await db_session.execute(city_coordinates)
        ).one()

    if not rows:
        return SearchResponse(
            results=[],
            reason=f"No restaurants found in {city}.",
        )

    candidates = [_candidate_from_row(row) for row in rows]
    if profile.lat is None or profile.lng is None:
        if average_latitude is None or average_longitude is None:
            return SearchResponse(
                results=[],
                reason=f"No restaurant coordinates found in {city}.",
            )
        customer_lat, customer_lng = average_latitude, average_longitude
    else:
        customer_lat, customer_lng = profile.lat, profile.lng

    effective_profile = _profile_with_excluded_allergens(
        profile,
        filters.exclude_allergens,
    )

    removals: list[tuple[str, int, bool]] = []
    safe_candidates: list[_Candidate] = []
    closed_removed = diet_removed = allergen_removed = 0

    for candidate in candidates:
        restaurant_reason = restaurant_block_reason(
            _restaurant_payload(candidate),
            now,
            enforce_hours=settings.enforce_hours,
        )
        if restaurant_reason is not None:
            closed_removed += 1
            continue

        block_reason = get_block_reason(_dish_payload(candidate), effective_profile)
        if block_reason is not None:
            if block_reason.startswith("allergen:"):
                allergen_removed += 1
            else:
                diet_removed += 1
            continue

        safe_candidates.append(candidate)

    if closed_removed:
        removals.append(("closed restaurants safety", closed_removed, True))
    if diet_removed:
        removals.append(("diet safety", diet_removed, True))
    if allergen_removed:
        removals.append(("allergen safety", allergen_removed, True))

    eta_by_id = {
        candidate.dish_id: estimate_eta_minutes(
            candidate.prep_minutes,
            candidate.restaurant_lat,
            candidate.restaurant_lng,
            customer_lat,
            customer_lng,
        )
        for candidate in safe_candidates
    }

    filtered = safe_candidates
    effective_max_price = (
        filters.max_price if filters.max_price is not None else profile.budget
    )

    def apply_filter(
        label: str,
        predicate: Callable[[_Candidate], bool],
        is_safety: bool = False,
    ) -> None:
        nonlocal filtered
        before = len(filtered)
        filtered = [candidate for candidate in filtered if predicate(candidate)]
        removed = before - len(filtered)
        if removed:
            removals.append((label, removed, is_safety))

    apply_filter(
        "max_price",
        lambda candidate: candidate.price <= effective_max_price,
    )
    if filters.text is not None:
        apply_filter(
            "text",
            lambda candidate: _matches_text(candidate, filters.text),
        )
    if filters.cuisine is not None:
        cuisine = filters.cuisine.casefold()
        apply_filter("cuisine", lambda candidate: cuisine in candidate.cuisine.casefold())
    if filters.min_rating is not None:
        apply_filter(
            "min_rating",
            lambda candidate: candidate.dish_rating >= filters.min_rating,
        )
    if filters.max_eta is not None:
        apply_filter(
            "max_eta",
            lambda candidate: eta_by_id[candidate.dish_id] <= filters.max_eta,
        )
    if filters.spice_min is not None:
        apply_filter(
            "spice_min",
            lambda candidate: candidate.spice_level >= filters.spice_min,
        )
    if filters.spice_max is not None:
        apply_filter(
            "spice_max",
            lambda candidate: candidate.spice_level <= filters.spice_max,
        )

    ranked = sorted(
        filtered,
        key=lambda candidate: (
            _text_match_rank(candidate, filters.text),
            -candidate.dish_rating,
            eta_by_id[candidate.dish_id],
            candidate.price,
        ),
    )[:10]
    results = [
        SearchResult(
            dish_id=candidate.dish_id,
            dish_name=candidate.dish_name,
            restaurant_id=candidate.restaurant_id,
            restaurant_name=candidate.restaurant_name,
            price=candidate.price,
            eta=eta_by_id[candidate.dish_id],
            spice_level=candidate.spice_level,
            veg_type=candidate.veg_type,
            allergens=candidate.allergens or [],
        )
        for candidate in ranked
    ]

    return SearchResponse(
        results=results,
        reason=None if results else _no_results_reason(city, removals),
    )
