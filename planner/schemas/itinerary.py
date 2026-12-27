"""The final itinerary contract and the metrics recorded for a run."""

from typing import Self

from pydantic import Field, model_validator

from planner.schemas.budget import BudgetBreakdown
from planner.schemas.common import AwareDatetime, ExactDecimal, FlexibleStrEnum, SchemaModel
from planner.schemas.logistics import DayPlan
from planner.schemas.places import Hotel
from planner.schemas.request import TripRequest
from planner.schemas.review import ReviewReport


class WeatherSource(FlexibleStrEnum):
    OPEN_METEO = "open-meteo"
    CLIMATE_NORMALS = "climate-normals"
    NONE = "none"


class AgentLatency(SchemaModel):
    agent: str = Field(min_length=1)
    latency_ms: int = Field(ge=0)


class RunMetadata(SchemaModel):
    """End-of-run metrics from architecture §15."""

    run_id: str = Field(min_length=1)
    started_at: AwareDatetime
    finished_at: AwareDatetime | None = None
    latency_ms: int | None = Field(default=None, ge=0)
    agent_latency_ms: list[AgentLatency] = Field(default_factory=list)
    llm_calls: int = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)
    tool_calls: int = Field(default=0, ge=0)
    weather_source: WeatherSource = WeatherSource.NONE
    revisions: int = Field(default=0, ge=0)
    issues_resolved: list[str] = Field(default_factory=list)
    rule_pass_rate: float | None = Field(default=None, ge=0, le=1, allow_inf_nan=False)
    budget_headroom_aed: ExactDecimal | None = None

    @model_validator(mode="after")
    def finished_not_before_start(self) -> Self:
        if self.finished_at is not None and self.finished_at < self.started_at:
            raise ValueError("finished_at must not be earlier than started_at")
        return self


class FinalItinerary(SchemaModel):
    """The plan handed to the UI. This is the success contract for a produced itinerary."""

    request: TripRequest
    hotel: Hotel
    days: list[DayPlan]
    budget: BudgetBreakdown
    review: ReviewReport
    assumptions: list[str] = Field(default_factory=list)
    narrative: str = ""
    metadata: RunMetadata
