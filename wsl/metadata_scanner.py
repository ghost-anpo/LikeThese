#!/usr/bin/env python3
"""Extract local EXIF metadata (camera, exposure, dimensions, and offline GPS/location)."""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
import shutil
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
try:
    import offline_geocoder
except ImportError:  # pragma: no cover
    from . import offline_geocoder


EXTRACTOR_VERSION = 2
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
HEIF_SUFFIXES = {".heic", ".heif", ".avif"}
VIDEO_SUFFIXES = {
    ".mov", ".mp4", ".m4v", ".avi", ".mkv", ".webm", ".wmv", ".flv",
    ".3gp", ".3g2", ".mts", ".m2ts", ".mpg", ".mpeg", ".ogv", ".ts",
}
UNSUPPORTED_SUFFIXES = {".gif"}

EXIF_TOP_TAGS = {
    271: "camera_make", 272: "camera_model", 305: "software",
    274: "orientation", 306: "file_datetime",
}
EXIF_IFD_TAGS = {
    36867: "taken_at", 36868: "digitized_at", 42036: "lens_model",
    33437: "f_number", 33434: "exposure_time", 34855: "iso", 37386: "focal_length",
}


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
    manual = bool(arguments.sha256)
    conditions = [
        "a.source_id = ?",
        (catalog.scope_condition(getattr(arguments, "scope", "active")) if not manual else "1 = 1"),
        (catalog.classification_scope_condition(
            getattr(arguments, "classification", "uncategorized"), "a"
        ) if not manual else "1 = 1"),
        "(a.media_kind = 'image' OR LOWER(a.extension) IN ('.mov','.mp4','.m4v','.avi','.mkv','.webm','.wmv','.flv','.3gp','.3g2','.mts','.m2ts','.mpg','.mpeg','.ogv','.ts'))",
        "a.sha256 IS NOT NULL",
    ]
    parameters: list[Any] = [source_id]
    if getattr(arguments, "ingest_selection", None):
        conditions.append("a.sha256 IN (SELECT sha256 FROM temp.ingest_selection)")
    relative_filter = normalize_relative_path(arguments.input_path or arguments.album)
    if relative_filter:
        escaped = relative_filter.replace("\\", "\\\\").replace("%", "\\_").replace("_", "\\_")
        conditions.append("(a.relative_path = ? OR a.relative_path LIKE ? ESCAPE '\\')")
        parameters.extend([relative_filter, escaped + "/%"])
    extensions = normalize_extensions(arguments.extension or [])
    if extensions:
        conditions.append(f"a.extension IN ({','.join('?' for _ in extensions)})")
        parameters.extend(extensions)
    if arguments.sha256:
        digest = arguments.sha256.lower()
        if not SHA256_RE.fullmatch(digest):
            raise ValueError("invalid SHA-256")
        conditions.append("a.sha256 = ?")
        parameters.append(digest)
    if not arguments.force:
        conditions.append(
            "(NOT EXISTS (SELECT 1 FROM asset_metadata m WHERE m.source_id = a.source_id "
            "AND m.sha256 = a.sha256 AND m.extractor_version = ?) "
            "OR EXISTS (SELECT 1 FROM asset_metadata retry WHERE retry.source_id = a.source_id "
            "AND retry.sha256 = a.sha256 AND retry.extractor_version = ? AND retry.status = 'error'))"
        )
        parameters.extend([EXTRACTOR_VERSION, EXTRACTOR_VERSION])
    rows = connection.execute(
        "SELECT a.sha256, MIN(a.relative_path) AS relative_path, MIN(a.extension) AS extension, "
        "MIN(a.media_kind) AS media_kind "
        "FROM assets a WHERE "
        + " AND ".join(conditions)
        + " GROUP BY a.sha256 ORDER BY MIN(a.relative_path) COLLATE NOCASE",
        parameters,
    ).fetchall()
    if arguments.random:
        random.SystemRandom().shuffle(rows)
    if arguments.limit:
        rows = rows[: arguments.limit]
    return rows


def decode_target(path: Path, temporary_root: Path) -> tuple[Path, bool]:
    if path.suffix.casefold() not in HEIF_SUFFIXES:
        return path, False
    target = temporary_root / "decoded.jpg"
    if not heif_decode.decode_heif(path, target, quality=95, thumbnail_size=2560):
        raise RuntimeError("heif decode failed")
    return target, True


def normalize_datetime(value: Any) -> str | None:
    text = str(value or "").strip()
    match = re.fullmatch(r"(\d{4})[:\-](\d{2})[:\-](\d{2})[ T](\d{2}):(\d{2}):(\d{2})(?:[.\d]*)?(?:Z|[+-]\d{2}:?\d{2})?", text)
    if not match:
        return None
    return f"{match.group(1)}-{match.group(2)}-{match.group(3)}T{match.group(4)}:{match.group(5)}:{match.group(6)}"


def extract_video_metadata(path: Path) -> dict[str, Any]:
    """Extract video duration, dimensions, creation time, camera, and ISO6709 GPS via ffprobe."""
    if not shutil.which("ffprobe"):
        raise RuntimeError("ffprobe is unavailable for video metadata extraction")
    result = subprocess.run(
        [
            "ffprobe", "-v", "quiet", "-print_format", "json",
            "-show_format", "-show_streams", str(path),
        ],
        capture_output=True, text=True, timeout=30, check=False,
    )
    if result.returncode != 0 or not result.stdout.strip():
        raise RuntimeError("ffprobe failed to read video metadata")
    payload = json.loads(result.stdout)
    fmt = payload.get("format") or {}
    tags = {str(k).lower(): str(v) for k, v in (fmt.get("tags") or {}).items()}
    vstream = next(
        (s for s in (payload.get("streams") or []) if s.get("codec_type") == "video"),
        {},
    )
    values: dict[str, Any] = {}
    width = numeric(vstream.get("width"))
    height = numeric(vstream.get("height"))
    if width and height:
        values["width"] = int(width)
        values["height"] = int(height)
    duration = numeric(fmt.get("duration") or vstream.get("duration"))
    if duration is not None and duration >= 0:
        values["duration_seconds"] = round(duration, 2)
    taken_raw = tags.get("com.apple.quicktime.creationdate") or tags.get("creation_time")
    if taken_raw:
        values["taken_at"] = normalize_datetime(taken_raw)
    make = tags.get("com.apple.quicktime.make") or tags.get("make")
    model = tags.get("com.apple.quicktime.model") or tags.get("model")
    software = tags.get("com.apple.quicktime.software") or tags.get("encoder")
    if make:
        values["camera_make"] = make.strip()[:200]
    if model:
        values["camera_model"] = model.strip()[:200]
    if software:
        values["software"] = software.strip()[:200]
    iso_loc = tags.get("com.apple.quicktime.location.iso6709") or tags.get("location")
    gps = offline_geocoder.parse_iso6709(iso_loc)
    if gps:
        values.update(gps)
        geo = offline_geocoder.reverse_geocode_point(gps["gps_lat"], gps["gps_lon"])
        if geo:
            values.update(geo)
    return values


def numeric(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def extract_metadata(path: Path) -> dict[str, Any]:
    from PIL import Image

    if path.suffix.casefold() in HEIF_SUFFIXES:
        try:
            import pillow_heif

            pillow_heif.register_heif_opener()
            with Image.open(path) as image:
                return extract_image_metadata(image)
        except (ImportError, OSError, ValueError, RuntimeError, SyntaxError):
            pass
    temporary = tempfile.TemporaryDirectory(
        prefix="image-library-metadata-", dir=fast_temp_dir()
    )
    try:
        target, decoded = decode_target(path, Path(temporary.name))
        with Image.open(target) as image:
            values = extract_image_metadata(image)
        if decoded:
            values["decodedVia"] = "heif-decode"
        return values
    finally:
        temporary.cleanup()


def extract_image_metadata(image) -> dict[str, Any]:
    width, height = image.size
    format_name = str(image.format or "")
    exif = image.getexif()
    values: dict[str, Any] = {
        "width": int(width), "height": int(height), "format": format_name.lower() or None,
    }
    for tag, name in EXIF_TOP_TAGS.items():
        raw = exif.get(tag)
        if raw in (None, "", 0):
            continue
        if name == "orientation":
            parsed = numeric(raw)
            values[name] = int(parsed) if parsed is not None else None
        else:
            values[name] = str(raw).strip()[:200] or None
    ifd = exif.get_ifd(0x8769)
    for tag, name in EXIF_IFD_TAGS.items():
        raw = ifd.get(tag)
        if raw in (None, "", 0):
            continue
        if name == "taken_at":
            values[name] = normalize_datetime(raw)
        elif name in {"f_number", "exposure_time", "focal_length"}:
            values[name] = numeric(raw)
        elif name == "iso":
            parsed = numeric(raw)
            values[name] = int(parsed) if parsed is not None else None
        else:
            values[name] = str(raw).strip()[:200] or None
    gps_ifd = exif.get_ifd(0x8825)
    gps = offline_geocoder.parse_exif_gps(gps_ifd)
    if gps:
        values.update(gps)
        geo = offline_geocoder.reverse_geocode_point(gps["gps_lat"], gps["gps_lon"])
        if geo:
            values.update(geo)
    if not values.get("taken_at"):
        xmp_raw = image.info.get("XML:com.adobe.xmp") or image.info.get("xmp")
        if isinstance(xmp_raw, bytes):
            xmp_raw = xmp_raw.decode("utf-8", errors="ignore")
        if isinstance(xmp_raw, str) and xmp_raw:
            m_dt = re.search(r"<photoshop:DateCreated>([^<]+)</photoshop:DateCreated>", xmp_raw)
            if m_dt:
                values["taken_at"] = normalize_datetime(m_dt.group(1))
    return values


def save_metadata(
    connection: sqlite3.Connection, source_id: int, sha256: str,
    status: str, values: dict[str, Any] | None, error: str | None,
    *, commit: bool = True,
) -> None:
    payload = values or {}
    connection.execute(
        """
        INSERT INTO asset_metadata(
          source_id, sha256, status, extractor_version, taken_at, camera_make, camera_model,
          lens_model, software, orientation, width, height, focal_length, f_number,
          exposure_time, iso, gps_lat, gps_lon, gps_alt, country_code, country_name,
          admin1, city, location_label, duration_seconds, error, extracted_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(source_id, sha256) DO UPDATE SET
          status = excluded.status, extractor_version = excluded.extractor_version,
          taken_at = COALESCE(NULLIF(excluded.taken_at, ''), asset_metadata.taken_at),
          camera_make = excluded.camera_make,
          camera_model = excluded.camera_model, lens_model = excluded.lens_model,
          software = excluded.software, orientation = excluded.orientation,
          width = excluded.width, height = excluded.height,
          focal_length = excluded.focal_length, f_number = excluded.f_number,
          exposure_time = excluded.exposure_time, iso = excluded.iso,
          gps_lat = CASE WHEN excluded.gps_lat IS NOT NULL AND excluded.gps_lon IS NOT NULL
                         THEN excluded.gps_lat ELSE asset_metadata.gps_lat END,
          gps_lon = CASE WHEN excluded.gps_lat IS NOT NULL AND excluded.gps_lon IS NOT NULL
                         THEN excluded.gps_lon ELSE asset_metadata.gps_lon END,
          gps_alt = excluded.gps_alt,
          country_code = excluded.country_code, country_name = excluded.country_name,
          admin1 = excluded.admin1, city = excluded.city, location_label = excluded.location_label,
          duration_seconds = excluded.duration_seconds,
          error = excluded.error, extracted_at = excluded.extracted_at
        """,
        (
            source_id, sha256, status, EXTRACTOR_VERSION,
            payload.get("taken_at"), payload.get("camera_make"), payload.get("camera_model"),
            payload.get("lens_model"), payload.get("software"), payload.get("orientation"),
            payload.get("width"), payload.get("height"), payload.get("focal_length"),
            payload.get("f_number"), payload.get("exposure_time"), payload.get("iso"),
            payload.get("gps_lat"), payload.get("gps_lon"), payload.get("gps_alt"),
            payload.get("country_code"), payload.get("country_name"),
            payload.get("admin1"), payload.get("city"), payload.get("location_label"),
            payload.get("duration_seconds"),
            error, utc_now(),
        ),
    )
    if commit:
        connection.commit()


def sync_live_photo_pairs(connection: sqlite3.Connection, source_id: int) -> int:
    """Detect Apple Live Photo pairs (same-directory same-stem photo + short MOV/MP4)."""
    rows = connection.execute(
        """
        SELECT a.sha256, a.relative_path, LOWER(a.extension) AS ext, a.media_kind,
               a.size_bytes, m.duration_seconds
        FROM assets a
        LEFT JOIN asset_metadata m ON m.source_id = a.source_id AND m.sha256 = a.sha256
        WHERE a.source_id = ? AND a.state = 'active' AND a.sha256 IS NOT NULL
        """,
        (source_id,),
    ).fetchall()
    photos: dict[tuple[str, str], str] = {}
    videos: dict[tuple[str, str], tuple[str, float | None, int]] = {}
    for row in rows:
        rel = str(row["relative_path"]).replace("\\", "/")
        parent, _, name = rel.rpartition("/")
        stem, _, _ = name.rpartition(".")
        if not stem:
            continue
        key = (parent.lower(), stem.lower())
        ext = str(row["ext"] or "")
        if row["media_kind"] == "image" and ext in {".heic", ".heif", ".jpg", ".jpeg"}:
            # Prefer HEIC over JPG if both exist
            if key not in photos or ext in {".heic", ".heif"}:
                photos[key] = str(row["sha256"])
        elif ext in {".mov", ".mp4"}:
            dur = row["duration_seconds"]
            videos[key] = (str(row["sha256"]), float(dur) if dur is not None else None, int(row["size_bytes"] or 0))
    now = utc_now()
    paired = 0
    for key, photo_sha in photos.items():
        vid = videos.get(key)
        if not vid:
            continue
        video_sha, dur, size_bytes = vid
        if dur is not None and dur > 6.5:
            continue
        if dur is None and size_bytes > 25 * 1024 * 1024:
            continue
        connection.execute(
            """
            INSERT INTO live_photo_pairs(source_id, photo_sha256, video_sha256, paired_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(source_id, photo_sha256) DO UPDATE SET
              video_sha256 = excluded.video_sha256, paired_at = excluded.paired_at
            """,
            (source_id, photo_sha, video_sha, now),
        )
        paired += 1
    connection.commit()
    return paired


def command_analyze(arguments: argparse.Namespace) -> int:
    connection, _ = catalog.connect_database(arguments.database)
    try:
        source = source_record(connection, arguments.source_identity)
        source_id = int(source["id"])
        root = Path(getattr(arguments, "source_root", "") or source["linux_root"]).expanduser().resolve(strict=True)
        if getattr(arguments, "ingest_selection", None):
            catalog.load_ingest_selection(connection, arguments.ingest_selection)
        candidates = select_candidates(connection, source_id, arguments)
        workers = max(1, int(getattr(arguments, "workers", 8) or 8))
        print(f"Metadata: {len(candidates)} item(s); extractor v{EXTRACTOR_VERSION}; workers={workers}; source is read-only")
        succeeded = unsupported = failed = 0

        resolved_jobs: list[tuple[str, str, str, Path | None, str | None]] = []
        for row in candidates:
            sha256 = str(row["sha256"])
            extension = str(row["extension"] or "").casefold()
            media_kind = str(row["media_kind"] or "image")
            if extension in UNSUPPORTED_SUFFIXES:
                resolved_jobs.append((sha256, extension, media_kind, None, "unsupported"))
                continue
            try:
                path = catalog.resolve_content_file(root, str(row["relative_path"]), sha256, connection, source_id)
                resolved_jobs.append((sha256, extension, media_kind, path, None))
            except Exception as error:
                resolved_jobs.append((sha256, extension, media_kind, None, f"{type(error).__name__}:{str(error)[:900]}"))

        def worker(job: tuple[str, str, str, Path | None, str | None]) -> tuple[str, str, dict[str, Any] | None, str | None]:
            sha256, extension, media_kind, path, pre_error = job
            if pre_error == "unsupported":
                return sha256, "unsupported", None, None
            if pre_error is not None or path is None:
                return sha256, "error", None, pre_error or "missing path"
            try:
                if media_kind == "video" or extension in VIDEO_SUFFIXES:
                    values = extract_video_metadata(path)
                else:
                    values = extract_metadata(path)
                return sha256, "ok", values, None
            except Image.DecompressionBombError:
                return sha256, "skipped", None, timing_events.IMAGE_TOO_LARGE
            except Exception as error:
                return sha256, "error", None, f"{type(error).__name__}:{str(error)[:900]}"

        total = len(resolved_jobs)
        commit_every = 32 if workers == 1 or total <= 2 else 64
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for index, (sha256, status, values, err) in enumerate(pool.map(worker, resolved_jobs), start=1):
                commit = index % commit_every == 0 or index == total
                if status == "skipped":
                    timing_events.skip_large_image(sha256, counted_by_progress=True)
                    unsupported += 1
                    if commit:
                        connection.commit()
                else:
                    save_metadata(connection, source_id, sha256, status, values, err, commit=commit)
                if status == "ok":
                    succeeded += 1
                elif status == "unsupported":
                    unsupported += 1
                elif status != "skipped":
                    failed += 1
                    print(f"[{index}/{total}] {sha256[:12]} ERROR {err}", file=sys.stderr)
                    timing_events.emit(type="sample", sha256=sha256, status="failed", errorCode="metadata_read_failed")
                if commit:
                    timing_events.progress(index, total=total, written=succeeded, skipped=unsupported, failed=failed)
        connection.commit()
        if not total:
            timing_events.progress(0, total=0, written=0, skipped=0, failed=0)
        paired = sync_live_photo_pairs(connection, source_id)
        print(
            f"Metadata complete: succeeded={succeeded}; unsupported={unsupported}; failed={failed}; live_photo_pairs={paired}"
        )
        return 2 if failed else 0
    except KeyboardInterrupt:
        print("Metadata stopped safely; completed SHA results were committed", file=sys.stderr)
        return 130
    finally:
        connection.close()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Conservative local EXIF metadata extraction")
    parser.add_argument("--database", default="~/.local/share/image-library/catalog.sqlite3")
    subparsers = parser.add_subparsers(dest="command", required=True)
    analyze = subparsers.add_parser("analyze")
    analyze.add_argument("--source-identity", required=True)
    analyze.add_argument("--source-root", default="")
    analyze.add_argument("--album", default="")
    analyze.add_argument("--input-path", default="")
    analyze.add_argument("--extension", action="append")
    analyze.add_argument("--sha256")
    analyze.add_argument("--limit", type=int, default=20)
    analyze.add_argument("--ingest-selection", type=Path, help=argparse.SUPPRESS)
    analyze.add_argument("--workers", type=int, default=8)
    analyze.add_argument("--random", action="store_true")
    analyze.add_argument("--force", action="store_true")
    analyze.add_argument("--scope", choices=("active", "archived", "all"), default="active")
    analyze.add_argument("--classification", choices=catalog.CLASSIFICATION_SCOPES, default="uncategorized")
    analyze.set_defaults(handler=command_analyze)
    return parser


def main() -> int:
    catalog.enable_line_buffered_stdio()
    parser = build_parser()
    arguments = parser.parse_args()
    if getattr(arguments, "limit", 0) < 0:
        parser.error("--limit must be nonnegative")
    if getattr(arguments, "album", "") and getattr(arguments, "input_path", ""):
        parser.error("--album and --input-path are mutually exclusive")
    try:
        return int(arguments.handler(arguments))
    except Exception as error:
        print(f"Metadata error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
