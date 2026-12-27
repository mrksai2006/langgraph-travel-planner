"""Runtime settings loaded from the environment and an optional ``.env`` file."""

from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from planner.schemas.common import ExactDecimal

# Architecture §11: parsing and review stay deterministic; narrative may vary slightly.
PARSER_TEMPERATURE = 0.0
REVIEW_TEMPERATURE = 0.0
NARRATIVE_TEMPERATURE = 0.4

# Logistics / review constants (not env-tunable for the MVP).
LOGISTICS_DAY_START_HOUR = 9
LOGISTICS_LUNCH_START = "12:30"
LOGISTICS_LUNCH_END = "13:30"
LOGISTICS_DINNER_START = "19:00"
LOGISTICS_DINNER_END = "20:00"
LOGISTICS_MEAL_MINUTES = 60
STRICT_DAY_HOURS_CAP = 10
NORMAL_DAY_HOURS_CAP = 12

# Default AED/day used when the request omits a budget (recorded in assumptions).
DEFAULT_BUDGET_AED_PER_DAY = Decimal("1500")

_MODEL_FIELDS = (
    "llm_model",
    "llm_model_parser",
    "llm_model_orchestrator",
    "llm_model_review",
    "llm_model_narrative",
    "llm_model_research",
    "llm_model_logistics",
    "llm_model_budget",
)

_PROVIDER_FIELDS = (
    "llm_provider",
    "llm_provider_parser",
    "llm_provider_orchestrator",
    "llm_provider_review",
    "llm_provider_narrative",
    "llm_provider_research",
    "llm_provider_logistics",
    "llm_provider_budget",
)


class Settings(BaseSettings):
    """Every variable in ``.env.example``, including per-role model overrides.

    Default stack for this project: Groq for orchestrator/research/logistics/budget
    (and parser/narrative), Ollama Cloud for review. A blank per-role model means
    "use ``llm_model``" (or the provider default in ``planner.llm``). Temperature
    for parser and review is always 0. Narrative uses a slightly higher temperature.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    llm_provider: str = "groq"
    llm_model: str = "openai/gpt-oss-120b"
    llm_api_key: SecretStr | None = None
    groq_api_key: SecretStr | None = None
    google_api_key: SecretStr | None = None
    ollama_api_key: SecretStr | None = None
    ollama_base_url: str = "https://ollama.com/v1"
    llm_temperature: float = Field(default=0.0, ge=0, le=2)

    llm_model_parser: str = ""
    llm_model_orchestrator: str = ""
    llm_model_review: str = "nemotron-3-ultra"
    llm_model_narrative: str = ""
    llm_model_research: str = ""
    llm_model_logistics: str = ""
    llm_model_budget: str = ""

    # Blank means inherit ``llm_provider``. Review defaults to Ollama Cloud.
    llm_provider_parser: str = ""
    llm_provider_orchestrator: str = ""
    llm_provider_review: str = "ollama"
    llm_provider_narrative: str = ""
    llm_provider_research: str = ""
    llm_provider_logistics: str = ""
    llm_provider_budget: str = ""

    enable_weather_api: bool = True
    max_revisions: int = Field(default=3, ge=0)
    budget_buffer_pct: ExactDecimal = Field(default=Decimal("0.10"), ge=0, le=1)

    # Research scoring weights (architecture §5). w3 stays 0 while seed data has no ratings.
    research_w1_interest: float = Field(default=0.45, ge=0)
    research_w2_crowd: float = Field(default=0.30, ge=0)
    research_w3_rating: float = Field(default=0.0, ge=0)
    research_w4_price: float = Field(default=0.25, ge=0)
    research_cluster_seed: int = 42

    # Orchestration and observability (Phase 6).
    runs_dir: Path = Path("runs")
    checkpointer: Literal["none", "memory", "sqlite"] = "none"
    checkpoint_db_path: Path = Path("runs/checkpoints.sqlite")
    langsmith_tracing: bool = False
    langsmith_api_key: SecretStr | None = None
    langsmith_project: str = "dubai-travel-planner"

    @field_validator(
        "llm_api_key",
        "groq_api_key",
        "google_api_key",
        "ollama_api_key",
        "langsmith_api_key",
        mode="before",
    )
    @classmethod
    def empty_api_key_is_unset(cls, value: object) -> object:
        if value is None or value == "":
            return None
        return value

    @field_validator(*_MODEL_FIELDS, *_PROVIDER_FIELDS, "ollama_base_url", mode="before")
    @classmethod
    def strip_text(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip()
        return value

    @field_validator("ollama_base_url")
    @classmethod
    def ollama_base_url_not_blank(cls, value: str) -> str:
        if not value:
            raise ValueError("ollama_base_url must not be blank")
        return value.rstrip("/")

    @field_validator("llm_provider")
    @classmethod
    def provider_not_blank(cls, value: str) -> str:
        if not value:
            raise ValueError("llm_provider must not be blank")
        return value

    def model_for_role(self, role: str) -> str:
        """Model name for a role, falling back to ``llm_model`` when the override is blank."""
        overrides = {
            "parser": self.llm_model_parser,
            "orchestrator": self.llm_model_orchestrator,
            "review": self.llm_model_review,
            "narrative": self.llm_model_narrative,
            "research": self.llm_model_research,
            "logistics": self.llm_model_logistics,
            "budget": self.llm_model_budget,
        }
        return overrides.get(role, "") or self.llm_model

    def provider_for_role(self, role: str) -> str:
        """Provider for a role, falling back to ``llm_provider`` when the override is blank.

        When the global provider is ``fake``, every role uses fake so CI never
        touches a real API even if a role override (e.g. review → Ollama) is set.
        """
        if self.llm_provider.strip().lower() == "fake":
            return "fake"
        overrides = {
            "parser": self.llm_provider_parser,
            "orchestrator": self.llm_provider_orchestrator,
            "review": self.llm_provider_review,
            "narrative": self.llm_provider_narrative,
            "research": self.llm_provider_research,
            "logistics": self.llm_provider_logistics,
            "budget": self.llm_provider_budget,
        }
        return overrides.get(role, "") or self.llm_provider

    def temperature_for_role(self, role: str) -> float:
        """Temperature for a role. Parser and review are 0; narrative is slightly higher."""
        if role in {"parser", "orchestrator"}:
            return PARSER_TEMPERATURE
        if role == "review":
            return REVIEW_TEMPERATURE
        if role == "narrative":
            return NARRATIVE_TEMPERATURE
        return self.llm_temperature


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Process-wide settings. Tests that change the environment should clear this cache."""
    return Settings()
