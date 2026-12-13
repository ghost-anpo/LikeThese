"""Remove source-scoped catalog evidence and its independent OCR index."""

from contextlib import closing
import json
import sqlite3
from pathlib import Path

import catalog_schema
import hq_cache
import overview_tiles
import ocr_semantic_index
import semantic_index
from library_registry import overlaps
from project_trash import checked_path


def _quote(identifier):
    return '"' + identifier.replace('"', '""') + '"'


def _purge_ocr(db, source_id, shas):
    existing = {row[0] for row in db.execute("SELECT name FROM ocr_purge.sqlite_master")}
    for sha in shas:
        if "ocr_chunks" in existing:
            if "ocr_lexical" in existing:
                db.execute("""
                    DELETE FROM ocr_purge.ocr_lexical WHERE rowid IN (
                        SELECT id FROM ocr_purge.ocr_chunks WHERE source_id=? AND sha256=?
                    )
                """, (source_id, sha))
            db.execute("DELETE FROM ocr_purge.ocr_chunks WHERE source_id=? AND sha256=?", (source_id, sha))
        if "ocr_indexed_assets" in existing:
            db.execute("DELETE FROM ocr_purge.ocr_indexed_assets WHERE source_id=? AND sha256=?", (source_id, sha))


def _delete_rows(db, source_id, where, shas):
    tables = [row[0] for row in db.execute("SELECT name FROM main.sqlite_master WHERE type='table'")]
    bindings = (source_id, *shas)
    db.execute(f"""
        DELETE FROM manual_privacy_undo_entries WHERE history_id IN (
            SELECT id FROM manual_privacy_history WHERE source_id=? AND sha256 IN ({where})
        )
    """, bindings)
    db.execute(f"""
        DELETE FROM archive_history WHERE source_id=? AND item_id IN (
            SELECT id FROM archive_items WHERE source_id=? AND sha256 IN ({where})
        )
    """, (source_id, *bindings))
    db.execute(f"""
        DELETE FROM live_photo_pairs WHERE source_id=? AND
            (photo_sha256 IN ({where}) OR video_sha256 IN ({where}))
    """, (*bindings, *shas))
    clusters = []
    if "face_detections" in tables:
        clusters = [row[0] for row in db.execute(f"""
            SELECT DISTINCT cluster_id FROM face_detections WHERE source_id=? AND sha256 IN ({where})
            AND cluster_id IS NOT NULL
        """, bindings)]
    # Optional workers own additional tables with the same catalog content key.
    for name in tables:
        if name in {"assets", "trash_items", "asset_purge_ocr_pending"}:
            continue
        table = _quote(name)
        columns = {row[1] for row in db.execute(f"PRAGMA main.table_info({table})")}
        if {"source_id", "sha256"} <= columns:
            db.execute(f"DELETE FROM {table} WHERE source_id=? AND sha256 IN ({where})", bindings)
    for cluster_id in clusters:
        db.execute("""
            UPDATE face_clusters SET centroid=NULL,
                face_count=(SELECT count(*) FROM face_detections WHERE cluster_id=face_clusters.id),
                cover_face_id=(SELECT min(id) FROM face_detections WHERE cluster_id=face_clusters.id)
            WHERE id=? AND source_id=?
        """, (cluster_id, source_id))
        db.execute("DELETE FROM face_clusters WHERE id=? AND source_id=? AND face_count=0",
                   (cluster_id, source_id))
    db.execute(f"DELETE FROM assets WHERE source_id=? AND sha256 IN ({where})", bindings)
    db.execute(f"""
        DELETE FROM ignored_contents WHERE sha256 IN ({where})
        AND NOT EXISTS (SELECT 1 FROM assets WHERE assets.sha256=ignored_contents.sha256)
        AND NOT EXISTS (SELECT 1 FROM archive_items WHERE archive_items.sha256=ignored_contents.sha256)
    """, shas)


def _cache_paths(db, source_id, where, shas, preview, hq_root):
    root = Path(db.execute("SELECT linux_root FROM sources WHERE id=?", (source_id,)).fetchone()[0])
    sidecars = Path(str(root) + ".ocr")
    paths = []
    # Invalidate sheets for this library even if a second library shares the pixels.
    ids = [row[0] for row in db.execute(
        f"SELECT id FROM assets WHERE source_id=? AND sha256 IN ({where})", (source_id, *shas))]
    for shape in overview_tiles.SHEETS:
        for sheet in {i // overview_tiles.per_sheet(shape, "s") for i in ids}:
            for space in ("all", "safe", "mild", "private"):
                path = overview_tiles.sheet_path(Path("overview"), source_id, space, shape, "s", sheet)
                paths.extend([(preview, path, None), (preview, path.with_suffix(".sig"), None)])
    unshared = []
    for sha, relative in db.execute(f"""
        SELECT sha256, json_extract(result_json,'$.ocrSidecar.relativePath')
        FROM specialized_analysis WHERE source_id=? AND sha256 IN ({where})
        AND analysis_kind='text_safety_ocr' AND json_valid(result_json)
    """, (source_id, *shas)):
        if relative:
            paths.append((sidecars, relative, sha))
    for sha in shas:
        if db.execute("""
            SELECT 1 FROM assets WHERE source_id<>? AND sha256=?
            UNION ALL SELECT 1 FROM archive_items WHERE source_id<>? AND sha256=?
        """, (source_id, sha, source_id, sha)).fetchone():
            continue
        unshared.append(sha)
        if not db.execute("SELECT 1 FROM pattern_template_samples WHERE sha256=? LIMIT 1", (sha,)).fetchone():
            paths.append((preview, f"thumbs/{sha}.jpg", None))
        paths.append((preview, f"full-resolution-v2/{sha}.jpg", None))
        hq_path = hq_cache.hq_cache_path(sha, hq_root)
        paths.append((Path(hq_root), hq_path.relative_to(hq_root), None))
    return paths, unshared


def recover_ocr(store, index_path):
    """Replay the OCR half if a crash interrupted a multi-database commit."""
    index_path = Path(index_path).expanduser().resolve()
    if not index_path.is_file():
        return
    with closing(store.connect_readonly()) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='asset_purge_ocr_pending'").fetchone():
            return
        if not db.execute("SELECT 1 FROM asset_purge_ocr_pending WHERE index_path=?", (str(index_path),)).fetchone():
            return
    with closing(store.connect()) as db:
        db.execute("ATTACH DATABASE ? AS ocr_purge", (index_path.as_uri() + "?mode=rw",))
        with db:
            db.execute("BEGIN IMMEDIATE")
            rows = db.execute("""
                SELECT source_id, sha256 FROM asset_purge_ocr_pending WHERE index_path=?
            """, (str(index_path),)).fetchall()
            for source_id, sha in rows:
                _purge_ocr(db, source_id, [sha])
        # A second successful commit is necessary before removing the intent.
        with db:
            db.executemany("""
                DELETE FROM asset_purge_ocr_pending WHERE index_path=? AND source_id=? AND sha256=?
            """, [(str(index_path), source_id, sha) for source_id, sha in rows])


def purge(store, source_id, shas, *, index_path, preview, hq_root, clean_cache=False, tile_store=None, face_root=None):
    where = ",".join("?" for _ in shas)
    index_path = Path(index_path).expanduser().resolve()
    caches, unshared = [], []
    with closing(store.connect()) as db:
        has_index = index_path.is_file()
        if has_index:
            db.execute("ATTACH DATABASE ? AS ocr_purge", (index_path.as_uri() + "?mode=rw",))
        with db:
            db.execute("BEGIN IMMEDIATE")
            if clean_cache:
                caches, unshared = _cache_paths(db, source_id, where, shas, preview, hq_root)
                if face_root is not None:
                    for sha in unshared:
                        for crop in (face_root / sha[:2]).glob(f"{sha}_*.jpg"):
                            if crop.stem[len(sha)+1:].isdigit():
                                caches.append((face_root, crop.relative_to(face_root), None))
            source_roots = [Path(row[0]).resolve() for row in db.execute("SELECT linux_root FROM sources")]
            _delete_rows(db, source_id, where, shas)
            if has_index:
                db.execute(catalog_schema.PURGE)
                db.executemany("INSERT OR IGNORE INTO asset_purge_ocr_pending VALUES (?,?,?)",
                               [(str(index_path), source_id, sha) for sha in shas])
                _purge_ocr(db, source_id, shas)
        if has_index:
            with db:
                db.executemany("""
                    DELETE FROM asset_purge_ocr_pending WHERE index_path=? AND source_id=? AND sha256=?
                """, [(str(index_path), source_id, sha) for sha in shas])
    for module, path in ((semantic_index, store.database_path), (ocr_semantic_index, index_path)):
        with module._VECTOR_MATRIX_LOCK:
            for key in list(module._VECTOR_MATRIX_CACHE):
                if key[:2] == (str(path), source_id):
                    module._VECTOR_MATRIX_CACHE.pop(key, None)
    errors = []
    removed = 0
    if unshared and tile_store is not None:
        try:
            tile_store.forget(unshared)
        except (OSError, sqlite3.Error) as error:
            errors.append({"path": tile_store.path.name, "error": str(error)})
    for root, relative, sha in dict.fromkeys(caches):
        try:
            path = checked_path(root, relative)
            if any(overlaps(path, source) for source in source_roots):
                raise ValueError("派生缓存路径与图库重叠")
            if not path.is_file():
                continue
            if sha is not None and json.loads(path.read_text(encoding="utf-8")).get("sha256") != sha:
                continue
            path.unlink()
            removed += 1
        except (OSError, ValueError, AttributeError) as error:
            errors.append({"path": str(relative), "error": str(error)})
    return {"updated": len(shas), "removedCacheFiles": removed, "cacheErrors": errors}
