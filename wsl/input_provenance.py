"""Resolve image bytes and preserve the provenance of actual model inputs."""

from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
import json
from pathlib import Path
import tempfile

from PIL import Image, ImageOps

import catalog
import heif_decode


@dataclass(frozen=True)
class AnalysisOutput:
    """Report measured dimensions after tool-specific image preprocessing."""
    result: dict
    processed_size: tuple[int, int]


@contextmanager
def open_image(path, tier, max_side=None):
    """Yield an EXIF-oriented image and metadata for the selected source artifact."""
    with tempfile.TemporaryDirectory(prefix="image-library-input-") if (
        tier == "original" and path.suffix.lower() in catalog.HEIF_EXTENSIONS
    ) else nullcontext() as directory:
        decoded = path
        if directory:
            decoded = Path(directory) / "decoded.jpg"
            if not heif_decode.decode_heif(path, decoded):
                raise ValueError("HEIF decode failed")
        with Image.open(decoded) as opened:
            image = ImageOps.exif_transpose(opened)
            provenance = {
                "v": 1, "input_kind": "image", "source_tier": tier,
                "source_width": image.width, "source_height": image.height,
                "format": path.suffix[1:].upper() if directory else opened.format,
                "jpeg_quality": None, "max_side": max_side,
                "is_lossy_reencoded": bool(directory) or (tier != "original" and opened.format == "JPEG"),
            }
            if max_side:
                image.thumbnail((max_side, max_side), Image.Resampling.LANCZOS, reducing_gap=2)
            try:
                yield image, provenance
            finally:
                image.close()


def result_with_provenance(result, provenance, processed_width, processed_height):
    return dict(result, input_provenance=dict(
        provenance, processed_width=processed_width, processed_height=processed_height,
    ))


def read_provenance(value):
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return None
    provenance = value.get("input_provenance") if isinstance(value, dict) else None
    return provenance if isinstance(provenance, dict) else None


def needs_upgrade(value, source_tier=None, processed_width=None):
    if source_tier is None and processed_width is None:
        return False
    provenance = read_provenance(value) or {}
    tiers = {"thumbnail": 0, "hq_cache": 1, "original": 2}
    return (
        source_tier is not None
        and tiers.get(provenance.get("source_tier"), -1) < tiers[source_tier]
    ) or (
        processed_width is not None
        and (provenance.get("processed_width") or 0) < processed_width
    )


SCHEMA = """
CREATE TABLE IF NOT EXISTS ai_input_provenance (
    source_id INTEGER NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
    sha256 TEXT NOT NULL,
    tool_id TEXT NOT NULL,
    result_json TEXT NOT NULL CHECK (json_valid(result_json)),
    PRIMARY KEY (source_id, sha256, tool_id)
) WITHOUT ROWID
"""


def save_provenance(db, source_id, sha, tool_id, result):
    provenance = read_provenance(result)
    if provenance is None:
        raise ValueError("image analysis did not report input_provenance")
    db.execute("""
        INSERT INTO ai_input_provenance VALUES (?, ?, ?, ?)
        ON CONFLICT(source_id, sha256, tool_id) DO UPDATE SET result_json=excluded.result_json
    """, (source_id, sha, tool_id, json.dumps({"input_provenance": provenance})))


def get_provenance(db, source_id, sha, tool_id):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='ai_input_provenance'").fetchone():
        return None
    row = db.execute("""
        SELECT result_json FROM ai_input_provenance WHERE source_id=? AND sha256=? AND tool_id=?
    """, (source_id, sha, tool_id)).fetchone()
    return read_provenance(row[0]) if row else None
