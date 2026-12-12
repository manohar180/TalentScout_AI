"""Adzuna search boundary. Credentials stay in the HTTP adapter."""

import logging
import random
import re
import time
from collections.abc import Callable
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from uuid import uuid4

import httpx
from langchain_core.tools import tool
from pydantic import BaseModel, Field, ValidationError

from .config import COUNTRIES, ROOT
from .quota import ProviderError, Usage
from .schema import Geography, SearchQuery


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
    def __init__(
        self,
        app_id: str,
        key: str,
        transport=None,
        sleep=time.sleep,
        *,
        usage=None,
        require_fetch_confirmation=None,
    ):
        if transport is None and usage is None:
            folder = ROOT / ".local"
            folder.mkdir(exist_ok=True)
            usage = Usage(folder / "usage.sqlite")
        self.usage = usage
        self.require_fetch_confirmation = (
            usage is not None if require_fetch_confirmation is None else require_fetch_confirmation
        ) or bool(usage and usage.development)
        self._auth = {"app_id": app_id, "app_key": key}
        self.transport = transport
        self.sleep = sleep
        # The provider requires credentials in the query string.
        for logger in ("httpx", "httpcore"):
            logging.getLogger(logger).setLevel(logging.WARNING)

    def page(self, query: SearchQuery, page: int, size: int, *, approval: str = "") -> Page:
        if self.require_fetch_confirmation and (not approval or self.usage is None):
            raise ProviderError("Confirm one Adzuna request before fetching.")
        try:
            query = SearchQuery.model_validate(query.model_dump())
        except ValidationError:
            raise ProviderError("Invalid search parameters. Review the search details.") from None
        if any(
            not re.search(r"[^\W_]", v) or re.search(r"[\x00-\x1f\x7f]|https?://", v, re.I)
            for v in [query.title, query.location]
        ):
            raise ProviderError("Invalid search keywords or location. Edit the search details.")
        if (
            query.country not in COUNTRIES
            or type(page) is not int
            or type(size) is not int
            or not 1 <= page <= 12
            or not 1 <= size <= 50
        ):
            raise ProviderError("Unsupported search bounds.")
        url = f"https://api.adzuna.com/v1/api/jobs/{query.country}/search/{page}"
        params = dict(
            self._auth,
            what=query.title,
            max_days_old=query.days,
            results_per_page=size,
        )
        if query.geography in {"locality", "region"}:
            params["where"] = query.location

        with httpx.Client(timeout=10, transport=self.transport, follow_redirects=False) as client:
            attempts = 1 if self.require_fetch_confirmation else 3
            for attempt in range(attempts):
                header = ""
                if self.usage:
                    self.usage.reserve(
                        approval if self.require_fetch_confirmation else uuid4().hex,
                        self.require_fetch_confirmation,
                    )
                try:
                    response = client.get(
                        url, params=params, headers={"Accept": "application/json"}
                    )
                    if response.status_code == 200:
                        result = Page.model_validate(response.json())
                        if len(result.results) > size:
                            raise ProviderError("Adzuna returned more items than requested.")
                        return result
                    code = response.status_code
                    if code >= 400:
                        logging.getLogger(__name__).warning(
                            "Adzuna HTTP %d country=%s geography=%s page=%d size=%d days=%d fields=%s",
                            code,
                            query.country,
                            query.geography,
                            page,
                            size,
                            query.days,
                            sorted(params.keys() - self._auth.keys()),
                        )
                    if code == 400:
                        raise ProviderError(
                            "Invalid search (HTTP 400). Review the keywords and location."
                        )
                    if code in (401, 403):
                        raise ProviderError(
                            f"Search access denied (HTTP {code}). Check the service credentials."
                        )
                    if response.status_code not in {408, 429, 500, 502, 503, 504}:
                        raise ProviderError(
                            f"Adzuna rejected the request (HTTP {response.status_code})."
                        )
                    message = f"Adzuna is unavailable (HTTP {response.status_code})."
                    if code == 429:
                        message = "Search rate limit reached (HTTP 429). Try again later."
                    if code == 408:
                        message = "The jobs service timed out (HTTP 408)."
                    header = response.headers.get("Retry-After", "")
                except httpx.TimeoutException:
                    message = "The jobs service timed out. Your search details are saved."
                except httpx.TransportError:
                    message = "Adzuna could not be reached within the connection budget."
                except (ValueError, ValidationError):
                    raise ProviderError("Adzuna returned an unreadable search page.") from None
                delay = retry_delay(header, attempt)
                if attempt == attempts - 1 or delay > 10:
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
