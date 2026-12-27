"""Canned structured outputs for the fake LLM used in tests and CI."""

from __future__ import annotations

from planner.llm import FakeChatModel
from planner.schemas.common import IssueCategory
from planner.services.narrative import NarrativeResult
from planner.services.parser import (
    DEMO_LLM_PARSE,
    DEMO_RAW_REQUEST,
    EXAMPLE_LLM_PARSE,
    EXAMPLE_RAW_REQUEST,
    MISSING_BUDGET_LLM_PARSE,
    OUT_OF_SCOPE_LLM_PARSE,
    OUT_OF_SCOPE_RAW_REQUEST,
    LLMTripParse,
)
from planner.services.research import JustificationBatch, PlaceJustification
from planner.services.review import CritiqueIssue, CritiqueResult

# Known sample prompts → the parse the fake parser returns for them.
SAMPLE_PARSES: dict[str, LLMTripParse] = {
    EXAMPLE_RAW_REQUEST: EXAMPLE_LLM_PARSE,
    DEMO_RAW_REQUEST: DEMO_LLM_PARSE,
    OUT_OF_SCOPE_RAW_REQUEST: OUT_OF_SCOPE_LLM_PARSE,
}


def _normalize_prompt(text: str) -> str:
    return " ".join(text.split()).lower()


def default_fake_chat_model() -> FakeChatModel:
    """Fake model covering parser, research, review, narrative, logistics, and budget prompts."""
    return FakeChatModel(
        responses={
            "parser": EXAMPLE_LLM_PARSE.model_dump(mode="json"),
            "research_justify": JustificationBatch(
                justifications=[
                    PlaceJustification(
                        place_id="attr_al_fahidi",
                        reason=(
                            "Historic district that matches culture interests with calmer lanes."
                        ),
                    ),
                    PlaceJustification(
                        place_id="invented_place",
                        reason="Should be discarded because it is not in the dataset.",
                    ),
                ]
            ).model_dump(mode="json"),
            "review_critique": CritiqueResult(
                issues=[
                    CritiqueIssue(
                        severity="info",
                        category=IssueCategory.PREFERENCE,
                        target="itinerary",
                        message="Good mix of culture, food, and beach time across the days.",
                    )
                ]
            ).model_dump(mode="json"),
            "narrative": NarrativeResult(
                summary=(
                    "Your Dubai plan balances heritage neighborhoods, local meals, and beach time "
                    "while staying near metro-friendly areas. Days are clustered geographically, "
                    "and the budget estimate uses verified fares plus curated price ranges."
                )
            ).model_dump(mode="json"),
            "logistics_explain": {
                "summary": (
                    "This hotel sits near your top culture and waterfront picks, "
                    "keeping day-to-day transit short."
                )
            },
            "budget_phrase": {
                "phrases": [
                    "Switch to a cheaper hotel tier to save money.",
                    "Swap a paid attraction for a free alternative.",
                ]
            },
        }
    )


def fake_chat_model_for_request(raw_text: str) -> FakeChatModel:
    """Full fake model whose parser output matches a known sample prompt.

    Unknown prompts fall back to the example parse so offline runs still complete.
    """
    wanted = _normalize_prompt(raw_text)
    parse = next(
        (p for text, p in SAMPLE_PARSES.items() if _normalize_prompt(text) == wanted),
        EXAMPLE_LLM_PARSE,
    )
    return default_fake_chat_model().bind_responses({"parser": parse})


def fake_parser_model_for(scenario: str) -> FakeChatModel:
    """Parser-focused fake model for the three Phase 5 exit-criteria scenarios."""
    payloads = {
        "example": EXAMPLE_LLM_PARSE,
        "demo": DEMO_LLM_PARSE,
        "missing_budget": MISSING_BUDGET_LLM_PARSE,
        "out_of_scope": OUT_OF_SCOPE_LLM_PARSE,
    }
    if scenario not in payloads:
        raise KeyError(f"unknown parser scenario {scenario!r}")
    return FakeChatModel(responses={"parser": payloads[scenario].model_dump(mode="json")})


def critique_with_blocker_attempt() -> FakeChatModel:
    """Fake review model that tries to emit a blocker (must be coerced/dropped)."""
    return FakeChatModel(
        responses={
            "review_critique": {
                "issues": [
                    {
                        "severity": "blocker",
                        "category": "preference",
                        "target": "crowd",
                        "message": "Too crowded overall",
                        "suggested_fix": "Swap high-crowd stops",
                    }
                ]
            }
        }
    )
