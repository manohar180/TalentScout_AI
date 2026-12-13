"""Validated inputs, structured model replies, and the evidence-backed export contract."""

from datetime import datetime
from statistics import mean
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from .pay import pay_label

BAND_MINIMUM = 5
DISPLAY_MINIMUM = 3


def quartiles(values):
    ordered = sorted(values)
    if not ordered:
        return None, None, None

    def at(fraction):
        h = (len(ordered) - 1) * fraction
        i = int(h)
        return ordered[i] + (h - i) * (ordered[min(i + 1, len(ordered) - 1)] - ordered[i])

    return at(0.25), at(0.5), at(0.75)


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
    pay_excerpt: str = ""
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
    limitation: str = ""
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


class AdvertisedPay(Model):
    employer: str
    low: float | None = Field(gt=0)
    high: float | None = Field(gt=0)
    currency: str
    period: Period | None
    display: str = ""

    @model_validator(mode="after")
    def format_pay(self):
        self.display = pay_label(self.low, self.high, self.currency, self.period)
        if not self.display:
            raise ValueError("Missing or invalid advertised range")
        return self


class CompensationMetrics(Model):
    market_currency: str | None = None
    requested_currency: str | None = None
    currency_note: str = ""
    observations: dict[str, AdvertisedPay] = Field(default_factory=dict)
    display: dict[str, str] = Field(default_factory=dict)
    currency: str | None
    period: Period | None
    disclosed_ids: list[str]
    exclusions: dict[str, list[str]] = Field(default_factory=dict)
    pay_evidence: dict[str, str] = Field(default_factory=dict)
    unknown_prediction_ids: list[str] = Field(default_factory=list)
    predicted_ids: list[str] = Field(default_factory=list)
    basis: str = ""
    annualised_ids: list[str] = Field(default_factory=list)
    midpoints: dict[str, float]
    disclosure_rate: float
    comparable_coverage: float
    mean: float | None = None
    minimum: float | None = None
    maximum: float | None = None
    count: int = 0
    unavailable_reason: str | None = None
    q25: float | None
    median: float | None
    q75: float | None

    @model_validator(mode="after")
    def presentation(self):
        if set(self.observations) - set(self.disclosed_ids):
            raise ValueError("Advertised pay must reference a disclosed posting")
        values = self.midpoints.values()
        stats = {
            "count": len(values),
            "mean": mean(values) if values else None,
            "minimum": min(values, default=None),
            "maximum": max(values, default=None),
        }
        for field, actual in stats.items():
            if field in self.model_fields_set and getattr(self, field) != actual:
                raise ValueError(f"Inconsistent salary {field}")
            setattr(self, field, actual)
        self.unavailable_reason = (
            None
            if values
            else (
                "No disclosed amounts share a verified currency and pay period."
                if self.disclosed_ids
                else "No advertised pay was verified."
            )
        )
        self.display = {}
        if values:
            if not self.currency or not self.period or any(v <= 0 for v in values):
                raise ValueError("Invalid comparable pay")
            self.display["observed"] = pay_label(
                self.minimum, self.maximum, self.currency, self.period
            )
        if len(self.midpoints) >= DISPLAY_MINIMUM:
            self.display["middle"] = pay_label(self.q25, self.q75, self.currency, self.period)
            for name in ("q25", "median", "q75", "mean", "minimum", "maximum"):
                value = getattr(self, name)
                self.display[name] = pay_label(value, value, self.currency, self.period)
        if len(self.midpoints) >= BAND_MINIMUM:
            self.display["band"] = pay_label(self.q25, self.q75, self.currency, self.period)
        return self


class MarketMetrics(Model):
    relevant_ids: list[str]
    analysed: int
    unknown: int
    age_groups: dict[str, list[str]]
    employers: dict[str, list[str]]
    description_ids: list[str]
    title_skills: dict[str, list[str]] = Field(default_factory=dict)
    skill_evidence: dict[str, dict[str, str]] = Field(default_factory=dict)
    skills: dict[str, list[str]]
    qualifications: dict[str, list[str]] = Field(default_factory=dict)
    titles: dict[str, list[str]]
    compensation: CompensationMetrics


class Recommendation(Model):
    title: str
    title_reason: str = ""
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
    plan: SearchPlan | None = None
    model_analysed: int | None = None
    deterministic_ids: list[str] = Field(default_factory=list)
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
        if self.notes.model_analysed is not None and (
            self.notes.model_analysed + len(self.notes.deterministic_ids) != self.notes.analysed
            or len(set(self.notes.deterministic_ids)) != len(self.notes.deterministic_ids)
            or set(self.notes.deterministic_ids) - ids
        ):
            raise ValueError("Inconsistent model and rule-only counts")
        groups = [
            *self.metrics.age_groups.values(),
            *self.metrics.employers.values(),
            *self.metrics.skills.values(),
            *self.metrics.title_skills.values(),
            *self.metrics.qualifications.values(),
            pay.predicted_ids,
            pay.unknown_prediction_ids,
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
        groups_by_key = {
            "concentration": [
                pid for group in list(self.metrics.employers.values())[:3] for pid in group
            ],
            "demand": list(self.metrics.relevant_ids),
            "salary": list(pay.midpoints),
            "recent": self.metrics.age_groups.get("Under 7 days", []),
        }
        for category, groups in (
            ("skill", self.metrics.skills),
            ("employer", self.metrics.employers),
        ):
            groups_by_key.update(
                {f"{category}.{index}": group for index, group in enumerate(groups.values())}
            )
        for item in self.insights:
            if item.metric_id not in groups_by_key or set(item.ids) != set(
                groups_by_key[item.metric_id]
            ):
                raise ValueError("Finding lacks matching source evidence")
            total = (
                self.notes.unique
                if item.metric_id == "demand"
                else len(self.metrics.description_ids)
                if item.metric_id.startswith("skill.")
                else len(ids)
            )
            if item.denominator != total:
                raise ValueError("Incorrect evidence denominator")
        if quartiles(pay.midpoints.values()) != (pay.q25, pay.median, pay.q75):
            raise ValueError("Incorrect midpoint quartiles")
        if "skill_evidence" in self.metrics.model_fields_set and {
            k: set(v) for k, v in self.metrics.skill_evidence.items()
        } != {k: set(v) for k, v in self.metrics.skills.items()}:
            raise ValueError("Missing skill evidence")
        if set(pay.pay_evidence) - set(pay.disclosed_ids) or set(pay.unknown_prediction_ids) & set(
            pay.disclosed_ids
        ):
            raise ValueError("Invalid salary evidence")
        expected = (pay.q25, pay.q75) if len(pay.midpoints) >= BAND_MINIMUM else None
        if self.recommendation.salary_band != expected:
            raise ValueError("Salary recommendation does not match observations")
        if not len(ids) <= self.notes.analysed == self.metrics.analysed <= self.notes.unique:
            raise ValueError("Inconsistent run counts")
        return self
