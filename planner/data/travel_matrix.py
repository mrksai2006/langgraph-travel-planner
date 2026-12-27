"""Precompute travel times between attractions, hotels, and restaurant clusters."""

from __future__ import annotations

from collections import defaultdict
from datetime import UTC, datetime
from typing import Any

from planner.data.repository import FareTable, MetroStation, Repository
from planner.schemas.common import GeoPoint, TransportMode
from planner.tools.transport import estimate_leg


def restaurant_clusters(repo: Repository) -> list[tuple[str, GeoPoint]]:
    """One centroid per neighborhood that has restaurants."""
    buckets: dict[str, list[GeoPoint]] = defaultdict(list)
    for restaurant in repo.restaurants():
        buckets[restaurant.neighborhood_id].append(restaurant.location)
    clusters: list[tuple[str, GeoPoint]] = []
    for neighborhood_id, points in sorted(buckets.items()):
        lat = sum(p.lat for p in points) / len(points)
        lng = sum(p.lng for p in points) / len(points)
        clusters.append((f"rcluster_{neighborhood_id}", GeoPoint(lat=lat, lng=lng)))
    return clusters


def collect_matrix_nodes(repo: Repository) -> list[tuple[str, GeoPoint]]:
    """Attractions, hotels, and restaurant-neighborhood clusters."""
    nodes: list[tuple[str, GeoPoint]] = []
    for attraction in repo.attractions():
        nodes.append((attraction.id, attraction.location))
    for hotel in repo.hotels():
        nodes.append((hotel.id, hotel.location))
    nodes.extend(restaurant_clusters(repo))
    return nodes


def build_travel_matrix_entries(
    nodes: list[tuple[str, GeoPoint]],
    stations: list[MetroStation],
    fares: FareTable,
    *,
    computed_at: datetime | None = None,
    modes: tuple[TransportMode, ...] = (
        TransportMode.WALK,
        TransportMode.METRO,
        TransportMode.BUS,
        TransportMode.TAXI,
    ),
) -> list[dict[str, Any]]:
    """Compute matrix rows for every ordered pair and mode (including self-legs)."""
    stamp = (computed_at or datetime.now(UTC)).isoformat()
    entries: list[dict[str, Any]] = []
    for from_id, origin in nodes:
        for to_id, dest in nodes:
            for mode in modes:
                if from_id == to_id:
                    entries.append(
                        {
                            "from_id": from_id,
                            "to_id": to_id,
                            "mode": mode.value,
                            "minutes": 0,
                            "km": 0.0,
                            "source": "local_transport_model",
                            "computed_at": stamp,
                        }
                    )
                    continue
                priced = estimate_leg(origin, dest, mode, stations, fares)
                entries.append(
                    {
                        "from_id": from_id,
                        "to_id": to_id,
                        "mode": mode.value,
                        "minutes": priced.duration_minutes,
                        "km": round(priced.distance_km, 4),
                        "source": "local_transport_model",
                        "computed_at": stamp,
                    }
                )
    return entries


def build_travel_matrix_from_repo(repo: Repository) -> list[dict[str, Any]]:
    return build_travel_matrix_entries(
        collect_matrix_nodes(repo),
        repo.metro_stations(),
        repo.fares(),
    )
