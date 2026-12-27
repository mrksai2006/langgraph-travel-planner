"""Revision routing after review (architecture §6). Kept outside the graph for unit tests."""

from __future__ import annotations

from collections.abc import Mapping, MutableMapping

from planner.config import get_settings
from planner.schemas.common import SEVERITY_RANK, IssueCategory, Severity
from planner.schemas.review import ReviewReport

# Routing keys returned to LangGraph conditional edges.
ROUTE_FINALIZE = "finalize"
ROUTE_BUDGET_ADJUST = "budget_adjust"
ROUTE_LOGISTICS_PLAN = "logistics_plan"
ROUTE_DESTINATION_RESEARCH = "destination_research"

_CATEGORY_ROUTE: dict[IssueCategory, str] = {
    IssueCategory.BUDGET: ROUTE_BUDGET_ADJUST,
    IssueCategory.SCHEDULE: ROUTE_LOGISTICS_PLAN,
    IssueCategory.DUPLICATE: ROUTE_LOGISTICS_PLAN,
    IssueCategory.PREFERENCE: ROUTE_DESTINATION_RESEARCH,
    IssueCategory.MISSING_INFO: ROUTE_DESTINATION_RESEARCH,
    IssueCategory.SCOPE: ROUTE_FINALIZE,
}


def route_after_review(
    state: Mapping[str, object] | MutableMapping[str, object],
    *,
    max_revisions: int | None = None,
) -> str:
    """Choose the next node after review, matching architecture §6."""
    report = state["review"]
    if not isinstance(report, ReviewReport):
        raise TypeError("state['review'] must be a ReviewReport")

    raw_iteration = state.get("iteration", 0)
    iteration = int(raw_iteration) if isinstance(raw_iteration, (int, float, str)) else 0
    if max_revisions is None:
        max_revisions = get_settings().max_revisions
    if report.passed or iteration >= max_revisions:
        return ROUTE_FINALIZE
    if not report.issues:
        return ROUTE_FINALIZE

    top = max(report.issues, key=lambda issue: SEVERITY_RANK.get(issue.severity, 0))
    # Prefer blockers when ranks tie — max already does that via SEVERITY_RANK.
    if top.severity is Severity.INFO and all(
        i.severity in {Severity.INFO, Severity.WARNING} for i in report.issues
    ):
        # Warnings alone never fail the plan; still route if somehow not passed.
        pass
    return _CATEGORY_ROUTE.get(top.category, ROUTE_FINALIZE)
