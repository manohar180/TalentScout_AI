"""Single-process local runner. Only an outstanding interrupt can be resumed."""

import hashlib
import os
import re
import sqlite3
from threading import RLock

from dotenv import dotenv_values
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.store.sqlite import SqliteStore
from langgraph.types import Command, Overwrite

from .config import ROOT, Limits, RequestPolicy
from .graph import build_graph, thread
from .model import Gemini
from .normalise import LOCAL_CURRENCY
from .provider import Adzuna
from .quota import Usage
from .reliability import MAX_CALLS, MAX_RETRIES, MESSAGES, CallBudget, current_budget

REQUIRED = ("GOOGLE_API_KEY", "ADZUNA_APP_ID", "ADZUNA_APP_KEY")


def configuration(secrets=None):
    values = {**(secrets or {}), **dotenv_values(ROOT / ".env", encoding="utf-8-sig"), **os.environ}
    if "REQUIRE_FETCH_CONFIRMATION" not in values:
        values["REQUIRE_FETCH_CONFIRMATION"] = values.get("LOW_QUOTA", "true")
    return {
        k: values.get(k, "")
        for k in (
            *REQUIRED,
            "GEMINI_MODEL",
            "GEMINI_FALLBACK_MODEL",
            "ANALYSIS_WORKERS",
            "ANALYSIS_BATCH_SIZE",
            "REQUIRE_FETCH_CONFIRMATION",
            "ADZUNA_LOCAL_LIMIT",
            "ADZUNA_MAX_PAGES",
            "ADZUNA_PAGE_SIZE",
            "HOSTED_SESSION_LIMIT",
        )
    }


def browser_thread(locator: str, owner: str) -> str | None:
    if not re.fullmatch(r"[0-9a-f]{32}", locator) or not owner:
        return None
    return hashlib.sha256(f"{owner}|{locator}".encode()).hexdigest()


def hosted_limit(shared_secrets, settings):
    if not any(shared_secrets.get(k) for k in REQUIRED):
        return None
    try:
        return max(0, int(settings.get("HOSTED_SESSION_LIMIT") or 5))
    except (ValueError, TypeError):
        return 0


def admit_run(session, token, limit):
    """The token belongs to one rendered intake form, never a resume or download."""
    if session.get("submitted_form") == token:
        return False
    count = session.get("new_runs", 0)
    if limit is not None and count >= limit:
        return False
    session["submitted_form"] = token
    session["new_runs"] = count + 1
    return True


class Preferences:
    """Opt-in currency keyed by the browser identity, independent of research threads."""

    def __init__(self, path=":memory:"):
        self.store = SqliteStore(
            sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        )
        self.store.setup()

    def namespace(self, owner):
        if not owner:
            raise ValueError("A browser identity is required.")
        return ("preferences", hashlib.sha256(owner.encode()).hexdigest())

    def save(self, owner, currency):
        namespace = self.namespace(owner)
        if not currency:
            self.store.delete(namespace, "currency")
        elif currency in LOCAL_CURRENCY.values():
            self.store.put(namespace, "currency", {"code": currency})
        else:
            raise ValueError("Unsupported currency")

    def read(self, owner):
        item = self.store.get(self.namespace(owner), "currency")
        return item.value["code"] if item else None


class Runner:
    def __init__(self, graph, usage=None, preferences=None, before_model_call=None):
        self.before_model_call = before_model_call
        self.preferences = preferences or Preferences()
        self.graph = graph
        self.usage = usage
        self.locks = [RLock() for _ in range(32)]

    def snapshot(self, run):
        return self.graph.get_state(thread(run))

    def run(
        self,
        run,
        *,
        initial=None,
        retry_checkpoint=None,
        interrupt_id=None,
        reply=None,
        event=lambda name, update: None,
    ):
        lock = self.locks[int(hashlib.sha256(run.encode()).hexdigest()[:4], 16) % len(self.locks)]
        with lock:
            state = self.snapshot(run)
            if retry_checkpoint is not None:
                s = state.values
                if (
                    not s
                    or state.next
                    or state.interrupts
                    or retry_checkpoint != state.config["configurable"]["checkpoint_id"]
                    or s.get("status") not in {"analysis_failed", "completed_with_limitations"}
                    or s.get("retry_count", 0) >= MAX_RETRIES
                    or s.get("model_calls", 0) >= MAX_CALLS
                ):
                    return state
                missing = [pid for pid in s["postings"] if pid not in s["analyses"]]
                if not missing:
                    return state
                # Replay only the outgoing analysis route, never the fetch node itself.
                self.graph.update_state(
                    state.config,
                    {
                        "new_ids": missing,
                        "stopped": True,
                        "more": False,
                        "status": "running",
                        "retry_count": s.get("retry_count", 0) + 1,
                        "limited": {},
                        "brief": None,
                        "metrics": None,
                        "diagnostics": Overwrite([]),
                        "warnings": Overwrite(
                            [
                                w
                                for w in s["warnings"]
                                if w not in MESSAGES.values()
                                and not w.startswith(
                                    (
                                        "Some postings could not",
                                        "No confirmed matches",
                                        "The analysis service could not process",
                                    )
                                )
                            ]
                        ),
                    },
                    as_node="fetch",
                )
                payload = None
            elif initial is not None:
                if state.values:
                    return state
                payload = initial
            else:
                active = {i.id for i in state.interrupts}
                if not interrupt_id or interrupt_id not in active:
                    return state
                payload = Command(resume={interrupt_id: reply})
            token = current_budget.set(
                CallBudget(state.values.get("model_calls", 0), self.before_model_call)
            )
            try:
                for step in self.graph.stream(payload, thread(run), stream_mode="updates"):
                    for name, update in step.items():
                        if name != "__interrupt__":
                            event(name, update or {})
                return self.snapshot(run)
            finally:
                current_budget.reset(token)


def live_runner(config, *, development=False, before_model_call=None):
    if any(not config[k] for k in REQUIRED):
        raise ValueError("Gemini and Adzuna credentials are required.")
    policy = RequestPolicy.load(config)
    limited = development or policy.require_fetch_confirmation
    limits = Limits(
        analysis_batch_size=config.get("ANALYSIS_BATCH_SIZE") or 9,
        workers=config.get("ANALYSIS_WORKERS") or 1,
        page_size=policy.page_size,
        pages=policy.max_pages,
    )
    folder = ROOT / ".local"
    folder.mkdir(exist_ok=True)
    try:
        brain = Gemini(
            config["GOOGLE_API_KEY"],
            config["GEMINI_MODEL"] or "gemini-3.5-flash-lite",
            config.get("GEMINI_FALLBACK_MODEL"),
        )
    except Exception:
        raise ValueError(
            "Gemini client setup failed. Check the local model and key settings."
        ) from None
    saver = SqliteSaver(sqlite3.connect(folder / "research.sqlite", check_same_thread=False))
    usage = Usage(folder / "usage.sqlite", development=development, policy=policy)
    provider = Adzuna(
        config["ADZUNA_APP_ID"],
        config["ADZUNA_APP_KEY"],
        usage=usage,
        require_fetch_confirmation=limited,
    )
    return Runner(
        build_graph(brain, provider, saver, limits),
        usage if limited else None,
        Preferences(folder / "preferences.sqlite"),
        before_model_call,
    )
