"""Generic tool result wrapper with provenance and cache/fallback flags."""

from __future__ import annotations

from typing import Generic, TypeVar

from pydantic import Field

from planner.schemas.common import Provenance, SchemaModel

T = TypeVar("T")


class ToolResult(SchemaModel, Generic[T]):
    """Typed tool payload with provenance and cache/fallback metadata."""

    data: T
    provenance: Provenance
    from_cache: bool = False
    fallback_used: bool = False
    warnings: list[str] = Field(default_factory=list)


def wrap_result(
    data: T,
    provenance: Provenance,
    *,
    from_cache: bool = False,
    fallback_used: bool = False,
    warnings: list[str] | None = None,
) -> ToolResult[T]:
    """Build a ``ToolResult`` with optional cache and fallback flags."""
    return ToolResult(
        data=data,
        provenance=provenance,
        from_cache=from_cache,
        fallback_used=fallback_used,
        warnings=list(warnings or []),
    )
