"""Conservative source normalization and record linkage."""

import hashlib
import html
import math
import re
from datetime import UTC, datetime
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from .schema import JobPosting


def clean(value: object, limit: int = 5000) -> str:
    if not isinstance(value, str):
        return ""
    return " ".join(re.sub(r"<[^>]{1,300}>", " ", html.unescape(value[: limit * 2])).split())[
        :limit
    ]


def number(value):
    try:
        result = float(value)
        return (
            result if not isinstance(value, bool) and math.isfinite(result) and result > 0 else None
        )
    except (ValueError, TypeError, OverflowError):
        return None


def safe_url(value) -> str:
    try:
        p = urlsplit(clean(value, 2000))
        if p.scheme not in {"http", "https"} or not p.hostname or p.username or p.password:
            return ""
        params = parse_qsl(p.query)
        if any(k.casefold() in {"app_id", "app_key", "api_key", "access_token"} for k, _ in params):
            return ""
        query = [(k, v) for k, v in params if not k.lower().startswith("utm_")]
        return urlunsplit((p.scheme.lower(), p.netloc.lower(), p.path, urlencode(query), ""))
    except ValueError:
        return ""


def timestamp(value):
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return dt.astimezone(UTC) if dt.tzinfo else None
    except (ValueError, OverflowError):
        return None


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()[:24]


# Only accept a whole, explicitly labelled base-pay clause, including currency and period.
# A bare "up to", bonus, mixed range, or unmatched suffix cannot become a fixed salary.
AMOUNT = r"\d+(?:(?:,\d{2})*,\d{3}|(?:,\d{3})+)?(?:\.\d+)?"
CURRENCY = r"INR|USD|CAD|AUD|NZD|SGD|GBP|EUR|CHF|PLN|BRL|MXN|ZAR|[$£€₹]"
PAY = re.compile(
    rf"(?:^|[.;|\n]|\b)(?:base (?:pay|salary)|salary|pay rate|pay)(?:\s*[:=]\s*|\s+)"
    rf"(?P<currency>{CURRENCY})?\s*(?P<lo>{AMOUNT})"
    rf"(?:\s*(?:[-–—]|to)\s*(?P<second>{CURRENCY})?\s*(?P<hi>{AMOUNT}))?\s*"
    r"(?:(?:per\s+|/\s*|an?\s+)(?P<period>year|annum|month|week|day|hour)|(?P<lpa>LPA|lakhs? per annum)|(?P<unit>annual(?:ly)?|yearly|monthly|hourly|/hr|/mo|/yr))"
    r"(?=\s*(?:$|[.;|](?!\d)))",
    re.I,
)
PERIODS = {
    "annum": "year",
    "year": "year",
    "hour": "hour",
    "day": "day",
    "week": "week",
    "month": "month",
}
DOLLARS = {"us": "USD", "ca": "CAD", "au": "AUD", "nz": "NZD", "sg": "SGD"}


def salary(raw, description, country):
    flag = {"0": False, "false": False, "1": True, "true": True}.get(
        str(raw.get("salary_is_predicted")).strip().lower()
    )
    low, high = (number(raw.get(k)) for k in ("salary_min", "salary_max"))
    disclosed = flag is False and bool(low or high)
    values = dict(predicted=flag, disclosed=bool(disclosed))
    if flag is True:
        return values
    if disclosed:
        values["pay_issue"] = (
            "Invalid range"
            if low and high and low > high
            else "Incomplete range"
            if not (low and high)
            else "Pay period and currency unavailable"
        )
    # Only count unambiguous labelled amounts as additional disclosures.
    clause = re.search(
        rf"\b(?:salary|pay rate|pay)\s*[:=]\s*(?P<open>up to|from|at least|over)?\s*(?:{CURRENCY})?\s*{AMOUNT}(?P<plus>\+)?",
        description,
        re.I,
    )
    if clause:
        values.update(
            disclosed=True,
            pay_issue="Open-ended salary"
            if clause["open"] or clause["plus"]
            else "Insufficient pay information",
        )
        if clause["open"] or clause["plus"]:
            return values
        if re.fullmatch(
            rf"(?:{CURRENCY})?\s*{AMOUNT}(?:\s*[-–—]\s*(?:{CURRENCY})?\s*{AMOUNT})?[.;]?",
            description[clause.start() :].split(":", 1)[-1].strip(),
            re.I,
        ):
            values["pay_issue"] = "Pay period unavailable"
    matches = list(PAY.finditer(description))
    if len(matches) != 1:
        return values
    m = matches[0]
    if m["second"] and (m["second"] or "").upper() != (m["currency"] or "").upper():
        values["pay_issue"] = "Incompatible currency"
        return values
    currency = (m["currency"] or "").upper()
    currency = {"₹": "INR", "€": "EUR", "£": "GBP", "$": DOLLARS.get(country)}.get(
        currency, currency
    )
    if m["lpa"] and currency in {"", "INR"}:
        currency = "INR"
    if not currency or (m["lpa"] and currency != "INR"):
        values.update(disclosed=True, pay_issue="Currency unavailable")
        return values
    scale = 100000 if m["lpa"] else 1
    a, b = (number(s.replace(",", "")) for s in (m["lo"], m["hi"] or m["lo"]))
    values.update(disclosed=True, pay_issue="Invalid range")
    if a and b and a <= b and math.isfinite(b * scale):
        values.update(
            disclosed=True,
            pay_issue=None,
            pay_low=a * scale,
            pay_high=b * scale,
            currency=currency,
            period="year"
            if m["lpa"]
            else PERIODS[m["period"].lower()]
            if m["period"]
            else {
                "annual": "year",
                "annually": "year",
                "yearly": "year",
                "monthly": "month",
                "hourly": "hour",
                "/hr": "hour",
                "/mo": "month",
                "/yr": "year",
            }[m["unit"].lower()],
        )
    return values


def normalise(raw: object, country: str) -> JobPosting | None:
    if not isinstance(raw, dict) or not (title := clean(raw.get("title"), 240)):
        return None
    desc = clean(raw.get("description"))
    url = safe_url(raw.get("redirect_url"))
    source_id = raw.get("id")
    if isinstance(source_id, bool) or not isinstance(source_id, (str, int)):
        source_id = ""
    source_id = str(source_id).strip()
    if not source_id and not reliable_url(url):
        return None

    def display(field):
        group = raw.get(field)
        return clean(group.get("display_name"), 200) if isinstance(group, dict) else ""

    identifier = (
        source_id if re.fullmatch(r"[A-Za-z0-9_-]{1,80}", source_id) else digest(source_id or url)
    )
    return JobPosting(
        id=f"ad-{country}-{identifier}",
        title=title,
        description=desc,
        url=url,
        employer=display("company"),
        location=display("location"),
        created=timestamp(raw.get("created")),
        contract=clean(raw.get("contract_type"), 80),
        basis=clean(raw.get("contract_time"), 80),
        **salary(raw, desc, country),
    )


def reliable_url(url):
    return bool(
        url and re.search(r"(?:/details/|/land/ad/|/jobs?/|[?&](?:id|jobid)=)[\w-]*\d", url, re.I)
    )


def identities(p: JobPosting) -> set[str]:
    keys = {"id:" + p.id}
    if reliable_url(p.url):
        keys.add("url:" + p.url)
    fields = [p.employer, p.title, p.location, p.description]
    generic = {"unknown", "confidential", "various", "n/a", "undisclosed"}
    if (
        all(f and f.casefold() not in generic for f in fields)
        and len(set(p.description.split())) >= 24
    ):
        keys.add("text:" + digest("|".join(s.casefold() for s in fields)))
    return keys
