"""Haversine distance and nearest-point helpers."""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from typing import TypeVar

from planner.schemas.common import GeoPoint

EARTH_RADIUS_KM = 6371.0

T = TypeVar("T")


def haversine_km(a: GeoPoint, b: GeoPoint) -> float:
    """Great-circle distance in kilometres between two WGS84 points."""
    lat1 = math.radians(a.lat)
    lat2 = math.radians(b.lat)
    d_lat = lat2 - lat1
    d_lng = math.radians(b.lng - a.lng)
    chord = math.sin(d_lat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(d_lng / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(min(1.0, math.sqrt(chord)))


def nearest(
    origin: GeoPoint,
    items: Sequence[T],
    location_of: Callable[[T], GeoPoint],
) -> tuple[T, float]:
    """Return the nearest item to ``origin`` and the haversine distance in km."""
    if not items:
        raise ValueError("items must not be empty")
    best = items[0]
    best_km = haversine_km(origin, location_of(best))
    for item in items[1:]:
        dist = haversine_km(origin, location_of(item))
        if dist < best_km:
            best = item
            best_km = dist
    return best, best_km
