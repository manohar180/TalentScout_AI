"""Render monetary amounts in the original currency."""

SYMBOLS = {
    "INR": "₹",
    "USD": "$",
    "GBP": "£",
    "CAD": "CA$",
    "AUD": "A$",
    "NZD": "NZ$",
    "SGD": "S$",
    "EUR": "€",
    "ZAR": "R ",
    "BRL": "R$",
    "MXN": "MX$",
    "PLN": "PLN ",
    "CHF": "CHF ",
}


def money(amount: float, currency: str) -> str:
    whole, decimal = f"{amount:.2f}".split(".")
    digits = whole[-3:]
    rest = whole[:-3]
    size = 2 if currency == "INR" else 3
    while rest:
        digits = rest[-size:] + "," + digits
        rest = rest[:-size]
    fraction = "" if decimal == "00" else "." + decimal
    return SYMBOLS.get(currency, currency + " ") + digits + fraction


def pay_label(low, high, currency, period):
    if not currency or (low is None and high is None):
        return ""
    if low is None:
        text = "Up to " + money(high, currency)
    elif high is None:
        text = "From " + money(low, currency)
    elif high < low:
        return ""
    else:
        text = money(low, currency)
        if high != low:
            text += "–" + money(high, currency)
    if not period:
        return text + " · Pay period unspecified"
    text += " per " + period
    if (
        currency == "INR"
        and period == "year"
        and low is not None
        and high is not None
        and low >= 100000
    ):

        def lakh(x):
            return f"{x / 100000:.2f}".rstrip("0").rstrip(".")

        if low % 1000 == 0 and high % 1000 == 0:
            span = lakh(low) if low == high else lakh(low) + "–" + lakh(high)
            text += f" (₹{span} LPA)"
    return text
