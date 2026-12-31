import asyncio
from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from sqlalchemy import func, select

from app.core.eta import estimate_eta_minutes
from app.core.event_loop import configure_event_loop_policy
from app.core.policy import Profile, get_block_reason
from app.core.search import (
    SearchFilters,
    _no_results_reason,
    _profile_with_excluded_allergens,
    get_menu,
    search,
)
from app.db.models import Dish, Restaurant
from app.db.session import async_session_factory

FIXED_NOW = datetime(2026, 1, 15, 13, 0, tzinfo=ZoneInfo("Asia/Kolkata"))


def run_search(profile: Profile, filters: SearchFilters):
    configure_event_loop_policy()
    return asyncio.run(search(profile, filters, FIXED_NOW))


def run_menu(profile: Profile, restaurant_id: str, now: datetime = FIXED_NOW):
    configure_event_loop_policy()
    return asyncio.run(get_menu(profile, restaurant_id, now))


def test_menu_returns_fixed_time_safety_flags_and_eta(monkeypatch) -> None:
    monkeypatch.setattr("app.core.search.settings.enforce_hours", True)
    profile = Profile(
        diet="veg",
        allergens=["peanut"],
        city="Bengaluru",
        lat=13.04221,
        lng=77.61355,
        budget=500,
    )

    response = run_menu(profile, "R001")

    assert response.restaurant_name == "Chaat Hub 1"
    assert response.is_open
    assert response.reason is None
    assert response.dishes
    assert all(
        set(dish.model_dump()) == {
            "dish_id",
            "dish_name",
            "price",
            "eta",
            "spice_level",
            "veg_type",
            "jain_friendly",
            "allergens",
            "is_safe",
            "block_reason",
        }
        for dish in response.dishes
    )
    assert "description" not in response.model_dump()
    assert response.model_dump()["dishes"][0]["eta"] == 10
    assert any(not dish.is_safe and dish.block_reason for dish in response.dishes)


def test_menu_marks_dishes_unavailable_outside_restaurant_hours(monkeypatch) -> None:
    monkeypatch.setattr("app.core.search.settings.enforce_hours", True)
    profile = Profile(diet="nonveg", city="Bengaluru", budget=500)
    before_opening = FIXED_NOW.replace(hour=8)

    response = run_menu(profile, "R001", before_opening)

    assert not response.is_open
    assert response.reason == "restaurant: outside opening hours or hours are unknown"
    assert response.dishes
    assert all(not dish.is_safe for dish in response.dishes)
    assert all(dish.block_reason == response.reason for dish in response.dishes)


def test_bengaluru_search_returns_safe_matching_dishes() -> None:
    profile = Profile(
        diet="veg",
        allergens=["peanut"],
        city="Bengaluru",
        lat=12.9716,
        lng=77.5946,
        budget=0,
    )
    filters = SearchFilters(spice_min=4, max_price=300, max_eta=30)

    response = run_search(profile, filters)

    assert response.results
    assert response.reason is None
    assert len(response.results) <= 10
    for result in response.results:
        assert result.price <= 300
        assert result.eta <= 30
        assert result.spice_level >= 4
        assert result.veg_type == "veg"
        assert "peanut" not in result.allergens
        assert get_block_reason(
            SimpleNamespace(
                veg_type=result.veg_type,
                jain_friendly=True,
                allergens=result.allergens,
            ),
            profile,
        ) is None
        assert set(result.model_dump()) == {
            "dish_id",
            "dish_name",
            "restaurant_id",
            "restaurant_name",
            "price",
            "eta",
            "spice_level",
            "veg_type",
            "allergens",
        }


def test_text_without_a_match_returns_no_results_with_reason() -> None:
    profile = Profile(
        diet="veg",
        city="Bengaluru",
        budget=500,
    )

    response = run_search(profile, SearchFilters(text="no-such-dish-or-restaurant"))

    assert not response.results
    assert response.reason


def test_text_matches_restaurant_name() -> None:
    profile = Profile(diet="veg", city="Bengaluru", budget=500)

    response = run_search(profile, SearchFilters(text="bIrYaNi"))

    assert response.results
    assert any("biryani" in result.restaurant_name.casefold() for result in response.results)


def test_missing_profile_coordinates_use_city_average() -> None:
    profile = Profile(diet="veg", city="Bengaluru", budget=500)
    response = run_search(profile, SearchFilters())
    assert response.results

    async def fetch_expected_etas() -> dict[str, int]:
        async with async_session_factory() as session:
            average_lat, average_lng = (
                await session.execute(
                    select(func.avg(Restaurant.lat), func.avg(Restaurant.lng)).where(
                        func.lower(Restaurant.city) == "bengaluru",
                    )
                )
            ).one()
            rows = (
                await session.execute(
                    select(
                        Dish.id,
                        Dish.prep_minutes,
                        Restaurant.lat,
                        Restaurant.lng,
                    )
                    .join(Restaurant, Dish.restaurant_id == Restaurant.id)
                    .where(Dish.id.in_([result.dish_id for result in response.results]))
                )
            ).all()
        return {
            dish_id: estimate_eta_minutes(
                prep_minutes,
                restaurant_lat,
                restaurant_lng,
                average_lat,
                average_lng,
            )
            for dish_id, prep_minutes, restaurant_lat, restaurant_lng in rows
        }

    configure_event_loop_policy()
    expected_etas = asyncio.run(fetch_expected_etas())

    assert all(expected_etas[result.dish_id] == result.eta for result in response.results)


def test_exclude_allergens_are_validated_and_cannot_remove_profile_allergies() -> None:
    profile = Profile(
        diet="veg",
        allergens=["peanut"],
        city="Bengaluru",
        budget=500,
    )
    filters = SearchFilters(exclude_allergens=["fish"])

    assert filters.exclude_allergens == ["fish"]
    effective_profile = _profile_with_excluded_allergens(
        profile,
        filters.exclude_allergens,
    )
    assert set(effective_profile.allergens) == {"fish", "peanut"}
    assert profile.allergens == ["peanut"]


def test_no_results_reason_does_not_recommend_relaxing_safety() -> None:
    reason = _no_results_reason(
        "Bengaluru",
        [("allergen safety", 3, True), ("max_price", 1, False)],
    )

    assert "allergen safety" in reason
    assert "not relaxed" in reason
