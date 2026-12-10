#!/usr/bin/env python3
"""Run the incremental review indexes and zero-shot triage in order."""

from __future__ import annotations

import argparse
from contextlib import closing
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from library_scope import worker_connection

import catalog
import metadata_scanner
import perceptual_hash
import semantic_index
import timing_events


def indexed_colors(connection, source_id, shas):
    return {row[0] for row in connection.execute("""
        SELECT wanted.value FROM json_each(?) wanted
        WHERE EXISTS (SELECT 1 FROM main.asset_colors c
                      WHERE c.source_id = ? AND c.sha256 = wanted.value)
    """, (json.dumps(sorted(shas)), source_id))}


def pending_shas(connection: sqlite3.Connection, source_id: int, source_root: Path, preview_root: Path) -> set[str]:
    arguments = argparse.Namespace(
        sha256="", input_path="", album="", extension=[], scope="all", classification="all",
        force=False, random=False, limit=0,
    )
    pending = {row["sha256"] for row in metadata_scanner.select_candidates(connection, source_id, arguments)}
    pending.update(row["sha256"] for row in perceptual_hash.select_candidates(connection, source_id, arguments))
    pending.update(row["sha256"] for row in semantic_index.select_unindexed_assets(
        connection, source_id, semantic_index.DEFAULT_MODEL_ID, 0,
    ))
    pending.update(row[0] for row in connection.execute(
        """SELECT DISTINCT a.sha256 FROM assets a JOIN asset_embeddings e
           ON e.source_id = a.source_id AND e.sha256 = a.sha256 AND e.model_id = ?
           WHERE a.source_id = ? AND a.state = 'active' AND a.classification_status = 'pending'""",
        (semantic_index.DEFAULT_MODEL_ID, source_id),
    ))
    thumbs = {path.stem for path in (preview_root / "thumbs").glob("*.jpg")}
    image_shas = {
        sha for sha, _, path in catalog.content_path_candidates(connection, source_id, source_root)
        if Path(path).suffix.lower() in catalog.IMAGE_EXTENSIONS
    }
    with_thumbs = image_shas & thumbs
    pending.update(image_shas - indexed_colors(connection, source_id, with_thumbs))
    return pending


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", required=True)
    parser.add_argument("--source-identity", required=True)
    parser.add_argument("--source-root", type=Path, required=True)
    parser.add_argument("--preview-root", type=Path, required=True)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--sub-scope", default="")
    arguments = parser.parse_args()
    if arguments.limit < 0:
        parser.error("limit must be nonnegative")
    source_root = arguments.source_root.expanduser().resolve()
    if not source_root.is_dir():
        parser.error("source root must be a directory")
    preview_root = arguments.preview_root.expanduser().resolve()
    database = Path(arguments.database).expanduser().resolve()
    database_args = ["--database", str(database)]
    identity_args = ["--source-identity", arguments.source_identity]
    catalog_args = database_args + identity_args
    source_args = ["--source-root", str(source_root)]
    preview_args = ["--preview-root", str(preview_root)]
    analyze_args = (
        database_args + ["analyze"] + identity_args + source_args
        + ["--classification", "all", "--scope", "all", "--limit", "0"]
    )
    semantic_python = Path.home() / ".local/share/image-library/venvs/joycaption/bin/python3"
    if not os.access(semantic_python, os.X_OK):
        semantic_python = Path(sys.executable)
    steps = (
        ("thumb_prewarm", sys.executable, "thumb_prewarm.py", catalog_args + source_args + preview_args),
        ("color_index", sys.executable, "color_index.py", catalog_args + source_args + preview_args),
        ("metadata_scanner", sys.executable, "metadata_scanner.py", analyze_args + ["--workers", "8"]),
        ("perceptual_hash", sys.executable, "perceptual_hash.py", analyze_args + preview_args + ["--workers", "8"]),
        ("semantic_index", str(semantic_python), "semantic_index.py",
         ["index"] + catalog_args + source_args + preview_args),
        ("zero-shot-triage", str(semantic_python), "semantic_index.py",
         ["zero-shot-triage"] + catalog_args),
    )

    failed = []
    try:
        with tempfile.TemporaryDirectory(prefix="image-library-ingest-") as directory:
            started = time.monotonic()
            timing_events.emit(type="pipeline", step="scan", index=1, total=7, state="start")
            scan = subprocess.run([
                sys.executable, "-u", str(Path(catalog.__file__)), *database_args, "scan",
                "--source", str(source_root), *identity_args, "--sub-scope", arguments.sub_scope,
            ], env={**{key: value for key, value in os.environ.items() if key != "IMAGE_LIBRARY_REVIEW_SUB_SCOPE"},
                    "IMAGE_LIBRARY_INGEST_SCAN": "1"})
            timing_events.emit(type="pipeline", step="scan", index=1, total=7,
                               state="failed" if scan.returncode else "done", exitCode=scan.returncode,
                               seconds=round(time.monotonic() - started, 3))
            if scan.returncode:
                return scan.returncode
            if arguments.sub_scope:
                with closing(worker_connection(database, readonly=True)) as connection:
                    source_id = catalog.get_source_id(connection, arguments.source_identity)
                os.environ.update(
                    IMAGE_LIBRARY_REVIEW_SUB_SCOPE=arguments.sub_scope,
                    IMAGE_LIBRARY_REVIEW_SOURCE_ID=str(source_id),
                    IMAGE_LIBRARY_REVIEW_IDENTITY=arguments.source_identity,
                    IMAGE_LIBRARY_REVIEW_CATALOG=str(database),
                )
            selection_args = []
            if arguments.limit:
                with closing(worker_connection(database, readonly=True)) as connection:
                    connection.row_factory = sqlite3.Row
                    source_id = catalog.get_source_id(connection, arguments.source_identity)
                    selected = sorted(pending_shas(connection, source_id, source_root, preview_root))[:arguments.limit]
                selection = Path(directory) / "selection.json"
                selection.write_text(json.dumps(selected), encoding="utf-8")
                selection_args = ["--ingest-selection", str(selection)]
            for index, (step, python, script, flags) in enumerate(steps, start=2):
                started = time.monotonic()
                timing_events.emit(type="pipeline", step=step, index=index, total=7, state="start")
                code = subprocess.run(
                    [python, "-u", str(Path(__file__).with_name(script)), *flags, *selection_args],
                    stdout=sys.stderr, env={**os.environ, "IMAGE_LIBRARY_INGEST_STAGE": step},
                ).returncode
                if code in (-2, 130):
                    return 130
                if code:
                    failed.append(step)
                timing_events.emit(type="pipeline", step=step, index=index, total=7,
                                   state="failed" if code else "done", exitCode=code,
                                   seconds=round(time.monotonic() - started, 3))
    except KeyboardInterrupt:
        return 130
    print(json.dumps({"status": "failed" if failed else "complete", "failedSteps": failed}), flush=True)
    return int(bool(failed))


if __name__ == "__main__":
    raise SystemExit(main())
