"""Trip request and traveler preferences."""

from datetime import date

from pydantic import Field, field_validator

from planner.schemas.common import CrowdTolerance, HotelTier, PositiveMoney, SchemaModel


def _non_blank_items(value: list[str]) -> list[str]:
    cleaned = [item.strip() for item in value]
    if any(not item for item in cleaned):
        raise ValueError("entries must not be blank")
    return cleaned


class TravelerPreferences(SchemaModel):
    """Interests and constraints the research and review agents honor."""

    interests: list[str] = Field(default_factory=list)
    hotel_preference: HotelTier = HotelTier.MID_RANGE
    crowd_tolerance: CrowdTolerance = CrowdTolerance.MEDIUM
    must_include: list[str] = Field(default_factory=list)
    must_avoid: list[str] = Field(default_factory=list)

    @field_validator("interests", "must_include", "must_avoid")
    @classmethod
    def items_not_blank(cls, value: list[str]) -> list[str]:
        return _non_blank_items(value)


class TripRequest(TravelerPreferences):
    """Parsed trip constraints. Days, budget, and party size are validated here."""

    num_days: int = Field(ge=1, le=7)
    start_date: date | None = None
    budget_aed: PositiveMoney
    excludes_flights: bool = True
    travelers: int = Field(default=1, ge=1)
    destination: str = "Dubai"
    raw_text: str = Field(min_length=1)
    assumptions: list[str] = Field(default_factory=list)

    @field_validator("destination")
    @classmethod
    def destination_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("destination must not be blank")
        return value.strip()

    @field_validator("assumptions")
    @classmethod
    def assumptions_not_blank(cls, value: list[str]) -> list[str]:
        return _non_blank_items(value)
