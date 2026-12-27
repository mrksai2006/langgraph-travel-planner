"""Event sinks: an in-memory queue for the UI, a JSONL run log, and a console printer."""

from __future__ import annotations

import queue
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Protocol, TextIO

from planner.observability.events import AgentEvent, AgentStep


class EventSink(Protocol):
    def emit(self, event: AgentEvent) -> None: ...

    def close(self) -> None: ...


class MemorySink:
    """Collects events in a list (handy for tests and summaries)."""

    def __init__(self) -> None:
        self.events: list[AgentEvent] = []

    def emit(self, event: AgentEvent) -> None:
        self.events.append(event)

    def close(self) -> None:
        return None


class QueueSink:
    """Thread-safe queue the UI drains while the graph runs in a worker thread.

    ``close`` pushes a ``None`` sentinel so consumers know the run has ended.
    """

    def __init__(self, maxsize: int = 0) -> None:
        self.queue: queue.Queue[AgentEvent | None] = queue.Queue(maxsize=maxsize)

    def emit(self, event: AgentEvent) -> None:
        self.queue.put(event)

    def close(self) -> None:
        self.queue.put(None)

    def drain(self, timeout: float | None = None) -> Iterator[AgentEvent]:
        """Yield events until the sentinel arrives (or ``timeout`` passes between events)."""
        while True:
            try:
                item = self.queue.get(timeout=timeout)
            except queue.Empty:
                return
            if item is None:
                return
            yield item


class JsonlSink:
    """Appends one JSON object per event to ``runs/<run_id>.jsonl``."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._handle: TextIO | None = None

    def emit(self, event: AgentEvent) -> None:
        if self._handle is None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._handle = self.path.open("a", encoding="utf-8")
        self._handle.write(event.model_dump_json() + "\n")
        self._handle.flush()

    def close(self) -> None:
        if self._handle is not None:
            self._handle.close()
            self._handle = None


class ConsoleSink:
    """One readable line per event, for the command-line entry point."""

    _MARKERS = {
        AgentStep.START: "▶",
        AgentStep.TOOL_CALL: "⚙",
        AgentStep.OUTPUT: "✓",
        AgentStep.REVISION: "↻",
        AgentStep.END: "■",
    }

    def __init__(self, stream: TextIO | None = None, *, verbose: bool = False) -> None:
        self.stream = stream or sys.stderr
        self.verbose = verbose

    def emit(self, event: AgentEvent) -> None:
        if not self.verbose and event.step in {AgentStep.START, AgentStep.END}:
            return
        marker = self._MARKERS.get(event.step, "·")
        extra = f" ({event.latency_ms} ms)" if event.latency_ms is not None else ""
        clock = event.timestamp.strftime("%H:%M:%S")
        self.stream.write(
            f"{clock} [iter {event.iteration}] {marker} {event.agent:<20} {event.summary}{extra}\n"
        )
        self.stream.flush()

    def close(self) -> None:
        return None


def run_log_path(runs_dir: Path, run_id: str) -> Path:
    return runs_dir / f"{run_id}.jsonl"


def read_run_log(path: Path) -> list[AgentEvent]:
    return [
        AgentEvent.model_validate_json(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
