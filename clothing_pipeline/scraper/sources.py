"""Verified public storefront registry.

Every entry here was probed against its public `/products.json` feed and its
storefront currency declaration. Nothing is guessed: a store appears only if the
feed returned real products and the currency could be read from the page.

`verified_at` is refreshed by `scripts/verify_sources.py`. Stale entries are
reported by the UI rather than silently trusted.

No user-supplied hosts, no paid APIs, no CAPTCHA solving, no proxy rotation.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class Store:
    slug: str
    name: str
    root: str
    currency: str
    country: str
    verified_at: str
    notes: str = ""
    feed: str = "shopify"


# Verified 11 Dec 2026: HTTP 200 on /products.json with >=1 product, currency
# read from Shopify.currency.active on the storefront HTML.
STORES: tuple[Store, ...] = (
    # ── India / INR ──────────────────────────────────────────────────────
    Store("nonasties", "No Nasties", "https://www.nonasties.in", "INR", "IN",
          "2026-12-11", "Organic cotton, ethical basics"),
    Store("femella", "Femmella", "https://www.femmella.com", "INR", "IN",
          "2026-12-11", "Womenswear, dresses and tops"),
    Store("nobero", "Nobero", "https://nobero.com", "INR", "IN",
          "2026-12-11", "Everyday casuals"),
    Store("summerhouse", "The Summer House", "https://thesummerhouse.in", "INR", "IN",
          "2026-12-11", "Resort and occasion wear"),
    Store("snitch", "Snitch", "https://snitch.co.in", "INR", "IN",
          "2026-12-11", "Menswear, fast fashion"),
    Store("wrogn", "WROGN", "https://wrogn.com", "INR", "IN",
          "2026-12-11", "Menswear street style"),
    Store("urbanmonkey", "Urban Monkey", "https://www.urbanmonkey.com", "INR", "IN",
          "2026-12-11", "Streetwear and prints"),
    Store("houseofrare", "House of Rare", "https://www.thehouseofrare.com", "INR", "IN",
          "2026-12-11", "Premium Indian womenswear"),
    Store("suta", "Suta", "https://www.suta.in", "INR", "IN",
          "2026-12-11", "Sarees and ethnic wear"),
    Store("mulmul", "Mulmul", "https://shopmulmul.com", "INR", "IN",
          "2026-12-11", "Ethnic and fusion wear"),
    Store("aachho", "Aachho", "https://www.aachho.com", "INR", "IN",
          "2026-12-11", "Jaipuri ethnic wear"),
    Store("saltattire", "Salt Attire", "https://saltattire.com", "INR", "IN",
          "2026-12-11", "Contemporary Indian wear"),
    Store("tistabene", "Tistabene", "https://www.tistabene.com", "INR", "IN",
          "2026-12-11", "Accessories and apparel"),
    Store("andamen", "Andamen", "https://www.andamen.com", "INR", "IN",
          "2026-12-11", "Premium menswear"),
    Store("redwolf", "Redwolf", "https://www.redwolf.in", "INR", "IN",
          "2026-12-12", "Pop-culture apparel; public feed exposes only a small polo range"),
    Store("jaywalking", "Jaywalking", "https://www.jaywalking.in", "INR", "IN",
          "2026-12-11", "Accessories and streetwear"),
    # ── United States / USD ──────────────────────────────────────────────
    Store("everlane", "Everlane", "https://www.everlane.com", "USD", "US",
          "2026-12-11", "Transparent-pricing essentials"),
    Store("allbirds", "Allbirds", "https://www.allbirds.com", "USD", "US",
          "2026-12-12", "Sustainable footwear and apparel"),
)

BY_SLUG = {s.slug: s for s in STORES}
DEFAULT_SOURCES = tuple(s.slug for s in STORES if s.currency == "INR")
LEGACY_SOURCES = ("myntra", "ajio", "amazon")
# `ALL_SOURCES` is the full validation set: registry stores, the legacy browser
# surfaces, and the local import target. Dropping the legacy slugs here rejected
# callers that still pass `source="ajio"`.
ALL_SOURCES = tuple(s.slug for s in STORES) + LEGACY_SOURCES + ("local",)
LIVE_SOURCES = tuple(s.slug for s in STORES) + LEGACY_SOURCES

# Backwards-compatible mapping shape used by the original feed scraper.
FEED_STORES = {s.slug: (s.name, s.root) for s in STORES}
STORE_CURRENCY = {s.slug: s.currency for s in STORES}


def source_label(slug: str) -> str:
    store = BY_SLUG.get(slug)
    if store:
        return store.name
    return {"local": "Imported local catalog", "myntra": "Myntra",
            "ajio": "Ajio", "amazon": "Amazon India"}.get(slug, slug.title())


def source_options() -> list[dict]:
    """Public, serialisable list for the frontend source picker."""
    out = [{"slug": "local", "name": "Imported local catalog",
            "currency": None, "country": None, "verified_at": None,
            "notes": "Saved observations only; never fetched live."}]
    for store in STORES:
        out.append({"slug": store.slug, "name": store.name,
                    "currency": store.currency, "country": store.country,
                    "verified_at": store.verified_at, "notes": store.notes})
    return out
