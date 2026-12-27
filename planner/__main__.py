"""Command-line entry point: ``python -m planner "Plan a 4-day trip..."``.

Streams agent events to stderr and prints the final itinerary as JSON on stdout.
Exit codes: 0 planned, 2 out of scope, 1 error.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence

from planner.config import get_settings
from planner.graph.runner import run_planner
from planner.observability.sinks import ConsoleSink, EventSink
from planner.services.parser import DEMO_RAW_REQUEST, EXAMPLE_RAW_REQUEST


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m planner",
        description="Plan a Dubai trip with the multi-agent LangGraph planner.",
    )
    parser.add_argument("request", nargs="?", help="trip request text (or pipe it on stdin)")
    sample = parser.add_mutually_exclusive_group()
    sample.add_argument("--example", action="store_true", help="use the problem-statement example")
    sample.add_argument("--demo", action="store_true", help="use the over-budget demo scenario")
    parser.add_argument("--strict", action="store_true", help="strict review (10-hour day cap)")
    parser.add_argument("--fake", action="store_true", help="use the offline fake LLM")
    parser.add_argument("--run-id", help="run id (default: timestamp + random suffix)")
    parser.add_argument("--no-log", action="store_true", help="do not write runs/<run_id>.jsonl")
    parser.add_argument("--quiet", action="store_true", help="do not stream events to stderr")
    parser.add_argument("--verbose", action="store_true", help="also show start/end events")
    return parser


def _request_text(args: argparse.Namespace) -> str | None:
    if args.demo:
        return DEMO_RAW_REQUEST
    if args.example:
        return EXAMPLE_RAW_REQUEST
    if args.request:
        return str(args.request)
    if not sys.stdin.isatty():
        return sys.stdin.read().strip() or None
    return None


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    text = _request_text(args)
    if not text:
        _parser().print_usage(sys.stderr)
        sys.stderr.write("error: provide a trip request, --example, or --demo\n")
        return 1

    settings = get_settings()
    if args.fake:
        settings = settings.model_copy(update={"llm_provider": "fake"})

    sinks: list[EventSink] = [] if args.quiet else [ConsoleSink(verbose=args.verbose)]
    run = run_planner(
        text,
        strict=args.strict,
        settings=settings,
        sinks=sinks,
        run_id=args.run_id,
        write_log=not args.no_log,
    )

    if run.final is not None:
        sys.stdout.write(run.final.model_dump_json(indent=2) + "\n")
    else:
        sys.stdout.write(
            json.dumps({"run_id": run.run_id, "status": run.status, "message": run.message}) + "\n"
        )
    if run.log_path is not None:
        sys.stderr.write(f"run log: {run.log_path}\n")
    return {"planned": 0, "out_of_scope": 2}.get(run.status, 1)


if __name__ == "__main__":
    raise SystemExit(main())
