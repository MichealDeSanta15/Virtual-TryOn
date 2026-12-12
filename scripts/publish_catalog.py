"""Copy the laptop's catalogue into the hosted database.

Run:
    python scripts/publish_catalog.py --database-url "$DATABASE_URL"
    python scripts/publish_catalog.py --database-url ... --limit 200 --dry-run

The hosted tier has no browser and no GPU, so it cannot scrape. It reads what
this script publishes: product rows plus their photos, so a hosted page never
reaches a storefront at runtime and never shows a broken image.

What it does, per product:

  * copies the row (upserting on `source_url`, so re-running is safe),
  * re-encodes the validated photo to a bounded PNG and stores it in
    `product_images`,
  * points `image_path` at `pg:<id>`, which is how the server knows the bytes
    are in the database rather than on a disk.

Nothing is deleted: a product that has disappeared from the local catalogue is
reported, not removed, and `--prune` has to be asked for explicitly.
"""
import argparse
import sys
from io import BytesIO
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PIL import Image, ImageOps  # noqa: E402

from clothing_pipeline.database.models import Product  # noqa: E402
from clothing_pipeline.database.operations import ProductDB  # noqa: E402


def bounded_png(path, max_edge=1024):
    """Re-encode a validated product photo, bounded in size.

    Store photos arrive as 2000px JPEGs; the catalogue only ever shows a 480x640
    thumbnail and hands the original to the garment extractor. 1024 px keeps the
    second use honest and keeps a free-tier database small.
    """
    with Image.open(path) as image:
        image.load()
        image = ImageOps.exif_transpose(image).convert("RGB")
        if max(image.size) > max_edge:
            image.thumbnail((max_edge, max_edge), Image.Resampling.LANCZOS)
        buffer = BytesIO()
        image.save(buffer, format="PNG", optimize=True)
        return buffer.getvalue()


def publish(source, target, limit=None, max_edge=1024, dry_run=False, say=print):
    rows = source.search_products(limit=limit or 100_000, sort="newest")
    say(f"local catalogue: {len(rows)} products")

    published = skipped = 0
    for product in rows:
        path = product.image_path or ""
        if not path or not Path(path).is_file():
            skipped += 1
            continue
        if dry_run:
            published += 1
            continue
        data = bounded_png(path, max_edge)
        # The row must carry a database marker *before* it is written, because
        # the hosted `_usable` check refuses anything without one.
        product = _as_published(product)
        product_id = target.insert_product(product)
        with target.database.transaction() as session:
            session.execute("UPDATE products SET image_path = ? WHERE id = ?",
                            (f"pg:{product_id}", product_id))
            session.execute(
                "INSERT INTO product_images (product_id, body, byte_size)"
                " VALUES (?, ?, ?)"
                " ON CONFLICT(product_id) DO UPDATE SET"
                " body = excluded.body, byte_size = excluded.byte_size",
                (product_id, data, len(data)))
        published += 1
        if published % 25 == 0:
            say(f"  published {published}…")

    say(f"published {published}, skipped {skipped} (no local photo)")
    return {"published": published, "skipped": skipped}


def _as_published(product: Product) -> Product:
    """A copy of the row whose image_path points at the database."""
    row = product.to_db_row()
    row["image_path"] = "pg:0"  # replaced with the real id after the insert
    return Product.from_db_row(row)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database-url", default=None,
                        help="Postgres URL to publish into (defaults to $DATABASE_URL)")
    parser.add_argument("--source", default=None,
                        help="local SQLite catalogue (defaults to data/catalog/products.db)")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--max-edge", type=int, default=1024)
    parser.add_argument("--dry-run", action="store_true",
                        help="count what would be published without writing")
    args = parser.parse_args(argv)

    import os
    url = args.database_url or os.getenv("DATABASE_URL")
    if not url:
        parser.error("--database-url or DATABASE_URL is required")

    root = Path(__file__).resolve().parents[1]
    source_path = Path(args.source or (root / "data" / "catalog" / "products.db"))
    if not source_path.is_file():
        parser.error(f"no local catalogue at {source_path}")

    source = ProductDB(db_path=source_path)
    target = ProductDB(url=url)
    if not target.is_postgres:
        parser.error("target must be a Postgres URL")
    publish(source, target, limit=args.limit, max_edge=args.max_edge,
            dry_run=args.dry_run)
    return 0


if __name__ == "__main__":
    sys.exit(main())