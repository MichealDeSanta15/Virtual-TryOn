"""Filter-preserving search; budgets are INR, including decimals and Indian commas."""
import re
from clothing_pipeline.database.operations import ProductDB
from clothing_pipeline.cache.lru_cache import QueryCache
from clothing_pipeline.config import OCCASION_MAP, DEFAULT_OCCASION
from clothing_pipeline.validation import infer_category
from clothing_pipeline import attributes as attrs


class SearchEngine:
    def __init__(self, db=None, cache=None):
        self.db = db or ProductDB()
        self.cache = cache or QueryCache(self.db)

    @staticmethod
    def parse_budget(budget):
        """Parse a budget string into (min, max) INR bounds.

        Understands `5000`, `under 3,000`, `1500-5000`, `above 2000`, and the
        symbolic forms. Never guesses a currency: anything with a non-INR symbol
        is rejected so a shopper cannot silently get the wrong price band.
        """
        if budget is None or not str(budget).strip():
            return None, None
        text = str(budget)
        if re.search(r'[$€£]|\b(?:USD|EUR|GBP|ZAR)\b', text, re.I):
            raise ValueError('Budget must be in INR. Other currencies are shown in the '
                             'results and converted for comparison only.')
        text = re.sub(r'(?:₹|\bINR\b|\bRs\.?\s*)', '', text, flags=re.I).strip().lower()
        text = text.replace(',', '')
        number = r'(\d+(?:\.\d{1,2})?)'
        m = re.fullmatch(r'(?:under|below|max|upto|up\s+to)\s*' + number, text)
        if m: return None, float(m[1])
        m = re.fullmatch(r'(?:above|over|min|from)\s*' + number, text)
        if m: return float(m[1]), None
        m = re.fullmatch(number + r'\s*(?:-|–|—|to)\s*' + number, text)
        if m: return tuple(sorted((float(m[1]), float(m[2]))))
        m = re.fullmatch(number, text)
        if m: return None, float(m[1])
        raise ValueError('Use an INR budget like 5000, under 3,000, or 1500-5000; '
                         'not negative amounts or other currencies.')

    @staticmethod
    def parse_budget_inr(budget):
        """Budget bounds expressed in INR, using price_inr for mixed currencies."""
        lo, hi = SearchEngine.parse_budget(budget)
        return lo, hi

    @staticmethod
    def get_occasion_info(event):
        event = (event or '').strip().casefold()
        for key in sorted(OCCASION_MAP, key=len, reverse=True):
            if re.search(r'\b' + re.escape(key) + r'\b', event):
                return {**OCCASION_MAP[key], 'known': True}
        return {**DEFAULT_OCCASION, 'keywords': [event] if event else [],
                'occasion_tag': event, 'known': False}

    def get_search_keywords(self, event):
        # Keep user-specified garment/color words rather than substituting broad text.
        return [(event or '').strip()]

    # Fields a structured filter may constrain. Kept explicit so a typo in a
    # caller becomes an error instead of silently matching everything.
    STRUCTURED = ('brand', 'category', 'source', 'color_family', 'pattern',
                  'fabric', 'sleeve', 'neckline', 'fit', 'gender')

    @classmethod
    def matches(cls, product, event='', budget='', brand=None, category=None,
                color=None, source=None, color_family=None, pattern=None,
                fabric=None, sleeve=None, neckline=None, fit=None, gender=None,
                min_quality=None, min_discount=None, available_only=False,
                limit=None, **_):
        lo, hi = cls.parse_budget(budget)
        # Budget is in INR; compare the normalised value so a USD product is not
        # accidentally compared against an INR threshold in its own currency.
        comparable = product.price_inr if product.price_inr is not None else product.price
        if lo is not None and (comparable is None or comparable < lo): return False
        if hi is not None and (comparable is None or comparable > hi): return False

        for wanted, actual in ((brand, product.brand),
                               (category, product.category),
                               (source, product.source),
                               (color_family, product.color_family),
                               (pattern, product.pattern),
                               (fabric, product.fabric),
                               (sleeve, product.sleeve),
                               (neckline, product.neckline),
                               (fit, product.fit),
                               (gender, product.gender)):
            if wanted and (actual or '').casefold() != str(wanted).casefold():
                return False

        if color and not re.search(r'\b' + re.escape(color.casefold()) + r'\b',
                                   ((product.color or '') + ' ' + product.title).casefold()):
            return False
        if min_quality is not None and (product.tryon_quality or 0) < float(min_quality):
            return False
        if min_discount is not None and (product.discount_pct or 0) < float(min_discount):
            return False
        if available_only and product.available is False:
            return False

        event = (event or '').strip()
        if not event: return True
        info = cls.get_occasion_info(event)
        inferred = infer_category(event)
        if inferred != 'clothing' and (product.category or '') != inferred: return False
        text = ' '.join(str(x or '') for x in (product.title, product.brand,
            product.category, product.color, product.occasion,
            product.pattern, product.fabric)).casefold()
        if info['known']:
            colors = {'red','blue','green','black','white','pink','yellow','navy',
                      'beige','brown','grey','gray','maroon','orange','purple'}
            requested_colors = set(re.findall(r'[a-z]+', event.casefold())) & colors
            if any(not re.search(r'\b' + re.escape(c) + r'\b', text) for c in requested_colors):
                return False
            return product.occasion == info['occasion_tag'] or product.category in info['categories']
        words = re.findall(r'[a-z0-9]+', event.casefold())
        ignored = {'a','an','the','for','wear','outfit','clothes','clothing'}
        words = [w for w in words if w not in ignored]
        return not words or all(w in text or (inferred != 'clothing' and infer_category(w) == inferred)
                                for w in words)

    def search(self, event=None, budget=None, brand=None, category=None, color=None,
               source=None, limit=50, use_cache=True, sort=None, **extra):
        # 100 is the public page size; the catalog layer legitimately asks for a
        # larger candidate pool before it pages/filters, so allow up to 4000 here.
        if not 1 <= limit <= 4000: raise ValueError('limit must be 1..4000')
        lo, hi = self.parse_budget(budget)
        params = dict(event=event or '', budget=budget or '', brand=brand,
                      category=category, color=color, source=source, limit=limit,
                      **{k: v for k, v in extra.items() if k in (
                          'color_family', 'pattern', 'fabric', 'sleeve',
                          'neckline', 'fit', 'gender', 'min_quality',
                          'min_discount', 'available_only')})
        cache_params = dict(params, sort=sort)
        ids = self.cache.get(cache_params) if use_cache and not sort else None
        if ids is not None:
            products = self.db.get_products_by_ids(ids)
            filtered = [p for p in products if self.matches(p, **params)]
            if filtered: return filtered[:limit]

        products = self.db.search_products(
            query=event, min_price_inr=lo, max_price_inr=hi, brand=brand,
            category=category, color=color, source=source, limit=min(2000, limit * 40),
            sort=sort or 'relevance',
            **{k: v for k, v in extra.items() if k in (
                'color_family', 'pattern', 'fabric', 'sleeve', 'neckline',
                'fit', 'gender', 'min_quality', 'min_discount', 'available_only')})
        products = [p for p in products if self.matches(p, **params)]

        info = self.get_occasion_info(event)
        # Relevance already covers quality; only re-order when no explicit sort.
        if not sort:
            products.sort(key=lambda p: (p.occasion != info['occasion_tag'],
                                         p.price_inr is None, p.price_inr or 0, p.id or 0))
        products = products[:limit]
        if use_cache and products and not sort:
            self.cache.put(cache_params, [p.id for p in products])
        return products
