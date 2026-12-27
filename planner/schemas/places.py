"""Attractions, restaurants, neighborhoods, hotels, and ranked candidate sets."""

from datetime import datetime
from typing import Generic, TypeVar

from pydantic import Field

from planner.schemas.common import (
    CrowdLevel,
    GeoPoint,
    HotelTier,
    OpeningHours,
    PriceInfo,
    PriceRange,
    Provenance,
    SchemaModel,
    TimeInterval,
)

T = TypeVar("T")


class Attraction(SchemaModel):
    """A visitable place. ``rating`` is optional because the curated sources have no ratings."""

    id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    category: str = Field(min_length=1)
    location: GeoPoint
    neighborhood_id: str = Field(min_length=1)
    neighborhood: str = Field(min_length=1)
    avg_visit_minutes: int = Field(ge=1)
    entry_price: PriceInfo
    crowd_level: CrowdLevel
    tags: list[str] = Field(default_factory=list)
    hours: OpeningHours
    outdoor: bool = False
    peak_hours: list[TimeInterval] = Field(default_factory=list)
    rating: float | None = Field(default=None, ge=0, le=5, allow_inf_nan=False)
    source: Provenance

    def is_peak_at(self, moment: datetime) -> bool:
        """True when ``moment`` (Dubai local) falls inside a curated peak window."""
        current = moment.time()
        return any(window.start <= current <= window.end for window in self.peak_hours)


class Restaurant(SchemaModel):
    id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    cuisine: str = Field(min_length=1)
    tier: HotelTier
    price_per_person: PriceRange
    location: GeoPoint
    neighborhood_id: str = Field(min_length=1)
    neighborhood: str = Field(min_length=1)
    tags: list[str] = Field(default_factory=list)
    source: Provenance


class Neighborhood(SchemaModel):
    id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    location: GeoPoint
    vibe_tags: list[str] = Field(default_factory=list)
    avg_hotel_tier: HotelTier
    nearest_metro: str = Field(min_length=1)
    source: Provenance


class Hotel(SchemaModel):
    id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    neighborhood_id: str = Field(min_length=1)
    neighborhood: str = Field(min_length=1)
    tier: HotelTier
    nightly_aed: PriceRange
    location: GeoPoint
    nearest_metro: str | None = None
    source: Provenance


class RankedPick(SchemaModel, Generic[T]):
    """One scored candidate. ``reason`` is filled later by the research justification."""

    item: T
    score: float = Field(allow_inf_nan=False)
    reason: str | None = None


class CandidateSet(SchemaModel):
    """Ranked picks (best first) plus spare alternatives the review loop can swap in."""

    attractions: list[RankedPick[Attraction]] = Field(default_factory=list)
    restaurants: list[RankedPick[Restaurant]] = Field(default_factory=list)
    neighborhoods: list[RankedPick[Neighborhood]] = Field(default_factory=list)
    spare_attractions: list[RankedPick[Attraction]] = Field(default_factory=list)
    spare_restaurants: list[RankedPick[Restaurant]] = Field(default_factory=list)
