# Free live clothing catalog

**18 verified storefronts · INR + USD · no API keys, no paid proxies, no scraping credits.**

This catalog is built on one rule: a store appears here only if its own public
`/products.json` feed returned real products and its own storefront declared a
currency we can convert. Nothing is invented, and a failing store is reported
instead of being silently replaced with saved rows.

Verify the registry at any time. This is the tool that keeps the list honest:

```powershell
.\.venv\Scripts\python.exe scripts\verify_sources.py          # report
.\.venv\Scripts\python.exe scripts\verify_sources.py --update # refresh verified_at
```

Last full run: **18/20 usable** (two ZAR stores were dropped after their feeds
stopped serving products — see *Removed stores* below).

## Registered stores

| Currency | Stores |
| --- | --- |
| INR | `nonasties` `femella` `nobero` `summerhouse` `snitch` `wrogn` `urbanmonkey` `houseofrare` `suta` `mulmul` `aachho` `saltattire` `tistabene` `andamen` `redwolf` `jaywalking` |
| USD | `everlane` `allbirds` |

`redwolf` exposes only a small polo range in its public feed; the scraper reports
that honestly rather than padding results.

The registry lives in `clothing_pipeline/scraper/sources.py` as a declarative
`Store` dataclass list. Adding a store is one entry; the network allowlist, the
filter vocabulary and the UI source picker all derive from it, so they cannot
drift out of sync.

## How a search actually runs

1. **Discovery** — for each selected store, fetch the storefront, read the
   declared currency, then page `/products.json` (bounded at 6 pages / 600
   records per store).
2. **Parsing** — keep only single, supported garments; resolve colour, pattern,
   fabric, sleeve, neckline, fit and gender from the title, product type and tags.
3. **Normalising** — convert the price to INR with a static reference rate, mark
   it approximate, and compute the discount from `compare_at_price` when the
   retailer supplies one.
4. **Photo fetch** — download the actual product image through the allowlisted
   transport and reject anything that does not decode.
5. **Scoring** — score each photo for try-on suitability (background clutter,
   garment coverage, edge cropping, contrast) and label it.

Step 5 is advisory. A low score reorders results; it never deletes a valid
product, because the shopper may still want to see it.

## Filters

Structured filters (`color_family`, `pattern`, `fabric`, `sleeve`, `neckline`,
`fit`, `gender`, `category`, `brand`, `source`), numeric filters
(`min_quality`, `min_discount`), boolean `available_only`, seven sort orders and
INR budgets (`3000`, `under 3,000`, `1500-5000`, `above 10000`).

Facets are computed over the saved catalog so the filter UI narrows with the
search instead of offering dead ends.

## Multi-currency

`clothing_pipeline/fx.py` holds a static INR-base reference table. Every product
keeps its original `price` + `currency`; `price_inr` is the normalised value used
for budgets and sorting, and `price_display` is a clearly-labelled approximate
conversion for the UI. Budgets are always entered in INR.

A currency with no known rate is **rejected at fetch time** rather than assumed
to be INR — a wrong price is worse than a skipped product.

## Honesty contract

- Live means *fetched during this search*, not "in stock".
- A failed store appears in the per-source status with its real error.
- A budget or filter never silently relaxes. No match returns no match.
- Saved catalog rows are never substituted for a failed live fetch.
- A store can disappear because its public feed changed. That is reported, not
  papered over.

## Store pacing and streaming

Two details decide whether a live scan feels instant or stuck, and both are
measurable rather than assumed.

- **Images are paced per retailer, not per CDN host.** Every Shopify store's
  photos resolve to `cdn.shopify.com`. Keying the rate limiter by hostname put
  all sixteen stores into one 1 req/s queue, which serialised a scan into several
  minutes and pushed each store past its own deadline. Images are now paced per
  store (`IMAGE_MIN_DELAY`); a declared `Crawl-delay` still raises that store's
  floor, so a retailer that asks to be read slowly is still read slowly.
- **Results stream.** Each store is written to the database as it finishes, and
  the search job exposes a snapshot (`partial`) that the UI renders immediately.
  A snapshot's rows already carry database ids, so thumbnails load while the
  remaining stores are still being read.
- **Validation is memoised.** `verify_local_image_cached` remembers the answer
  against `(path, size, mtime)`, so filtering or sorting does not re-decode
  hundreds of photos.

`ScraperOrchestrator.STORE_DEADLINE` bounds one store; the orchestrator keeps
whatever that store already downloaded.

## Removed stores

| Store | Reason |
| --- | --- |
| `woolworths-za` | `/products.json` returns HTML, not products |
| `zando` | Redirects to a different domain; no longer a Shopify storefront |

They are kept in this list, not the registry, so the decision is auditable.

## Dependencies

`requirements-catalog.txt` adds `aiohttp`, `protego` and `requests`. Playwright
is **only** needed for the legacy browser adapters (`myntra`, `ajio`, `amazon`);
the feed stores above never touch it. Browser adapters are imported lazily, so a
feed-only install cannot fail because Chromium is missing.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-catalog.txt
```
