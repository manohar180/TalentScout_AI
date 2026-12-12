"""Local model diagnostics. Never persist exception text, prompts, input values or URLs."""

import logging
import re
from contextvars import ContextVar
from threading import Lock

import httpx
from pydantic import ValidationError

MAX_CALLS = 64
MAX_RETRIES = 2
STOP = {"authentication", "rate_limit", "budget"}
MESSAGES = {
    "authentication": "The analysis service could not verify access. Check the configured model credentials before retrying.",
    "rate_limit": "The analysis service reached a rate or quota limit. Wait for capacity before retrying.",
    "timeout": "The analysis service timed out. Try again later.",
    "unavailable": "The analysis service is temporarily unavailable. Try again later.",
    "model": "The selected model is unavailable. Check the model settings.",
    "request": "The model rejected the request. Check model and response schema compatibility.",
    "invalid": "The analysis service returned an invalid structured response.",
    "truncated": "The analysis response ended before all postings were processed.",
    "budget": "This research reached its model request limit.",
    "internal": "The analysis could not be processed. Check the local diagnostics.",
}


class ModelFailure(RuntimeError):
    def __init__(self, category="invalid", status=None, validation=None):
        self.category = category if category in MESSAGES else "invalid"
        self.status = status
        self.validation = validation or []
        super().__init__(MESSAGES[self.category])


def classify(exc):
    if isinstance(exc, ModelFailure):
        return exc
    status = None
    cause = exc
    for _ in range(4):
        if not cause:
            break
        if isinstance(cause, ValidationError):
            # Field names can be arbitrary data for forbidden extras.
            fields = {
                "results",
                "id",
                "relevance",
                "match",
                "evidence",
                "reason",
                "skills",
                "term",
                "excerpt",
                "kind",
            }
            return ModelFailure(
                "invalid",
                validation=[
                    {
                        "field": ".".join(
                            str(k) for k in e["loc"] if k in fields or type(k) is int
                        ),
                        "type": e["type"] if re.fullmatch("[a-z_]{1,40}", e["type"]) else "invalid",
                    }
                    for e in cause.errors(
                        include_input=False, include_url=False, include_context=False
                    )[:3]
                ],
            )
        if isinstance(cause, (TimeoutError, httpx.TimeoutException)):
            return ModelFailure("timeout")
        for code in (
            getattr(cause, "status_code", None),
            getattr(cause, "code", None),
            getattr(getattr(cause, "response", None), "status_code", None),
        ):
            if isinstance(code, int) and 400 <= code < 600:
                status = int(code)
                break
        if status:
            break
        cause = cause.__cause__ or cause.__context__
    # Some SDK wrappers preserve only a status marker in the message.
    message = str(exc).upper()
    if not status and (
        match := re.search(r"\b(400|401|403|404|408|429|500|502|503|504)\b", message)
    ):
        status = int(match[1])
    if status in (401, 403) or "API_KEY_INVALID" in message:
        kind = "authentication"
    elif status == 429 or "RESOURCE_EXHAUSTED" in message:
        kind = "rate_limit"
    elif status in (408, 504) or "DEADLINE_EXCEEDED" in message:
        kind = "timeout"
    elif status == 404:
        kind = "model"
    elif status and status >= 500 or isinstance(exc, httpx.TransportError):
        kind = "unavailable"
    elif status:
        kind = "request"
    elif "MAX_TOKENS" in message:
        kind = "truncated"
    elif isinstance(exc, ValueError) or type(exc).__name__ == "OutputParserException":
        kind = "invalid"
    else:
        kind = "internal"
    return ModelFailure(kind, status)


class CallBudget:
    def __init__(self, used=0, before_call=None):
        self.before_call = before_call
        self.used = used
        self.lock = Lock()
        self.blocked = None

    def take(self):
        with self.lock:
            if self.blocked:
                raise ModelFailure(self.blocked)
            if self.used >= MAX_CALLS:
                raise ModelFailure("budget")
            if self.before_call:
                self.before_call(self.used + 1)
            self.used += 1


current_budget = ContextVar("current_budget", default=None)


def reserve():
    if budget := current_budget.get():
        budget.take()


def diagnose(error, client, size, attempt, stage, diagnostics=None):
    name = getattr(client, "model", "")
    safe = (
        name
        if isinstance(name, str) and re.fullmatch(r"(?:models/)?gemini-[A-Za-z0-9._-]{1,70}", name)
        else "configured"
    )
    detail = dict(
        stage=stage,
        model=safe,
        batch_size=size,
        attempt=attempt,
        category=error.category,
        status=error.status,
        validation=error.validation,
    )
    if diagnostics is not None:
        diagnostics.append(detail)
    logging.getLogger(__name__).warning("Model request failed %s", detail)
    budget = current_budget.get()
    if budget and error.category in STOP:
        budget.blocked = error.category
    return detail
