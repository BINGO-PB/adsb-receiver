"""Geodesic helpers: relative position of an aircraft from the receiver.

Distances are great-circle (haversine) and azimuths are initial bearings, which
is what matters at ADS-B ranges (a few hundred km at most).
"""

import math

# Mean Earth radius (IUGG), in kilometres.
EARTH_RADIUS_KM = 6371.0088


def distance_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance between two points, in kilometres."""
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = phi2 - phi1
    dlambda = math.radians(lon2 - lon1)

    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(min(1.0, math.sqrt(a)))


def azimuth_deg(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Initial bearing from point 1 to point 2, in degrees (0 = north, clockwise)."""
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dlambda = math.radians(lon2 - lon1)

    y = math.sin(dlambda) * math.cos(phi2)
    x = math.cos(phi1) * math.sin(phi2) - math.sin(phi1) * math.cos(phi2) * math.cos(dlambda)
    return (math.degrees(math.atan2(y, x)) + 360.0) % 360.0


def relative_position(
    receiver_lat: float,
    receiver_lon: float,
    latitude: float | None,
    longitude: float | None,
) -> tuple[float, float] | None:
    """Return ``(distance_km, azimuth_deg)`` rounded for storage, or None."""
    if latitude is None or longitude is None:
        return None
    return (
        round(distance_km(receiver_lat, receiver_lon, latitude, longitude), 2),
        round(azimuth_deg(receiver_lat, receiver_lon, latitude, longitude), 1),
    )
