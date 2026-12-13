#!/usr/bin/env python3
"""Index full OCR text for selected image categories in the local catalog."""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

import catalog
from library_scope import worker_connection
from worker_handoff import ResultBatches
import text_scanner

ENGINE = "PP-OCRv6-medium"
INSTALL_ROOT = Path.home() / ".local/share/image-library"


def index_text(
    database: str, source_identity: str, source_root: Path, categories: list[str], limit: int, worker_run: Path,
) -> int:
    source_root = source_root.expanduser().resolve(strict=True)
    if not source_root.is_dir():
        raise ValueError("source root must be a directory")
    with closing(worker_connection(database, readonly=True)) as connection, ResultBatches(
        connection, worker_run, ("asset_ocr_text",)
    ) as results:
        source_id = catalog.get_source_id(connection, source_identity)
        placeholders = ", ".join("?" for _ in categories)
        rows = connection.execute(
            f"""WITH organization AS ({catalog.ORGANIZATION_PROJECTION_SQL})
                SELECT q.sha256 FROM organization q
                WHERE q.category IN ({placeholders})
                  AND EXISTS (SELECT 1 FROM assets a WHERE a.source_id = q.source_id
                              AND a.sha256 = q.sha256 AND a.media_kind = 'image'
                              AND {catalog.scope_condition("all")})
                  AND NOT EXISTS (SELECT 1 FROM asset_ocr_text o
                                  WHERE o.source_id = q.source_id AND o.sha256 = q.sha256)
                ORDER BY q.sha256 LIMIT ?""",
            (source_id, source_id, *categories, limit or -1),
        ).fetchall()
        counts = {"total": len(rows), "indexed": 0, "failed": 0}
        if rows:
            model_root = INSTALL_ROOT / "models/pp-ocrv6-medium"
            engine = text_scanner.OcrEngine(
                model_root / "det" / text_scanner.DETECTION_MODEL_REVISION,
                model_root / "rec" / text_scanner.RECOGNITION_MODEL_REVISION,
            )
            for start in range(0, len(rows), 25):
                for (sha,) in rows[start:start + 25]:
                    try:
                        path = None
                        for _, root, relative_path in catalog.content_path_candidates(
                            connection, source_id, source_root, sha,
                        ):
                            try:
                                path = text_scanner.resolve_source_file(root.resolve(), relative_path, sha)
                            except (OSError, ValueError):
                                continue
                            break
                        if path is None:
                            raise FileNotFoundError(sha)
                        lines, _ = engine.extract_lines_adaptive(text_scanner.load_image_bgr(path))
                        full_text = "\n".join(line["text"].strip() for line in lines if line["text"].strip())
                    except Exception as error:
                        counts["failed"] += 1
                        print(f"OCR failed for {sha[:12]} ({type(error).__name__})", file=sys.stderr)
                    else:
                        with results.writing():
                            results.db.execute(
                                """INSERT INTO asset_ocr_text(source_id, sha256, full_text, text_len, engine, indexed_at)
                                   VALUES (?, ?, ?, ?, ?, ?)""",
                                (source_id, sha, full_text, len(full_text), ENGINE, catalog.utc_now()),
                            )
                        counts["indexed"] += 1
                print(json.dumps(dict(counts, status="progress")), flush=True)
        print(json.dumps(dict(counts, status="complete")), flush=True)
        return int(counts["failed"] > 0)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", required=True)
    parser.add_argument("--worker-run", required=True, type=Path)
    parser.add_argument("--source-identity", required=True)
    parser.add_argument("--source-root", type=Path, required=True)
    parser.add_argument("--categories", default="screenshot,document,meme")
    parser.add_argument("--limit", type=int, default=0)
    arguments = parser.parse_args()
    arguments.categories = list(dict.fromkeys(part.strip() for part in arguments.categories.split(",")))
    if any(category not in catalog.MAIN_CATEGORIES for category in arguments.categories):
        parser.error("categories must be a comma-separated list of catalog categories")
    if not 0 <= arguments.limit <= sys.maxsize:
        parser.error("limit must be a nonnegative SQLite integer")
    python = INSTALL_ROOT / "venvs/text-scan/bin/python"
    if sys.prefix == sys.base_prefix and os.access(python, os.X_OK):
        os.execv(python, [str(python), str(Path(__file__).resolve()), *sys.argv[1:]])
    try:
        return index_text(**vars(arguments))
    except (OSError, ValueError, RuntimeError, sqlite3.Error) as error:
        parser.error(str(error))


if __name__ == "__main__":
    raise SystemExit(main())
