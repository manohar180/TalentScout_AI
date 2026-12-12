"""Evidence sets are built from individual advertisements after relevance filtering."""

import re
from collections import defaultdict
from collections.abc import Collection
from datetime import datetime, timedelta
from math import ceil, floor

from .schema import CompensationMetrics, JobPosting, MarketMetrics, PostingAnalysis, SkillEvidence

ALIASES = {
    "postgres": "PostgreSQL",
    "postgresql": "PostgreSQL",
    "ms excel": "Microsoft Excel",
    "microsoft excel": "Microsoft Excel",
    "cpr": "CPR",
    "cardiopulmonary resuscitation": "CPR",
    "cdl-a": "Class A CDL",
    "class a cdl": "Class A CDL",
}


def folded(text: str) -> str:
    return " ".join(text.casefold().split())


def scoped_analyses(state: dict) -> tuple[dict, list[str]]:
    """Recheck scope against the latest approved window, including earlier pages."""
    cutoff = datetime.fromisoformat(state["as_of"]) - timedelta(
        days=max(log["query"]["days"] for log in state["logs"] if not log["error"])
    )
    request = state["request"]
    location = folded(request["location"]).split(",")[0]
    results = dict(state["analyses"])
    warnings = set()
    for pid, analysis in results.items():
        if analysis["relevance"] != "relevant":
            continue
        p = state["postings"][pid]
        if p["created"] and datetime.fromisoformat(p["created"]) < cutoff:
            reason = "Excluded advertisements older than the approved search window."
            relevance = "irrelevant"
        elif (
            request["geography"] == "locality"
            and re.search(r"\bremote\b", folded(p["title"]))
            and location not in folded(p["location"] + " " + p["description"])
            and not any("remote" in folded(c) for c in request["constraints"])
        ):
            reason = "Remote advertisements without clear evidence of the requested locality were marked uncertain."
            relevance = "unknown"
        else:
            continue
        results[pid] = {**analysis, "relevance": relevance, "reason": reason}
        warnings.add(reason)
    return results, sorted(warnings)


def verified_skills(skills: list[SkillEvidence], description: str) -> list[SkillEvidence]:
    desc = folded(description)
    accepted = []
    for item in skills:
        excerpt, term = folded(item.excerpt), folded(item.term)
        # Boundaries include language punctuation so C, C++ and C# stay distinct.
        match = rf"(?<![\w+#]){re.escape(term)}(?![\w+#])"
        if excerpt in desc and re.search(match, excerpt) and re.search(match, desc):
            accepted.append(item)
    return accepted


def ranked(groups):
    return dict(sorted(groups.items(), key=lambda pair: (-len(pair[1]), pair[0].casefold())))


def quantile(values: Collection[float], q: float) -> float | None:
    if not values:
        return None
    x = sorted(values)
    h = (len(x) - 1) * q
    return x[floor(h)] + (h - floor(h)) * (x[ceil(h)] - x[floor(h)])


def compensation(postings: list[JobPosting], currency: str | None) -> CompensationMetrics:
    groups = defaultdict(dict)
    disclosed = []
    for p in postings:
        if not p.disclosed or p.predicted is True:
            continue
        disclosed.append(p.id)
        if (
            p.currency
            and p.period
            and p.pay_low
            and p.pay_high
            and 0 < p.pay_low <= p.pay_high
            and (not currency or currency.upper() == p.currency)
        ):
            groups[p.currency, p.period][p.id] = p.pay_low / 2 + p.pay_high / 2
    unit = min(groups, key=lambda k: (-len(groups[k]), k)) if groups else (currency, None)
    points = groups.get(unit, {})
    n = len(postings)
    return CompensationMetrics(
        currency=unit[0],
        period=unit[1],
        disclosed_ids=disclosed,
        midpoints=points,
        disclosure_rate=len(disclosed) / n if n else 0,
        comparable_coverage=len(points) / n if n else 0,
        q25=quantile(points.values(), 0.25),
        median=quantile(points.values(), 0.5),
        q75=quantile(points.values(), 0.75),
    )


def aggregate(
    postings: dict, analyses: dict, as_of: str, currency: str | None = None
) -> MarketMetrics:
    when = datetime.fromisoformat(as_of)
    employers, titles, skills = defaultdict(list), defaultdict(list), defaultdict(list)
    labels = {}
    ages = {k: [] for k in ("Under 7 days", "7–29 days", "30+ days", "Unknown or future")}
    relevant, descriptions = [], []
    unknown = 0
    for pid, raw in sorted(analyses.items()):
        a = PostingAnalysis.model_validate(raw)
        if a.relevance != "relevant":
            unknown += a.relevance == "unknown"
            continue
        p = JobPosting.model_validate(postings[pid])
        relevant.append(p)
        for kind, value, target in (
            ("title", p.title, titles),
            ("employer", p.employer, employers),
        ):
            if value and folded(value) not in {"unknown", "confidential", "undisclosed", "n/a"}:
                target[labels.setdefault((kind, folded(value)), value)].append(pid)
        days = (when - p.created).days if p.created else -1
        group = (
            "Unknown or future"
            if days < 0
            else "Under 7 days"
            if days < 7
            else "7–29 days"
            if days < 30
            else "30+ days"
        )
        ages[group].append(pid)
        if p.description.strip():
            descriptions.append(pid)
            names = set()
            for item in a.skills:
                name = ALIASES.get(folded(item.term), item.term)
                names.add(labels.setdefault(("skill", folded(name)), name))
            for name in sorted(names):
                skills[name].append(pid)
    return MarketMetrics(
        relevant_ids=[p.id for p in relevant],
        analysed=len(analyses),
        unknown=unknown,
        age_groups=ages,
        employers=ranked(employers),
        titles=ranked(titles),
        skills=ranked(skills),
        description_ids=descriptions,
        compensation=compensation(relevant, currency),
    )
