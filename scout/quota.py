"""Local attempt ledger. Commit before sending so a crash cannot refund a request."""

import sqlite3
from contextlib import closing
from pathlib import Path


class ProviderError(RuntimeError):
    """Only safe diagnostics cross the provider boundary."""


class Usage:
    def __init__(self, path: Path, *, codex: bool = False):
        self.path = path
        self.codex = codex
        with closing(sqlite3.connect(path)) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS attempts (
                id TEXT PRIMARY KEY, codex INTEGER NOT NULL,
                started TEXT DEFAULT CURRENT_TIMESTAMP)""")

    def counts(self) -> tuple[int, int]:
        with closing(sqlite3.connect(self.path)) as db:
            return db.execute("SELECT count(*), coalesce(sum(codex),0) FROM attempts").fetchone()

    def reserve(self, token: str, limited: bool) -> None:
        if not token:
            raise ProviderError("A new request approval is required.")
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            total, used = db.execute(
                "SELECT count(*), coalesce(sum(codex),0) FROM attempts"
            ).fetchone()
            if self.codex and used >= 8:
                raise ProviderError("The eight-call development budget is exhausted.")
            if limited and total >= 25:
                raise ProviderError("The estimated local allowance is exhausted.")
            try:
                db.execute("INSERT INTO attempts(id,codex) VALUES (?,?)", (token, self.codex))
            except sqlite3.IntegrityError:
                raise ProviderError("This request was already attempted.") from None
