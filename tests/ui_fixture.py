"""Local browser-test entry point. Every result in this harness is synthetic."""

from datetime import UTC, datetime, timedelta

import streamlit as st

from scout.provider import ProviderError
from scout.ui import screen
from tests.fixtures import Brain, Jobs, fixture_runner, row


class ScenarioBrain(Brain):
    def intake(self, original, exchanges):
        result = super().intake(original, exchanges)
        if original == "Provider failure":
            result.role = "Provider failure"
        if original == "Sparse request":
            result.role = "Sparse request"
        return result


class ScenarioJobs(Jobs):
    def page(self, query, page, size):
        if query.title == "Provider failure":
            raise ProviderError("Adzuna is unavailable (HTTP 503).")
        if query.title == "Sparse request":
            return Jobs([row(1, created=datetime.now(UTC).isoformat())]).page(query, page, size)
        return super().page(query, page, size)


@st.cache_resource
def fixture():
    rows = [
        row(
            i,
            title="Mechanical engineer",
            company={"display_name": "Example Fabrication" if i % 2 else "Example Design"},
            created=(datetime.now(UTC) - timedelta(days=i)).isoformat(),
            description=f"CAD and GD&T required. Salary: USD {30 + i}/hour.",
        )
        for i in range(8)
    ]
    return fixture_runner(brain=ScenarioBrain(), jobs=ScenarioJobs(rows), target=8, rounds=1)[0]


screen(fixture(), fixture_label="Synthetic browser-test fixture")
