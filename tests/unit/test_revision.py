"""Deterministic fixes applied when review routes back to research or logistics."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from planner.config import Settings
from planner.data.paths import SEED_DIR
from planner.data.repository import Repository
from planner.schemas.common import CrowdTolerance, HotelTier, IssueCategory, Severity
from planner.schemas.draft import DraftItinerary
from planner.schemas.request import TripRequest
from planner.schemas.review import ReviewIssue
from planner.services.budget import build_draft
from planner.services.research import interest_match_score
from planner.services.review import run_rules
from planner.services.revision import revise_candidates, revise_schedule


@pytest.fixture(scope="module")
def repo() -> Repository:
    return Repository(db_path=Path("/nonexistent/planner.db"), seed_dir=SEED_DIR)


@pytest.fixture(scope="module")
def draft(repo: Repository) -> DraftItinerary:
    request = TripRequest(
        num_days=3,
        budget_aed=Decimal("5000"),
        interests=["culture", "local food", "beaches"],
        hotel_preference=HotelTier.BUDGET,
        crowd_tolerance=CrowdTolerance.LOW,
        raw_text="revision fixture",
    )
    return build_draft(repo, request, settings=Settings())


def _rule_ids(draft: DraftItinerary, repo: Repository, *, strict: bool) -> set[str]:
    report = run_rules(draft, repo, strict=strict, settings=Settings())
    return {i.rule_id for i in report.issues if i.severity is Severity.BLOCKER}


def test_strict_long_days_are_shortened(repo: Repository, draft: DraftItinerary) -> None:
    report = run_rules(draft, repo, strict=True, settings=Settings())
    assert any(i.rule_id == "SCH-001" for i in report.issues)

    days, notes = revise_schedule(
        repo,
        draft.request,
        draft.hotel,
        draft.days,
        draft.candidates or pytest.fail("draft has candidates"),
        report.issues,
        strict=True,
        settings=Settings(),
    )
    revised = draft.model_copy(update={"days": days})
    assert "SCH-001" not in _rule_ids(revised, repo, strict=True)
    assert notes


def test_duplicate_attraction_is_removed_from_the_later_day(
    repo: Repository, draft: DraftItinerary
) -> None:
    first = next(a for a in draft.days[0].activities if not a.is_meal)
    second_day = draft.days[1]
    duplicated = second_day.model_copy(
        update={"activities": [*second_day.activities, first.model_copy()]}
    )
    days = [draft.days[0], duplicated, *draft.days[2:]]
    broken = draft.model_copy(update={"days": days})
    report = run_rules(broken, repo, settings=Settings(), only=["DUP-001"])
    assert report.issues

    fixed_days, _ = revise_schedule(
        repo,
        broken.request,
        broken.hotel,
        broken.days,
        broken.candidates or pytest.fail("draft has candidates"),
        report.issues,
        settings=Settings(),
    )
    fixed = broken.model_copy(update={"days": fixed_days})
    assert "DUP-001" not in _rule_ids(fixed, repo, strict=False)
    assert first.activity_id in {a.activity_id for a in fixed_days[0].activities}


def test_uncovered_interest_promotes_a_matching_attraction(
    repo: Repository, draft: DraftItinerary
) -> None:
    candidates = draft.candidates
    assert candidates is not None
    stripped = candidates.model_copy(
        update={
            "attractions": [
                p for p in candidates.attractions if not interest_match_score(p.item, ["beaches"])
            ]
        }
    )
    issue = ReviewIssue(
        rule_id="PRF-001",
        severity=Severity.BLOCKER,
        category=IssueCategory.PREFERENCE,
        target="interest:beaches",
        message="Interest 'beaches' is not covered",
    )
    revised, notes = revise_candidates(repo, draft.request, stripped, [issue], settings=Settings())
    assert interest_match_score(revised.attractions[0].item, ["beaches"]) > 0
    assert len(revised.attractions) == len(stripped.attractions)
    assert any("beaches" in n for n in notes)


def test_missing_info_drops_the_place(repo: Repository, draft: DraftItinerary) -> None:
    candidates = draft.candidates
    assert candidates is not None
    target = candidates.attractions[0].item.id
    issue = ReviewIssue(
        rule_id="MIS-001",
        severity=Severity.BLOCKER,
        category=IssueCategory.MISSING_INFO,
        target=target,
        message="missing",
    )
    revised, _ = revise_candidates(repo, draft.request, candidates, [issue], settings=Settings())
    assert target not in {p.item.id for p in revised.attractions}
    assert target not in {p.item.id for p in revised.spare_attractions}
