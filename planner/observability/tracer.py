"""Per-node event emission and LLM usage tracking (architecture §9)."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from contextvars import ContextVar, Token
from datetime import UTC, datetime
from time import perf_counter
from types import TracebackType
from typing import Any

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.outputs import LLMResult
from langchain_core.tracers.context import register_configure_hook

from planner.observability.events import AgentEvent, AgentStep, TokenUsage

EventWriter = Callable[[Any], None]


class UsageTracker(BaseCallbackHandler):
    """Counts LLM calls and sums token usage reported by chat models."""

    def __init__(self) -> None:
        self.calls = 0
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.total_tokens = 0

    def on_llm_end(self, response: LLMResult, **kwargs: Any) -> None:
        del kwargs
        self.calls += 1
        for generations in response.generations:
            for generation in generations:
                message = getattr(generation, "message", None)
                usage = getattr(message, "usage_metadata", None)
                if not usage:
                    continue
                prompt = int(usage.get("input_tokens", 0) or 0)
                completion = int(usage.get("output_tokens", 0) or 0)
                self.prompt_tokens += prompt
                self.completion_tokens += completion
                self.total_tokens += int(usage.get("total_tokens", 0) or prompt + completion)

    def token_usage(self) -> TokenUsage | None:
        if not self.total_tokens:
            return None
        return TokenUsage(
            prompt_tokens=self.prompt_tokens,
            completion_tokens=self.completion_tokens,
            total_tokens=self.total_tokens,
        )


_usage_tracker: ContextVar[UsageTracker | None] = ContextVar("planner_usage_tracker", default=None)
# LangChain attaches the handler in this context var to every model call made beneath it.
register_configure_hook(_usage_tracker, inheritable=True)


def _graph_stream_writer() -> EventWriter | None:
    try:
        from langgraph.config import get_stream_writer

        return get_stream_writer()
    except (RuntimeError, KeyError):
        return None


def _jsonable(value: Any) -> Any:
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    if isinstance(value, Mapping):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_jsonable(v) for v in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


class NodeTracer:
    """Emits start/tool_call/output/revision/end events for one node execution.

    Use as a context manager so LLM calls inside the block are counted. Events go to
    the LangGraph custom stream (when running inside a graph) and are also collected
    so the node can return them through the append-only ``events`` reducer.
    """

    def __init__(
        self,
        *,
        run_id: str,
        agent: str,
        iteration: int,
        writer: EventWriter | None = None,
    ) -> None:
        self.run_id = run_id
        self.agent = agent
        self.iteration = iteration
        self.events: list[AgentEvent] = []
        self.usage = UsageTracker()
        self._writer = writer
        self._started = perf_counter()
        self._token: Token[UsageTracker | None] | None = None
        self._ended = False

    def __enter__(self) -> NodeTracer:
        if self._writer is None:
            self._writer = _graph_stream_writer()
        self._token = _usage_tracker.set(self.usage)
        self._started = perf_counter()
        self.emit(AgentStep.START, f"{self.agent} started")
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        del tb
        if exc is not None and not self._ended:
            self.end(f"{self.agent} failed: {exc_type.__name__ if exc_type else 'error'}: {exc}")
        if self._token is not None:
            _usage_tracker.reset(self._token)
            self._token = None

    @property
    def elapsed_ms(self) -> int:
        return max(0, int((perf_counter() - self._started) * 1000))

    def emit(
        self,
        step: AgentStep,
        summary: str,
        payload: Mapping[str, Any] | None = None,
        *,
        tokens: TokenUsage | None = None,
        latency_ms: int | None = None,
    ) -> AgentEvent:
        event = AgentEvent(
            run_id=self.run_id,
            agent=self.agent,
            step=step,
            iteration=self.iteration,
            timestamp=datetime.now(UTC),
            summary=summary,
            payload=_jsonable(payload) if payload is not None else None,
            tokens=tokens,
            latency_ms=latency_ms,
        )
        self.events.append(event)
        if self._writer is not None:
            self._writer(event)
        return event

    def tool_call(
        self, tool: str, summary: str, payload: Mapping[str, Any] | None = None, *, count: int = 1
    ) -> AgentEvent:
        return self.emit(
            AgentStep.TOOL_CALL, summary, {"tool": tool, "count": count, **(payload or {})}
        )

    def output(self, summary: str, payload: Mapping[str, Any] | None = None) -> AgentEvent:
        return self.emit(AgentStep.OUTPUT, summary, payload)

    def revision(self, summary: str, payload: Mapping[str, Any] | None = None) -> AgentEvent:
        return self.emit(AgentStep.REVISION, summary, payload)

    def end(self, summary: str | None = None) -> AgentEvent:
        self._ended = True
        return self.emit(
            AgentStep.END,
            summary or f"{self.agent} finished",
            {"llm_calls": self.usage.calls},
            tokens=self.usage.token_usage(),
            latency_ms=self.elapsed_ms,
        )

    def done(self, update: dict[str, Any], summary: str | None = None) -> dict[str, Any]:
        """Emit ``end`` and attach this node's events to its partial state update."""
        self.end(summary)
        return {**update, "events": list(self.events)}
