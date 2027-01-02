ALLOWED_DIETS = frozenset(
    {"any", "veg", "egg", "eggetarian", "nonveg", "vegan", "jain"}
)
ALLOWED_ALLERGENS = frozenset(
    {"dairy", "egg", "gluten", "peanut", "shellfish", "soy", "tree_nut"}
)
ALLOWED_CITIES = frozenset(
    {"Bengaluru", "Chennai", "Delhi", "Hyderabad", "Mumbai", "Pune"}
)
ALLERGEN_SYNONYMS = {
    "milk": "dairy",
    "milk products": "dairy",
    "eggs": "egg",
    "wheat": "gluten",
    "barley": "gluten",
    "rye": "gluten",
    "peanuts": "peanut",
    "groundnut": "peanut",
    "groundnuts": "peanut",
    "shell fish": "shellfish",
    "shrimp": "shellfish",
    "crab": "shellfish",
    "crabs": "shellfish",
    "lobster": "shellfish",
    "lobsters": "shellfish",
    "prawn": "shellfish",
    "prawns": "shellfish",
    "soya": "soy",
    "soybean": "soy",
    "soybeans": "soy",
    "soy beans": "soy",
    "tree nuts": "tree_nut",
    "almond": "tree_nut",
    "almonds": "tree_nut",
    "cashew": "tree_nut",
    "cashews": "tree_nut",
    "pecan": "tree_nut",
    "pecans": "tree_nut",
    "pistachio": "tree_nut",
    "pistachios": "tree_nut",
    "hazelnut": "tree_nut",
    "hazelnuts": "tree_nut",
    "walnut": "tree_nut",
    "walnuts": "tree_nut",
}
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
        value = ALLERGEN_SYNONYMS.get(value, value)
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


def city_center_coordinates(city: str) -> tuple[float, float]:
    validated_city = validate_city(city)
    if validated_city is None:
        raise ValueError("invalid city")
    return CITY_CENTERS[validated_city]
