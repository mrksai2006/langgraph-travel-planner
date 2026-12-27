"""Phase 7 exit criteria: the Streamlit UI runs the planner end to end with the fake LLM."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from planner.config import Settings, get_settings
from planner.data.paths import SEED_DIR
from planner.data.repository import Repository
from planner.graph import runner
from planner.graph.nodes import PlannerDeps
from planner.graph.runner import PlannerRun, run_planner
from planner.schemas.common import ProvenanceKind
from planner.services.parser import DEMO_RAW_REQUEST, EXAMPLE_RAW_REQUEST
from planner.ui.view import (
    alternative_rows,
    budget_gauge,
    build_day_cards,
    category_rows,
    describe_outcome,
    provenance_shares,
)

APP_PATH = Path(__file__).resolve().parents[2] / "app" / "streamlit_app.py"
SAMPLE_EXAMPLE, SAMPLE_DEMO, SAMPLE_OUT_OF_SCOPE = 1, 2, 3


@pytest.fixture(scope="module")
def repo() -> Repository:
    return Repository(db_path=Path("/nonexistent/planner.db"), seed_dir=SEED_DIR)


def _run(repo: Repository, tmp: Path, text: str, **kw: object) -> PlannerRun:
    cfg = Settings(llm_provider="fake", runs_dir=tmp)
    deps = PlannerDeps.default(raw_text=text, settings=cfg, repo=repo)
    return run_planner(text, deps=deps, write_log=False, **kw)  # type: ignore[arg-type]


@pytest.fixture(scope="module")
def demo_run(repo: Repository, tmp_path_factory: pytest.TempPathFactory) -> PlannerRun:
    return _run(repo, tmp_path_factory.mktemp("runs"), DEMO_RAW_REQUEST)


# ── View models over a real run ───────────────────────────────────────────


def test_day_cards_resolve_names_legs_costs_and_provenance(
    demo_run: PlannerRun, repo: Repository
) -> None:
    final = demo_run.final
    assert final is not None
    cards = build_day_cards(final, repo)

    assert [c.day for c in cards] == [1, 2, 3, 4]
    for card, day in zip(cards, final.days, strict=True):
        assert len(card.slots) == len(day.activities)
        assert card.travel_minutes == sum(leg.duration_minutes for leg in day.legs)
        assert card.transport_cost == sum((leg.cost_aed for leg in day.legs), Decimal("0"))
        assert card.return_leg is not None and card.return_leg.to_name == final.hotel.name
        assert {s.kind for s in card.slots} >= {"lunch", "dinner", "attraction"}
        for slot in card.slots:
            assert slot.name != slot.activity_id
            assert slot.cost_aed is not None and slot.provenance is not None
            assert slot.leg_in is not None and slot.leg_in.to_name == slot.name


def test_budget_views_balance_and_show_the_pre_revision_alternatives(
    demo_run: PlannerRun,
) -> None:
    final = demo_run.final
    assert final is not None
    rows = category_rows(final.budget)
    assert sum((r.amount_aed for r in rows), Decimal("0")) == final.budget.total

    shares = provenance_shares(final.budget)
    assert [s.kind for s in shares] == [
        ProvenanceKind.VERIFIED,
        ProvenanceKind.API,
        ProvenanceKind.ESTIMATED,
    ]
    assert sum(s.share for s in shares) == pytest.approx(1.0)

    gauge = budget_gauge(final)
    assert gauge.within_budget and gauge.headroom_aed > 0 and gauge.ratio < 1

    alternatives, iteration = alternative_rows(final, demo_run.events)
    assert iteration == 0, "the final plan fits, so savings come from the over-budget draft"
    assert alternatives and all(a.saving_aed > 0 for a in alternatives)


def test_outcome_for_infeasible_budget_and_outstanding_blockers(demo_run: PlannerRun) -> None:
    final = demo_run.final
    assert final is not None
    assert describe_outcome("planned", None, final).level == "success"

    over = final.budget.model_copy(
        update={"within_budget": False, "minimum_feasible_aed": Decimal("1650")}
    )
    infeasible = describe_outcome("planned", None, final.model_copy(update={"budget": over}))
    assert infeasible.level == "error"
    assert "not feasible" in infeasible.title
    assert "AED 1,650.00" in infeasible.message

    stuck_review = demo_run.state["review_history"][0]
    stuck = describe_outcome("planned", None, final.model_copy(update={"review": stuck_review}))
    assert stuck.level == "warning"
    assert any(d.startswith("BUD-001") for d in stuck.details)


def test_start_date_override_reaches_the_request(repo: Repository, tmp_path: Path) -> None:
    run = _run(repo, tmp_path, EXAMPLE_RAW_REQUEST, start_date=date(2026, 12, 5))
    assert run.final is not None
    assert run.final.request.start_date == date(2026, 12, 5)
    assert any("2026-12-05" in a for a in run.final.assumptions)


# ── The page in a headless browser session ────────────────────────────────


@pytest.fixture
def app_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    monkeypatch.setenv("RUNS_DIR", str(tmp_path))
    monkeypatch.setenv("CHECKPOINTER", "none")
    get_settings.cache_clear()
    yield tmp_path
    get_settings.cache_clear()


def _app(sample: int, *, strict: bool = False, start: date | None = None) -> AppTest:
    at = AppTest.from_file(str(APP_PATH), default_timeout=120).run()
    at.toggle(key="use_fake_llm").set_value(True)
    at.toggle(key="strict").set_value(strict)
    if start is not None:
        at.date_input(key="start_date").set_value(start)
    at.selectbox(key="sample").select_index(sample).run()
    at.button(key="plan").click().run()
    assert not at.exception, at.exception
    return at


def _status_labels(at: AppTest) -> list[str]:
    return [s.label for s in at.status]


def test_page_renders_input_panel_and_attribution(app_env: Path) -> None:
    at = AppTest.from_file(str(APP_PATH)).run()

    assert not at.exception
    assert at.title[0].value == "Dubai AI Travel Planner"
    assert at.text_area(key="request_text").value == EXAMPLE_RAW_REQUEST
    assert at.button(key="plan").label == "Plan my trip"
    footer = [c.value for c in at.caption if "OpenStreetMap" in c.value]
    assert footer and "© [OpenStreetMap contributors]" in footer[0]
    assert "Weather data by [Open-Meteo.com]" in footer[0]


def test_example_request_runs_end_to_end_with_a_live_trace(app_env: Path) -> None:
    at = _app(SAMPLE_EXAMPLE)

    assert at.success and "Itinerary ready" in at.success[0].value
    assert [t.label for t in at.tabs] == ["Itinerary", "Budget", "Review"]
    labels = _status_labels(at)
    assert any(label.startswith("Destination research · iter 0") for label in labels)
    assert any(label.startswith("Logistics prep · iter 0") for label in labels)
    assert any(label.startswith("Finalize") for label in labels)
    assert all(s.state == "complete" for s in at.status)

    days = [m.value for m in at.markdown if m.value.startswith("#### Day")]
    assert len(days) == 4
    body = "\n".join(m.value for m in at.markdown)
    assert ":green-badge[verified]" in body and ":orange-badge[estimated]" in body
    assert list(app_env.glob("*.jsonl")), "the UI run should write a JSONL run log"

    # A rerun (any widget change) replays the stored trace instead of re-planning.
    at.toggle(key="live_weather").set_value(False).run()
    assert _status_labels(at) == labels


def test_demo_scenario_shows_budget_revision_in_trace_and_review(app_env: Path) -> None:
    at = _app(SAMPLE_DEMO)

    labels = _status_labels(at)
    assert any(label.startswith("↻ Budget adjust · iter 1") for label in labels)
    assert any("Revision — iteration 1" in m.value for m in at.markdown)

    rounds = [e.label for e in at.expander if e.label.startswith("Iteration")]
    assert rounds[0].startswith("Iteration 0 — failed · 1 blocker(s)")
    assert rounds[-1].startswith("Iteration 1 — passed")
    body = "\n".join(m.value for m in at.markdown)
    assert "**BUD-001** :red-badge[blocker]" in body
    assert "budget_adjust" in body, "revision notes should list the budget adjustment"
    assert "Resolved: BUD-001" in at.success[0].value


def test_strict_review_toggle_triggers_a_schedule_revision(app_env: Path) -> None:
    at = _app(SAMPLE_EXAMPLE, strict=True)

    labels = _status_labels(at)
    assert any(label.startswith("↻ Logistics plan") for label in labels)
    rounds = [e.label for e in at.expander if e.label.startswith("Iteration")]
    assert len(rounds) >= 2 and "failed" in rounds[0]


def test_start_date_picker_dates_the_day_cards(app_env: Path) -> None:
    at = _app(SAMPLE_EXAMPLE, start=date(2026, 12, 5))
    days = [m.value for m in at.markdown if m.value.startswith("#### Day")]
    assert days[0].startswith("#### Day 1 · Sat 05 Dec")


def test_out_of_scope_request_shows_a_readable_refusal(app_env: Path) -> None:
    at = _app(SAMPLE_OUT_OF_SCOPE)

    assert at.warning and "outside what the planner covers" in at.warning[0].value
    assert "Paris" in at.warning[0].value
    assert not at.tabs


def test_planner_crash_shows_an_error_state(app_env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*args: object, **kwargs: object) -> PlannerRun:
        raise RuntimeError("provider unavailable")

    monkeypatch.setattr(runner, "run_planner", boom)
    at = _app(SAMPLE_EXAMPLE)

    assert at.error and "The planner run failed" in at.error[0].value
    assert "provider unavailable" in at.error[0].value
