"""Local browser-test entry point. Every result in this harness is synthetic."""

from datetime import UTC, datetime, timedelta

import streamlit as st

from scout.provider import ProviderError
from scout.ui import screen
from tests.fixtures import Brain, Jobs, fixture_runner, row


class ScenarioBrain(Brain):
    def batch(self, request, rows):
        from scout.schema import SkillEvidence

        batch = super().batch(request, rows)
        for a in batch.results:
            if a.skills and a.skills[0].term == "CAD":
                term = "Computer aided engineering and finite element analysis"
                a.skills.append(SkillEvidence(kind="technical", term=term, excerpt=term))
        return batch

    def intake(self, original, exchanges):
        result = super().intake(original, exchanges)
        if original == "Invalid search":
            result.role = original
        if original == "Provider failure":
            result.role = "Provider failure"
        if original == "Sparse request":
            result.role = "Sparse request"
        return result


class ScenarioJobs(Jobs):
    require_fetch_confirmation = True

    def page(self, query, page, size, *, approval):
        assert approval
        if query.title == "Invalid search":
            raise ProviderError("Invalid search (HTTP 400).")
        if query.title == "Provider failure":
            raise ProviderError("Adzuna is unavailable (HTTP 503).")
        if query.title == "Sparse request":
            return Jobs([row(1, title=query.title, created=datetime.now(UTC).isoformat())]).page(
                query, page, size
            )
        return super().page(query, page, size)


@st.cache_resource
def fixture():
    rows = [
        row(
            i,
            title="Mechanical engineer",
            company={
                "display_name": "Example Fabrication"
                if i % 2
                else "Example Design and Advanced Industrial Manufacturing Research Partnership"
            },
            created=(datetime.now(UTC) - timedelta(days=i)).isoformat(),
            description=f"CAD and GD&T required. Computer aided engineering and finite element analysis. AutoCAD SolidWorks CATIA MATLAB HVAC Revit ANSYS Git Python. Salary: USD {30 + i}/hour.",
        )
        for i in range(8)
    ]
    return fixture_runner(brain=ScenarioBrain(), jobs=ScenarioJobs(rows), target=8, rounds=1)[0]


class DemoRunner:
    def __getattr__(self, name):
        return getattr(fixture(), name)

    def run(self, *args, **kwargs):
        if (kwargs.get("initial") or {}).get(
            "original"
        ) == "Retry start" and not st.session_state.get("simulated_failure"):
            st.session_state.simulated_failure = True
            raise RuntimeError("Simulated interruption before checkpoint")
        return fixture().run(*args, **kwargs)


screen(DemoRunner(), fixture_label="Synthetic browser-test fixture")
