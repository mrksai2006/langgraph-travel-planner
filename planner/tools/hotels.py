"""Hotel search over the curated dataset."""

from __future__ import annotations

from datetime import UTC, datetime

from planner.data.repository import Repository
from planner.schemas.common import HotelTier, Provenance, ProvenanceKind
from planner.schemas.places import Hotel
from planner.tools.base import ToolResult, wrap_result


def search_hotels(
    repo: Repository,
    tier: HotelTier | str,
    area: str | None = None,
    nights: int = 1,
) -> ToolResult[list[Hotel]]:
    """Return hotels matching ``tier`` and optional ``area`` (neighborhood id or name).

    ``nights`` is accepted for the Phase 3 signature and recorded in warnings when
    greater than 1; nightly ranges stay per-night (totals are computed by prices).
    """
    if nights < 1:
        raise ValueError("nights must be at least 1")

    resolved = HotelTier(tier)
    hotels = repo.hotels(area=area, tier=resolved)
    warnings: list[str] = []
    if nights > 1:
        warnings.append(f"nightly ranges shown; multiply by {nights} nights for stay total")

    provenance = Provenance(
        kind=ProvenanceKind.ESTIMATED,
        source_name="Curated hotel dataset",
        retrieved_at=datetime.now(UTC),
        reference_url=None,
    )
    # Prefer verified when every hotel row is verified.
    if hotels and all(h.source.kind is ProvenanceKind.VERIFIED for h in hotels):
        provenance = Provenance(
            kind=ProvenanceKind.VERIFIED,
            source_name="Curated hotel dataset",
            retrieved_at=datetime.now(UTC),
            reference_url=None,
        )
    elif hotels:
        # Use the first hotel's provenance kind as the batch tag.
        first = hotels[0].source
        provenance = Provenance(
            kind=first.kind,
            source_name=first.source_name,
            retrieved_at=datetime.now(UTC),
            reference_url=first.reference_url,
        )

    return wrap_result(
        hotels,
        provenance,
        from_cache=False,
        fallback_used=False,
        warnings=warnings,
    )
