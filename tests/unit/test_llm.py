"""LLM factory, structured_call, and fake model behavior."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from pydantic import BaseModel, Field, SecretStr

from planner.config import (
    NARRATIVE_TEMPERATURE,
    PARSER_TEMPERATURE,
    REVIEW_TEMPERATURE,
    Settings,
    get_settings,
)
from planner.llm import (
    FakeChatModel,
    StructuredCallError,
    get_chat_model,
    normalize_provider,
    prompt_type_tag,
    structured_call,
)


class _Tiny(BaseModel):
    value: str = Field(min_length=1)


@pytest.fixture
def clean_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    for name in (
        "LLM_PROVIDER",
        "LLM_MODEL",
        "LLM_API_KEY",
        "GROQ_API_KEY",
        "GOOGLE_API_KEY",
        "OLLAMA_API_KEY",
        "OLLAMA_BASE_URL",
        "LLM_PROVIDER_REVIEW",
        "LLM_MODEL_REVIEW",
        "LLM_MODEL_PARSER",
    ):
        monkeypatch.delenv(name, raising=False)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_normalize_provider_aliases() -> None:
    assert normalize_provider("Gemini") == "google_genai"
    assert normalize_provider("google-generative-ai") == "google_genai"
    assert normalize_provider("GROQ") == "groq"
    assert normalize_provider("ollama-cloud") == "ollama"


def test_get_chat_model_routes_review_to_ollama(clean_env: None) -> None:
    settings = Settings(
        llm_provider="groq",
        llm_model="openai/gpt-oss-120b",
        groq_api_key=SecretStr("g-key"),
        ollama_api_key=SecretStr("o-key"),
        llm_provider_review="ollama",
        llm_model_review="nemotron-3-ultra",
    )
    review = get_chat_model("review", settings)
    research = get_chat_model("research", settings)
    assert review.__class__.__name__ == "ChatOpenAI"
    assert getattr(review, "model_name", None) == "nemotron-3-ultra"
    assert getattr(review, "openai_api_base", None) == "https://ollama.com/v1"
    assert research.__class__.__name__ == "ChatGroq"
    assert settings.temperature_for_role("review") == REVIEW_TEMPERATURE
    assert settings.temperature_for_role("parser") == PARSER_TEMPERATURE
    assert settings.temperature_for_role("narrative") == NARRATIVE_TEMPERATURE


def test_get_chat_model_fake_provider(clean_env: None) -> None:
    settings = Settings(llm_provider="fake", llm_model="fake")
    model = get_chat_model("parser", settings)
    assert isinstance(model, FakeChatModel)


def test_structured_call_validates_and_returns(clean_env: None) -> None:
    model = FakeChatModel(responses={"tiny": {"value": "ok"}})
    result = structured_call(
        model,
        _Tiny,
        f"hello {prompt_type_tag('tiny')}",
        system="sys",
    )
    assert result.value == "ok"


def test_structured_call_retries_once_then_raises(clean_env: None) -> None:
    class Flaky(FakeChatModel):
        calls: int = 0

        def _resolve_payload(self, messages: list[Any]) -> dict[str, Any]:
            self.calls += 1
            if self.calls == 1:
                return {"value": ""}  # fails min_length
            return {"value": "fixed"}

    flaky = Flaky(responses={"tiny": {"value": ""}})
    # First invoke fails validation inside structured runnable... actually Fake validates
    # on invoke, so structured_call catches ValidationError and retries.
    result = structured_call(flaky, _Tiny, f"{prompt_type_tag('tiny')}")
    assert result.value == "fixed"
    assert flaky.calls == 2


def test_structured_call_raises_after_failed_retry(clean_env: None) -> None:
    model = FakeChatModel(responses={"tiny": {"value": ""}})
    with pytest.raises(StructuredCallError):
        structured_call(model, _Tiny, f"{prompt_type_tag('tiny')}")


def test_fake_bind_responses() -> None:
    model = FakeChatModel(responses={"a": {"value": "1"}})
    richer = model.bind_responses({"b": _Tiny(value="2")})
    assert richer.responses["b"]["value"] == "2"
    assert "a" in richer.responses
