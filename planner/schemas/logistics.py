"""Routes, scheduled activities, day plans, and the precomputed travel matrix."""

from datetime import time
from typing import Literal, Self

from pydantic import Field, model_validator

from planner.schemas.common import Money, Provenance, SchemaModel, TransportMode


class RouteLeg(SchemaModel):
    from_id: str = Field(min_length=1)
    to_id: str = Field(min_length=1)
    mode: TransportMode
    duration_minutes: int = Field(ge=0)
    distance_km: float = Field(ge=0, allow_inf_nan=False)
    cost_aed: Money
    source: Provenance


class ScheduledActivity(SchemaModel):
    """A timed stop. ``activity_id`` refers to an attraction or restaurant."""

    start: time
    end: time
    activity_id: str = Field(min_length=1)
    is_meal: bool = False
    meal_slot: Literal["lunch", "dinner"] | None = None
    kind: Literal["attraction", "restaurant"] = "attraction"

    @model_validator(mode="after")
    def times_and_meal(self) -> Self:
        if self.end <= self.start:
            raise ValueError("end must be after start")
        if self.is_meal and self.meal_slot is None:
            raise ValueError("a meal activity needs a lunch or dinner slot")
        if self.meal_slot is not None and not self.is_meal:
            raise ValueError("meal_slot requires is_meal")
        return self


class DayPlan(SchemaModel):
    day: int = Field(ge=1, le=7)
    theme: str = ""
    activities: list[ScheduledActivity] = Field(default_factory=list)
    legs: list[RouteLeg] = Field(default_factory=list)


class TravelMatrixEntry(SchemaModel):
    from_id: str = Field(min_length=1)
    to_id: str = Field(min_length=1)
    mode: TransportMode
    duration_minutes: int = Field(ge=0)
    distance_km: float = Field(ge=0, allow_inf_nan=False)


class TravelMatrix(SchemaModel):
    """Precomputed legs keyed by origin, destination, and mode."""

    entries: list[TravelMatrixEntry] = Field(default_factory=list)

    @model_validator(mode="after")
    def unique_entries(self) -> Self:
        seen: set[tuple[str, str, TransportMode]] = set()
        for entry in self.entries:
            key = (entry.from_id, entry.to_id, entry.mode)
            if key in seen:
                raise ValueError(
                    f"duplicate matrix entry for {entry.from_id} -> {entry.to_id} by {entry.mode}"
                )
            seen.add(key)
        return self

    def lookup(
        self, from_id: str, to_id: str, mode: TransportMode | str
    ) -> TravelMatrixEntry | None:
        resolved = TransportMode(mode)
        for entry in self.entries:
            if entry.from_id == from_id and entry.to_id == to_id and entry.mode == resolved:
                return entry
        return None
