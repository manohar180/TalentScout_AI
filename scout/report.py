"""Compose a client brief using validated evidence IDs. Render all formats from MarketBrief."""

import re

from .schema import (
    BAND_MINIMUM,
    DISPLAY_MINIMUM,
    HiringOutlook,
    Insight,
    MarketBrief,
    MarketMetrics,
    Recommendation,
    RunNotes,
)


def strength(count, quality=1.0):
    if count < 15 or quality < 0.6:
        return "Low"
    return "High" if count >= 50 and quality >= 0.85 else "Medium"


def outlook(metrics, quality):
    n = len(metrics.relevant_ids)
    recent = len(metrics.age_groups["Under 7 days"])
    employers = len(metrics.employers)
    known = sum(map(len, metrics.employers.values()))
    dated = n - len(metrics.age_groups["Unknown or future"])
    confidence = strength(n, min(quality, known / max(1, n), dated / max(1, n)))
    if confidence == "Low":
        return HiringOutlook(
            category="Competitive",
            confidence="Low",
            reason=f"Provisional outlook. {n} relevant ads across {employers} named employers, {recent} posted in the last week. "
            + (
                "Fewer than 15 ads support this estimate."
                if n < 15
                else f"Limited coverage of employers ({known}/{n}), dates ({dated}/{n}) or resolved classifications limits confidence."
            ),
        )
    if n >= 30 and employers >= 15 and recent / n >= 0.5:
        category, reason = (
            "Hard to fill",
            f"{employers} employers are advertising and {recent} of {n} relevant ads appeared in the last week.",
        )
    elif n >= 30 and employers <= 5 and recent / n <= 0.2:
        category, reason = (
            "Favourable",
            f"Observed advertiser competition is concentrated among {employers} employers, with {recent} of {n} ads posted in the last week.",
        )
    else:
        category, reason = (
            "Competitive",
            f"{employers} named employers and {recent} recent ads out of {n} suggest competition. Candidate supply is unknown.",
        )
    return HiringOutlook(category=category, reason=reason, confidence=confidence)


def make_brief(state, brain):
    m = MarketMetrics.model_validate(state["metrics"])
    request = state["request"]
    n = len(m.relevant_ids)
    unique = len(state["postings"])
    quality = (m.analysed - m.unknown) / max(1, unique)
    warnings = list(state["warnings"])
    model_count = len(state.get("analyses", {})) if "analyses" in state else m.analysed
    rule_ids = list(state.get("limited", {}))
    incomplete = model_count < unique
    if incomplete:
        quality = min(quality, 0.59)
        warnings.insert(
            0,
            f"Limited report. Semantic analysis was incomplete. The model analysed {model_count} of {unique} postings. Exact title, location and date checks alone support {len(rule_ids)} additional postings. Confidence is capped at Low.",
        )
    known_employers = sum(map(len, m.employers.values()))
    if known_employers >= 15 and max(map(len, m.employers.values())) > known_employers / 2:
        quality = min(quality, 0.84)
        warnings.append("One named employer supplied over half of the employer-attributed sample.")
    if any(log["round"] > 1 or log["error"] for log in state["logs"]):
        quality = min(quality, 0.84)
    if (
        any(log["matches"] and log["matches"] > log["retrieved"] for log in state["logs"])
        and len(state["logs"]) == 1
    ):
        quality = min(quality, 0.84)
        warnings.append("Only the first page of available advertisements was reviewed.")
    if len({log["query"]["days"] for log in state["logs"]}) > 1:
        quality = min(quality, 0.84)
    pay = m.compensation
    candidates = {}

    def add(key, finding, ids, denominator, confidence=None):
        candidates[key] = Insight(
            metric_id=key,
            limitation=(
                "Only available snippets were checked."
                if key.startswith("skill.")
                else "Only comparable advertised amounts are included."
                if key == "salary"
                else "Only retrieved advertisements are represented."
            ),
            finding=finding,
            ids=ids,
            supporting_count=len(ids),
            denominator=denominator,
            confidence=confidence or strength(len(ids), quality),
        )

    add("demand", f"{n} distinct advertisements met the hiring criteria.", m.relevant_ids, unique)
    recent = m.age_groups["Under 7 days"]
    add(
        "recent",
        f"{len(recent)} of {n} relevant ads were posted in the last week.",
        recent,
        n,
        strength(len(recent), min(quality, 1 - len(m.age_groups["Unknown or future"]) / max(1, n))),
    )
    if len(m.employers) >= 3:
        leading = [pid for group in list(m.employers.values())[:3] for pid in group]
        add(
            "concentration",
            f"The three largest named employers account for {len(leading)} of {n} relevant ads ({len(leading) / n:.1%}).",
            leading,
            n,
            strength(len(leading), min(quality, known_employers / n)),
        )
    for i, (name, ids) in enumerate(list(m.employers.items())[:3]):
        add(f"employer.{i}", f"{name} advertised {len(ids)} of the {n} relevant postings.", ids, n)
    for i, (name, ids) in enumerate(list(m.skills.items())[:5]):
        add(
            f"skill.{i}",
            f"{name} appeared in {len(ids)} of {len(m.description_ids)} available relevant descriptions.",
            ids,
            len(m.description_ids),
            strength(len(ids), min(quality, len(m.description_ids) / max(1, n))),
        )
    k = len(pay.midpoints)
    salary_conf = (
        "High"
        if k >= 50 and pay.comparable_coverage >= 0.4 and quality >= 0.85
        else "Medium"
        if k >= 15 and pay.comparable_coverage >= 0.15 and quality >= 0.6
        else "Low"
    )
    finding = (
        (
            f"Median advertised salary midpoint was {pay.display['median']} "
            f"across {k} comparable ads."
        )
        if k >= DISPLAY_MINIMUM
        else f"Comparable observations · {k}. At least {DISPLAY_MINIMUM} are needed to describe a distribution."
        if k
        else "The sample contained no comparable advertised pay."
    )
    add("salary", finding, list(pay.midpoints), n, salary_conf)
    try:
        order = (
            ["demand", "recent", "salary"]
            if incomplete
            else brain.select({k: v.finding for k, v in candidates.items()})
        )
        if not order or set(order) - candidates.keys():
            raise ValueError("Invalid selection")
    except Exception:
        order = ["demand", "salary", "skill.0", "employer.0", "recent"]
        warnings.append("The model could not order findings. The standard evidence order was used.")
    # The model breaks ties within each evidence tier. Never lead with a secondary skill.
    priorities = list(
        dict.fromkeys(
            ["demand", "skill.0", "salary", "recent", "concentration", "employer.0", *order]
        )
    )
    insights = [candidates[key] for key in priorities if key in candidates][:5]
    insights.sort(
        key=lambda i: (
            ["High", "Medium", "Low"].index(i.confidence),
            order.index(i.metric_id) if i.metric_id in order else len(order),
        )
    )
    # A lead requirement must recur across independent employers with adequate coverage.
    d = len(m.description_ids)
    employer_of = {pid: name for name, ids in m.employers.items() for pid in ids}
    leads = [
        name
        for name, ids in m.skills.items()
        if d >= 5
        and d / n >= 0.6
        and quality >= 0.6
        and len(ids) >= 3
        and len(ids) / d >= 0.1
        and len({employer_of[pid] for pid in ids if pid in employer_of}) >= 2
    ][:3]
    policy = "Lead skills require at least 3 mentions across 2 named employers and 10% of descriptions, with at least 5 descriptions and 60% coverage of both descriptions and resolved classifications."
    if leads:
        strong = [
            name for name in leads if strength(len(m.skills[name]), min(quality, d / n)) == "High"
        ]
        tentative = [name for name in leads if name not in strong]
        support = ("Strong priorities · " + ", ".join(strong) + ". " if strong else "") + (
            "Directional priorities · "
            + ", ".join(tentative)
            + ". Validate these with the hiring manager. "
            if tentative
            else ""
        )
        policy = support + policy
    requested = request["role"]

    def title_key(value):
        return re.sub(r"[\s,./–_-]+", " ", value.casefold()).strip()

    variants = [
        (t, len(ids)) for t, ids in m.titles.items() if title_key(t) == title_key(requested)
    ]
    title, count = max(variants, key=lambda pair: pair[1], default=(requested, 0))
    title_reason = (
        f"Used by {count} relevant postings with the same scope."
        if count >= 2
        else "Retained the requested title because no matching wording recurred."
    )
    if count < 2:
        title = requested
    directional = ""
    if m.skills and not leads:
        name, ids = next(iter(m.skills.items()))
        directional = f"{name} appeared in {len(ids)} of {d} descriptions. Confirm its importance with the hiring manager. "

    rec = Recommendation(
        title=title,
        title_reason=title_reason,
        skills=leads,
        skills_reason=policy
        if leads
        else (
            directional
            or f"No skill cleared the evidence threshold for {title}. Confirm priorities with the hiring manager. "
        )
        + policy,
        salary_band=(pay.q25, pay.q75) if k >= BAND_MINIMUM else None,
        salary_reason=(
            f"Middle half of {k} comparable advertised midpoints in {pay.currency} per {pay.period}."
            if k >= BAND_MINIMUM
            else (
                "No postings disclosed pay. Confirm base pay with employers before setting a band."
                if not pay.disclosed_ids
                else "None of the disclosed amounts could be compared. Confirm base pay and pay periods with employers."
                if not k
                else f"The sample is too small for a market benchmark ({k} comparable). Verify at least {BAND_MINIMUM} before setting a band."
            )
        ),
    )
    if k and salary_conf == "Low":
        rec.salary_reason += " Low confidence. Use these figures only as a starting point."
    if pay.disclosed_ids and len(pay.exclusions.get("Pay period unavailable", [])) == len(
        pay.disclosed_ids
    ):
        rec.salary_reason = f"{len(pay.disclosed_ids)} postings disclosed pay without a usable pay period. Confirm the period before comparing rates."
    assumptions = [
        *request.get("assumptions", []),
        *request.get("constraints", []),
        "One Adzuna sample of advertisements. Candidate supply and actual vacancies are unobserved.",
        "Skills reflect available snippets. An omitted mention may appear in the full description.",
        "Pay uses a single currency and period. Monthly base pay is multiplied by 12. Other periods remain separate. Unspecified hours form their own group.",
    ]
    if n < min(state["plan"]["target"], state["minimum"]):
        warnings.append("The search ended below the minimum relevant sample.")
    if k < BAND_MINIMUM:
        warnings.append(rec.salary_reason)
    if m.unknown:
        warnings.append(
            f"{m.unknown} analysed {'posting' if m.unknown == 1 else 'postings'} had uncertain relevance."
        )
    notes = RunNotes(
        plan=state["plan"],
        original=state["original"],
        exchanges=state["exchanges"],
        assumptions=assumptions,
        searches=state["logs"],
        warnings=list(dict.fromkeys(warnings)),
        unique=unique,
        analysed=m.analysed,
        model_analysed=model_count,
        deterministic_ids=rule_ids,
    )
    signal = outlook(m, quality)
    recent_count = len(recent)
    action = (
        f"Consider highlighting {leads[0]} in the {title} description ({len(m.skills[leads[0]])} of {d} descriptions)"
        if leads
        else f"Check whether {next(iter(m.skills))} matters for {title} ({len(next(iter(m.skills.values())))} of {d} descriptions)"
        if m.skills
        else f"Confirm the essential skills for {title} before advertising"
    )
    pay_line = (
        f"use {pay.display['band']} as a starting range from {k} comparable ads"
        if rec.salary_band
        else (
            f"verify pay separately because comparable pay was available in just {k} of {n} ads"
            if k
            else "check pay with employers because the sample lacks comparable figures"
        )
    )
    return MarketBrief(
        role=request["role"],
        location=request["location"],
        as_of=state["as_of"],
        summary=(
            (
                f"The {request['location']} sample offers limited evidence of competition across {n} postings. "
                if signal.confidence == "Low"
                else f"The {request['location']} sample spans {len(m.employers)} named employers, with {recent_count} of {n} ads posted in the last seven days. "
            )
            + f"{action} and {pay_line}."
        ),
        insights=insights,
        recommendation=rec,
        outlook=signal,
        metrics=m,
        notes=notes,
    )


def escape(value):
    # Treat request, employer and model text as plain text in Markdown destinations.
    return re.sub(r"([\\\x60*_{}\[\]()<>#!|~])", r"\\\1", str(value).replace("\n", " "))


def markdown(b: MarketBrief) -> str:
    m, p, r = b.metrics, b.metrics.compensation, b.recommendation
    lines = [
        f"# {escape(b.role)} · {escape(b.location)}",
        f"As of {b.as_of.date()} UTC",
        *(
            [escape(b.notes.warnings[0])]
            if b.notes.model_analysed is not None and b.notes.model_analysed < b.notes.unique
            else []
        ),
        escape(b.summary),
        "## Hiring outlook",
        f"**{b.outlook.category}** · {b.outlook.confidence} confidence. {escape(b.outlook.reason)}",
        "## Findings",
        "\n".join(
            f"- {escape(i.finding)} {i.confidence} confidence ({len(i.ids)}/{i.denominator}). {escape(i.limitation)}"
            for i in b.insights
        ),
        "## Compensation",
        f"Confirmed disclosure {p.disclosure_rate:.1%} ({len(p.disclosed_ids)}/{len(m.relevant_ids)}). "
        f"Comparable coverage {p.comparable_coverage:.1%} ({len(p.midpoints)}/{len(m.relevant_ids)}).",
    ]
    lines.extend(f"{escape(reason)} · {len(ids)}" for reason, ids in p.exclusions.items())
    if p.predicted_ids:
        lines.append(f"Predicted pay excluded from disclosures · {len(p.predicted_ids)}")
    if p.unknown_prediction_ids:
        lines.append(f"Unverified prediction status · {len(p.unknown_prediction_ids)}")
    if p.currency_note:
        lines.append(p.currency_note)
    if p.observations:
        lines.append("### Reported salary figures")
        lines.append(
            "\n".join(
                f"- {escape(obs.employer or 'Employer unavailable')} · {obs.display}"
                for obs in p.observations.values()
            )
        )
    if p.currency:
        lines.append(f"Currency · {p.currency} · Period · {p.period or 'unavailable'}")
    if p.count:
        lines.append(
            f"Observed range of advertised midpoints · {p.display['observed']} ({p.count} {'posting' if p.count == 1 else 'postings'})"
        )
    if len(p.midpoints) >= DISPLAY_MINIMUM:
        lines.append(f"Average salary · {p.display['mean']}  \nMiddle 50% · {p.display['middle']}")
        if p.count < BAND_MINIMUM:
            lines.append(
                "Preliminary distribution · Low confidence. Too few observations to set a hiring band."
            )
        lines.append(
            f"Employment basis · {escape(p.basis)} · Monthly amounts converted to yearly · {len(p.annualised_ids)}"
        )
        lines.append(
            f"Advertised midpoint distribution ({p.currency}/{p.period}) · P25 {p.display['q25']} · Median {p.display['median']} · P75 {p.display['q75']}."
        )
    lines.extend(
        [
            "## Recommendations",
            f"Suggested title · {escape(r.title)} · {escape(r.title_reason)}",
            "Lead with · "
            + (", ".join(map(escape, r.skills)) or "Confirm priorities before advertising."),
            ("Suggested band · " + f"{p.display['band']}. " if r.salary_band else "")
            + r.salary_reason,
            escape(r.skills_reason),
            "## Observed skills",
            "\n".join(
                f"- {escape(k)} · {len(v)}/{len(m.description_ids)} descriptions"
                for k, v in m.skills.items()
            )
            or "No verified mentions.",
            *(
                [
                    "## Technology mentioned only in titles",
                    "\n".join(
                        f"- {escape(k)} · {len(v)}/{len(m.relevant_ids)} relevant postings"
                        for k, v in m.title_skills.items()
                    ),
                ]
                if m.title_skills
                else []
            ),
            "## Additional requirements",
            "\n".join(
                f"- {escape(k)} · {len(v)}/{len(m.description_ids)} descriptions"
                for k, v in m.qualifications.items()
            )
            or "None verified.",
            "## Hiring employers",
            "\n".join(
                f"- {escape(k)} · {len(v)} {'ad' if len(v) == 1 else 'ads'}"
                for k, v in list(m.employers.items())[:10]
            )
            or "No named employers.",
            "## Posting ages",
            ", ".join(f"{k} · {len(v)}" for k, v in m.age_groups.items()),
            "## Run notes",
            f"Request · {escape(b.notes.original)}",
            f"{b.notes.analysed} analysed / {b.notes.unique} unique advertisements. {len(m.relevant_ids)} relevant, {m.unknown} uncertain, {m.analysed - m.unknown - len(m.relevant_ids)} excluded, {b.notes.unique - m.analysed} unanalysed.",
        ]
    )
    for exchange in b.notes.exchanges:
        lines.extend(
            [
                "Questions · " + escape(" ".join(exchange.questions)),
                "Answer · " + escape(exchange.answer),
            ]
        )
    if b.notes.plan:
        lines.append(
            f"Plan · {escape(', '.join(b.notes.plan.titles))} · {b.notes.plan.days} days initially · target {b.notes.plan.target} relevant postings"
        )
    for log in b.notes.searches:
        lines.append(
            f"Round {log.round}, page {log.page} · {escape(log.query.title)} · {escape(log.query.location)} · "
            f"{log.query.days} days · provider matches {log.matches if log.matches is not None else 'unavailable'} · "
            f"{log.retrieved} retrieved / {log.valid} valid / {log.added} new."
            + (f" {log.error}" if log.error else "")
        )
    lines.extend(
        [
            *map(escape, b.notes.assumptions),
            *(escape(w) for w in b.notes.warnings if w != r.salary_reason),
            "Posting references are available in the JSON export.",
        ]
    )
    lines.append(f"Source · [{b.source}]({b.source_url})")
    return "\n\n".join(lines) + "\n"
