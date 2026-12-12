"""Local attempt ledger. Commit before sending so a crash cannot refund a request."""

import sqlite3
from contextlib import closing
from pathlib import Path

from .config import RequestPolicy


class ProviderError(RuntimeError):
    """Only safe diagnostics cross the provider boundary."""


class Usage:
    def __init__(
        self, path: Path, *, development: bool = False, policy: RequestPolicy | None = None
    ):
        self.policy = policy or RequestPolicy()
        self.path = path
        self.development = development
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("""CREATE TABLE IF NOT EXISTS attempts (
                id TEXT PRIMARY KEY, development INTEGER NOT NULL,
                started TEXT DEFAULT CURRENT_TIMESTAMP)""")

            fields = db.execute("PRAGMA table_info(attempts)").fetchall()
            # Version one used a single integer flag in position two.
            if [c[1] for c in fields] != ["id", "development", "started"]:
                if (
                    len(fields) != 3
                    or fields[0][1] != "id"
                    or fields[2][1] != "started"
                    or fields[1][2] != "INTEGER"
                    or not fields[1][1].isalpha()
                ):
                    raise ProviderError("Unrecognised request ledger schema.")
                db.execute(f'ALTER TABLE attempts RENAME COLUMN "{fields[1][1]}" TO development')

    def counts(self) -> tuple[int, int]:
        with closing(sqlite3.connect(self.path)) as db:
            return db.execute(
                "SELECT count(*), coalesce(sum(development),0) FROM attempts"
            ).fetchone()

    def reserve(self, token: str, limited: bool) -> None:
        if not token:
            raise ProviderError("A new request approval is required.")
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            total, used = db.execute(
                "SELECT count(*), coalesce(sum(development),0) FROM attempts"
            ).fetchone()
            if self.development and used >= self.policy.development_limit:
                raise ProviderError("The development request budget is exhausted.")
            if total >= self.policy.local_limit:
                raise ProviderError("The estimated local allowance is exhausted.")
            try:
                db.execute(
                    "INSERT INTO attempts(id,development) VALUES (?,?)", (token, self.development)
                )
            except sqlite3.IntegrityError:
                raise ProviderError("This request was already attempted.") from None
