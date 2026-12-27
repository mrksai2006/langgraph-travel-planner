"""Run metrics derived from the event stream and review history (architecture §15)."""

from __future__ import annotations

from collections import defaultdict
from datetime import UTC, datetime

from planner.observability.events import AgentEvent, AgentStep
from planner.schemas.budget import BudgetBreakdown
from planner.schemas.common import Severity
from planner.schemas.itinerary import AgentLatency, RunMetadata, WeatherSource
from planner.schemas.request import TripRequest
from planner.schemas.review import RULE_CATALOG, ReviewReport


def _blocker_rules(report: ReviewReport) -> set[str]:
    return {i.rule_id for i in report.issues if i.severity is Severity.BLOCKER}


def build_run_metadata(
    *,
    run_id: str,
    started_at: datetime,
    events: list[AgentEvent],
    review_history: list[ReviewReport],
    iteration: int,
    request: TripRequest,
    budget: BudgetBreakdown,
    finished_at: datetime | None = None,
) -> RunMetadata:
    finished = finished_at or datetime.now(UTC)
    latency: dict[str, int] = defaultdict(int)
    llm_calls = 0
    tokens = 0
    tool_calls = 0
    for event in events:
        if event.step is AgentStep.END:
            latency[event.agent] += event.latency_ms or 0
            llm_calls += int((event.payload or {}).get("llm_calls", 0))
            tokens += event.tokens.total_tokens if event.tokens else 0
        elif event.step is AgentStep.TOOL_CALL:
            tool_calls += int((event.payload or {}).get("count", 1))

    resolved: list[str] = []
    rule_pass_rate: float | None = None
    if review_history:
        first, last = review_history[0], review_history[-1]
        resolved = sorted(_blocker_rules(first) - _blocker_rules(last))
        catalog_ids = {r.rule_id for r in RULE_CATALOG}
        failing = {i.rule_id for i in last.issues if i.rule_id in catalog_ids}
        rule_pass_rate = (len(catalog_ids) - len(failing)) / len(catalog_ids)

    return RunMetadata(
        run_id=run_id,
        started_at=started_at,
        finished_at=finished,
        latency_ms=max(0, int((finished - started_at).total_seconds() * 1000)),
        agent_latency_ms=[AgentLatency(agent=a, latency_ms=ms) for a, ms in latency.items()],
        llm_calls=llm_calls,
        total_tokens=tokens,
        tool_calls=tool_calls,
        weather_source=WeatherSource.NONE,
        revisions=iteration,
        issues_resolved=resolved,
        rule_pass_rate=rule_pass_rate,
        budget_headroom_aed=request.budget_aed - budget.total,
    )
