"""Research scoring and candidate selection."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from planner.config import Settings
from planner.data.paths import SEED_DIR
from planner.data.repository import Repository
from planner.schemas.common import CrowdTolerance, HotelTier
from planner.schemas.request import TripRequest
from planner.services.research import (
    INTEREST_MAP,
    interest_match_score,
    score_attraction,
    select_candidates,
)

EXAMPLE = TripRequest(
    num_days=4,
    budget_aed=Decimal("5000"),
    travelers=1,
    interests=["culture", "local food", "beaches"],
    hotel_preference=HotelTier.BUDGET,
    crowd_tolerance=CrowdTolerance.LOW,
    must_include=["Al Fahidi"],
    must_avoid=["skydiving"],
    destination="Dubai",
    raw_text="Plan a 4-day trip to Dubai with a budget of AED 5,000.",
)


@pytest.fixture(scope="module")
def repo() -> Repository:
    return Repository(db_path=Path("/nonexistent/planner.db"), seed_dir=SEED_DIR)


def test_interest_map_covers_example_interests() -> None:
    for interest in ("culture", "local food", "beaches"):
        assert interest in INTEREST_MAP


def test_must_include_forced_into_candidates(repo: Repository) -> None:
    candidates = select_candidates(repo, EXAMPLE, Settings())
    ids = [p.item.id for p in candidates.attractions]
    assert "attr_al_fahidi" in ids
    assert candidates.attractions
    assert candidates.restaurants
    assert candidates.spare_attractions


def test_scoring_ignores_missing_rating(repo: Repository) -> None:
    attraction = repo.attraction("attr_al_fahidi")
    assert attraction.rating is None
    settings = Settings(research_w3_rating=0.0)
    breakdown = score_attraction(attraction, EXAMPLE, settings)
    assert breakdown.rating == 0.0
    assert interest_match_score(attraction, ["culture"]) > 0
