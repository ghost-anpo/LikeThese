#!/usr/bin/env python3
"""Populate the review server's SHA-addressed thumbnail cache."""

from __future__ import annotations

import argparse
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
from rendered_pixels import visible_pixels

from PIL import Image

import catalog
import timing_events
from library_scope import worker_connection
import heif_decode


def render_thumbnail(source: Path, target: Path, max_side: int, quality: int) -> bool:
    with tempfile.NamedTemporaryFile(prefix=".thumb-", suffix=".jpg", dir=target.parent, delete=False) as stream:
        temporary = Path(stream.name)
    try:
        image_path = source
        if source.suffix.lower() in catalog.HEIF_EXTENSIONS:
            if not heif_decode.decode_heif(source, temporary, thumbnail_size=max_side):
                raise OSError("HEIF decode failed")
            image_path = temporary
        with Image.open(image_path) as image:
            image.draft("RGB", (max_side, max_side))
            thumbnail = visible_pixels(image)
            thumbnail.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
        thumbnail.save(temporary, format="JPEG", quality=quality, optimize=max_side <= 480)
        if target.exists():
            return False
        os.replace(temporary, target)
        return True
    finally:
        temporary.unlink(missing_ok=True)


def prewarm(
    database: Path, source_identity: str, source_root: Path, preview_root: Path,
    max_side: int = 480, quality: int = 78, workers: int = 8, ingest_selection: Path | None = None,
) -> dict[str, int]:
    if max_side < 1 or not 1 <= quality <= 100 or workers < 1:
        raise ValueError("max-side and workers must be positive, and quality must be 1–100")
    thumbs = preview_root / "thumbs"
    thumbs.mkdir(parents=True, exist_ok=True)
    counts = {"generated": 0, "skipped": 0, "failed": 0}
    source_root = source_root.resolve()

    def generate(job: tuple[Path, list[tuple[Path, str]]]) -> str:
        target, candidates = job
        for root, relative_path in candidates:
            if target.exists():
                return "skipped"
            source = catalog.existing_content_path(root, relative_path)
            if source is None:
                continue
            try:
                if catalog.hash_file(source) != target.stem:
                    continue
                return "generated" if render_thumbnail(source, target, max_side, quality) else "skipped"
            except Image.DecompressionBombError:
                timing_events.skip_large_image(target.stem, counted_by_progress=True)
                return "skipped"
            except (OSError, ValueError, subprocess.SubprocessError):
                continue
        return "failed"

    with closing(worker_connection(database, readonly=True)) as connection:
        connection.row_factory = sqlite3.Row
        source_id = catalog.get_source_id(connection, source_identity)
        if ingest_selection is not None:
            catalog.load_ingest_selection(connection, ingest_selection)
        paths = catalog.content_path_candidates(connection, source_id, source_root, ingest_selected=ingest_selection is not None)
        with ThreadPoolExecutor(max_workers=workers) as executor:
            jobs = []
            for sha256, rows in groupby(paths, key=itemgetter(0)):
                candidates = [
                    (root, relative_path) for _, root, relative_path in rows
                    if Path(relative_path).suffix.lower() in catalog.IMAGE_EXTENSIONS
                ]
                if not candidates or not re.fullmatch(r"[0-9a-f]{64}", sha256):
                    continue
                target = thumbs / f"{sha256}.jpg"
                if target.exists():
                    counts["skipped"] += 1
                    continue
                jobs.append((target, candidates))
                if len(jobs) >= max(128, workers):
                    for result in executor.map(generate, jobs):
                        counts[result] += 1
                    if os.environ.get("IMAGE_LIBRARY_INGEST_STAGE"):
                        timing_events.progress(sum(counts.values()), written=counts["generated"], skipped=counts["skipped"], failed=counts["failed"])
                    print(json.dumps(counts), flush=True)
                    jobs.clear()
            for result in executor.map(generate, jobs):
                counts[result] += 1
    if os.environ.get("IMAGE_LIBRARY_INGEST_STAGE"):
        timing_events.progress(sum(counts.values()), written=counts["generated"], skipped=counts["skipped"], failed=counts["failed"])
    print(json.dumps(counts), flush=True)
    return counts


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--source-identity", required=True)
    parser.add_argument("--source-root", type=Path, required=True)
    parser.add_argument("--preview-root", type=Path, required=True)
    parser.add_argument("--max-side", type=int, default=480)
    parser.add_argument("--quality", type=int, default=78)
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--ingest-selection", type=Path, help=argparse.SUPPRESS)
    try:
        counts = prewarm(**vars(parser.parse_args()))
    except (ValueError, OSError, sqlite3.Error) as error:
        parser.error(str(error))
    return int(counts["failed"] > 0)


if __name__ == "__main__":
    raise SystemExit(main())
