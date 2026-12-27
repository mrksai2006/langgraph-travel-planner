"""Phase 6 exit criteria: the LangGraph planner end to end with the fake LLM."""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver

from planner.__main__ import main
from planner.config import Settings
from planner.data.paths import SEED_DIR
from planner.data.repository import Repository
from planner.graph.graph import make_checkpointer
from planner.graph.nodes import (
    DESTINATION_RESEARCH,
    LOGISTICS_PLAN,
    LOGISTICS_PREPARE,
    PlannerDeps,
)
from planner.graph.runner import PlannerRun, run_planner
from planner.llm_fake import fake_parser_model_for
from planner.observability.events import AgentStep
from planner.observability.sinks import MemorySink, read_run_log
from planner.schemas.common import Severity
from planner.schemas.itinerary import FinalItinerary
from planner.schemas.review import ReviewIssue
from planner.services import review as review_service
from planner.services.parser import DEMO_RAW_REQUEST, EXAMPLE_RAW_REQUEST


@pytest.fixture(scope="module")
def repo() -> Repository:
    return Repository(db_path=Path("/nonexistent/planner.db"), seed_dir=SEED_DIR)


@pytest.fixture(scope="module")
def runs_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return tmp_path_factory.mktemp("runs")


def _settings(runs_dir: Path, **overrides: object) -> Settings:
    return Settings(llm_provider="fake", runs_dir=runs_dir, **overrides)  # type: ignore[arg-type]


def _run(
    repo: Repository,
    runs_dir: Path,
    text: str,
    *,
    strict: bool = False,
    checkpointer: BaseCheckpointSaver[Any] | None = None,
    **overrides: object,
) -> PlannerRun:
    cfg = _settings(runs_dir, **overrides)
    deps = PlannerDeps.default(raw_text=text, settings=cfg, repo=repo)
    return run_planner(text, strict=strict, deps=deps, checkpointer=checkpointer)


@pytest.fixture(scope="module")
def example_run(repo: Repository, runs_dir: Path) -> PlannerRun:
    saver = make_checkpointer(_settings(runs_dir, checkpointer="memory"))
    assert isinstance(saver, InMemorySaver)
    return _run(repo, runs_dir, EXAMPLE_RAW_REQUEST, checkpointer=saver)


def test_checkpointer_is_off_by_default(runs_dir: Path) -> None:
    assert make_checkpointer(_settings(runs_dir)) is None


def test_checkpoint_replays_typed_state(example_run: PlannerRun) -> None:
    snapshot = example_run.graph.get_state(example_run.config)
    assert isinstance(snapshot.values["final"], FinalItinerary)
    assert snapshot.values["final"] == example_run.final


@pytest.fixture(scope="module")
def demo_run(repo: Repository, runs_dir: Path) -> PlannerRun:
    return _run(repo, runs_dir, DEMO_RAW_REQUEST)


def test_example_request_returns_valid_final_itinerary(example_run: PlannerRun) -> None:
    final = example_run.final
    assert example_run.status == "planned"
    assert final is not None
    assert FinalItinerary.model_validate_json(final.model_dump_json()) == final
    assert final.review.passed
    assert len(final.days) == final.request.num_days == 4
    assert final.narrative
    assert final.metadata.run_id == example_run.run_id
    assert final.metadata.llm_calls > 0
    assert final.metadata.tool_calls > 0
    assert final.metadata.budget_headroom_aed == final.request.budget_aed - final.budget.total


def test_research_and_logistics_prepare_run_in_the_same_superstep(
    example_run: PlannerRun,
) -> None:
    history = list(example_run.graph.get_state_history(example_run.config))
    pending = [set(snapshot.next) for snapshot in history]
    assert {DESTINATION_RESEARCH, LOGISTICS_PREPARE} in pending
    # The join only fires once both branches have written.
    join_steps = [
        s.metadata["step"] for s in history if s.metadata and set(s.next) == {LOGISTICS_PLAN}
    ]
    fan_steps = [
        s.metadata["step"]
        for s in history
        if s.metadata and set(s.next) == {DESTINATION_RESEARCH, LOGISTICS_PREPARE}
    ]
    assert join_steps and fan_steps
    assert min(join_steps) == min(fan_steps) + 1


def test_every_node_emits_start_and_end_events(example_run: PlannerRun) -> None:
    events = example_run.state["events"]
    by_agent: dict[str, set[AgentStep]] = {}
    for event in events:
        by_agent.setdefault(event.agent, set()).add(event.step)
    for agent, steps in by_agent.items():
        assert {AgentStep.START, AgentStep.END} <= steps, agent
    assert {e.model_dump_json() for e in example_run.events} == {
        e.model_dump_json() for e in events
    }


def test_demo_scenario_revises_through_budget_adjust(demo_run: PlannerRun) -> None:
    final = demo_run.final
    assert final is not None
    assert final.review.passed
    assert final.metadata.revisions >= 1
    assert "BUD-001" in final.metadata.issues_resolved
    assert final.budget.within_budget

    assert demo_run.log_path is not None and demo_run.log_path.is_file()
    logged = read_run_log(demo_run.log_path)
    adjustments = [e for e in logged if e.agent == "budget_adjust" and e.step is AgentStep.REVISION]
    assert adjustments, "run log should record the budget revision"
    payload = adjustments[0].payload or {}
    assert Decimal(str(payload["after_total"])) < Decimal(str(payload["before_total"]))
    assert any("budget_adjust" in note for note in demo_run.state["revision_notes"])


def test_permanently_failing_rule_stops_at_max_revisions(
    repo: Repository, runs_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def always_fails(ctx: review_service.RuleContext) -> list[ReviewIssue]:
        return [review_service._issue("SCH-003", "attr_never_fixable", "Always fails")]

    monkeypatch.setitem(review_service.RULE_FUNCTIONS, "SCH-003", always_fails)
    run = _run(repo, runs_dir, EXAMPLE_RAW_REQUEST, max_revisions=2)

    final = run.final
    assert final is not None
    assert final.review.passed is False
    assert run.state["iteration"] == 2
    assert final.metadata.revisions == 2
    outstanding = [i for i in final.review.issues if i.severity is Severity.BLOCKER]
    assert any(i.rule_id == "SCH-003" for i in outstanding)
    reviews = [e for e in run.state["events"] if e.agent == "review" and e.step is AgentStep.OUTPUT]
    assert len(reviews) == 3


def test_strict_review_triggers_a_schedule_revision(repo: Repository, runs_dir: Path) -> None:
    run = _run(repo, runs_dir, EXAMPLE_RAW_REQUEST, strict=True)
    final = run.final
    assert final is not None
    assert final.review.passed
    assert final.metadata.revisions >= 1
    assert any(
        e.agent == LOGISTICS_PLAN and e.step is AgentStep.REVISION for e in run.state["events"]
    )


def test_out_of_scope_request_skips_planning(repo: Repository, runs_dir: Path) -> None:
    cfg = _settings(runs_dir)
    deps = PlannerDeps(
        repo=repo,
        settings=cfg,
        model_for=lambda role: fake_parser_model_for("out_of_scope"),
    )
    sink = MemorySink()
    run = run_planner("Plan 5 days in Paris", deps=deps, sinks=[sink], write_log=False)

    assert run.status == "out_of_scope"
    assert run.final is None
    assert run.message and "Paris" in run.message
    agents = {e.agent for e in sink.events}
    assert DESTINATION_RESEARCH not in agents
    assert "finalize" in agents


def test_cli_prints_final_itinerary_json(capsys: pytest.CaptureFixture[str]) -> None:
    code = main(["--demo", "--fake", "--no-log", "--quiet"])
    out = capsys.readouterr().out
    assert code == 0
    data = json.loads(out)
    final = FinalItinerary.model_validate(data)
    assert final.review.passed
    assert final.metadata.revisions >= 1
