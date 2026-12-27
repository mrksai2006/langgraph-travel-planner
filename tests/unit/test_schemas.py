"""Validators, enum parsing, and JSON round-trips for the Phase 1 contracts."""

from datetime import UTC, datetime, time, timedelta
from decimal import Decimal
from typing import Any

import pytest
from pydantic import ValidationError

from planner.observability.events import AgentStep
from planner.schemas.budget import BudgetAlternative, ProvenanceAmounts
from planner.schemas.common import (
    SEVERITY_RANK,
    CrowdLevel,
    CrowdTolerance,
    FlexibleStrEnum,
    GeoPoint,
    HotelTier,
    IssueCategory,
    OpeningHours,
    PriceInfo,
    PriceRange,
    Provenance,
    ProvenanceKind,
    SchemaModel,
    Severity,
    TimeInterval,
    TransportMode,
    format_aed,
)
from planner.schemas.itinerary import RunMetadata, WeatherSource
from planner.schemas.logistics import ScheduledActivity, TravelMatrix, TravelMatrixEntry
from planner.schemas.places import Attraction
from planner.schemas.request import TripRequest
from planner.schemas.review import RULE_CATALOG, ReviewIssue, ReviewReport
from tests.unit.schema_samples import (
    RETRIEVED_AT,
    every_schema,
    sample_attraction,
    sample_budget,
    sample_metadata,
    sample_price,
    sample_provenance,
    sample_request,
)


def revalidated(model: SchemaModel, **changes: object) -> SchemaModel:
    """Apply changes and run validation. ``model_copy`` does not validate."""
    data = model.model_dump()
    data.update(changes)
    return type(model).model_validate(data)


def test_public_schema_exports() -> None:
    import planner.schemas as schemas

    for name in schemas.__all__:
        assert hasattr(schemas, name)


def test_public_event_exports() -> None:
    import planner.observability as events

    for name in events.__all__:
        assert hasattr(events, name)


@pytest.mark.parametrize(
    ("enum_cls", "raw", "expected"),
    [
        (HotelTier, "budget", HotelTier.BUDGET),
        (HotelTier, "mid-range", HotelTier.MID_RANGE),
        (HotelTier, "Mid Range", HotelTier.MID_RANGE),
        (HotelTier, "UPSCALE", HotelTier.UPSCALE),
        (CrowdTolerance, "low", CrowdTolerance.LOW),
        (CrowdLevel, "HIGH", CrowdLevel.HIGH),
        (TransportMode, "metro", TransportMode.METRO),
        (Severity, "blocker", Severity.BLOCKER),
        (IssueCategory, "missing-info", IssueCategory.MISSING_INFO),
        (IssueCategory, "missing info", IssueCategory.MISSING_INFO),
        (ProvenanceKind, "Verified", ProvenanceKind.VERIFIED),
        (ProvenanceKind, "api", ProvenanceKind.API),
        (ProvenanceKind, "estimated", ProvenanceKind.ESTIMATED),
        (WeatherSource, "Open-Meteo", WeatherSource.OPEN_METEO),
        (WeatherSource, "climate normals", WeatherSource.CLIMATE_NORMALS),
        (AgentStep, "tool-call", AgentStep.TOOL_CALL),
    ],
)
def test_enum_parsing(enum_cls: type[FlexibleStrEnum], raw: str, expected: FlexibleStrEnum) -> None:
    assert enum_cls(raw) is expected


@pytest.mark.parametrize(
    "enum_cls",
    [HotelTier, CrowdTolerance, CrowdLevel, TransportMode, Severity, IssueCategory],
)
def test_unknown_enum_value_is_rejected(enum_cls: type[FlexibleStrEnum]) -> None:
    with pytest.raises(ValueError):
        enum_cls("not-a-member")


def test_enum_parser_ignores_non_strings() -> None:
    raw: Any = 1
    with pytest.raises(ValueError):
        HotelTier(raw)


def test_severity_rank_orders_blockers_first() -> None:
    assert SEVERITY_RANK[Severity.BLOCKER] > SEVERITY_RANK[Severity.WARNING]
    assert SEVERITY_RANK[Severity.WARNING] > SEVERITY_RANK[Severity.INFO]


def test_money_stays_exact_until_display() -> None:
    price = PriceInfo(amount_aed=Decimal("1.235"), provenance=sample_provenance())

    assert price.amount_aed == Decimal("1.235")
    assert format_aed(price.amount_aed) == "1.24"
    assert format_aed(Decimal("1.2")) == "1.20"
    assert format_aed(Decimal("-1.235")) == "-1.24"
    restored = PriceInfo.model_validate_json(price.model_dump_json())
    assert restored.amount_aed == Decimal("1.235")
    assert isinstance(price.model_dump(mode="json")["amount_aed"], str)


def test_money_accepts_int_and_decimal_string() -> None:
    from_int = sample_price("0")
    provenance = sample_provenance()
    parsed = PriceInfo.model_validate({"amount_aed": 10, "provenance": provenance})
    from_string = PriceInfo.model_validate({"amount_aed": "10.50", "provenance": provenance})

    assert from_int.amount_aed == Decimal("0")
    assert parsed.amount_aed == Decimal("10")
    assert from_string.amount_aed == Decimal("10.50")


@pytest.mark.parametrize("amount", [1.5, True, "nope", "NaN", object()])
def test_money_rejects_floats_bools_and_garbage(amount: object) -> None:
    with pytest.raises(ValidationError):
        PriceInfo.model_validate({"amount_aed": amount, "provenance": sample_provenance()})


def test_trip_request_accepts_bounds() -> None:
    one_day = sample_request().model_copy(update={"num_days": 1, "travelers": 1})
    seven_days = sample_request().model_copy(update={"num_days": 7})

    assert one_day.num_days == 1
    assert seven_days.travelers == 2
    assert seven_days.budget_aed == Decimal("5000")


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("num_days", 0, "greater than or equal to 1"),
        ("num_days", 8, "less than or equal to 7"),
        ("budget_aed", Decimal("0"), "greater than 0"),
        ("budget_aed", Decimal("-5"), "greater than 0"),
        ("travelers", 0, "greater than or equal to 1"),
        ("raw_text", "  ", "at least 1 character"),
        ("destination", "  ", "destination must not be blank"),
        ("interests", ["culture", " "], "entries must not be blank"),
    ],
)
def test_trip_request_validators(field: str, value: object, message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        revalidated(sample_request(), **{field: value})


def test_trip_request_parses_hotel_tier_alias() -> None:
    request = TripRequest.model_validate(
        {
            "num_days": 4,
            "budget_aed": "5000.00",
            "travelers": 1,
            "hotel_preference": "mid-range",
            "crowd_tolerance": "Low",
            "raw_text": "Four days in Dubai.",
        }
    )

    assert request.hotel_preference is HotelTier.MID_RANGE
    assert request.crowd_tolerance is CrowdTolerance.LOW
    assert request.model_dump(mode="json")["budget_aed"] == "5000.00"


def test_price_range_requires_min_at_most_max() -> None:
    with pytest.raises(ValidationError, match="min_aed must be less than or equal to max_aed"):
        PriceRange(
            min_aed=Decimal("20"),
            max_aed=Decimal("10"),
            provenance=sample_provenance(),
        )


def test_equal_price_bounds_are_valid() -> None:
    price_range = PriceRange(
        min_aed=Decimal("10"),
        max_aed=Decimal("10"),
        provenance=sample_provenance(),
    )
    assert price_range.min_aed == price_range.max_aed


def test_time_interval_must_move_forward() -> None:
    with pytest.raises(ValidationError, match="end must be after start"):
        TimeInterval(start=time(18, 0), end=time(9, 0))


def test_opening_hours_cover_a_visit_inside_one_interval() -> None:
    hours = OpeningHours.same_every_day(time(9, 0), time(18, 0))
    monday = datetime(2026, 11, 2, 10, 0, tzinfo=UTC)
    closed = datetime(2026, 11, 2, 8, 0, tzinfo=UTC)

    assert hours.is_open_at(monday)
    assert not hours.is_open_at(closed)
    assert hours.covers(monday, monday + timedelta(hours=2))
    assert not hours.covers(monday, monday.replace(hour=19))
    assert not hours.covers(monday, monday)


def test_opening_hours_reject_a_visit_that_crosses_midnight() -> None:
    hours = OpeningHours.same_every_day(time(9, 0), time(18, 0))
    start = datetime(2026, 11, 2, 17, 0, tzinfo=UTC)
    end = datetime(2026, 11, 3, 10, 0, tzinfo=UTC)

    assert not hours.covers(start, end)


def test_always_open_covers_any_positive_visit() -> None:
    hours = OpeningHours(always_open=True)
    start = datetime(2026, 11, 2, 23, 0, tzinfo=UTC)

    assert hours.is_open_at(start)
    assert hours.covers(start, start + timedelta(hours=3))


def test_weekday_index_is_monday_through_sunday() -> None:
    hours = OpeningHours.same_every_day(time(9, 0), time(12, 0))

    assert len(hours.intervals_on(0)) == 1
    with pytest.raises(ValueError, match="weekday"):
        hours.intervals_on(7)


def test_peak_hours() -> None:
    attraction = sample_attraction()
    peak = datetime(2026, 11, 2, 12, 0, tzinfo=UTC)
    quiet = datetime(2026, 11, 2, 9, 30, tzinfo=UTC)

    assert attraction.is_peak_at(peak)
    assert not attraction.is_peak_at(quiet)


def test_provenance_url_is_optional() -> None:
    provenance = revalidated(sample_provenance(), reference_url=None)
    assert isinstance(provenance, Provenance)
    assert provenance.reference_url is None


def test_provenance_url_must_be_http() -> None:
    with pytest.raises(ValidationError, match="reference_url"):
        revalidated(sample_provenance(), reference_url="ftp://example.com/fares")


def test_naive_datetime_is_rejected() -> None:
    with pytest.raises(ValidationError, match="timezone-aware"):
        revalidated(sample_provenance(), retrieved_at=datetime(2026, 10, 31, 8, 0))


def test_scheduled_activity_meal_rules() -> None:
    with pytest.raises(ValidationError, match="end must be after start"):
        ScheduledActivity(start=time(12, 0), end=time(12, 0), activity_id="cafe")
    with pytest.raises(ValidationError, match="lunch or dinner"):
        ScheduledActivity(
            start=time(12, 0),
            end=time(13, 0),
            activity_id="cafe",
            is_meal=True,
        )
    with pytest.raises(ValidationError, match="meal_slot requires is_meal"):
        ScheduledActivity(
            start=time(12, 0),
            end=time(13, 0),
            activity_id="cafe",
            meal_slot="lunch",
        )


def test_travel_matrix_lookup_and_duplicates() -> None:
    matrix = TravelMatrix(
        entries=[
            TravelMatrixEntry(
                from_id="hotel",
                to_id="museum",
                mode=TransportMode.BUS,
                duration_minutes=15,
                distance_km=3,
            )
        ]
    )

    assert matrix.lookup("hotel", "museum", "bus") is not None
    assert matrix.lookup("hotel", "museum", TransportMode.TAXI) is None
    with pytest.raises(ValidationError, match="duplicate matrix entry"):
        TravelMatrix(entries=[*matrix.entries, matrix.entries[0]])


def test_budget_totals_must_balance() -> None:
    budget = sample_budget()
    with pytest.raises(ValidationError, match="total must equal"):
        revalidated(budget, total=Decimal("1"))
    with pytest.raises(ValidationError, match="provenance amounts must sum to total"):
        revalidated(
            budget,
            by_provenance=ProvenanceAmounts(
                verified=Decimal("1"),
                api=Decimal("0"),
                estimated=Decimal("0"),
            ),
        )


def _alternative(payload: dict[str, object]) -> BudgetAlternative:
    return BudgetAlternative.model_validate(payload)


def test_budget_change_kinds() -> None:
    hotel = _alternative(
        {
            "description": "Cheaper hotel",
            "saving_aed": "80",
            "change": {"kind": "hotel_tier", "tier": "budget"},
        }
    )
    swap = _alternative(
        {
            "description": "Free museum instead",
            "saving_aed": Decimal("50"),
            "change": {"kind": "attraction_swap", "remove_id": "frame", "add_id": "al-fahidi"},
        }
    )
    mode = _alternative(
        {
            "description": "Metro instead of taxi",
            "saving_aed": Decimal("30"),
            "change": {"kind": "transport_mode", "from_id": "a", "to_id": "b", "mode": "metro"},
        }
    )
    food = _alternative(
        {
            "description": "Cheaper meals",
            "saving_aed": Decimal("20"),
            "change": {"kind": "food_tier", "tier": "mid-range"},
        }
    )

    assert hotel.change.kind == "hotel_tier"
    assert swap.change.kind == "attraction_swap"
    assert mode.change.kind == "transport_mode"
    assert food.change.kind == "food_tier"
    with pytest.raises(ValidationError):
        _alternative(
            {
                "description": "Impossible",
                "saving_aed": Decimal("1"),
                "change": {"kind": "teleport"},
            }
        )


def test_zero_saving_is_not_an_alternative() -> None:
    with pytest.raises(ValidationError):
        _alternative(
            {
                "description": "No saving",
                "saving_aed": Decimal("0"),
                "change": {"kind": "hotel_tier", "tier": "budget"},
            }
        )


def test_review_report_fails_closed_on_blockers() -> None:
    blocker = ReviewIssue(
        rule_id="SCH-001",
        severity=Severity.BLOCKER,
        category=IssueCategory.SCHEDULE,
        target="day-1",
        message="The day runs past 12 hours.",
        suggested_fix="Drop one stop.",
    )
    warning = blocker.model_copy(
        update={"rule_id": "SCH-002", "severity": Severity.WARNING, "message": "A long leg."}
    )

    assert ReviewReport(passed=True, issues=[warning], iteration=1).passed
    assert not ReviewReport(passed=False, issues=[blocker], iteration=0).passed
    with pytest.raises(ValidationError, match="passed cannot be true"):
        ReviewReport(passed=True, issues=[blocker], iteration=0)


def test_review_issue_ids_and_blank_fixes() -> None:
    ReviewIssue.model_validate(
        {
            "rule_id": "LLM-001",
            "severity": "info",
            "category": "preference",
            "target": "day-2",
            "message": "The beach day is similar to day 1.",
        }
    )
    with pytest.raises(ValidationError):
        ReviewIssue.model_validate(
            {
                "rule_id": "budget",
                "severity": "warning",
                "category": "budget",
                "target": "budget",
                "message": "Too vague.",
            }
        )
    with pytest.raises(ValidationError, match="suggested_fix"):
        ReviewIssue.model_validate(
            {
                "rule_id": "BUD-002",
                "severity": "warning",
                "category": "budget",
                "target": "buffer",
                "message": "Buffer is thin.",
                "suggested_fix": "   ",
            }
        )


def test_rule_catalog_matches_the_architecture_table() -> None:
    assert [spec.rule_id for spec in RULE_CATALOG] == [
        "BUD-001",
        "BUD-002",
        "SCH-001",
        "SCH-002",
        "SCH-003",
        "SCH-004",
        "SCH-005",
        "DUP-001",
        "PRF-001",
        "PRF-002",
        "PRF-003",
        "MIS-001",
        "SCP-001",
    ]
    assert len({spec.rule_id for spec in RULE_CATALOG}) == len(RULE_CATALOG)
    for spec in RULE_CATALOG:
        issue = ReviewIssue(
            rule_id=spec.rule_id,
            severity=spec.severity,
            category=spec.category,
            target="plan",
            message=spec.check,
        )
        assert issue.severity is spec.severity
        assert issue.category is spec.category


def test_run_metadata_rejects_a_finish_before_the_start() -> None:
    with pytest.raises(ValidationError, match="finished_at"):
        revalidated(sample_metadata(), finished_at=RETRIEVED_AT - timedelta(seconds=1))


def test_headroom_may_be_negative_but_not_a_float() -> None:
    metadata = revalidated(sample_metadata(), budget_headroom_aed=Decimal("-15.5"))
    assert isinstance(metadata, RunMetadata)
    assert metadata.budget_headroom_aed == Decimal("-15.5")
    with pytest.raises(ValidationError):
        RunMetadata.model_validate(
            {
                "run_id": "run-001",
                "started_at": RETRIEVED_AT,
                "budget_headroom_aed": 1.5,
            }
        )


def test_unknown_fields_are_rejected() -> None:
    with pytest.raises(ValidationError, match="Extra inputs"):
        GeoPoint.model_validate({"lat": 25.25, "lng": 55.5, "altitude": 1})


def test_rating_bounds() -> None:
    attraction = sample_attraction()
    rated = revalidated(attraction, rating=4.5)
    assert isinstance(rated, Attraction)
    assert rated.rating == 4.5
    with pytest.raises(ValidationError):
        revalidated(attraction, rating=5.5)


@pytest.mark.parametrize("model", every_schema(), ids=lambda model: type(model).__name__)
def test_json_round_trip(model: SchemaModel) -> None:
    restored = type(model).model_validate_json(model.model_dump_json())
    again = type(model).model_validate(model.model_dump())
    assert restored == model
    assert again == model
