"""Exercise the real provider adapter with local HTTP responses only."""

import httpx
import pytest
from streamlit.testing.v1 import AppTest

from scout.analytics import compensation
from scout.config import COUNTRIES
from scout.normalise import LOCAL_CURRENCY, normalise
from scout.pay import pay_label
from scout.provider import Adzuna
from scout.report import markdown
from scout.schema import MarketBrief

from .fixtures import begin, fixture_runner, row


def test_every_market_defaults_without_inventing_a_period():
    assert set(LOCAL_CURRENCY) == COUNTRIES
    for country, code in LOCAL_CURRENCY.items():
        m = compensation([], None, country)
        assert m.currency == m.market_currency == code and not m.period
        p = normalise(row(1, salary_min=100, salary_max=200, salary_is_predicted="0"), country)
        assert p.currency == code and not p.period


@pytest.mark.parametrize(
    "text,expected",
    [
        ("₹18–25 LPA", "₹18,00,000–₹25,00,000 per year (₹18–25 LPA)"),
        ("₹1,50,000 per month", "₹1,50,000 per month"),
        ("USD 120000 per year", "$120,000 per year"),
        ("US$90k–US$120k per year", "$90,000–$120,000 per year"),
        ("USD 45 per hour", "$45 per hour"),
        ("GBP 65000 per year", "£65,000 per year"),
        ("CA$95,000 annually", "CA$95,000 per year"),
        ("A$110,000 annually", "A$110,000 per year"),
        ("Salary: USD 80000", "$80,000 · Pay period unspecified"),
    ],
)
def test_explicit_units_override_location(text, expected):
    p = normalise(row(1, description=text), "in")
    assert pay_label(p.pay_low, p.pay_high, p.currency, p.period) == expected


def test_source_currency_and_period_preserved():
    foreign = normalise(
        row(
            1,
            salary_min=1000000,
            salary_max=2000000,
            salary_is_predicted="0",
            description="USD 120,000 per year",
        ),
        "in",
    )
    local = normalise(row(2, description="₹1,50,000 per month"), "in")
    m = compensation([foreign], "INR", "in")
    assert m.currency == "USD" and m.median == 120000 and "without conversion" in m.currency_note
    assert m.observations[foreign.id].display == "$120,000 per year"
    m = compensation([foreign, local], "USD", "in")
    assert m.currency == "USD" and m.exclusions["Incompatible currency"] == [local.id]
    m = compensation([foreign, local], None, "in")
    assert m.currency == "INR" and m.median == 1800000
    assert m.observations[local.id].display == "₹1,50,000 per month"
    assert pay_label(m.median, m.median, m.currency, m.period) == "₹18,00,000 per year (₹18 LPA)"


def test_http_and_fixture_same_pay_across_exports_and_ui():
    rows = [
        row(
            i,
            description=f"Base pay: USD {i * 10000} per year.",
            salary_is_predicted="0",
            salary_min=i * 10000,
            salary_max=i * 10000,
            contract_time="full_time",
        )
        for i in range(8, 13)
    ]
    rows.extend(
        [
            row(13, salary_min=1500000, salary_max=2300000, salary_is_predicted=False),
            row(14, salary_min=100000, salary_is_predicted="0"),
            row(15, salary_min=50000, salary_max=60000, salary_is_predicted="1"),
            row(16, salary_min=70000),
            row(17, description=""),
        ]
    )
    calls = []

    def respond(req):
        calls.append(req.url.path)
        return httpx.Response(200, json={"count": len(rows), "results": rows, "mean": 100000})

    provider = Adzuna("dummy", "dummy", httpx.MockTransport(respond))
    state = begin(fixture_runner(jobs=provider, rounds=1)[0]).values
    assert calls == ["/v1/api/jobs/us/search/1"]
    b = MarketBrief.model_validate(state["brief"])
    other = begin(fixture_runner(rows, rounds=1)[0]).values["brief"]
    assert other["metrics"]["compensation"] == state["brief"]["metrics"]["compensation"]
    m = b.metrics.compensation
    assert len(m.observations) == 7 and len(m.midpoints) == 5 and len(m.predicted_ids) == 1
    assert len(m.unknown_prediction_ids) == 1 and m.disclosure_rate == 0.7
    assert m.observations["ad-us-14"].display == "From $100,000 · Pay period unspecified"
    original = "$1,500,000–$2,300,000 · Pay period unspecified"
    assert m.observations["ad-us-13"].display == original
    assert m.display["band"] == "$90,000–$110,000 per year"
    assert m.display["median"] == "$100,000 per year"
    assert b.recommendation.salary_band == (90000, 110000)
    assert MarketBrief.model_validate_json(b.model_dump_json()) == b
    assert all(value in markdown(b) for value in [original, m.display["band"], m.display["median"]])
    app = AppTest.from_string(
        "import streamlit as st\nfrom scout.ui import results\ns=st.session_state.s\nresults(st.session_state.brief,s['postings'],s['analyses'])",
        default_timeout=12,
    )
    app.session_state.s = state
    app.session_state.brief = b
    app.run()
    app.get("pills")[0].set_value("Compensation").run()
    assert not app.exception and any(original in x.value for x in app.text)
    assert any(m.display["band"] in x.value.replace(chr(92), "") for x in app.markdown)


def test_older_checkpoint_keeps_ranges_without_changing_statistics():
    from scout.ui import restore_pay

    state = begin(
        fixture_runner(
            [row(1, salary_min=80000, salary_max=100000, salary_is_predicted="0")], rounds=1
        )[0]
    ).values
    pay = state["brief"]["metrics"]["compensation"]
    for field in (
        "observations",
        "display",
        "market_currency",
        "requested_currency",
        "currency_note",
    ):
        pay.pop(field)
    brief = restore_pay(MarketBrief.model_validate(state["brief"]), state["postings"])
    assert "$80,000–$100,000 · Pay period unspecified" in markdown(brief)
    assert not brief.metrics.compensation.midpoints and brief.recommendation.salary_band is None
    assert "LPA" not in markdown(brief)
