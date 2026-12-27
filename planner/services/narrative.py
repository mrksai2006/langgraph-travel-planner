"""Final trip narrative written from a structured itinerary (orchestrator finalize)."""

from __future__ import annotations

from langchain_core.language_models.chat_models import BaseChatModel
from pydantic import Field

from planner.config import Settings, get_settings
from planner.llm import get_chat_model, prompt_type_tag, structured_call
from planner.schemas.common import SchemaModel, format_aed
from planner.schemas.draft import DraftItinerary
from planner.schemas.itinerary import FinalItinerary

PROMPT_TYPE = "narrative"

_SYSTEM = f"""You write a short, warm trip summary for a Dubai itinerary.
{prompt_type_tag(PROMPT_TYPE)}

Hard rules:
- Use only the places, times, modes, and costs provided in the structured input.
- Do NOT invent prices, durations, attractions, restaurants, or hotels.
- Do NOT add places that are not listed.
- Mention the hotel area, day themes, and that the plan stays within (or near) budget when stated.
- Keep the summary to 2–4 short paragraphs. No markdown tables.
"""


class NarrativeResult(SchemaModel):
    summary: str = Field(min_length=1)


def _itinerary_brief(draft: DraftItinerary | FinalItinerary) -> str:
    lines: list[str] = [
        f"Days: {draft.request.num_days}",
        f"Travelers: {draft.request.travelers}",
        f"Interests: {', '.join(draft.request.interests) or 'general'}",
        f"Hotel: {draft.hotel.name} ({draft.hotel.neighborhood}, {draft.hotel.tier.value})",
        f"Budget limit AED: {format_aed(draft.request.budget_aed)}",
    ]
    budget = draft.budget
    if budget is not None:
        lines.append(f"Estimated total AED: {format_aed(budget.total)}")
        lines.append(f"Within budget: {budget.within_budget}")

    for day in draft.days:
        lines.append(f"Day {day.day} theme: {day.theme}")
        for activity in day.activities:
            meal = f" ({activity.meal_slot})" if activity.is_meal else ""
            lines.append(
                f"  - {activity.start.strftime('%H:%M')}–{activity.end.strftime('%H:%M')}: "
                f"{activity.activity_id}{meal}"
            )
        for leg in day.legs:
            lines.append(
                f"  - travel {leg.from_id}→{leg.to_id} via {leg.mode.value} "
                f"{leg.duration_minutes} min AED {format_aed(leg.cost_aed)}"
            )
    return "\n".join(lines)


def write_narrative(
    itinerary: DraftItinerary | FinalItinerary,
    *,
    model: BaseChatModel | None = None,
    settings: Settings | None = None,
) -> str:
    """Produce a prose summary that does not invent facts beyond the structured plan."""
    cfg = settings or get_settings()
    chat = model or get_chat_model("narrative", cfg)
    brief = _itinerary_brief(itinerary)
    result = structured_call(
        chat,
        NarrativeResult,
        f"Write the trip summary from this structured itinerary only:\n\n{brief}",
        system=_SYSTEM,
    )
    return result.summary.strip()
