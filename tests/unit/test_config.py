"""Settings cover every variable in ``.env.example``."""

from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError

from planner.config import (
    NARRATIVE_TEMPERATURE,
    PARSER_TEMPERATURE,
    REVIEW_TEMPERATURE,
    Settings,
    get_settings,
)

ENV_PATH = Path(__file__).resolve().parents[2] / ".env.example"


def env_names() -> set[str]:
    names: set[str] = set()
    for line in ENV_PATH.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        names.add(stripped.split("=", 1)[0].strip())
    return names


@pytest.fixture
def clean_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    for name in env_names():
        monkeypatch.delenv(name, raising=False)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_settings_cover_every_env_example_variable() -> None:
    field_names = {name.upper() for name in Settings.model_fields}
    assert env_names() == field_names


def test_defaults(clean_env: None) -> None:
    settings = Settings(_env_file=None)  # type: ignore[call-arg]

    assert settings.llm_provider == "groq"
    assert settings.llm_model == "openai/gpt-oss-120b"
    assert settings.llm_api_key is None
    assert settings.groq_api_key is None
    assert settings.google_api_key is None
    assert settings.ollama_api_key is None
    assert settings.ollama_base_url == "https://ollama.com/v1"
    assert settings.llm_temperature == 0.0
    assert settings.llm_model_parser == ""
    assert settings.llm_model_orchestrator == ""
    assert settings.llm_model_review == "nemotron-3-ultra"
    assert settings.llm_model_narrative == ""
    assert settings.llm_model_research == ""
    assert settings.llm_model_logistics == ""
    assert settings.llm_model_budget == ""
    assert settings.llm_provider_review == "ollama"
    assert settings.enable_weather_api is True
    assert settings.max_revisions == 3
    assert settings.budget_buffer_pct == Decimal("0.10")
    assert settings.research_w1_interest == 0.45
    assert settings.research_w3_rating == 0.0
    assert settings.research_cluster_seed == 42


def test_environment_overrides(clean_env: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_PROVIDER", "ollama")
    monkeypatch.setenv("LLM_MODEL", "base-model")
    monkeypatch.setenv("LLM_API_KEY", "secret")
    monkeypatch.setenv("GROQ_API_KEY", "groq-secret")
    monkeypatch.setenv("GOOGLE_API_KEY", "google-secret")
    monkeypatch.setenv("OLLAMA_API_KEY", "ollama-secret")
    monkeypatch.setenv("OLLAMA_BASE_URL", "https://ollama.com/v1/")
    monkeypatch.setenv("LLM_TEMPERATURE", "0.2")
    monkeypatch.setenv("LLM_MODEL_PARSER", "")
    monkeypatch.setenv("LLM_MODEL_REVIEW", "review-model")
    monkeypatch.setenv("LLM_MODEL_NARRATIVE", " narrative-model ")
    monkeypatch.setenv("LLM_MODEL_RESEARCH", "research-model")
    monkeypatch.setenv("LLM_MODEL_LOGISTICS", "logistics-model")
    monkeypatch.setenv("LLM_MODEL_BUDGET", "budget-model")
    monkeypatch.setenv("LLM_PROVIDER_REVIEW", "ollama")
    monkeypatch.setenv("ENABLE_WEATHER_API", "false")
    monkeypatch.setenv("MAX_REVISIONS", "5")
    monkeypatch.setenv("BUDGET_BUFFER_PCT", "0.15")

    settings = Settings()

    assert settings.llm_provider == "ollama"
    assert settings.llm_api_key is not None
    assert settings.llm_api_key.get_secret_value() == "secret"
    assert settings.groq_api_key is not None
    assert settings.groq_api_key.get_secret_value() == "groq-secret"
    assert settings.google_api_key is not None
    assert settings.google_api_key.get_secret_value() == "google-secret"
    assert settings.ollama_api_key is not None
    assert settings.ollama_api_key.get_secret_value() == "ollama-secret"
    assert settings.ollama_base_url == "https://ollama.com/v1"
    assert settings.llm_temperature == 0.2
    assert settings.llm_model_narrative == "narrative-model"
    assert settings.enable_weather_api is False
    assert settings.max_revisions == 5
    assert settings.budget_buffer_pct == Decimal("0.15")
    assert settings.model_for_role("review") == "review-model"
    assert settings.model_for_role("parser") == "base-model"
    assert settings.model_for_role("narrative") == "narrative-model"
    assert settings.model_for_role("research") == "research-model"
    assert settings.model_for_role("logistics") == "logistics-model"
    assert settings.model_for_role("budget") == "budget-model"
    assert settings.model_for_role("other") == "base-model"
    assert settings.provider_for_role("review") == "ollama"
    assert settings.provider_for_role("research") == "ollama"


def test_role_temperatures(clean_env: None) -> None:
    settings = Settings(llm_temperature=0.2)

    assert settings.temperature_for_role("parser") == PARSER_TEMPERATURE == 0.0
    assert settings.temperature_for_role("orchestrator") == PARSER_TEMPERATURE
    assert settings.temperature_for_role("review") == REVIEW_TEMPERATURE == 0.0
    assert settings.temperature_for_role("narrative") == NARRATIVE_TEMPERATURE
    assert settings.temperature_for_role("research") == 0.2


def test_fake_provider_overrides_all_roles(clean_env: None) -> None:
    settings = Settings(
        llm_provider="fake",
        llm_provider_review="ollama",
        llm_model_review="nemotron-3-ultra",
    )
    assert settings.provider_for_role("review") == "fake"
    assert settings.provider_for_role("research") == "fake"


def test_model_name_validator_ignores_non_strings() -> None:
    assert Settings.strip_text(None) is None


def test_empty_api_key_is_unset(clean_env: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_API_KEY", "")
    monkeypatch.setenv("GROQ_API_KEY", "")
    monkeypatch.setenv("GOOGLE_API_KEY", "")
    monkeypatch.setenv("OLLAMA_API_KEY", "")
    settings = Settings()
    assert settings.llm_api_key is None
    assert settings.groq_api_key is None
    assert settings.google_api_key is None
    assert settings.ollama_api_key is None


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"llm_provider": "  "}, "llm_provider"),
        ({"llm_temperature": -0.1}, "greater than or equal to 0"),
        ({"max_revisions": -1}, "greater than or equal to 0"),
        ({"budget_buffer_pct": Decimal("1.5")}, "less than or equal to 1"),
        ({"budget_buffer_pct": 0.1}, "float"),
    ],
)
def test_settings_reject_invalid_values(
    clean_env: None, kwargs: dict[str, object], message: str
) -> None:
    with pytest.raises(ValidationError, match=message):
        Settings.model_validate(kwargs)


def test_get_settings_is_cached(clean_env: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MAX_REVISIONS", "4")
    get_settings.cache_clear()

    assert get_settings() is get_settings()
    assert get_settings().max_revisions == 4
