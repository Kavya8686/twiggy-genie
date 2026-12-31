"""Pure delivery ETA calculations."""

from math import asin, ceil, cos, radians, sin, sqrt

EARTH_RADIUS_KM = 6371.0088
DELIVERY_SPEED_KMH = 25


def haversine_km(
    start_lat: float,
    start_lng: float,
    end_lat: float,
    end_lng: float,
) -> float:
    """Calculate great-circle distance between two coordinates in kilometers."""

    if not -90 <= start_lat <= 90 or not -90 <= end_lat <= 90:
        raise ValueError("latitude must be between -90 and 90 degrees")
    if not -180 <= start_lng <= 180 or not -180 <= end_lng <= 180:
        raise ValueError("longitude must be between -180 and 180 degrees")

    lat1, lat2 = radians(start_lat), radians(end_lat)
    lat_delta = lat2 - lat1
    lng_delta = radians(end_lng - start_lng)
    haversine = (
        sin(lat_delta / 2) ** 2
        + cos(lat1) * cos(lat2) * sin(lng_delta / 2) ** 2
    )
    return 2 * EARTH_RADIUS_KM * asin(sqrt(min(1.0, max(0.0, haversine))))


def estimate_eta_minutes(
    prep_minutes: int,
    restaurant_lat: float,
    restaurant_lng: float,
    customer_lat: float,
    customer_lng: float,
) -> int:
    """Estimate prep plus delivery time, rounded up to whole minutes."""

    if prep_minutes < 0:
        raise ValueError("prep_minutes cannot be negative")

    distance_km = haversine_km(
        restaurant_lat,
        restaurant_lng,
        customer_lat,
        customer_lng,
    )
    return ceil(prep_minutes + distance_km / DELIVERY_SPEED_KMH * 60)
