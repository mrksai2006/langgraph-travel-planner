"""Weather tool interface with a climate-normals-only implementation (Phase 3).

Phase 8 adds the Open-Meteo forecast path behind the same ``get_weather`` signature.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, date, datetime

from planner.data.repository import Repository
from planner.schemas.common import Provenance, ProvenanceKind
from planner.schemas.weather import DailyWeather
from planner.tools.base import ToolResult, wrap_result


def get_weather(
    repo: Repository,
    dates: Sequence[date],
) -> ToolResult[list[DailyWeather]]:
    """Return daily weather for ``dates`` from monthly climate normals.

    Live Open-Meteo forecasts arrive in Phase 8; until then every call uses normals
    and reports ``fallback_used=False`` because normals are the intentional source.
    """
    if not dates:
        raise ValueError("dates must not be empty")

    base = repo.climate_source()
    provenance = Provenance(
        kind=ProvenanceKind.ESTIMATED,
        source_name=base.source_name,
        retrieved_at=datetime.now(UTC),
        reference_url=base.reference_url,
    )

    days: list[DailyWeather] = []
    for day in dates:
        month = repo.climate_for_month(day.month)
        days.append(
            DailyWeather(
                date=day,
                high_c=month.high_c,
                low_c=month.low_c,
                precip_mm=month.precip_mm,
                source=provenance,
            )
        )

    return wrap_result(
        days,
        provenance,
        from_cache=False,
        fallback_used=False,
        warnings=["climate normals only; live forecast arrives in Phase 8"],
    )
