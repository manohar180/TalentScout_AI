"""All requests here use local doubles, including the saved-thread UI."""

from types import SimpleNamespace

import httpx
import pytest

from scout.model import Gemini, extract
from scout.reliability import MAX_CALLS, CallBudget, current_budget
from scout.report import markdown
from scout.schema import HiringRequest, MarketBrief
from scout.ui import analysis_message

from .fixtures import Brain, begin, fixture_runner, row

ROLE = "Senior Software Engineer"


def ads(n=47):
    return [
        row(
            i,
            title=ROLE,
            location={"display_name": "Bangalore, Karnataka"},
            description="Build software with Python.",
        )
        for i in range(n)
    ]


class Search(Brain):
    def __init__(self, problem=None):
        super().__init__()
        self.problem = problem
        self.seen = []

    def intake(self, original, exchanges):
        return HiringRequest(role=ROLE, location="Bengaluru", country="in")

    def batch(self, request, rows):
        self.seen.append([r["id"] for r in rows])
        if self.problem:
            raise self.problem
        return super().batch(request, rows)


def http(code):
    return httpx.HTTPStatusError(
        "private prompt and credentials",
        request=httpx.Request("POST", "https://example.invalid/?key=private"),
        response=httpx.Response(code),
    )


def retry(runner, snap):
    return runner.run("test", retry_checkpoint=snap.config["configurable"]["checkpoint_id"])


@pytest.mark.parametrize(
    "problem,category,calls",
    [
        (http(429), "rate_limit", 1),
        (http(503), "unavailable", 2),
        (httpx.ReadTimeout("private"), "timeout", 2),
        (http(401), "authentication", 1),
    ],
)
def test_saved_run_and_circuit_breaker(problem, category, calls, caplog):
    brain = Search(problem)
    runner, _, jobs = fixture_runner(ads(), brain=brain, page_size=50)
    first = begin(runner)
    s = first.values
    assert len(s["postings"]) == 47 and not s["analyses"]
    assert len(brain.seen) == calls == s["model_calls"]
    assert s["diagnostics"][0]["category"] == category
    assert "private" not in str(s["diagnostics"]) + caplog.text
    if category == "authentication":
        assert s["status"] == "analysis_failed" and not s.get("brief")
        assert "47" in analysis_message(s)
    else:
        b = MarketBrief.model_validate(s["brief"])
        assert b.notes.model_analysed == 0 and len(b.notes.deterministic_ids) == 47
        assert b.outlook.confidence == "Low" and all(i.confidence == "Low" for i in b.insights)
        assert "Semantic analysis was incomplete" in markdown(b)
        assert len(b.metrics.skills["Python"]) == 47
    brain.problem = None
    second = retry(runner, first)
    assert second.values["postings"] == s["postings"] and second.values["request"] == s["request"]
    assert len(second.values["analyses"]) == 47
    assert second.values["brief"]["notes"]["deterministic_ids"] == []
    assert len(second.values["brief"]["metrics"]["relevant_ids"]) == 47
    assert brain.batch_sizes == [9, 9, 9, 9, 9, 2]
    assert retry(runner, first).values == second.values
    assert len(jobs.calls) == 1 and len(brain.seen) == calls + 6


def test_no_semantic_guessing():
    rows = ads(6)
    rows[1]["title"] = "Software Engineer"
    rows[2]["location"] = {"display_name": "Other city"}
    rows[3]["created"] = None
    rows[4]["description"] = "Remote job"
    rows[5]["created"] = "2001-01-01T00:00:00Z"
    brain = Search(http(429))
    runner, _, _ = fixture_runner(rows, brain=brain)
    assert begin(runner).values["brief"]["notes"]["deterministic_ids"] == ["ad-in-0"]
    brain.intake = lambda *args: HiringRequest(
        role=ROLE, location="Bengaluru", country="in", constraints=["hybrid"]
    )
    s = begin(runner, run="new").values
    assert s["status"] == "analysis_failed" and not s.get("brief")


def item(pid):
    return {"id": pid, "reason": "Matches title and place", "relevance": "relevant", "skills": []}


class Fake:
    model = "gemini-test"

    def __init__(self, respond):
        self.respond = respond
        self.calls = 0

    def with_structured_output(self, schema, **kwargs):
        assert kwargs["include_raw"] and "results" in schema["properties"]
        return self

    def invoke(self, messages):
        import json

        self.calls += 1
        rows = json.loads(messages[1].content)["postings"]
        values, finish = self.respond(rows)
        return {
            "parsed": {"results": values},
            "raw": SimpleNamespace(response_metadata={"finish_reason": finish}),
        }


def model(primary, alternative=None):
    brain = Gemini.__new__(Gemini)
    brain.chat = Fake(primary)
    brain.fallback = Fake(alternative) if alternative else None
    return brain


def inputs():
    return [{"id": str(i), "description": "Python"} for i in range(6)]


def success(rows):
    return [item(r["id"]) for r in rows], "STOP"


@pytest.mark.parametrize("finish", ["MAX_TOKENS", "STOP"])
def test_adaptive_split_and_fallback(finish):
    brain = model(lambda rows: ([], finish), success)
    diag = []
    output, _ = extract(brain, {}, inputs(), diag)
    assert len(output) == 6 and brain.chat.calls == 1 and brain.fallback.calls == 2
    assert diag[0]["model"] == "gemini-test" and diag[0]["batch_size"] == 6
    assert diag[0]["category"] == ("truncated" if finish == "MAX_TOKENS" else "invalid")


def test_keep_valid_results_and_retry_one_bad_row(caplog):
    def broken(rows):
        data, _ = success(rows)
        data[1]["skills"] = [{"kind": "sensitive-invalid-value"}]
        return data, "STOP"

    def repair(rows):
        assert [r["id"] for r in rows] == ["1"]
        return success(rows)

    diag = []
    output, _ = extract(model(broken, repair), {}, inputs(), diag)
    assert len(output) == 6 and diag[0]["validation"]
    assert "sensitive-invalid-value" not in str(diag) + caplog.text


def test_all_models_failed_and_budget_enforced():
    def fail(rows):
        raise http(503)

    brain = model(fail, fail)
    assert not extract(brain, {}, inputs())[0]
    assert brain.chat.calls == brain.fallback.calls == 1
    token = current_budget.set(CallBudget(MAX_CALLS))
    try:
        assert not extract(brain, {}, inputs())[0]
        assert brain.chat.calls == brain.fallback.calls == 1
    finally:
        current_budget.reset(token)


def test_partial_retry_does_not_reanalyse_successes():
    class Partial(Search):
        def batch(self, request, rows):
            if len(self.seen) == 1:
                self.problem = http(429)
            return super().batch(request, rows)

    brain = Partial()
    runner, _, jobs = fixture_runner(ads(20), brain=brain, target=20)
    saved = begin(runner)
    assert len(saved.values["analyses"]) == 9
    brain.problem = None
    recovered = retry(runner, saved)
    retried = {pid for group in brain.seen[2:] for pid in group}
    assert len(retried) == 11 and not retried.intersection(saved.values["analyses"])
    assert len(recovered.values["analyses"]) == 20 and len(jobs.calls) == 1


def test_ui_retry_is_explicit_and_bounded():
    from streamlit.testing.v1 import AppTest

    runner, brain, jobs = fixture_runner(ads(3), brain=Search(http(401)))
    app = AppTest.from_string(
        "import streamlit as st\nfrom scout.ui import screen\nscreen(st.session_state.runner,'Offline')",
        default_timeout=15,
    )
    app.session_state.runner = runner
    app.run()
    app.text_area[0].set_value("Senior software engineer in Bangalore")
    app.button[0].click().run()
    app.run()
    assert not app.exception and len(brain.seen) == 1
    assert any("verify access" in w.value for w in app.markdown)
    for _ in range(2):
        next(
            b for b in app.button if b.label == "Retry analysis using saved postings"
        ).click().run()
    assert not app.exception and len(brain.seen) == 3 and len(jobs.calls) == 1
    assert not any(b.label.startswith("Retry analysis") for b in app.button)


def test_native_langchain_batch_parser_offline(monkeypatch):
    import json

    from langchain_core.messages import AIMessage
    from langchain_core.outputs import ChatGeneration, ChatResult

    brain = Gemini("offline-placeholder", "gemini-3.5-flash-lite")

    def local_generate(self, messages, **kwargs):
        assert "response_json_schema" in kwargs
        response = {"results": [item("0"), {**item("1"), "skills": "invalid"}]}
        return ChatResult(
            generations=[ChatGeneration(message=AIMessage(content=json.dumps(response)))]
        )

    monkeypatch.setattr(type(brain.chat), "_generate", local_generate)
    data, cut = brain.batch({}, inputs()[:2])
    assert not cut and data[0] == item("0") and data[1]["skills"] == "invalid"


def test_retry_after_all_irrelevant_is_not_a_provider_failure():
    brain = Search(http(401))
    runner, _, jobs = fixture_runner([row(1, title="Unrelated")], brain=brain)
    first = begin(runner)
    brain.problem = None
    after = retry(runner, first)
    assert after.values["status"] == "no_results" and len(jobs.calls) == 1
    assert analysis_message(after.values) == "No relevant jobs found"
