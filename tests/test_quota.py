from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest

from scout.provider import Adzuna, ProviderError
from scout.quota import Usage

from .fixtures import begin, fixture_runner, row
from .test_boundaries import Q


def guarded(tmp_path, code=200):
    calls = []

    def handle(request):
        calls.append(request.url.path)
        return httpx.Response(code, json={"count": 10, "results": [row(1, created=None)]})

    usage = Usage(tmp_path / "quota.sqlite", development=True)
    provider = Adzuna("fake", "fake", httpx.MockTransport(handle), usage=usage)
    runner, _, _ = fixture_runner(jobs=provider, page_size=1)
    return runner, provider, calls


def test_each_page_requires_fresh_confirmation(tmp_path):
    runner, provider, calls = guarded(tmp_path)
    first = begin(runner).interrupts[0]
    assert first.value["kind"] == "quota" and first.value["page"] == 1 and not calls

    def approve():
        return runner.run("test", interrupt_id=first.id, reply={"action": "fetch_once"})

    with ThreadPoolExecutor(2) as pool:
        states = list(pool.map(lambda _: approve(), range(2)))
    second = states[0].interrupts[0]
    assert second.id != first.id and second.value["page"] == 2 and len(calls) == 1
    result = runner.run("test", interrupt_id=second.id, reply={"action": "decline"})
    assert result.values["brief"]["notes"]["unique"] == 1 and len(calls) == 1
    assert Usage(tmp_path / "quota.sqlite").counts() == (1, 1)
    with pytest.raises(ProviderError):
        provider.page(Q, 1, 1, approval="test:1:1")
    assert len(calls) == 1


@pytest.mark.parametrize("code", [429, 500, 401])
def test_failed_attempt_still_costs_one(tmp_path, code):
    runner, provider, calls = guarded(tmp_path, code)
    pause = begin(runner).interrupts[0]
    state = runner.run("test", interrupt_id=pause.id, reply={"action": "fetch_once"})
    assert state.values["status"] == "provider_unavailable"
    assert len(calls) == 1 and provider.usage.counts() == (1, 1)


def test_cancel_and_direct_provider_access_are_free(tmp_path):
    runner, provider, calls = guarded(tmp_path)
    pause = begin(runner).interrupts[0]
    assert (
        runner.run("test", interrupt_id=pause.id, reply={"action": "decline"}).values["status"]
        == "cancelled"
    )
    with pytest.raises(ProviderError):
        provider.page(Q, 1, 1)
    assert not calls and provider.usage.counts() == (0, 0)


def test_both_hard_stops_survive_restart(tmp_path):
    path = tmp_path / "quota.sqlite"
    for i in range(8):
        Usage(path, development=True).reserve(str(i), True)
    with pytest.raises(ProviderError):
        Usage(path, development=True).reserve("ninth", True)
    for i in range(8, 25):
        Usage(path).reserve(str(i), True)
    with pytest.raises(ProviderError):
        Usage(path).reserve("extra", True)
    assert Usage(path).counts() == (25, 8)


def test_quota_form_survives_rerun_and_decline(tmp_path):
    from streamlit.testing.v1 import AppTest

    runner, provider, calls = guarded(tmp_path)
    runner.usage = provider.usage
    app = AppTest.from_string(
        "import streamlit as st\nfrom scout.ui import screen\nscreen(st.session_state.runner, 'Synthetic fixture')",
        default_timeout=15,
    )
    app.session_state.runner = runner
    app.run()
    app.text_area[0].set_value("Care coordinator in Houston")
    app.button[0].click().run()
    assert app.button[0].label == "Fetch one page" and not calls
    app.button[0].click().run()
    app.run()
    assert len(calls) == 1 and app.button[1].label == "Finish with current results"
    app.button[1].click().run()
    assert not app.exception and len(app.get("download_button")) == 2 and len(calls) == 1
    for name in ("Skills", "Compensation", "Employers", "Evidence", "Research details", "Overview"):
        app.get("pills")[0].set_value(name).run()
        assert not app.exception and len(calls) == 1
        assert not any("calls left" in cap.value for cap in app.caption)
