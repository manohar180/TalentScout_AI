"""Read-only report previews and presentation components for Streamlit."""

from html import escape
from pathlib import Path

import streamlit as st

from .config import ROOT
from .schema import DISPLAY_MINIMUM, MarketBrief


def saved_reports(folder: Path = ROOT / "samples"):
    reports = {}
    for case in ("clear_request", "ambiguous_request"):
        try:
            path = folder / case
            raw = (path / "brief.json").read_bytes()
            doc = (path / "brief.md").read_text(encoding="utf8")
            brief = MarketBrief.model_validate_json(raw)
            if doc.strip() and brief.notes.searches:
                reports[case] = (brief, raw, doc)
        except (OSError, ValueError):
            continue
    return reports


def header():
    st.html(
        f"<style>{Path(__file__).with_name('workspace.css').read_text(encoding='utf8')}</style>"
    )
    st.html(
        """<header class="scout-header"><div class="brand"><span aria-hidden="true"><i></i><i></i><i></i></span><h1>TalentScout</h1></div><span>Hiring research</span></header>"""
    )


def previews(reports):
    if not reports:
        return
    st.html(
        '<div class="section-title"><h3>Explore saved briefs</h3><span>Read without a live search</span></div>'
    )
    for col, (case, (brief, _, _)) in zip(st.columns(len(reports)), reports.items(), strict=True):
        with col.container(border=True, key="preview_" + case):
            m = brief.metrics
            st.html(f"""<div class="sample"><small>Saved report &nbsp; · &nbsp; {brief.as_of:%d %b %Y}</small>
            <h4>{escape(brief.role)}</h4><div>{escape(brief.location)} &nbsp; · &nbsp; {len(m.relevant_ids)} relevant ads &nbsp; · &nbsp; {len(m.employers)} employers</div></div>""")
            st.button(
                "Open brief",
                icon=":material/arrow_forward:",
                key="open_" + case,
                on_click=select_preview,
                args=(case,),
            )


def select_preview(case):
    st.session_state["saved_case"] = case


def distribution(pay):
    if pay.count < DISPLAY_MINIMUM:
        return
    span = pay.maximum - pay.minimum
    if span == 0:
        st.text("All observed midpoints equal " + pay.display["median"])
        return

    def at(amount):
        return 100 * (amount - pay.minimum) / span

    st.html(f"""<div class="distribution">
    <strong>Advertised salary midpoints</strong><div class="scale">
      <i style="left:{at(pay.q25):.5f}%;width:{at(pay.q75) - at(pay.q25):.5f}%"></i>
      <b style="left:{at(pay.median):.5f}%"></b></div>
    <div class="bounds"><span>{escape(pay.display["minimum"])}</span><span>{escape(pay.display["maximum"])}</span></div>
    <p>Green shows the middle 50%. The black line marks the median.</p>
    </div>""")


def next_step(b):
    m = b.metrics
    if b.recommendation.skills:
        skill = b.recommendation.skills[0]
        return f"Ask the hiring team for a work example that demonstrates {skill} before making it a screening criterion."
    if m.skills:
        skill = next(iter(m.skills))
        return f"Check whether {skill} is essential for {b.role}. It appeared in {len(m.skills[skill])} of {len(m.description_ids)} descriptions."
    return f"Review full {b.role} descriptions in {b.location} before setting skill requirements."
