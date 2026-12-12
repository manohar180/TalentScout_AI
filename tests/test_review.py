"""Offline regressions for the manual research review."""

import httpx
import pytest
from pydantic import ValidationError

from scout.analytics import aggregate, compensation, verify_match
from scout.normalise import normalise
from scout.provider import Adzuna, ProviderError
from scout.report import markdown
from scout.schema import MarketBrief, PostingAnalysis, SearchQuery

from .fixtures import DATE, begin, fixture_runner, row
from .test_quota import guarded


def grouped(terms):
    description = " | ".join(terms)
    p = normalise(row(1, description=description), "us")
    a = PostingAnalysis(
        id=p.id,
        relevance="relevant",
        reason="Care role",
        skills=[dict(term=t, excerpt=t, kind="skill") for t in terms],
    )
    return aggregate({p.id: p.model_dump()}, {p.id: a.model_dump()}, DATE)


@pytest.mark.parametrize(
    "terms,expected",
    [
        (
            ["JS", "JavaScript", "Java", "Postgres", "PostgreSQL", "SQL", "NoSQL"],
            {"JavaScript", "Java", "PostgreSQL", "SQL", "NoSQL"},
        ),
        (["C", "C++", "C#", "React Native", "React"], {"C", "C++", "C#", "React", "React Native"}),
        (
            [
                "MS Excel",
                "Microsoft Excel",
                "AWS",
                "Amazon Web Services",
                "Google Cloud Platform",
                "GCP",
            ],
            {"Microsoft Excel", "AWS", "GCP"},
        ),
        (
            ["CPR", "Cardiopulmonary Resuscitation", "Patient assessment", "Conflict resolution"],
            {"CPR", "Patient assessment", "Conflict resolution"},
        ),
    ],
)
def test_alias_groups(terms, expected):
    m = grouped(terms)
    assert set(m.skills) == expected and all(len(ids) == 1 for ids in m.skills.values())


def test_non_skills_and_sentences():
    m = grouped(
        [
            "CDL-A",
            "Class A CDL",
            "Registered Nurse licence",
            "Five years of experience",
            "Bachelor’s degree in Computer Science",
            "Design, build and own production-grade AI agent features",
            "You will create excellent patient experiences",
            "Manage a fleet of delivery vehicles",
            "Safe driving",
        ]
    )
    assert list(m.skills) == ["Safe driving"]
    assert len(m.qualifications) == 4
    assert "Education · Bachelor’s degree in Computer Science" in m.qualifications
    assert len(m.qualifications["Licence · Class A CDL"]) == 1


@pytest.mark.parametrize(
    "title",
    [
        "DevOps Engineer",
        "Frontend Developer",
        "Backend Developer",
        "Software Engineer",
        "Deployment Engineer",
    ],
)
def test_keyword_overlap_insufficient(title):
    a = PostingAnalysis(
        id="x", relevance="relevant", match="direct", reason="Mentions deployment", skills=[]
    )
    assert (
        verify_match(
            a,
            "Forward Deployed Engineer",
            dict(title=title, description="Own CI/CD and deployments"),
        ).relevance
        == "unknown"
    )


def test_equivalent_requires_verified_distinct_duties():
    duties = ["implement solutions on customer sites", "adapt product code to customer workflows"]
    a = PostingAnalysis(
        id="x",
        relevance="relevant",
        match="equivalent",
        reason="Customer delivery",
        skills=[],
        evidence=duties,
    )
    p = dict(title="Field Solutions Engineer", description=" and ".join(duties))
    assert verify_match(a, "Forward Deployed Engineer", p).match == "equivalent"
    p["description"] = duties[0]
    assert verify_match(a, "Forward Deployed Engineer", p).relevance == "unknown"
    a.relevance = "irrelevant"
    assert verify_match(a, "Forward Deployed Engineer", p).relevance == "irrelevant"


def test_pay_breakdown():
    clauses = [
        "USD 1000/month",
        "USD 24000/year",
        "USD 36000/year",
        "USD 4000 monthly",
        "USD 60000/year",
        "up to USD 1/hour",
        "USD 60",
        "30/year",
        "USD 5-2/hour",
        "GBP 50/year",
        "USD 6/hour",
    ]
    rows = [row(i, description="Salary: " + clause + ".") for i, clause in enumerate(clauses)]
    rows.extend(
        [
            row(11),
            row(12, salary_is_predicted=True, salary_min=100),
            row(13, contract_time="part_time", description="Salary: USD 2000/year."),
            row(14, salary_is_predicted="0", salary_min=300),
            row(15, salary_is_predicted=False, salary_min=400, salary_max=450),
        ]
    )
    p = compensation([normalise(x, "us") for x in rows], "USD")
    assert (p.q25, p.median, p.q75) == (24000, 36000, 48000)
    assert len(p.disclosed_ids) == 14 and p.predicted_ids == ["ad-us-12"]
    assert len(p.annualised_ids) == 2 and p.period == "year"
    assert set(p.exclusions) == {
        "Open-ended salary",
        "Pay period unavailable",
        "Currency unavailable",
        "Invalid range",
        "Incompatible currency",
        "Different pay period",
        "Different employment basis",
        "Incomplete range",
        "Pay period and currency unavailable",
    }
    b = MarketBrief.model_validate(begin(fixture_runner(rows, rounds=1)[0]).values["brief"])
    assert b.recommendation.salary_band == (24000, 48000)
    assert "36,000.00" in markdown(b) and "Open-ended salary" in markdown(b)
    assert b.metrics.compensation.exclusions == p.exclusions
    bad = b.model_dump()
    bad["metrics"]["compensation"]["exclusions"] = {}
    with pytest.raises(ValidationError):
        MarketBrief.model_validate(bad)


def test_low_diversity_and_evidence():
    rows = [
        row(i, description="SQL SQL SQL", company={"display_name": "One Clinic"}) for i in range(6)
    ]
    b = MarketBrief.model_validate(begin(fixture_runner(rows, rounds=1)[0]).values["brief"])
    assert len(b.metrics.skills["SQL"]) == 6 and not b.recommendation.skills
    assert "2 named employers" in b.recommendation.skills_reason
    bad = b.model_dump()
    bad["insights"][0]["denominator"] += 1
    with pytest.raises(ValidationError):
        MarketBrief.model_validate(bad)


def test_region_rejection_and_local_validation(caplog):
    calls = []

    def reply(req):
        calls.append(req)
        return httpx.Response(400, text="privatebody")

    provider = Adzuna("secretid", "secretkey", httpx.MockTransport(reply))
    q = SearchQuery(
        title="Driver & operator", country="us", location="Texas", geography="region", days=30
    )
    for title, page, size in [
        ("???", 1, 25),
        ("x", 0, 5),
        ("x", 1, 51),
        ("x", True, 1),
        ("x\ny", 1, 5),
    ]:
        with pytest.raises(ProviderError):
            provider.page(q.model_copy(update={"title": title}), page, size)
    assert not calls
    with pytest.raises(ProviderError, match="Invalid search"):
        provider.page(q, 1, 50)
    assert len(calls) == 1 and calls[0].url.params["where"] == "Texas"
    assert calls[0].url.params["what"] == q.title
    assert all(x not in caplog.text for x in ["secretkey", "secretid", "privatebody", "Texas"])


def test_protected_400_preserves_clarification(tmp_path):
    runner, provider, calls = guarded(tmp_path, 400)
    pause = begin(runner, "Engineer, Texas").interrupts[0]
    pause = runner.run(
        "test", interrupt_id=pause.id, reply={"answer": "Mechanical engineer, Houston"}
    ).interrupts[0]
    for _ in range(2):
        state = runner.run("test", interrupt_id=pause.id, reply={"action": "fetch_once"}).values
    assert len(calls) == 1 and state["original"] == "Engineer, Texas"
    assert "Houston" in state["exchanges"][0]["answer"]
    assert "400" in state["logs"][-1]["error"]
