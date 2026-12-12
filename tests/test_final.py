"""Regression fixtures for the offline submission review."""

import re
import sqlite3
from pathlib import Path

import pytest

from scout.analytics import verify_match
from scout.config import RequestPolicy
from scout.graph import start_state
from scout.model import Gemini
from scout.normalise import normalise
from scout.quota import ProviderError, Usage
from scout.schema import PostingAnalysis, Selection

from .fixtures import DATE, begin, fixture_runner, row


def test_migrate_ledger_in_place_and_protect_automatic_mode(tmp_path):
    path = tmp_path / "legacy.sqlite"
    with sqlite3.connect(path) as db:
        db.execute(
            "CREATE TABLE attempts(id TEXT PRIMARY KEY, legacy INTEGER NOT NULL, started TEXT DEFAULT CURRENT_TIMESTAMP)"
        )
        db.execute("INSERT INTO attempts VALUES('token',1,'2025-09-12')")
    policy = RequestPolicy.load({"ADZUNA_LOCAL_LIMIT": "2", "REQUIRE_FETCH_CONFIRMATION": "false"})
    usage = Usage(path, policy=policy)
    assert usage.counts() == (1, 1) and not policy.require_fetch_confirmation
    with pytest.raises(ProviderError, match="already"):
        usage.reserve("token", False)
    usage.reserve("next", False)
    with pytest.raises(ProviderError):
        usage.reserve("third", False)
    assert Usage(path).counts() == (2, 1)
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT * FROM attempts WHERE id='token'").fetchone() == (
            "token",
            1,
            "2025-09-12",
        )
    assert RequestPolicy.load({"LOW_QUOTA": "true"}).require_fetch_confirmation


def test_ten_posting_skill_counts():
    descriptions = [
        "SQL, SQL, Python and PostgreSQL",
        "NoSQL MySQL Postgres",
        "MS Excel and Excel",
        "No Python experience required.",
        "JavaScript React Native",
        "Embedded programming in C, C++ and C#",
        "R programming and Go programming",
        "React, Java and Node.js",
        "Python and SQL using PySpark",
        "Go to market. Vitamin C. R & D. Excel at communication.",
    ]
    runner, _, _ = fixture_runner(
        [row(i, description=x) for i, x in enumerate(descriptions)], rounds=1
    )
    m = begin(runner).values["brief"]["metrics"]
    expected = dict.fromkeys(
        [
            "Microsoft Excel",
            "NoSQL",
            "MySQL",
            "JavaScript",
            "React Native",
            "C",
            "C++",
            "C#",
            "R",
            "Go",
            "React",
            "Java",
            "Node.js",
            "PySpark",
        ],
        1,
    )
    expected.update(SQL=2, Python=2, PostgreSQL=2)
    assert {k: len(ids) for k, ids in m["skills"].items()} == expected
    for name, by_id in m["skill_evidence"].items():
        assert set(by_id) == set(m["skills"][name])
        for pid, quote in by_id.items():
            assert quote in descriptions[int(pid.split("-")[-1])]


@pytest.mark.parametrize(
    "text,currency,lo,hi,period",
    [
        ("₹8–12 LPA", "INR", 800000, 1200000, "year"),
        ("₹8.5 lakh to ₹12 lakh per annum", "INR", 850000, 1200000, "year"),
        ("INR 600,000 per year plus benefits", "INR", 600000, 600000, "year"),
        ("₹50,000 per month", "INR", 50000, 50000, "month"),
        ("₹6,00,000 annually", "INR", 600000, 600000, "year"),
        ("12 LPA", "INR", 1200000, 1200000, "year"),
        ("$60/hr", "USD", 60, 60, "hour"),
        ("$45–$55 per hour", "USD", 45, 55, "hour"),
        ("$80k–$100k per year depending on experience", "USD", 80000, 100000, "year"),
        ("$90,000 annually", "USD", 90000, 90000, "year"),
        ("USD 100,000 per annum", "USD", 100000, 100000, "year"),
        ("GBP 45,000 per year", "GBP", 45000, 45000, "year"),
    ],
)
def test_explicit_salary(text, currency, lo, hi, period):
    p = normalise(row(1, description=text), "us")
    assert (p.currency, p.pay_low, p.pay_high, p.period) == (currency, lo, hi, period)
    assert p.pay_excerpt and p.pay_excerpt in text


@pytest.mark.parametrize(
    "text",
    [
        "Annual bonus $20k per year",
        "Equity $30k per year",
        "Revenue targets $100k per year",
        "Project budget USD 50,000 per annum",
        "Client account values $10k per month",
        "5 years of experience",
    ],
)
def test_other_numbers(text):
    assert not normalise(row(1, description=text), "us").disclosed


def test_local_bounds_and_unknown_period():
    p = normalise(row(1, salary_min=100, salary_max=200, salary_is_predicted="0"), "in")
    assert p.currency == "INR" and p.pay_issue == "Pay period unavailable" and p.period is None
    p = normalise(row(1, description="$80k–$100k"), "us")
    assert p.disclosed and p.period is None
    assert normalise(row(1, salary_min=200), "us").pay_issue == "Unknown prediction status"


@pytest.mark.parametrize(
    "role,title,duty,expected",
    [
        ("Data Analyst", "Senior Data Analyst", "Analyse weekly customer behaviour", "relevant"),
        ("Data Analyst", "Clinical Data Analyst", "Analyse clinical trial outcomes", "relevant"),
        ("Data Analyst", "Business Analyst", "Work with data analysts on process maps", "unknown"),
        ("Data Analyst", "Data Engineer", "Support Data Analyst reporting pipelines", "unknown"),
        (
            "Mechanical Engineer",
            "Mechanical Design Engineer",
            "Design mechanical assemblies and test prototypes",
            "relevant",
        ),
        (
            "Forward Deployed Engineer",
            "Software Engineer",
            "Deploy software using automated pipelines",
            "unknown",
        ),
        (
            "Forward Deployed Engineer",
            "DevOps Engineer",
            "Deploy cloud infrastructure for teams",
            "unknown",
        ),
        ("Truck Driver", "Truck Driver", "Transport loads between depots", "relevant"),
        ("Registered Nurse", "Registered Nurse", "Perform bedside patient assessments", "relevant"),
    ],
)
def test_title_and_one_duty(role, title, duty, expected):
    a = PostingAnalysis(
        id="1",
        relevance="relevant",
        match="equivalent",
        reason="Check role scope",
        skills=[],
        evidence=[duty],
    )
    assert verify_match(a, role, {"title": title, "description": duty}).relevance == expected


def test_sparse_full_page_expands_instead_of_exhausting_pages():
    runner, _, jobs = fixture_runner(
        [row(i, title="Unrelated") for i in range(100)], page_size=10, pages=3
    )
    assert begin(runner).values["status"] == "no_results"
    assert len({(q.title, q.days) for q, _, _ in jobs.calls}) == 3


def test_currency_memory():
    runner, brain, _ = fixture_runner([row(1)], target=1)
    prefs = runner.preferences
    prefs.save("one", "USD")
    assert prefs.read("two") is None

    def run(key):
        return runner.run(
            key,
            initial={
                **start_state("Care coordinator in Houston", False, DATE),
                "preferred_currency": prefs.read("one"),
            },
        ).values["request"]["currency"]

    assert run("first") == run("second") == "USD"
    prefs.save("one", "INR")
    assert run("third") is None
    prefs.save("one", "USD")
    intake = brain.intake
    brain.intake = lambda *args: intake(*args).model_copy(update={"currency": "EUR"})
    assert run("fourth") == "EUR"
    prefs.save("one", None)
    assert prefs.read("one") is None


def test_fallback_after_primary_exhaustion():
    class Fake:
        calls = 0

        def with_structured_output(self, *args, **kwargs):
            return self

        def invoke(self, _):
            self.calls += 1
            return {"metric_ids": ["recent"]} if self is model.fallback else {}

    model = Gemini.__new__(Gemini)
    model.chat, model.fallback = Fake(), Fake()
    assert model.structured(Selection, "rank", {}).metric_ids == ["recent"]
    assert (model.chat.calls, model.fallback.calls) == (2, 1)


def test_public_docs():
    for path in map(Path, ["README.md", "samples/README.md"]):
        for ref in re.findall(r"\]\(([^)]+)\)", path.read_text(encoding="utf8")):
            if "://" not in ref:
                assert (path.parent / ref.split("#")[0]).exists()
