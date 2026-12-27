"""Daily weather snapshots returned by the weather tool."""

from datetime import date

from pydantic import Field

from planner.schemas.common import Provenance, SchemaModel


class DailyWeather(SchemaModel):
    """One day's high, low, and precipitation with provenance."""

    date: date
    high_c: float = Field(allow_inf_nan=False)
    low_c: float = Field(allow_inf_nan=False)
    precip_mm: float = Field(ge=0, allow_inf_nan=False)
    source: Provenance
