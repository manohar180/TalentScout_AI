"""Evidence sets are built from individual advertisements after relevance filtering."""

import re
from collections import defaultdict
from collections.abc import Collection
from datetime import datetime, timedelta
from math import ceil, floor

from .schema import CompensationMetrics, JobPosting, MarketMetrics, PostingAnalysis, SkillEvidence

ALIASES = {
    **{
        x.casefold(): x
        for x in (
            "JavaScript",
            "AWS",
            "GCP",
            "React Native",
            "React",
            "Java",
            "SQL",
            "NoSQL",
            "C",
            "C++",
            "C#",
            "Python",
        )
    },
    "js": "JavaScript",
    "amazon web services": "AWS",
    "google cloud platform": "GCP",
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


def verify_match(a: PostingAnalysis, role: str, row: dict) -> PostingAnalysis:
    if a.relevance != "relevant":
        return a.model_copy(update={"match": None, "evidence": []})
    if a.match != "equivalent" and re.search(
        rf"(?<![\w+#]){re.escape(folded(role))}(?![\w+#])", folded(row["title"])
    ):
        return a.model_copy(update={"match": "direct", "evidence": []})
    quotes = [folded(q) for q in a.evidence]
    if (
        a.match == "equivalent"
        and len(quotes) == 2
        and all(len(q.split()) >= 3 and q in folded(row["description"]) for q in quotes)
        and not any(x in y for x, y in (quotes, quotes[::-1]))
    ):
        return a
    return a.model_copy(
        update={
            "match": None,
            "evidence": [],
            "relevance": "unknown",
            "reason": "The title differs and the snippet does not verify two distinct matching duties.",
        }
    )


def kind_of(item: SkillEvidence):
    t = folded(item.term)
    if re.search(
        r"\b(degree|diploma|bachelor|master['’]?s|ph\.?d|b\.?sc|m\.?sc|graduate|high school)\b", t
    ):
        return "qualification"
    if re.search(r"\b(licen[cs]e|cdl)\b", t):
        return "licence"
    if re.search(r"\b(certification|certified|certificate)\b", t):
        return "certification"
    if re.search(r"\b(years?|yrs?|months?|experience (with|in|of))\b", t):
        return "experience"
    if item.kind in {"qualification", "certification", "licence", "experience", "responsibility"}:
        return item.kind
    if (
        len(t) > 80
        or len(t.split()) > 9
        or re.search(
            r"[;!?]|,\s|[.]\s|\b(responsible|must|will|required|preferred|you|we|ability to|duties include)\b"
            r"|^(design|build|own|manage|provide|develop|deliver|ensure|create|maintain|lead|support|work|collaborate|drive|perform|implement|coordinate|assist|oversee|monitor|conduct)\s+(?!thinking\b|management\b|planning\b|generation\b|systems?\b|tools?\b|patterns?\b)",
            t,
        )
    ):
        return "responsibility"
    return item.kind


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
        if term == "react":
            match += r"(?!\s+native\b)"
        if excerpt in desc and re.search(match, excerpt) and re.search(match, desc):
            accepted.append(item.model_copy(update={"kind": kind_of(item)}))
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
    disclosed, predicted, converted = [], [], []
    excluded = defaultdict(list)
    for p in postings:
        if p.predicted is True:
            predicted.append(p.id)
            continue
        if not p.disclosed:
            continue
        disclosed.append(p.id)
        reason = p.pay_issue
        if not reason:
            if not p.period:
                reason = "Pay period unavailable"
            elif not p.currency:
                reason = "Currency unavailable"
            elif not p.pay_low or not p.pay_high:
                reason = "Incomplete range"
            elif p.pay_low <= 0 or p.pay_high < p.pay_low:
                reason = "Invalid range"
            elif currency and currency.upper() != p.currency:
                reason = "Incompatible currency"
        if reason:
            excluded[reason].append(p.id)
            continue
        period = p.period
        point = p.pay_low / 2 + p.pay_high / 2
        if period == "month":
            point *= 12
            period = "year"
            converted.append(p.id)
        basis = folded(p.basis.replace("_", " ").replace("-", " ")) or "unspecified"
        groups[p.currency, period, basis][p.id] = point
    unit = min(groups, key=lambda k: (-len(groups[k]), k)) if groups else (currency, None, "")
    points = groups.get(unit, {})
    for key, group in groups.items():
        if key != unit:
            reason = (
                "Incompatible currency"
                if key[0] != unit[0]
                else "Different pay period"
                if key[1] != unit[1]
                else "Different employment basis"
            )
            excluded[reason].extend(group)
    n = len(postings)
    return CompensationMetrics(
        currency=unit[0],
        period=unit[1],
        disclosed_ids=disclosed,
        midpoints=points,
        exclusions=dict(excluded),
        predicted_ids=predicted,
        basis=unit[2],
        annualised_ids=[pid for pid in converted if pid in points],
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
    qualifications = defaultdict(list)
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
            extras = set()
            for item in verified_skills(a.skills, p.description):
                name = ALIASES.get(folded(item.term), item.term)
                if item.kind == "responsibility":
                    continue
                if item.kind in {"qualification", "licence", "certification", "experience"}:
                    label = {
                        "qualification": "Education",
                        "licence": "Licence",
                        "experience": "Experience",
                        "certification": "Certification",
                    }[item.kind]
                    extras.add(labels.setdefault((label, folded(name)), f"{label} · {name}"))
                    continue
                names.add(labels.setdefault(("skill", folded(name)), name))
            for name in sorted(extras):
                qualifications[name].append(pid)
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
        qualifications=ranked(qualifications),
        description_ids=descriptions,
        compensation=compensation(relevant, currency),
    )
