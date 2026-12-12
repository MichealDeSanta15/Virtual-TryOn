"""No arbitrary client-supplied file paths. Explicit, bounded local persistence.

Two backends, one surface:

* `Storage` writes PNGs into a directory. This is what a laptop uses, and what
  the camera, the uploaded photo and every render have always used.
* `PostgresStorage` writes them into a table. A serverless function has no
  writable disk and no shared filesystem between invocations, so the bytes have
  to live somewhere with the rest of the state.

Both validate uploads identically: the decoder is shared, so a file that is
refused on disk is refused in the database too.
"""
from pathlib import Path
from io import BytesIO
import threading
import uuid
from PIL import Image, ImageOps, UnidentifiedImageError
from .imaging import to_rgb_white

# Per-owner ceilings. Small enough that one account cannot fill a free tier.
MAX_FILES = 180
MAX_BYTES = 768 * 1024**2


def decode_upload(data, max_bytes, mask=False):
    """Validate and decode an uploaded image, or raise ValueError.

    Deliberately shared by both backends: the rules should not depend on where
    the bytes end up.
    """
    if len(data) > max_bytes:
        raise ValueError("Upload is too large")
    try:
        with Image.open(BytesIO(data)) as im:
            if im.width * im.height > 20_000_000 or min(im.size) < 16:
                raise ValueError("Image must be 16px or larger and at most 20 megapixels")
            im.load()
            oriented = ImageOps.exif_transpose(im)
            image = oriented.convert("L") if mask else to_rgb_white(oriented)
            if max(image.size) > 2048:
                # Do not silently resize masks and break image correspondence.
                raise ValueError("Resize image to at most 2048 pixels on its longest side")
    except (UnidentifiedImageError, OSError) as exc:
        raise ValueError("Upload must be a valid PNG, JPEG or WebP image") from exc
    return image


def encode_png(image):
    buffer = BytesIO()
    image.save(buffer, format="PNG", optimize=False)
    return buffer.getvalue()


ASSETS_DDL = """
CREATE TABLE IF NOT EXISTS assets (
    owner      TEXT NOT NULL,
    key        TEXT NOT NULL,
    body       BYTEA NOT NULL,
    byte_size  INTEGER NOT NULL,
    created_at TEXT DEFAULT (now()::text),
    PRIMARY KEY (owner, key)
);
CREATE INDEX IF NOT EXISTS idx_assets_owner ON assets(owner);
"""


def validate_key(key):
    """An asset key is 32 lowercase hex characters. Anything else is a bad request.

    Separated from the storage backends so the distinction survives: a malformed
    key is a 400, a well-formed key that does not exist is a 404.
    """
    if not isinstance(key, str) or len(key) != 32 or any(c not in '0123456789abcdef' for c in key):
        raise ValueError("Invalid asset ID")
    return key


class Storage:
    def __init__(self, root, max_mb=15):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.max_bytes = max_mb * 1024**2
        self.lock = threading.Lock()

    def path(self, key):
        validate_key(key)
        path = self.root / f"{key}.png"
        if not path.is_file():
            raise FileNotFoundError("Asset no longer exists")
        return path

    def exists(self, key):
        try:
            self.path(key)
        except FileNotFoundError:
            return False
        return True

    def read(self, key):
        return self.path(key).read_bytes()

    def image(self, key):
        # Same normalisation the catalogue and the engine used to get from
        # `load_rgb(path)`: EXIF orientation applied, transparency flattened onto
        # white. Keeping it here means switching the backend cannot change a pixel.
        with Image.open(self.path(key)) as opened:
            return to_rgb_white(ImageOps.exif_transpose(opened))

    def save(self, image):
        with self.lock:
            files = list(self.root.glob("*.png"))
            if len(files) >= MAX_FILES or sum(p.stat().st_size for p in files) > MAX_BYTES:
                raise ValueError("Local storage full. Use Clear session files before continuing.")
            key = uuid.uuid4().hex
            image.save(self.root / f"{key}.png")
            return key

    def upload(self, data, mask=False):
        return self.save(decode_upload(data, self.max_bytes, mask))

    def clear(self):
        with self.lock:
            for path in self.root.glob("*.png"):
                path.unlink(missing_ok=True)


class PostgresStorage:
    """Assets in the database, scoped to one owner.

    The asset key is still 32 random hex characters, so two owners can never
    collide; the owner column is what makes a key from another account simply
    not exist.
    """

    def __init__(self, database, owner, max_mb=15):
        self.db = database
        self.owner = owner
        self.max_bytes = max_mb * 1024**2
        self.lock = threading.Lock()

    def _row(self, key):
        validate_key(key)
        row = self.db.execute(
            "SELECT body FROM assets WHERE owner = ? AND key = ?", (self.owner, key)
        ).fetchone()
        if row is None:
            raise FileNotFoundError("Asset no longer exists")
        return row

    def exists(self, key):
        try:
            self._row(key)
        except FileNotFoundError:
            return False
        return True

    def read(self, key):
        return bytes(self._row(key)["body"])

    def image(self, key):
        with Image.open(BytesIO(self.read(key))) as opened:
            return to_rgb_white(ImageOps.exif_transpose(opened))

    def save(self, image):
        body = encode_png(image)
        key = uuid.uuid4().hex
        with self.lock:
            stats = self.db.execute(
                "SELECT COUNT(*) AS n, COALESCE(SUM(byte_size), 0) AS total "
                "FROM assets WHERE owner = ?", (self.owner,)).fetchone()
            if stats["n"] >= MAX_FILES or stats["total"] + len(body) > MAX_BYTES:
                raise ValueError("Storage full. Use Clear session files before continuing.")
            with self.db.transaction() as session:
                session.execute(
                    "INSERT INTO assets (owner, key, body, byte_size) VALUES (?, ?, ?, ?)",
                    (self.owner, key, body, len(body)))
        return key

    def upload(self, data, mask=False):
        return self.save(decode_upload(data, self.max_bytes, mask))

    def clear(self):
        with self.lock, self.db.transaction() as session:
            session.execute("DELETE FROM assets WHERE owner = ?", (self.owner,))


def ensure_assets(database):
    """Create the asset table on a Postgres deployment (idempotent)."""
    if not database.is_postgres:
        return
    with database.transaction() as session:
        session.executescript(ASSETS_DDL)