"""Pre-cut thumbnail sheets for the 全景 gallery view: thousands of small tiles per request.

Each picture gets a fixed tile number (the smallest active asset id carrying its content), so a
sheet always holds the same pictures and can be cut once and kept. Two shapes are kept side by
side: square tiles (like the phone photo app) and 4:3 tiles.

Small tiles come in sheets of 1024; medium (96 / 120x90) and large (240 / 240x180) tiles are kept
per picture in a SQLite file and sent in display order; the largest zoom uses the 480px thumbnail.
"""

from contextlib import closing
import hashlib
from io import BytesIO
import json
from pathlib import Path
import sqlite3
import threading

from PIL import Image, ImageOps

# shape -> size -> (cell width, cell height, cells per row and per column)
SHEETS = {
    "square": {"s": (32, 32, 32)},
    "wide": {"s": (40, 30, 32)},
}
# Medium and large tiles are kept per picture, so any sorted list can be served in order.
TIERS = {
    "square": {"m": (96, 96), "l": (240, 240)},
    "wide": {"m": (120, 90), "l": (240, 180)},
}
BACKGROUND = (24, 24, 27)
_locks = {}
_locks_guard = threading.Lock()


def per_sheet(shape, size):
    return SHEETS[shape][size][2] ** 2


def tile_numbers(db, source_id):
    """Content hash -> tile number for every active picture of a library."""
    return dict(db.execute("""
        SELECT sha256, min(id) FROM assets WHERE source_id=? AND state='active' GROUP BY sha256
    """, (source_id,)))


def sheet_path(cache_root, source_id, space, shape, size, sheet):
    return Path(cache_root) / f"{shape}-{size}" / f"{source_id}-{space}-{sheet}.jpg"


def build_sheet(db, source_id, space, shape, size, sheet, allowed, thumbnails, cache_root, cancel=None,
                *, read_bytes=False, store=None):
    """Reuse a complete sheet while its permitted content hashes and positions match.

    `cancel` (an Event) abandons the sheet half way without writing anything; returns (None, signature).
    """
    width, height, columns = SHEETS[shape][size]
    count = columns * columns
    rows = db.execute("""
        SELECT a.id, a.sha256 FROM assets a NOT INDEXED
        WHERE a.source_id=? AND a.state='active' AND a.id >= ? AND a.id < ?
          AND NOT EXISTS (SELECT 1 FROM assets earlier
                          WHERE earlier.source_id=a.source_id AND earlier.state='active'
                            AND earlier.sha256=a.sha256 AND earlier.id<a.id)
        ORDER BY a.id
    """, (source_id, sheet * count, (sheet + 1) * count)).fetchall()
    cells = {tile - sheet * count: sha for tile, sha in rows if allowed is None or sha in allowed}

    def stamp(missing):
        return hashlib.sha256(json.dumps([(cell, sha, cell not in missing)
                                          for cell, sha in cells.items()]).encode()).hexdigest()

    signature = stamp(())
    target = sheet_path(cache_root, source_id, space, shape, size, sheet)
    marker = target.with_suffix(".sig")
    with _locks_guard:
        lock = _locks.setdefault(str(target), threading.Lock())
    with lock:
        # Keep the read under the same lock as the signature check. A concurrent
        # warmer may have a different rating snapshot for this same path.
        cached = marker.read_text() if target.is_file() and marker.is_file() else None
        if cached == signature:
            return target.read_bytes() if read_bytes else target, signature
        medium = store.cached(cells.values(), shape, "m") if store else {}
        missing = {cell for cell, sha in cells.items()
                   if sha not in medium and not (Path(thumbnails) / f"{sha}.jpg").is_file()}
        if missing:
            signature = stamp(missing)
            if cached == signature:
                return target.read_bytes() if read_bytes else target, signature
        canvas = Image.new("RGB", (width * columns, height * columns), BACKGROUND)
        for painted, (cell, sha) in enumerate(cells.items()):
            if cancel is not None and painted % 64 == 0 and cancel.is_set():
                return None, signature
            if cell in missing:
                continue
            source = BytesIO(medium[sha]) if sha in medium else Path(thumbnails) / f"{sha}.jpg"
            with Image.open(source) as picture:
                picture.draft("RGB", (width * 2, height * 2))
                tile = ImageOps.fit(picture.convert("RGB"), (width, height), Image.BILINEAR)
            canvas.paste(tile, ((cell % columns) * width, (cell // columns) * height))
        target.parent.mkdir(parents=True, exist_ok=True)
        staged = target.with_suffix(".tmp")
        canvas.save(staged, "JPEG", quality=82, optimize=True)
        marker.unlink(missing_ok=True)
        staged.replace(target)
        marker.write_text(signature)
        return target.read_bytes() if read_bytes else target, signature


def prewarm(connect, source_id, space, allowed, thumbnails, cache_root, store):
    """Cut every small sheet of a library in the background, so the densest zoom opens complete."""
    with closing(connect()) as db:
        numbers = sorted(set(tile_numbers(db, source_id).values()))
        for shape in SHEETS:
            count = per_sheet(shape, "s")
            for sheet in sorted({number // count for number in numbers}):
                build_sheet(db, source_id, space, shape, "s", sheet, allowed, thumbnails, cache_root, store=store)


def _jpeg(picture, width, height):
    output = BytesIO()
    ImageOps.fit(picture, (width, height), Image.BILINEAR).save(output, "JPEG", quality=80, optimize=True)
    return output.getvalue()


def cut_tile(thumbnails, sha, shape, size):
    """One picture's tile at a medium or large size, as JPEG bytes (None while it has no thumbnail)."""
    source = Path(thumbnails) / f"{sha}.jpg"
    if not source.is_file():
        return None
    width, height = TIERS[shape][size]
    with Image.open(source) as picture:
        picture.draft("RGB", (width * 2, height * 2))
        return _jpeg(picture.convert("RGB"), width, height)


def cut_all(thumbnails, sha):
    """Every medium and large tile of one picture from a single read of its thumbnail."""
    source = Path(thumbnails) / f"{sha}.jpg"
    if not source.is_file():
        return {}
    with Image.open(source) as picture:
        picture.draft("RGB", (480, 480))
        picture = picture.convert("RGB")
        return {(shape, size): _jpeg(picture, *dimensions)
                for shape, sizes in TIERS.items() for size, dimensions in sizes.items()}


class TileStore:
    """Medium and large tiles of every picture, kept in one SQLite file on the native disk.

    The sorted gallery asks for "the next 128 pictures" at one size; reading them in one query keeps
    the browser's memory proportional to what is on screen, whatever order the pictures were added in.
    """

    def __init__(self, path):
        self.path = Path(path)
        with closing(self._connect()) as db, db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS tiles (
                    sha256 TEXT NOT NULL, shape TEXT NOT NULL, size TEXT NOT NULL, jpeg BLOB NOT NULL,
                    PRIMARY KEY (sha256, shape, size)
                ) WITHOUT ROWID
            """)

    def _connect(self):
        db = sqlite3.connect(self.path, timeout=30)
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA synchronous=NORMAL")  # a lost tile is simply cut again
        return db

    def known(self, shape, size):
        with closing(self._connect()) as db:
            return {row[0] for row in db.execute("SELECT sha256 FROM tiles WHERE shape=? AND size=?", (shape, size))}

    def cached(self, shas, shape, size):
        with closing(self._connect()) as db:
            return dict(db.execute("""
                SELECT t.sha256, t.jpeg FROM json_each(?) wanted
                JOIN tiles t ON t.sha256=wanted.value AND t.shape=? AND t.size=?
            """, (json.dumps(list(shas)), shape, size)))

    def fetch(self, shas, shape, size, thumbnails):
        """Tiles for these pictures; the ones not cut yet are cut from their thumbnails now and kept."""
        found = self.cached(shas, shape, size)
        made = {}
        for sha in shas:
            if sha not in found and (jpeg := cut_tile(thumbnails, sha, shape, size)) is not None:
                made[sha] = jpeg
        if made:
            with closing(self._connect()) as db, db:
                db.executemany("INSERT OR REPLACE INTO tiles VALUES (?,?,?,?)",
                               [(sha, shape, size, jpeg) for sha, jpeg in made.items()])
        return {**found, **made}

    def complete(self):
        """Pictures that already have every medium and large tile."""
        wanted = sum(len(sizes) for sizes in TIERS.values())
        with closing(self._connect()) as db:
            return {row[0] for row in db.execute(
                "SELECT sha256 FROM tiles GROUP BY sha256 HAVING count(*) >= ?", (wanted,))}

    def fill(self, sha, thumbnails):
        """Cut and keep every tile of one picture (for background preparation)."""
        made = cut_all(thumbnails, sha)
        if made:
            with closing(self._connect()) as db, db:
                db.executemany("INSERT OR REPLACE INTO tiles VALUES (?,?,?,?)",
                               [(sha, shape, size, jpeg) for (shape, size), jpeg in made.items()])
        return len(made)

    def forget(self, shas):
        with closing(self._connect()) as db, db:
            db.executemany("DELETE FROM tiles WHERE sha256=?", [(sha,) for sha in shas])


def pack(tiles, shas):
    """Tiles in request order: a 4-byte big-endian length, then the JPEG (length 0 when absent)."""
    output = BytesIO()
    for sha in shas:
        jpeg = tiles.get(sha, b"")
        output.write(len(jpeg).to_bytes(4, "big"))
        output.write(jpeg)
    return output.getvalue()
