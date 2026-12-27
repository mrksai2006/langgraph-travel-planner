"""Streamlit UI for the Dubai AI Travel Planner (architecture §10).

Run with ``streamlit run app/streamlit_app.py``. The graph streams ``AgentEvent``s into a
live trace while it runs; the itinerary, budget, and review panels render from the result.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import streamlit as st

from planner.config import get_settings
from planner.data.repository import Repository
from planner.graph.nodes import PlannerDeps
from planner.graph.runner import run_planner
from planner.observability.events import AgentEvent, AgentStep
from planner.schemas.itinerary import FinalItinerary
from planner.schemas.review import ReviewReport
from planner.services.parser import (
    DEMO_RAW_REQUEST,
    EXAMPLE_RAW_REQUEST,
    OUT_OF_SCOPE_RAW_REQUEST,
)
from planner.ui.view import (
    AGENT_LABELS,
    NODE_LABELS,
    Outcome,
    TraceBuilder,
    TraceStep,
    aed,
    alternative_rows,
    budget_gauge,
    build_day_cards,
    category_rows,
    describe_exception,
    describe_outcome,
    event_line,
    missing_credentials,
    provenance_badge,
    provenance_shares,
    review_rounds,
    run_settings,
    severity_badge,
)

SAMPLE_PROMPTS: dict[str, str] = {
    "Example: 4 days of culture, local food, and beaches (AED 5,000)": EXAMPLE_RAW_REQUEST,
    "Demo: tight budget that forces a budget revision (AED 1,800)": DEMO_RAW_REQUEST,
    "Out of scope: 5 days in Paris": OUT_OF_SCOPE_RAW_REQUEST,
}
CUSTOM_PROMPT = "Custom request"

ATTRIBUTION = (
    "Map data © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright) · "
    "Weather data by [Open-Meteo.com](https://open-meteo.com/)"
)


@dataclass
class StoredRun:
    """What the panels need from a finished run, kept in session state across reruns."""

    outcome: Outcome
    events: list[AgentEvent]
    final: FinalItinerary | None = None
    review_history: list[ReviewReport] = field(default_factory=list)
    revision_notes: list[str] = field(default_factory=list)
    run_id: str | None = None
    log_path: Path | None = None


@st.cache_resource
def _repository() -> Repository:
    return Repository()


# ── Live trace ────────────────────────────────────────────────────────────


class LiveTrace:
    """Event sink that draws one ``st.status`` box per node execution as events arrive."""

    def __init__(self, container: Any) -> None:
        self.builder = TraceBuilder()
        self.events: list[AgentEvent] = []
        with container:
            self._strip = st.empty()
            self._body = st.container()
        self._boxes: dict[int, Any] = {}
        self._iteration = 0
        self._render_strip(finished=False)

    def emit(self, event: AgentEvent) -> None:
        self.events.append(event)
        step, created = self.builder.add(event)
        if created:
            self._open_box(step)
        box = self._boxes[id(step)]
        if event.step not in {AgentStep.START, AgentStep.END}:
            box.markdown(event_line(event))
        box.update(label=step.label, state="complete" if step.finished else "running")
        self._render_strip(finished=False)

    def close(self) -> None:
        self._render_strip(finished=True)

    def _open_box(self, step: TraceStep) -> None:
        with self._body:
            if step.iteration != self._iteration:
                self._iteration = step.iteration
                st.markdown(f":orange[**↻ Revision — iteration {step.iteration}**]")
            self._boxes[id(step)] = st.status(step.label, state="running", expanded=False)

    def _render_strip(self, *, finished: bool) -> None:
        badges: list[str] = []
        for agent, state in self.builder.agent_states().items():
            label = AGENT_LABELS[agent]
            if state == "active":
                badges.append(f":orange-badge[▶ {label}]")
            elif state == "done":
                badges.append(f":green-badge[✓ {label}]")
            else:
                badges.append(f":gray-badge[{label}]")
        active = ", ".join(NODE_LABELS.get(n, n) for n in self.builder.active_nodes)
        if active:
            status = f"Running: **{active}**"
        elif finished:
            status = f"Run complete · {len(self.builder.steps)} node executions"
        else:
            status = "Waiting for the first agent…"
        self._strip.markdown(" ".join(badges) + "  \n" + status)


def _replay_trace(container: Any, events: list[AgentEvent]) -> None:
    trace = LiveTrace(container)
    for event in events:
        trace.emit(event)
    trace.close()


# ── Input panel ───────────────────────────────────────────────────────────


def _apply_sample() -> None:
    choice = st.session_state["sample"]
    if choice in SAMPLE_PROMPTS:
        st.session_state["request_text"] = SAMPLE_PROMPTS[choice]


@dataclass(frozen=True)
class RunInputs:
    text: str
    use_fake_llm: bool
    strict: bool
    live_weather: bool
    start_date: date | None


def _input_panel() -> RunInputs | None:
    settings = get_settings()
    missing = missing_credentials(settings)

    with st.sidebar:
        st.header("Run options")
        use_fake = st.toggle(
            "Use offline fake LLM",
            value=bool(missing),
            key="use_fake_llm",
            help="Canned model outputs: no API key or network needed. "
            "It recognizes the sample prompts; other text is parsed as the example.",
        )
        if not use_fake:
            st.caption(
                f"Provider: `{settings.llm_provider}` · review: "
                f"`{settings.provider_for_role('review')}`"
            )
            if missing:
                st.warning(f"No API key found for: {', '.join(missing)}")
        strict = st.toggle(
            "Strict review",
            key="strict",
            help="Tightens review thresholds (10-hour day cap) to force a schedule revision.",
        )
        live_weather = st.toggle(
            "Live weather (Open-Meteo)",
            value=settings.enable_weather_api,
            key="live_weather",
            help="Live forecasts arrive in Phase 8; until then climate normals are used.",
        )
        start = st.date_input("Start date (optional)", value=None, key="start_date")

    st.selectbox(
        "Sample prompts",
        [CUSTOM_PROMPT, *SAMPLE_PROMPTS],
        index=1,
        key="sample",
        on_change=_apply_sample,
    )
    if "request_text" not in st.session_state:
        st.session_state["request_text"] = EXAMPLE_RAW_REQUEST
    text = st.text_area("Describe your Dubai trip", key="request_text", height=110)
    clicked = st.button("Plan my trip", type="primary", key="plan")
    if not clicked:
        return None
    if not text.strip():
        st.error("Enter a trip request or pick a sample prompt.")
        return None
    return RunInputs(
        text=text.strip(),
        use_fake_llm=use_fake,
        strict=strict,
        live_weather=live_weather,
        start_date=start if isinstance(start, date) else None,
    )


def _plan(inputs: RunInputs, trace_container: Any) -> StoredRun:
    settings = run_settings(
        get_settings(), use_fake_llm=inputs.use_fake_llm, live_weather=inputs.live_weather
    )
    trace = LiveTrace(trace_container)
    deps = PlannerDeps.default(raw_text=inputs.text, settings=settings, repo=_repository())
    try:
        run = run_planner(
            inputs.text,
            strict=inputs.strict,
            start_date=inputs.start_date,
            deps=deps,
            sinks=[trace],
        )
    except Exception as exc:  # surfaced as a readable error state, not a stack trace
        return StoredRun(outcome=describe_exception(exc), events=trace.events)
    return StoredRun(
        outcome=describe_outcome(run.status, run.message, run.final),
        events=run.events,
        final=run.final,
        review_history=list(run.state.get("review_history", [])),
        revision_notes=list(run.state.get("revision_notes", [])),
        run_id=run.run_id,
        log_path=run.log_path,
    )


# ── Result panels ─────────────────────────────────────────────────────────


def _outcome_banner(outcome: Outcome) -> None:
    show = {"success": st.success, "warning": st.warning, "error": st.error}[outcome.level]
    body = f"**{outcome.title}.** {outcome.message}"
    if outcome.details:
        body += "\n" + "\n".join(f"- {d}" for d in outcome.details)
    show(body)


def _summary_strip(final: FinalItinerary) -> None:
    gauge = budget_gauge(final)
    meta = final.metadata
    cols = st.columns(4)
    cols[0].metric("Estimated total", aed(gauge.total_aed))
    cols[1].metric(
        "Budget headroom",
        aed(gauge.headroom_aed),
        delta="within budget" if gauge.within_budget else "over budget",
        delta_color="normal" if gauge.within_budget else "inverse",
    )
    cols[2].metric("Revisions", meta.revisions)
    cols[3].metric("Review", "passed" if final.review.passed else "blockers left")


def _itinerary_panel(final: FinalItinerary) -> None:
    if final.narrative:
        st.info(final.narrative)
    hotel = final.hotel
    nightly = hotel.nightly_aed
    st.markdown(
        f"**Hotel:** {hotel.name} · {hotel.neighborhood} · {hotel.tier.value.replace('_', '-')} · "
        f"{aed(nightly.min_aed)}–{aed(nightly.max_aed)} per night "
        f"{provenance_badge(nightly.provenance.kind)}"
    )
    for card in build_day_cards(final, _repository()):
        with st.container(border=True):
            st.markdown(f"#### {card.title}")
            for slot in card.slots:
                if slot.leg_in is not None:
                    st.caption(
                        f"↓ {slot.leg_in.summary} {provenance_badge(slot.leg_in.provenance)}"
                    )
                kind = "" if slot.kind == "attraction" else f":violet-badge[{slot.kind}] "
                outdoor = " · outdoor" if slot.outdoor else ""
                cost = ""
                if slot.cost_aed is not None and slot.provenance is not None:
                    cost = f" · {aed(slot.cost_aed)} {provenance_badge(slot.provenance)}"
                st.markdown(f"**{slot.window}** {kind}{slot.name} — {slot.detail}{outdoor}{cost}")
            if card.return_leg is not None:
                leg = card.return_leg
                st.caption(f"↓ back to hotel: {leg.summary} {provenance_badge(leg.provenance)}")
            st.caption(f"Travel {card.travel_minutes} min · transport {aed(card.transport_cost)}")
    if final.assumptions:
        with st.expander("Assumptions"):
            st.markdown("\n".join(f"- {a}" for a in final.assumptions))


def _budget_panel(final: FinalItinerary, events: list[AgentEvent]) -> None:
    gauge = budget_gauge(final)
    total, limit = float(gauge.total_aed), float(gauge.budget_aed)
    st.markdown(f"**{aed(gauge.total_aed)}** of **{aed(gauge.budget_aed)}** ({gauge.ratio:.0%})")
    st.vega_lite_chart(
        {
            "data": {
                "values": [{"total": total, "budget": limit, "scale": max(total, limit) * 1.1}]
            },
            "height": 50,
            "layer": [
                {
                    "mark": {"type": "bar", "color": "#e6e6e6", "size": 30},
                    "encoding": {"x": {"field": "scale", "type": "quantitative", "title": "AED"}},
                },
                {
                    "mark": {
                        "type": "bar",
                        "color": "#2e7d32" if gauge.within_budget else "#c62828",
                        "size": 16,
                    },
                    "encoding": {"x": {"field": "total", "type": "quantitative"}},
                },
                {
                    "mark": {"type": "tick", "color": "black", "thickness": 3, "size": 36},
                    "encoding": {"x": {"field": "budget", "type": "quantitative"}},
                },
            ],
        },
        width="stretch",
    )

    st.markdown("##### By category")
    st.vega_lite_chart(
        {
            "data": {
                "values": [
                    {"category": r.category, "aed": float(r.amount_aed), "share": r.share}
                    for r in category_rows(final.budget)
                ]
            },
            "mark": {"type": "bar"},
            "encoding": {
                "x": {"field": "category", "type": "nominal", "sort": None, "title": None},
                "y": {"field": "aed", "type": "quantitative", "title": "AED"},
                "tooltip": [
                    {"field": "category"},
                    {"field": "aed", "format": ",.2f", "title": "AED"},
                    {"field": "share", "format": ".0%"},
                ],
            },
        },
        width="stretch",
    )

    st.markdown("##### How much of the total is verified")
    cols = st.columns(3)
    for col, share in zip(cols, provenance_shares(final.budget), strict=True):
        col.metric(share.label, f"{share.share:.0%}", help=aed(share.amount_aed))

    rows, iteration = alternative_rows(final, events)
    st.markdown("##### Cheaper alternatives")
    if rows:
        if iteration is not None:
            st.caption(
                f"Offered by the over-budget draft in iteration {iteration}; "
                "the budget agent applied the top ones until the plan fit."
            )
        else:
            st.caption("Optional savings on the current plan.")
        st.dataframe(
            [
                {"Rank": r.rank, "Change": r.description, "Saving (AED)": f"{r.saving_aed:,.2f}"}
                for r in rows
            ],
            hide_index=True,
            width="stretch",
        )
    else:
        st.caption("No cheaper alternatives were found.")

    with st.expander("Line items"):
        st.dataframe(
            [
                {
                    "Category": item.category.value,
                    "Item": item.label,
                    "AED": f"{item.amount_aed:,.2f}",
                    "Source": item.provenance.kind.value,
                }
                for item in final.budget.items
            ],
            hide_index=True,
            width="stretch",
        )


def _review_panel(stored: StoredRun) -> None:
    rounds = review_rounds(stored.review_history)
    if not rounds:
        st.caption("No review ran for this request.")
    for index, rnd in enumerate(rounds):
        with st.expander(rnd.title, expanded=not rnd.passed or index == len(rounds) - 1):
            if not rnd.groups:
                st.caption("No issues.")
            for group in rnd.groups:
                st.markdown(
                    f"**{group.rule_id}** {severity_badge(group.severity)} `{group.category}`"
                )
                lines = []
                for issue in group.issues:
                    fix = f" *Fix: {issue.suggested_fix}*" if issue.suggested_fix else ""
                    lines.append(f"- `{issue.target}` — {issue.message}{fix}")
                st.markdown("\n".join(lines))
    st.markdown("##### Revisions applied")
    if stored.revision_notes:
        st.markdown("\n".join(f"- {note}" for note in stored.revision_notes))
    else:
        st.caption("None: the first draft passed review.")


def _results(stored: StoredRun) -> None:
    _outcome_banner(stored.outcome)
    final = stored.final
    if final is None:
        return
    _summary_strip(final)
    itinerary, budget, review = st.tabs(["Itinerary", "Budget", "Review"])
    with itinerary:
        _itinerary_panel(final)
    with budget:
        _budget_panel(final, stored.events)
    with review:
        _review_panel(stored)
    if stored.log_path is not None:
        st.caption(f"Run `{stored.run_id}` · log: `{stored.log_path}`")


# ── Page ──────────────────────────────────────────────────────────────────


def main() -> None:
    st.set_page_config(page_title="Dubai AI Travel Planner", layout="wide")
    st.title("Dubai AI Travel Planner")
    st.caption(
        "Five agents (orchestrator, destination research, logistics, budget, and review) "
        "plan your trip with LangGraph. Watch them work in the trace."
    )

    inputs = _input_panel()
    trace_col, result_col = st.columns([2, 3], gap="large")
    with trace_col:
        st.subheader("Agent trace")
        trace_area = st.container()

    if inputs is not None:
        with result_col, st.spinner("Agents are planning your trip…"):
            st.session_state["last_run"] = _plan(inputs, trace_area)
    elif "last_run" in st.session_state:
        _replay_trace(trace_area, st.session_state["last_run"].events)
    else:
        trace_area.caption("Agent activity appears here when you plan a trip.")

    stored: StoredRun | None = st.session_state.get("last_run")
    with result_col:
        st.subheader("Plan")
        if stored is None:
            st.caption("Pick a sample prompt or describe your trip, then press Plan my trip.")
        else:
            _results(stored)

    st.divider()
    st.caption(ATTRIBUTION)


main()
