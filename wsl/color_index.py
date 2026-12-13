#!/usr/bin/env python3
"""Incrementally index dominant colors from cached thumbnails or source images."""

from __future__ import annotations

import argparse
import colorsys
import json
import os
import re
import sqlite3
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from itertools import groupby
from operator import itemgetter
from pathlib import Path

from PIL import Image, ImageOps

import catalog
import timing_events
import heif_decode


def classify_rgb_bucket(r: int, g: int, b: int) -> str:
    hue, saturation, value = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
    if saturation < 0.16 or value < 0.13:
        return "bw"
    hue *= 360
    if value >= 0.72 and saturation < 0.55 and (hue < 15 or hue >= 300):
        return "pink"
    for upper_bound, bucket in (
        (15, "red"), (45, "orange"), (70, "yellow"), (165, "green"),
        (200, "cyan"), (255, "blue"), (315, "purple"), (345, "pink"),
    ):
        if hue < upper_bound:
            return bucket
    return "red"


def extract_dominant_colors(image_path: Path) -> tuple[str, list[str]]:
    with Image.open(image_path) as image:
        image.draft("RGB", (32, 32))
        image = ImageOps.exif_transpose(image)
        if image.mode in {"RGBA", "LA", "PA"} or "transparency" in image.info:
            foreground = image.convert("RGBA")
            image = Image.new("RGB", foreground.size, "white")
            image.paste(foreground, mask=foreground.getchannel("A"))
        sample = image.convert("RGB").resize((32, 32), Image.Resampling.LANCZOS).quantize(colors=5)
    palette = sample.getpalette()
    ranked = sorted(sample.getcolors(), key=lambda entry: (-entry[0], entry[1]))
    colors = [palette[index * 3:index * 3 + 3] for _, index in ranked]
    return classify_rgb_bucket(*colors[0]), ["#{:02x}{:02x}{:02x}".format(*rgb) for rgb in colors]


def index_colors(
    database: str, source_identity: str, source_root: Path, preview_root: Path, workers: int,
    ingest_selection: Path | None = None,
) -> dict[str, int]:
    source_root = source_root.expanduser().resolve()
    thumbs = preview_root.expanduser().resolve() / "thumbs"
    counts = {"indexed": 0, "skipped": 0, "failed": 0}
    errors = (OSError, ValueError, subprocess.SubprocessError)

    def extract(job: tuple[str, list[tuple[Path, str]]]) -> tuple | None:
        sha, candidates = job
        thumb = thumbs / f"{sha}.jpg"
        if thumb.is_file():
            try:
                return sha, *extract_dominant_colors(thumb)
            except Image.DecompressionBombError:
                return (sha,)
            except errors:
                pass
        for root, relative_path in candidates:
            path = catalog.existing_content_path(root, relative_path)
            if path is None:
                continue
            try:
                if catalog.hash_file(path) != sha:
                    continue
                if path.suffix.lower() in catalog.HEIF_EXTENSIONS:
                    with tempfile.TemporaryDirectory(prefix="image-library-colors-") as directory:
                        decoded = Path(directory) / "frame.jpg"
                        if heif_decode.decode_heif(path, decoded, thumbnail_size=96):
                            return sha, *extract_dominant_colors(decoded)
                else:
                    return sha, *extract_dominant_colors(path)
            except Image.DecompressionBombError:
                return (sha,)
            except errors:
                continue
        return None

    connection, _ = catalog.connect_database(database)
    with closing(connection), ThreadPoolExecutor(max_workers=workers) as executor:
        source_id = catalog.get_source_id(connection, source_identity)
        indexed = {row[0] for row in connection.execute(
            "SELECT sha256 FROM asset_colors WHERE source_id = ?", (source_id,),
        )}

        def save(jobs: list) -> None:
            rows = []
            for result in executor.map(extract, jobs):
                if result is None:
                    counts["failed"] += 1
                    continue
                if len(result) == 1:
                    counts["skipped"] += 1
                    timing_events.skip_large_image(result[0], counted_by_progress=True)
                    continue
                sha, primary, palette = result
                rows.append((source_id, sha, primary, json.dumps(palette), catalog.utc_now()))
            with connection:
                inserted = connection.executemany(
                    """INSERT INTO asset_colors(source_id, sha256, primary_color, palette_json, indexed_at)
                       VALUES (?, ?, ?, ?, ?) ON CONFLICT(source_id, sha256) DO NOTHING""",
                    rows,
                ).rowcount
            counts["indexed"] += inserted
            counts["skipped"] += len(rows) - inserted
            if os.environ.get("IMAGE_LIBRARY_INGEST_STAGE"):
                timing_events.progress(sum(counts.values()), written=counts["indexed"], skipped=counts["skipped"], failed=counts["failed"])

        jobs = []
        if ingest_selection is not None:
            catalog.load_ingest_selection(connection, ingest_selection)
        paths = catalog.content_path_candidates(connection, source_id, source_root, ingest_selected=ingest_selection is not None)
        for sha, rows in groupby(paths, key=itemgetter(0)):
            candidates = [
                (root, relative_path) for _, root, relative_path in rows
                if Path(relative_path).suffix.lower() in catalog.IMAGE_EXTENSIONS
            ]
            if not candidates or not re.fullmatch(r"[0-9a-f]{64}", sha):
                continue
            if sha in indexed:
                counts["skipped"] += 1
                continue
            jobs.append((sha, candidates))
            if len(jobs) >= max(128, workers):
                save(jobs)
                jobs.clear()
        if jobs:
            save(jobs)
    if os.environ.get("IMAGE_LIBRARY_INGEST_STAGE"):
        timing_events.progress(sum(counts.values()), written=counts["indexed"], skipped=counts["skipped"], failed=counts["failed"])
    return counts


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", required=True)
    parser.add_argument("--source-identity", required=True)
    parser.add_argument("--source-root", type=Path, required=True)
    parser.add_argument("--preview-root", type=Path, required=True)
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--ingest-selection", type=Path, help=argparse.SUPPRESS)
    arguments = parser.parse_args()
    if arguments.workers < 1:
        parser.error("workers must be positive")
    try:
        counts = index_colors(**vars(arguments))
    except (OSError, ValueError, sqlite3.Error) as error:
        parser.error(str(error))
    print(json.dumps(dict(counts, status="complete")), flush=True)
    return int(counts["failed"] > 0)


if __name__ == "__main__":
    raise SystemExit(main())
