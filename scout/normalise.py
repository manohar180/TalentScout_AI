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


# Adzuna documents numeric bounds in endpoint-local currency, without a universal period.
LOCAL_CURRENCY = dict(
    zip(
        "at au be br ca ch de es fr gb in it mx nl nz pl sg us za".split(),
        "EUR AUD EUR BRL CAD CHF EUR EUR EUR GBP INR EUR MXN EUR NZD PLN SGD USD ZAR".split(),
        strict=True,
    )
)
AMOUNT = r"(?:\d{1,3}(?:,\d{2})*,\d{3}|\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
CURRENCY = (
    r"INR|USD|CAD|AUD|NZD|SGD|GBP|EUR|CHF|PLN|BRL|MXN|ZAR|(?:US|CA|A|AU|NZ|S|SG|MX|R)\$|[$£€₹]"
)
PAY = re.compile(
    rf"(?<![\w.,])(?P<currency>{CURRENCY})?\s*(?P<lo>{AMOUNT})\s*(?P<a>k\b|lakhs?\b)?"
    rf"(?:\s*(?:[-–—]|to)\s*(?P<second>{CURRENCY})?\s*(?P<hi>{AMOUNT})\s*(?P<b>k\b|lakhs?\b)?)?"
    r"\s*(?:(?:per\s+|/\s*|an?\s+)(?P<period>year|annum|month|week|day|hour|hr|mo|yr)|(?P<unit>LPA|annually|annual|yearly|monthly|hourly|p\.\s*a\.?))?(?!\w|,\d|\.\d)",
    re.I,
)
PERIODS = {
    "annum": "year",
    "annual": "year",
    "annually": "year",
    "yearly": "year",
    "yr": "year",
    "monthly": "month",
    "mo": "month",
    "hourly": "hour",
    "hr": "hour",
    "lpa": "year",
}
DOLLARS = {"us": "USD", "ca": "CAD", "au": "AUD", "nz": "NZD", "sg": "SGD"}
NON_PAY = re.compile(
    r"\b(bonus|commission|equity|revenue|target|project|budget|sales|account|stock|turnover|funding|profit|clients?|investment|benefits?)s?\b",
    re.I,
)


def salary(raw, description, country):
    flag = {"0": False, "false": False, "1": True, "true": True}.get(
        str(raw.get("salary_is_predicted")).strip().lower()
    )
    low, high = (number(raw.get(k)) for k in ("salary_min", "salary_max"))
    values = dict(predicted=flag, disclosed=False)
    if flag is True:
        return values
    if low or high:
        if flag is None:
            values["pay_issue"] = "Unknown prediction status"
        else:
            values.update(
                disclosed=True,
                currency=LOCAL_CURRENCY.get(country),
                pay_low=low,
                pay_high=high,
                pay_issue="Incomplete range"
                if not (low and high)
                else "Invalid range"
                if low > high
                else "Pay period unavailable",
            )
    candidates = []
    for m in PAY.finditer(description):
        before = re.split(r"[.;|\n]", description[: m.start()])[-1][-80:]
        after = description[m.end() :].lstrip()
        label = re.search(r"\b(?:salary|base pay|compensation|pay rate|pay|wage)\b", before, re.I)
        unit = (m["period"] or m["unit"] or "").lower()
        if unit.startswith("p."):
            unit = "year"
        prefix = re.search(
            r"\b(annual|yearly|monthly|hourly)\s+(?:base\s+)?(?:salary|pay|wage|compensation)\s*[:=-]?\s*$",
            before,
            re.I,
        )
        if prefix:
            period = PERIODS[prefix[1].lower()]
            if unit and PERIODS.get(unit, unit) != period:
                return {**values, "disclosed": True, "pay_issue": "Conflicting pay periods"}
            unit = unit or period
        if (
            label
            and not m["currency"]
            and not unit
            and re.match(r"(?:years?|months?|days?|hours?|%|people|employees)\b", after, re.I)
        ):
            continue
        if not (label or unit == "lpa" or m["currency"] and (unit or m["hi"])):
            continue
        if (
            NON_PAY.search(before[label.end() :] if label else before)
            or (
                label
                and re.search(
                    r"(?:bonus|equity|revenue|budget|target)\s+(?:pay|compensation|salary)",
                    before,
                    re.I,
                )
            )
            or re.match(
                r"(?:in |of |as )?(?:bonus|equity|budget|revenue|commission|in sales|project|target|stock|account)\b",
                after,
                re.I,
            )
        ):
            continue
        if (
            not unit
            and not label
            and before.strip()
            and not re.search(r"\b(?:offers?|earn|pays?|paying|range)\b", before, re.I)
        ):
            continue
        candidates.append((m, unit, before, after))
    if len(candidates) != 1:
        if candidates:
            values.update(disclosed=True, pay_issue="Multiple pay amounts")
        return values
    m, unit, before, after = candidates[0]
    values.update(disclosed=True, pay_excerpt=m.group().strip())
    if re.search(r"\d(?:,|\s*[-–—])\s*$", before):
        values["pay_issue"] = "Invalid range"
        return values

    def reject(issue):
        return {**values, "pay_issue": issue}

    if (
        re.search(r"\b(up to|from|over|at least|starting at)\s*$", before, re.I)
        and not m["hi"]
        or after.startswith("+")
    ):
        return reject("Open-ended salary")

    if re.match(r"plus (?:a )?bonus", after, re.I):
        return reject("Bonus-inclusive amount")

    def currency(symbol):
        code = (symbol or "").upper()
        return {
            "₹": "INR",
            "€": "EUR",
            "£": "GBP",
            "$": DOLLARS.get(country),
            "US$": "USD",
            "CA$": "CAD",
            "AU$": "AUD",
            "A$": "AUD",
            "SG$": "SGD",
            "S$": "SGD",
            "NZ$": "NZD",
            "MX$": "MXN",
            "R$": "BRL",
        }.get(code, code)

    code = currency(m["currency"])
    if m["second"] and currency(m["second"]) != code:
        return reject("Incompatible currency")
    lakh = unit == "lpa" or "lakh" in ((m["a"] or "") + (m["b"] or "")).lower()
    if lakh:
        if code and code != "INR":
            return reject("Incompatible currency")
        code = "INR"
    if not code:
        return reject("Currency unavailable")
    left, right = (v.lower() if v else "" for v in (m["a"], m["b"]))
    if (left and right and left.rstrip("s") != right.rstrip("s")) or (
        lakh and "k" in (left, right)
    ):
        return reject("Invalid range")
    a, b = (number(v.replace(",", "")) for v in (m["lo"], m["hi"] or m["lo"]))
    if not a or not b or re.match(r"(?:[-–—]|\+|to\b|,\d|\.\d)", after, re.I):
        return reject("Invalid range")

    # A trailing suffix may qualify two small numbers. Never rescale a written-out amount.
    def scale(suffix):
        return 1000 if suffix == "k" else 100000 if suffix or unit == "lpa" else 1

    if not m["hi"]:
        right = left
    elif right and not left and a < 1000 and b < 1000:
        left = right
    if unit == "lpa" and max(a, b) >= 1000:
        return reject("Ambiguous salary scale")
    if (left and a >= 1000) or (right and b >= 1000):
        return reject("Ambiguous salary scale")
    a *= scale(left)
    b *= scale(right)
    if a > b or not math.isfinite(b * 12):
        return reject("Invalid range")
    if not unit:
        values.update(currency=code, pay_low=a, pay_high=b)
        return reject("Pay period unavailable")
    values.update(
        pay_issue=None,
        currency=code,
        pay_low=a,
        pay_high=b,
        period=PERIODS.get(unit, unit),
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
