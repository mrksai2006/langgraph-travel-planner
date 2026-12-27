"""Revision routing after review."""

from __future__ import annotations

from planner.graph.routing import (
    ROUTE_BUDGET_ADJUST,
    ROUTE_DESTINATION_RESEARCH,
    ROUTE_FINALIZE,
    ROUTE_LOGISTICS_PLAN,
    route_after_review,
)
from planner.schemas.common import IssueCategory, Severity
from planner.schemas.review import ReviewIssue, ReviewReport


def _issue(
    rule_id: str,
    category: IssueCategory,
    severity: Severity,
) -> ReviewIssue:
    return ReviewIssue(
        rule_id=rule_id,
        severity=severity,
        category=category,
        target="x",
        message="m",
        suggested_fix="f",
    )


def test_route_finalize_when_passed() -> None:
    state = {
        "review": ReviewReport(passed=True, issues=[], iteration=0),
        "iteration": 0,
    }
    assert route_after_review(state) == ROUTE_FINALIZE


def test_route_finalize_at_max_revisions() -> None:
    state = {
        "review": ReviewReport(
            passed=False,
            issues=[
                _issue("BUD-001", IssueCategory.BUDGET, Severity.BLOCKER),
            ],
            iteration=3,
        ),
        "iteration": 3,
    }
    assert route_after_review(state) == ROUTE_FINALIZE


def test_route_respects_explicit_max_revisions() -> None:
    state = {
        "review": ReviewReport(
            passed=False,
            issues=[_issue("BUD-001", IssueCategory.BUDGET, Severity.BLOCKER)],
            iteration=1,
        ),
        "iteration": 1,
    }
    assert route_after_review(state, max_revisions=1) == ROUTE_FINALIZE
    assert route_after_review(state, max_revisions=5) == ROUTE_BUDGET_ADJUST


def test_route_budget_adjust() -> None:
    state = {
        "review": ReviewReport(
            passed=False,
            issues=[_issue("BUD-001", IssueCategory.BUDGET, Severity.BLOCKER)],
            iteration=0,
        ),
        "iteration": 0,
    }
    assert route_after_review(state) == ROUTE_BUDGET_ADJUST


def test_route_schedule_and_preference() -> None:
    schedule = {
        "review": ReviewReport(
            passed=False,
            issues=[_issue("SCH-001", IssueCategory.SCHEDULE, Severity.BLOCKER)],
            iteration=0,
        ),
        "iteration": 0,
    }
    assert route_after_review(schedule) == ROUTE_LOGISTICS_PLAN

    preference = {
        "review": ReviewReport(
            passed=False,
            issues=[_issue("PRF-001", IssueCategory.PREFERENCE, Severity.BLOCKER)],
            iteration=0,
        ),
        "iteration": 0,
    }
    assert route_after_review(preference) == ROUTE_DESTINATION_RESEARCH
