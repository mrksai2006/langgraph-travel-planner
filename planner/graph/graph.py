"""StateGraph construction (architecture §6)."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from planner.config import Settings
from planner.graph.nodes import (
    BUDGET,
    BUDGET_ADJUST,
    DESTINATION_RESEARCH,
    FINALIZE,
    LOGISTICS_PLAN,
    LOGISTICS_PREPARE,
    ORCHESTRATOR,
    PARSE_REQUEST,
    REVIEW,
    REVISION_ROUTER,
    PlannerDeps,
    PlannerNodes,
)
from planner.graph.state import PlannerState
from planner.observability.events import AgentEvent
from planner.schemas.budget import BudgetBreakdown
from planner.schemas.common import HotelTier
from planner.schemas.itinerary import FinalItinerary
from planner.schemas.logistics import DayPlan, TravelMatrix
from planner.schemas.places import CandidateSet, Hotel
from planner.schemas.request import TripRequest
from planner.schemas.review import ReviewReport

PlannerGraph = CompiledStateGraph[PlannerState, None, PlannerState, PlannerState]


def build_graph(
    deps: PlannerDeps,
    *,
    checkpointer: BaseCheckpointSaver[Any] | None = None,
) -> PlannerGraph:
    nodes = PlannerNodes(deps)
    graph = StateGraph(PlannerState)

    graph.add_node(PARSE_REQUEST, nodes.parse_request)
    graph.add_node(ORCHESTRATOR, nodes.orchestrator)
    graph.add_node(DESTINATION_RESEARCH, nodes.destination_research)
    graph.add_node(LOGISTICS_PREPARE, nodes.logistics_prepare)
    graph.add_node(LOGISTICS_PLAN, nodes.logistics_plan)
    graph.add_node(BUDGET, nodes.budget)
    graph.add_node(BUDGET_ADJUST, nodes.budget_adjust)
    graph.add_node(REVIEW, nodes.review)
    graph.add_node(REVISION_ROUTER, nodes.revision_router)
    graph.add_node(FINALIZE, nodes.finalize)

    graph.add_edge(START, PARSE_REQUEST)
    graph.add_edge(PARSE_REQUEST, ORCHESTRATOR)
    graph.add_conditional_edges(
        ORCHESTRATOR,
        nodes.route_after_orchestrator,
        [DESTINATION_RESEARCH, LOGISTICS_PREPARE, FINALIZE],
    )
    graph.add_edge([DESTINATION_RESEARCH, LOGISTICS_PREPARE], LOGISTICS_PLAN)
    graph.add_edge(LOGISTICS_PLAN, BUDGET)
    graph.add_edge(BUDGET, REVIEW)
    graph.add_conditional_edges(REVIEW, nodes.route_after_review, [REVISION_ROUTER, FINALIZE])
    graph.add_conditional_edges(
        REVISION_ROUTER,
        nodes.route_after_revision,
        [BUDGET_ADJUST, LOGISTICS_PLAN, DESTINATION_RESEARCH, LOGISTICS_PREPARE, FINALIZE],
    )
    graph.add_edge(BUDGET_ADJUST, LOGISTICS_PLAN)
    graph.add_edge(FINALIZE, END)

    return graph.compile(checkpointer=checkpointer, name="dubai_planner")


def recursion_limit(settings: Settings) -> int:
    """Supersteps for the first pass plus five per revision, with headroom."""
    return 12 + 6 * (settings.max_revisions + 1)


def _serializer() -> JsonPlusSerializer:
    # Only types stored directly in PlannerState are encoded as typed msgpack objects.
    state_types: list[type] = [
        AgentEvent,
        BudgetBreakdown,
        CandidateSet,
        DayPlan,
        FinalItinerary,
        Hotel,
        HotelTier,
        ReviewReport,
        TravelMatrix,
        TripRequest,
    ]
    return JsonPlusSerializer(allowed_msgpack_modules=state_types)


def make_checkpointer(settings: Settings) -> BaseCheckpointSaver[Any] | None:
    """Optional checkpointer for step-through replay (``CHECKPOINTER`` setting)."""
    kind = settings.checkpointer
    if kind == "none":
        return None
    if kind == "memory":
        return InMemorySaver(serde=_serializer())
    try:
        from langgraph.checkpoint.sqlite import SqliteSaver  # type: ignore[import-not-found]
    except ImportError as exc:
        raise RuntimeError(
            "CHECKPOINTER=sqlite needs the langgraph-checkpoint-sqlite package"
        ) from exc
    path = Path(settings.checkpoint_db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), check_same_thread=False)
    saver: BaseCheckpointSaver[Any] = SqliteSaver(conn, serde=_serializer())
    return saver
