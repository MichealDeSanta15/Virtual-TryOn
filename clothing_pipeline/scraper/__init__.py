"""Bounded scraping with isolated source failures and explicit per-source status."""
import asyncio
from pathlib import Path
from clothing_pipeline.config import IMAGE_DIR
from clothing_pipeline.database.models import ScrapeLog
from clothing_pipeline.database.operations import ProductDB
from .sources import DEFAULT_SOURCES, LIVE_SOURCES, FEED_STORES


class ScraperOrchestrator:
    # A single store is allowed this much wall time. The old 100 s deadline was
    # invisible to the user and let one slow CDN hold an entire search open;
    # with images now limited per retailer instead of per CDN host, a store
    # normally finishes in about ten seconds.
    STORE_DEADLINE = 25

    def __init__(self, db=None, sources=None, image_dir=None, filters=None):
        self.db = db or ProductDB()
        self.sources = list(DEFAULT_SOURCES if sources is None else sources)
        if set(self.sources)-set(LIVE_SOURCES): raise ValueError('Unsupported retailer')
        self.filters = filters or {}
        self.image_dir = Path(image_dir or IMAGE_DIR)
        self.last_status = []
        # Optional callback(status, products) fired as each store finishes. The
        # callback receives products that already have database ids, so the UI
        # can render them while the remaining stores are still working.
        self.on_store = None

    async def scrape_all(self, query):
        from .network import SafeTransport
        from .shopify import PublicFeedScraper, now_utc
        # Browser scrapers are imported only when requested. A feed-only search
        # must not fail because Playwright is not installed.
        browser_classes = {}

        def feed_scraper(name, transport):
            if name in FEED_STORES:
                return PublicFeedScraper(name, transport, self.filters)
            if name not in browser_classes:
                if name == 'myntra':
                    from .myntra import MyntraScraper as cls
                elif name == 'ajio':
                    from .ajio import AjioScraper as cls
                elif name == 'amazon':
                    from .amazon import AmazonScraper as cls
                else:
                    raise ValueError(f'Unsupported retailer: {name}')
                browser_classes[name] = cls
            return browser_classes[name](transport)

        async with SafeTransport(self.image_dir) as transport:
            scrapers = [feed_scraper(name, transport) for name in self.sources]

            def commit(scraper, group):
                """Persist one finished store and publish it immediately."""
                group = group or []
                for product in group:
                    product.metadata = {**(product.metadata or {})}
                    product.metadata.setdefault('observed_at', now_utc())
                if group:
                    ids = self.db.bulk_insert(group)
                    for product, pid in zip(group, ids):
                        product.id = pid
                self.db.log_scrape(ScrapeLog(
                    query=query, source=scraper.status['source'],
                    status=scraper.status['status'], items_found=scraper.status['usable'],
                    error_message=scraper.status['message']))
                if self.on_store is not None:
                    try:
                        self.on_store(scraper.status, list(group))
                    except Exception:
                        # A presentation callback must never fail a scrape.
                        pass
                return group

            async def run(scraper):
                try:
                    group = await asyncio.wait_for(scraper.scrape(query),
                                                   timeout=self.STORE_DEADLINE)
                except asyncio.TimeoutError:
                    scraper.status.update(
                        status='timeout',
                        message=f'Source exceeded {self.STORE_DEADLINE} second deadline; '
                                'retaining only completed fresh photos')
                    group = getattr(scraper, 'products', [])
                except Exception as exc:
                    scraper.status.update(status='error',
                                          message=f'{type(exc).__name__}: {exc}'[:1000])
                    group = []
                finally:
                    scraper.status['completed_at'] = now_utc()
                return commit(scraper, group)

            groups = await asyncio.gather(*(run(s) for s in scrapers),
                                          return_exceptions=True)
            self.last_status = [s.status for s in scrapers]
            products = [p for group in groups if isinstance(group, list) for p in group]
        if products:
            self.db.clear_cache()
        return products
