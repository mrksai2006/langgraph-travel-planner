"""Phase 4 exit criteria: chained services on the example trip and demo BUD-001."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from planner.config import Settings
from planner.data.paths import SEED_DIR
from planner.data.repository import Repository
from planner.schemas.common import CrowdTolerance, HotelTier, Severity
from planner.schemas.request import TripRequest
from planner.services.budget import adjust, build_draft
from planner.services.review import run_rules


@pytest.fixture(scope="module")
def repo() -> Repository:
    return Repository(db_path=Path("/nonexistent/planner.db"), seed_dir=SEED_DIR)


def test_example_trip_produces_valid_draft(repo: Repository) -> None:
    request = TripRequest(
        num_days=4,
        budget_aed=Decimal("5000"),
        travelers=1,
        interests=["culture", "local food", "beaches"],
        hotel_preference=HotelTier.BUDGET,
        crowd_tolerance=CrowdTolerance.LOW,
        must_include=["Al Fahidi"],
        destination="Dubai",
        raw_text=(
            "Plan a 4-day trip to Dubai with a budget of AED 5,000, excluding flights. "
            "I enjoy cultural attractions, local food, and beaches. "
            "I prefer affordable hotels and want to avoid crowded places."
        ),
    )
    draft = build_draft(repo, request, settings=Settings())
    assert draft.hotel.tier is HotelTier.BUDGET
    assert len(draft.days) == 4
    assert draft.budget is not None
    assert draft.budget.total > 0
    assert draft.candidates is not None
    assert any(p.item.id == "attr_al_fahidi" for p in draft.candidates.attractions)

    report = run_rules(draft, repo, settings=Settings())
    blockers = [i for i in report.issues if i.severity is Severity.BLOCKER]
    # Happy path should be mostly clean; allow warnings.
    assert report.passed, blockers


def test_demo_scenario_fires_bud001_then_adjust_passes(repo: Repository) -> None:
    request = TripRequest(
        num_days=4,
        budget_aed=Decimal("1800"),
        travelers=1,
        interests=["culture", "local food", "beaches"],
        hotel_preference=HotelTier.MID_RANGE,
        crowd_tolerance=CrowdTolerance.LOW,
        destination="Dubai",
        raw_text="Demo scenario: mid-range hotels with a tight AED 1,800 budget",
    )
    draft = build_draft(repo, request, settings=Settings())
    assert draft.budget is not None
    first = run_rules(draft, repo, settings=Settings(), only=["BUD-001"])
    assert any(i.rule_id == "BUD-001" for i in first.issues)

    adjusted = adjust(repo, draft, settings=Settings())
    assert adjusted.budget is not None
    second = run_rules(adjusted, repo, settings=Settings(), only=["BUD-001"])
    assert not any(i.rule_id == "BUD-001" for i in second.issues), (
        adjusted.budget.total,
        request.budget_aed,
        adjusted.budget.alternatives[:3],
    )
    assert adjusted.budget.within_budget
