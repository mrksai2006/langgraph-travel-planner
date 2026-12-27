"""Event tracer, sinks, run metrics, and the tracing switch."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from planner.config import Settings
from planner.llm import FakeChatModel, prompt_type_tag, structured_call
from planner.observability.events import AgentEvent, AgentStep, TokenUsage
from planner.observability.metrics import build_run_metadata
from planner.observability.sinks import JsonlSink, QueueSink, read_run_log, run_log_path
from planner.observability.tracer import NodeTracer
from planner.observability.tracing import configure_tracing
from planner.schemas.budget import BudgetBreakdown, ProvenanceAmounts
from planner.schemas.common import IssueCategory, Severity
from planner.schemas.request import TripRequest
from planner.schemas.review import ReviewIssue, ReviewReport
from planner.services.narrative import NarrativeResult


def _event(agent: str, step: AgentStep, **kw: object) -> AgentEvent:
    return AgentEvent(
        run_id="r1",
        agent=agent,
        step=step,
        iteration=0,
        timestamp=datetime.now(UTC),
        summary=f"{agent} {step.value}",
        **kw,  # type: ignore[arg-type]
    )


def test_tracer_collects_events_outside_a_graph() -> None:
    written: list[object] = []
    with NodeTracer(run_id="r1", agent="budget", iteration=2, writer=written.append) as t:
        t.tool_call("estimate_costs", "pricing", count=3)
        t.output("done", {"total": Decimal("10.50")})
        update = t.done({"budget": None})

    steps = [e.step for e in update["events"]]
    assert steps == [AgentStep.START, AgentStep.TOOL_CALL, AgentStep.OUTPUT, AgentStep.END]
    assert written == update["events"]
    assert all(e.iteration == 2 and e.run_id == "r1" for e in update["events"])
    assert update["events"][1].payload == {"tool": "estimate_costs", "count": 3}
    assert update["events"][2].payload == {"total": "10.50"}
    end = update["events"][-1]
    assert end.latency_ms is not None and end.payload == {"llm_calls": 0}


def test_tracer_counts_llm_calls_made_inside_it() -> None:
    model = FakeChatModel(responses={"narrative": {"summary": "hi"}})
    with NodeTracer(run_id="r1", agent="finalize", iteration=0, writer=None) as t:
        structured_call(model, NarrativeResult, f"go {prompt_type_tag('narrative')}")
        t.end()
    assert t.usage.calls == 1
    assert t.events[-1].payload == {"llm_calls": 1}

    # Calls outside the tracer are not attributed to it.
    structured_call(model, NarrativeResult, f"again {prompt_type_tag('narrative')}")
    assert t.usage.calls == 1


def test_tracer_emits_end_when_the_node_fails() -> None:
    tracer = NodeTracer(run_id="r1", agent="review", iteration=0, writer=None)
    with pytest.raises(ValueError), tracer:
        raise ValueError("boom")
    assert tracer.events[-1].step is AgentStep.END
    assert "boom" in tracer.events[-1].summary


def test_jsonl_sink_round_trip(tmp_path: Path) -> None:
    path = run_log_path(tmp_path / "runs", "abc")
    sink = JsonlSink(path)
    events = [_event("a", AgentStep.START), _event("a", AgentStep.END, latency_ms=5)]
    for event in events:
        sink.emit(event)
    sink.close()
    assert path == tmp_path / "runs" / "abc.jsonl"
    assert read_run_log(path) == events


def test_queue_sink_drains_until_closed() -> None:
    sink = QueueSink()
    sink.emit(_event("a", AgentStep.START))
    sink.emit(_event("a", AgentStep.END))
    sink.close()
    assert [e.step for e in sink.drain(timeout=1)] == [AgentStep.START, AgentStep.END]


def _report(passed: bool, *rule_ids: str) -> ReviewReport:
    issues = [
        ReviewIssue(
            rule_id=rid,
            severity=Severity.BLOCKER,
            category=IssueCategory.BUDGET,
            target="t",
            message="m",
        )
        for rid in rule_ids
    ]
    return ReviewReport(passed=passed, issues=issues, iteration=0)


def test_run_metadata_aggregates_events_and_reviews() -> None:
    start = datetime(2026, 11, 1, 10, 0, tzinfo=UTC)
    events = [
        _event("budget", AgentStep.TOOL_CALL, payload={"count": 4}),
        _event("budget", AgentStep.END, latency_ms=30, payload={"llm_calls": 1}),
        _event(
            "budget",
            AgentStep.END,
            latency_ms=20,
            payload={"llm_calls": 2},
            tokens=TokenUsage(prompt_tokens=5, completion_tokens=5, total_tokens=10),
        ),
        _event("review", AgentStep.TOOL_CALL),
    ]
    request = TripRequest(num_days=2, budget_aed=Decimal("1000"), raw_text="x")
    budget = BudgetBreakdown(
        accommodation=Decimal("500"),
        food=Decimal("100"),
        transport=Decimal("50"),
        activities=Decimal("0"),
        buffer=Decimal("50"),
        total=Decimal("700"),
        within_budget=True,
        by_provenance=ProvenanceAmounts(estimated=Decimal("700")),
    )
    meta = build_run_metadata(
        run_id="r1",
        started_at=start,
        events=events,
        review_history=[_report(False, "BUD-001"), _report(True)],
        iteration=1,
        request=request,
        budget=budget,
        finished_at=start + timedelta(seconds=2),
    )
    assert meta.latency_ms == 2000
    assert [(a.agent, a.latency_ms) for a in meta.agent_latency_ms] == [("budget", 50)]
    assert meta.llm_calls == 3
    assert meta.total_tokens == 10
    assert meta.tool_calls == 5
    assert meta.revisions == 1
    assert meta.issues_resolved == ["BUD-001"]
    assert meta.rule_pass_rate == 1.0
    assert meta.budget_headroom_aed == Decimal("300")


def test_configure_tracing_is_off_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LANGSMITH_TRACING", raising=False)
    assert configure_tracing(Settings(langsmith_tracing=False)) is False
    assert "LANGSMITH_TRACING" not in __import__("os").environ


def test_configure_tracing_exports_langsmith_env(monkeypatch: pytest.MonkeyPatch) -> None:
    import os

    for name in ("LANGSMITH_TRACING", "LANGSMITH_PROJECT", "LANGSMITH_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    settings = Settings(
        langsmith_tracing=True,
        langsmith_project="proj",
        langsmith_api_key="secret",  # type: ignore[arg-type]
    )
    try:
        assert configure_tracing(settings) is True
        assert os.environ["LANGSMITH_TRACING"] == "true"
        assert os.environ["LANGSMITH_PROJECT"] == "proj"
        assert os.environ["LANGSMITH_API_KEY"] == "secret"
    finally:
        for name in ("LANGSMITH_TRACING", "LANGSMITH_PROJECT", "LANGSMITH_API_KEY"):
            os.environ.pop(name, None)
