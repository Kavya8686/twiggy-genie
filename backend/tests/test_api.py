from collections.abc import Iterator
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from app.api.restaurants import current_time
from app.main import app

FIXED_NOW = datetime(2026, 1, 15, 13, 0, tzinfo=ZoneInfo("Asia/Kolkata"))


@pytest.fixture
def client() -> Iterator[TestClient]:
    app.dependency_overrides[current_time] = lambda: FIXED_NOW
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.pop(current_time, None)


def test_restaurants_rejects_unknown_allergen(client: TestClient) -> None:
    response = client.get(
        "/api/restaurants",
        params={
            "diet": "veg",
            "city": "Bengaluru",
            "allergens": "not-an-allergen",
        },
    )

    assert response.status_code == 422
    assert "unknown allergen: not-an-allergen" in response.json()["detail"]


def test_restaurants_rejects_invalid_diet_and_city(client: TestClient) -> None:
    invalid_diet = client.get(
        "/api/restaurants",
        params={"diet": "paleo", "city": "Bengaluru"},
    )
    invalid_city = client.get(
        "/api/restaurants",
        params={"diet": "veg", "city": "Atlantis"},
    )

    assert invalid_diet.status_code == 422
    assert "Input should be" in invalid_diet.json()["detail"]
    assert invalid_city.status_code == 422
    assert invalid_city.json()["detail"] == "Unknown city: Atlantis"


def test_restaurants_response_omits_r007_description(client: TestClient) -> None:
    response = client.get(
        "/api/restaurants",
        params={
            "diet": "veg",
            "city": "Bengaluru",
            "budget": 10000,
            "text": "Dosa Junction 7",
        },
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["results"]
    assert all(result["restaurant_id"] == "R007" for result in payload["results"])
    assert set(payload) == {"results", "reason"}
    assert all(
        set(result) == {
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
        for result in payload["results"]
    )


def test_menu_response_omits_r007_description(client: TestClient) -> None:
    response = client.get(
        "/api/restaurants/R007/menu",
        params={"diet": "veg", "city": "Bengaluru", "budget": 10000},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["restaurant_id"] == "R007"
    assert payload["restaurant_name"] == "Dosa Junction 7"
    assert payload["dishes"]
    assert set(payload) == {
        "restaurant_id",
        "restaurant_name",
        "cuisine",
        "is_open",
        "dishes",
        "reason",
    }
    assert all(
        set(dish) == {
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
        for dish in payload["dishes"]
    )


@pytest.mark.parametrize(
    ("restaurant_id", "city"),
    [("R999", "Bengaluru"), ("R007", "Mumbai")],
)
def test_menu_returns_404_for_unknown_or_other_city_restaurant(
    client: TestClient,
    restaurant_id: str,
    city: str,
) -> None:
    response = client.get(
        f"/api/restaurants/{restaurant_id}/menu",
        params={"diet": "veg", "city": city},
    )

    assert response.status_code == 404
    assert response.json()["detail"]
