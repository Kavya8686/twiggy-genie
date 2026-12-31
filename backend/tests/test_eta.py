import pytest

from app.core.eta import estimate_eta_minutes, haversine_km


def test_haversine_distance_at_same_point_is_zero() -> None:
    assert haversine_km(12.97, 77.59, 12.97, 77.59) == 0


def test_haversine_distance_is_symmetric() -> None:
    assert haversine_km(12.97, 77.59, 13.0, 77.6) == pytest.approx(
        haversine_km(13.0, 77.6, 12.97, 77.59),
    )


def test_haversine_handles_antipodal_coordinates() -> None:
    assert haversine_km(0, 0, 0, 180) == pytest.approx(
        3.141592653589793 * 6371.0088,
    )


def test_eta_adds_prep_and_delivery_time_rounding_up() -> None:
    assert estimate_eta_minutes(15, 0, 0, 0, 1) == 282


def test_eta_with_zero_distance_is_prep_time() -> None:
    assert estimate_eta_minutes(12, 12.97, 77.59, 12.97, 77.59) == 12


@pytest.mark.parametrize(
    ("coords", "message"),
    [
        ((91, 0, 0, 0), "latitude"),
        ((0, 181, 0, 0), "longitude"),
    ],
)
def test_haversine_rejects_invalid_coordinates(
    coords: tuple[float, float, float, float],
    message: str,
) -> None:
    with pytest.raises(ValueError, match=message):
        haversine_km(*coords)


def test_eta_rejects_negative_prep_time() -> None:
    with pytest.raises(ValueError, match="prep_minutes"):
        estimate_eta_minutes(-1, 0, 0, 0, 0)
