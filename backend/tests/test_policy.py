from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from app.core.policy import (
    CANONICAL_ALLERGENS,
    Profile,
    dish_block_reason,
    is_dish_allowed,
    normalize_allergens,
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
