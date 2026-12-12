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
