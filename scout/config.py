from pathlib import Path

from pydantic import Field, model_validator

from .schema import Model

ROOT = Path(__file__).resolve().parent.parent
# Markets supported by this adapter. Extend after verifying the country endpoint.
COUNTRIES = {
    "at",
    "au",
    "be",
    "br",
    "ca",
    "ch",
    "de",
    "es",
    "fr",
    "gb",
    "in",
    "it",
    "mx",
    "nl",
    "nz",
    "pl",
    "sg",
    "us",
    "za",
}


class Limits(Model):
    analysis_batch_size: int = Field(default=9, ge=1, le=12)
    workers: int = Field(default=1, ge=1, le=2)
    target: int = Field(default=100, ge=1, le=300)
    sufficient: int = Field(default=30, ge=1, le=300)
    days: int = Field(default=30, ge=1, le=60)
    extended_days: int = Field(default=60, ge=1, le=60)
    rounds: int = Field(default=3, ge=1, le=3)
    records: int = Field(default=300, ge=1, le=300)
    pages: int = Field(default=12, ge=1, le=12)
    page_size: int = Field(default=25, ge=1, le=50)

    @model_validator(mode="after")
    def check_window(self):
        if self.extended_days < self.days:
            raise ValueError("Extended window must include initial window")
        return self


class RequestPolicy(Model):
    require_fetch_confirmation: bool = True
    local_limit: int = Field(default=25, ge=1)
    development_limit: int = Field(default=8, ge=1)
    max_pages: int = Field(default=12, ge=1, le=12)
    page_size: int = Field(default=50, ge=1, le=50)

    @classmethod
    def load(cls, values):
        confirm = (
            str(values.get("REQUIRE_FETCH_CONFIRMATION", values.get("LOW_QUOTA", "true")))
            .strip()
            .lower()
            != "false"
        )
        overrides = {
            name: values[key]
            for name in ("local_limit", "max_pages", "page_size")
            if values.get(key := "ADZUNA_" + name.upper())
        }
        if not confirm:
            overrides.setdefault("page_size", 25)
        return cls(require_fetch_confirmation=confirm, **overrides)
