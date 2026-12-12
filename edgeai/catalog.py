"""Adapter: catalog metadata -> validated local asset -> existing diffusion API."""
from io import BytesIO
from pathlib import Path
from .imaging import load_rgb


class CatalogService:
    def __init__(self, settings, store, database=None):
        from clothing_pipeline.api import ClothingPipeline
        root = settings.data_dir/'catalog'
        # A hosted deployment points the catalogue at Postgres instead of the
        # SQLite file next to the images; everything above this line is the same.
        target = settings.database_url or (root/'products.db')
        self.pipeline = ClothingPipeline(target, root/'images', database=database)
        self.store = store

    @property
    def hosted(self) -> bool:
        return bool(getattr(self.pipeline, "hosted", False))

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
        if self.hosted:
            raise FileNotFoundError('This catalogue keeps its photos in the database')
        return Path(item['image_path'])

    def image_bytes(self, product_id):
        """The product photo, wherever this deployment keeps it.

        Local: the validated file next to the SQLite catalogue. Hosted: the bytea
        column that `scripts/publish_catalog.py` filled, so a page never has to
        reach a storefront to show a product.
        """
        item = self.pipeline.get_product(product_id)
        if not item:
            raise FileNotFoundError('Product or its validated photo is missing')
        if self.hosted:
            row = self.pipeline.db.database.execute(
                "SELECT body FROM product_images WHERE product_id = ?",
                (product_id,)).fetchone()
            if row is None:
                raise FileNotFoundError('This product has no stored photo')
            return bytes(row['body'])
        return Path(item['image_path']).read_bytes()

    def image(self, product_id):
        return load_rgb(BytesIO(self.image_bytes(product_id)))

    def featured(self, limit=8):
        return [self.public_product(item) for item in self.pipeline.featured(limit)]

    def select(self, product_id, store=None):
        item = self.pipeline.get_product(product_id)
        if not item:
            raise FileNotFoundError('Product or image no longer exists')
        if not item['tryon_supported']:
            raise ValueError('This product category is not mapped to a supported single '
                             'garment. Upload a suitable product photo manually instead.')
        # The prepared garment becomes an asset in the caller's own store, so a
        # selection made by one account is never visible to another.
        asset = (store or self.store).save(self.image(product_id))
        return {'garment': asset, 'source_garment': asset, 'requires_preparation': True,
                'category': item['tryon_category'],
                'product': self.public_product(item)}

    # ── Looks & favourites ───────────────────────────────────────────────
    # `owner` is 'local' for the operator and the account id for everyone else.
    def save_look(self, owner='local', **payload):
        return self.pipeline.save_look(owner=owner, **payload)

    def list_looks(self, limit=100, owner='local'):
        return self.pipeline.list_looks(limit, owner)

    def delete_look(self, look_id, owner='local'):
        return self.pipeline.delete_look(look_id, owner)

    def toggle_favourite(self, product_id, note=None, owner='local'):
        liked = self.pipeline.toggle_favourite(product_id, note, owner)
        return {'product_id': product_id, 'favourite': liked}

    def list_favourites(self, owner='local'):
        return [self.public_product(item) | {'saved_at': item.get('saved_at'),
                                             'note': item.get('note')}
                for item in self.pipeline.list_favourites(owner)]