"""Places search over the curated dataset."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Literal

from planner.data.repository import AttractionFilter, Repository
from planner.schemas.common import GeoPoint, Provenance, ProvenanceKind
from planner.schemas.places import Attraction, Neighborhood, Restaurant
from planner.tools.base import ToolResult, wrap_result
from planner.tools.geo import haversine_km

Place = Attraction | Restaurant | Neighborhood
PlaceCategory = Literal["attraction", "restaurant", "neighborhood"]


def _dataset_provenance() -> Provenance:
    return Provenance(
        kind=ProvenanceKind.VERIFIED,
        source_name="Curated Dubai dataset",
        retrieved_at=datetime.now(UTC),
        reference_url=None,
    )


def search_places(
    repo: Repository,
    category: str,
    tags: Sequence[str] = (),
    near: GeoPoint | None = None,
    limit: int = 20,
) -> ToolResult[list[Place]]:
    """Filter places by category and tags, optionally sorted by distance to ``near``.

    ``category`` may be ``attraction``, ``restaurant``, ``neighborhood``, or an
    attraction category such as ``museum`` / ``beach``.
    """
    if limit < 1:
        raise ValueError("limit must be at least 1")

    kind = category.strip().lower()
    tag_tuple = tuple(tags)

    if kind in {"restaurant", "restaurants", "food"}:
        places: list[Place] = list(repo.restaurants(tags=tag_tuple))
    elif kind in {"neighborhood", "neighborhoods", "area"}:
        places = list(repo.neighborhoods())
        if tag_tuple:
            wanted = {t.lower() for t in tag_tuple}
            places = [
                p
                for p in places
                if isinstance(p, Neighborhood)
                and wanted.intersection(t.lower() for t in p.vibe_tags)
            ]
    elif kind in {"attraction", "attractions", "*"}:
        places = list(repo.attractions(AttractionFilter(tags=tag_tuple)))
    else:
        places = list(repo.attractions(AttractionFilter(category=kind, tags=tag_tuple)))

    if near is not None:
        places = sorted(places, key=lambda p: haversine_km(near, p.location))

    return wrap_result(
        places[:limit],
        _dataset_provenance(),
        from_cache=False,
        fallback_used=False,
    )
