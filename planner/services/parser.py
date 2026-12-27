"""Natural-language trip request → ``TripRequest`` (orchestrator parse step)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Literal

from langchain_core.language_models.chat_models import BaseChatModel
from pydantic import Field, field_validator

from planner.config import DEFAULT_BUDGET_AED_PER_DAY, Settings, get_settings
from planner.llm import get_chat_model, prompt_type_tag, structured_call
from planner.schemas.common import CrowdTolerance, HotelTier, SchemaModel
from planner.schemas.request import TripRequest

PROMPT_TYPE = "parser"

_SYSTEM = f"""You parse Dubai travel requests into structured constraints.
{prompt_type_tag(PROMPT_TYPE)}

Rules:
- Destination must be Dubai (or a clear Dubai synonym). Anything else is out of scope.
- Trips longer than 7 days or shorter than 1 day are out of scope.
- Extract interests as short tokens such as culture, local food, beaches, shopping, family.
- hotel_preference: budget / mid_range / upscale (affordable/cheap → budget; luxury → upscale).
- crowd_tolerance: low / medium / high (avoid crowds → low).
- budget_aed is the total trip budget in AED excluding flights when mentioned.
- If a field is not stated, leave it null or empty; the application fills defaults.
- Set out_of_scope=true with a clear reason when the request cannot be planned.
- Do not invent prices for attractions or hotels; only capture the traveler's stated budget.
"""


class LLMTripParse(SchemaModel):
    """Intermediate LLM output before defaults and TripRequest validation."""

    destination: str | None = None
    num_days: int | None = None
    budget_aed: Decimal | None = None
    travelers: int | None = Field(default=None, ge=1)
    interests: list[str] = Field(default_factory=list)
    hotel_preference: HotelTier | None = None
    crowd_tolerance: CrowdTolerance | None = None
    must_include: list[str] = Field(default_factory=list)
    must_avoid: list[str] = Field(default_factory=list)
    excludes_flights: bool | None = None
    start_date: date | None = None
    out_of_scope: bool = False
    out_of_scope_reason: str | None = None

    @field_validator("interests", "must_include", "must_avoid", mode="before")
    @classmethod
    def empty_list_ok(cls, value: object) -> object:
        return [] if value is None else value


class ParseResult(SchemaModel):
    """Outcome of parsing. Exactly one of ``request`` or out-of-scope refusal is set."""

    status: Literal["ok", "out_of_scope"]
    request: TripRequest | None = None
    message: str | None = None
    assumptions: list[str] = Field(default_factory=list)


def _normalize_destination(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = " ".join(value.strip().lower().replace("-", " ").split())
    aliases = {
        "dubai": "Dubai",
        "dxb": "Dubai",
        "dubai uae": "Dubai",
        "dubai united arab emirates": "Dubai",
    }
    return aliases.get(cleaned, value.strip())


def _is_dubai(destination: str | None) -> bool:
    return _normalize_destination(destination) == "Dubai"


def apply_defaults(parsed: LLMTripParse, raw_text: str, settings: Settings) -> ParseResult:
    """Validate scope, fill defaults, and build a ``TripRequest`` or refusal."""
    assumptions: list[str] = []

    if parsed.out_of_scope:
        reason = parsed.out_of_scope_reason or "Request is outside the planner's scope"
        return ParseResult(status="out_of_scope", message=reason, assumptions=assumptions)

    destination = _normalize_destination(parsed.destination) or "Dubai"
    if parsed.destination is None:
        assumptions.append("Assumed destination is Dubai")
    if not _is_dubai(destination):
        return ParseResult(
            status="out_of_scope",
            message=(
                f"This planner only covers Dubai; "
                f"{parsed.destination!r} is out of scope. Try a 1–7 day Dubai trip."
            ),
            assumptions=assumptions,
        )

    num_days = parsed.num_days
    if num_days is None:
        num_days = 3
        assumptions.append("Assumed 3 days because trip length was not stated")
    if not 1 <= num_days <= 7:
        return ParseResult(
            status="out_of_scope",
            message=(
                f"Trips must be 1–7 days; {num_days} days is out of scope. "
                "Shorten the stay or split into multiple Dubai trips."
            ),
            assumptions=assumptions,
        )

    travelers = parsed.travelers
    if travelers is None:
        travelers = 1
        assumptions.append("Assumed 1 traveler")

    hotel = parsed.hotel_preference
    if hotel is None:
        hotel = HotelTier.MID_RANGE
        assumptions.append("Assumed mid-range hotel preference")

    crowd = parsed.crowd_tolerance
    if crowd is None:
        crowd = CrowdTolerance.MEDIUM
        assumptions.append("Assumed medium crowd tolerance")

    budget = parsed.budget_aed
    if budget is None:
        budget = DEFAULT_BUDGET_AED_PER_DAY * Decimal(num_days) * Decimal(travelers)
        assumptions.append(
            f"Assumed total budget AED {budget} ({DEFAULT_BUDGET_AED_PER_DAY} per traveler per day)"
        )
    elif budget <= 0:
        return ParseResult(
            status="out_of_scope",
            message="Budget must be a positive AED amount",
            assumptions=assumptions,
        )

    excludes = True if parsed.excludes_flights is None else parsed.excludes_flights
    if parsed.excludes_flights is None:
        assumptions.append("Assumed budget excludes flights")

    buffer_pct = settings.budget_buffer_pct
    assumptions.append(f"Budget buffer set to {buffer_pct} of category subtotal")

    interests = [i.strip() for i in parsed.interests if i and i.strip()]
    if not interests:
        assumptions.append("No interests stated; research will use a balanced Dubai mix")

    request = TripRequest(
        num_days=num_days,
        start_date=parsed.start_date,
        budget_aed=budget,
        excludes_flights=excludes,
        travelers=travelers,
        interests=interests,
        hotel_preference=hotel,
        crowd_tolerance=crowd,
        must_include=[i.strip() for i in parsed.must_include if i and i.strip()],
        must_avoid=[i.strip() for i in parsed.must_avoid if i and i.strip()],
        destination="Dubai",
        raw_text=raw_text.strip(),
        assumptions=assumptions,
    )
    return ParseResult(status="ok", request=request, assumptions=assumptions)


def parse_request(
    raw_text: str,
    *,
    model: BaseChatModel | None = None,
    settings: Settings | None = None,
) -> ParseResult:
    """Parse free-text into a ``TripRequest`` via structured LLM output."""
    text = raw_text.strip()
    if not text:
        return ParseResult(status="out_of_scope", message="Trip request text is empty")

    cfg = settings or get_settings()
    chat = model or get_chat_model("parser", cfg)
    parsed = structured_call(
        chat,
        LLMTripParse,
        f"Parse this trip request:\n\n{text}",
        system=_SYSTEM,
    )
    return apply_defaults(parsed, text, cfg)


# Canonical example from problemStatement §3 — used by tests and the fake LLM.
EXAMPLE_RAW_REQUEST = (
    "Plan a 4-day trip to Dubai with a budget of AED 5,000, excluding flights. "
    "I enjoy cultural attractions, local food, and beaches. "
    "I prefer affordable hotels and want to avoid crowded places."
)

EXAMPLE_LLM_PARSE = LLMTripParse(
    destination="Dubai",
    num_days=4,
    budget_aed=Decimal("5000"),
    travelers=1,
    interests=["culture", "local food", "beaches"],
    hotel_preference=HotelTier.BUDGET,
    crowd_tolerance=CrowdTolerance.LOW,
    must_include=[],
    must_avoid=[],
    excludes_flights=True,
    out_of_scope=False,
)

# Demo scenario (architecture §7): mid-range hotel on a tight budget so BUD-001 fires.
DEMO_RAW_REQUEST = (
    "Plan a 4-day trip to Dubai with a budget of AED 1,800, excluding flights. "
    "I enjoy cultural attractions, local food, and beaches. "
    "I'd like a mid-range hotel and want to avoid crowded places."
)

DEMO_LLM_PARSE = LLMTripParse(
    destination="Dubai",
    num_days=4,
    budget_aed=Decimal("1800"),
    travelers=1,
    interests=["culture", "local food", "beaches"],
    hotel_preference=HotelTier.MID_RANGE,
    crowd_tolerance=CrowdTolerance.LOW,
    must_include=[],
    must_avoid=[],
    excludes_flights=True,
    out_of_scope=False,
)

MISSING_BUDGET_LLM_PARSE = LLMTripParse(
    destination="Dubai",
    num_days=3,
    budget_aed=None,
    travelers=None,
    interests=["culture"],
    hotel_preference=None,
    crowd_tolerance=None,
    excludes_flights=True,
    out_of_scope=False,
)

OUT_OF_SCOPE_RAW_REQUEST = (
    "Plan a 5-day trip to Paris with a budget of AED 4,000. I love museums and cafés."
)

OUT_OF_SCOPE_LLM_PARSE = LLMTripParse(
    destination="Paris",
    num_days=5,
    budget_aed=Decimal("4000"),
    out_of_scope=True,
    out_of_scope_reason="Destination is Paris; only Dubai is supported",
)
