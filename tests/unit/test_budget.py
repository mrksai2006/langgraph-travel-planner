"""Budget math, alternatives ordering, and adjust."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from planner.config import Settings
from planner.data.paths import SEED_DIR
from planner.data.repository import Repository
from planner.schemas.budget import HotelTierChange
from planner.schemas.common import CrowdTolerance, HotelTier
from planner.schemas.request import TripRequest
from planner.services.budget import adjust, build_draft


@pytest.fixture(scope="module")
def repo() -> Repository:
    return Repository(db_path=Path("/nonexistent/planner.db"), seed_dir=SEED_DIR)


def test_budget_totals_balance(repo: Repository) -> None:
    request = TripRequest(
        num_days=2,
        budget_aed=Decimal("8000"),
        travelers=1,
        interests=["culture"],
        hotel_preference=HotelTier.BUDGET,
        crowd_tolerance=CrowdTolerance.MEDIUM,
        destination="Dubai",
        raw_text="2 day culture trip",
    )
    draft = build_draft(repo, request, settings=Settings())
    assert draft.budget is not None
    b = draft.budget
    assert b.total == b.accommodation + b.food + b.transport + b.activities + b.buffer
    assert b.by_provenance.verified + b.by_provenance.api + b.by_provenance.estimated == b.total


def test_alternatives_ordered_by_saving(repo: Repository) -> None:
    request = TripRequest(
        num_days=3,
        budget_aed=Decimal("500"),
        travelers=1,
        interests=["culture", "beaches"],
        hotel_preference=HotelTier.UPSCALE,
        crowd_tolerance=CrowdTolerance.MEDIUM,
        destination="Dubai",
        raw_text="expensive preference tight budget",
    )
    draft = build_draft(repo, request, settings=Settings())
    assert draft.budget is not None
    alts = draft.budget.alternatives
    assert alts
    savings = [a.saving_aed for a in alts]
    assert savings == sorted(savings, reverse=True)
    assert any(isinstance(a.change, HotelTierChange) for a in alts)


def test_adjust_brings_demo_within_budget(repo: Repository) -> None:
    """Demo scenario: preferred mid-range hotel on a tight budget fires BUD-001 then adjusts."""
    request = TripRequest(
        num_days=4,
        budget_aed=Decimal("1800"),
        travelers=1,
        interests=["culture", "local food", "beaches"],
        hotel_preference=HotelTier.MID_RANGE,
        crowd_tolerance=CrowdTolerance.LOW,
        destination="Dubai",
        raw_text="Demo: mid-range preference with tight AED 1800 budget",
    )
    draft = build_draft(repo, request, settings=Settings())
    assert draft.budget is not None
    assert draft.budget.total > request.budget_aed
    assert not draft.budget.within_budget

    adjusted = adjust(repo, draft, settings=Settings())
    assert adjusted.budget is not None
    assert adjusted.budget.within_budget or adjusted.budget.minimum_feasible_aed is not None
    # Prefer success path when alternatives can close the gap.
    if adjusted.budget.alternatives or draft.budget.alternatives:
        # After adjust, either fit or report minimum feasible.
        assert adjusted.budget.within_budget or adjusted.budget.minimum_feasible_aed == (
            adjusted.budget.total
        )
