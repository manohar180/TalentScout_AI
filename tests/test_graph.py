import sqlite3
from concurrent.futures import ThreadPoolExecutor

import pytest
from langgraph.checkpoint.sqlite import SqliteSaver

from scout.runtime import browser_thread
from scout.schema import SearchQuery

from .fixtures import Brain, Jobs, begin, fixture_runner, row


@pytest.mark.parametrize("prompt", ["", "  ", "x" * 2001])
def test_invalid_intake_never_calls_model(prompt):
    runner, brain, jobs = fixture_runner()
    assert begin(runner, prompt).values["status"] == "needs_input"
    assert brain.intakes == 0 and not jobs.calls


@pytest.mark.parametrize(
    "prompt", ["Engineer, Texas", "Springfield nurse", "Missing role", "Contradictory"]
)
def test_ambiguity_pauses_and_is_bounded(prompt):
    runner, _, jobs = fixture_runner()
    snap = begin(runner, prompt)
    for answer in ["Anything is fine.", "Either one, both or neither."]:
        assert snap.next == ("clarify",) and 1 <= len(snap.interrupts[0].value["questions"]) <= 3
        snap = runner.run("test", interrupt_id=snap.interrupts[0].id, reply={"answer": answer})
    assert not snap.next and snap.values["status"] == "needs_input"
    assert len(snap.values["exchanges"]) == 2 and not jobs.calls


def test_reopen_sqlite_and_consume_interrupt_once(tmp_path):
    path = tmp_path / "sample.db"
    jobs = Jobs([row(1, title="Mechanical engineer")])
    with sqlite3.connect(path, check_same_thread=False) as conn:
        runner, _, _ = fixture_runner(saver=SqliteSaver(conn), jobs=jobs)
        paused = begin(runner, "Engineer, Texas")
    conn.close()
    with sqlite3.connect(path, check_same_thread=False) as conn:
        restored, _, _ = fixture_runner(saver=SqliteSaver(conn), jobs=jobs, target=1)
        pause = paused.interrupts[0].id
        assert not restored.run("other", interrupt_id=pause, reply={"answer": "Houston"}).values

        def submit():
            return restored.run(
                "test", interrupt_id=pause, reply={"answer": "Mechanical engineer, Houston"}
            )

        with ThreadPoolExecutor(2) as pool:
            states = list(pool.map(lambda _: submit(), range(2)))
        assert all(s.values["brief"]["role"] == "Mechanical engineer" for s in states)
        assert len(jobs.calls) == 1
    conn.close()


def test_browser_ownership():
    loc = "a" * 32
    assert browser_thread(loc, "a") != browser_thread(loc, "b")
    assert browser_thread("arbitrary-checkpoint", "a") is None
    assert browser_thread(loc, "") is None


def test_clear_direct_and_optional_constraints():
    runner, _, jobs = fixture_runner([row(1)], target=1)
    s = begin(runner, "Care coordinator, Houston, hybrid").values
    assert not s["exchanges"] and s["request"]["constraints"] == ["hybrid"]
    assert len(jobs.calls) == 1 and s["brief"]


@pytest.mark.parametrize(
    "action,status", [("cancel", "cancelled"), ("approve", "completed_with_limitations")]
)
def test_plan_review(action, status):
    runner, _, jobs = fixture_runner([row(1)])
    snap = begin(runner, review=True)
    assert snap.interrupts[0].value["kind"] == "plan" and not jobs.calls
    s = runner.run(
        "test", interrupt_id=snap.interrupts[0].id, reply={"action": action, "edits": {"target": 1}}
    ).values
    assert s["status"] == status and len(jobs.calls) == int(action == "approve")


def test_unsupported_and_cancel():
    runner, _, jobs = fixture_runner()
    assert begin(runner, "Unsupported").values["status"] == "unsupported_country"
    p = begin(runner, "Engineer, Texas", run="other")
    assert (
        runner.run("other", interrupt_id=p.interrupts[0].id, reply={"action": "cancel"}).values[
            "status"
        ]
        == "cancelled"
    )
    assert not jobs.calls


def test_invalid_plan_and_invalid_tool_are_never_executed():
    runner, brain, jobs = fixture_runner()
    p = begin(runner, review=True)
    assert (
        runner.run(
            "test",
            interrupt_id=p.interrupts[0].id,
            reply={"action": "approve", "edits": {"titles": ["Unrelated"]}},
        ).values["status"]
        == "needs_input"
    )
    attempts = []

    def invalid(tool, data):
        attempts.append(1)
        return SearchQuery(title="Unrelated", country="ca", location="Toronto", days=20)

    brain.choose = invalid
    assert begin(runner, run="other").values["status"] == "analysis_failed"
    assert len(attempts) == 2 and not jobs.calls


def test_broadening_and_page_budgets():
    runner, _, jobs = fixture_runner([row(1, title="Unrelated")])
    s = begin(runner).values
    assert s["status"] == "no_results"
    assert [x[0].days for x in jobs.calls] == [30, 30, 60]
    assert len({(q.title.casefold(), q.days) for q, _, _ in jobs.calls}) == 3
    assert {q.location for q, _, _ in jobs.calls} == {"Houston"}
    assert len(s["analyses"]) == 1
    runner, _, jobs = fixture_runner([row(i) for i in range(15)], page_size=2, pages=2)
    assert len(begin(runner).values["postings"]) == 4 and len(jobs.calls) == 2


@pytest.mark.parametrize(
    "rows,expected",
    [
        ([], "no_results"),
        ([None], "provider_unavailable"),
        ([row(1, title="Uncertain")], "analysis_failed"),
    ],
)
def test_empty_and_unknown_outcomes(rows, expected):
    runner, _, _ = fixture_runner(rows)
    assert begin(runner).values["status"] == expected


@pytest.mark.parametrize("partial", [False, True])
def test_provider_failure_distinct(partial):
    jobs = Jobs([row(1), row(2)], fail_after=int(partial))
    runner, _, _ = fixture_runner(jobs=jobs, page_size=1)
    s = begin(runner).values
    assert s["status"] == ("completed_with_limitations" if partial else "provider_unavailable")
    assert bool(s.get("brief")) == partial


def test_250_rows_and_global_midpoints():
    rows = [row(i, description=f"CPR required. Salary: USD {i + 1} per hour.") for i in range(250)]
    runner, brain, jobs = fixture_runner(rows, target=250, page_size=50)
    b = begin(runner).values["brief"]
    assert b["notes"]["analysed"] == 250 and len(jobs.calls) == 5
    assert max(brain.batch_sizes) <= 25 and sum(brain.batch_sizes) == 250
    assert b["metrics"]["compensation"]["median"] == 125.5
    assert len(b["metrics"]["skills"]["CPR"]) == 250


@pytest.mark.parametrize("all_fail", [True, False])
def test_partial_extraction_and_all_failed(all_fail):
    class Failing(Brain):
        def batch(self, request, rows):
            if all_fail or rows[0]["id"] == "ad-us-0":
                raise ValueError
            return super().batch(request, rows)

    runner, _, _ = fixture_runner(
        [row(i) for i in range(40)], brain=Failing(), page_size=40, target=40
    )
    s = begin(runner).values
    assert s["status"] == ("analysis_failed" if all_fail else "completed_with_limitations")
    if not all_fail:
        assert 0 < s["brief"]["notes"]["analysed"] < 40
