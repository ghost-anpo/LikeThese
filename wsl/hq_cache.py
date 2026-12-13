#!/usr/bin/env python3
"""Shared 1280px high-quality local decode cache.

Original media is read-only. Cache files are content-addressed JPEGs written
atomically so every visual pipeline can safely share them.
"""

from __future__ import annotations

import argparse
from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, ThreadPoolExecutor, wait
import os
from pathlib import Path
from rendered_pixels import visible_pixels
import re
import signal
import sqlite3
import sys
import tempfile
import time
from typing import Any, Iterable

from PIL import Image

try:
    import catalog
    import heif_decode
    import timing_events
except ImportError:  # pragma: no cover - package import fallback
    from . import catalog, heif_decode, timing_events


DEFAULT_CACHE_ROOT = Path(os.environ.get('IMAGE_LIBRARY_HQ_CACHE_ROOT', Path.home() / ".local/share/image-library/hq-cache"))
DEFAULT_MAX_SIDE = 1280
DEFAULT_JPEG_QUALITY = 92
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
HEIF_EXTENSIONS = {".heic", ".heif"}
_STOP_REQUESTED = False


def hq_cache_path(sha256: str, cache_root: Path | str | None = None) -> Path:
    """Return the sharded cache path for a validated SHA-256 digest."""
    digest = str(sha256).strip().lower()
    if not SHA256_RE.fullmatch(digest):
        raise ValueError("invalid SHA-256")
    root = Path(cache_root).expanduser() if cache_root is not None else DEFAULT_CACHE_ROOT
    return root / digest[:2] / f"{digest}.jpg"


def _usable_file(path: Path | None) -> bool:
    try:
        return bool(path and path.is_file() and path.stat().st_size > 0)
    except OSError:
        return False


def _preview_candidates(sha256: str, preview_root: str | Path | None) -> Iterable[Path]:
    if preview_root is None or not str(preview_root).strip():
        return ()
    root = Path(preview_root).expanduser()
    return (
        root / "thumbs" / f"{sha256}.jpg",
        root / sha256[:2] / f"{sha256}.jpg",
        root / f"{sha256}.jpg",
    )


def resolve_image_path(
    sha256: str,
    original_path: Path | None,
    preview_root: str | Path | None = None,
    *,
    cache_root: Path | str | None = None,
    prefer_preview: bool = False,
) -> Path | None:
    """Resolve cache first, then original/preview in the requested order."""
    cached = hq_cache_path(sha256, cache_root)
    if _usable_file(cached):
        return cached
    previews = tuple(_preview_candidates(sha256, preview_root))
    ordered: tuple[Path | None, ...]
    if prefer_preview:
        ordered = (*previews, original_path)
    else:
        ordered = (original_path, *previews)
    return next((path for path in ordered if _usable_file(path)), None)


def hq_cache_stats(
    connection: sqlite3.Connection, source_id: int,
    cache_root: Path | str | None = None,
) -> dict[str, Any]:
    """Return cache coverage using one filesystem pass and one catalog query."""
    root = Path(cache_root).expanduser() if cache_root is not None else DEFAULT_CACHE_ROOT
    cached: set[str] = set()
    size_bytes = 0
    try:
        entries = root.glob("*/*.jpg")
        for path in entries:
            stem = path.stem.lower()
            if not SHA256_RE.fullmatch(stem):
                continue
            try:
                size = path.stat().st_size
            except OSError:
                continue
            if size > 0:
                cached.add(stem)
                size_bytes += size
    except OSError:
        pass
    rows = connection.execute(
        """SELECT sha256,
                  MAX(CASE WHEN LOWER(LTRIM(extension, '.')) IN ('heic', 'heif') THEN 1 ELSE 0 END)
           FROM assets
           WHERE source_id = ? AND state = 'active' AND classifier_supported = 1
           GROUP BY sha256""",
        (source_id,),
    ).fetchall()
    all_sha = {str(row[0]).lower() for row in rows}
    heic_sha = {str(row[0]).lower() for row in rows if int(row[1] or 0)}
    covered_sha = all_sha & cached
    heic_covered = heic_sha & cached
    return {
        "total": len(all_sha),
        "covered": len(covered_sha),
        "pending": len(all_sha - covered_sha),
        "heicTotal": len(heic_sha),
        "heicCovered": len(heic_covered),
        "heicPending": len(heic_sha - heic_covered),
        "sizeBytes": size_bytes,
        "cacheRoot": str(root),
    }


def _open_heif(source: Path) -> Image.Image:
    try:
        import pillow_heif

        heif = pillow_heif.open_heif(str(source), convert_hdr_to_8bit=True)
        return Image.frombytes(heif.mode, heif.size, heif.data, "raw")
    except Exception as first_error:
        with tempfile.TemporaryDirectory(prefix="image-library-hq-heif-") as directory:
            decoded = Path(directory) / "decoded.png"
            if heif_decode.decode_heif(source, decoded):
                with Image.open(decoded) as image:
                    image.load()
                    return image.copy()
        raise RuntimeError(f"HEIF decode failed: {first_error}") from first_error


def decode_to_hq_jpeg(
    source: Path,
    target: Path,
    *,
    max_side: int = DEFAULT_MAX_SIDE,
    quality: int = DEFAULT_JPEG_QUALITY,
    thumbnail: Path | None = None,
) -> tuple[bool, str]:
    """Decode one image and atomically publish a bounded, high-quality JPEG."""
    source = Path(source)
    target = Path(target)
    if max_side < 1:
        return False, "max_side must be positive"
    if not 1 <= quality <= 100:
        return False, "quality must be between 1 and 100"
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        image = _open_heif(source) if source.suffix.casefold() in HEIF_EXTENSIONS else Image.open(source)
        with image:
            result = visible_pixels(image)
            if thumbnail is not None and not thumbnail.is_file():
                write_thumbnail(result, thumbnail, 480, 78)
            width, height = result.size
            longest = max(width, height)
            if longest > max_side:
                scale = max_side / float(longest)
                result = result.resize(
                    (max(1, round(width * scale)), max(1, round(height * scale))),
                    Image.Resampling.LANCZOS,
                )
            with tempfile.NamedTemporaryFile(
                prefix=f".{target.name}.", suffix=".tmp", dir=target.parent, delete=False,
            ) as stream:
                temporary = Path(stream.name)
            result.save(temporary, format="JPEG", quality=quality, optimize=True)
        os.replace(temporary, target)
        temporary = None
        return True, "ok"
    except Exception as error:
        return False, f"{type(error).__name__}: {error}"
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def write_thumbnail(image: Image.Image, target: Path, max_side: int, quality: int) -> bool:
    """Publish a review thumbnail from a decoded, oriented image."""
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".thumb-", delete=False) as stream:
        temporary = Path(stream.name)
    try:
        thumbnail = image.copy()
        thumbnail.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
        thumbnail.save(temporary, format="JPEG", quality=quality, optimize=max_side <= 480)
        if target.exists():
            return False
        os.replace(temporary, target)
        return True
    finally:
        temporary.unlink(missing_ok=True)


def _decode_job(job: tuple[str, str, str, int, int, str | None]) -> tuple[str, bool, str, float]:
    sha256, source, target, max_side, quality, thumbnail = job
    started = time.monotonic()
    ok, message = decode_to_hq_jpeg(
        Path(source), Path(target), max_side=max_side, quality=quality,
        thumbnail=Path(thumbnail) if thumbnail else None,
    )
    return sha256, ok, message, time.monotonic() - started


def _worker_count(tier: str) -> int:
    cpus = os.cpu_count() or 2
    if tier == "full":
        return max(2, cpus - 2)
    if tier == "balanced":
        return max(2, cpus // 2)
    return 2


def _extensions(values: list[str]) -> list[str]:
    result: list[str] = []
    for raw in values:
        for value in raw.split(","):
            normalized = value.strip().lower().lstrip(".")
            if not normalized:
                continue
            if not re.fullmatch(r"[a-z0-9]{1,8}", normalized):
                raise ValueError("invalid extension")
            extension = "." + normalized
            if extension not in result:
                result.append(extension)
    return result


def pending_images(
    connection: sqlite3.Connection, source_id: int, *, cache_root: Path,
    extensions: list[str], force: bool, scope: str, classification: str,
) -> Iterable[tuple[str, str]]:
    conditions = [
        "a.source_id = ?", catalog.scope_condition(scope),
        catalog.classification_scope_condition(classification, "a"),
        "a.classifier_supported = 1", "a.media_kind = 'image'",
    ]
    parameters: list[Any] = [source_id]
    if extensions:
        conditions.append(f"LOWER(a.extension) IN ({','.join('?' for _ in extensions)})")
        parameters.extend(extensions)
    rows = connection.execute(
        "SELECT a.sha256, MIN(a.relative_path) FROM assets a WHERE "
        + " AND ".join(conditions)
        + " GROUP BY a.sha256 ORDER BY MIN(a.relative_path) COLLATE NOCASE",
        parameters,
    ).fetchall()
    cached_shas: set[str] = set()
    if not force and cache_root.is_dir():
        for path in cache_root.rglob("*.jpg"):
            stem = path.stem.lower()
            if len(stem) == 64:
                cached_shas.add(stem)
    for sha256_raw, relative_path in rows:
        sha256 = str(sha256_raw).lower()
        if sha256 not in cached_shas:
            yield sha256, str(relative_path)


def _select_jobs(
    connection: sqlite3.Connection, source_id: int, source_root: Path,
    *, cache_root: Path, extensions: list[str], limit: int, force: bool,
    scope: str, classification: str, max_side: int, quality: int, preview_root: Path | None = None,
) -> list[tuple[str, str, str, int, int, str | None]]:
    jobs = []
    for sha256, relative_path in pending_images(
        connection, source_id, cache_root=cache_root, extensions=extensions,
        force=force, scope=scope, classification=classification,
    ):
        target = hq_cache_path(sha256, cache_root)
        if scope == "active":
            source = source_root / str(relative_path)
        else:
            try:
                source = catalog.resolve_content_file(
                    source_root, str(relative_path), sha256, connection, source_id,
                )
            except (FileNotFoundError, OSError, ValueError):
                continue
        thumb = str(preview_root / 'thumbs' / f'{sha256}.jpg') if preview_root else None
        jobs.append((sha256, str(source), str(target), max_side, quality, thumb))
        if limit and len(jobs) >= limit:
            break
    return jobs


def _request_stop(_signum: int, _frame: Any) -> None:
    global _STOP_REQUESTED
    _STOP_REQUESTED = True


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="构建共享高清解码缓存")
    parser.add_argument("--database", required=True)
    parser.add_argument("--source-identity", required=True)
    parser.add_argument("--preview-root", type=Path)
    parser.add_argument("--cache-root", default=str(DEFAULT_CACHE_ROOT))
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--extension", action="append", default=[])
    parser.add_argument("--performance-tier", choices=("balanced", "full", "quiet"), default="balanced")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--scope", choices=("active", "archived", "all"), default="active")
    parser.add_argument("--classification", choices=tuple(catalog.CLASSIFICATION_SCOPES), default="all")
    parser.add_argument("--max-side", type=int, default=DEFAULT_MAX_SIDE)
    parser.add_argument("--quality", type=int, default=DEFAULT_JPEG_QUALITY)
    return parser


def main(argv: list[str] | None = None) -> int:
    global _STOP_REQUESTED
    _STOP_REQUESTED = False
    arguments = build_parser().parse_args(argv)
    if arguments.limit < 0:
        raise SystemExit("--limit must not be negative")
    extensions = _extensions(arguments.extension)
    signals = [signal.SIGINT, signal.SIGTERM]
    if os.name == "nt":
        signals.append(signal.SIGBREAK)
    previous_handlers = {
        signum: signal.signal(signum, _request_stop)
        for signum in signals
    }
    started = time.monotonic()
    succeeded = failed = 0
    connection, _ = catalog.connect_database(arguments.database)
    try:
        source = connection.execute(
            "SELECT id, linux_root FROM sources WHERE identity = ?", (arguments.source_identity,),
        ).fetchone()
        if source is None:
            raise ValueError("图片库尚未建立目录索引")
        jobs = _select_jobs(
            connection, int(source["id"]), Path(str(source["linux_root"])).resolve(),
            cache_root=Path(arguments.cache_root).expanduser(), extensions=extensions,
            limit=arguments.limit, force=arguments.force, scope=arguments.scope,
            classification=arguments.classification, max_side=arguments.max_side,
            quality=arguments.quality,
        )
    finally:
        connection.close()
    total = len(jobs)
    workers = _worker_count(arguments.performance_tier)
    print(f"高清解码缓存：待处理 {total} 项，并行进程 {workers} 个", flush=True)
    # On Windows a break during spawn can strand a suspended child holding
    # the progress pipe open indefinitely. Keep native decoders in this worker.
    pool = ThreadPoolExecutor if os.name == "nt" else ProcessPoolExecutor
    executor = pool(max_workers=workers)
    job_iter = iter(jobs)
    max_in_flight = max(workers * 4, 16)
    futures: set[Any] = set()
    for _ in range(min(total, max_in_flight)):
        if _STOP_REQUESTED:
            break
        futures.add(executor.submit(_decode_job, next(job_iter)))
    last_wall = time.monotonic()
    try:
        while futures and not _STOP_REQUESTED:
            done, futures = wait(futures, timeout=0.25, return_when=FIRST_COMPLETED)
            if not done:
                continue
            now = time.monotonic()
            wall_per_item = max(0.0005, (now - last_wall) / len(done))
            last_wall = now
            for future in done:
                sha256, ok, message, _worker_seconds = future.result()
                succeeded += int(ok)
                failed += int(not ok)
                completed = succeeded + failed
                timing_events.item(
                    analysis_kind="hq_decode_cache", task="hq-cache-build",
                    status="succeeded" if ok else "failed", seconds=wall_per_item,
                    index=completed, total=total,
                    error_code="" if ok else message,
                )
                if not ok:
                    print(f"[{completed}/{total}] {sha256[:12]} 缓存失败：{message}", file=sys.stderr, flush=True)
                elif completed == 1 or completed % 50 == 0 or completed == total:
                    elapsed = max(0.01, time.monotonic() - started)
                    print(
                        f"[{completed}/{total}] 成功 {succeeded} · 失败 {failed} · 均速 {completed / elapsed:.1f} 张/秒",
                        flush=True,
                    )
                if not _STOP_REQUESTED:
                    nxt = next(job_iter, None)
                    if nxt is not None:
                        futures.add(executor.submit(_decode_job, nxt))
        if _STOP_REQUESTED:
            for future in futures:
                future.cancel()
    finally:
        executor.shutdown(wait=os.name == "nt" or not _STOP_REQUESTED, cancel_futures=True)
        for signum, handler in previous_handlers.items():
            signal.signal(signum, handler)
    status = "stopped" if _STOP_REQUESTED else ("failed" if failed else "succeeded")
    timing_events.run(
        analysis_kind="hq_decode_cache", task="hq-cache-build", status=status,
        total_seconds=time.monotonic() - started,
    )
    print(f"高清解码缓存完成：成功 {succeeded}，失败 {failed}，总计 {total}", flush=True)
    return 130 if _STOP_REQUESTED else (2 if failed else 0)


if __name__ == "__main__":
    raise SystemExit(main())
