"""Adzuna search boundary. Credentials stay in the HTTP adapter."""

import logging
import random
import time
from collections.abc import Callable
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime

import httpx
from langchain_core.tools import tool
from pydantic import BaseModel, Field, ValidationError

from .config import COUNTRIES
from .schema import Geography, SearchQuery


class ProviderError(RuntimeError):
    """Only user-safe messages may cross the graph boundary."""


class Page(BaseModel):
    count: int = Field(ge=0, strict=True)
    results: list[object]


def retry_delay(header: str, attempt: int) -> float:
    try:
        return max(0, float(header))
    except ValueError:
        try:
            return max(0, (parsedate_to_datetime(header) - datetime.now(UTC)).total_seconds())
        except (ValueError, TypeError, OverflowError):
            return 2**attempt + random.random()


class Adzuna:
    def __init__(self, app_id: str, key: str, transport=None, sleep=time.sleep):
        self._auth = {"app_id": app_id, "app_key": key}
        self.transport = transport
        self.sleep = sleep
        # The provider requires credentials in the query string.
        for logger in ("httpx", "httpcore"):
            logging.getLogger(logger).setLevel(logging.WARNING)

    def page(self, query: SearchQuery, page: int, size: int) -> Page:
        if query.country not in COUNTRIES or not 1 <= page <= 12 or not 1 <= size <= 50:
            raise ProviderError("Unsupported search bounds.")
        url = f"https://api.adzuna.com/v1/api/jobs/{query.country}/search/{page}"
        params = dict(
            self._auth,
            what=query.title,
            max_days_old=query.days,
            results_per_page=size,
        )
        if query.geography == "locality":
            params["where"] = query.location
        elif query.geography == "region":
            params["location1"] = query.location
        with httpx.Client(timeout=10, transport=self.transport, follow_redirects=False) as client:
            for attempt in range(3):
                header = ""
                try:
                    response = client.get(
                        url, params=params, headers={"Accept": "application/json"}
                    )
                    if response.status_code == 200:
                        result = Page.model_validate(response.json())
                        if len(result.results) > size:
                            raise ProviderError("Adzuna returned more items than requested.")
                        return result
                    if response.status_code not in {408, 429, 500, 502, 503, 504}:
                        raise ProviderError(
                            f"Adzuna rejected the request (HTTP {response.status_code})."
                        )
                    message = f"Adzuna is unavailable (HTTP {response.status_code})."
                    header = response.headers.get("Retry-After", "")
                except httpx.TransportError:
                    message = "Adzuna could not be reached within the connection budget."
                except (ValueError, ValidationError):
                    raise ProviderError("Adzuna returned an unreadable search page.") from None
                delay = retry_delay(header, attempt)
                if attempt == 2 or delay > 10:
                    raise ProviderError(message)
                self.sleep(delay)
        raise ProviderError("Adzuna request did not complete.")


def jobs_tool(fetch: Callable, page: int, size: int):
    @tool("search_jobs", args_schema=SearchQuery)
    def search_jobs(
        title: str, location: str, country: str, days: int, geography: Geography = "locality"
    ) -> dict:
        """Retrieve an Adzuna page using an approved equivalent title, location and time window."""
        query = SearchQuery(
            title=title, location=location, country=country, days=days, geography=geography
        )
        return fetch(query, page, size).model_dump()

    return search_jobs
