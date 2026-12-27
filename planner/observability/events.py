"""Event models emitted by graph nodes (architecture §9)."""

from typing import Any

from pydantic import Field

from planner.schemas.common import AwareDatetime, FlexibleStrEnum, SchemaModel


class AgentStep(FlexibleStrEnum):
    START = "start"
    TOOL_CALL = "tool_call"
    OUTPUT = "output"
    REVISION = "revision"
    END = "end"


class TokenUsage(SchemaModel):
    prompt_tokens: int = Field(default=0, ge=0)
    completion_tokens: int = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)


class AgentEvent(SchemaModel):
    run_id: str = Field(min_length=1)
    agent: str = Field(min_length=1)
    step: AgentStep
    iteration: int = Field(ge=0)
    timestamp: AwareDatetime
    summary: str = Field(min_length=1)
    payload: dict[str, Any] | None = None
    tokens: TokenUsage | None = None
    latency_ms: int | None = Field(default=None, ge=0)
