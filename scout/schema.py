"""Validated inputs, structured model replies, and the evidence-backed export contract."""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
Confidence = Literal["High", "Medium", "Low"]
Period = Literal["year", "month", "week", "day", "hour"]
Geography = Literal["locality", "region", "country"]
Status = Literal[
    "running",
    "needs_input",
    "unsupported_country",
    "cancelled",
    "no_results",
    "provider_unavailable",
    "analysis_failed",
    "completed",
    "completed_with_limitations",
]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class HiringRequest(Model):
    role: Text | None
    location: Text | None
    country: str | None
    geography: Geography = "locality"
    max_age_days: int | None = Field(default=None, ge=1, le=3650)
    constraints: list[Text] = Field(default_factory=list, max_length=12)
    currency: str | None = None
    assumptions: list[Text] = Field(default_factory=list, max_length=6)
    questions: list[Text] = Field(default_factory=list, max_length=3)


class Exchange(Model):
    questions: list[str]
    answer: str


class Titles(Model):
    equivalents: list[Text] = Field(max_length=4)


class SearchPlan(Model):
    titles: list[Text] = Field(min_length=1, max_length=5)
    target: int = Field(ge=1, le=300)
    days: int = Field(ge=1, le=60)


class SearchQuery(Model):
    title: Text
    location: Text
    geography: Geography = "locality"
    country: Annotated[str, StringConstraints(pattern="^[a-z]{2}$")]
    days: int = Field(ge=1, le=60)


class JobPosting(Model):
    id: str
    title: str
    employer: str = ""
    location: str = ""
    description: str = ""
    created: datetime | None = None
    url: str = ""
    contract: str = ""
    basis: str = ""
    pay_issue: str | None = None
    predicted: bool | None = None
    disclosed: bool = False
    pay_low: float | None = None
    pay_high: float | None = None
    currency: str | None = None
    period: Period | None = None


class SkillEvidence(Model):
    term: Text
    excerpt: Annotated[str, StringConstraints(min_length=1, max_length=240)]
    kind: Literal[
        "skill",
        "technical",
        "professional",
        "tool",
        "interpersonal",
        "qualification",
        "licence",
        "certification",
        "experience",
        "responsibility",
    ]


class PostingAnalysis(Model):
    id: str
    relevance: Literal["relevant", "irrelevant", "unknown"]
    match: Literal["direct", "equivalent"] | None = None
    evidence: list[Text] = Field(default_factory=list, max_length=2)
    reason: Text
    skills: list[SkillEvidence] = Field(max_length=12)


class Batch(Model):
    results: list[PostingAnalysis]


class Selection(Model):
    metric_ids: list[str] = Field(min_length=1, max_length=5)


class Insight(Model):
    metric_id: str
    finding: str
    confidence: Confidence
    ids: list[str]
    supporting_count: int = Field(ge=0)
    denominator: int = Field(ge=0)

    @model_validator(mode="after")
    def check_counts(self):
        if (
            self.supporting_count != len(self.ids)
            or len(set(self.ids)) != len(self.ids)
            or len(self.ids) > self.denominator
        ):
            raise ValueError("Invalid supporting count")
        return self


class CompensationMetrics(Model):
    currency: str | None
    period: Period | None
    disclosed_ids: list[str]
    exclusions: dict[str, list[str]] = Field(default_factory=dict)
    predicted_ids: list[str] = Field(default_factory=list)
    basis: str = ""
    annualised_ids: list[str] = Field(default_factory=list)
    midpoints: dict[str, float]
    disclosure_rate: float
    comparable_coverage: float
    q25: float | None
    median: float | None
    q75: float | None


class MarketMetrics(Model):
    relevant_ids: list[str]
    analysed: int
    unknown: int
    age_groups: dict[str, list[str]]
    employers: dict[str, list[str]]
    description_ids: list[str]
    skills: dict[str, list[str]]
    qualifications: dict[str, list[str]] = Field(default_factory=dict)
    titles: dict[str, list[str]]
    compensation: CompensationMetrics


class Recommendation(Model):
    title: str
    salary_band: tuple[float, float] | None
    salary_reason: str
    skills: list[str]
    skills_reason: str = ""


class HiringOutlook(Model):
    category: Literal["Favourable", "Competitive", "Hard to fill"]
    reason: str
    confidence: Confidence


class SearchLog(Model):
    query: SearchQuery
    round: int
    page: int
    matches: int | None
    retrieved: int
    valid: int
    added: int
    error: str | None = None


class RunNotes(Model):
    original: str
    exchanges: list[Exchange]
    assumptions: list[str]
    searches: list[SearchLog]
    warnings: list[str]
    unique: int
    analysed: int


class MarketBrief(Model):
    role: str
    location: str
    as_of: datetime
    summary: str
    insights: list[Insight]
    recommendation: Recommendation
    outlook: HiringOutlook
    metrics: MarketMetrics
    notes: RunNotes
    source: str = "The Adzuna API"
    source_url: str = "https://www.adzuna.co.uk/"

    @model_validator(mode="after")
    def verify(self):
        ids = set(self.metrics.relevant_ids)
        pay = self.metrics.compensation
        groups = [
            *self.metrics.age_groups.values(),
            *self.metrics.employers.values(),
            *self.metrics.skills.values(),
            *self.metrics.qualifications.values(),
            pay.predicted_ids,
            *self.metrics.titles.values(),
            self.metrics.description_ids,
            pay.disclosed_ids,
        ]
        if any(set(group) - ids or len(group) != len(set(group)) for group in groups):
            raise ValueError("A metric references duplicate or unknown evidence")
        if len(ids) != len(self.metrics.relevant_ids) or not ids:
            raise ValueError("A completed report requires a nonempty unique sample")
        ages = [pid for group in self.metrics.age_groups.values() for pid in group]
        if set(ages) != ids or len(ages) != len(ids):
            raise ValueError("Age buckets must partition the relevant sample")
        if (
            set(pay.midpoints) - set(pay.disclosed_ids)
            or pay.disclosure_rate != len(pay.disclosed_ids) / len(ids)
            or pay.comparable_coverage != len(pay.midpoints) / len(ids)
        ):
            raise ValueError("Inconsistent pay coverage")
        if any(set(i.ids) - ids for i in self.insights) or set(pay.midpoints) - ids:
            raise ValueError("Unknown evidence ID")
        excluded = [pid for group in pay.exclusions.values() for pid in group]
        if "exclusions" in pay.model_fields_set and (
            sorted(excluded + list(pay.midpoints)) != sorted(pay.disclosed_ids)
            or set(pay.predicted_ids) & set(pay.disclosed_ids)
            or set(pay.annualised_ids) - set(pay.midpoints)
        ):
            raise ValueError("Pay exclusions do not reconcile")
        for item in self.insights:
            total = (
                self.notes.unique
                if item.metric_id == "demand"
                else len(self.metrics.description_ids)
                if item.metric_id.startswith("skill.")
                else len(ids)
            )
            if item.denominator != total:
                raise ValueError("Incorrect evidence denominator")
        expected = (pay.q25, pay.q75) if len(pay.midpoints) >= 5 else None
        if self.recommendation.salary_band != expected:
            raise ValueError("Salary recommendation does not match observations")
        if not len(ids) <= self.notes.analysed == self.metrics.analysed <= self.notes.unique:
            raise ValueError("Inconsistent run counts")
        return self
