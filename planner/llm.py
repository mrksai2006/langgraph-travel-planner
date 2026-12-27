"""LLM factory and structured-output helper (architecture §11, Phase 5)."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from typing import Any, TypeVar, cast

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import Runnable
from pydantic import BaseModel, Field, ValidationError, field_validator

from planner.config import Settings, get_settings

T = TypeVar("T", bound=BaseModel)

PROMPT_TYPE_RE = re.compile(r"\[prompt_type:([a-z0-9_]+)\]", re.IGNORECASE)

# Sensible defaults when env leaves models blank.
_DEFAULT_MODELS: dict[str, str] = {
    "groq": "openai/gpt-oss-120b",
    "openai": "gpt-4o-mini",
    "google_genai": "gemini-3.8-flash",
    "gemini": "gemini-3.8-flash",
    "ollama": "nemotron-3-ultra",
    "fake": "fake",
}

KNOWN_ROLES = frozenset(
    {
        "parser",
        "orchestrator",
        "research",
        "logistics",
        "budget",
        "review",
        "narrative",
    }
)


class StructuredCallError(RuntimeError):
    """Raised when structured LLM output fails validation after the retry."""


def normalize_provider(provider: str) -> str:
    token = provider.strip().lower().replace("-", "_")
    aliases = {
        "google": "google_genai",
        "google_generative_ai": "google_genai",
        "gemini": "google_genai",
        "groq_cloud": "groq",
        "ollama_cloud": "ollama",
    }
    return aliases.get(token, token)


def prompt_type_tag(prompt_type: str) -> str:
    """Marker embedded in prompts so the fake LLM can return the right canned output."""
    return f"[prompt_type:{prompt_type}]"


def extract_prompt_type(text: str) -> str | None:
    match = PROMPT_TYPE_RE.search(text)
    return match.group(1).lower() if match else None


def _messages_text(messages: Sequence[BaseMessage] | str) -> str:
    if isinstance(messages, str):
        return messages
    parts: list[str] = []
    for message in messages:
        content = message.content
        if isinstance(content, str):
            parts.append(content)
        elif isinstance(content, list):
            parts.extend(str(block) for block in content)
        else:
            parts.append(str(content))
    return "\n".join(parts)


class FakeChatModel(BaseChatModel):
    """Deterministic chat model for tests and CI.

    Returns canned JSON payloads keyed by ``[prompt_type:...]`` markers in the prompt.
    ``with_structured_output`` validates the payload with the requested Pydantic schema.
    """

    responses: dict[str, dict[str, Any]] = Field(default_factory=dict)
    default_response: dict[str, Any] | None = None

    @property
    def _llm_type(self) -> str:
        return "fake-planner"

    def _resolve_payload(self, messages: list[BaseMessage]) -> dict[str, Any]:
        prompt_type = extract_prompt_type(_messages_text(messages))
        if prompt_type and prompt_type in self.responses:
            return self.responses[prompt_type]
        if self.default_response is not None:
            return self.default_response
        if prompt_type:
            raise KeyError(f"no fake LLM response registered for prompt_type={prompt_type!r}")
        raise KeyError("fake LLM prompt is missing a [prompt_type:...] marker")

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        del stop, run_manager, kwargs
        payload = self._resolve_payload(messages)
        message = AIMessage(content=json.dumps(payload))
        return ChatResult(generations=[ChatGeneration(message=message)])

    def bind_responses(
        self, responses: Mapping[str, Mapping[str, Any] | BaseModel]
    ) -> FakeChatModel:
        """Return a copy with additional or replaced canned responses."""
        merged = dict(self.responses)
        for key, value in responses.items():
            if isinstance(value, BaseModel):
                merged[key] = value.model_dump(mode="json")
            else:
                merged[key] = dict(value)
        return self.model_copy(update={"responses": merged})

    def with_structured_output(
        self,
        schema: type[BaseModel] | dict[str, Any],
        *,
        include_raw: bool = False,
        **kwargs: Any,
    ) -> Runnable[Any, Any]:
        del kwargs
        if not isinstance(schema, type) or not issubclass(schema, BaseModel):
            raise TypeError("FakeChatModel only supports Pydantic schemas for structured output")
        schema_cls: type[BaseModel] = schema
        parent = self

        class _FakeStructured(Runnable[Any, Any]):
            def invoke(self, input: Any, config: Any = None, **kw: Any) -> Any:
                del kw
                messages = _coerce_messages(input)
                # Go through BaseChatModel.invoke so callbacks (usage tracking) fire.
                raw = parent.invoke(messages, config)
                payload = json.loads(str(raw.content))
                parsed = schema_cls.model_validate(payload)
                if include_raw:
                    return {
                        "raw": raw,
                        "parsed": parsed,
                        "parsing_error": None,
                    }
                return parsed

        return _FakeStructured()


def _coerce_messages(prompt: str | Sequence[BaseMessage] | BaseMessage) -> list[BaseMessage]:
    if isinstance(prompt, str):
        return [HumanMessage(content=prompt)]
    if isinstance(prompt, BaseMessage):
        return [prompt]
    return list(prompt)


def _api_key_for_provider(settings: Settings, provider: str) -> str | None:
    if provider == "groq" and settings.groq_api_key is not None:
        return settings.groq_api_key.get_secret_value()
    if provider == "google_genai" and settings.google_api_key is not None:
        return settings.google_api_key.get_secret_value()
    if provider == "ollama" and settings.ollama_api_key is not None:
        return settings.ollama_api_key.get_secret_value()
    if settings.llm_api_key is not None:
        return settings.llm_api_key.get_secret_value()
    return None


def _build_provider_model(
    provider: str,
    *,
    model_name: str,
    temperature: float,
    api_key: str | None,
    base_url: str | None = None,
) -> BaseChatModel:
    if provider == "fake":
        return FakeChatModel()

    if provider == "groq":
        from langchain_groq import ChatGroq

        kwargs: dict[str, Any] = {"model": model_name, "temperature": temperature}
        if api_key:
            kwargs["api_key"] = api_key
        return ChatGroq(**kwargs)

    if provider == "google_genai":
        from langchain_google_genai import ChatGoogleGenerativeAI

        kwargs = {"model": model_name, "temperature": temperature}
        if api_key:
            kwargs["google_api_key"] = api_key
        return ChatGoogleGenerativeAI(**kwargs)

    if provider in {"openai", "ollama"}:
        from langchain_openai import ChatOpenAI

        # Ollama Cloud speaks the OpenAI chat-completions API at ollama.com/v1.
        kwargs = {"model": model_name, "temperature": temperature}
        if api_key:
            kwargs["api_key"] = api_key
        elif provider == "ollama":
            # ChatOpenAI requires a key string; local Ollama ignores it.
            kwargs["api_key"] = "ollama"
        if base_url:
            kwargs["base_url"] = base_url
        return ChatOpenAI(**kwargs)

    raise ValueError(
        f"unsupported LLM provider {provider!r}; "
        "expected one of: groq, google_genai, gemini, ollama, openai, fake"
    )


def get_chat_model(role: str, settings: Settings | None = None) -> BaseChatModel:
    """Return a LangChain chat model configured for ``role``.

    Provider and model come from settings, with per-role overrides. Defaults:

    - Groq for orchestrator / parser / research / logistics / budget / narrative
    - Ollama Cloud (``nemotron-3-ultra``) for review
    """
    cfg = settings or get_settings()
    role_key = role.strip().lower()
    if role_key and role_key not in KNOWN_ROLES:
        # Allow unknown roles to fall through with default provider/model.
        pass

    provider = normalize_provider(cfg.provider_for_role(role_key))
    model_name = cfg.model_for_role(role_key) or _DEFAULT_MODELS.get(provider, "")
    if not model_name:
        raise ValueError(
            f"no LLM model configured for role={role_key!r} provider={provider!r}; "
            "set LLM_MODEL or the role-specific override"
        )
    temperature = cfg.temperature_for_role(role_key)
    api_key = _api_key_for_provider(cfg, provider)
    base_url = cfg.ollama_base_url if provider == "ollama" else None
    return _build_provider_model(
        provider,
        model_name=model_name,
        temperature=temperature,
        api_key=api_key,
        base_url=base_url,
    )


def structured_call(
    model: BaseChatModel,
    schema: type[T],
    prompt: str | Sequence[BaseMessage],
    *,
    system: str | None = None,
) -> T:
    """Invoke ``model`` with structured output, validate with Pydantic, retry once on failure."""
    messages = _coerce_messages(prompt)
    if system:
        messages = [SystemMessage(content=system), *messages]

    structured: Runnable[Any, Any] = model.with_structured_output(schema)
    try:
        result = structured.invoke(messages)
        return _validate_structured(schema, result)
    except (ValidationError, TypeError, ValueError) as first_error:
        repair = (
            "Your previous response failed schema validation. "
            f"Error: {first_error}. "
            "Return a corrected object that satisfies the schema exactly."
        )
        retry_messages = [*messages, HumanMessage(content=repair)]
        try:
            result = structured.invoke(retry_messages)
            return _validate_structured(schema, result)
        except (ValidationError, TypeError, ValueError) as second_error:
            raise StructuredCallError(
                f"structured output failed validation after retry: {second_error}"
            ) from second_error


def _validate_structured(schema: type[T], result: Any) -> T:
    if isinstance(result, schema):
        return result
    if isinstance(result, BaseModel):
        return schema.model_validate(result.model_dump())
    if isinstance(result, dict):
        # Some providers return {"raw", "parsed", ...} when include_raw is on; we never set it.
        if "parsed" in result and result["parsed"] is not None:
            return _validate_structured(schema, result["parsed"])
        return schema.model_validate(result)
    raise TypeError(f"expected {schema.__name__}, got {type(result).__name__}")


class FakeResponseRegistry(BaseModel):
    """Helper used by tests to build a fully wired FakeChatModel."""

    responses: dict[str, dict[str, Any]] = Field(default_factory=dict)

    @field_validator("responses", mode="before")
    @classmethod
    def coerce_models(cls, value: object) -> object:
        if not isinstance(value, Mapping):
            return value
        out: dict[str, dict[str, Any]] = {}
        for key, item in value.items():
            if isinstance(item, BaseModel):
                out[str(key)] = item.model_dump(mode="json")
            else:
                out[str(key)] = cast(dict[str, Any], dict(item))
        return out

    def build(self) -> FakeChatModel:
        return FakeChatModel(responses=self.responses)
