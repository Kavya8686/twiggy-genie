import pytest

from app.core.policy import validate_allergens, validate_city, validate_diet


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
