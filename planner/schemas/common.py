"""Shared value types, money handling, and enums."""

from datetime import datetime, time
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from enum import StrEnum
from typing import Annotated, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    PlainSerializer,
    WithJsonSchema,
    field_validator,
    model_validator,
)

_AED_CENTS = Decimal("0.01")


def _enum_token(value: str) -> str:
    return "_".join(value.strip().lower().replace("-", " ").split())


_WEEKDAYS: tuple[str, ...] = (
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
    "saturday",
    "sunday",
)


def format_aed(amount: Decimal) -> str:
    """Format an AED amount for display, rounding half-up to cents.

    Stored amounts stay exact. Call this only when rendering a value.
    """
    rounded = amount.quantize(_AED_CENTS, rounding=ROUND_HALF_UP)
    return f"{rounded:.2f}"


def parse_exact_decimal(value: object) -> Decimal:
    """Accept Decimal, int, or a decimal string. Reject floats so binary error cannot enter."""
    if isinstance(value, (bool, float)):
        raise ValueError("value must be a Decimal, int, or decimal string, not a float or bool")
    if isinstance(value, Decimal):
        parsed = value
    elif isinstance(value, int):
        parsed = Decimal(value)
    elif isinstance(value, str):
        try:
            parsed = Decimal(value.strip())
        except InvalidOperation as exc:
            raise ValueError("value must be a decimal string") from exc
    else:
        raise ValueError("value must be a Decimal, int, or decimal string")
    if not parsed.is_finite():
        raise ValueError("value must be finite")
    return parsed


def serialize_decimal(value: Decimal) -> str:
    """Serialize a Decimal as a string so JSON keeps the exact value."""
    return format(value, "f")


ExactDecimal = Annotated[
    Decimal,
    BeforeValidator(parse_exact_decimal),
    PlainSerializer(serialize_decimal, return_type=str, when_used="json"),
    WithJsonSchema({"type": "string"}),
]
"""A finite decimal that is never coerced from float and is not rounded."""

Money = Annotated[ExactDecimal, Field(ge=0)]
"""Non-negative AED amount. Not rounded to cents."""

PositiveMoney = Annotated[ExactDecimal, Field(gt=0)]
"""AED amount strictly greater than zero. Not rounded to cents."""


def ensure_aware(value: datetime) -> datetime:
    if value.tzinfo is None or value.tzinfo.utcoffset(value) is None:
        raise ValueError("datetime must be timezone-aware")
    return value


AwareDatetime = Annotated[datetime, AfterValidator(ensure_aware)]


class FlexibleStrEnum(StrEnum):
    """StrEnum that also accepts case, space, and hyphen variants of its values."""

    @classmethod
    def _missing_(cls, value: object) -> Self | None:
        if not isinstance(value, str):
            return None
        normalized = _enum_token(value)
        for member in cls:
            if _enum_token(member.value) == normalized:
                return member
        return None


class ProvenanceKind(FlexibleStrEnum):
    VERIFIED = "verified"
    API = "api"
    ESTIMATED = "estimated"


class HotelTier(FlexibleStrEnum):
    BUDGET = "budget"
    MID_RANGE = "mid_range"
    UPSCALE = "upscale"


class CrowdTolerance(FlexibleStrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class CrowdLevel(FlexibleStrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class TransportMode(FlexibleStrEnum):
    WALK = "walk"
    METRO = "metro"
    BUS = "bus"
    TAXI = "taxi"


class Severity(FlexibleStrEnum):
    INFO = "info"
    WARNING = "warning"
    BLOCKER = "blocker"


class IssueCategory(FlexibleStrEnum):
    """Review issue categories. Values match the routing keys in architecture §6."""

    BUDGET = "budget"
    SCHEDULE = "schedule"
    DUPLICATE = "duplicate"
    PREFERENCE = "preference"
    MISSING_INFO = "missing_info"
    SCOPE = "scope"


# Higher rank wins when the revision router picks the top issue.
SEVERITY_RANK: dict[Severity, int] = {
    Severity.INFO: 0,
    Severity.WARNING: 1,
    Severity.BLOCKER: 2,
}


class SchemaModel(BaseModel):
    """Base for every contract model. Unknown fields are rejected."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Provenance(SchemaModel):
    """Where a fact came from, and how much trust to put in it."""

    kind: ProvenanceKind
    source_name: str = Field(min_length=1)
    retrieved_at: AwareDatetime | None = None
    reference_url: str | None = None

    @field_validator("reference_url")
    @classmethod
    def http_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not value.startswith(("https://", "http://")):
            raise ValueError("reference_url must be an http(s) URL")
        return value


class GeoPoint(SchemaModel):
    lat: float = Field(ge=-90, le=90, allow_inf_nan=False)
    lng: float = Field(ge=-180, le=180, allow_inf_nan=False)


class PriceInfo(SchemaModel):
    """A single AED price with its provenance."""

    amount_aed: Money
    provenance: Provenance


class PriceRange(SchemaModel):
    """An inclusive AED range. Both ends keep full decimal precision."""

    min_aed: Money
    max_aed: Money
    provenance: Provenance

    @model_validator(mode="after")
    def min_not_above_max(self) -> Self:
        if self.min_aed > self.max_aed:
            raise ValueError("min_aed must be less than or equal to max_aed")
        return self


class TimeInterval(SchemaModel):
    """A same-day clock window. Times are Dubai local and are not timezone-aware."""

    start: time
    end: time

    @model_validator(mode="after")
    def end_after_start(self) -> Self:
        if self.end <= self.start:
            raise ValueError("end must be after start")
        return self


class OpeningHours(SchemaModel):
    """Weekly opening hours. An empty day is closed. Moments are Dubai local time."""

    always_open: bool = False
    monday: list[TimeInterval] = Field(default_factory=list)
    tuesday: list[TimeInterval] = Field(default_factory=list)
    wednesday: list[TimeInterval] = Field(default_factory=list)
    thursday: list[TimeInterval] = Field(default_factory=list)
    friday: list[TimeInterval] = Field(default_factory=list)
    saturday: list[TimeInterval] = Field(default_factory=list)
    sunday: list[TimeInterval] = Field(default_factory=list)

    @classmethod
    def same_every_day(cls, start: time, end: time) -> Self:
        def window() -> TimeInterval:
            return TimeInterval(start=start, end=end)

        return cls(
            monday=[window()],
            tuesday=[window()],
            wednesday=[window()],
            thursday=[window()],
            friday=[window()],
            saturday=[window()],
            sunday=[window()],
        )

    def intervals_on(self, weekday: int) -> list[TimeInterval]:
        if not 0 <= weekday <= 6:
            raise ValueError("weekday must be 0 (Monday) through 6 (Sunday)")
        intervals: list[TimeInterval] = getattr(self, _WEEKDAYS[weekday])
        return intervals

    def is_open_at(self, moment: datetime) -> bool:
        if self.always_open:
            return True
        current = moment.time()
        return any(
            interval.start <= current <= interval.end
            for interval in self.intervals_on(moment.weekday())
        )

    def covers(self, start: datetime, end: datetime) -> bool:
        """True when the whole visit falls inside one interval on that Dubai-local day."""
        if end <= start:
            return False
        if self.always_open:
            return True
        if start.date() != end.date():
            return False
        return any(
            interval.start <= start.time() and end.time() <= interval.end
            for interval in self.intervals_on(start.weekday())
        )
