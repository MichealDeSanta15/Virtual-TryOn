"""Bounded, public-host-only HTTP for retailer metadata, robots and product images."""
import asyncio
import hashlib
import ipaddress
import time
import threading
from urllib.parse import urlsplit, urljoin
import aiohttp
from aiohttp.resolver import DefaultResolver
from clothing_pipeline.config import USER_AGENT, MAX_IMAGE_BYTES, MAX_CATALOG_BYTES
from clothing_pipeline.validation import normalized_image
from .sources import STORES

def _host(url):
    return (urlsplit(url).hostname or '').lower()


def _domain_variants(host):
    """Both `example.com` and `www.example.com` are the same retailer.

    Several stores redirect one to the other, and a redirect is a legitimate
    response, not a bypass. Allowing only the registered form refused a store the
    moment it canonicalised its own hostname.
    """
    bare = host[4:] if host.startswith('www.') else host
    return (bare, 'www.' + bare)


# Retailer hosts come from the verified registry, so adding a store cannot leave
# the allowlist behind. The extra hosts are shared image CDNs and the legacy
# multi-brand surfaces, which are not single-root stores.
_EXTRA_DOMAINS = (
    'cdn.shopify.com', 'shopifycdn.com',
    'myntra.com', 'myntassets.com', 'myntraassets.com',
    'ajio.com', 'ajioimg.com',
    'amazon.in', 'amazon.com', 'media-amazon.com', 'ssl-images-amazon.com',
    'images-amazon.com',
)

DOMAINS = tuple(dict.fromkeys(
    [variant for s in STORES for variant in _domain_variants(_host(s.root))]
    + [d for d in _EXTRA_DOMAINS]
    + ['cdn.shopify.com']  # product feeds reference hashed CDN images
))


def allowed_url(url):
    try:
        p = urlsplit(url)
        host = (p.hostname or '').lower()
        return (p.scheme in ('http','https') and not p.username and not p.password
                and p.port in (None,80,443)
                and any(host == d or host.endswith('.'+d) for d in DOMAINS))
    except ValueError:
        return False


class PublicResolver(DefaultResolver):
    async def resolve(self, host, port=0, family=0):
        records = await super().resolve(host, port, family)
        if not records or any(not ipaddress.ip_address(r['host']).is_global for r in records):
            raise OSError('Non-public destination refused')
        return records


_RATE_LOCK = threading.Lock()
_RATE_NEXT = {}
_RATE_BLOCKED = {}


# Politeness budgets. Metadata, robots and page requests are limited per
# destination host. Product images are different: they all resolve to a shared
# retailer CDN (cdn.shopify.com), so keying them by host put every store in the
# registry into one 1 req/s queue. A sixteen-store search then serialised into
# several minutes and every store tripped its own deadline. Images are therefore
# limited per *retailer* at a slightly tighter delay, which keeps each retailer
# under ~1 req/s while letting independent stores make progress in parallel.
METADATA_MIN_DELAY = 1.0
IMAGE_MIN_DELAY = 0.3


class RateLimiter:
    def __init__(self, min_delay=1.0, key=None):
        self.min_delay = min_delay
        self.key = key if key is not None else object()

    async def wait(self):
        # A process-wide reservation survives the new event loop used for each
        # search. No asyncio lock is shared between Windows worker loops.
        with _RATE_LOCK:
            now = time.monotonic()
            reserved = max(now, _RATE_NEXT.get(self.key, 0.0) + self.min_delay)
            _RATE_NEXT[self.key] = reserved
        await asyncio.sleep(max(0.0, reserved-time.monotonic()))


class SafeTransport:
    def __init__(self, image_dir):
        self.image_dir = image_dir
        self.limits = {}
        self.session = None
        self.robots = None

    async def __aenter__(self):
        from .robots import RobotsChecker
        self.robots = RobotsChecker(self)
        return self

    async def __aexit__(self, *args):
        pass  # Each bounded HTTP call owns and closes its session.

    def limiter(self, url, key=None):
        host = urlsplit(url).hostname
        # A caller-supplied key groups requests that share a resource (product
        # images across one retailer) instead of one queue per CDN hostname.
        slot = key or host
        delay = IMAGE_MIN_DELAY if key else METADATA_MIN_DELAY
        return self.limits.setdefault(slot, RateLimiter(min_delay=delay, key=slot))

    async def get(self, url, max_bytes=MAX_IMAGE_BYTES, respect_robots=True,
                  limiter_key=None):
        current = url
        for _ in range(4):
            if not allowed_url(current): raise ValueError('Unapproved remote host or URL')
            host = urlsplit(current).hostname
            with _RATE_LOCK:
                cooldown = _RATE_BLOCKED.get(host, 0) - time.monotonic()
            if cooldown > 0:
                raise ValueError(f'Retailer rate-limit cooldown: try again after {int(cooldown)+1} seconds')
            if respect_robots and not await self.robots.can_fetch(current, limiter_key):
                raise ValueError('URL blocked or robots policy unavailable')
            await self.limiter(current, limiter_key).wait()
            from .public_http import fetch_public
            status, data, headers = await asyncio.to_thread(fetch_public, current, max_bytes)
            # Case-insensitive access regardless of the HTTP library's serialization.
            headers = {k.lower():v for k,v in headers.items()}
            if status in (301,302,303,307,308):
                target = urljoin(current, headers.get('location',''))
                if current.startswith('https:') and not target.startswith('https:'):
                    raise ValueError('HTTPS downgrade refused')
                current = target
                continue
            if status == 429:
                # Honor Retry-After without keeping the UI worker asleep for minutes.
                from email.utils import parsedate_to_datetime
                from datetime import datetime, timezone
                retry = headers.get('retry-after', '60')
                try: delay = max(1, float(retry))
                except ValueError:
                    try: delay = max(1, (parsedate_to_datetime(retry)-datetime.now(timezone.utc)).total_seconds())
                    except (ValueError, TypeError, OverflowError): delay = 60
                import math
                if not math.isfinite(delay): delay = 60
                with _RATE_LOCK:
                    _RATE_BLOCKED[host] = time.monotonic()+delay
            return status, data, current
        raise ValueError('Too many redirects')

    async def download_image(self, url, limiter_key=None):
        status, data, _ = await self.get(url, limiter_key=limiter_key)
        if status != 200: raise ValueError(f'Image HTTP {status}')
        image = await asyncio.to_thread(normalized_image, data)
        self.image_dir.mkdir(parents=True,exist_ok=True)
        from io import BytesIO
        buf = BytesIO();image.save(buf,format='PNG');normalized = buf.getvalue()
        key = hashlib.sha256(normalized).hexdigest()
        path = self.image_dir / (key+'.png')
        if not path.exists():
            total = sum(p.stat().st_size for p in self.image_dir.glob('*.png'))
            if total + len(normalized) > MAX_CATALOG_BYTES: raise ValueError('Catalog image cache full (512 MB)')
            temp = path.with_suffix('.tmp');temp.write_bytes(normalized);temp.replace(path)
        return str(path.resolve())
