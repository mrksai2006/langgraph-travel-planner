"""Parser service with the fake LLM (Phase 5 exit criteria)."""

from __future__ import annotations

from decimal import Decimal

from planner.config import DEFAULT_BUDGET_AED_PER_DAY, Settings
from planner.llm_fake import fake_parser_model_for
from planner.schemas.common import CrowdTolerance, HotelTier
from planner.services.parser import (
    EXAMPLE_RAW_REQUEST,
    LLMTripParse,
    apply_defaults,
    parse_request,
)


def test_parse_example_request() -> None:
    result = parse_request(EXAMPLE_RAW_REQUEST, model=fake_parser_model_for("example"))
    assert result.status == "ok"
    assert result.request is not None
    req = result.request
    assert req.num_days == 4
    assert req.budget_aed == Decimal("5000")
    assert req.hotel_preference is HotelTier.BUDGET
    assert req.crowd_tolerance is CrowdTolerance.LOW
    assert "culture" in req.interests
    assert "beaches" in req.interests
    assert req.destination == "Dubai"
    assert req.excludes_flights is True


def test_parse_missing_budget_fills_defaults() -> None:
    raw = "Plan a culture trip in Dubai for a few days"
    result = parse_request(raw, model=fake_parser_model_for("missing_budget"))
    assert result.status == "ok"
    assert result.request is not None
    req = result.request
    assert req.num_days == 3
    assert req.travelers == 1
    assert req.hotel_preference is HotelTier.MID_RANGE
    assert req.crowd_tolerance is CrowdTolerance.MEDIUM
    expected = DEFAULT_BUDGET_AED_PER_DAY * Decimal(3) * Decimal(1)
    assert req.budget_aed == expected
    assert any("budget" in a.lower() for a in req.assumptions)
    assert any("traveler" in a.lower() for a in req.assumptions)


def test_parse_out_of_scope() -> None:
    result = parse_request(
        "Plan a 5-day trip to Paris",
        model=fake_parser_model_for("out_of_scope"),
    )
    assert result.status == "out_of_scope"
    assert result.request is None
    assert result.message is not None
    assert "Paris" in result.message or "scope" in result.message.lower()


def test_apply_defaults_rejects_too_many_days() -> None:
    parsed = LLMTripParse(destination="Dubai", num_days=10, budget_aed=Decimal("5000"))
    result = apply_defaults(parsed, "10 days in Dubai", Settings())
    assert result.status == "out_of_scope"
    assert result.message is not None
    assert "1–7" in result.message or "1-7" in result.message


def test_apply_defaults_rejects_non_dubai_without_flag() -> None:
    parsed = LLMTripParse(
        destination="Tokyo",
        num_days=4,
        budget_aed=Decimal("5000"),
        out_of_scope=False,
    )
    result = apply_defaults(parsed, "Tokyo trip", Settings())
    assert result.status == "out_of_scope"
