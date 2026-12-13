#!/usr/bin/env python3
"""Incremental perceptual hashing and near-duplicate grouping.

Only candidate groups are produced. Nothing is deleted, merged or renamed; the
report exists to help a human decide later.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import re
import sqlite3
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from platform_compat import fast_temp_dir

from PIL import Image

try:
    import catalog, timing_events
except ImportError:  # pragma: no cover
    from . import catalog, timing_events
try:
    import heif_decode
except ImportError:  # pragma: no cover
    from . import heif_decode


ALGORITHM = "dhash64"
HASH_BITS = 64
BAND_COUNT = 8
HEIF_SUFFIXES = {".heic", ".heif", ".avif"}
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def compact_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def normalize_relative_path(value: str) -> str:
    normalized = str(value or "").replace("\\", "/").strip("/")
    if normalized and any(part in {"", ".", ".."} for part in normalized.split("/")):
        raise ValueError("relative path is unsafe")
    return normalized


def normalize_extensions(values: list[str]) -> list[str]:
    result: list[str] = []
    for raw in values:
        extension = "." + raw.strip().lstrip(".").lower()
        if not re.fullmatch(r"\.[a-z0-9]{1,8}", extension):
            raise ValueError("invalid file extension")
        if extension not in result:
            result.append(extension)
    return result


def resolve_source_file(root: Path, relative_path: str, expected_sha256: str) -> Path:
    unresolved = root / relative_path
    path = unresolved.resolve(strict=True)
    if unresolved.is_symlink() or path == root or not path.is_relative_to(root) or not path.is_file():
        raise ValueError("catalog path escaped the read-only source root")
    if file_sha256(path) != expected_sha256:
        raise ValueError("source bytes changed after catalog scan")
    return path


def source_record(connection: sqlite3.Connection, identity: str) -> sqlite3.Row:
    row = connection.execute(
        "SELECT id, linux_root FROM sources WHERE identity = ?", (identity,)
    ).fetchone()
    if row is None:
        raise ValueError("catalog source does not exist; run catalog-scan first")
    return row


def select_candidates(
    connection: sqlite3.Connection, source_id: int, arguments: argparse.Namespace,
) -> list[sqlite3.Row]:
    manual = bool(getattr(arguments, "sha256", ""))
    conditions = [
        "a.source_id = ?",
        (catalog.scope_condition(getattr(arguments, "scope", "active")) if not manual else "1 = 1"),
        (catalog.classification_scope_condition(
            getattr(arguments, "classification", "uncategorized"), "a"
        ) if not manual else "1 = 1"),
        "a.media_kind = 'image'",
        "a.sha256 IS NOT NULL",
    ]
    parameters: list[Any] = [source_id]
    if getattr(arguments, "ingest_selection", None):
        conditions.append("a.sha256 IN (SELECT sha256 FROM temp.ingest_selection)")
    if manual:
        digest = str(arguments.sha256).lower()
        if not SHA256_RE.fullmatch(digest):
            raise ValueError("invalid SHA-256")
        conditions.append("a.sha256 = ?")
        parameters.append(digest)
    relative_filter = normalize_relative_path(arguments.input_path or arguments.album)
    if relative_filter:
        escaped = relative_filter.replace("\\", "\\\\").replace("%", "\\_").replace("_", "\\_")
        conditions.append("(a.relative_path = ? OR a.relative_path LIKE ? ESCAPE '\\')")
        parameters.extend([relative_filter, escaped + "/%"])
    extensions = normalize_extensions(arguments.extension or [])
    if extensions:
        conditions.append(f"a.extension IN ({','.join('?' for _ in extensions)})")
        parameters.extend(extensions)
    if not arguments.force:
        conditions.append(
            "NOT EXISTS (SELECT 1 FROM perceptual_hashes p WHERE p.source_id = a.source_id "
            "AND p.sha256 = a.sha256 AND p.algorithm = ?)"
        )
        parameters.append(ALGORITHM)
    rows = connection.execute(
        "SELECT a.sha256, MIN(a.relative_path) AS relative_path FROM assets a WHERE "
        + " AND ".join(conditions)
        + " GROUP BY a.sha256 ORDER BY MIN(a.relative_path) COLLATE NOCASE",
        parameters,
    ).fetchall()
    if arguments.random:
        random.SystemRandom().shuffle(rows)
    if arguments.limit:
        rows = rows[: arguments.limit]
    return rows


def decode_target(path: Path, temporary_root: Path) -> Path:
    if path.suffix.casefold() not in HEIF_SUFFIXES:
        return path
    target = temporary_root / "decoded.png"
    if not heif_decode.decode_heif(path, target):
        raise RuntimeError("heif decode failed")
    return target


def difference_hash(path: Path) -> int:
    from PIL import Image

    temporary = tempfile.TemporaryDirectory(
        prefix="image-library-phash-", dir=fast_temp_dir()
    )
    try:
        target = decode_target(path, Path(temporary.name))
        with Image.open(target) as source:
            grayscale = source.convert("L").resize((9, 8), Image.Resampling.LANCZOS)
            pixels = list(grayscale.getdata())
    finally:
        temporary.cleanup()
    bits = 0
    for row in range(8):
        for column in range(8):
            left = pixels[row * 9 + column]
            right = pixels[row * 9 + column + 1]
            bits = (bits << 1) | (1 if left > right else 0)
    return bits


def group_hashes(entries: dict[str, int], max_distance: int) -> list[list[str]]:
    parent: dict[str, str] = {sha256: sha256 for sha256 in entries}

    def find(value: str) -> str:
        while parent[value] != value:
            parent[value] = parent[parent[value]]
            value = parent[value]
        return value

    def union(left: str, right: str) -> None:
        left_root, right_root = find(left), find(right)
        if left_root != right_root:
            parent[right_root] = left_root

    # Within the threshold, at least one of max_distance + 1 bands is unchanged.
    band_count = min(HASH_BITS, max(BAND_COUNT, max_distance + 1))
    buckets: dict[tuple[int, int], list[str]] = {}
    representatives: dict[int, str] = {}
    for sha256, value in entries.items():
        representative = representatives.setdefault(value, sha256)
        if representative != sha256:
            union(representative, sha256)
    if max_distance > 0:
        for value, sha256 in representatives.items():
            for band in range(band_count):
                start = band * HASH_BITS // band_count
                end = (band + 1) * HASH_BITS // band_count
                key = (band, (value >> start) & ((1 << (end - start)) - 1))
                buckets.setdefault(key, []).append(sha256)
    for members in buckets.values():
        if len(members) < 2:
            continue
        for index, left in enumerate(members):
            for right in members[index + 1:]:
                if (entries[left] ^ entries[right]).bit_count() <= max_distance:
                    union(left, right)
    groups: dict[str, list[str]] = {}
    for sha256 in entries:
        groups.setdefault(find(sha256), []).append(sha256)
    return sorted(
        (sorted(members) for members in groups.values() if len(members) > 1),
        key=lambda members: (-len(members), members[0]),
    )


def save_hash(
    connection: sqlite3.Connection, source_id: int, sha256: str, value: int,
    *, commit: bool = True,
) -> None:
    connection.execute(
        """
        INSERT INTO perceptual_hashes(
          source_id, sha256, algorithm, hash_bits, hash_hex, computed_at
        ) VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(source_id, sha256, algorithm) DO UPDATE SET
          hash_bits = excluded.hash_bits, hash_hex = excluded.hash_hex,
          computed_at = excluded.computed_at
        """,
        (source_id, sha256, ALGORITHM, HASH_BITS, f"{value:0{HASH_BITS // 4}x}", utc_now()),
    )
    if commit:
        connection.commit()


def command_analyze(arguments: argparse.Namespace) -> int:
    connection, _ = catalog.connect_database(arguments.database)
    try:
        source = source_record(connection, arguments.source_identity)
        source_id = int(source["id"])
        root = Path(getattr(arguments, "source_root", "") or source["linux_root"]).expanduser().resolve(strict=True)
        preview_root_raw = str(getattr(arguments, "preview_root", "") or "").strip()
        thumbs_dir = (Path(preview_root_raw).expanduser().resolve() / "thumbs") if preview_root_raw else None
        workers = max(1, int(getattr(arguments, "workers", 8) or 8))
        if getattr(arguments, "ingest_selection", None):
            catalog.load_ingest_selection(connection, arguments.ingest_selection)
        candidates = select_candidates(connection, source_id, arguments)
        print(f"Perceptual hash: {len(candidates)} item(s); {ALGORITHM}; workers={workers}; source is read-only")
        succeeded = failed = 0

        skipped = 0
        jobs: list[tuple[str, Path | None, str | None]] = []
        for row in candidates:
            sha256 = str(row["sha256"])
            thumb = (thumbs_dir / f"{sha256}.jpg") if thumbs_dir else None
            if thumb is not None and thumb.is_file() and thumb.stat().st_size > 100:
                jobs.append((sha256, thumb, None))
                continue
            try:
                path = catalog.resolve_content_file(root, str(row["relative_path"]), sha256, connection, source_id)
                jobs.append((sha256, path, None))
            except Exception as error:
                jobs.append((sha256, None, f"{type(error).__name__}:{str(error)[:900]}"))

        def worker(job: tuple[str, Path | None, str | None]) -> tuple[str, int | None, str | None]:
            sha256, path, pre_error = job
            if pre_error is not None or path is None:
                return sha256, None, pre_error or "missing path"
            try:
                return sha256, difference_hash(path), None
            except Image.DecompressionBombError:
                return sha256, None, timing_events.IMAGE_TOO_LARGE
            except Exception as error:
                return sha256, None, f"{type(error).__name__}:{str(error)[:900]}"

        total = len(jobs)
        commit_every = 64 if workers == 1 or total <= 2 else 128
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for index, (sha256, value, err) in enumerate(pool.map(worker, jobs), start=1):
                if err is None and value is not None:
                    save_hash(connection, source_id, sha256, value, commit=False)
                    succeeded += 1
                elif err == timing_events.IMAGE_TOO_LARGE:
                    skipped += 1
                    timing_events.skip_large_image(sha256, counted_by_progress=True)
                else:
                    failed += 1
                    print(f"[{index}/{total}] {sha256[:12]} ERROR {err}", file=sys.stderr)
                    timing_events.emit(type="sample", sha256=sha256, status="failed", errorCode="fingerprint_read_failed")
                if index % commit_every == 0 or index == total:
                    connection.commit()
                    timing_events.progress(index, total=total, written=succeeded, skipped=skipped, failed=failed)
        if not total:
            timing_events.progress(0, total=0, written=0, skipped=0, failed=0)
        print(f"Perceptual hash complete: succeeded={succeeded}; failed={failed}")
        return 2 if failed else 0
    except KeyboardInterrupt:
        print("Perceptual hash stopped safely; completed results were committed", file=sys.stderr)
        return 130
    finally:
        connection.close()


def write_report_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temporary, path)


def command_report(arguments: argparse.Namespace) -> int:
    connection, _ = catalog.connect_database(arguments.database)
    try:
        source = source_record(connection, arguments.source_identity)
        source_id = int(source["id"])
        rows = connection.execute(
            "SELECT sha256, hash_hex FROM perceptual_hashes WHERE source_id = ? AND algorithm = ?",
            (source_id, ALGORITHM),
        ).fetchall()
        entries = {str(row["sha256"]): int(str(row["hash_hex"]), 16) for row in rows}
        groups = group_hashes(entries, arguments.max_distance)
        grouped_sha = [sha256 for members in groups for sha256 in members]
        paths: dict[str, list[str]] = {}
        for offset in range(0, len(grouped_sha), 400):
            chunk = grouped_sha[offset:offset + 400]
            placeholders = ",".join("?" for _ in chunk)
            for row in connection.execute(
                f"SELECT sha256, relative_path FROM assets WHERE source_id = ? "
                f"AND state = 'active' AND sha256 IN ({placeholders}) ORDER BY relative_path",
                [source_id, *chunk],
            ):
                paths.setdefault(str(row["sha256"]), []).append(str(row["relative_path"]))
        report = {
            "schemaVersion": 1,
            "generatedAtUtc": utc_now(),
            "algorithm": ALGORITHM,
            "maxDistance": int(arguments.max_distance),
            "hashedContent": len(entries),
            "groupCount": len(groups),
            "groupedContent": len(grouped_sha),
            "pathCount": sum(len(value) for value in paths.values()),
            "groups": [
                {
                    "members": [
                        {"sha256": sha256, "hash": f"{entries[sha256]:016x}", "paths": paths.get(sha256, [])}
                        for sha256 in members
                    ]
                }
                for members in groups
            ],
        }
        if arguments.output:
            write_report_atomic(Path(arguments.output).expanduser(), report)
        print(compact_json({
            "hashedContent": report["hashedContent"],
            "groupCount": report["groupCount"],
            "groupedContent": report["groupedContent"],
            "pathCount": report["pathCount"],
            "maxDistance": report["maxDistance"],
            "output": str(Path(arguments.output).expanduser()) if arguments.output else "",
        }))
        return 0
    finally:
        connection.close()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Perceptual hash candidates without auto-merge")
    parser.add_argument("--database", default="~/.local/share/image-library/catalog.sqlite3")
    subparsers = parser.add_subparsers(dest="command", required=True)
    analyze = subparsers.add_parser("analyze")
    analyze.add_argument("--source-identity", required=True)
    analyze.add_argument("--source-root", default="")
    analyze.add_argument("--preview-root", default="")
    analyze.add_argument("--workers", type=int, default=8)
    analyze.add_argument("--album", default="")
    analyze.add_argument("--input-path", default="")
    analyze.add_argument("--extension", action="append")
    analyze.add_argument("--sha256")
    analyze.add_argument("--limit", type=int, default=20)
    analyze.add_argument("--ingest-selection", type=Path, help=argparse.SUPPRESS)
    analyze.add_argument("--random", action="store_true")
    analyze.add_argument("--force", action="store_true")
    analyze.add_argument("--scope", choices=("active", "archived", "all"), default="active")
    analyze.add_argument("--classification", choices=catalog.CLASSIFICATION_SCOPES, default="uncategorized")
    analyze.set_defaults(handler=command_analyze)
    report = subparsers.add_parser("report")
    report.add_argument("--source-identity", required=True)
    report.add_argument("--max-distance", type=int, default=6)
    report.add_argument("--output", default="")
    report.set_defaults(handler=command_report)
    return parser


def main() -> int:
    catalog.enable_line_buffered_stdio()
    parser = build_parser()
    arguments = parser.parse_args()
    if getattr(arguments, "limit", 0) < 0:
        parser.error("--limit must be nonnegative")
    if getattr(arguments, "max_distance", 0) < 0 or getattr(arguments, "max_distance", 0) > 7:
        parser.error("--max-distance must be between 0 and 7")
    if getattr(arguments, "album", "") and getattr(arguments, "input_path", ""):
        parser.error("--album and --input-path are mutually exclusive")
    try:
        return int(arguments.handler(arguments))
    except Exception as error:
        print(f"Perceptual hash error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
