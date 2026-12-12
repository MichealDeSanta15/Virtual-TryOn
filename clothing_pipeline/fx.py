"""Currency conversion with a cached, explicit rate table.

Rates are static reference values, not a live FX feed. Every converted price is
marked `approx` in the UI so a shopper never mistakes it for a checkout quote.
No network call is required, which keeps offline search working.
"""
from datetime import date

# Reference rates relative to 1 INR. Update deliberately, not silently.
BASE = "INR"
RATES_TO_INR: dict[str, float] = {
    "INR": 1.0,
    "USD": 88.4,
    "EUR": 95.2,
    "GBP": 111.9,
    "AED": 24.1,
    "ZAR": 4.75,
    "AUD": 57.8,
    "CAD": 62.6,
    "SGD": 65.5,
}
RATES_UPDATED = "2026-12-11"

SYMBOLS = {"INR": "₹", "USD": "$", "EUR": "€", "GBP": "£",
           "AED": "AED ", "ZAR": "R", "AUD": "A$", "CAD": "C$", "SGD": "S$"}


def supported(currency: str | None) -> bool:
    return bool(currency) and currency.upper() in RATES_TO_INR


def convert(amount: float | None, source: str, target: str) -> float | None:
    """Convert between two currencies via the INR base. Returns None if unknown."""
    if amount is None:
        return None
    src, dst = (source or BASE).upper(), (target or BASE).upper()
    if src == dst:
        return round(float(amount), 2)
    if src not in RATES_TO_INR or dst not in RATES_TO_INR:
        return None
    inr = float(amount) * RATES_TO_INR[src]
    return round(inr / RATES_TO_INR[dst], 2)


def to_inr(amount: float | None, currency: str | None) -> float | None:
    return convert(amount, currency or BASE, "INR")


def symbol(currency: str | None) -> str:
    return SYMBOLS.get((currency or BASE).upper(), (currency or "") + " ")


def table() -> dict:
    return {"base": BASE, "rates": dict(RATES_TO_INR),
            "updated": RATES_UPDATED, "approx": True,
            "note": "Static reference rates for display only; verify at the retailer."}
