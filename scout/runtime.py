"""Single-process local runner. Only an outstanding interrupt can be resumed."""

import hashlib
import os
import re
import sqlite3
from threading import RLock

from dotenv import dotenv_values
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command

from .config import ROOT, Limits
from .graph import build_graph, thread
from .model import Gemini
from .provider import Adzuna

REQUIRED = ("GOOGLE_API_KEY", "ADZUNA_APP_ID", "ADZUNA_APP_KEY")


def configuration():
    values = {**dotenv_values(ROOT / ".env", encoding="utf-8-sig"), **os.environ}
    return {k: values.get(k, "") for k in (*REQUIRED, "GEMINI_MODEL", "ANALYSIS_WORKERS")}


def browser_thread(locator: str, owner: str) -> str | None:
    if not re.fullmatch(r"[0-9a-f]{32}", locator) or not owner:
        return None
    return hashlib.sha256(f"{owner}|{locator}".encode()).hexdigest()


class Runner:
    def __init__(self, graph):
        self.graph = graph
        self.locks = [RLock() for _ in range(32)]

    def snapshot(self, run):
        return self.graph.get_state(thread(run))

    def run(
        self, run, *, initial=None, interrupt_id=None, reply=None, event=lambda name, update: None
    ):
        lock = self.locks[int(hashlib.sha256(run.encode()).hexdigest()[:4], 16) % len(self.locks)]
        with lock:
            state = self.snapshot(run)
            if initial is not None:
                if state.values:
                    return state
                payload = initial
            else:
                active = {i.id for i in state.interrupts}
                if not interrupt_id or interrupt_id not in active:
                    return state
                payload = Command(resume={interrupt_id: reply})
            for step in self.graph.stream(payload, thread(run), stream_mode="updates"):
                for name, update in step.items():
                    if name != "__interrupt__":
                        event(name, update or {})
            return self.snapshot(run)


def live_runner(config):
    if any(not config[k] for k in REQUIRED):
        raise ValueError("Gemini and Adzuna credentials are required.")
    limits = Limits(workers=config.get("ANALYSIS_WORKERS") or 1)
    folder = ROOT / ".local"
    folder.mkdir(exist_ok=True)
    try:
        brain = Gemini(config["GOOGLE_API_KEY"], config["GEMINI_MODEL"] or "gemini-3.5-flash-lite")
    except Exception:
        raise ValueError(
            "Gemini client setup failed. Check the local model and key settings."
        ) from None
    saver = SqliteSaver(sqlite3.connect(folder / "research.sqlite", check_same_thread=False))
    return Runner(
        build_graph(brain, Adzuna(config["ADZUNA_APP_ID"], config["ADZUNA_APP_KEY"]), saver, limits)
    )
