"""Research justification, review critique, and narrative with the fake LLM."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from planner.config import Settings
from planner.data.paths import SEED_DIR
from planner.data.repository import Repository
from planner.llm import StructuredCallError
from planner.llm_fake import critique_with_blocker_attempt, default_fake_chat_model
from planner.schemas.common import CrowdTolerance, HotelTier, Severity
from planner.schemas.places import CandidateSet
from planner.schemas.request import TripRequest
from planner.services.budget import build_draft
from planner.services.narrative import write_narrative
from planner.services.research import justify_candidates, select_candidates
from planner.services.review import CritiqueResult, critique_draft, run_review


@pytest.fixture(scope="module")
def repo() -> Repository:
    return Repository(db_path=Path("/nonexistent/planner.db"), seed_dir=SEED_DIR)


@pytest.fixture
def example_request() -> TripRequest:
    return TripRequest(
        num_days=4,
        budget_aed=Decimal("5000"),
        travelers=1,
        interests=["culture", "local food", "beaches"],
        hotel_preference=HotelTier.BUDGET,
        crowd_tolerance=CrowdTolerance.LOW,
        must_include=["Al Fahidi"],
        destination="Dubai",
        raw_text="example",
    )


def test_justify_candidates_keeps_only_dataset_ids(
    repo: Repository, example_request: TripRequest
) -> None:
    candidates = select_candidates(repo, example_request, Settings())
    # Ensure Al Fahidi is present so the canned reason can attach.
    assert any(p.item.id == "attr_al_fahidi" for p in candidates.attractions)
    justified = justify_candidates(
        candidates,
        example_request,
        model=default_fake_chat_model(),
    )
    fahidi = next(p for p in justified.attractions if p.item.id == "attr_al_fahidi")
    assert fahidi.reason is not None
    assert "culture" in fahidi.reason.lower() or "historic" in fahidi.reason.lower()
    # Invented ids from the LLM must not appear as reasons on real picks via unknown keys.
    assert all(
        p.reason is None or p.item.id != "invented_place"
        for group in (
            justified.attractions,
            justified.spare_attractions,
            justified.restaurants,
            justified.neighborhoods,
        )
        for p in group
    )


def test_critique_cannot_add_blocker(repo: Repository, example_request: TripRequest) -> None:
    draft = build_draft(repo, example_request, settings=Settings())
    issues = critique_draft(draft, model=critique_with_blocker_attempt())
    assert issues
    assert all(i.severity is not Severity.BLOCKER for i in issues)
    assert all(i.severity in {Severity.WARNING, Severity.INFO} for i in issues)
    assert all(i.rule_id == "LLM-001" for i in issues)


def test_run_review_merges_critique_without_failing_on_info(
    repo: Repository, example_request: TripRequest
) -> None:
    draft = build_draft(repo, example_request, settings=Settings())
    report = run_review(
        draft,
        repo,
        settings=Settings(),
        critique=True,
        model=default_fake_chat_model(),
    )
    assert any(i.rule_id == "LLM-001" for i in report.issues)
    # Info/warning critique must not flip pass when rules already passed.
    rules_only = run_review(
        draft,
        repo,
        settings=Settings(),
        critique=False,
        model=default_fake_chat_model(),
    )
    if rules_only.passed:
        assert report.passed


def test_critique_result_ignores_extra_summary_field() -> None:
    parsed = CritiqueResult.model_validate(
        {
            "summary": "Looks good overall.",
            "issues": [
                {
                    "severity": "info",
                    "category": "preference",
                    "target": "day_1",
                    "message": "Add more beach time",
                }
            ],
        }
    )
    assert len(parsed.issues) == 1
    assert parsed.issues[0].message == "Add more beach time"


def test_run_review_soft_fails_when_critique_breaks(
    repo: Repository, example_request: TripRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    draft = build_draft(repo, example_request, settings=Settings())

    def boom(*_args: object, **_kwargs: object) -> list[object]:
        raise StructuredCallError("bad critique")

    monkeypatch.setattr("planner.services.review.critique_draft", boom)
    report = run_review(
        draft,
        repo,
        settings=Settings(),
        critique=True,
        model=default_fake_chat_model(),
    )
    rules_only = run_review(
        draft,
        repo,
        settings=Settings(),
        critique=False,
        model=default_fake_chat_model(),
    )
    assert report.passed == rules_only.passed
    assert all(i.rule_id != "LLM-001" for i in report.issues)


def test_write_narrative(repo: Repository, example_request: TripRequest) -> None:
    draft = build_draft(repo, example_request, settings=Settings())
    text = write_narrative(draft, model=default_fake_chat_model())
    assert "Dubai" in text
    assert len(text) > 40


def test_justify_empty_candidate_set(example_request: TripRequest) -> None:
    empty = CandidateSet()
    result = justify_candidates(empty, example_request, model=default_fake_chat_model())
    assert result.attractions == []
