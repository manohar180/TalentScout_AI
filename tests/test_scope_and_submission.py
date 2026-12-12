from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import httpx
import pytest
from pydantic import ValidationError

from scout.graph import merge_analyses
from scout.provider import Adzuna
from scout.samples import generate
from scout.schema import MarketBrief, SearchQuery

from .fixtures import Brain, begin, fixture_runner, row


def test_readme_diagram_is_the_compiled_graph():
    runner, _, _ = fixture_runner()
    diagram = runner.graph.get_graph().draw_mermaid().strip()
    assert diagram in (Path(__file__).resolve().parents[1] / "README.md").read_text(
        encoding="utf-8"
    )


def test_parallel_send_joins_before_aggregation():
    class Synchronized(Brain):
        def __init__(self):
            super().__init__()
            self.barrier = Barrier(2)

        def batch(self, request, rows):
            self.barrier.wait(timeout=5)
            return super().batch(request, rows)

    rows = [row(i, description=f"CPR required. Salary: USD {i + 10}/hour.") for i in range(50)]
    parallel, _, _ = fixture_runner(rows, brain=Synchronized(), workers=2, target=50, page_size=50)
    sequential, _, _ = fixture_runner(rows, target=50, page_size=50)
    assert begin(parallel).values["brief"] == begin(sequential).values["brief"]


def test_merge_is_idempotent_and_conflicts_are_unknown():
    a = {"one": {"id": "one", "relevance": "relevant", "reason": "Fits.", "skills": []}}
    b = {"one": {**a["one"], "relevance": "irrelevant"}}
    assert merge_analyses(a, a) == a
    assert merge_analyses(a, b) == merge_analyses(b, a)
    assert merge_analyses(a, b)["one"]["relevance"] == "unknown"


def test_concurrent_requests_do_not_share_answers():
    runner, _, _ = fixture_runner([row(1)], target=1)
    with ThreadPoolExecutor(2) as pool:
        pending = pool.submit(begin, runner, "Engineer, Texas", False, "a")
        complete = pool.submit(begin, runner, "Care coordinator in Houston", False, "b")
        assert pending.result().interrupts and complete.result().values["brief"]
    assert not runner.snapshot("a").values["analyses"]
    assert not runner.snapshot("b").values["exchanges"]


def test_explicit_age_limit_survives_every_retry():
    class Recent(Brain):
        def intake(self, original, exchanges):
            return super().intake(original, exchanges).model_copy(update={"max_age_days": 7})

    runner, _, jobs = fixture_runner([], brain=Recent())
    assert begin(runner).values["status"] == "no_results"
    assert len(jobs.calls) == 2 and all(q.days == 7 for q, _, _ in jobs.calls)


@pytest.mark.parametrize(
    "geography,param", [("region", "where"), ("country", None), ("locality", "where")]
)
def test_geography_goes_to_correct_provider_filter(geography, param):
    def respond(request):
        args = request.url.params
        assert request.url.path == "/v1/api/jobs/us/search/1"
        assert {k for k in args if k in {"where", "location1"}} == ({param} if param else set())
        return httpx.Response(200, json={"count": 0, "results": []})

    provider = Adzuna("id", "key", httpx.MockTransport(respond))
    provider.page(
        SearchQuery(title="Teacher", country="us", days=7, location="Texas", geography=geography),
        1,
        5,
    )


def test_age_boundaries_missing_fields_and_date_coverage():
    dates = [
        "2026-05-01T12:10:00Z",
        "no date",
        "2026-04-24T12:00:01Z",
        "2026-04-24T12:00:00Z",
        "2026-04-01T12:00:00Z",
    ]
    rows = [row(i, created=date, company=None) for i, date in enumerate(dates)]
    runner, _, _ = fixture_runner(rows, target=5)
    b = begin(runner).values["brief"]
    assert [len(ids) for ids in b["metrics"]["age_groups"].values()] == [1, 1, 1, 2]
    assert not b["metrics"]["employers"] and b["outlook"]["confidence"] == "Low"


def test_sample_writer_protects_existing_outputs_and_records_actual_exchange(tmp_path):
    from datetime import UTC, datetime

    runner, _, _ = fixture_runner(
        [row(1, title="Mechanical engineer", created=datetime.now(UTC).isoformat())], target=1
    )
    dest = tmp_path / "synthetic-verification-only"
    generate(runner, "ambiguous_request", dest)
    b = MarketBrief.model_validate_json((dest / "brief.json").read_bytes())
    assert b.notes.exchanges[0].questions[0] in (dest / "request.md").read_text(encoding="utf-8")
    assert b.outlook.reason in (dest / "brief.md").read_text(encoding="utf-8")
    with pytest.raises(ValueError, match="already exists"):
        generate(runner, "ambiguous_request", dest)


def test_failing_sample_never_writes_a_brief(tmp_path):
    runner, _, _ = fixture_runner([])
    out = tmp_path / "empty"
    with pytest.raises(ValueError, match="did not produce"):
        generate(runner, "clear_request", out)
    assert not out.exists()


def test_invalid_evidence_denominator_rejected():
    from scout.schema import Insight

    with pytest.raises(ValidationError):
        Insight(
            metric_id="test",
            finding="test",
            confidence="Low",
            ids=["one"],
            supporting_count=2,
            denominator=1,
        )
