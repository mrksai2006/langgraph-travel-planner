"""Review issues, the review report, and the rule catalog from architecture §7."""

from typing import NamedTuple, Self

from pydantic import Field, model_validator

from planner.schemas.common import IssueCategory, SchemaModel, Severity

_RULE_ID = r"^[A-Z]{2,4}-\d{3}$"


class ReviewIssue(SchemaModel):
    rule_id: str = Field(pattern=_RULE_ID)
    severity: Severity
    category: IssueCategory
    target: str = Field(min_length=1)
    message: str = Field(min_length=1)
    suggested_fix: str | None = None

    @model_validator(mode="after")
    def fix_not_blank(self) -> Self:
        if self.suggested_fix is not None and not self.suggested_fix.strip():
            raise ValueError("suggested_fix must not be blank")
        return self


class ReviewReport(SchemaModel):
    """``passed`` is false when any issue is a blocker. Warnings alone do not fail the plan."""

    passed: bool
    issues: list[ReviewIssue] = Field(default_factory=list)
    iteration: int = Field(ge=0)

    @model_validator(mode="after")
    def passed_matches_blockers(self) -> Self:
        has_blocker = any(issue.severity is Severity.BLOCKER for issue in self.issues)
        if self.passed and has_blocker:
            raise ValueError("passed cannot be true when a blocker issue is present")
        return self


class RuleSpec(NamedTuple):
    rule_id: str
    category: IssueCategory
    severity: Severity
    check: str


# The deterministic rules. Phase 4 implements one function per row.
RULE_CATALOG: tuple[RuleSpec, ...] = (
    RuleSpec(
        "BUD-001", IssueCategory.BUDGET, Severity.BLOCKER, "budget.total <= request.budget_aed"
    ),
    RuleSpec("BUD-002", IssueCategory.BUDGET, Severity.WARNING, "buffer >= 5% of total"),
    RuleSpec(
        "SCH-001",
        IssueCategory.SCHEDULE,
        Severity.BLOCKER,
        "each day's activities and travel <= 12 hours",
    ),
    RuleSpec(
        "SCH-002",
        IssueCategory.SCHEDULE,
        Severity.WARNING,
        "no single leg > 60 minutes unless it is a day trip",
    ),
    RuleSpec(
        "SCH-003",
        IssueCategory.SCHEDULE,
        Severity.BLOCKER,
        "every activity falls within its opening hours",
    ),
    RuleSpec(
        "SCH-004",
        IssueCategory.SCHEDULE,
        Severity.WARNING,
        "lunch and dinner slots present each day",
    ),
    RuleSpec(
        "SCH-005",
        IssueCategory.SCHEDULE,
        Severity.WARNING,
        "outdoor activities avoid 11:00-16:00 in May-September",
    ),
    RuleSpec(
        "DUP-001",
        IssueCategory.DUPLICATE,
        Severity.BLOCKER,
        "no attraction appears twice",
    ),
    RuleSpec(
        "PRF-001",
        IssueCategory.PREFERENCE,
        Severity.BLOCKER,
        "each stated interest is covered at least once",
    ),
    RuleSpec(
        "PRF-002",
        IssueCategory.PREFERENCE,
        Severity.WARNING,
        "low crowd tolerance allows at most one high-crowd attraction per day, off-peak",
    ),
    RuleSpec(
        "PRF-003",
        IssueCategory.PREFERENCE,
        Severity.WARNING,
        "hotel tier matches the preference",
    ),
    RuleSpec(
        "MIS-001",
        IssueCategory.MISSING_INFO,
        Severity.BLOCKER,
        "every activity has a location, duration, and cost",
    ),
    RuleSpec(
        "SCP-001",
        IssueCategory.SCOPE,
        Severity.BLOCKER,
        "1 <= days <= 7 and the destination is Dubai",
    ),
)
