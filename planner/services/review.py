"""Deterministic rule engine plus optional LLM critique (architecture §7)."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Literal

from langchain_core.language_models.chat_models import BaseChatModel
from pydantic import ConfigDict, Field, field_validator

from planner.config import NORMAL_DAY_HOURS_CAP, STRICT_DAY_HOURS_CAP, Settings, get_settings
from planner.data.repository import Repository
from planner.llm import StructuredCallError, get_chat_model, prompt_type_tag, structured_call
from planner.schemas.common import (
    CrowdLevel,
    CrowdTolerance,
    IssueCategory,
    SchemaModel,
    Severity,
    format_aed,
)
from planner.schemas.draft import DraftItinerary
from planner.schemas.logistics import DayPlan
from planner.schemas.places import Attraction
from planner.schemas.request import TripRequest
from planner.schemas.review import RULE_CATALOG, ReviewIssue, ReviewReport
from planner.services.research import (
    interest_match_score,
    normalize_interest,
    restaurant_interest_score,
)

CRITIQUE_PROMPT_TYPE = "review_critique"
CRITIQUE_RULE_ID = "LLM-001"

RuleFn = Callable[["RuleContext"], list[ReviewIssue]]


@dataclass
class RuleContext:
    draft: DraftItinerary
    repo: Repository
    settings: Settings
    strict: bool

    @property
    def request(self) -> TripRequest:
        return self.draft.request

    @property
    def days(self) -> list[DayPlan]:
        return self.draft.days


def _issue(
    rule_id: str,
    target: str,
    message: str,
    *,
    suggested_fix: str | None = None,
) -> ReviewIssue:
    spec = next(r for r in RULE_CATALOG if r.rule_id == rule_id)
    return ReviewIssue(
        rule_id=spec.rule_id,
        severity=spec.severity,
        category=spec.category,
        target=target,
        message=message,
        suggested_fix=suggested_fix,
    )


def day_span_hours(day: DayPlan) -> float:
    travel_hours = sum(leg.duration_minutes for leg in day.legs) / 60.0
    if not day.activities:
        return travel_hours
    starts = [a.start for a in day.activities]
    ends = [a.end for a in day.activities]
    first = min(starts)
    last = max(ends)
    base = datetime(2000, 1, 1, first.hour, first.minute)
    end = datetime(2000, 1, 1, last.hour, last.minute)
    if end < base:
        end += timedelta(days=1)
    activity_hours = (end - base).total_seconds() / 3600.0
    return max(activity_hours, activity_hours * 0.5 + travel_hours * 0.5)


def _activity_datetimes(day_date: date, start: time, end: time) -> tuple[datetime, datetime]:
    start_dt = datetime(day_date.year, day_date.month, day_date.day, start.hour, start.minute)
    end_dt = datetime(day_date.year, day_date.month, day_date.day, end.hour, end.minute)
    if end_dt <= start_dt:
        end_dt += timedelta(days=1)
    return start_dt, end_dt


def _lookup_attraction(repo: Repository, activity_id: str) -> Attraction | None:
    try:
        return repo.attraction(activity_id)
    except KeyError:
        return None


def rule_bud_001(ctx: RuleContext) -> list[ReviewIssue]:
    budget = ctx.draft.budget
    if budget is None:
        return [
            _issue(
                "BUD-001",
                "budget",
                "Budget breakdown is missing",
                suggested_fix="Run the budget service before review",
            )
        ]
    if budget.total <= ctx.request.budget_aed:
        return []
    return [
        _issue(
            "BUD-001",
            "budget.total",
            f"Total {budget.total} AED exceeds budget {ctx.request.budget_aed} AED",
            suggested_fix="Apply budget alternatives (cheaper hotel, free swaps, metro)",
        )
    ]


def rule_bud_002(ctx: RuleContext) -> list[ReviewIssue]:
    budget = ctx.draft.budget
    if budget is None or budget.total <= 0:
        return []
    # Buffer should be >= 5% of (total - buffer) roughly: buffer/total >= 5/105 ≈ 0.0476
    # Spec: buffer >= 5% of total. With buffer = pct * subtotal and total = subtotal + buffer,
    # buffer/total = pct/(1+pct). For pct=0.10 → ~0.091 >= 0.05. For pct=0.04 → fail.
    share = budget.buffer / budget.total
    if share >= Decimal("0.05"):
        return []
    return [
        _issue(
            "BUD-002",
            "budget.buffer",
            f"Buffer share {share} is below 5% of total",
            suggested_fix="Raise BUDGET_BUFFER_PCT to at least 0.05",
        )
    ]


def rule_sch_001(ctx: RuleContext) -> list[ReviewIssue]:
    cap = STRICT_DAY_HOURS_CAP if ctx.strict else NORMAL_DAY_HOURS_CAP
    issues: list[ReviewIssue] = []
    for day in ctx.days:
        hours = day_span_hours(day)
        if hours > cap:
            issues.append(
                _issue(
                    "SCH-001",
                    f"day:{day.day}",
                    f"Day {day.day} spans {hours:.1f}h (cap {cap}h)",
                    suggested_fix="Remove an activity or tighten clustering",
                )
            )
    return issues


def rule_sch_002(ctx: RuleContext) -> list[ReviewIssue]:
    issues: list[ReviewIssue] = []
    for day in ctx.days:
        for leg in day.legs:
            if leg.duration_minutes > 60:
                issues.append(
                    _issue(
                        "SCH-002",
                        f"leg:{leg.from_id}->{leg.to_id}",
                        f"Leg takes {leg.duration_minutes} minutes (> 60)",
                        suggested_fix="Recluster days or mark as a day trip",
                    )
                )
    return issues


def rule_sch_003(ctx: RuleContext) -> list[ReviewIssue]:
    issues: list[ReviewIssue] = []
    start = ctx.request.start_date or date(2026, 11, 2)
    for day in ctx.days:
        day_date = start + timedelta(days=day.day - 1)
        for activity in day.activities:
            if activity.is_meal:
                continue  # seed restaurants have no opening hours
            attraction = _lookup_attraction(ctx.repo, activity.activity_id)
            if attraction is None:
                continue
            start_dt, end_dt = _activity_datetimes(day_date, activity.start, activity.end)
            if not attraction.hours.covers(start_dt, end_dt):
                issues.append(
                    _issue(
                        "SCH-003",
                        activity.activity_id,
                        f"{attraction.name} scheduled outside opening hours",
                        suggested_fix="Resequence within published hours",
                    )
                )
    return issues


def rule_sch_004(ctx: RuleContext) -> list[ReviewIssue]:
    issues: list[ReviewIssue] = []
    for day in ctx.days:
        slots = {a.meal_slot for a in day.activities if a.is_meal}
        if "lunch" not in slots or "dinner" not in slots:
            issues.append(
                _issue(
                    "SCH-004",
                    f"day:{day.day}",
                    f"Day {day.day} missing lunch and/or dinner",
                    suggested_fix="Insert meal windows near activity clusters",
                )
            )
    return issues


def rule_sch_005(ctx: RuleContext) -> list[ReviewIssue]:
    issues: list[ReviewIssue] = []
    start = ctx.request.start_date or date(2026, 11, 2)
    hot_start = time(11, 0)
    hot_end = time(16, 0)
    for day in ctx.days:
        day_date = start + timedelta(days=day.day - 1)
        if day_date.month not in {5, 6, 7, 8, 9}:
            continue
        for activity in day.activities:
            if activity.is_meal:
                continue
            attraction = _lookup_attraction(ctx.repo, activity.activity_id)
            if attraction is None:
                continue
            if not (attraction.outdoor or attraction.category.lower() == "beach"):
                continue
            if activity.start < hot_end and activity.end > hot_start:
                issues.append(
                    _issue(
                        "SCH-005",
                        activity.activity_id,
                        f"Outdoor {attraction.name} overlaps 11:00–16:00 in a hot month",
                        suggested_fix="Move outdoor activities to morning or evening",
                    )
                )
    return issues


def rule_dup_001(ctx: RuleContext) -> list[ReviewIssue]:
    seen: set[str] = set()
    issues: list[ReviewIssue] = []
    for day in ctx.days:
        for activity in day.activities:
            if activity.is_meal:
                continue
            if activity.activity_id in seen:
                issues.append(
                    _issue(
                        "DUP-001",
                        activity.activity_id,
                        f"Attraction {activity.activity_id} appears more than once",
                        suggested_fix="Replace the duplicate with a spare candidate",
                    )
                )
            seen.add(activity.activity_id)
    return issues


def rule_prf_001(ctx: RuleContext) -> list[ReviewIssue]:
    issues: list[ReviewIssue] = []
    scheduled_attractions: list[Attraction] = []
    scheduled_restaurants = []
    for day in ctx.days:
        for activity in day.activities:
            if activity.is_meal:
                try:
                    scheduled_restaurants.append(ctx.repo.restaurant(activity.activity_id))
                except KeyError:
                    continue
            else:
                attraction = _lookup_attraction(ctx.repo, activity.activity_id)
                if attraction is not None:
                    scheduled_attractions.append(attraction)

    for interest in ctx.request.interests:
        key = normalize_interest(interest)
        if key in {"local food", "food"}:
            covered = any(
                restaurant_interest_score(r, [interest]) >= 0.7 for r in scheduled_restaurants
            )
        else:
            covered = any(interest_match_score(a, [interest]) > 0 for a in scheduled_attractions)
        if not covered:
            issues.append(
                _issue(
                    "PRF-001",
                    f"interest:{interest}",
                    f"Interest {interest!r} is not covered in the plan",
                    suggested_fix="Add a matching attraction or restaurant",
                )
            )
    return issues


def rule_prf_002(ctx: RuleContext) -> list[ReviewIssue]:
    if ctx.request.crowd_tolerance is not CrowdTolerance.LOW:
        return []
    issues: list[ReviewIssue] = []
    start = ctx.request.start_date or date(2026, 11, 2)
    for day in ctx.days:
        day_date = start + timedelta(days=day.day - 1)
        high_crowd: list[tuple[str, bool]] = []
        for activity in day.activities:
            if activity.is_meal:
                continue
            attraction = _lookup_attraction(ctx.repo, activity.activity_id)
            if attraction is None or attraction.crowd_level is not CrowdLevel.HIGH:
                continue
            start_dt, _ = _activity_datetimes(day_date, activity.start, activity.end)
            off_peak = not attraction.is_peak_at(start_dt)
            high_crowd.append((attraction.id, off_peak))
        if len(high_crowd) > 1:
            issues.append(
                _issue(
                    "PRF-002",
                    f"day:{day.day}",
                    f"Day {day.day} has {len(high_crowd)} high-crowd attractions",
                    suggested_fix="Keep at most one high-crowd stop per day",
                )
            )
        elif len(high_crowd) == 1 and not high_crowd[0][1]:
            issues.append(
                _issue(
                    "PRF-002",
                    high_crowd[0][0],
                    "High-crowd attraction scheduled during peak hours",
                    suggested_fix="Move it off-peak",
                )
            )
    return issues


def rule_prf_003(ctx: RuleContext) -> list[ReviewIssue]:
    if ctx.draft.hotel.tier == ctx.request.hotel_preference:
        return []
    return [
        _issue(
            "PRF-003",
            ctx.draft.hotel.id,
            (
                f"Hotel tier {ctx.draft.hotel.tier.value} does not match "
                f"preference {ctx.request.hotel_preference.value}"
            ),
            suggested_fix="Choose a hotel in the preferred tier or update preferences",
        )
    ]


def rule_mis_001(ctx: RuleContext) -> list[ReviewIssue]:
    issues: list[ReviewIssue] = []
    for day in ctx.days:
        for activity in day.activities:
            if activity.is_meal:
                try:
                    restaurant = ctx.repo.restaurant(activity.activity_id)
                except KeyError:
                    issues.append(
                        _issue(
                            "MIS-001",
                            activity.activity_id,
                            "Meal restaurant is missing from the dataset",
                        )
                    )
                    continue
                if restaurant.location is None:
                    issues.append(
                        _issue("MIS-001", activity.activity_id, "Restaurant missing location")
                    )
                continue

            attraction = _lookup_attraction(ctx.repo, activity.activity_id)
            if attraction is None:
                issues.append(
                    _issue(
                        "MIS-001",
                        activity.activity_id,
                        "Activity is missing from the dataset",
                    )
                )
                continue
            duration = (activity.end.hour * 60 + activity.end.minute) - (
                activity.start.hour * 60 + activity.start.minute
            )
            if duration <= 0:
                issues.append(
                    _issue("MIS-001", activity.activity_id, "Activity has invalid duration")
                )
            # Cost is present via entry_price (may be 0 for free sites).
            _ = attraction.entry_price.amount_aed
            _ = attraction.location
    return issues


def rule_scp_001(ctx: RuleContext) -> list[ReviewIssue]:
    issues: list[ReviewIssue] = []
    if not (1 <= ctx.request.num_days <= 7):
        issues.append(
            _issue(
                "SCP-001",
                "request.num_days",
                f"num_days={ctx.request.num_days} is outside 1–7",
            )
        )
    if normalize_interest(ctx.request.destination) != "dubai":
        issues.append(
            _issue(
                "SCP-001",
                "request.destination",
                f"destination {ctx.request.destination!r} is not Dubai",
            )
        )
    return issues


RULE_FUNCTIONS: dict[str, RuleFn] = {
    "BUD-001": rule_bud_001,
    "BUD-002": rule_bud_002,
    "SCH-001": rule_sch_001,
    "SCH-002": rule_sch_002,
    "SCH-003": rule_sch_003,
    "SCH-004": rule_sch_004,
    "SCH-005": rule_sch_005,
    "DUP-001": rule_dup_001,
    "PRF-001": rule_prf_001,
    "PRF-002": rule_prf_002,
    "PRF-003": rule_prf_003,
    "MIS-001": rule_mis_001,
    "SCP-001": rule_scp_001,
}


def run_rules(
    draft: DraftItinerary,
    repo: Repository,
    *,
    strict: bool = False,
    iteration: int = 0,
    settings: Settings | None = None,
    only: Sequence[str] | None = None,
) -> ReviewReport:
    """Run every deterministic rule and return a ReviewReport."""
    cfg = settings or get_settings()
    ctx = RuleContext(draft=draft, repo=repo, settings=cfg, strict=strict)
    issues: list[ReviewIssue] = []
    for spec in RULE_CATALOG:
        if only is not None and spec.rule_id not in only:
            continue
        fn = RULE_FUNCTIONS[spec.rule_id]
        issues.extend(fn(ctx))
    passed = not any(issue.severity is Severity.BLOCKER for issue in issues)
    return ReviewReport(passed=passed, issues=issues, iteration=iteration)


class CritiqueIssue(SchemaModel):
    """LLM critique issue. Severity is restricted so pass/fail stays rule-driven."""

    # Cloud models often add commentary fields; ignore them so review can finish.
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    severity: Literal["warning", "info"] = "warning"
    category: IssueCategory = IssueCategory.PREFERENCE
    target: str = Field(min_length=1)
    message: str = Field(min_length=1)
    suggested_fix: str | None = None

    @field_validator("severity", mode="before")
    @classmethod
    def no_blockers(cls, value: object) -> object:
        if isinstance(value, str) and value.strip().lower() == "blocker":
            return "warning"
        return value


class CritiqueResult(SchemaModel):
    """LLM critique payload. Extra keys (e.g. ``summary``) are ignored."""

    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    issues: list[CritiqueIssue] = Field(default_factory=list)


_CRITIQUE_SYSTEM = f"""You qualitatively review a Dubai itinerary for preference fit and variety.
{prompt_type_tag(CRITIQUE_PROMPT_TYPE)}

Hard rules:
- Return ONLY a JSON object with a single key "issues" (a list). No summary or other keys.
- Each issue must have: severity ("warning" or "info"), category, target, message.
- You may only emit severity "warning" or "info". Never "blocker".
- Do not invent places, prices, or durations.
- Focus on subjective fit: interests covered in spirit, crowd preference, variety across days.
- Keep messages concrete and actionable.
- Prefer an empty issues list when the plan already fits well.
"""


def _draft_brief(draft: DraftItinerary) -> str:
    lines = [
        f"Interests: {', '.join(draft.request.interests) or 'none'}",
        f"Crowd tolerance: {draft.request.crowd_tolerance.value}",
        f"Hotel preference: {draft.request.hotel_preference.value}",
        f"Hotel chosen: {draft.hotel.name} ({draft.hotel.tier.value})",
        f"Budget limit AED: {format_aed(draft.request.budget_aed)}",
    ]
    if draft.budget is not None:
        lines.append(f"Estimated total AED: {format_aed(draft.budget.total)}")
    for day in draft.days:
        acts = ", ".join(a.activity_id for a in day.activities)
        lines.append(f"Day {day.day} ({day.theme}): {acts}")
    return "\n".join(lines)


def critique_draft(
    draft: DraftItinerary,
    *,
    model: BaseChatModel | None = None,
    settings: Settings | None = None,
) -> list[ReviewIssue]:
    """LLM qualitative critique. Any blocker severity is coerced to warning."""
    cfg = settings or get_settings()
    chat = model or get_chat_model("review", cfg)
    result = structured_call(
        chat,
        CritiqueResult,
        f"Review this itinerary for preference fit and variety:\n\n{_draft_brief(draft)}",
        system=_CRITIQUE_SYSTEM,
    )
    issues: list[ReviewIssue] = []
    for item in result.issues:
        severity = Severity(item.severity)
        if severity is Severity.BLOCKER:
            severity = Severity.WARNING
        issues.append(
            ReviewIssue(
                rule_id=CRITIQUE_RULE_ID,
                severity=severity,
                category=item.category,
                target=item.target,
                message=item.message,
                suggested_fix=item.suggested_fix,
            )
        )
    return issues


def run_review(
    draft: DraftItinerary,
    repo: Repository,
    *,
    strict: bool = False,
    iteration: int = 0,
    settings: Settings | None = None,
    only: Sequence[str] | None = None,
    critique: bool = True,
    model: BaseChatModel | None = None,
) -> ReviewReport:
    """Deterministic rules first, then optional LLM critique (warning/info only)."""
    report = run_rules(
        draft,
        repo,
        strict=strict,
        iteration=iteration,
        settings=settings,
        only=only,
    )
    if not critique:
        return report
    try:
        extra = critique_draft(draft, model=model, settings=settings)
    except StructuredCallError:
        # Critique is advisory; deterministic rules already decided pass/fail.
        # Do not fail the whole planner run when the LLM output is malformed.
        return report
    # Drop any blocker that somehow slipped past schema coercion.
    safe_extra = [i for i in extra if i.severity is not Severity.BLOCKER]
    issues = list(report.issues) + safe_extra
    passed = not any(issue.severity is Severity.BLOCKER for issue in issues)
    return ReviewReport(passed=passed, issues=issues, iteration=iteration)
