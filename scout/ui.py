import secrets

import streamlit as st
from streamlit.web.server.starlette.starlette_app_utils import decode_xsrf_token_string

from .graph import start_state
from .report import escape, markdown
from .runtime import REQUIRED, browser_thread, configuration, live_runner
from .schema import MarketBrief


@st.cache_resource
def backend(config):
    return live_runner(config)


EVENTS = {
    "understand": "Interpreted the request",
    "plan": "Prepared the search plan",
    "choose": "Validated the model’s search call",
    "broaden": "Too few relevant ads. Broadened the search.",
    "aggregate": "Calculated evidence and coverage",
    "report": "Prepared the brief",
    "clarify": "Saved clarification",
    "approve": "Saved plan approval",
}


def progress(name, update):
    if name == "fetch":
        item = update["logs"][-1]
        st.write(
            f"Round {item['round']}, page {item['page']} · {item['retrieved']} retrieved, {item['added']} new."
        )
    elif name == "assess":
        st.write(f"{update['relevant_count']} unique relevant advertisements so far.")
    elif name in EVENTS:
        st.write(EVENTS[name])


def results(b: MarketBrief, postings: dict, analyses: dict):
    m, p, r = b.metrics, b.metrics.compensation, b.recommendation
    st.subheader(f"{escape(b.role)} · {escape(b.location)}")
    st.caption(f"Market brief · {b.as_of.date()} UTC")
    st.write(escape(b.summary))
    ads, employers, coverage = st.columns(3)
    ads.metric("Relevant ads", len(m.relevant_ids))
    employers.metric("Named employers", len(m.employers))
    coverage.metric("Disclosed pay", f"{p.disclosure_rate:.0%}")
    with st.container(border=True):
        st.markdown(f"#### {b.outlook.category}")
        st.write(b.outlook.reason)
        st.caption(f"{b.outlook.confidence} confidence · Demand-side hiring outlook")
    st.subheader("Compensation")
    if p.median is not None:
        st.write(f"Median advertised midpoint **{p.median:,.2f} {p.currency} per {p.period}**")
        st.write(f"Middle 50% · {p.q25:,.2f} to {p.q75:,.2f}")
    st.write(r.salary_reason)
    st.caption(
        f"{len(p.midpoints)} of {len(m.relevant_ids)} relevant ads supplied comparable pay ({p.comparable_coverage:.1%})."
    )
    left, right = st.columns(2)
    for col, title, data, unit in [
        (left, "Observed skills", m.skills, "Descriptions"),
        (right, "Hiring employers", m.employers, "Ads"),
    ]:
        with col:
            st.subheader(title)
            if data:
                st.dataframe(
                    [{title: name, unit: len(ids)} for name, ids in list(data.items())[:8]],
                    hide_index=True,
                    width="stretch",
                )
            else:
                st.caption("No supporting observations.")
    st.caption(
        f"Skill counts cover {len(m.description_ids)} available descriptions. Each ad contributes at most once per skill."
    )
    st.subheader("Writing the job description")
    st.write("Suggested title · " + escape(r.title))
    st.write("Lead with · " + (", ".join(map(escape, r.skills)) or "Insufficient skill evidence."))
    if r.salary_band:
        st.write(
            f"Suggested pay band · {r.salary_band[0]:,.2f}–{r.salary_band[1]:,.2f} {p.currency} per {p.period}"
        )
    with st.expander("Findings and supporting evidence"):
        for i in b.insights:
            st.write(escape(i.finding))
            st.caption(f"{i.confidence} confidence · {len(i.ids)}/{i.denominator} · {i.metric_id}")
            st.text(", ".join(i.ids) or "No supporting ads.")
        if p.midpoints:
            st.dataframe(
                [
                    {"Evidence ID": k, f"Midpoint ({p.currency}/{p.period})": v}
                    for k, v in p.midpoints.items()
                ],
                hide_index=True,
                width="stretch",
            )
        pid = st.selectbox("Inspect a supporting posting", m.relevant_ids, index=None)
        if pid:
            posting = postings[pid]
            st.text(
                " · ".join(
                    filter(None, [posting["title"], posting["employer"], posting["location"]])
                )
            )
            st.caption(posting["created"] or "Posting date unavailable")
            st.text(analyses[pid]["reason"])
            for skill in analyses[pid]["skills"]:
                st.text(f"{skill['kind'].capitalize()} · {skill['term']}\n“{skill['excerpt']}”")
            st.html(
                '<a href="https://www.adzuna.co.uk/" style="display:inline-block;min-width:116px;font-size:23px;font-weight:bold;color:#176b59">Adzuna</a>'
            )
            if posting["url"]:
                st.link_button("Open source posting", posting["url"])
    with st.expander("Search history, coverage and assumptions"):
        st.text(b.notes.original)
        for e in b.notes.exchanges:
            st.text(" ".join(e.questions) + "\n" + e.answer)
        for log in b.notes.searches:
            st.text(
                f"Round {log.round} · {log.query.title} · {log.query.location} · {log.query.days} days · "
                f"page {log.page} · {log.valid}/{log.retrieved} valid · {log.added} new · provider matches {log.matches}"
            )
        st.write(f"{b.notes.analysed} analysed out of {b.notes.unique} unique postings.")
        for item in [*b.notes.assumptions, *b.notes.warnings]:
            st.write(escape(item))
        st.write({k: len(v) for k, v in m.age_groups.items()})
    st.caption(f"Vacancy and pay data from [{b.source}]({b.source_url})")
    left, right = st.columns(2)
    left.download_button(
        "Download Markdown", markdown(b), "market-brief.md", "text/markdown", on_click="ignore"
    )
    right.download_button(
        "Download JSON",
        b.model_dump_json(indent=2),
        "market-brief.json",
        "application/json",
        on_click="ignore",
    )


def screen(runner=None, fixture_label=None):
    st.set_page_config(page_title="TalentScout · Market research", layout="centered")
    st.html("""<style>
        [data-testid="stMainBlockContainer"] {padding-top:3.8rem;}
        [data-testid="stForm"] {background:#fff;}
        .scout-header {border-top:4px solid #176b59;border-bottom:1px solid #d4ddd7;padding:1.2rem 0 1.4rem;margin-bottom:.7rem}
        .scout-header h1 {font-size:2.1rem;letter-spacing:-.04em;padding:0;color:#194d40}
        .scout-header p {margin:.3rem 0 0;color:#4c6157}
        </style><header class="scout-header"><h1>TalentScout</h1><p>Talent market research for hiring teams</p></header>""")
    if fixture_label:
        st.caption(fixture_label)
    if runner is None:
        config = configuration()
        missing = [k for k in REQUIRED if not config[k]]
        if not missing:
            try:
                runner = backend(config)
            except Exception:
                st.error(
                    "Research setup failed. Check the model name, worker count and local database permissions."
                )
                return
    else:
        missing = []
    if runner and runner.usage:
        total, _ = runner.usage.counts()
        st.caption(
            f"Adzuna · Estimated {max(0, 25 - total)}/25 calls left · Each request needs approval"
        )
    # Combine a public locator with proof held by this browser. Never use a URL thread ID.
    cookie, _ = decode_xsrf_token_string(st.context.cookies.get("_streamlit_xsrf", ""))
    owner = cookie.hex() if cookie else st.session_state.setdefault("owner", secrets.token_hex(32))
    locator = st.query_params.get("research", "")
    run = browser_thread(locator, owner)
    snapshot = runner.snapshot(run) if runner and run else None
    state = snapshot.values if snapshot else {}

    def execute(run_id, **args):
        try:
            with st.status("Research in progress", expanded=True) as status:
                result = runner.run(run_id, event=progress, **args)
                status.update(
                    label="Waiting for your input" if result.interrupts else "Research updated",
                    state="complete",
                )
        except Exception:
            st.error("The local research session was interrupted. Start a fresh search to retry.")
            return
        st.rerun()

    if not state:
        with st.form("intake"):
            st.subheader("What role are you hiring for?")
            request = st.text_area(
                "What role are you hiring for?",
                placeholder="Senior Data Analyst in Bengaluru, full-time, hybrid",
                max_chars=2000,
                height=100,
                label_visibility="collapsed",
            )
            st.checkbox("Review search plan before fetching", key="review")
            submitted = st.form_submit_button(
                "Research market", type="primary", disabled=bool(missing)
            )
        st.caption("Example requests · Data Analyst, Bangalore · Registered nurse in Toronto")
        if missing:
            st.info(
                "To enable live research, set "
                + ", ".join(missing)
                + " in the local .env file, then refresh."
            )
        elif submitted:
            if not request.strip():
                st.warning("Enter a role and location to begin.")
            else:
                locator = secrets.token_hex(16)
                st.query_params["research"] = locator
                execute(
                    browser_thread(locator, owner),
                    initial=start_state(request, st.session_state.review),
                )
        return

    if snapshot.interrupts:
        pause = snapshot.interrupts[0]
        data = pause.value
        st.caption("Original request")
        st.text(state["original"])
        for e in state["exchanges"]:
            st.text(" ".join(e["questions"]) + "\n" + e["answer"])
        if data["kind"] == "quota":
            q = data["query"]
            st.subheader("Confirm one Adzuna request")
            st.text(f"{q['title']} · {q['location']} ({q['country'].upper()})")
            st.write(
                f"Round {data['round']} · Page {data['page']} · Past {q['days']} days · Up to {data['size']} ads"
            )
            if state["logs"]:
                st.write(
                    f"{data['relevant']} relevant ads so far. Additional data requires another API call."
                )
            st.caption("This uses one call even if the request fails. Automatic retries are off.")
            with st.form(pause.id):
                accept = st.form_submit_button(
                    "Fetch one page", type="primary", disabled=total >= 25
                )
                decline = st.form_submit_button(
                    "Finish with current results" if state["logs"] else "Cancel"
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
                st.subheader("A couple of details will help narrow the search.")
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
        if state.get("brief"):
            if state["status"] == "completed_with_limitations":
                st.caption("Completed with limitations · See search history for coverage.")
            brief = MarketBrief.model_validate(state["brief"])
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
            results(brief, state["postings"], state["analyses"])
        else:
            st.subheader(state["status"].replace("_", " ").capitalize())
            for warning in state["warnings"]:
                st.write(escape(warning))
            if state["status"] == "running":
                st.info("Execution stopped between checkpoints. Start a new search to retry.")
        if st.button("Start new research"):
            st.query_params.clear()
            st.rerun()
