import secrets
from html import escape as safe

import streamlit as st
from streamlit.web.server.starlette.starlette_app_utils import decode_xsrf_token_string

from .analytics import advertised_pay, scoped_analyses
from .graph import start_state
from .normalise import LOCAL_CURRENCY
from .pay import pay_label
from .reliability import MAX_CALLS, MAX_RETRIES, MESSAGES
from .report import escape, markdown
from .runtime import REQUIRED, admit_run, browser_thread, configuration, hosted_limit, live_runner
from .schema import DISPLAY_MINIMUM, JobPosting, MarketBrief
from .workspace import distribution, header, next_step, previews, saved_reports


@st.cache_resource
def backend(config):
    return live_runner(config)


EVENTS = {
    "understand": "Interpreted the request",
    "plan": "Prepared the search plan",
    "choose": "Prepared the search",
    "broaden": "Too few relevant ads. Broadened the search.",
    "analyse": "Checked relevance and extracted requirements",
    "aggregate": "Calculated evidence and coverage",
    "report": "Prepared the brief",
    "clarify": "Saved clarification",
    "approve": "Saved plan approval",
}


def progress(name, update):
    if name == "fetch":
        item = update["logs"][-1]
        if item.get("error"):
            st.write(friendly(item["error"]))
            return
        st.write(
            f"Round {item['round']}, page {item['page']} · {item['retrieved']} retrieved, {item['added']} new."
        )
        if item["added"]:
            st.write("Checking relevance and analysing requirements")
    elif name == "assess":
        st.write(f"{update['relevant_count']} unique relevant advertisements so far.")
    elif name in EVENTS:
        st.write(EVENTS[name])


def ranks(groups, total, limit=10):
    if not groups:
        st.caption("No verified observations in this sample.")
        return
    rows = []
    for name, ids in list(groups.items())[:limit]:
        share = len(ids) / max(total, 1)
        rows.append(
            f'<div class="rank"><span>{safe(name)}</span><span class="track"><i style="width:{share:.4%}"></i></span><span>{len(ids)} / {total} &nbsp; {share:.1%}</span></div>'
        )
    st.html('<div class="ranks">' + "".join(rows) + "</div>")


def metrics(items):
    st.html(
        '<div class="facts">'
        + "".join(f"<div>{safe(k)}<strong>{safe(str(v))}</strong></div>" for k, v in items)
        + "</div>"
    )


def evidence(b, postings, analyses):
    m = b.metrics
    for i in b.insights:
        st.write("**" + escape(i.finding) + "**")
        st.caption(
            f"{i.confidence} confidence · {i.supporting_count} of {i.denominator} · {i.supporting_count / max(1, i.denominator):.1%}"
            + (" · Limited evidence" if i.confidence == "Low" else "")
        )
    if not postings:
        st.info(
            "This saved report contains aggregate findings. Posting references are available in the original JSON. Individual advertisements are private."
        )
        return
    choices = {i.finding: i.ids for i in b.insights if i.ids}
    for category, groups in [
        ("Skill", m.skills),
        ("Title only", m.title_skills),
        ("Employer", m.employers),
        ("Requirement", m.qualifications),
        ("Pay", m.compensation.exclusions),
        ("Age", m.age_groups),
    ]:
        choices.update({f"{category} · {k}": ids for k, ids in groups.items() if ids})
    if m.compensation.observations:
        choices["Original advertised amounts"] = list(m.compensation.observations)
    choices["All relevant postings"] = m.relevant_ids
    finding = st.selectbox("View supporting postings", list(choices))
    ids = choices[finding]

    def label(pid):
        p = postings[pid]
        return " — ".join(filter(None, [p["title"], p["employer"], p["location"]]))

    # Index distinguishes identical titles without exposing provider IDs.
    pid = st.selectbox(
        f"Inspect a posting ({len(ids)} available)",
        ids,
        format_func=lambda x: f"{ids.index(x) + 1}. {label(x)}",
    )
    p, a = postings[pid], analyses[pid]
    with st.container(border=True):
        st.write("**" + escape(label(pid)) + "**")
        st.caption(
            (p["created"] or "Date unavailable")[:10] if p["created"] else "Date unavailable"
        )
        st.write(escape(a["reason"]))
        for quote in a.get("evidence", []):
            st.text(f"“{quote}”")
        for name, quotes in m.skill_evidence.items():
            if pid in quotes:
                st.text(f"{name} · “{quotes[pid]}”")
        if pid in m.compensation.observations:
            st.text("Advertised pay · " + m.compensation.observations[pid].display)
        elif pid in m.compensation.pay_evidence:
            st.text(m.compensation.pay_evidence[pid])
        for skill in a["skills"]:
            if m.skill_evidence and skill["kind"] not in {
                "qualification",
                "certification",
                "experience",
                "licence",
            }:
                continue
            st.text(f"{skill['kind'].capitalize()} · {skill['term']}  —  “{skill['excerpt']}”")
        if pid in m.compensation.midpoints:
            midpoint = m.compensation.midpoints[pid]
            st.text(
                "Comparable midpoint · "
                + pay_label(midpoint, midpoint, m.compensation.currency, m.compensation.period)
            )
        if b.source_url:
            st.html(
                '<a href="https://www.adzuna.co.uk/" style="display:inline-block;min-width:116px;font-size:23px;font-weight:bold;color:#176b59">Adzuna</a>'
            )
            if p["url"]:
                st.link_button("Open source posting", p["url"])


def restore_pay(b: MarketBrief, postings: dict):
    """Expose retained bounds from older checkpoints without changing historical statistics."""
    pay = b.metrics.compensation
    if "observations" not in pay.model_fields_set:
        pay.observations = advertised_pay(
            [
                JobPosting.model_validate(postings[pid])
                for pid in pay.disclosed_ids
                if pid in postings
            ]
        )
    if b.notes.searches and not pay.market_currency:
        pay.market_currency = LOCAL_CURRENCY.get(b.notes.searches[0].query.country)
    return b


def results(b: MarketBrief, postings: dict, analyses: dict, *, saved=None):
    legacy = bool(saved and not b.recommendation.skills_reason)
    b = restore_pay(b, postings)
    m, r, notes = b.metrics, b.recommendation, b.notes
    p = m.compensation
    n, d, k = len(m.relevant_ids), len(m.description_ids), len(p.midpoints)
    logs = notes.searches
    days = max((log.query.days for log in logs if not log.error), default=0)
    if saved:
        st.caption(
            "Saved report · Original research" + (" · Earlier methodology" if legacy else "")
        )
    st.subheader(escape(b.role) + " · " + escape(b.location))
    source = f"[{b.source}]({b.source_url})" if b.source_url else b.source
    st.caption(f"Past {days} days · {b.as_of:%d %b %Y} UTC · Vacancy and pay data from {source}")
    with st.container(horizontal=True):
        st.button("Start new research", on_click=reset, type="primary", icon=":material/add:")
        st.button(
            "Edit search",
            on_click=reset,
            args=(draft(notes.original, notes.exchanges),),
            type="tertiary",
        )
        st.download_button(
            "Download Markdown",
            saved[1] if saved else markdown(b),
            "market-brief.md",
            "text/markdown",
            on_click="ignore",
        )
        st.download_button(
            "Download JSON",
            saved[0] if saved else b.model_dump_json(indent=2),
            "market-brief.json",
            "application/json",
            on_click="ignore",
        )
    sections = ["Overview", "Compensation", "Skills", "Employers", "Evidence", "Research details"]
    with st.container(key="navigation"):
        section = st.pills(
            "Report section",
            sections,
            default=sections[0],
            label_visibility="collapsed",
            required=True,
        )
    if section == "Overview":
        with st.container(key="overview_summary"):
            st.write(escape(b.summary).replace("$", r"\$"))
        metrics(
            [
                ("Relevant postings", n),
                ("Named employers", len(m.employers)),
                ("Pay disclosed", f"{p.disclosure_rate:.1%}"),
                ("Median salary", p.display["median"])
                if k >= DISPLAY_MINIMUM
                else ("Posted in last 7 days", len(m.age_groups["Under 7 days"])),
            ]
        )
        with st.container(key="outlook", border=True):
            st.write(
                f"**Hiring outlook · {b.outlook.category}** &nbsp; {b.outlook.confidence} confidence"
            )
            st.write(escape(b.outlook.reason))
        left, right = st.columns([1.1, 1])
        with left:
            with st.container(border=True, key="strategy"):
                st.subheader("Hiring strategy")
                st.write("**Suggested title**  ·  " + escape(r.title))
                if r.title_reason:
                    st.caption(escape(r.title_reason))
                if legacy:
                    st.caption(
                        "Historical skill recommendations include unfiltered requirements. See the original downloads for the full record."
                    )
                elif r.skills:
                    st.write("**Priority skills**  ·  " + escape(", ".join(r.skills)))
                if m.qualifications:
                    st.write(
                        "**Most frequent requirement**  ·  " + escape(next(iter(m.qualifications)))
                    )
                st.write(
                    "**Pay guidance**  ·  "
                    + (p.display["band"].replace("$", r"\$") if r.salary_band else r.salary_reason)
                )
                if p.currency_note:
                    st.caption(p.currency_note)
                if not legacy:
                    st.write("**Next step**")
                    st.write(escape(next_step(b)))
        with right:
            if m.skills:
                st.write("**Observed requirements**" if legacy else "**Leading observed skills**")
                ranks(m.skills, d, 4)
                st.caption(f"Share of {d} available descriptions. Each ad counts once per term.")
            if k >= DISPLAY_MINIMUM:
                distribution(p)
                st.caption("Middle 50% · " + p.display["middle"].replace("$", r"\$"))
            elif p.observations:
                st.write("**Original advertised amounts**")
                for obs in list(p.observations.values())[:3]:
                    st.text(f"{obs.employer or 'Employer unavailable'} · {obs.display}")
            else:
                st.caption(
                    f"{len(p.disclosed_ids)} of {n} ads disclosed pay. No comparable amounts were available."
                )
    elif section == "Compensation":
        st.subheader("Advertised pay")
        if p.currency_note:
            st.info(p.currency_note)
        st.write(
            f"{len(p.disclosed_ids)} of {n} postings disclosed pay ({p.disclosure_rate:.1%}). {k} of {n} were comparable ({p.comparable_coverage:.1%})."
        )
        salary_finding = next((i for i in b.insights if i.metric_id == "salary"), None)
        if salary_finding:
            st.caption(
                f"{salary_finding.confidence} confidence · {k} contributing {'posting' if k == 1 else 'postings'}"
            )
        if k >= DISPLAY_MINIMUM:
            if not r.salary_band:
                st.warning(
                    "Preliminary distribution · Low confidence. Too few observations to recommend a band."
                )
            st.caption(
                f"Advertised midpoints · {p.currency} per {p.period} · Working hours {p.basis or 'unspecified'}"
            )
            metrics(
                [
                    (label, p.display[x])
                    for label, x in [
                        ("Average salary", "mean"),
                        ("25th percentile", "q25"),
                        ("Median", "median"),
                        ("75th percentile", "q75"),
                    ]
                ]
            )
            distribution(p)
            st.write("**Middle 50%** · " + p.display["middle"].replace("$", r"\$"))
            if p.annualised_ids:
                st.caption(f"{len(p.annualised_ids)} monthly figures multiplied by 12.")
        if k and k < DISPLAY_MINIMUM:
            st.text("Observed midpoint range · " + p.display["observed"])
            st.caption("Too few comparable advertisements to establish a market benchmark.")
        if not k and p.currency:
            st.caption(f"Currency · {p.currency} · No comparable period")
        st.caption(
            "Each comparable advertisement contributes one midpoint. Monthly rates are multiplied by 12. We keep currencies, working hours and other pay periods separate."
        )
        if p.unknown_prediction_ids:
            st.caption(
                f"{len(p.unknown_prediction_ids)} provider amounts had unverified prediction status."
            )
        if r.salary_band:
            st.write("**Suggested band** · " + p.display["band"].replace("$", r"\$"))
        st.write(r.salary_reason)
        if len(p.disclosed_ids) > len(p.observations):
            st.caption(
                "Some disclosures have no usable original figures in the saved evidence. Check the source ads before setting pay."
            )
        if p.observations:
            st.write("**Reported salary figures**")
            for obs in p.observations.values():
                st.text(f"{obs.employer or 'Employer unavailable'} · {obs.display}")
        if p.exclusions:
            st.write("**Why some disclosed amounts could not be compared**")
            for reason, ids in p.exclusions.items():
                st.write(f"{reason} · {len(ids)}")
        if p.predicted_ids:
            st.caption(f"{len(p.predicted_ids)} predicted figures were excluded from disclosures.")
    elif section == "Skills":
        st.subheader("Historical requirements" if legacy else "Skills in job descriptions")
        if legacy:
            st.info(
                "These archived counts include education and other requirements. The original extraction did not separate them."
            )
        st.caption(
            f"{d} of {n} relevant postings included descriptions. Each posting counts once per skill."
        )
        if r.skills and not legacy:
            st.write("**Suggested skills** · " + escape(", ".join(r.skills)))
        if r.skills_reason:
            st.write(escape(r.skills_reason))
        st.caption("Other mentions are directional. Short snippets can omit requirements.")
        show = False
        if len(m.skills) > 10:
            key = f"expanded-{b.as_of.isoformat()}"
            show = st.session_state.get(key, False)
            if st.button("Show top skills" if show else f"Show all {len(m.skills)} skills"):
                st.session_state[key] = not show
                st.rerun()
        ranks(m.skills, d, len(m.skills) if show else 10)
        if m.title_skills:
            st.write("**Technology mentioned only in titles**")
            st.caption(
                f"Share of {n} relevant postings. Excludes mentions already counted in the description."
            )
            ranks(m.title_skills, n, len(m.title_skills))
        for label, prefixes in [
            ("Qualifications and experience", ("Education", "Experience")),
            ("Licences and certifications", ("Licence", "Certification")),
        ]:
            subset = {
                name: ids for name, ids in m.qualifications.items() if name.startswith(prefixes)
            }
            if subset:
                st.write(f"**{label}**")
                ranks(subset, d, len(subset))
        st.caption(
            "Open Evidence to inspect the supporting records."
            if not saved
            else "Only the original aggregate findings are available for this saved brief."
        )
    elif section == "Employers":
        st.subheader("Hiring employers")
        for insight in b.insights:
            if insight.metric_id == "concentration":
                st.write(escape(insight.finding) + f" · {insight.confidence} confidence")
        st.caption(
            f"Share of {n} relevant postings · {n - sum(map(len, m.employers.values()))} without a named employer"
        )
        ranks(m.employers, n, len(m.employers))
    elif section == "Evidence":
        evidence(b, postings, analyses)
    else:
        st.subheader("Research coverage")
        st.write(
            f"{sum(log.retrieved for log in logs)} retrieved · {notes.unique} unique · {m.analysed} analysed · {notes.unique - m.analysed} unanalysed"
        )
        st.write(f"{n} relevant · {m.unknown} uncertain · {m.analysed - n - m.unknown} excluded")
        if notes.model_analysed is not None:
            st.caption(
                f"{notes.model_analysed} reviewed by the model · {len(notes.deterministic_ids)} verified by rules only"
            )
        if analyses:
            from collections import Counter

            with st.expander("Why postings were excluded or uncertain"):
                reasons = Counter(
                    (a["relevance"], a["reason"])
                    for a in analyses.values()
                    if a["relevance"] != "relevant"
                )
                if not reasons:
                    st.caption("All analysed postings were relevant.")
                for (label, reason), count in reasons.most_common():
                    st.text(
                        f"{'Uncertain' if label == 'unknown' else 'Excluded'} · {count} · {reason}"
                    )
        st.write("**Posting age**")
        ranks(m.age_groups, n)
        st.write("**Original request**")
        st.text(notes.original)
        for e in notes.exchanges:
            st.text(" ".join(e.questions) + "\n" + e.answer)
        if notes.plan:
            st.write("**Search plan**")
            st.text(
                f"{', '.join(notes.plan.titles)} · Initial window {notes.plan.days} days · Target {notes.plan.target} relevant postings"
            )
        st.write("**Search coverage**")
        for log in logs:
            q = log.query
            stage = (
                "Broadened search"
                if log.round > 1 and log.page == 1
                else "Additional page"
                if log.page > 1
                else "Initial search"
            )
            st.text(
                f"{stage} · {q.title} in {q.location} ({q.country.upper()}) · Past {q.days} days"
            )
            if log.error:
                st.caption(friendly(log.error))
            else:
                st.caption(
                    f"Page {log.page} added {log.added} unique postings from {log.retrieved} ads. The provider reported {log.matches} matches."
                )
        if len(logs) == 1 and (logs[0].matches or 0) > logs[0].retrieved:
            st.caption("Only the first page was reviewed.")
        st.write("**Assumptions and limitations**")
        for item in [*notes.assumptions, *notes.warnings]:
            st.write(escape(friendly(item)))


def friendly(message):
    for term, summary in [
        ("400", "The jobs service rejected this search. Check the location and keywords."),
        ("401", "The jobs service could not verify access. Check your credentials."),
        ("403", "Access to the jobs service was denied."),
        ("429", "The service rate limit was reached. Try again later."),
        ("timed out", "The search timed out. Your details are saved."),
        (
            "unavailable (HTTP",
            "The jobs service is temporarily unavailable. Your search details are saved.",
        ),
        ("tool call", "The search could not be matched to the approved plan. Review your request."),
        ("order findings", "Findings are shown in the standard order."),
        ("duplicate IDs", "Some responses could not be matched to a unique posting."),
        ("retry budget", "Some postings could not be analysed."),
        ("budget", "The search stopped before reaching its target."),
    ]:
        if term in message:
            return summary
    return message


def draft(original, exchanges):
    return "\n".join(
        [original, *[e.answer if hasattr(e, "answer") else e["answer"] for e in exchanges]]
    )


def reset(value=""):
    st.session_state.pop("saved_case", None)
    st.session_state.pop("intake_token", None)
    st.session_state.request_text = value
    st.query_params.clear()


def analysis_message(state):
    n = len(state.get("postings", {}))
    done = len(state.get("analyses", {}))
    if not n:
        return (
            "No job advertisements returned"
            if state.get("status") == "no_results"
            else "Analysis unavailable"
        )
    if done == n:
        return (
            "No confirmed matches"
            if state.get("status") == "analysis_failed"
            else "No relevant jobs found"
        )
    return (
        f"We retrieved {n} unique job postings, but the analysis service could not process them."
        if not done
        else f"Partial analysis. The model processed {done} of {n} unique postings."
    )


def screen(runner=None, fixture_label=None):
    st.set_page_config(page_title="TalentScout · Market research", layout="wide")
    header()
    limit = None
    if fixture_label:
        st.caption(fixture_label)
    if runner is None:
        try:
            app_secrets = st.secrets.to_dict()
        except FileNotFoundError:
            app_secrets = {}
        config = configuration(app_secrets)
        limit = hosted_limit(app_secrets, config)
        missing = [k for k in REQUIRED if not config[k]]
        if not missing:
            try:
                runner = backend(config)
            except Exception:
                st.error(
                    "Research setup failed. Check the model name, worker count and local database permissions."
                )
                missing = ["setup"]
    else:
        missing = []
    # Combine a public locator with proof held by this browser. Never use a URL thread ID.
    cookie, _ = decode_xsrf_token_string(st.context.cookies.get("_streamlit_xsrf", ""))
    owner = cookie.hex() if cookie else st.session_state.setdefault("owner", secrets.token_hex(32))
    locator = st.query_params.get("research", "")
    run = browser_thread(locator, owner)
    try:
        snapshot = runner.snapshot(run) if runner and run else None
    except Exception:
        snapshot = None
    state = snapshot.values if snapshot else {}
    if state:
        st.session_state.review_plan = state.get("review", False)
    if locator and not state:
        st.query_params.pop("research", None)
        st.session_state.pop("intake_token", None)
        st.warning(
            "This research could not be restored in this browser. Review the request and try again."
        )
    if state and snapshot.next and not snapshot.interrupts:
        st.warning(
            "The last run stopped before completion. Review the search before starting again."
        )
        st.button("Edit search", on_click=reset, args=(state.get("original", ""),))
        st.button("Start new research", on_click=reset)
        return

    progress_area = st.empty()

    def execute(run_id, **args):
        try:
            phase = {
                "fetch_once": "Retrieving job advertisements",
                "decline": "Preparing your brief",
                "approve": "Preparing the search",
                "cancel": "Cancelling research",
            }.get(args.get("reply", {}).get("action"), "Understanding your hiring request")
            if args.get("retry_checkpoint"):
                phase = "Retrying analysis of saved postings"
            with progress_area.status(phase, expanded=True) as status:
                result = runner.run(run_id, event=progress, **args)
                if not result.values:
                    raise ValueError("No saved run")
                status.update(
                    label="Waiting for your input" if result.interrupts else "Research updated",
                    state="complete",
                )
        except Exception:
            if "initial" in args:
                st.query_params.pop("research", None)
                st.session_state.pop("intake_token", None)
                st.session_state.start_error = True
                st.rerun()
            st.error("Research was interrupted. Retry the current step or edit the search.")
            return
        st.rerun()

    if not state:
        reports = saved_reports()
        case = st.session_state.get("saved_case")
        if case in reports:
            preview, raw, doc = reports[case]
            results(preview, {}, {}, saved=(raw, doc))
            return
        st.html(
            """<div class="intro"><h2>Understand your hiring market</h2><p>Explore hiring demand, advertised salaries and the skills employers are looking for.</p></div>"""
        )
        capped = limit is not None and st.session_state.get("new_runs", 0) >= limit
        if st.session_state.pop("start_error", False):
            st.error(
                "Research could not start. Your request is saved here. Select Research market to retry."
            )
        form_token = st.session_state.setdefault("intake_token", secrets.token_hex(16))
        with st.form("intake"):
            request = st.text_area(
                "What role are you hiring for?",
                placeholder="Senior Software Engineer in Bengaluru",
                max_chars=2000,
                height=98,
                key="request_text",
            )
            with st.container(horizontal=True, vertical_alignment="center"):
                submitted = st.form_submit_button(
                    "Research market",
                    key=f"research_{form_token}",
                    type="primary",
                    icon=":material/search:",
                    disabled=bool(missing) or capped,
                )
                st.checkbox(
                    "Review search plan before fetching",
                    key="review",
                    value=st.session_state.get("review_plan", False),
                )
                st.form_submit_button("Clear input", on_click=reset, type="tertiary")
        with st.container(horizontal=True, vertical_alignment="center", gap="small"):
            st.caption("Try a search")
            for example in [
                "Data Analyst in Bengaluru",
                "Mechanical Engineer in Houston",
                "Registered Nurse in Toronto",
                "Engineer in Texas",
            ]:
                st.button(example, on_click=reset, args=(example,))
        preferred = runner.preferences.read(owner) if runner else None
        if runner:
            with st.expander("Search preferences" + (f" · {preferred}" if preferred else "")):
                st.caption(
                    "Remember a currency for this browser in matching markets. An explicit request takes precedence. Clearing browser cookies can disconnect a saved preference."
                )
                codes = sorted(set(LOCAL_CURRENCY.values()))
                choice = st.selectbox(
                    "Preferred currency", codes, index=codes.index(preferred) if preferred else None
                )
                if st.button("Remember currency", disabled=not choice):
                    runner.preferences.save(owner, choice)
                    st.rerun()
                if preferred and st.button("Clear preference"):
                    runner.preferences.save(owner, None)
                    st.rerun()
        else:
            with st.expander("Enable live research"):
                st.write(
                    "You can explore saved reports below. For a live search, configure Gemini and Adzuna access using the setup instructions in the README."
                )
        if capped:
            st.info(
                "This session has reached its live research limit. Saved briefs remain available."
            )
        if submitted and not missing and not capped:
            if not request.strip():
                st.warning("Enter a role and location to begin.")
            elif admit_run(st.session_state, form_token, limit):
                st.session_state.review_plan = st.session_state.review
                locator = secrets.token_hex(16)
                st.query_params["research"] = locator
                execute(
                    browser_thread(locator, owner),
                    initial={
                        **start_state(request, st.session_state.review),
                        "preferred_currency": preferred,
                    },
                )
            else:
                st.info("This request was already submitted. Review the request before retrying.")
                st.session_state.pop("intake_token", None)
        previews(reports)
        return

    if snapshot.interrupts:
        pause = snapshot.interrupts[0]
        data = pause.value
        st.caption("Your hiring request")
        st.text(state["original"])
        for e in state["exchanges"]:
            st.text(" ".join(e["questions"]) + "\n" + e["answer"])
        if data["kind"] == "quota":
            q = data["query"]
            exhausted = runner.usage and runner.usage.counts()[0] >= runner.usage.policy.local_limit
            enough = data["relevant"] >= state["minimum"]
            st.subheader("Review the next search")
            st.text(f"{q['title']} · {q['location']} ({q['country'].upper()})")
            st.write(
                f"Round {data['round']} · Page {data['page']} · Past {q['days']} days · Up to {data['size']} ads"
            )
            if state["logs"]:
                st.write(
                    f"{data['relevant']} relevant ads from {len(state['postings'])} unique postings so far. The target is {state['plan']['target']}. Another {'page' if data['page'] > 1 else 'broader search'} could increase coverage."
                )
            st.caption("This uses one call even if the request fails. Automatic retries are off.")
            if enough:
                st.caption("The minimum sample is ready. You can finish now.")
            with st.form(pause.id, enter_to_submit=False):
                accept = st.form_submit_button(
                    "Fetch one page",
                    type="secondary" if enough else "primary",
                    disabled=bool(exhausted),
                )
                decline = st.form_submit_button(
                    "Finish with current results" if state["logs"] else "Cancel",
                    type="primary" if enough else "secondary",
                )
            st.button(
                "Edit search", on_click=reset, args=(draft(state["original"], state["exchanges"]),)
            )
            if accept or decline:
                execute(
                    run,
                    interrupt_id=pause.id,
                    reply={"action": "fetch_once" if accept else "decline"},
                )
            return
        with st.form(pause.id):
            if data["kind"] == "clarification":
                st.subheader("Narrow your search")
                for q in data["questions"]:
                    st.write(escape(q))
                answer = st.text_area("Your clarification", max_chars=2000)
                payload = {"action": "continue", "answer": answer}
            else:
                st.subheader("Review the search plan")
                p, req = data["plan"], data["request"]
                st.write(escape(req["role"]) + " · " + escape(req["location"]))
                maximum = min(60, req.get("max_age_days") or 60)
                st.caption(f"Initial window {p['days']} days · Maximum window {maximum} days.")
                if req["constraints"]:
                    st.text(" · ".join(req["constraints"]))
                titles = st.multiselect("Eligible titles", p["titles"], default=p["titles"])
                target = st.number_input("Target relevant postings", 1, 300, p["target"])
                payload = {"action": "approve", "edits": {"titles": titles, "target": target}}
            send = st.form_submit_button(
                "Continue" if data["kind"] == "clarification" else "Approve plan", type="primary"
            )
            cancel = st.form_submit_button("Cancel")
        if cancel:
            execute(run, interrupt_id=pause.id, reply={"action": "cancel"})
        elif send:
            if data["kind"] == "clarification" and not answer.strip():
                st.warning("Enter your clarification before continuing.")
            elif data["kind"] == "plan" and not titles:
                st.warning("Select at least one title.")
            else:
                execute(run, interrupt_id=pause.id, reply=payload)
    else:
        missing_ids = state["postings"].keys() - state["analyses"].keys()
        if (
            missing_ids
            and state["status"] in {"analysis_failed", "completed_with_limitations"}
            and not snapshot.next
        ):
            if state.get("brief"):
                st.warning(
                    state["brief"]["notes"]["warnings"][0]
                    if state["brief"]["notes"].get("model_analysed") is not None
                    else analysis_message(state)
                )
            else:
                st.warning(analysis_message(state))
            failures = state.get("diagnostics", [])
            if failures:
                st.write(MESSAGES[failures[-1]["category"]])
            if (
                state.get("retry_count", 0) < MAX_RETRIES
                and state.get("model_calls", 0) < MAX_CALLS
            ):
                st.caption(
                    f"{len(state['postings'])} postings have already been retrieved. Retrying analysis will reuse them without requesting additional job listings. Only the {len(missing_ids)} unprocessed records will be sent to the model."
                )
                if st.button("Retry analysis using saved postings"):
                    execute(run, retry_checkpoint=snapshot.config["configurable"]["checkpoint_id"])
            else:
                st.info("The analysis retry limit for this research has been reached.")
        if state.get("brief"):
            brief = MarketBrief.model_validate(state["brief"])
            if "skills_reason" not in state["brief"]["recommendation"]:
                st.info(
                    "Historical brief. The original classifications and recommendations are preserved. New research uses updated evidence checks."
                )
            if fixture_label:
                brief = brief.model_copy(
                    update={
                        "source": fixture_label,
                        "source_url": "",
                        "summary": brief.summary.replace(
                            "The Adzuna sample", "The synthetic test sample", 1
                        ),
                    }
                )

            scoped, _ = scoped_analyses(state)
            results(brief, state["postings"], {**scoped, **state.get("limited", {})})
        else:
            error = state["logs"][-1].get("error") if state["logs"] else ""
            heading = {
                "provider_unavailable": "Search interrupted",
                "analysis_failed": analysis_message(state),
                "no_results": analysis_message(state),
                "cancelled": "Research cancelled",
                "needs_input": "More detail needed",
                "unsupported_country": "Location outside coverage",
            }.get(state["status"], "Research paused")
            if not missing_ids:
                st.subheader("Review your search" if "400" in (error or "") else heading)
            for warning in state["warnings"]:
                if missing_ids and (
                    warning in MESSAGES.values()
                    or warning.startswith(
                        (
                            "No confirmed matches",
                            "Some postings could not",
                            "The analysis service could not process",
                        )
                    )
                ):
                    continue
                st.write(escape(friendly(warning)))
            value = draft(state["original"], state["exchanges"])
            st.text(value)
            if state.get("postings"):
                st.caption(
                    f"{len(state['postings'])} unique postings · {len(state['analyses'])} analysed · {sum(a['relevance'] == 'unknown' for a in state['analyses'].values())} uncertain before location and date checks"
                )
            st.button("Edit search", on_click=reset, args=(value,), type="primary")
            st.button("Start new research", on_click=reset)
