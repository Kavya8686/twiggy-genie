ALLOWED_DIETS = frozenset({"any", "veg", "egg", "nonveg", "vegan", "jain"})
ALLOWED_ALLERGENS = frozenset(
    {"dairy", "egg", "gluten", "peanut", "shellfish", "soy", "tree_nut"}
)
ALLOWED_CITIES = frozenset(
    {"Bengaluru", "Chennai", "Delhi", "Hyderabad", "Mumbai", "Pune"}
)


def validate_diet(diet: str | None) -> str | None:
    if diet is None:
        return None
    value = diet.strip().casefold()
    if value not in ALLOWED_DIETS:
        raise ValueError("invalid diet")
    return value


def validate_allergens(allergens: list[str] | None) -> list[str] | None:
    if allergens is None:
        return None
    normalized = []
    for allergen in allergens:
        value = allergen.strip().casefold()
        if value not in ALLOWED_ALLERGENS:
            raise ValueError("invalid allergen")
        if value not in normalized:
            normalized.append(value)
    return normalized


def validate_city(city: str | None) -> str | None:
    if city is None:
        return None
    value = city.strip()
    if value.casefold() not in {allowed.casefold() for allowed in ALLOWED_CITIES}:
        raise ValueError("invalid city")
    return next(
        allowed for allowed in ALLOWED_CITIES if allowed.casefold() == value.casefold()
    )
