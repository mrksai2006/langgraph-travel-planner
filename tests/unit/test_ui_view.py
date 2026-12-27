"""View-model helpers behind the Streamlit panels (no browser needed)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from itertools import count

import pytest

from planner.config import Settings
from planner.observability.events import AgentEvent, AgentStep
from planner.schemas.common import IssueCategory, ProvenanceKind, Severity
from planner.schemas.review import ReviewIssue, ReviewReport
from planner.ui.view import (
    TraceBuilder,
    describe_exception,
    describe_outcome,
    group_trace,
    missing_credentials,
    provenance_badge,
    review_rounds,
    run_settings,
    severity_badge,
)

_clock = count()


def _event(agent: str, step: AgentStep, iteration: int = 0, **kw: object) -> AgentEvent:
    return AgentEvent(
        run_id="run",
        agent=agent,
        step=step,
        iteration=iteration,
        timestamp=datetime(2026, 11, 1, tzinfo=UTC) + timedelta(seconds=next(_clock)),
        summary=str(kw.pop("summary", f"{agent} {step.value}")),
        **kw,  # type: ignore[arg-type]
    )


def test_trace_builder_tracks_parallel_branches_and_active_agents() -> None:
    builder = TraceBuilder()
    builder.add(_event("destination_research", AgentStep.START))
    builder.add(_event("logistics_prepare", AgentStep.START))
    builder.add(_event("logistics_prepare", AgentStep.TOOL_CALL, summary="Looking up hotels"))

    assert builder.active_nodes == ["destination_research", "logistics_prepare"]
    states = builder.agent_states()
    assert states["research"] == "active"
    assert states["logistics"] == "active"
    assert states["budget"] == "idle"

    builder.add(_event("logistics_prepare", AgentStep.END, latency_ms=4))
    builder.add(_event("destination_research", AgentStep.OUTPUT, summary="16 attractions"))
    builder.add(_event("destination_research", AgentStep.END, latency_ms=9))

    assert builder.active_nodes == []
    assert builder.agent_states()["research"] == "done"
    research, prep = builder.steps
    assert [e.step for e in prep.tool_calls] == [AgentStep.TOOL_CALL]
    assert research.headline == "16 attractions"
    assert research.label == "Destination research · iter 0 — 16 attractions (9 ms)"


def test_each_node_execution_is_its_own_step_and_revisions_are_marked() -> None:
    events = [
        _event("budget", AgentStep.START),
        _event("budget", AgentStep.OUTPUT, summary="over budget"),
        _event("budget", AgentStep.END, latency_ms=1),
        _event("budget_adjust", AgentStep.START, iteration=1),
        _event("budget_adjust", AgentStep.REVISION, iteration=1, summary="meals → budget"),
        _event("budget_adjust", AgentStep.END, iteration=1, latency_ms=2),
        _event("budget", AgentStep.START, iteration=1),
        _event("budget", AgentStep.END, iteration=1, latency_ms=1),
    ]
    steps = group_trace(events)

    assert [(s.node, s.iteration) for s in steps] == [
        ("budget", 0),
        ("budget_adjust", 1),
        ("budget", 1),
    ]
    assert steps[1].revised and steps[1].label.startswith("↻ Budget adjust · iter 1")
    assert not steps[0].revised
    assert steps[2].headline == "finished"


def test_badges_use_streamlit_badge_markdown() -> None:
    assert provenance_badge(ProvenanceKind.VERIFIED) == ":green-badge[verified]"
    assert provenance_badge(ProvenanceKind.API) == ":blue-badge[API]"
    assert provenance_badge(ProvenanceKind.ESTIMATED) == ":orange-badge[estimated]"
    assert severity_badge(Severity.BLOCKER) == ":red-badge[blocker]"


def _issue(rule_id: str, severity: Severity, target: str = "day_1") -> ReviewIssue:
    return ReviewIssue(
        rule_id=rule_id,
        severity=severity,
        category=IssueCategory.SCHEDULE,
        target=target,
        message=f"{rule_id} on {target}",
    )


def test_review_rounds_group_by_iteration_and_rule_with_blockers_first() -> None:
    history = [
        ReviewReport(
            passed=False,
            iteration=0,
            issues=[
                _issue("SCH-004", Severity.WARNING),
                _issue("SCH-001", Severity.BLOCKER, "day_1"),
                _issue("SCH-001", Severity.BLOCKER, "day_3"),
            ],
        ),
        ReviewReport(passed=True, iteration=1, issues=[_issue("SCH-004", Severity.WARNING)]),
    ]
    first, second = review_rounds(history)

    assert [g.rule_id for g in first.groups] == ["SCH-001", "SCH-004"]
    assert [i.target for i in first.groups[0].issues] == ["day_1", "day_3"]
    assert first.count(Severity.BLOCKER) == 2
    assert first.title.startswith("Iteration 0 — failed · 2 blocker(s), 1 warning(s)")
    assert second.passed and second.title.startswith("Iteration 1 — passed")


def test_outcome_for_out_of_scope_and_unparseable_requests() -> None:
    scope = describe_outcome("out_of_scope", "Destination is Paris", None)
    assert scope.level == "warning"
    assert "Paris" in scope.message
    assert any("1 to 7 days" in d for d in scope.details)

    failed = describe_outcome("error", "Could not understand the request: bad JSON", None)
    assert failed.level == "error"
    assert "could not understand" in failed.title
    assert "bad JSON" in failed.message

    crashed = describe_exception(RuntimeError("no API key"))
    assert crashed.level == "error"
    assert "RuntimeError: no API key" in crashed.message


@pytest.fixture
def no_key_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "GROQ_API_KEY",
        "GOOGLE_API_KEY",
        "OLLAMA_API_KEY",
        "OPENAI_API_KEY",
        "LLM_API_KEY",
    ):
        monkeypatch.delenv(name, raising=False)


def test_missing_credentials_lists_providers_without_keys(no_key_env: None) -> None:
    cfg = Settings(_env_file=None, llm_provider="groq", llm_provider_review="ollama")  # type: ignore[call-arg]
    assert missing_credentials(cfg) == ["groq", "ollama"]

    with_groq = cfg.model_copy(update={"groq_api_key": "k"})
    assert missing_credentials(with_groq) == ["ollama"]

    assert missing_credentials(cfg.model_copy(update={"llm_provider": "fake"})) == []


def test_run_settings_applies_ui_toggles() -> None:
    base = Settings(_env_file=None, llm_provider="groq", enable_weather_api=True)  # type: ignore[call-arg]
    cfg = run_settings(base, use_fake_llm=True, live_weather=False)
    assert cfg.llm_provider == "fake"
    assert cfg.enable_weather_api is False
    assert run_settings(base, use_fake_llm=False, live_weather=True).llm_provider == "groq"
