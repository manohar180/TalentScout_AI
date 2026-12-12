"""Product-level regression checks with no service credentials."""

import pytest
from pydantic import ValidationError

from scout.normalise import normalise
from scout.report import markdown
from scout.runtime import Preferences
from scout.schema import MarketBrief

from .fixtures import begin, fixture_runner, row


@pytest.mark.parametrize(
    "text,expected",
    [
        *[
            (s, (80000, 100000))
            for s in [
                "$80k–$100,000 per year",
                "$80,000–$100k per year",
                "$80k–$100k per year",
                "$80–100k per year",
            ]
        ],
        *[
            (s, (1800000, 2500000))
            for s in [
                "₹18 lakh–₹25,00,000 per year",
                "₹18–25 LPA",
                "₹18 lakh to ₹25 lakh per annum",
                "₹18,00,000–₹25,00,000 per year",
            ]
        ],
        ("INR 15–25 lakhs annually", (1500000, 2500000)),
        ("₹18.5 lakh–₹25,00,000 per year", (1850000, 2500000)),
        ("₹1,50,000 per month", (150000, 150000)),
        ("$60/hr", (60, 60)),
    ],
)
def test_pay_units(text, expected):
    p = normalise(row(1, description="Salary: " + text), "us")
    assert (p.pay_low, p.pay_high) == expected and p.pay_excerpt == text


@pytest.mark.parametrize(
    "text",
    [
        "$80k–€100k per year",
        "up to $100k per year",
        "$80k–$75,000 per year",
        "$80,00–$100,000 per year",
        "$80k–100 per year",
        "$80k–$100k per year in equity",
        "$80,000k per year",
        "$80000k per year",
        "$80k–$100k per year bonus",
    ],
)
def test_reject_ambiguous_pay(text):
    assert normalise(row(1, description="Salary: " + text), "us").period is None


def salaries(values):
    rows = [
        row(
            i, description=f"Salary: USD {v} per hour.", company={"display_name": f"Studio {i % 4}"}
        )
        for i, v in enumerate(values)
    ]
    runner, brain, _ = fixture_runner(rows, rounds=1, analysis_batch_size=3)
    return MarketBrief.model_validate(begin(runner).values["brief"]), brain.batch_sizes


def test_global_pay_distribution():
    b, sizes = salaries([10, 12, 14, 16, 18, 20, 22, 28])
    assert sizes == [3, 3, 2]
    p = b.metrics.compensation
    assert (p.mean, p.median, p.q25, p.q75, p.minimum, p.maximum) == (17.5, 17, 13.5, 20.5, 10, 28)
    assert p.display["mean"] == "$17.50 per hour"
    assert markdown(b).count("Average salary") == 1
    concentration = next(i for i in b.insights if i.metric_id == "concentration")
    assert (len(concentration.ids), concentration.denominator) == (6, 8)
    invalid = b.model_dump()
    invalid["metrics"]["compensation"]["mean"] = 0
    with pytest.raises(ValidationError):
        MarketBrief.model_validate(invalid)


@pytest.mark.parametrize("n", [1, 2, 3, 4])
def test_small_distributions(n):
    b, _ = salaries(list(range(10, 10 + n)))
    p = b.metrics.compensation
    assert p.count == n and p.display["observed"] in markdown(b)
    assert ("mean" in p.display) == (n >= 3)
    assert b.recommendation.salary_band is None
    assert next(i.confidence for i in b.insights if i.metric_id == "salary") == "Low"


def test_store_restart(tmp_path):
    path = tmp_path / "prefs.sqlite"
    first = Preferences(path)
    first.save("owner", "INR")
    first.store.conn.close()
    second = Preferences(path)
    assert second.read("owner") == "INR" and second.read("visitor") is None
    second.save("owner", None)
    second.store.conn.close()
    third = Preferences(path)
    assert third.read("owner") is None
    third.store.conn.close()


def test_hosted_session_limit():
    from scout.runtime import admit_run, hosted_limit

    shared = {"GOOGLE_API_KEY": "test"}
    session = {}
    assert hosted_limit({}, {}) is None
    assert hosted_limit(shared, {"HOSTED_SESSION_LIMIT": "2"}) == 2
    limit = hosted_limit(shared, {})
    for i in range(5):
        assert admit_run(session, i, limit)
        assert not admit_run(session, i, limit)
    assert not admit_run(session, 6, limit)
    assert session["new_runs"] == 5


def test_sample_model_approval(monkeypatch):
    from scout.reliability import CallBudget
    from scout.samples import confirm_model_call

    replies = iter(["YES", ""])
    monkeypatch.setattr("builtins.input", lambda _: next(replies))
    budget = CallBudget(before_call=confirm_model_call)
    budget.take()
    with pytest.raises(SystemExit):
        budget.take()
    assert budget.used == 1


def test_saved_previews_without_credentials(monkeypatch):
    from streamlit.testing.v1 import AppTest

    from scout.runtime import REQUIRED
    from scout.workspace import saved_reports

    for key in REQUIRED:
        monkeypatch.setenv(key, "")
    app = AppTest.from_file("../app.py").run(timeout=15)
    assert app.button[0].disabled
    reports = saved_reports()
    assert len(reports) == 2
    for case, (brief, raw, doc) in reports.items():
        app.button(key="open_" + case).click().run()
        assert not app.exception and brief.role in app.subheader[0].value
        assert brief.role in doc and MarketBrief.model_validate_json(raw) == brief
        app.button[0].click().run()
        assert not app.exception


def test_preview_skips_invalid_export(tmp_path):
    from scout.workspace import saved_reports

    folder = tmp_path / "clear_request"
    folder.mkdir()
    (folder / "brief.json").write_text("{}")
    (folder / "brief.md").write_text("Invalid")
    assert saved_reports(tmp_path) == {}


def test_reprocess_saved_clarification_without_new_calls(tmp_path):
    import sqlite3
    from datetime import UTC, datetime

    from langgraph.checkpoint.sqlite import SqliteSaver

    from scout.samples import prepare, reprocess

    db = tmp_path / "research.sqlite"
    (tmp_path / "ambiguous.run").write_text("test")
    ad = row(
        1,
        title="Mechanical engineer",
        created=datetime.now(UTC).isoformat(),
        description="Salary: $80k–$100,000 per year. CAD.",
    )
    with sqlite3.connect(db, check_same_thread=False) as conn:
        runner, brain, jobs = fixture_runner([ad], saver=SqliteSaver(conn), target=1)
        state = prepare(runner, "ambiguous_request", "test")
        original = MarketBrief.model_validate(state.values["brief"])
    conn.close()
    calls = (brain.intakes, len(brain.batch_sizes), len(jobs.calls))
    before = db.read_bytes()
    dest = tmp_path / "candidate"
    reprocess("ambiguous_request", dest, tmp_path)
    b = MarketBrief.model_validate_json((dest / "brief.json").read_bytes())
    assert b.as_of == original.as_of and b.notes.exchanges == original.notes.exchanges
    assert b.metrics.compensation.mean == 90000
    assert "Offline recalculation" in (dest / "brief.md").read_text(encoding="utf8")
    assert calls == (brain.intakes, len(brain.batch_sizes), len(jobs.calls))
    assert db.read_bytes() == before
