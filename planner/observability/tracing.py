"""Optional LangSmith tracing, switched on by ``LANGSMITH_TRACING=true``."""

from __future__ import annotations

import os

from planner.config import Settings


def configure_tracing(settings: Settings) -> bool:
    """Export LangSmith settings to the process environment when tracing is enabled.

    LangChain reads tracing configuration from ``os.environ`` only, while ``Settings``
    may have loaded it from ``.env``. Returns whether tracing is on.
    """
    if not settings.langsmith_tracing:
        return False
    os.environ["LANGSMITH_TRACING"] = "true"
    os.environ.setdefault("LANGSMITH_PROJECT", settings.langsmith_project)
    if settings.langsmith_api_key is not None:
        os.environ.setdefault("LANGSMITH_API_KEY", settings.langsmith_api_key.get_secret_value())
    return True
