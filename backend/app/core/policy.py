"""Pure diet and allergen safety policy."""

from collections.abc import Iterable, Mapping
from datetime import datetime, time
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, ValidationError, field_validator

Diet = Literal["veg", "jain", "eggetarian", "nonveg", "vegan"]
INDIA_TIMEZONE = ZoneInfo("Asia/Kolkata")

CANONICAL_ALLERGENS = frozenset(
    {
        "peanut",
        "tree_nut",
        "dairy",
        "gluten",
        "soy",
        "egg",
        "shellfish",
        "fish",
    },
)

ALLERGEN_SYNONYMS = {
    "nuts": ("peanut", "tree_nut"),
    "milk": ("dairy",),
    "lactose": ("dairy",),
    "milk products": ("dairy",),
    "wheat": ("gluten",),
    "barley": ("gluten",),
    "rye": ("gluten",),
    "peanuts": ("peanut",),
    "groundnut": ("peanut",),
    "groundnuts": ("peanut",),
    "shell fish": ("shellfish",),
    "shrimp": ("shellfish",),
    "prawn": ("shellfish",),
    "crab": ("shellfish",),
    "crabs": ("shellfish",),
    "lobster": ("shellfish",),
    "lobsters": ("shellfish",),
    "eggs": ("egg",),
    "soya": ("soy",),
    "soybean": ("soy",),
    "soybeans": ("soy",),
    "soy beans": ("soy",),
    "tree nuts": ("tree_nut",),
    "almond": ("tree_nut",),
    "almonds": ("tree_nut",),
    "cashew": ("tree_nut",),
    "cashews": ("tree_nut",),
    "pecan": ("tree_nut",),
    "pecans": ("tree_nut",),
    "pistachio": ("tree_nut",),
    "pistachios": ("tree_nut",),
    "hazelnut": ("tree_nut",),
    "hazelnuts": ("tree_nut",),
    "walnut": ("tree_nut",),
    "walnuts": ("tree_nut",),
}


class Profile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    diet: Diet
    allergens: list[str] = []
    city: str
    lat: float | None = None
    lng: float | None = None
    budget: float

    @field_validator("diet", mode="before")
    @classmethod
    def normalize_diet(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip().casefold()
        return value

    @field_validator("allergens", mode="before")
    @classmethod
    def normalize_profile_allergens(cls, value: object) -> list[str]:
        if value is None:
            return []
        if isinstance(value, str):
            value = [value]
        if not isinstance(value, Iterable):
            raise TypeError("allergens must be a list of allergen names")
        return sorted(normalize_allergens(value))


def normalize_allergens(allergens: Iterable[str]) -> frozenset[str]:
    """Normalize allergen names and raise on unknown names or synonyms."""

    normalized: set[str] = set()
    unknown: set[str] = set()

    for raw_name in allergens:
        if not isinstance(raw_name, str):
            unknown.add(str(raw_name))
            continue

        name = raw_name.strip().casefold()
        if name in ALLERGEN_SYNONYMS:
            normalized.update(ALLERGEN_SYNONYMS[name])
        elif name in CANONICAL_ALLERGENS:
            normalized.add(name)
        else:
            unknown.add(name or "<empty>")

    if unknown:
        names = ", ".join(sorted(unknown))
        raise ValueError(f"unknown allergen: {names}")

    return frozenset(normalized)


def diet_allows(diet: str, veg_type: str, jain_friendly: bool | None = None) -> bool:
    """Return whether a dish type is compatible with a diet."""

    normalized_diet = diet.strip().casefold()
    normalized_veg_type = veg_type.strip().casefold()

    if normalized_veg_type not in {"veg", "egg", "nonveg"}:
        return False

    if normalized_diet == "veg":
        return normalized_veg_type == "veg"
    if normalized_diet == "jain":
        return normalized_veg_type == "veg" and jain_friendly is True
    if normalized_diet == "eggetarian":
        return normalized_veg_type in {"veg", "egg"}
    if normalized_diet == "vegan":
        return False
    return normalized_diet == "nonveg"


def _field(dish: object, name: str, default: object = None) -> object:
    if isinstance(dish, Mapping):
        return dish.get(name, default)
    return getattr(dish, name, default)


def _swap_profile_dish_if_needed(dish: object, profile: object) -> tuple[object, object]:
    if isinstance(dish, Profile) and not isinstance(profile, Profile):
        return profile, dish
    return dish, profile


def allergens_blocked(
    dish_allergens: Iterable[str] | None,
    profile_allergens: Iterable[str],
) -> frozenset[str]:
    """Return canonical profile allergens that occur in a dish."""

    profile = normalize_allergens(profile_allergens)
    if dish_allergens is None:
        return frozenset()
    dish = normalize_allergens(dish_allergens)
    return profile & dish


def is_restaurant_open(
    restaurant: object,
    now: datetime,
    enforce_hours: bool,
) -> bool:
    """Return whether a restaurant is open at the supplied time."""

    if _field(restaurant, "is_open") is not True:
        return False
    if not enforce_hours:
        return True

    open_time = _field(restaurant, "open_time")
    close_time = _field(restaurant, "close_time")
    if not isinstance(open_time, time) or not isinstance(close_time, time):
        return False

    local_now = now.replace(tzinfo=INDIA_TIMEZONE) if now.tzinfo is None else now.astimezone(
        INDIA_TIMEZONE,
    )
    current_time = local_now.time()

    if open_time == close_time:
        return False
    if open_time < close_time:
        return open_time <= current_time < close_time
    return current_time >= open_time or current_time < close_time


def restaurant_block_reason(
    restaurant: object,
    now: datetime,
    enforce_hours: bool,
) -> str | None:
    if _field(restaurant, "is_open") is not True:
        return "restaurant: marked closed"
    if enforce_hours and not is_restaurant_open(restaurant, now, enforce_hours=True):
        return "restaurant: outside opening hours or hours are unknown"
    return None


def get_block_reason(dish: object, profile: Profile) -> str | None:
    """Return a human-readable block reason, or None when the dish is safe."""

    dish, profile = _swap_profile_dish_if_needed(dish, profile)

    veg_type_value = _field(dish, "veg_type")
    jain_friendly = _field(dish, "jain_friendly")

    if not isinstance(veg_type_value, str):
        return "diet: veg_type is missing or unknown"

    veg_type = veg_type_value.strip().casefold()
    diet = profile.diet

    if not diet_allows(diet, veg_type, jain_friendly if isinstance(jain_friendly, bool) else None):
        if diet == "jain" and veg_type == "veg" and jain_friendly is not True:
            return "diet: Jain-friendly status is missing or false"
        if diet == "veg":
            return "diet: dish is not vegetarian"
        if diet == "jain":
            return "diet: dish is not Jain-friendly"
        if diet == "eggetarian":
            return "diet: dish is not vegetarian or egg-based"
        if diet == "vegan":
            return "diet: vegan status cannot be verified from menu data"
        if veg_type not in {"veg", "egg", "nonveg"}:
            return f"diet: unknown veg_type {veg_type!r}"
        return f"diet: incompatible with {diet}"

    allergen_values = _field(dish, "allergens", None)
    profile_allergens = normalize_allergens(profile.allergens)

    if profile_allergens:
        if allergen_values is None:
            return "allergen: dish allergen information is missing"

        blocked = allergens_blocked(allergen_values, profile_allergens)
        if blocked:
            names = ", ".join(sorted(blocked))
            return f"allergen: contains {names}"

    if "egg" in profile_allergens and veg_type == "egg":
        return "allergen: egg allergy blocks egg dishes"

    return None


def dish_block_reason(dish: object, profile: Profile) -> str | None:
    return get_block_reason(dish, profile)


def block_reason(dish: object, profile: Profile) -> str | None:
    return get_block_reason(dish, profile)


def is_dish_allowed(dish: object, profile: Profile) -> bool:
    return get_block_reason(dish, profile) is None


def is_allowed(dish: object, profile: Profile) -> bool:
    return is_dish_allowed(dish, profile)


CITY_CENTERS = {
    "Bengaluru": (12.9716, 77.5946),
    "Chennai": (13.0827, 80.2707),
    "Delhi": (28.6139, 77.2090),
    "Hyderabad": (17.3850, 78.4867),
    "Mumbai": (19.0760, 72.8777),
    "Pune": (18.5204, 73.8567),
}


def validate_diet(diet: str | None) -> str | None:
    if diet is None:
        return None
    normalized = diet.strip().casefold()
    try:
        return Profile(
            diet=normalized,
            allergens=[],
            city="",
            budget=0,
        ).diet
    except ValidationError:
        raise ValueError("invalid diet") from None


def validate_allergens(allergens: list[str] | None) -> list[str] | None:
    if allergens is None:
        return None
    return sorted(normalize_allergens(allergens))


def validate_city(city: str | None) -> str | None:
    if city is None:
        return None
    normalized = city.strip().casefold()
    for allowed_city in CITY_CENTERS:
        if normalized == allowed_city.casefold():
            return allowed_city
    raise ValueError("invalid city")


def city_center_coordinates(city: str) -> tuple[float, float]:
    validated_city = validate_city(city)
    if validated_city is None:
        raise ValueError("invalid city")
    return CITY_CENTERS[validated_city]
