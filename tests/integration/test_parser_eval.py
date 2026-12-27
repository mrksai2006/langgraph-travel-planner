"""On-demand parser evaluation against a real model (Phase 5 exit criterion).

Run with::

    pytest -m network tests/integration/test_parser_eval.py

Requires ``GROQ_API_KEY`` (or ``LLM_API_KEY``) and network access. Excluded from CI.
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import pytest

from planner.config import Settings, get_settings
from planner.schemas.request import TripRequest
from planner.services.parser import parse_request

EVAL_PATH = Path(__file__).resolve().parents[1] / "fixtures" / "parser_eval.json"
FIELD_ACCURACY_THRESHOLD = 0.90


def _load_cases() -> list[dict[str, object]]:
    raw = json.loads(EVAL_PATH.read_text(encoding="utf-8"))
    assert isinstance(raw, list)
    return raw


def _score_case(
    case: dict[str, object],
    result_status: str,
    request: TripRequest | None,
) -> tuple[int, int]:
    expected = case["expected"]
    assert isinstance(expected, dict)
    checked = 0
    matched = 0

    if expected.get("out_of_scope"):
        checked += 1
        if result_status == "out_of_scope":
            matched += 1
        return matched, checked

    if request is None:
        keys = [k for k in expected if k != "out_of_scope"]
        return 0, max(1, len(keys))

    def check(cond: bool) -> None:
        nonlocal checked, matched
        checked += 1
        if cond:
            matched += 1

    if "num_days" in expected:
        check(request.num_days == expected["num_days"])
    if "budget_aed" in expected:
        check(request.budget_aed == Decimal(str(expected["budget_aed"])))
    if expected.get("budget_aed_positive"):
        check(request.budget_aed > 0)
    if "travelers" in expected:
        check(request.travelers == expected["travelers"])
    if "destination" in expected:
        check(request.destination == expected["destination"])
    if "excludes_flights" in expected:
        check(request.excludes_flights is expected["excludes_flights"])
    if "hotel_preference" in expected:
        check(request.hotel_preference.value == expected["hotel_preference"])
    if "crowd_tolerance" in expected:
        check(request.crowd_tolerance.value == expected["crowd_tolerance"])
    if "interests_any_of" in expected:
        interests = {i.lower() for i in request.interests}
        for group in expected["interests_any_of"]:
            assert isinstance(group, list)
            check(any(token.lower() in interests for token in group))
    if "must_include_contains" in expected:
        joined = " ".join(request.must_include).lower()
        for token in expected["must_include_contains"]:
            check(str(token).lower() in joined)
    if "must_avoid_contains" in expected:
        joined = " ".join(request.must_avoid).lower()
        for token in expected["must_avoid_contains"]:
            check(str(token).lower() in joined)
    return matched, checked


@pytest.mark.network
def test_parser_evaluation_field_accuracy() -> None:
    get_settings.cache_clear()
    settings = Settings()
    if settings.provider_for_role("parser") == "fake":
        pytest.skip("Set LLM_PROVIDER=groq (and GROQ_API_KEY) to run parser evaluation")
    if settings.groq_api_key is None and settings.llm_api_key is None:
        pytest.skip("GROQ_API_KEY or LLM_API_KEY required for parser evaluation")

    matched_total = 0
    checked_total = 0
    failures: list[str] = []
    for case in _load_cases():
        raw = str(case["raw_text"])
        outcome = parse_request(raw, settings=settings)
        matched, checked = _score_case(case, outcome.status, outcome.request)
        matched_total += matched
        checked_total += checked
        if checked and matched / checked < 1.0:
            failures.append(f"{case['id']}: {matched}/{checked}")

    assert checked_total > 0
    accuracy = matched_total / checked_total
    assert accuracy >= FIELD_ACCURACY_THRESHOLD, (
        f"parser field accuracy {accuracy:.1%} below {FIELD_ACCURACY_THRESHOLD:.0%}; "
        f"weak cases: {failures[:8]}"
    )
