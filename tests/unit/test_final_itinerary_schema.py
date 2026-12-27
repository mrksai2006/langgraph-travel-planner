"""The committed FinalItinerary JSON Schema is the contract later phases compare against.

Regenerate it after an intentional contract change by writing
``FinalItinerary.model_json_schema()`` to ``tests/fixtures/final_itinerary.schema.json``.
"""

import json
from pathlib import Path

from planner.schemas import FinalItinerary

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "final_itinerary.schema.json"


def test_exported_schema_matches_the_model() -> None:
    exported = json.loads(FIXTURE.read_text(encoding="utf-8"))
    assert exported == FinalItinerary.model_json_schema()


def test_schema_names_the_itinerary_contract() -> None:
    schema = FinalItinerary.model_json_schema()
    properties = schema["properties"]

    assert schema["title"] == "FinalItinerary"
    for name in ("request", "hotel", "days", "budget", "review", "metadata"):
        assert name in properties
        assert name in schema["required"]
