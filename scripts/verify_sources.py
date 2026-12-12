"""Probe every registered storefront and report what actually works.

Run:  .\.venv\Scripts\python.exe scripts/verify_sources.py
      .\.venv\Scripts\python.exe scripts/verify_sources.py --update

This is the tool that keeps `sources.py` honest. It checks, per store:

  * the homepage answers 200,
  * the storefront declares a currency we have an FX rate for,
  * `/products.json` returns real products,
  * the product photos are fetchable from an allowed host.

`--update` rewrites `verified_at` for stores that pass, so the registry can only
claim a visit that actually happened. Nothing is ever removed automatically: a
failing store is reported for a human to decide on, because a transient network
error must not silently shrink the catalog.
"""
import argparse
import asyncio
import json
import re
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from clothing_pipeline.fx import supported                      # noqa: E402
from clothing_pipeline.scraper.network import SafeTransport      # noqa: E402
from clothing_pipeline.scraper.shopify import image_url, storefront_currency  # noqa: E402
from clothing_pipeline.scraper.sources import STORES             # noqa: E402


async def probe(transport, store, sample_images=2):
    """Return a dict describing one store's live state. Never raises."""
    result = {"slug": store.slug, "name": store.name, "root": store.root,
              "ok": False, "products": 0, "currency": None, "images_ok": 0,
              "error": None}
    try:
        status, home, _ = await transport.get(store.root + "/", max_bytes=9 * 1024 * 1024)
        if status != 200:
            result["error"] = f"homepage HTTP {status}"
            return result

        try:
            currency = storefront_currency(home.decode("utf-8", "replace"))
        except ValueError:
            # Same fallback the scraper uses for very large theme pages.
            status, cart, _ = await transport.get(store.root + "/cart.js", max_bytes=64 * 1024)
            if status != 200:
                result["error"] = "currency not declared"
                return result
            currency = json.loads(cart or b"{}").get("currency")
            if not supported(currency):
                result["error"] = f"unsupported currency {currency!r}"
                return result
        result["currency"] = currency

        status, body, _ = await transport.get(
            store.root + "/products.json?limit=100", max_bytes=8 * 1024 * 1024)
        if status != 200:
            result["error"] = f"feed HTTP {status}"
            return result
        rows = (json.loads(body) or {}).get("products") if body else None
        if not isinstance(rows, list):
            result["error"] = "feed is not a product list"
            return result
        result["products"] = len(rows)

        # Photos must come from an allowlisted host; that is what the scraper
        # will actually download, so a store passing tests but failing here is a
        # store that would break at render time.
        urls = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            for image in row.get("images") or []:
                if isinstance(image, dict):
                    candidate = image_url(image.get("src"))
                    if candidate:
                        urls.append(candidate)
                        break
            if len(urls) >= sample_images:
                break
        for url in urls[:sample_images]:
            try:
                code, data, _ = await transport.get(url, max_bytes=16 * 1024 * 1024)
                if code == 200 and data:
                    result["images_ok"] += 1
            except Exception:
                continue

        result["ok"] = result["products"] > 0 and result["images_ok"] > 0
        if not result["ok"] and not result["error"]:
            result["error"] = "no usable products/images"
    except Exception as exc:                       # network, DNS, TLS, parse
        result["error"] = f"{type(exc).__name__}: {exc}"[:200]
    return result


def rewrite_verified_at(passing: set[str]) -> int:
    """Update `verified_at` for slugs that actually passed today."""
    path = Path(__file__).resolve().parents[1] / "clothing_pipeline" / "scraper" / "sources.py"
    text = path.read_text(encoding="utf-8")
    stamp = date.today().isoformat()
    changed = 0

    def replace(match):
        nonlocal changed
        slug, rest = match.group(1), match.group(0)
        if slug not in passing:
            return rest
        updated = re.sub(r'"\d{4}-\d{2}-\d{2}"', f'"{stamp}"', rest, count=1)
        if updated != rest:
            changed += 1
        return updated

    # Each entry starts with Store("slug", ... and carries one ISO date.
    text = re.sub(r'Store\("([^"]+)"[^)]*?"\d{4}-\d{2}-\d{2}"[^)]*?\)',
                  replace, text, flags=re.S)
    path.write_text(text, encoding="utf-8")
    return changed


async def main(update: bool, only: list[str] | None) -> int:
    stores = [s for s in STORES if not only or s.slug in only]
    if not stores:
        print("No stores matched.")
        return 2

    rows = []
    async with SafeTransport(Path(__file__).resolve().parents[1] / "data" / "probe-images") as transport:
        # Sequential-ish: the rate limiter is per host, so batching is safe but a
        # burst of stores would look like a scraper to any shared CDN.
        for store in stores:
            rows.append(await probe(transport, store))
            print(".", end="", flush=True)
    print()

    width = max(len(r["slug"]) for r in rows)
    ok_rows = [r for r in rows if r["ok"]]
    for row in rows:
        mark = "OK  " if row["ok"] else "FAIL"
        detail = (f'{row["products"]:>4} products, {row["images_ok"]} photos, {row["currency"]}'
                  if row["ok"] else (row["error"] or "failed"))
        print(f'{mark} {row["slug"]:<{width}}  {detail}')

    print(f'\n{len(ok_rows)}/{len(rows)} stores usable.')

    if update:
        changed = rewrite_verified_at({r["slug"] for r in ok_rows})
        print(f"Updated verified_at on {changed} store entr{'y' if changed == 1 else 'ies'}.")

    return 0 if ok_rows else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Verify registered storefronts")
    parser.add_argument("--update", action="store_true",
                        help="refresh verified_at for stores that passed")
    parser.add_argument("--only", nargs="*", metavar="SLUG",
                        help="probe only these store slugs")
    args = parser.parse_args()
    raise SystemExit(asyncio.run(main(args.update, args.only)))
