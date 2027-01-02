from datetime import UTC, datetime, time
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from app.config import Settings
from app.core.policy import (
    CANONICAL_ALLERGENS,
    Profile,
    dish_block_reason,
    is_dish_allowed,
    is_restaurant_open,
    normalize_allergens,
    restaurant_block_reason,
    validate_allergens,
    validate_city,
    validate_diet,
)


def make_profile(diet: str = "nonveg", allergens: list[str] | None = None) -> Profile:
    return Profile(
        diet=diet,
        allergens=allergens or [],
        city="Bangalore",
        lat=12.97,
        lng=77.59,
        budget=500,
    )


@pytest.mark.parametrize(
    ("diet", "allowed_types"),
    [
        ("veg", {"veg"}),
        ("jain", {"veg"}),
        ("eggetarian", {"veg", "egg"}),
        ("nonveg", {"veg", "egg", "nonveg"}),
        ("vegan", set()),
    ],
)
def test_every_diet(diet: str, allowed_types: set[str]) -> None:
    profile = make_profile(diet)

    for veg_type in ("veg", "egg", "nonveg"):
        dish = SimpleNamespace(
            veg_type=veg_type,
            jain_friendly=True,
            allergens=[],
        )
        assert is_dish_allowed(dish, profile) == (veg_type in allowed_types)


def test_jain_dish_must_be_jain_friendly() -> None:
    profile = make_profile("jain")
    dish = SimpleNamespace(veg_type="veg", jain_friendly=False, allergens=[])

    assert dish_block_reason(dish, profile) == "diet: Jain-friendly status is missing or false"


def test_vegan_dish_is_blocked_when_menu_cannot_verify_vegan_status() -> None:
    profile = make_profile("vegan")
    dish = SimpleNamespace(veg_type="veg", jain_friendly=True, allergens=[])

    assert dish_block_reason(dish, profile) == (
        "diet: vegan status cannot be verified from menu data"
    )


def test_unknown_diet_is_rejected_by_pydantic() -> None:
    with pytest.raises(ValidationError):
        Profile(
            diet="paleo",
            allergens=[],
            city="Bangalore",
            lat=12.97,
            lng=77.59,
            budget=500,
        )


@pytest.mark.parametrize("allergen", sorted(CANONICAL_ALLERGENS))
def test_every_canonical_allergen(allergen: str) -> None:
    profile = make_profile(allergens=[allergen])
    dish = SimpleNamespace(veg_type="veg", jain_friendly=True, allergens=[allergen])

    assert dish_block_reason(dish, profile) == f"allergen: contains {allergen}"


@pytest.mark.parametrize(
    ("synonym", "canonical"),
    [
        ("nuts", frozenset({"peanut", "tree_nut"})),
        ("milk", frozenset({"dairy"})),
        ("lactose", frozenset({"dairy"})),
        ("wheat", frozenset({"gluten"})),
        ("prawn", frozenset({"shellfish"})),
        ("crab", frozenset({"shellfish"})),
        ("eggs", frozenset({"egg"})),
    ],
)
def test_allergen_synonyms(synonym: str, canonical: frozenset[str]) -> None:
    assert normalize_allergens([synonym]) == canonical


@pytest.mark.parametrize(
    ("synonym", "dish_allergen"),
    [
        ("nuts", "peanut"),
        ("milk", "dairy"),
        ("lactose", "dairy"),
        ("wheat", "gluten"),
        ("prawn", "shellfish"),
        ("crab", "shellfish"),
        ("eggs", "egg"),
    ],
)
def test_synonym_blocks_matching_dish(synonym: str, dish_allergen: str) -> None:
    profile = make_profile(allergens=[synonym])
    dish = SimpleNamespace(
        veg_type="veg",
        jain_friendly=True,
        allergens=[dish_allergen],
    )

    assert dish_block_reason(dish, profile).startswith("allergen:")


def test_egg_allergy_blocks_egg_dish() -> None:
    profile = make_profile(diet="eggetarian", allergens=["egg"])
    dish = SimpleNamespace(veg_type="egg", jain_friendly=False, allergens=["soy"])

    assert dish_block_reason(dish, profile) == "allergen: egg allergy blocks egg dishes"


def test_unknown_allergen_raises_in_profile() -> None:
    with pytest.raises(ValidationError, match="unknown allergen"):
        make_profile(allergens=["sesame"])


def test_unknown_allergen_raises_from_normalizer() -> None:
    with pytest.raises(ValueError, match="unknown allergen"):
        normalize_allergens(["sesame"])


def test_missing_dish_allergen_information_blocks_when_profile_has_allergen() -> None:
    profile = make_profile(allergens=["peanut"])
    dish = SimpleNamespace(veg_type="veg", jain_friendly=True, allergens=None)

    assert dish_block_reason(dish, profile) == "allergen: dish allergen information is missing"


def test_dict_dish_is_supported() -> None:
    profile = make_profile(diet="veg")
    dish = {"veg_type": "veg", "jain_friendly": False, "allergens": []}

    assert is_dish_allowed(dish, profile)


def make_restaurant(
    open_time: time = time(9),
    close_time: time = time(18),
    is_open: bool = True,
) -> SimpleNamespace:
    return SimpleNamespace(
        is_open=is_open,
        open_time=open_time,
        close_time=close_time,
    )


@pytest.mark.parametrize(
    ("current_time", "expected"),
    [
        (time(8, 59, 59), False),
        (time(9), True),
        (time(17, 59, 59), True),
        (time(18), False),
    ],
)
def test_regular_opening_hours_boundaries(current_time: time, expected: bool) -> None:
    now = datetime.combine(datetime(2026, 1, 1).date(), current_time)

    assert is_restaurant_open(make_restaurant(), now, enforce_hours=True) is expected


@pytest.mark.parametrize(
    ("current_time", "expected"),
    [
        (time(17, 59, 59), False),
        (time(18), True),
        (time(23, 59), True),
        (time(0), True),
        (time(1, 59, 59), True),
        (time(2), False),
    ],
)
def test_overnight_opening_hours_include_midnight(
    current_time: time,
    expected: bool,
) -> None:
    now = datetime.combine(datetime(2026, 1, 1).date(), current_time)
    restaurant = make_restaurant(time(18), time(2))

    assert is_restaurant_open(restaurant, now, enforce_hours=True) is expected


def test_aware_clock_is_converted_to_india_time() -> None:
    restaurant = make_restaurant(time(9), time(18))
    utc_clock = datetime(2026, 1, 1, 3, 30, tzinfo=UTC)

    assert is_restaurant_open(restaurant, utc_clock, enforce_hours=True)


def test_closed_flag_blocks_even_when_hours_are_disabled() -> None:
    restaurant = make_restaurant(is_open=False)
    now = datetime(2026, 1, 1, 12)

    assert not is_restaurant_open(restaurant, now, enforce_hours=False)
    assert restaurant_block_reason(restaurant, now, enforce_hours=False) == (
        "restaurant: marked closed"
    )


def test_disabling_hours_bypasses_time_check_when_restaurant_is_open() -> None:
    restaurant = make_restaurant()
    now = datetime(2026, 1, 1, 20)

    assert is_restaurant_open(restaurant, now, enforce_hours=False)
    assert is_restaurant_open(restaurant, now, enforce_hours=True) is False


def test_missing_hours_block_when_enforcement_is_enabled() -> None:
    restaurant = SimpleNamespace(is_open=True)
    now = datetime(2026, 1, 1, 12)

    assert not is_restaurant_open(restaurant, now, enforce_hours=True)
    assert restaurant_block_reason(restaurant, now, enforce_hours=True) == (
        "restaurant: outside opening hours or hours are unknown"
    )


def test_equal_open_and_close_times_mean_closed() -> None:
    restaurant = make_restaurant(time(9), time(9))
    now = datetime(2026, 1, 1, 9)

    assert not is_restaurant_open(restaurant, now, enforce_hours=True)


def test_enforce_hours_setting_defaults_to_true(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ENFORCE_HOURS", raising=False)

    settings = Settings(database_url="postgresql://example", _env_file=None)

    assert settings.enforce_hours is True


def test_enforce_hours_setting_reads_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ENFORCE_HOURS", "false")

    settings = Settings(database_url="postgresql://example", _env_file=None)

    assert settings.enforce_hours is False


@pytest.mark.parametrize("diet", ["veg", "VEG", "vegan", "jain", "nonveg"])
def test_validate_diet_accepts_supported_values(diet: str) -> None:
    assert validate_diet(diet) is not None


def test_validate_profile_values_normalizes_lists_and_cities() -> None:
    assert validate_allergens([" Dairy ", "egg", "dairy"]) == ["dairy", "egg"]
    assert validate_city(" bengaluru ") == "Bengaluru"


@pytest.mark.parametrize(
    ("validator", "value"),
    [
        (validate_diet, "paleo"),
        (validate_allergens, ["sesame"]),
        (validate_city, "London"),
    ],
)
def test_validate_profile_values_reject_unknown_values(
    validator,
    value,
) -> None:
    with pytest.raises(ValueError):
        validator(value)
