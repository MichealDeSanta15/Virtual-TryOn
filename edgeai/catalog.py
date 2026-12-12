"""Adapter: catalog metadata -> validated local asset -> existing diffusion API."""
from pathlib import Path
from .imaging import load_rgb


class CatalogService:
    def __init__(self, settings, store):
        from clothing_pipeline.api import ClothingPipeline
        root = settings.data_dir/'catalog'
        self.pipeline = ClothingPipeline(root/'products.db', root/'images')
        self.store = store

    def public_product(self, item):
        keys = ('id', 'title', 'brand', 'price', 'currency', 'category', 'color',
                'occasion', 'source', 'source_url', 'updated_at', 'observed_at',
                'freshness', 'available_at_fetch', 'price_note', 'tryon_category',
                'tryon_supported', 'quality_note', 'price_inr', 'compare_at',
                'discount_pct', 'available', 'color_family', 'pattern', 'fabric',
                'sleeve', 'neckline', 'fit', 'gender', 'tryon_quality',
                'quality_label', 'image_width', 'image_height', 'source_name',
                'currency_symbol', 'price_display', 'display_currency',
                'price_approx')
        return {key: item.get(key) for key in keys}

    def search(self, progress, **request):
        report = self.pipeline.search_report(progress=progress, **request)
        report['products'] = [self.public_product(item) for item in report['products']]
        return report

    def image_path(self, product_id):
        item = self.pipeline.get_product(product_id)
        if not item:
            raise FileNotFoundError('Product or its validated photo is missing')
        return Path(item['image_path'])

    def featured(self, limit=8):
        return [self.public_product(item) for item in self.pipeline.featured(limit)]

    def select(self, product_id):
        item = self.pipeline.get_product(product_id)
        if not item:
            raise FileNotFoundError('Product or image no longer exists')
        if not item['tryon_supported']:
            raise ValueError('This product category is not mapped to a supported single '
                             'garment. Upload a suitable product photo manually instead.')
        asset = self.store.save(load_rgb(item['image_path']))
        return {'garment': asset, 'source_garment': asset, 'requires_preparation': True,
                'category': item['tryon_category'],
                'product': self.public_product(item)}

    # ── Looks & favourites ───────────────────────────────────────────────
    def save_look(self, **payload):
        return self.pipeline.save_look(**payload)

    def list_looks(self, limit=100):
        return self.pipeline.list_looks(limit)

    def delete_look(self, look_id):
        return self.pipeline.delete_look(look_id)

    def toggle_favourite(self, product_id, note=None):
        liked = self.pipeline.toggle_favourite(product_id, note)
        return {'product_id': product_id, 'favourite': liked}

    def list_favourites(self):
        return [self.public_product(item) | {'saved_at': item.get('saved_at'),
                                             'note': item.get('note')}
                for item in self.pipeline.list_favourites()]
