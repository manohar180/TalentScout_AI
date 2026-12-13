"""Replays of sparse provider input and failed starts. No credentials required."""

from types import SimpleNamespace

import pytest
from streamlit.testing.v1 import AppTest

from scout.analytics import aggregate, scoped_analyses, verify_match
from scout.normalise import normalise
from scout.report import outlook
from scout.schema import PostingAnalysis

from .fixtures import DATE, fixture_runner, row


@pytest.mark.parametrize(
    "text,low,high,period",
    [
        ("Annual salary: ₹20,00,000", 2000000, 2000000, "year"),
        ("Monthly salary: ₹1,50,000", 150000, 150000, "month"),
        ("Annual base salary: $100,000", 100000, 100000, "year"),
        ("₹18 lakh p.a.", 1800000, 1800000, "year"),
        ("INR 15-25 lakhs per annum", 1500000, 2500000, "year"),
        ("$40–$60/hour", 40, 60, "hour"),
        ("£50,000 per annum", 50000, 50000, "year"),
        ("€60,000–€80,000 annually", 60000, 80000, "year"),
    ],
)
def test_salary_period(text, low, high, period):
    p = normalise(row(1, description=text), "us")
    assert (p.pay_low, p.pay_high, p.period) == (low, high, period)


def test_mismatched_pay_period():
    assert not normalise(row(1, description="Monthly salary: $100,000 per year"), "us").period


def decision(**changes):
    return PostingAnalysis.model_validate(
        dict(id="a", skills=[], reason="Snippet lacks duties.", relevance="unknown") | changes
    )


@pytest.mark.parametrize(
    "role,title,city",
    [
        ("Senior Software Engineer", "Sr. Software Engineer", "Bengaluru"),
        ("Senior Software Engineer", "Software Engineer - Senior", "Bengaluru"),
        ("Senior Software Engineer", "Senior Software Developer", "Bengaluru"),
        ("Data Analyst", "Data Analyst", "Bengaluru"),
        ("Registered Nurse", "Registered Nurse", "Toronto"),
        ("Mechanical Engineer", "Mechanical Engineer", "Houston"),
        ("Truck Driver", "Truck Driver", "Austin"),
        ("Marine Acoustician", "Marine Acoustician", "Halifax"),
    ],
)
def test_sparse_local_match(role, title, city):
    p = row(
        1,
        title=title,
        description="About the company",
        location=city.replace("Bengaluru", "Bangalore"),
    )
    state = dict(
        request=dict(role=role, location=city, geography="locality", constraints=[]),
        logs=[dict(query=dict(days=30), error=None)],
        postings={"a": p},
        analyses={"a": decision().model_dump()},
        as_of=DATE,
    )
    assert scoped_analyses(state)[0]["a"]["relevance"] == "relevant"
    state["request"]["constraints"] = ["hybrid"]
    assert scoped_analyses(state)[0]["a"]["relevance"] == "unknown"
    state["request"]["constraints"] = []
    p["location"] = "Unrelated town"
    assert scoped_analyses(state)[0]["a"]["relevance"] == "unknown"


def test_close_role_needs_context():
    duty = "Build and maintain software services"
    a = decision(relevance="relevant", match="equivalent", evidence=[duty])
    role = "Senior Software Engineer"
    assert (
        verify_match(
            a, role, row(1, title="Senior Backend Software Engineer", description=duty)
        ).relevance
        == "relevant"
    )
    assert (
        verify_match(a, role, row(1, title="Junior Software Engineer", description=duty)).relevance
        == "irrelevant"
    )
    assert (
        verify_match(a, role, row(1, title="Software Engineer III", description=duty)).relevance
        == "unknown"
    )


def test_title_only_and_verified_aliases():
    text = "JS JavaScript NodeJS Node.js ReactJS React.js Postgres K8s Kubernetes AWS Amazon Web Services SpringBoot PowerBI MS Excel CI-CD RESTful APIs. NoSQL. No Python required. We excel at service."
    p = normalise(row(1, title="JavaScript Azure Engineer", description=text), "us")
    m = aggregate(
        {p.id: p.model_dump()},
        {p.id: decision(id=p.id, relevance="relevant", match="direct").model_dump()},
        DATE,
    )
    assert m.title_skills == {"Azure": [p.id]}
    assert set(m.skills) == {
        "JavaScript",
        "Node.js",
        "React",
        "PostgreSQL",
        "Kubernetes",
        "AWS",
        "Spring Boot",
        "Power BI",
        "Microsoft Excel",
        "CI/CD",
        "REST API",
        "NoSQL",
    }
    assert all(ids == [p.id] for ids in m.skills.values())
    assert all(quotes[p.id] in text for quotes in m.skill_evidence.values())


@pytest.mark.parametrize(
    "n,employers,recent,category,confidence",
    [
        (8, 6, 4, "Competitive", "Low"),
        (23, 20, 7, "Competitive", "Medium"),
        (40, 20, 25, "Hard to fill", "Medium"),
        (40, 3, 3, "Favourable", "Medium"),
    ],
)
def test_demand(n, employers, recent, category, confidence):
    sample = SimpleNamespace(
        relevant_ids=range(n),
        employers={i: list(range(i, n, employers)) for i in range(employers)},
        age_groups={"Under 7 days": range(recent), "Unknown or future": []},
    )
    signal = outlook(sample, 1)
    assert (signal.category, signal.confidence) == (category, confidence)
    assert str(n) in signal.reason


def test_start_retry_and_stale_locator(monkeypatch):
    runner, brain, _ = fixture_runner()
    execute = runner.run

    def fail(*args, **kwargs):
        raise RuntimeError("interrupted")

    monkeypatch.setattr(runner, "run", fail)
    app = AppTest.from_string(
        "import streamlit as st\nfrom scout.ui import screen\nscreen(st.session_state.runner,'fixture')",
        default_timeout=20,
    )
    app.session_state.runner = runner
    app.query_params["research"] = "broken"
    app.run()
    assert app.warning
    app.text_area[0].set_value("Engineer, Texas")
    app.checkbox[0].check()
    app.button[0].click().run()
    assert app.error and app.text_area[0].value == "Engineer, Texas" and app.checkbox[0].value
    monkeypatch.setattr(runner, "run", execute)
    app.button[0].click().run()
    app.run()
    assert (
        not app.exception and brain.intakes == 1 and app.text_area[0].label == "Your clarification"
    )
