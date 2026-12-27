"""Run the planner graph, fan streamed events out to sinks, and return the final state."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Literal

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver

from planner.config import Settings, get_settings
from planner.graph.graph import PlannerGraph, build_graph, make_checkpointer, recursion_limit
from planner.graph.nodes import PlannerDeps
from planner.graph.state import PlannerState, initial_state
from planner.observability.events import AgentEvent
from planner.observability.sinks import EventSink, JsonlSink, run_log_path
from planner.observability.tracing import configure_tracing
from planner.schemas.itinerary import FinalItinerary

RunStatus = Literal["planned", "out_of_scope", "error"]


def new_run_id() -> str:
    return f"{datetime.now(UTC):%Y%m%dT%H%M%SZ}-{uuid.uuid4().hex[:8]}"


@dataclass
class PlannerRun:
    run_id: str
    state: PlannerState
    graph: PlannerGraph
    config: RunnableConfig
    log_path: Path | None = None
    events: list[AgentEvent] = field(default_factory=list)

    @property
    def final(self) -> FinalItinerary | None:
        return self.state.get("final")

    @property
    def status(self) -> RunStatus:
        if self.final is not None:
            return "planned"
        if self.state.get("refusal"):
            return "out_of_scope"
        return "error"

    @property
    def message(self) -> str | None:
        return self.state.get("refusal") or self.state.get("error")


def run_planner(
    raw_text: str,
    *,
    strict: bool = False,
    start_date: date | None = None,
    settings: Settings | None = None,
    deps: PlannerDeps | None = None,
    sinks: Sequence[EventSink] = (),
    run_id: str | None = None,
    write_log: bool = True,
    checkpointer: BaseCheckpointSaver[Any] | None = None,
) -> PlannerRun:
    """Plan a trip end to end. Events stream to ``sinks`` (and the JSONL run log) live."""
    cfg = settings or (deps.settings if deps is not None else get_settings())
    configure_tracing(cfg)
    run_id = run_id or new_run_id()
    deps = deps or PlannerDeps.default(raw_text=raw_text, settings=cfg)
    saver = checkpointer if checkpointer is not None else make_checkpointer(cfg)
    graph = build_graph(deps, checkpointer=saver)

    log_path = run_log_path(Path(cfg.runs_dir), run_id) if write_log else None
    all_sinks: list[EventSink] = [*sinks]
    if log_path is not None:
        all_sinks.append(JsonlSink(log_path))

    config: RunnableConfig = {
        "configurable": {"thread_id": run_id},
        "recursion_limit": recursion_limit(cfg),
        "run_name": "dubai_planner",
        "tags": ["dubai-planner"],
        "metadata": {"run_id": run_id, "strict": strict},
    }
    streamed: list[AgentEvent] = []
    final_state: PlannerState = initial_state(
        raw_text, run_id=run_id, strict=strict, start_date=start_date
    )
    try:
        for mode, chunk in graph.stream(final_state, config, stream_mode=["custom", "values"]):
            if mode == "custom" and isinstance(chunk, AgentEvent):
                streamed.append(chunk)
                for sink in all_sinks:
                    sink.emit(chunk)
            elif mode == "values" and isinstance(chunk, dict):
                final_state = PlannerState(**chunk)  # type: ignore[typeddict-item]
    finally:
        for sink in all_sinks:
            sink.close()

    return PlannerRun(
        run_id=run_id,
        state=final_state,
        graph=graph,
        config=config,
        log_path=log_path,
        events=streamed,
    )
