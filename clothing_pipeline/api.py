"""Thread-safe catalog API; no placeholder fallback and no silent filter relaxation."""
import asyncio
import os
import threading
from pathlib import Path
from clothing_pipeline.config import DB_PATH, IMAGE_DIR
from clothing_pipeline.database.operations import ProductDB
from clothing_pipeline.search.engine import SearchEngine
from clothing_pipeline.validation import verify_local_image_cached, tryon_category
from clothing_pipeline.scraper.sources import ALL_SOURCES, source_options, source_label
from clothing_pipeline import fx
from clothing_pipeline.attributes import quality_label
from datetime import datetime, timezone

# Hosted rows point at their bytes in the database instead of a local file.
POSTGRES_IMAGE_PREFIX = "pg:"


def run_async(coro):
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        pass
    else:
        coro.close()
        raise RuntimeError('Call this synchronous search from a worker thread, not an asyncio event loop')
    # Playwright needs subprocess-capable Proactor on Windows even when the server
    # chose a Selector policy for its own event loop. This loop lives in the search worker.
    loop = asyncio.ProactorEventLoop() if os.name == 'nt' else asyncio.new_event_loop()
    try:
        asyncio.set_event_loop(loop)
        return loop.run_until_complete(coro)
    finally:
        pending = asyncio.all_tasks(loop)
        for task in pending: task.cancel()
        if pending: loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
        loop.run_until_complete(loop.shutdown_asyncgens())
        loop.run_until_complete(loop.shutdown_default_executor())
        asyncio.set_event_loop(None)
        loop.close()


# Filters accepted by search_report, split by where they are applied.
STRUCTURED_FILTERS = ('color_family', 'pattern', 'fabric', 'sleeve', 'neckline',
                      'fit', 'gender')
NUMERIC_FILTERS = ('min_quality', 'min_discount')
BOOL_FILTERS = ('available_only',)


class ClothingPipeline:
    def __init__(self, db_path=None, image_dir=None, database=None):
        # `db_path` may be a Postgres URL on a hosted deployment.
        self.db = ProductDB(db_path=db_path or DB_PATH, database=database)
        self.engine = SearchEngine(self.db)
        self.image_dir = Path(image_dir or IMAGE_DIR)
        self.search_lock = threading.Lock()

    @property
    def hosted(self) -> bool:
        return bool(getattr(self.db, "is_postgres", False))

    def _usable(self, products, display_currency='INR'):
        results = []
        for p in products:
            if not p.image_path or (p.metadata or {}).get('is_placeholder') or p.source == 'fallback':
                continue
            if not p.image_path.startswith(POSTGRES_IMAGE_PREFIX):
                # A hosted row carries its bytes in the database and was validated
                # before it was published; there is no local file to re-check.
                try:
                    if not verify_local_image_cached(p.image_path, self.image_dir):
                        continue
                except (OSError, ValueError):
                    continue
            d = p.to_dict()
            d['tryon_category'] = tryon_category(p.category, p.title)
            d['tryon_supported'] = d['tryon_category'] is not None
            d['image_validated'] = True
            d['observed_at'] = (p.metadata or {}).get('observed_at')
            d['available_at_fetch'] = (p.metadata or {}).get('available_at_fetch')
            d['price_note'] = (p.metadata or {}).get('price_note')
            d['quality_label'] = d.get('quality_label') or quality_label(d.get('tryon_quality'))
            d['source_name'] = source_label(p.source)
            d['currency_symbol'] = fx.symbol(p.currency)
            # A display conversion, clearly marked approximate. Original price and
            # currency are always returned alongside so nothing is hidden.
            d['price_display'] = fx.convert(p.price, p.currency, display_currency)
            d['display_currency'] = display_currency
            d['price_approx'] = bool(p.currency and p.currency != display_currency)
            if p.tryon_quality is not None:
                d['tryon_quality'] = p.tryon_quality
                d['quality_label'] = quality_label(p.tryon_quality)
            d['quality_note'] = ('Image decodes correctly. Quality score is a photo-'
                                 'composition heuristic, not a guarantee of try-on accuracy.')
            results.append(d)
        return results

    def search_report(self, event, budget, *, brand=None, category=None, color=None,
                      source=None, sources=None, limit=24, offset=0, sort='relevance',
                      color_family=None, pattern=None, fabric=None, sleeve=None,
                      neckline=None, fit=None, gender=None, min_quality=None,
                      min_discount=None, available_only=False, display_currency='INR',
                      scrape_if_empty=True, refresh=False, progress=None, **_ignored):
        event = str(event or '').strip()
        if len(event) > 160:
            raise ValueError('Enter an occasion or garment query (0..160 characters)')
        if not 1 <= limit <= 100: raise ValueError('limit must be 1..100')
        if offset < 0: raise ValueError('offset must be >= 0')
        if (display_currency or 'INR').upper() not in fx.RATES_TO_INR:
            raise ValueError('Unknown display currency')
        self.engine.parse_budget(budget)

        chosen = [s for s in ([source] if source else (sources or [])) if s]
        for slug in chosen:
            if slug not in ALL_SOURCES: raise ValueError(f'Unknown source: {slug}')

        notify = progress or (lambda stage: None)
        filters = dict(event=event, budget=budget, brand=brand, category=category,
                       color=color, source=chosen[0] if len(chosen) == 1 else None,
                       color_family=color_family, pattern=pattern, fabric=fabric,
                       sleeve=sleeve, neckline=neckline, fit=fit, gender=gender,
                       min_quality=min_quality, min_discount=min_discount,
                       available_only=available_only, limit=limit)
        started_at = datetime.now(timezone.utc).isoformat(timespec='seconds')

        with self.search_lock:
            statuses = []
            used_live = bool(scrape_if_empty and chosen != ['local'])
            results = []
            if used_live:
                notify('searching_live_stores')
                try:
                    from clothing_pipeline.scraper import ScraperOrchestrator
                    orchestrator = ScraperOrchestrator(
                        self.db, chosen or None, self.image_dir, filters=filters)
                    query = ' '.join(x for x in (brand, event, category, color) if x)
                    partial_rows = []
                    partial_status = []

                    def publish(status, store_products):
                        # Each store is committed before this runs, so the rows
                        # already carry ids the UI can use to fetch thumbnails
                        # while the remaining stores are still being read.
                        partial_status.append(status)
                        matching = [p for p in store_products
                                    if self.engine.matches(p, **filters)]
                        partial_rows.extend(self._usable(matching, display_currency))
                        ordered = self._sort(list(partial_rows), sort)
                        shown = ordered[offset:offset + limit]
                        for product in shown:
                            product['freshness'] = 'fetched_this_search'
                        notify({'stage': 'live_partial', 'partial': {
                            'products': shown, 'total': len(ordered),
                            'sources': list(partial_status),
                            'stores_total': len(orchestrator.sources),
                            'used_live': True,
                            'mode': 'live', 'query': event,
                            'message': f'{len(ordered)} matching products so far.'}})

                    orchestrator.on_store = publish
                    fresh = run_async(orchestrator.scrape_all(query))
                    statuses = orchestrator.last_status
                    matching = [p for p in fresh if self.engine.matches(p, **filters)]
                    matching.sort(key=lambda p: (p.price_inr is None, p.price_inr or 0, p.id or 0))
                    # Do not search the entire database here: old matching rows are NOT live.
                    results = self._usable(matching, display_currency)
                except Exception as exc:
                    statuses = [{'source': source or 'all', 'status': 'error',
                                 'message': f'{type(exc).__name__}: {exc}'[:1000]}]
            else:
                notify('searching_saved_catalog')
                live_ids: list[int] = []
                products = self.engine.search(
                    event=event, budget=budget, brand=brand, category=category,
                    color=color, source=filters['source'], limit=min(4000, (offset + limit) * 8),
                    sort=sort, use_cache=False,
                    **{k: filters[k] for k in STRUCTURED_FILTERS + NUMERIC_FILTERS + BOOL_FILTERS})
                if len(chosen) > 1:
                    products = [p for p in products if p.source in chosen]
                results = self._usable(products, display_currency)

            # Sorting happens after the catalogue build so live results respect it too.
            results = self._sort(results, sort)
            total = len(results)
            page = results[offset:offset + limit]

            for product in page:
                product['freshness'] = 'fetched_this_search' if used_live else 'saved_observation'

            notify('catalog_ready')
            if page:
                message = (f'{total} matching products fetched during this search with validated photos.'
                           if used_live else
                           f'{total} matching saved products. No live availability check.')
            else:
                message = ('No matching live products with usable photos. No saved results substituted. '
                           'Check source status, relax a filter, or try a simpler query.'
                           if used_live else
                           'No matching saved products with usable photos. Enable live search or upload a garment.')
            return {
                'products': page, 'sources': statuses, 'used_live': used_live,
                'mode': 'live' if used_live else 'local_cache',
                'started_at': started_at,
                'completed_at': datetime.now(timezone.utc).isoformat(timespec='seconds'),
                'message': message, 'currency': display_currency, 'query': event,
                'budget': str(budget or ''), 'total': total, 'offset': offset,
                'limit': limit, 'sort': sort,
                'facets': self._facets(filters, chosen),
                'fx': fx.table(),
                'sources_available': source_options(),
                'notice': ('Live means fetched during this search, not guaranteed stock or an '
                           'uncached retailer backend. Feed discovery is bounded. Prices in other '
                           'currencies are converted at static reference rates — verify the final '
                           'price, size and availability at the retailer.'),
            }

    @staticmethod
    def _sort(results, sort):
        key = (sort or 'relevance').casefold()
        if key == 'price_asc':
            return sorted(results, key=lambda p: (p.get('price_inr') is None, p.get('price_inr') or 0))
        if key == 'price_desc':
            return sorted(results, key=lambda p: (p.get('price_inr') is None, -(p.get('price_inr') or 0)))
        if key == 'discount':
            return sorted(results, key=lambda p: (p.get('discount_pct') is None, -(p.get('discount_pct') or 0)))
        if key == 'quality':
            return sorted(results, key=lambda p: -(p.get('tryon_quality') or 0))
        if key == 'brand':
            return sorted(results, key=lambda p: ((p.get('brand') or '').casefold()))
        if key == 'newest':
            return sorted(results, key=lambda p: p.get('observed_at') or '', reverse=True)
        # relevance: prefer usable try-on photos, then cheaper
        return sorted(results, key=lambda p: (-(p.get('tryon_quality') or 0),
                                              p.get('price_inr') is None,
                                              p.get('price_inr') or 0))

    def _facets(self, filters, chosen):
        """Facet counts over saved data. Live facets reflect only what we stored."""
        try:
            # .get, not []: a caller that omits a filter must still get facets back
            # instead of the whole block silently collapsing to empty.
            safe = {k: filters.get(k) for k in ('brand', 'category', 'color_family',
                                                'pattern', 'fabric', 'gender',
                                                'sleeve', 'neckline')}
            safe['sources'] = chosen or None
            data = self.db.facets(**safe)
            for column in ('source', 'category', 'color_family', 'pattern',
                           'fabric', 'sleeve', 'neckline', 'gender', 'brand'):
                for item in data.get(column, []):
                    if column == 'source':
                        item['label'] = source_label(item['value'])
            return data
        except Exception:
            return {'total': 0, 'price_range': {'min': None, 'max': None}}

    def get_product(self, product_id):
        products = self._usable(self.db.get_products_by_ids([int(product_id)]))
        return products[0] if products else None

    def featured(self, limit=8, display_currency='INR'):
        """Best-looking saved products, for the scroll showcase.

        Saved observations only: opening the page must never trigger a scrape.
        Ordered by try-on suitability, which is the same score the cards show.
        """
        limit = max(1, min(24, int(limit)))
        products = self.engine.search(event='', budget='', limit=limit * 3,
                                      sort='quality')
        usable = [item for item in self._usable(products, display_currency)
                  if item['tryon_supported']]
        return usable[:limit]

    def facets(self, **filters):
        chosen = filters.pop('sources', None) or []
        return self._facets(filters, chosen)

    # ── Looks & favourites pass-through ──────────────────────────────────
    # Every one of these is scoped to an owner: 'local' is the machine owner,
    # an account id is that account. Nothing here is global any more.
    def save_look(self, **kwargs):
        return self.db.save_look(**kwargs)

    def list_looks(self, limit=100, owner="local"):
        return self.db.list_looks(limit, owner)

    def delete_look(self, look_id, owner="local"):
        return self.db.delete_look(look_id, owner)

    def toggle_favourite(self, product_id, note=None, owner="local"):
        return self.db.toggle_favourite(product_id, note, owner)

    def list_favourites(self, owner="local"):
        items = self.db.list_favourites(owner)
        return self._usable_like(items)


    def _usable_like(self, rows):
        """Favourite rows carry product columns; enrich them without re-validating
        the on-disk image a second time."""
        out = []
        for row in rows:
            item = dict(row)
            item['quality_label'] = item.get('quality_label') or quality_label(item.get('tryon_quality'))
            item['source_name'] = source_label(item.get('source') or '')
            item['tryon_category'] = tryon_category(item.get('category'), item.get('title') or '')
            item['tryon_supported'] = item['tryon_category'] is not None
            out.append(item)
        return out


_instances = {}
_instance_lock = threading.Lock()


def get_pipeline():
    key = str(DB_PATH.resolve())
    with _instance_lock:
        if key not in _instances:
            _instances[key] = ClothingPipeline()
        return _instances[key]


def search_clothes(event, budget, **kwargs):
    """Original API retained. Returns real numeric-price products, never demo cards."""
    return get_pipeline().search_report(event, budget, **kwargs)['products']


def get_product(product_id):
    return get_pipeline().get_product(product_id)


def clear_cache():
    get_pipeline().db.clear_cache()


def get_stats():
    db = get_pipeline().db
    return {'total_products': db.count_products(),
            'cache_entries': db.cache_entry_count(),
            'sources': {s: db.count_products(source=s) for s in ALL_SOURCES}}
