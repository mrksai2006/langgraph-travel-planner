"""One passing and one failing fixture per deterministic rule."""

from __future__ import annotations

from datetime import date, time
from decimal import Decimal
from pathlib import Path

import pytest

from planner.config import Settings
from planner.data.paths import SEED_DIR
from planner.data.repository import Repository
from planner.schemas.budget import BudgetBreakdown, ProvenanceAmounts
from planner.schemas.common import (
    CrowdTolerance,
    HotelTier,
    Provenance,
    ProvenanceKind,
    Severity,
    TransportMode,
)
from planner.schemas.draft import DraftItinerary
from planner.schemas.logistics import DayPlan, RouteLeg, ScheduledActivity
from planner.schemas.request import TripRequest
from planner.schemas.review import RULE_CATALOG
from planner.services.review import RULE_FUNCTIONS, run_rules

ZERO = ProvenanceAmounts(
    verified=Decimal("0"),
    api=Decimal("0"),
    estimated=Decimal("0"),
)


@pytest.fixture(scope="module")
def repo() -> Repository:
    return Repository(db_path=Path("/nonexistent/planner.db"), seed_dir=SEED_DIR)


def _prov() -> Provenance:
    return Provenance(kind=ProvenanceKind.ESTIMATED, source_name="test")


def _budget(total: str, *, buffer: str | None = None) -> BudgetBreakdown:
    total_d = Decimal(total)
    buffer_d = Decimal(buffer) if buffer is not None else total_d * Decimal("0.10")
    # Split remainder into accommodation so categories sum to total.
    accommodation = total_d - buffer_d
    return BudgetBreakdown(
        accommodation=accommodation,
        food=Decimal("0"),
        transport=Decimal("0"),
        activities=Decimal("0"),
        buffer=buffer_d,
        total=total_d,
        within_budget=True,
        by_provenance=ProvenanceAmounts(
            verified=Decimal("0"),
            api=Decimal("0"),
            estimated=total_d,
        ),
    )


def _request(**overrides: object) -> TripRequest:
    data: dict[str, object] = {
        "num_days": 1,
        "start_date": date(2026, 11, 2),
        "budget_aed": Decimal("5000"),
        "travelers": 1,
        "interests": ["culture"],
        "hotel_preference": HotelTier.BUDGET,
        "crowd_tolerance": CrowdTolerance.MEDIUM,
        "destination": "Dubai",
        "raw_text": "test",
    }
    data.update(overrides)
    return TripRequest(**data)  # type: ignore[arg-type]


def _draft(
    repo: Repository,
    *,
    request: TripRequest | None = None,
    activities: list[ScheduledActivity] | None = None,
    legs: list[RouteLeg] | None = None,
    budget: BudgetBreakdown | None = None,
    hotel_tier: HotelTier | None = None,
) -> DraftItinerary:
    req = request or _request()
    hotel = repo.hotels(tier=hotel_tier or req.hotel_preference)[0]
    acts = activities or [
        ScheduledActivity(
            start=time(10, 0),
            end=time(12, 0),
            activity_id="attr_al_fahidi",
            kind="attraction",
        ),
        ScheduledActivity(
            start=time(12, 30),
            end=time(13, 30),
            activity_id=repo.restaurants(tier=HotelTier.BUDGET)[0].id,
            is_meal=True,
            meal_slot="lunch",
            kind="restaurant",
        ),
        ScheduledActivity(
            start=time(19, 0),
            end=time(20, 0),
            activity_id=repo.restaurants(tier=HotelTier.BUDGET)[1].id,
            is_meal=True,
            meal_slot="dinner",
            kind="restaurant",
        ),
    ]
    return DraftItinerary(
        request=req,
        hotel=hotel,
        days=[DayPlan(day=1, theme="test", activities=acts, legs=legs or [])],
        budget=budget or _budget("1000"),
    )


def test_catalog_matches_rule_functions() -> None:
    assert {r.rule_id for r in RULE_CATALOG} == set(RULE_FUNCTIONS)


@pytest.mark.parametrize("rule_id", [r.rule_id for r in RULE_CATALOG])
def test_each_rule_has_pass_and_fail(repo: Repository, rule_id: str) -> None:
    settings = Settings()

    # --- passing fixtures ---
    if rule_id == "BUD-001":
        ok = _draft(repo, budget=_budget("1000"), request=_request(budget_aed=Decimal("5000")))
        bad = _draft(repo, budget=_budget("9000"), request=_request(budget_aed=Decimal("1000")))
        if bad.budget is not None:
            bad = bad.model_copy(
                update={
                    "budget": bad.budget.model_copy(update={"within_budget": False}),
                }
            )
    elif rule_id == "BUD-002":
        ok = _draft(repo, budget=_budget("1100", buffer="100"))
        bad = _draft(repo, budget=_budget("1000", buffer="10"))
    elif rule_id == "SCH-001":
        ok = _draft(repo)
        long_acts = [
            ScheduledActivity(start=time(8, 0), end=time(20, 30), activity_id="attr_al_fahidi"),
            ScheduledActivity(
                start=time(12, 30),
                end=time(13, 30),
                activity_id=repo.restaurants()[0].id,
                is_meal=True,
                meal_slot="lunch",
                kind="restaurant",
            ),
            ScheduledActivity(
                start=time(19, 0),
                end=time(20, 0),
                activity_id=repo.restaurants()[1].id,
                is_meal=True,
                meal_slot="dinner",
                kind="restaurant",
            ),
        ]
        bad = _draft(repo, activities=long_acts)
    elif rule_id == "SCH-002":
        ok = _draft(repo)
        bad = _draft(
            repo,
            legs=[
                RouteLeg(
                    from_id="a",
                    to_id="b",
                    mode=TransportMode.TAXI,
                    duration_minutes=90,
                    distance_km=40.0,
                    cost_aed=Decimal("80"),
                    source=_prov(),
                )
            ],
        )
    elif rule_id == "SCH-003":
        ok = _draft(repo)
        bad = _draft(
            repo,
            activities=[
                ScheduledActivity(
                    start=time(6, 0),
                    end=time(7, 0),
                    activity_id="attr_al_fahidi",
                ),
                ScheduledActivity(
                    start=time(12, 30),
                    end=time(13, 30),
                    activity_id=repo.restaurants()[0].id,
                    is_meal=True,
                    meal_slot="lunch",
                    kind="restaurant",
                ),
                ScheduledActivity(
                    start=time(19, 0),
                    end=time(20, 0),
                    activity_id=repo.restaurants()[1].id,
                    is_meal=True,
                    meal_slot="dinner",
                    kind="restaurant",
                ),
            ],
        )
    elif rule_id == "SCH-004":
        ok = _draft(repo)
        bad = _draft(
            repo,
            activities=[
                ScheduledActivity(
                    start=time(10, 0),
                    end=time(12, 0),
                    activity_id="attr_al_fahidi",
                )
            ],
        )
    elif rule_id == "SCH-005":
        ok = _draft(repo, request=_request(start_date=date(2026, 11, 2)))
        bad = _draft(
            repo,
            request=_request(start_date=date(2026, 7, 1)),
            activities=[
                ScheduledActivity(
                    start=time(12, 0),
                    end=time(14, 0),
                    activity_id="attr_jumeirah_beach",
                ),
                ScheduledActivity(
                    start=time(12, 30),
                    end=time(13, 30),
                    activity_id=repo.restaurants()[0].id,
                    is_meal=True,
                    meal_slot="lunch",
                    kind="restaurant",
                ),
                ScheduledActivity(
                    start=time(19, 0),
                    end=time(20, 0),
                    activity_id=repo.restaurants()[1].id,
                    is_meal=True,
                    meal_slot="dinner",
                    kind="restaurant",
                ),
            ],
        )
    elif rule_id == "DUP-001":
        ok = _draft(repo)
        bad = _draft(
            repo,
            activities=[
                ScheduledActivity(start=time(9, 0), end=time(10, 0), activity_id="attr_al_fahidi"),
                ScheduledActivity(start=time(11, 0), end=time(12, 0), activity_id="attr_al_fahidi"),
                ScheduledActivity(
                    start=time(12, 30),
                    end=time(13, 30),
                    activity_id=repo.restaurants()[0].id,
                    is_meal=True,
                    meal_slot="lunch",
                    kind="restaurant",
                ),
                ScheduledActivity(
                    start=time(19, 0),
                    end=time(20, 0),
                    activity_id=repo.restaurants()[1].id,
                    is_meal=True,
                    meal_slot="dinner",
                    kind="restaurant",
                ),
            ],
        )
    elif rule_id == "PRF-001":
        ok = _draft(repo, request=_request(interests=["culture"]))
        bad = _draft(repo, request=_request(interests=["skydiving"]))
    elif rule_id == "PRF-002":
        ok = _draft(repo, request=_request(crowd_tolerance=CrowdTolerance.LOW))
        # Two high-crowd attractions same day.
        high = [a for a in repo.attractions() if a.crowd_level.value == "high"]
        assert len(high) >= 2
        bad = _draft(
            repo,
            request=_request(crowd_tolerance=CrowdTolerance.LOW),
            activities=[
                ScheduledActivity(
                    start=time(9, 0),
                    end=time(10, 0),
                    activity_id=high[0].id,
                ),
                ScheduledActivity(
                    start=time(11, 0),
                    end=time(12, 0),
                    activity_id=high[1].id,
                ),
                ScheduledActivity(
                    start=time(12, 30),
                    end=time(13, 30),
                    activity_id=repo.restaurants()[0].id,
                    is_meal=True,
                    meal_slot="lunch",
                    kind="restaurant",
                ),
                ScheduledActivity(
                    start=time(19, 0),
                    end=time(20, 0),
                    activity_id=repo.restaurants()[1].id,
                    is_meal=True,
                    meal_slot="dinner",
                    kind="restaurant",
                ),
            ],
        )
    elif rule_id == "PRF-003":
        ok = _draft(
            repo,
            hotel_tier=HotelTier.BUDGET,
            request=_request(hotel_preference=HotelTier.BUDGET),
        )
        bad = _draft(
            repo,
            hotel_tier=HotelTier.UPSCALE,
            request=_request(hotel_preference=HotelTier.BUDGET),
        )
    elif rule_id == "MIS-001":
        ok = _draft(repo)
        bad = _draft(
            repo,
            activities=[
                ScheduledActivity(
                    start=time(10, 0),
                    end=time(11, 0),
                    activity_id="attr_does_not_exist",
                ),
                ScheduledActivity(
                    start=time(12, 30),
                    end=time(13, 30),
                    activity_id=repo.restaurants()[0].id,
                    is_meal=True,
                    meal_slot="lunch",
                    kind="restaurant",
                ),
                ScheduledActivity(
                    start=time(19, 0),
                    end=time(20, 0),
                    activity_id=repo.restaurants()[1].id,
                    is_meal=True,
                    meal_slot="dinner",
                    kind="restaurant",
                ),
            ],
        )
    elif rule_id == "SCP-001":
        ok = _draft(repo, request=_request(destination="Dubai", num_days=3))
        bad = _draft(repo, request=_request(destination="Paris"))
    else:
        pytest.fail(f"unhandled rule {rule_id}")

    ok_report = run_rules(ok, repo, settings=settings, only=[rule_id])
    bad_report = run_rules(bad, repo, settings=settings, only=[rule_id])
    assert not any(i.rule_id == rule_id for i in ok_report.issues), ok_report.issues
    assert any(i.rule_id == rule_id for i in bad_report.issues), bad_report.issues


def test_strict_mode_tightens_day_cap(repo: Repository) -> None:
    acts = [
        ScheduledActivity(start=time(9, 0), end=time(19, 30), activity_id="attr_al_fahidi"),
        ScheduledActivity(
            start=time(12, 30),
            end=time(13, 30),
            activity_id=repo.restaurants()[0].id,
            is_meal=True,
            meal_slot="lunch",
            kind="restaurant",
        ),
        ScheduledActivity(
            start=time(19, 0),
            end=time(20, 0),
            activity_id=repo.restaurants()[1].id,
            is_meal=True,
            meal_slot="dinner",
            kind="restaurant",
        ),
    ]
    # 9:00–19:30 is 10.5h — fails strict (10) but may pass normal (12).
    draft = _draft(repo, activities=acts)
    normal = run_rules(draft, repo, strict=False, only=["SCH-001"])
    strict = run_rules(draft, repo, strict=True, only=["SCH-001"])
    assert not any(i.rule_id == "SCH-001" for i in normal.issues)
    assert any(i.rule_id == "SCH-001" for i in strict.issues)
    assert any(i.severity is Severity.BLOCKER for i in strict.issues)
