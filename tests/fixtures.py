"""Synthetic inputs for offline verification. Never used by the production entry points."""

from langgraph.checkpoint.memory import InMemorySaver

from scout.config import Limits
from scout.graph import build_graph, start_state
from scout.provider import Page, ProviderError
from scout.runtime import Runner
from scout.schema import Batch, HiringRequest, PostingAnalysis, SearchQuery, SkillEvidence, Titles

DATE = "2026-05-01T12:00:00+00:00"


def row(i, **updates):
    return {
        "id": str(i),
        "title": "Care coordinator",
        "location": {"display_name": "Houston"},
        "company": {"display_name": "East Clinic" if i % 2 else "West Clinic"},
        "description": "CPR certification required.",
        "created": "2026-04-29T09:00:00Z",
        "redirect_url": f"https://www.adzuna.com/details/{i}",
        **updates,
    }


class Jobs:
    def __init__(self, rows=(), fail_after=None):
        self.rows = list(rows)
        self.calls = []
        self.fail_after = fail_after

    def page(self, query, page, size):
        self.calls.append((query, page, size))
        if self.fail_after is not None and len(self.calls) > self.fail_after:
            raise ProviderError("Adzuna is unavailable (HTTP 503).")
        return Page(count=len(self.rows), results=self.rows[(page - 1) * size : page * size])


class Brain:
    def __init__(self):
        self.batch_sizes = []
        self.intakes = 0

    def intake(self, original, exchanges):
        self.intakes += 1
        unresolved = original in {
            "Engineer, Texas",
            "Springfield nurse",
            "Missing role",
            "Contradictory",
        }
        resolved = exchanges and "Houston" in exchanges[-1]["answer"]
        questions = (
            ["Which discipline and city should the search cover?"]
            if unresolved and not resolved
            else []
        )
        return HiringRequest(
            role="Mechanical engineer" if resolved else "Care coordinator",
            location="Houston",
            country="xx" if original == "Unsupported" else "us",
            questions=questions,
            constraints=["hybrid"] if "hybrid" in original else [],
        )

    def titles(self, request):
        if request["role"] == "Mechanical engineer":
            return Titles(equivalents=["Mechanical engineering specialist"])
        return Titles(equivalents=["Clinical care coordinator", request["role"].upper()])

    def choose(self, tool, data):
        return SearchQuery.model_validate(data["allowed"][0])

    def batch(self, request, rows):
        self.batch_sizes.append(len(rows))
        results = []
        for r in rows:
            rel = {"Unrelated": "irrelevant", "Uncertain": "unknown"}.get(r["title"], "relevant")
            skills = [
                SkillEvidence(
                    term=term,
                    excerpt=term,
                    kind="certification"
                    if term == "CPR" and "CPR certification" in r["description"]
                    else "skill",
                )
                for term in ["CPR", "Cardiopulmonary Resuscitation", "SQL", "CAD", "GD&T"]
                if term in r["description"]
            ]
            results.append(
                PostingAnalysis(
                    id=r["id"],
                    relevance=rel,
                    match="equivalent" if r["title"] == "Coordinator" else "direct",
                    evidence=["Coordinate patient care", "schedule patient referrals"]
                    if r["title"] == "Coordinator"
                    else [],
                    reason="Synthetic relevance label.",
                    skills=skills,
                )
            )
        return Batch(results=results)

    def select(self, candidates):
        return list(candidates)[:5]


def fixture_runner(rows=(), brain=None, jobs=None, saver=None, **limits):
    brain = brain or Brain()
    jobs = jobs or Jobs(rows)
    runner = Runner(build_graph(brain, jobs, saver or InMemorySaver(), Limits(**limits)))
    return runner, brain, jobs


def begin(runner, request="Care coordinator, Houston", review=False, run="test"):
    return runner.run(run, initial=start_state(request, review, DATE))
