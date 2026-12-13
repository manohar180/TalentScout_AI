"""Evidence sets are built from individual advertisements after relevance filtering."""

import re
from collections import defaultdict
from datetime import datetime, timedelta

from .normalise import LOCAL_CURRENCY
from .schema import (
    AdvertisedPay,
    CompensationMetrics,
    JobPosting,
    MarketMetrics,
    PostingAnalysis,
    SkillEvidence,
    quartiles,
)

ALIASES = {
    "nosql": "NoSQL",
    "js": "JavaScript",
    "nodejs": "Node.js",
    "reactjs": "React",
    "react.js": "React",
    "k8s": "Kubernetes",
    "springboot": "Spring Boot",
    "spring boot": "Spring Boot",
    "powerbi": "Power BI",
    "ci-cd": "CI/CD",
    "ci/cd": "CI/CD",
    **{name: "REST API" for name in ("rest api", "rest apis", "restful api", "restful apis")},
    "amazon web services": "AWS",
    "google cloud platform": "GCP",
    "postgres": "PostgreSQL",
    "ms excel": "Microsoft Excel",
    "cardiopulmonary resuscitation": "CPR",
    "cdl-a": "Class A CDL",
    "class a cdl": "Class A CDL",
}


KNOWN = """SQL|PostgreSQL|MySQL|Python|R|Go|Microsoft Excel|Power BI|Tableau|Looker|Microsoft Power Query|DAX|Java|JavaScript|TypeScript|React Native|React|Node.js|C++|C#|C|AWS|Azure|GCP|Docker|Kubernetes|Git|Apache Spark|PySpark|Apache Airflow|dbt|AutoCAD|SolidWorks|CATIA|GD&T|HVAC|MATLAB|CAD|Finite Element Analysis|Revit|ANSYS|CPR|Patient assessment|Financial reporting|Account reconciliation|Salesforce|Inventory management|Route planning|Patient care|Medication administration|Triage|Budgeting|Financial modelling|Forecasting|Quality control|Supply chain management|Dispatching""".split(
    "|"
)
ALIASES.update({k.casefold(): k for k in KNOWN})
ALIASES.update(
    {
        "geometric dimensioning & tolerance": "GD&T",
        "geometric dimensioning and tolerancing": "GD&T",
        "geometric dimensioning & tolerancing": "GD&T",
        "excel": "Microsoft Excel",
        "fea": "Finite Element Analysis",
        "power query": "Microsoft Power Query",
        "spark": "Apache Spark",
        "golang": "Go",
        "r programming": "R",
        "data analytics": "Data Analysis",
        "data analysis": "Data Analysis",
    }
)
TITLE_TECH = {
    "SQL",
    "PostgreSQL",
    "MySQL",
    "Java",
    "JavaScript",
    "Python",
    "React",
    "Node.js",
    "AWS",
    "Kubernetes",
    "Power BI",
    "Spring Boot",
    "C++",
    "C#",
    "AutoCAD",
    "SolidWorks",
    "Revit",
    "Tableau",
    "Azure",
}
LEXICON = re.compile(
    r"(?<![\w+#])(?:"
    + "|".join(
        re.escape(k).replace(r"\ ", r"\s+")
        for k in sorted(ALIASES, key=len, reverse=True)
        if "cdl" not in k
    )
    + r")(?![\w+#])",
    re.I,
)


def folded(text: str) -> str:
    return " ".join(text.casefold().split())


def canonical(text):
    return re.sub(r"\bbangalore\b", "bengaluru", folded(text))


def occupation(title):
    title = re.sub(r"\bsr\b\.?", "senior", folded(title))
    title = re.sub(r"\bjr\b\.?", "junior", title)
    title = re.sub(r"\bsoftware developer\b", "software engineer", title)
    title = re.sub(r"[\s,–—-]+", " ", title).strip()
    return re.sub(r"^(.+) (senior|junior)$", r"\2 \1", title)


def local_title_match(request, p, reason):
    """Recover only a missing-duty decision with independently verified scope."""
    if request.get("constraints") or request.get("geography") != "locality":
        return False
    role, title = occupation(request["role"]), occupation(p["title"])
    city = canonical(request["location"].split(",")[0])
    return (
        bool(city)
        and city in {canonical(x) for x in p["location"].split(",")}
        and (
            title == role
            or title in {"senior " + role, "junior " + role}
            and not role.startswith(("senior ", "junior "))
        )
        and not re.search(
            r"\b(remote|relocation|internship|work from home)\b", p["description"], re.I
        )
        and re.search(
            r"dut(y|ies)|description|snippet|company (overview|information)|responsibilities",
            reason,
            re.I,
        )
        and not re.search(
            r"conflict|mismatch|different (?:occupation|role|city)|contradict|seniority|duplicate|unrelated|out of scope|inconsistent",
            reason,
            re.I,
        )
    )


def verify_match(a: PostingAnalysis, role: str, row: dict) -> PostingAnalysis:
    if a.relevance != "relevant":
        return a.model_copy(update={"match": None, "evidence": []})
    target, title = occupation(role), occupation(row["title"])
    level = re.match(r"(senior|junior|principal|staff|lead)\b", target)
    if (
        level
        and re.search(r"\b(junior|senior|intern|entry level|principal|staff|lead)\b", title)
        and level[1] not in title.split()
    ):
        return a.model_copy(
            update=dict(
                relevance="irrelevant",
                match=None,
                evidence=[],
                reason="Conflicting seniority in title.",
            )
        )
    if (
        level
        and re.search(r"\b[ivx]+\b$", title)
        and level[1] not in title.split()
        and not re.search(rf"\b{level[1]}\b", row["description"], re.I)
    ):
        return a.model_copy(
            update=dict(
                relevance="unknown",
                match=None,
                evidence=[],
                reason="Numbered level does not establish requested seniority.",
            )
        )
    if title == target:
        return a.model_copy(update={"match": "direct", "evidence": []})
    direct_pattern = "[ -]+".join(map(re.escape, folded(role).split()))
    if re.search(rf"(?<![\w+#]){direct_pattern}(?![\w+#])", folded(row["title"])) and not re.search(
        rf"{direct_pattern}[ -]+(recruiter|assistant|trainer|instructor|salesperson)\b",
        folded(row["title"]),
    ):
        return a.model_copy(update={"match": "direct", "evidence": []})
    quotes = [
        folded(q)
        for q in a.evidence
        if not re.search(
            r"\b(?:support|assist|work with|partner with|collaborate with)\s+(?:the )?"
            + re.escape(folded(role)),
            folded(q),
        )
    ]
    title_tokens = set(re.findall(r"\w+", title))
    role_tokens = set(re.findall(r"\w+", target))
    close_title = len(title_tokens & role_tokens) >= 2 and role_tokens <= title_tokens
    if (
        a.match == "equivalent"
        and close_title
        and len(quotes) == 1
        and len(quotes[0].split()) >= 4
        and quotes[0] in folded(row["description"])
    ):
        return a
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
            "reason": "The title differs and the snippet does not verify the required matching duties.",
        }
    )


def kind_of(item: SkillEvidence):
    t = folded(item.term)
    if re.search(
        r"\b((?:b\.?s|m\.?s|ba|ma|mba|btech|mtech)\b(?= (?:in|or|degree)|$)|degree|diploma|bachelor|master['’]?s|ph\.?d|b\.?sc|m\.?sc|graduate|high school)\b",
        t,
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


def limited_matches(state):
    """Only exact local matches with known dates and no unverified requirements."""
    request = state["request"]
    if request["constraints"] or request["geography"] != "locality":
        return {}

    city = canonical(request["location"].split(",")[0])
    role = folded(request["role"])
    when = datetime.fromisoformat(state["as_of"])
    dates = [log["query"]["days"] for log in state["logs"] if not log["error"]]
    if not dates:
        return {}
    cutoff = when - timedelta(days=max(dates))
    matches = {}
    for pid, p in state["postings"].items():
        if pid in state["analyses"] or folded(p["title"]) != role or not p["created"]:
            continue
        if city not in {canonical(place) for place in p["location"].split(",")}:
            continue
        if not cutoff <= datetime.fromisoformat(p["created"]) <= when:
            continue
        if re.search(r"\b(remote|work from home|relocat\w*|internship)\b", p["description"], re.I):
            continue
        matches[pid] = PostingAnalysis(
            id=pid,
            relevance="relevant",
            match="direct",
            reason="Exact title, locality and date verified by rules only. Duties were not reviewed by a model.",
            skills=[],
        ).model_dump()
    return matches


def scoped_analyses(state: dict) -> tuple[dict, list[str]]:
    """Recheck scope against the latest approved window, including earlier pages."""
    cutoff = datetime.fromisoformat(state["as_of"]) - timedelta(
        days=max(log["query"]["days"] for log in state["logs"] if not log["error"])
    )
    request = state["request"]
    location = canonical(request["location"]).split(",")[0]
    results = dict(state["analyses"])
    warnings = set()
    for pid, analysis in results.items():
        p = state["postings"][pid]
        if analysis["relevance"] == "unknown" and local_title_match(request, p, analysis["reason"]):
            results[pid] = analysis = {
                **analysis,
                "relevance": "relevant",
                "match": "direct",
                "reason": "Occupation title and locality match. The snippet gives limited duty information.",
            }
        if analysis["relevance"] != "relevant":
            continue
        if p["created"] and datetime.fromisoformat(p["created"]) < cutoff:
            reason = "Excluded advertisements older than the approved search window."
            relevance = "irrelevant"
        elif (
            request["geography"] == "locality"
            and re.search(r"\bremote\b", folded(p["title"]))
            and location not in canonical(p["location"] + " " + p["description"])
            and not any("remote" in folded(c) for c in request["constraints"])
        ):
            reason = "Remote advertisements without clear evidence of the requested locality were marked uncertain."
            relevance = "unknown"
        else:
            continue
        results[pid] = {**analysis, "relevance": relevance, "reason": reason}
        warnings.add(reason)
    return results, sorted(warnings)


def positive(desc, m):
    word = m.group()
    key = folded(word)
    before = desc[max(0, m.start() - 85) : m.start()].casefold()
    after = desc[m.end() : m.end() + 65].casefold()
    if re.search(
        r"\b(no|without|not|never|our clients include|we partner with|about us|our company sells)\b[^.;:]{0,48}$",
        before,
    ) or re.match(
        r"\s+(?:experience\s+)?(?:is\s+)?(?:not required|unnecessary|is optional only)", after
    ):
        return False
    if re.match(r"\s+(?:certification|certificate|licen[cs]e)\b", after):
        return False
    if key in {"data analysis", "data analytics"} and re.search(
        r"\b(clinical|financial|spatial|geospatial|healthcare|marketing|sales|experimental)\s+$",
        before,
    ):
        return False
    if key in {"c", "r"} and re.match(r"\s*(?:&\s*d\b|suite\b|level\b|grade\b)", after):
        return False
    if (
        key in {"excel", "react", "go", "spark"}
        and re.search(r"\b(to|who|can|must|will|we|you)\s+$", before)
        and not re.match(r"\s+(developer|programming|skills|framework|spreadsheets)\b", after)
    ):
        return False
    if key in {"c", "r", "go", "spark", "excel", "react", "git"}:
        if key == "react" and re.match(r"\s+native\b", after):
            return False
        if key in {"go", "r", "c"} and word not in {"Go", "R", "C"}:
            return False
        if key in {"go", "r", "c", "spark"} and not re.search(
            r"\b(programming|coding|python|sql|languages?|developer|software|statistics|pyspark|tools?|skills?|golang|embedded|scala)\b|c\+\+|c#",
            before + " " + after,
        ):
            return False
        if key in {"excel", "react", "go", "spark"} and re.match(
            r"\s+(?:in|at|to|quickly|beyond|the|above|with|on|a|for|change|innovation)\b", after
        ):
            return False
    return True


def verified_skills(skills: list[SkillEvidence], description: str) -> list[SkillEvidence]:
    accepted = []
    for item in skills:
        term = item.term.strip(" ,;:").rstrip(".")
        if not term or folded(item.excerpt).strip(" ,;:.") not in folded(description):
            continue
        pattern = r"(?<![\w+#])" + r"\s+".join(map(re.escape, term.split())) + r"(?![\w+#])"
        if not re.search(pattern, item.excerpt, re.I):
            continue
        kind = kind_of(item)
        for m in re.finditer(pattern, description, re.I):
            if kind in {
                "qualification",
                "licence",
                "experience",
                "certification",
                "responsibility",
            } or positive(description, m):
                accepted.append(
                    SkillEvidence(
                        term=m.group(),
                        kind=kind,
                        excerpt=description[max(0, m.start() - 35) : m.end() + 35],
                    )
                )
                break
    return accepted


def mentions(a, p):
    yield from verified_skills(a.skills, p.description)
    for m in LEXICON.finditer(p.description):
        if positive(p.description, m):
            yield SkillEvidence(
                term=m.group(),
                kind="skill",
                excerpt=p.description[max(0, m.start() - 35) : m.end() + 35],
            )


def ranked(groups):
    return dict(sorted(groups.items(), key=lambda pair: (-len(pair[1]), pair[0].casefold())))


def advertised_pay(postings):
    return {
        p.id: AdvertisedPay(
            employer=p.employer,
            low=p.pay_low,
            high=p.pay_high,
            currency=p.currency,
            period=p.period,
        )
        for p in postings
        if p.disclosed
        and p.predicted is not True
        and p.currency
        and (p.pay_low or p.pay_high)
        and (p.pay_low is None or p.pay_low > 0)
        and (p.pay_high is None or p.pay_high > 0)
        and not (p.pay_high and p.pay_low and p.pay_low > p.pay_high)
        and p.pay_issue in (None, "Incomplete range", "Pay period unavailable")
    }


def compensation(
    postings: list[JobPosting], currency: str | None, country: str | None = None
) -> CompensationMetrics:
    market = LOCAL_CURRENCY.get(country)
    requested = currency.strip().upper() if currency else None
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
    # Respect a supported preference. Otherwise keep the strongest original-currency group.
    codes = {p.currency for p in postings if p.disclosed and p.currency and p.predicted is not True}
    preferred = {key for key in groups if key[0] == requested}
    if groups:
        unit = min(preferred or groups, key=lambda key: (-len(groups[key]), key[0] != market, key))
    else:
        original = next(iter(codes)) if len(codes) == 1 else None
        unit = (original if codes else market, None, "")
    note = ""
    if requested and requested != unit[0]:
        note = f"No comparable {requested} amounts were available. Source currencies are preserved without conversion."
    elif len(codes) > 1:
        note = "Original currencies are shown separately. Only one currency contributes to the statistics."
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
        market_currency=market,
        requested_currency=requested,
        currency_note=note,
        observations=advertised_pay(postings),
        period=unit[1],
        disclosed_ids=disclosed,
        midpoints=points,
        exclusions={reason: sorted(ids) for reason, ids in excluded.items()},
        predicted_ids=predicted,
        basis=unit[2],
        annualised_ids=[pid for pid in converted if pid in points],
        disclosure_rate=len(disclosed) / n if n else 0,
        comparable_coverage=len(points) / n if n else 0,
        **dict(zip(("q25", "median", "q75"), quartiles(points.values()), strict=True)),
        pay_evidence={p.id: p.pay_excerpt for p in postings if p.disclosed and p.pay_excerpt},
        unknown_prediction_ids=[
            p.id for p in postings if p.pay_issue == "Unknown prediction status" and not p.disclosed
        ],
    )


def aggregate(
    postings: dict,
    analyses: dict,
    as_of: str,
    currency: str | None = None,
    role: str = "",
    country: str | None = None,
) -> MarketMetrics:
    when = datetime.fromisoformat(as_of)
    employers, titles, skills = defaultdict(list), defaultdict(list), defaultdict(list)
    title_skills = defaultdict(list)
    qualifications = defaultdict(list)
    evidence = defaultdict(dict)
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
        names = set()
        if p.description.strip():
            descriptions.append(pid)
            extras = set()
            for item in mentions(a, p):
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
                if folded(name) in {
                    folded(p.title),
                    folded(role),
                    folded(role) + "ing",
                    folded(p.title) + "ing",
                } or re.search(
                    r"\b(?:engineer|analyst|developer|manager|driver|nurse)$", folded(name)
                ):
                    continue
                label = labels.setdefault(("skill", folded(name)), name)
                names.add(label)
                evidence[label].setdefault(pid, item.excerpt)
            for name in sorted(extras):
                qualifications[name].append(pid)
            for name in sorted(names):
                skills[name].append(pid)
        # Keep title-only technology evidence out of description percentages.
        for match in LEXICON.finditer(p.title):
            name = ALIASES[folded(match.group())]
            if name in TITLE_TECH and name not in names and positive(p.title, match):
                title_skills[name].append(pid)
                names.add(name)
    return MarketMetrics(
        title_skills=ranked(title_skills),
        relevant_ids=[p.id for p in relevant],
        analysed=len(analyses),
        unknown=unknown,
        age_groups=ages,
        employers=ranked(employers),
        titles=ranked(titles),
        skills=ranked(skills),
        skill_evidence=dict(evidence),
        qualifications=ranked(qualifications),
        description_ids=descriptions,
        compensation=compensation(relevant, currency, country),
    )
