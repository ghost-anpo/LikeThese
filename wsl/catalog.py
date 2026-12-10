#!/usr/bin/env python3
"""Local SQLite catalog worker for image-library.

The worker runs inside WSL, opens source files read-only, and stores only hashes,
paths, classification candidates, and task state in a Linux-filesystem database.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import re
import sqlite3
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable


from multimodel_insights import space_filter_sql


SCHEMA_VERSION = 30
_PATTERN_TEMPLATES_SQL = """
CREATE TABLE IF NOT EXISTS pattern_templates (
    id INTEGER PRIMARY KEY,
    source_id INTEGER NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
    parent_id INTEGER REFERENCES pattern_templates(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    positive_shas_json TEXT NOT NULL DEFAULT '[]',
    negative_shas_json TEXT NOT NULL DEFAULT '[]',
    ocr_anchors_json TEXT NOT NULL DEFAULT '{}',
    threshold REAL NOT NULL DEFAULT 0.65 CHECK (threshold BETWEEN 0 AND 1),
    aspect_prior_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    transfer_destination_json TEXT
)
"""
_PATTERN_SAMPLES_SQL = """
CREATE TABLE IF NOT EXISTS pattern_template_samples (
    template_id INTEGER NOT NULL REFERENCES pattern_templates(id) ON DELETE CASCADE,
    sha256 TEXT NOT NULL,
    label TEXT NOT NULL CHECK (label IN ('positive', 'negative')),
    model_id TEXT NOT NULL,
    dim INTEGER NOT NULL,
    vector_f16 BLOB NOT NULL,
    ocr_terms_json TEXT NOT NULL,
    width INTEGER,
    height INTEGER,
    origin_source_id INTEGER NOT NULL,
    origin_relative_path TEXT,
    pinned_at TEXT NOT NULL,
    PRIMARY KEY(template_id, sha256)
)
"""
_PATTERN_REMOVALS_SQL = """
CREATE TABLE IF NOT EXISTS pattern_sample_removals (
    id INTEGER PRIMARY KEY,
    template_id INTEGER NOT NULL REFERENCES pattern_templates(id) ON DELETE CASCADE,
    positives_before_json TEXT NOT NULL,
    samples_json TEXT NOT NULL,
    sample_count INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    restored_at TEXT
)
"""
_PATTERN_INDEXES = (
    "CREATE INDEX IF NOT EXISTS pattern_source_parent ON pattern_templates(source_id, parent_id)",
    "CREATE INDEX IF NOT EXISTS pattern_sample_sha ON pattern_template_samples(sha256)",
)
_LIBRARY_TRANSFER_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS library_transfers (
        id TEXT PRIMARY KEY,
        from_source_id INTEGER NOT NULL,
        from_scope TEXT NOT NULL,
        to_source_id INTEGER NOT NULL,
        to_scope TEXT NOT NULL,
        placement TEXT NOT NULL CHECK (placement IN ('keep', 'flat')),
        conflict_mode TEXT NOT NULL CHECK (conflict_mode IN ('skip', 'suffix')),
        template_id INTEGER REFERENCES pattern_templates(id) ON DELETE SET NULL,
        threshold REAL,
        created_at TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('planned','running','stopped','done','reverted'))
    )""",
    """CREATE TABLE IF NOT EXISTS library_transfer_items (
        id INTEGER PRIMARY KEY,
        transfer_id TEXT NOT NULL REFERENCES library_transfers(id) ON DELETE CASCADE,
        sha256 TEXT NOT NULL,
        from_relative_path TEXT NOT NULL,
        to_relative_path TEXT NOT NULL,
        target_action TEXT NOT NULL CHECK (target_action IN ('reuse','copy','conflict')),
        status TEXT NOT NULL CHECK (status IN ('pending','placed','registered','carried','removed','done','failed','reverted')),
        trash_batch_id TEXT,
        error TEXT,
        score REAL,
        duplicate_count INTEGER NOT NULL,
        manual_conflicts INTEGER NOT NULL,
        carry_counts_json TEXT NOT NULL,
        publish_ready INTEGER NOT NULL DEFAULT 0,
        UNIQUE(transfer_id, sha256)
    )""",
    """CREATE TABLE IF NOT EXISTS transferred_contents (
        from_source_id INTEGER NOT NULL,
        sha256 TEXT NOT NULL,
        transfer_id TEXT NOT NULL REFERENCES library_transfers(id) ON DELETE CASCADE,
        PRIMARY KEY(from_source_id, sha256)
    )""",
    "CREATE INDEX IF NOT EXISTS library_transfers_source ON library_transfers(from_source_id, from_scope, created_at)",
)
MANUAL_PRIVACY_TAGS = ("private_self", "nsfw", "normal")
_MANUAL_PRIVACY_TABLES = {
    "manual_privacy_state": f"""
        source_id INTEGER NOT NULL REFERENCES sources(id),
        sha256 TEXT NOT NULL,
        tag TEXT NOT NULL CHECK (tag IN {MANUAL_PRIVACY_TAGS}),
        basis TEXT NOT NULL CHECK (basis IN ('manual')),
        updated_at TEXT NOT NULL,
        PRIMARY KEY(source_id, sha256)
    """,
    "manual_privacy_history": f"""
        id INTEGER PRIMARY KEY,
        source_id INTEGER NOT NULL REFERENCES sources(id),
        sha256 TEXT NOT NULL,
        action TEXT NOT NULL CHECK (action IN {tuple(f"set_{tag}" for tag in MANUAL_PRIVACY_TAGS) + ("cleared",)}),
        before_json TEXT,
        after_json TEXT,
        created_at TEXT NOT NULL
    """,
}
CLASSIFICATION_SCHEMA_VERSION = 3
DEFAULT_PREPROCESSING_VERSION = 1
HEIF_PREPROCESSING_VERSION = 2
MAIN_CATEGORIES = ("photo", "artwork", "screenshot", "game", "meme", "document", "figure", "other")
PRIMARY_COLOR_BUCKETS = ("red", "orange", "yellow", "green", "cyan", "blue", "purple", "pink", "bw")
MAIN_CATEGORY_LABELS = {
    "photo": "照片",
    "artwork": "绘画",
    "screenshot": "截图",
    "game": "游戏",
    "meme": "表情包/Meme",
    "document": "文档",
    "figure": "人体参考",
    "other": "其他",
}
ORGANIZATION_STATUSES = ("pending", "done", "deferred")
ORGANIZATION_STATUS_LABELS = {"pending": "待整理", "done": "已处理", "deferred": "暂缓"}
CLASSIFICATION_SCOPES = ("uncategorized", "categorized", "all")
CLASSIFICATION_SCOPE_LABELS = {
    "uncategorized": "未分类",
    "categorized": "已分类",
    "all": "全部",
}
ORGANIZATION_ACTIONS = ("categorize_complete", "complete", "defer", "reopen")
ORGANIZATION_HISTORY_ACTIONS = (*ORGANIZATION_ACTIONS, "undo")
CONTENT_TYPE_TO_MAIN_CATEGORY = {
    "photo": "photo",
    "artwork": "artwork",
    "screenshot": "screenshot",
    "document": "document",
}
ARCHIVE_CATEGORY_TO_MAIN_CATEGORY = {
    "artwork": "artwork",
    "figure": "figure",
    "screenshot": "screenshot",
    "document": "document",
    "meme": "表情包/Meme",
    "other": "other",
}
HEIF_EXTENSIONS = {".heic", ".heif"}
IMAGE_EXTENSIONS = {
    ".avif", ".bmp", ".gif", ".heic", ".heif", ".jpe", ".jpeg", ".jpg",
    ".png", ".tif", ".tiff", ".webp",
}
SUPPORTED_VISION_EXTENSIONS = IMAGE_EXTENSIONS
CLASSIFICATION_COPY_COLUMNS = (
    "classification_status", "classification_schema_version", "preprocessing_version", "model",
    "model_version", "content_type", "capture_type", "visual_medium", "artwork_presence",
    "purpose_tags_json", "subject_tags_json", "scene_tags_json",
    "document_tags_json", "ui_tags_json", "privacy_signals_json",
    "quality_tags_json", "artwork_tags_json", "sensitivity", "metadata_status",
    "content_confidence", "sensitivity_confidence", "real_person", "is_meme",
    "meme_confidence", "face_candidate", "artwork_candidate", "review_required",
    "summary", "signals_json", "classified_at", "classification_error",
)


def required_preprocessing_version(extension: str) -> int:
    if extension.lower() in HEIF_EXTENSIONS:
        return HEIF_PREPROCESSING_VERSION
    return DEFAULT_PREPROCESSING_VERSION


def sqlite_limit(limit: int) -> int:
    """Use SQLite's unlimited sentinel when no representable row can exceed the cap."""
    return limit if 0 < limit <= sys.maxsize else -1


def load_ingest_selection(connection: sqlite3.Connection, selection: Path) -> None:
    """Share one bounded set of content keys across the ingest workers."""
    connection.execute("CREATE TEMP TABLE ingest_selection(sha256 TEXT PRIMARY KEY) WITHOUT ROWID")
    connection.execute(
        "INSERT INTO ingest_selection SELECT value FROM json_each(?)",
        (selection.read_text(encoding="utf-8"),),
    )
    connection.commit()


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def emit(payload: dict[str, Any]) -> None:
    print(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))


def resolve_database(raw_path: str) -> Path:
    path = Path(raw_path).expanduser().resolve()
    if not path.is_absolute():
        raise ValueError("catalog database path must be absolute")
    if path == Path("/") or str(path).startswith("/mnt/"):
        raise ValueError("catalog database must stay on the WSL Linux filesystem, not /mnt")
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def connect_database(raw_path: str, *, ocr_index_path=None) -> tuple[sqlite3.Connection, Path]:
    path = resolve_database(raw_path)
    if os.environ.get("IMAGE_LIBRARY_REVIEW_SUB_SCOPE") and str(path) == os.environ.get("IMAGE_LIBRARY_REVIEW_CATALOG"):
        from library_scope import worker_connection

        return worker_connection(path), path
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA journal_mode = WAL")
    connection.execute("PRAGMA synchronous = FULL")
    connection.execute("PRAGMA cache_size = -32768")
    connection.execute("PRAGMA temp_store = MEMORY")
    connection.execute("PRAGMA mmap_size = 268435456")
    current_version = int(connection.execute("PRAGMA user_version").fetchone()[0])
    if 0 < current_version < SCHEMA_VERSION:
        timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        backup_path = path.with_name(
            f"{path.stem}.schema-v{current_version}-backup-{timestamp}{path.suffix}"
        )
        backup_connection = sqlite3.connect(backup_path)
        try:
            connection.backup(backup_connection)
        finally:
            backup_connection.close()
    initialize_schema(connection, ocr_index_path=ocr_index_path)
    ensure_face_cluster_preferences(connection)
    ensure_performance_indexes(connection)
    invalidate_stale_classifications(connection)
    return connection, path


def ensure_face_cluster_preferences(connection: sqlite3.Connection) -> None:
    columns = ("is_pinned", "is_hidden")
    existing = {row[1] for row in connection.execute("PRAGMA table_info(face_clusters)")}
    if not existing or all(column in existing for column in columns):
        return
    with connection:
        connection.execute("BEGIN IMMEDIATE")
        existing = {row[1] for row in connection.execute("PRAGMA table_info(face_clusters)")}
        for column in columns:
            if column not in existing:
                connection.execute(f"ALTER TABLE face_clusters ADD COLUMN {column} INTEGER NOT NULL DEFAULT 0")


def ensure_performance_indexes(connection: sqlite3.Connection) -> None:
    """Create composite read indexes idempotently for 10k+ library responsiveness."""
    statements = (
        "CREATE INDEX IF NOT EXISTS assets_source_state_sha256_idx ON assets(source_id, state, sha256)",
        "CREATE INDEX IF NOT EXISTS asset_metadata_source_sha_taken_idx ON asset_metadata(source_id, sha256, taken_at)",
        "CREATE INDEX IF NOT EXISTS asset_colors_source_color_sha_idx ON asset_colors(source_id, primary_color, sha256)",
        "CREATE INDEX IF NOT EXISTS specialized_analysis_source_sha_kind_idx ON specialized_analysis(source_id, sha256, analysis_kind, status)",
    )
    for sql in statements:
        try:
            connection.execute(sql)
        except sqlite3.OperationalError:
            pass
    connection.commit()


NSFW_LEVEL_SCOPES = (
    "", "sfw", "nsfw", "safe", "low", "suggestive", "moderate", "explicit", "nsfw_high", "unscored",
)


def normalize_nsfw_level(value: Any) -> str:
    level = str(value or "").strip().lower()
    if level not in NSFW_LEVEL_SCOPES:
        raise ValueError("未知 NSFW 安全分级")
    return level


def nsfw_level_condition(level: str, alias: str = "a") -> str:
    """Return a SQL predicate matching Marqo NSFW score tiers for table alias."""
    normalized = normalize_nsfw_level(level)
    if not normalized:
        return ""
    base = (
        f"SELECT 1 FROM specialized_analysis sa_nsfw "
        f"WHERE sa_nsfw.source_id = {alias}.source_id AND sa_nsfw.sha256 = {alias}.sha256 "
        f"AND sa_nsfw.analysis_kind = 'nsfw_image_classifier' AND sa_nsfw.status = 'succeeded'"
    )
    score = "CAST(json_extract(sa_nsfw.result_json, '$.nsfwScore') AS REAL)"
    if normalized == "unscored":
        return f"NOT EXISTS ({base})"
    ranges = {
        "sfw": f"{score} < 0.50",
        "nsfw": f"{score} >= 0.50",
        "safe": f"{score} < 0.20",
        "low": f"{score} >= 0.20 AND {score} < 0.50",
        "suggestive": f"{score} >= 0.50 AND {score} < 0.75",
        "moderate": f"{score} >= 0.75 AND {score} < 0.90",
        "explicit": f"{score} >= 0.90",
        "nsfw_high": f"{score} >= 0.75",
    }
    return f"EXISTS ({base} AND {ranges[normalized]})"


_ORGANIZATION_STATE_SQL = """
CREATE TABLE IF NOT EXISTS {table} (
    source_id INTEGER NOT NULL REFERENCES sources(id),
    sha256 TEXT NOT NULL,
    category TEXT CHECK (
        category IS NULL OR category IN
        ({categories})
    ),
    status TEXT NOT NULL CHECK (status IN ('pending', 'done', 'deferred')),
    basis TEXT CHECK (basis IS NULL OR basis IN ('manual', 'accepted_model')),
    note TEXT,
    updated_at TEXT NOT NULL,
    PRIMARY KEY(source_id, sha256)
)
"""
_MAIN_CATEGORY_VALUES_SQL = ", ".join(repr(category) for category in MAIN_CATEGORIES)


def initialize_schema(connection: sqlite3.Connection, *, ocr_index_path=None) -> None:
    current_version = int(connection.execute("PRAGMA user_version").fetchone()[0])
    if current_version == 1:
        migrate_schema_v1_to_v2(connection)
        current_version = 2
    if current_version == 2:
        migrate_schema_v2_to_v3(connection)
        current_version = 3
    if current_version == 3:
        migrate_schema_v3_to_v4(connection)
        current_version = 4
    if current_version == 4:
        migrate_schema_v4_to_v5(connection)
        current_version = 5
    if current_version == 5:
        migrate_schema_v5_to_v6(connection)
        current_version = 6
    if current_version == 6:
        migrate_schema_v6_to_v7(connection)
        current_version = 7
    if current_version == 7:
        migrate_schema_v7_to_v8(connection)
        current_version = 8
    if current_version == 8:
        migrate_schema_v8_to_v9(connection)
        current_version = 9
    if current_version == 9:
        migrate_schema_v9_to_v10(connection)
        current_version = 10
    if current_version == 10:
        migrate_schema_v10_to_v11(connection)
        current_version = 11
    if current_version == 11:
        migrate_schema_v11_to_v12(connection)
        current_version = 12
    if current_version == 12:
        migrate_schema_v12_to_v13(connection)
        current_version = 13
    if current_version == 13:
        migrate_schema_v13_to_v14(connection)
        current_version = 14
    if current_version == 14:
        migrate_schema_v14_to_v15(connection)
        current_version = 15
    if current_version == 15:
        migrate_schema_v15_to_v16(connection)
        current_version = 16
    if current_version == 16:
        migrate_schema_v16_to_v17(connection)
        current_version = 17
    if current_version == 17:
        migrate_schema_v17_to_v18(connection)
        current_version = 18
    if current_version == 18:
        migrate_schema_v18_to_v19(connection)
        current_version = 19
    if current_version == 19:
        migrate_schema_v19_to_v20(connection)
        current_version = 20
    if current_version == 20:
        migrate_schema_v20_to_v21(connection)
        current_version = 21
    if current_version == 21:
        migrate_schema_v21_to_v22(connection)
        current_version = 22
    if current_version == 22:
        migrate_schema_v22_to_v23(connection)
        current_version = 23
    if current_version == 23:
        migrate_schema_v23_to_v24(connection)
        current_version = 24
    if current_version == 24:
        migrate_schema_v24_to_v25(connection, ocr_index_path)
        current_version = 25
    if current_version == 25:
        with connection:
            connection.execute("BEGIN IMMEDIATE")
            if connection.execute("PRAGMA user_version").fetchone()[0] == 25:
                _create_transfer_tables(connection)
                connection.execute("PRAGMA user_version = 26")
        current_version = 26
    if current_version == 26:
        with connection:
            connection.execute("BEGIN IMMEDIATE")
            if connection.execute("PRAGMA user_version").fetchone()[0] == 26:
                columns = {row[1] for row in connection.execute("PRAGMA table_info(pattern_templates)")}
                if "transfer_destination_json" not in columns:
                    connection.execute("ALTER TABLE pattern_templates ADD COLUMN transfer_destination_json TEXT")
                connection.execute("PRAGMA user_version = 27")
        current_version = 27
    if current_version not in (0, 27, 28, 29, SCHEMA_VERSION):
        raise RuntimeError(
            f"unsupported catalog schema {current_version}; expected {SCHEMA_VERSION}"
        )

    organization_state_sql = _ORGANIZATION_STATE_SQL.format(
        table="organization_state", categories=_MAIN_CATEGORY_VALUES_SQL,
    )
    connection.executescript(
        f"""
        CREATE TABLE IF NOT EXISTS sources (
            id INTEGER PRIMARY KEY,
            identity TEXT NOT NULL UNIQUE,
            linux_root TEXT NOT NULL,
            created_at TEXT NOT NULL,
            last_scan_at TEXT
        );

        CREATE TABLE IF NOT EXISTS scan_runs (
            id INTEGER PRIMARY KEY,
            source_id INTEGER NOT NULL REFERENCES sources(id),
            started_at TEXT NOT NULL,
            completed_at TEXT,
            status TEXT NOT NULL CHECK (status IN ('running', 'complete', 'error')),
            file_count INTEGER NOT NULL DEFAULT 0,
            new_count INTEGER NOT NULL DEFAULT 0,
            changed_count INTEGER NOT NULL DEFAULT 0,
            unchanged_count INTEGER NOT NULL DEFAULT 0,
            missing_count INTEGER NOT NULL DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS assets (
            id INTEGER PRIMARY KEY,
            source_id INTEGER NOT NULL REFERENCES sources(id),
            relative_path TEXT NOT NULL,
            size_bytes INTEGER NOT NULL,
            mtime_ns INTEGER NOT NULL,
            sha256 TEXT NOT NULL,
            extension TEXT NOT NULL,
            media_kind TEXT NOT NULL CHECK (media_kind IN ('image', 'other')),
            classifier_supported INTEGER NOT NULL CHECK (classifier_supported IN (0, 1)),
            state TEXT NOT NULL CHECK (state IN ('active', 'missing', 'trashed')),
            first_seen_at TEXT NOT NULL,
            last_seen_at TEXT NOT NULL,
            last_seen_run_id INTEGER NOT NULL REFERENCES scan_runs(id),
            classification_status TEXT NOT NULL CHECK (
                classification_status IN ('pending', 'classified', 'error', 'unsupported')
            ),
            classification_schema_version INTEGER NOT NULL DEFAULT 0,
            preprocessing_version INTEGER NOT NULL DEFAULT 0,
            model TEXT,
            model_version TEXT,
            content_type TEXT,
            capture_type TEXT,
            visual_medium TEXT,
            artwork_presence TEXT CHECK (
                artwork_presence IN ('dominant', 'embedded', 'absent', 'unknown')
            ),
            purpose_tags_json TEXT,
            subject_tags_json TEXT,
            scene_tags_json TEXT,
            document_tags_json TEXT,
            ui_tags_json TEXT,
            privacy_signals_json TEXT,
            quality_tags_json TEXT,
            artwork_tags_json TEXT,
            sensitivity TEXT,
            metadata_status TEXT,
            content_confidence REAL,
            sensitivity_confidence REAL,
            real_person TEXT,
            is_meme INTEGER CHECK (is_meme IN (0, 1)),
            meme_confidence REAL,
            face_candidate INTEGER CHECK (face_candidate IN (0, 1)),
            artwork_candidate INTEGER CHECK (artwork_candidate IN (0, 1)),
            review_required INTEGER CHECK (review_required IN (0, 1)),
            summary TEXT,
            signals_json TEXT,
            classified_at TEXT,
            classification_error TEXT,
            UNIQUE(source_id, relative_path)
        );

        CREATE INDEX IF NOT EXISTS assets_source_state_idx
            ON assets(source_id, state, classification_status, relative_path);
        CREATE INDEX IF NOT EXISTS assets_sha256_idx ON assets(sha256);
        CREATE INDEX IF NOT EXISTS assets_content_idx
            ON assets(source_id, content_type, sensitivity, review_required);

        CREATE TABLE IF NOT EXISTS smart_collections (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            query_text TEXT NOT NULL,
            min_score REAL NOT NULL DEFAULT 0.08,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(source_id, name)
        );

        CREATE TABLE IF NOT EXISTS asset_embeddings (
            source_id INTEGER NOT NULL,
            sha256 TEXT NOT NULL,
            model_id TEXT NOT NULL,
            dim INTEGER NOT NULL,
            vector_f16 BLOB NOT NULL,
            indexed_at TEXT NOT NULL,
            PRIMARY KEY (source_id, sha256, model_id)
        );
        CREATE INDEX IF NOT EXISTS idx_asset_embeddings_source_model
            ON asset_embeddings(source_id, model_id);
        CREATE INDEX IF NOT EXISTS idx_asset_embeddings_source_model_indexed_at
            ON asset_embeddings(source_id, model_id, indexed_at);

        CREATE TABLE IF NOT EXISTS asset_ocr_text (
            source_id INTEGER NOT NULL,
            sha256 TEXT NOT NULL,
            full_text TEXT NOT NULL,
            text_len INTEGER NOT NULL,
            engine TEXT NOT NULL,
            indexed_at TEXT NOT NULL,
            PRIMARY KEY (source_id, sha256)
        );

        CREATE TABLE IF NOT EXISTS asset_colors (
            source_id INTEGER NOT NULL,
            sha256 TEXT NOT NULL,
            primary_color TEXT NOT NULL,
            palette_json TEXT NOT NULL,
            indexed_at TEXT NOT NULL,
            PRIMARY KEY (source_id, sha256)
        );

        CREATE TABLE IF NOT EXISTS review_state (
            source_id INTEGER NOT NULL REFERENCES sources(id),
            sha256 TEXT NOT NULL,
            status TEXT NOT NULL CHECK (status IN ('approved', 'corrected', 'deferred')),
            standard_json TEXT,
            note TEXT,
            updated_at TEXT NOT NULL,
            PRIMARY KEY(source_id, sha256)
        );

        CREATE TABLE IF NOT EXISTS review_history (
            id INTEGER PRIMARY KEY,
            source_id INTEGER NOT NULL REFERENCES sources(id),
            sha256 TEXT NOT NULL,
            action TEXT NOT NULL CHECK (action IN ('approved', 'corrected', 'deferred', 'reopened')),
            before_json TEXT,
            after_json TEXT,
            note TEXT,
            created_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS review_state_source_status_idx
            ON review_state(source_id, status, updated_at);
        CREATE INDEX IF NOT EXISTS review_history_source_sha_idx
            ON review_history(source_id, sha256, id);

        CREATE TABLE IF NOT EXISTS manual_artwork_state (
            source_id INTEGER NOT NULL REFERENCES sources(id),
            sha256 TEXT NOT NULL,
            decision TEXT NOT NULL CHECK (decision IN ('artwork', 'not_artwork')),
            basis TEXT NOT NULL CHECK (basis IN ('manual', 'accepted_general_model')),
            definition_version INTEGER NOT NULL,
            source_model TEXT,
            source_model_version TEXT,
            updated_at TEXT NOT NULL,
            PRIMARY KEY(source_id, sha256)
        );

        CREATE TABLE IF NOT EXISTS manual_artwork_history (
            id INTEGER PRIMARY KEY,
            source_id INTEGER NOT NULL REFERENCES sources(id),
            sha256 TEXT NOT NULL,
            action TEXT NOT NULL CHECK (
                action IN ('set_artwork', 'set_not_artwork', 'accept_model', 'cleared')
            ),
            before_json TEXT,
            after_json TEXT,
            created_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS manual_artwork_state_source_decision_idx
            ON manual_artwork_state(source_id, decision, updated_at);
        CREATE INDEX IF NOT EXISTS manual_artwork_history_source_sha_idx
            ON manual_artwork_history(source_id, sha256, id);

        CREATE TABLE IF NOT EXISTS specialized_analysis (
            id INTEGER PRIMARY KEY,
            source_id INTEGER NOT NULL REFERENCES sources(id),
            sha256 TEXT NOT NULL,
            model_id TEXT NOT NULL,
            model_revision TEXT NOT NULL,
            preprocessing_version INTEGER NOT NULL,
            provider TEXT NOT NULL,
            status TEXT NOT NULL CHECK (status IN ('succeeded', 'error')),
            rating TEXT,
            rating_scores_json TEXT,
            general_tags_json TEXT,
            character_tags_json TEXT,
            thresholds_json TEXT,
            label_data_sha256 TEXT,
            analyzed_at TEXT NOT NULL,
            error TEXT,
            analysis_kind TEXT NOT NULL DEFAULT 'wd_tagger',
            result_schema_version INTEGER NOT NULL DEFAULT 1,
            result_json TEXT,
            artifact_versions_json TEXT,
            UNIQUE(source_id, sha256, model_id, model_revision, preprocessing_version)
        );

        CREATE INDEX IF NOT EXISTS specialized_analysis_source_sha_idx
            ON specialized_analysis(source_id, sha256, analyzed_at DESC);

        CREATE TABLE IF NOT EXISTS model_profiles (
            profile_key TEXT PRIMARY KEY,
            analysis_kind TEXT NOT NULL,
            model_id TEXT NOT NULL,
            model_revision TEXT NOT NULL,
            preprocessing_version INTEGER NOT NULL,
            result_schema_version INTEGER NOT NULL,
            profile_json TEXT NOT NULL,
            enabled INTEGER NOT NULL CHECK (enabled IN (0, 1)),
            registered_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS model_profiles_kind_enabled_idx
            ON model_profiles(analysis_kind, enabled, registered_at DESC);

        CREATE TABLE IF NOT EXISTS analysis_run_history (
            id INTEGER PRIMARY KEY,
            source_id INTEGER NOT NULL REFERENCES sources(id),
            sha256 TEXT NOT NULL,
            profile_key TEXT NOT NULL,
            status TEXT NOT NULL CHECK (status IN ('succeeded', 'error')),
            provider TEXT NOT NULL,
            result_json TEXT,
            error TEXT,
            analyzed_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS analysis_run_history_source_sha_idx
            ON analysis_run_history(source_id, sha256, profile_key, analyzed_at DESC);

        CREATE TABLE IF NOT EXISTS asset_metadata (
            source_id INTEGER NOT NULL REFERENCES sources(id),
            sha256 TEXT NOT NULL,
            status TEXT NOT NULL CHECK (status IN ('ok', 'unsupported', 'error')),
            extractor_version INTEGER NOT NULL,
            taken_at TEXT,
            camera_make TEXT,
            camera_model TEXT,
            lens_model TEXT,
            software TEXT,
            orientation INTEGER,
            width INTEGER,
            height INTEGER,
            focal_length REAL,
            f_number REAL,
            exposure_time REAL,
            iso INTEGER,
            gps_lat REAL,
            gps_lon REAL,
            gps_alt REAL,
            country_code TEXT,
            country_name TEXT,
            admin1 TEXT,
            city TEXT,
            location_label TEXT,
            duration_seconds REAL,
            source_app TEXT,
            error TEXT,
            extracted_at TEXT NOT NULL,
            PRIMARY KEY(source_id, sha256)
        );

        CREATE INDEX IF NOT EXISTS asset_metadata_source_status_idx
            ON asset_metadata(source_id, status, extracted_at);

        CREATE INDEX IF NOT EXISTS asset_metadata_location_idx
            ON asset_metadata(source_id, country_code, admin1, city);

        CREATE INDEX IF NOT EXISTS asset_metadata_source_app_idx
            ON asset_metadata(source_id, source_app);

        CREATE TABLE IF NOT EXISTS live_photo_pairs (
            source_id INTEGER NOT NULL REFERENCES sources(id),
            photo_sha256 TEXT NOT NULL,
            video_sha256 TEXT NOT NULL,
            paired_at TEXT NOT NULL,
            PRIMARY KEY(source_id, photo_sha256)
        );

        CREATE INDEX IF NOT EXISTS live_photo_pairs_video_idx
            ON live_photo_pairs(source_id, video_sha256);

        CREATE TABLE IF NOT EXISTS perceptual_hashes (
            source_id INTEGER NOT NULL REFERENCES sources(id),
            sha256 TEXT NOT NULL,
            algorithm TEXT NOT NULL,
            hash_bits INTEGER NOT NULL,
            hash_hex TEXT NOT NULL,
            computed_at TEXT NOT NULL,
            PRIMARY KEY(source_id, sha256, algorithm)
        );

        CREATE INDEX IF NOT EXISTS perceptual_hashes_source_algorithm_idx
            ON perceptual_hashes(source_id, algorithm);

        CREATE TABLE IF NOT EXISTS archive_batches (
            id INTEGER PRIMARY KEY,
            source_id INTEGER NOT NULL REFERENCES sources(id),
            name TEXT NOT NULL,
            category TEXT NOT NULL DEFAULT 'artwork',
            archive_root TEXT NOT NULL,
            archive_root_display TEXT,
            status TEXT NOT NULL CHECK (
                status IN ('draft', 'executing', 'completed', 'failed', 'restored')
            ) DEFAULT 'draft',
            note TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            executed_at TEXT,
            UNIQUE(source_id, archive_root, name)
        );

        CREATE TABLE IF NOT EXISTS archive_items (
            id INTEGER PRIMARY KEY,
            batch_id INTEGER NOT NULL REFERENCES archive_batches(id),
            source_id INTEGER NOT NULL REFERENCES sources(id),
            sha256 TEXT NOT NULL,
            original_relative_path TEXT NOT NULL,
            size_bytes INTEGER,
            state TEXT NOT NULL CHECK (
                state IN ('pending', 'archived', 'restored', 'failed')
            ) DEFAULT 'pending',
            error TEXT,
            archived_at TEXT,
            restored_at TEXT,
            UNIQUE(batch_id, sha256, original_relative_path)
        );

        CREATE INDEX IF NOT EXISTS archive_items_batch_state_idx
            ON archive_items(batch_id, state, id);

        CREATE TABLE IF NOT EXISTS archive_history (
            id INTEGER PRIMARY KEY,
            source_id INTEGER NOT NULL REFERENCES sources(id),
            batch_id INTEGER NOT NULL,
            item_id INTEGER,
            action TEXT NOT NULL,
            detail_json TEXT,
            created_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS archive_history_batch_idx
            ON archive_history(batch_id, id);

        CREATE TABLE IF NOT EXISTS ignored_contents (
            sha256 TEXT PRIMARY KEY,
            reason TEXT NOT NULL,
            batch_id INTEGER,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS manual_privacy_state ({_MANUAL_PRIVACY_TABLES["manual_privacy_state"]});
        CREATE TABLE IF NOT EXISTS manual_privacy_history ({_MANUAL_PRIVACY_TABLES["manual_privacy_history"]});

        CREATE INDEX IF NOT EXISTS manual_privacy_history_source_sha_idx
            ON manual_privacy_history(source_id, sha256, id);

        CREATE TABLE IF NOT EXISTS manual_privacy_undo_entries (
            history_id INTEGER PRIMARY KEY
        );

        {organization_state_sql};

        CREATE TABLE IF NOT EXISTS organization_history (
            id INTEGER PRIMARY KEY,
            source_id INTEGER NOT NULL REFERENCES sources(id),
            sha256 TEXT NOT NULL,
            action TEXT NOT NULL CHECK (
                action IN ('categorize_complete', 'complete', 'defer', 'reopen', 'undo')
            ),
            before_json TEXT,
            after_json TEXT,
            created_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS organization_history_source_sha_idx
            ON organization_history(source_id, sha256, id);

        CREATE TABLE IF NOT EXISTS memory_notes (
            source_id INTEGER NOT NULL REFERENCES sources(id),
            sha256 TEXT NOT NULL,
            note TEXT NOT NULL,
            revision INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY(source_id, sha256)
        );
        """
    )
    upgrade_manual_privacy_constraints(connection)
    if current_version == 0:
        _create_pattern_tables(connection)
        _create_transfer_tables(connection)
    if current_version in (0, 27, 28):
        with connection:
            connection.execute("BEGIN IMMEDIATE")
            installed_version = connection.execute("PRAGMA user_version").fetchone()[0]
            if installed_version < 29:
                if installed_version == 28:
                    _upgrade_pattern_manual_versions(connection)
                _create_pattern_versions(connection)
                connection.execute("PRAGMA user_version = 29")
    if current_version in (0, 27, 28, 29):
        with connection:
            connection.execute("BEGIN IMMEDIATE")
            if connection.execute("PRAGMA user_version").fetchone()[0] == 29:
                connection.execute(_PATTERN_REMOVALS_SQL)
                connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")


def upgrade_manual_privacy_constraints(connection: sqlite3.Connection) -> None:
    """Expand privacy constraints for catalogs already at the current schema version."""
    def outdated_tables() -> list[str]:
        return [
            table for table, sql in connection.execute(
                "SELECT name, sql FROM sqlite_master WHERE type = 'table' "
                "AND name IN ('manual_privacy_state', 'manual_privacy_history')"
            )
            if ("'nsfw'" if table == "manual_privacy_state" else "'set_nsfw'") not in sql
        ]

    if not outdated_tables():
        return
    connection.execute("BEGIN IMMEDIATE")
    with connection:
        for table in outdated_tables():
            schema_objects = connection.execute(
                "SELECT sql FROM sqlite_master WHERE tbl_name = ? "
                "AND type IN ('index', 'trigger') AND sql IS NOT NULL", (table,),
            ).fetchall()
            replacement = f"{table}_upgrade"
            connection.execute(f"CREATE TABLE {replacement} ({_MANUAL_PRIVACY_TABLES[table]})")
            connection.execute(f"INSERT INTO {replacement} SELECT * FROM {table}")
            connection.execute(f"DROP TABLE {table}")
            connection.execute(f"ALTER TABLE {replacement} RENAME TO {table}")
            for (sql,) in schema_objects:
                connection.execute(sql)


def migrate_schema_v1_to_v2(connection: sqlite3.Connection) -> None:
    columns = {
        str(row[1]) for row in connection.execute("PRAGMA table_info(assets)").fetchall()
    }
    additions = {
        "classification_schema_version": "INTEGER NOT NULL DEFAULT 0",
        "capture_type": "TEXT",
        "visual_medium": "TEXT",
        "purpose_tags_json": "TEXT",
        "subject_tags_json": "TEXT",
    }
    connection.execute("BEGIN IMMEDIATE")
    try:
        for name, declaration in additions.items():
            if name not in columns:
                connection.execute(f"ALTER TABLE assets ADD COLUMN {name} {declaration}")
        connection.execute(
            """
            UPDATE assets SET classification_status = 'pending',
                classification_schema_version = 0, classification_error = NULL
            WHERE classifier_supported = 1 AND state = 'active'
            """
        )
        connection.execute("PRAGMA user_version = 2")
        connection.commit()
    except Exception:
        connection.rollback()
        raise


def migrate_schema_v2_to_v3(connection: sqlite3.Connection) -> None:
    columns = {
        str(row[1]) for row in connection.execute("PRAGMA table_info(assets)").fetchall()
    }
    connection.execute("BEGIN IMMEDIATE")
    try:
        if "preprocessing_version" not in columns:
            connection.execute(
                "ALTER TABLE assets ADD COLUMN preprocessing_version INTEGER NOT NULL DEFAULT 0"
            )
        connection.execute(
            """
            UPDATE assets SET preprocessing_version = ?
            WHERE extension NOT IN ('.heic', '.heif')
            """,
            (DEFAULT_PREPROCESSING_VERSION,),
        )
        connection.execute("PRAGMA user_version = 3")
        connection.commit()
    except Exception:
        connection.rollback()
        raise


def migrate_schema_v3_to_v4(connection: sqlite3.Connection) -> None:
    columns = {
        str(row[1]) for row in connection.execute("PRAGMA table_info(assets)").fetchall()
    }
    additions = {
        "scene_tags_json": "TEXT",
        "document_tags_json": "TEXT",
        "ui_tags_json": "TEXT",
        "privacy_signals_json": "TEXT",
        "quality_tags_json": "TEXT",
        "artwork_tags_json": "TEXT",
    }
    connection.execute("BEGIN IMMEDIATE")
    try:
        for name, declaration in additions.items():
            if name not in columns:
                connection.execute(f"ALTER TABLE assets ADD COLUMN {name} {declaration}")
        connection.execute("PRAGMA user_version = 4")
        connection.commit()
    except Exception:
        connection.rollback()
        raise


def migrate_schema_v4_to_v5(connection: sqlite3.Connection) -> None:
    connection.execute("BEGIN IMMEDIATE")
    try:
        statements = (
            """CREATE TABLE IF NOT EXISTS review_state (
                source_id INTEGER NOT NULL REFERENCES sources(id),
                sha256 TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN ('approved', 'corrected', 'deferred')),
                standard_json TEXT,
                note TEXT,
                updated_at TEXT NOT NULL,
                PRIMARY KEY(source_id, sha256)
            )""",
            """CREATE TABLE IF NOT EXISTS review_history (
                id INTEGER PRIMARY KEY,
                source_id INTEGER NOT NULL REFERENCES sources(id),
                sha256 TEXT NOT NULL,
                action TEXT NOT NULL CHECK (action IN ('approved', 'corrected', 'deferred', 'reopened')),
                before_json TEXT,
                after_json TEXT,
                note TEXT,
                created_at TEXT NOT NULL
            )""",
            """CREATE INDEX IF NOT EXISTS review_state_source_status_idx
                ON review_state(source_id, status, updated_at)""",
            """CREATE INDEX IF NOT EXISTS review_history_source_sha_idx
                ON review_history(source_id, sha256, id)""",
        )
        for statement in statements:
            connection.execute(statement)
        connection.execute("PRAGMA user_version = 5")
        connection.commit()
        connection.execute("PRAGMA optimize")
    except Exception:
        connection.rollback()
        raise


def migrate_schema_v5_to_v6(connection: sqlite3.Connection) -> None:
    connection.execute("BEGIN IMMEDIATE")
    try:
        connection.execute(
            """CREATE TABLE IF NOT EXISTS specialized_analysis (
                id INTEGER PRIMARY KEY,
                source_id INTEGER NOT NULL REFERENCES sources(id),
                sha256 TEXT NOT NULL,
                model_id TEXT NOT NULL,
                model_revision TEXT NOT NULL,
                preprocessing_version INTEGER NOT NULL,
                provider TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN ('succeeded', 'error')),
                rating TEXT,
                rating_scores_json TEXT,
                general_tags_json TEXT,
                character_tags_json TEXT,
                thresholds_json TEXT,
                label_data_sha256 TEXT,
                analyzed_at TEXT NOT NULL,
                error TEXT,
                UNIQUE(source_id, sha256, model_id, model_revision, preprocessing_version)
            )"""
        )
        connection.execute(
            """CREATE INDEX IF NOT EXISTS specialized_analysis_source_sha_idx
                ON specialized_analysis(source_id, sha256, analyzed_at DESC)"""
        )
        connection.execute("PRAGMA user_version = 6")
        connection.commit()
        connection.execute("PRAGMA optimize")
    except Exception:
        connection.rollback()
        raise


def migrate_schema_v6_to_v7(connection: sqlite3.Connection) -> None:
    columns = {
        str(row[1]) for row in connection.execute("PRAGMA table_info(specialized_analysis)").fetchall()
    }
    additions = {
        "analysis_kind": "TEXT NOT NULL DEFAULT 'wd_tagger'",
        "result_schema_version": "INTEGER NOT NULL DEFAULT 1",
        "result_json": "TEXT",
        "artifact_versions_json": "TEXT",
    }
    connection.execute("BEGIN IMMEDIATE")
    try:
        for name, declaration in additions.items():
            if name not in columns:
                connection.execute(f"ALTER TABLE specialized_analysis ADD COLUMN {name} {declaration}")
        connection.execute(
            """CREATE INDEX IF NOT EXISTS specialized_analysis_source_kind_sha_idx
               ON specialized_analysis(source_id, analysis_kind, sha256, analyzed_at DESC)"""
        )
        connection.execute("PRAGMA user_version = 7")
        connection.commit()
        connection.execute("PRAGMA optimize")
    except Exception:
        connection.rollback()
        raise


def general_vision_result_from_asset(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "contentType": str(row["content_type"] or "unknown"),
        "captureType": str(row["capture_type"] or "unknown"),
        "visualMedium": str(row["visual_medium"] or "unknown"),
        "artworkPresence": str(row["artwork_presence"] or "unknown"),
        "purposeTags": json.loads(row["purpose_tags_json"] or "[]"),
        "subjectTags": json.loads(row["subject_tags_json"] or "[]"),
        "sceneTags": json.loads(row["scene_tags_json"] or "[]"),
        "documentTags": json.loads(row["document_tags_json"] or "[]"),
        "uiTags": json.loads(row["ui_tags_json"] or "[]"),
        "privacySignals": json.loads(row["privacy_signals_json"] or "[]"),
        "qualityTags": json.loads(row["quality_tags_json"] or "[]"),
        "artworkTags": json.loads(row["artwork_tags_json"] or "[]"),
        "sensitivity": str(row["sensitivity"] or "unknown"),
        "metadataStatus": str(row["metadata_status"] or "missing"),
        "contentConfidence": float(row["content_confidence"] or 0),
        "sensitivityConfidence": float(row["sensitivity_confidence"] or 0),
        "realPerson": str(row["real_person"] or "uncertain"),
        "isMeme": bool(row["is_meme"]),
        "memeConfidence": float(row["meme_confidence"] or 0),
        "faceAnalysisCandidate": bool(row["face_candidate"]),
        "artworkCandidate": bool(row["artwork_candidate"]),
        "reviewRequired": bool(row["review_required"]),
        "summary": str(row["summary"] or ""),
        "signals": json.loads(row["signals_json"] or "[]"),
    }


def upsert_general_vision_evidence(
    connection: sqlite3.Connection, source_id: int, sha256: str,
    model_id: str, model_revision: str, preprocessing_version: int,
    analyzed_at: str, result: dict[str, Any], ollama_version: str,
) -> None:
    connection.execute(
        """INSERT INTO specialized_analysis(
             source_id, sha256, model_id, model_revision, preprocessing_version,
             provider, status, analyzed_at, analysis_kind, result_schema_version,
             result_json, artifact_versions_json
           ) VALUES (?, ?, ?, ?, ?, 'Ollama', 'succeeded', ?,
             'general_vision_classifier', ?, ?, ?)
           ON CONFLICT(source_id, sha256, model_id, model_revision, preprocessing_version)
           DO UPDATE SET provider = excluded.provider, status = excluded.status,
             analyzed_at = excluded.analyzed_at, error = NULL,
             analysis_kind = excluded.analysis_kind,
             result_schema_version = excluded.result_schema_version,
             result_json = excluded.result_json,
             artifact_versions_json = excluded.artifact_versions_json""",
        (
            source_id, sha256, model_id, model_revision, preprocessing_version,
            analyzed_at, CLASSIFICATION_SCHEMA_VERSION,
            json.dumps(result, ensure_ascii=False),
            json.dumps({
                "ollamaVersion": ollama_version,
                "classificationSchemaVersion": CLASSIFICATION_SCHEMA_VERSION,
            }, ensure_ascii=False),
        ),
    )


def migrate_schema_v7_to_v8(connection: sqlite3.Connection) -> None:
    connection.execute("BEGIN IMMEDIATE")
    try:
        rows = connection.execute(
            """SELECT * FROM (
                 SELECT a.*, ROW_NUMBER() OVER (
                   PARTITION BY a.source_id, a.sha256
                   ORDER BY a.classified_at DESC, a.id DESC
                 ) AS content_order
                 FROM assets a
                 WHERE a.classification_status = 'classified'
               ) WHERE content_order = 1"""
        ).fetchall()
        for row in rows:
            ollama_version = str(row["model_version"] or "unknown")
            upsert_general_vision_evidence(
                connection, int(row["source_id"]), str(row["sha256"]),
                str(row["model"] or "unknown-general-vision-model"),
                f"legacy-ollama:{ollama_version}", int(row["preprocessing_version"]),
                str(row["classified_at"] or utc_now()), general_vision_result_from_asset(row),
                ollama_version,
            )
        connection.execute("PRAGMA user_version = 8")
        connection.commit()
        connection.execute("PRAGMA optimize")
    except Exception:
        connection.rollback()
        raise


def migrate_schema_v8_to_v9(connection: sqlite3.Connection) -> None:
    """Add explicit current model profiles and append-only execution history."""
    connection.execute("BEGIN IMMEDIATE")
    try:
        connection.execute(
            """CREATE TABLE IF NOT EXISTS model_profiles (
                profile_key TEXT PRIMARY KEY,
                analysis_kind TEXT NOT NULL,
                model_id TEXT NOT NULL,
                model_revision TEXT NOT NULL,
                preprocessing_version INTEGER NOT NULL,
                result_schema_version INTEGER NOT NULL,
                profile_json TEXT NOT NULL,
                enabled INTEGER NOT NULL CHECK (enabled IN (0, 1)),
                registered_at TEXT NOT NULL
            )"""
        )
        connection.execute(
            """CREATE INDEX IF NOT EXISTS model_profiles_kind_enabled_idx
                ON model_profiles(analysis_kind, enabled, registered_at DESC)"""
        )
        connection.execute(
            """CREATE TABLE IF NOT EXISTS analysis_run_history (
                id INTEGER PRIMARY KEY,
                source_id INTEGER NOT NULL REFERENCES sources(id),
                sha256 TEXT NOT NULL,
                profile_key TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN ('succeeded', 'error')),
                provider TEXT NOT NULL,
                result_json TEXT,
                error TEXT,
                analyzed_at TEXT NOT NULL
            )"""
        )
        connection.execute(
            """CREATE INDEX IF NOT EXISTS analysis_run_history_source_sha_idx
                ON analysis_run_history(source_id, sha256, profile_key, analyzed_at DESC)"""
        )
        connection.execute("PRAGMA user_version = 9")
        connection.commit()
        connection.execute("PRAGMA optimize")
    except Exception:
        connection.rollback()
        raise


def migrate_schema_v9_to_v10(connection: sqlite3.Connection) -> None:
    """Add an artwork-presence axis without invalidating existing classifications."""
    columns = {
        str(row[1]) for row in connection.execute("PRAGMA table_info(assets)").fetchall()
    }
    connection.execute("BEGIN IMMEDIATE")
    try:
        if "artwork_presence" not in columns:
            connection.execute(
                "ALTER TABLE assets ADD COLUMN artwork_presence TEXT "
                "CHECK (artwork_presence IN ('dominant','embedded','absent','unknown'))"
            )
        connection.execute(
            """
            UPDATE assets SET artwork_presence = CASE
              WHEN classification_status <> 'classified' THEN 'unknown'
              WHEN content_type = 'artwork' THEN 'dominant'
              WHEN content_type IN ('screenshot', 'mixed')
                AND visual_medium IN ('illustration', 'painting', 'manga', '3d_render')
                THEN 'embedded'
              WHEN content_type IN ('photo', 'screenshot', 'document') THEN 'absent'
              ELSE 'unknown'
            END
            WHERE artwork_presence IS NULL
            """
        )
        connection.execute("PRAGMA user_version = 10")
        connection.commit()
        connection.execute("PRAGMA optimize")
    except Exception:
        connection.rollback()
        raise


def migrate_schema_v10_to_v11(connection: sqlite3.Connection) -> None:
    """Add the only lightweight human routing override: pure downloaded artwork."""
    connection.execute("BEGIN IMMEDIATE")
    try:
        statements = (
            """CREATE TABLE IF NOT EXISTS manual_artwork_state (
                source_id INTEGER NOT NULL REFERENCES sources(id),
                sha256 TEXT NOT NULL,
                decision TEXT NOT NULL CHECK (decision IN ('artwork', 'not_artwork')),
                basis TEXT NOT NULL CHECK (basis IN ('manual', 'accepted_general_model')),
                definition_version INTEGER NOT NULL,
                source_model TEXT,
                source_model_version TEXT,
                updated_at TEXT NOT NULL,
                PRIMARY KEY(source_id, sha256)
            )""",
            """CREATE TABLE IF NOT EXISTS manual_artwork_history (
                id INTEGER PRIMARY KEY,
                source_id INTEGER NOT NULL REFERENCES sources(id),
                sha256 TEXT NOT NULL,
                action TEXT NOT NULL CHECK (
                    action IN ('set_artwork', 'set_not_artwork', 'accept_model', 'cleared')
                ),
                before_json TEXT,
                after_json TEXT,
                created_at TEXT NOT NULL
            )""",
            """CREATE INDEX IF NOT EXISTS manual_artwork_state_source_decision_idx
                ON manual_artwork_state(source_id, decision, updated_at)""",
            """CREATE INDEX IF NOT EXISTS manual_artwork_history_source_sha_idx
                ON manual_artwork_history(source_id, sha256, id)""",
        )
        for statement in statements:
            connection.execute(statement)
        connection.execute("PRAGMA user_version = 11")
        connection.commit()
        connection.execute("PRAGMA optimize")
    except Exception:
        connection.rollback()
        raise


def migrate_schema_v11_to_v12(connection: sqlite3.Connection) -> None:
    """Add conservative EXIF metadata that never includes GPS coordinates."""
    connection.execute("BEGIN IMMEDIATE")
    try:
        statements = (
            """CREATE TABLE IF NOT EXISTS asset_metadata (
                source_id INTEGER NOT NULL REFERENCES sources(id),
                sha256 TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN ('ok', 'unsupported', 'error')),
                extractor_version INTEGER NOT NULL,
                taken_at TEXT,
                camera_make TEXT,
                camera_model TEXT,
                lens_model TEXT,
                software TEXT,
                orientation INTEGER,
                width INTEGER,
                height INTEGER,
                focal_length REAL,
                f_number REAL,
                exposure_time REAL,
                iso INTEGER,
                error TEXT,
                extracted_at TEXT NOT NULL,
                PRIMARY KEY(source_id, sha256)
            )""",
            """CREATE INDEX IF NOT EXISTS asset_metadata_source_status_idx
                ON asset_metadata(source_id, status, extracted_at)""",
        )
        for statement in statements:
            connection.execute(statement)
        connection.execute("PRAGMA user_version = 12")
        connection.commit()
        connection.execute("PRAGMA optimize")
    except Exception:
        connection.rollback()
        raise


def migrate_schema_v12_to_v13(connection: sqlite3.Connection) -> None:
    """Add perceptual hash candidates; grouping stays read-only and manual."""
    connection.execute("BEGIN IMMEDIATE")
    try:
        statements = (
            """CREATE TABLE IF NOT EXISTS perceptual_hashes (
                source_id INTEGER NOT NULL REFERENCES sources(id),
                sha256 TEXT NOT NULL,
                algorithm TEXT NOT NULL,
                hash_bits INTEGER NOT NULL,
                hash_hex TEXT NOT NULL,
                computed_at TEXT NOT NULL,
                PRIMARY KEY(source_id, sha256, algorithm)
            )""",
            """CREATE INDEX IF NOT EXISTS perceptual_hashes_source_algorithm_idx
                ON perceptual_hashes(source_id, algorithm)""",
        )
        for statement in statements:
            connection.execute(statement)
        connection.execute("PRAGMA user_version = 13")
        connection.commit()
        connection.execute("PRAGMA optimize")
    except Exception:
        connection.rollback()
        raise


def migrate_schema_v13_to_v14(connection: sqlite3.Connection) -> None:
    """Add explicitly executed archive batches with per-item undo."""
    connection.execute("BEGIN IMMEDIATE")
    try:
        statements = (
            """CREATE TABLE IF NOT EXISTS archive_batches (
                id INTEGER PRIMARY KEY,
                source_id INTEGER NOT NULL REFERENCES sources(id),
                name TEXT NOT NULL,
                archive_root TEXT NOT NULL,
                archive_root_display TEXT,
                status TEXT NOT NULL CHECK (
                    status IN ('draft', 'executing', 'completed', 'failed', 'restored')
                ) DEFAULT 'draft',
                note TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                executed_at TEXT,
                UNIQUE(source_id, archive_root, name)
            )""",
            """CREATE TABLE IF NOT EXISTS archive_items (
                id INTEGER PRIMARY KEY,
                batch_id INTEGER NOT NULL REFERENCES archive_batches(id),
                source_id INTEGER NOT NULL REFERENCES sources(id),
                sha256 TEXT NOT NULL,
                original_relative_path TEXT NOT NULL,
                size_bytes INTEGER,
                state TEXT NOT NULL CHECK (
                    state IN ('pending', 'archived', 'restored', 'failed')
                ) DEFAULT 'pending',
                error TEXT,
                archived_at TEXT,
                restored_at TEXT,
                UNIQUE(batch_id, sha256, original_relative_path)
            )""",
            """CREATE INDEX IF NOT EXISTS archive_items_batch_state_idx
                ON archive_items(batch_id, state, id)""",
            """CREATE TABLE IF NOT EXISTS archive_history (
                id INTEGER PRIMARY KEY,
                source_id INTEGER NOT NULL REFERENCES sources(id),
                batch_id INTEGER NOT NULL,
                item_id INTEGER,
                action TEXT NOT NULL,
                detail_json TEXT,
                created_at TEXT NOT NULL
            )""",
            """CREATE INDEX IF NOT EXISTS archive_history_batch_idx
                ON archive_history(batch_id, id)""",
        )
        for statement in statements:
            connection.execute(statement)
        connection.execute("PRAGMA user_version = 14")
        connection.commit()
        connection.execute("PRAGMA optimize")
    except Exception:
        connection.rollback()
        raise


def migrate_schema_v14_to_v15(connection: sqlite3.Connection) -> None:
    """Ignore archived SHA-256 content whenever it reappears in any library."""
    connection.execute("BEGIN IMMEDIATE")
    try:
        connection.execute(
            """CREATE TABLE IF NOT EXISTS ignored_contents (
                sha256 TEXT PRIMARY KEY,
                reason TEXT NOT NULL,
                batch_id INTEGER,
                created_at TEXT NOT NULL
            )"""
        )
        connection.execute(
            """INSERT OR IGNORE INTO ignored_contents(sha256, reason, batch_id, created_at)
               SELECT sha256, 'archived', MIN(batch_id), COALESCE(MIN(archived_at), '')
               FROM archive_items WHERE state = 'archived' GROUP BY sha256"""
        )
        connection.execute("PRAGMA user_version = 15")
        connection.commit()
        connection.execute("PRAGMA optimize")
    except Exception:
        connection.rollback()
        raise


def migrate_schema_v15_to_v16(connection: sqlite3.Connection) -> None:
    """Add archive categories; existing artwork batches stay artwork."""
    connection.execute("BEGIN IMMEDIATE")
    try:
        columns = {
            str(row[1]) for row in connection.execute("PRAGMA table_info(archive_batches)")
        }
        if "category" not in columns:
            connection.execute(
                "ALTER TABLE archive_batches ADD COLUMN category TEXT NOT NULL DEFAULT 'artwork'"
            )
        connection.execute("PRAGMA user_version = 16")
        connection.commit()
        connection.execute("PRAGMA optimize")
    except Exception:
        connection.rollback()
        raise


def migrate_schema_v16_to_v17(connection: sqlite3.Connection) -> None:
    """Add the manual privacy tag for self-shot photos."""
    connection.execute("BEGIN IMMEDIATE")
    try:
        statements = (
            """CREATE TABLE IF NOT EXISTS manual_privacy_state (
                source_id INTEGER NOT NULL REFERENCES sources(id),
                sha256 TEXT NOT NULL,
                tag TEXT NOT NULL CHECK (tag IN ('private_self')),
                basis TEXT NOT NULL CHECK (basis IN ('manual')),
                updated_at TEXT NOT NULL,
                PRIMARY KEY(source_id, sha256)
            )""",
            """CREATE TABLE IF NOT EXISTS manual_privacy_history (
                id INTEGER PRIMARY KEY,
                source_id INTEGER NOT NULL REFERENCES sources(id),
                sha256 TEXT NOT NULL,
                action TEXT NOT NULL CHECK (action IN ('set_private_self', 'cleared')),
                before_json TEXT,
                after_json TEXT,
                created_at TEXT NOT NULL
            )""",
            """CREATE INDEX IF NOT EXISTS manual_privacy_history_source_sha_idx
                ON manual_privacy_history(source_id, sha256, id)""",
        )
        for statement in statements:
            connection.execute(statement)
        connection.execute("PRAGMA user_version = 17")
        connection.commit()
        connection.execute("PRAGMA optimize")
    except Exception:
        connection.rollback()
        raise


def migrate_schema_v17_to_v18(connection: sqlite3.Connection) -> None:
    """Add the manual main-category / work-status axis and its independent history."""
    connection.execute("BEGIN IMMEDIATE")
    try:
        statements = (
            """CREATE TABLE IF NOT EXISTS organization_state (
                source_id INTEGER NOT NULL REFERENCES sources(id),
                sha256 TEXT NOT NULL,
                category TEXT CHECK (
                    category IS NULL OR category IN
                    ('photo', 'artwork', 'screenshot', 'document', 'figure', 'other')
                ),
                status TEXT NOT NULL CHECK (status IN ('pending', 'done', 'deferred')),
                basis TEXT CHECK (basis IS NULL OR basis IN ('manual', 'accepted_model')),
                note TEXT,
                updated_at TEXT NOT NULL,
                PRIMARY KEY(source_id, sha256)
            )""",
            """CREATE TABLE IF NOT EXISTS organization_history (
                id INTEGER PRIMARY KEY,
                source_id INTEGER NOT NULL REFERENCES sources(id),
                sha256 TEXT NOT NULL,
                action TEXT NOT NULL CHECK (
                    action IN ('categorize_complete', 'complete', 'defer', 'reopen', 'undo')
                ),
                before_json TEXT,
                after_json TEXT,
                created_at TEXT NOT NULL
            )""",
            """CREATE INDEX IF NOT EXISTS organization_history_source_sha_idx
                ON organization_history(source_id, sha256, id)""",
        )
        for statement in statements:
            connection.execute(statement)
        connection.execute("PRAGMA user_version = 18")
        connection.commit()
        connection.execute("PRAGMA optimize")
    except Exception:
        connection.rollback()
        raise


def migrate_schema_v18_to_v19(connection: sqlite3.Connection) -> None:
    """Add an independent per-content personal memory note.

    The note is keyed by source + content SHA so duplicate paths share one
    memory. It never marks a file as classified, changes model evidence or
    writes back to the original image.
    """
    connection.execute("BEGIN IMMEDIATE")
    try:
        connection.execute(
            """CREATE TABLE IF NOT EXISTS memory_notes (
                source_id INTEGER NOT NULL REFERENCES sources(id),
                sha256 TEXT NOT NULL,
                note TEXT NOT NULL,
                revision INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY(source_id, sha256)
            )"""
        )
        connection.execute("PRAGMA user_version = 19")
        connection.commit()
        connection.execute("PRAGMA optimize")
    except Exception:
        connection.rollback()
        raise


def migrate_schema_v19_to_v20(connection: sqlite3.Connection) -> None:
    """Expand the category constraint while retaining manual decisions."""
    connection.execute("BEGIN IMMEDIATE")
    try:
        # A second process may have finished the migration while we waited for the lock.
        if connection.execute("PRAGMA user_version").fetchone()[0] == 19:
            connection.execute(_ORGANIZATION_STATE_SQL.format(
                table="organization_state_v20", categories=_MAIN_CATEGORY_VALUES_SQL,
            ))
            connection.execute("""
                INSERT INTO organization_state_v20
                    (source_id, sha256, category, status, basis, note, updated_at)
                SELECT source_id, sha256, category, status, basis, note, updated_at
                FROM organization_state
            """)
            connection.execute("DROP TABLE organization_state")
            connection.execute("ALTER TABLE organization_state_v20 RENAME TO organization_state")
            connection.execute("PRAGMA user_version = 20")
        connection.commit()
    except Exception:
        connection.rollback()
        raise


def migrate_schema_v20_to_v21(connection: sqlite3.Connection) -> None:
    """Add offline GPS & reverse-geocoded location columns to asset_metadata."""
    connection.execute("BEGIN IMMEDIATE")
    try:
        if connection.execute("PRAGMA user_version").fetchone()[0] == 20:
            existing = {
                str(row[1]) for row in connection.execute("PRAGMA table_info(asset_metadata)")
            }
            additions = (
                ("gps_lat", "REAL"),
                ("gps_lon", "REAL"),
                ("gps_alt", "REAL"),
                ("country_code", "TEXT"),
                ("country_name", "TEXT"),
                ("admin1", "TEXT"),
                ("city", "TEXT"),
                ("location_label", "TEXT"),
            )
            for col_name, col_type in additions:
                if col_name not in existing:
                    connection.execute(
                        f"ALTER TABLE asset_metadata ADD COLUMN {col_name} {col_type}"
                    )
            connection.execute(
                """CREATE INDEX IF NOT EXISTS asset_metadata_location_idx
                   ON asset_metadata(source_id, country_code, admin1, city)"""
            )
            connection.execute("PRAGMA user_version = 21")
        connection.commit()
    except Exception:
        connection.rollback()
        raise


def migrate_schema_v21_to_v22(connection: sqlite3.Connection) -> None:
    """Add video duration metadata and Apple Live Photo pairing table."""
    connection.execute("BEGIN IMMEDIATE")
    try:
        if connection.execute("PRAGMA user_version").fetchone()[0] == 21:
            existing = {
                str(row[1]) for row in connection.execute("PRAGMA table_info(asset_metadata)")
            }
            if "duration_seconds" not in existing:
                connection.execute("ALTER TABLE asset_metadata ADD COLUMN duration_seconds REAL")
            connection.execute(
                """CREATE TABLE IF NOT EXISTS live_photo_pairs (
                    source_id INTEGER NOT NULL REFERENCES sources(id),
                    photo_sha256 TEXT NOT NULL,
                    video_sha256 TEXT NOT NULL,
                    paired_at TEXT NOT NULL,
                    PRIMARY KEY(source_id, photo_sha256)
                )"""
            )
            connection.execute(
                """CREATE INDEX IF NOT EXISTS live_photo_pairs_video_idx
                   ON live_photo_pairs(source_id, video_sha256)"""
            )
            connection.execute("PRAGMA user_version = 22")
        connection.commit()
    except Exception:
        connection.rollback()
        raise


def migrate_schema_v22_to_v23(connection: sqlite3.Connection) -> None:
    """Add Apple Photos source_app provenance column to asset_metadata."""
    connection.execute("BEGIN IMMEDIATE")
    try:
        if connection.execute("PRAGMA user_version").fetchone()[0] == 22:
            existing = {
                str(row[1]) for row in connection.execute("PRAGMA table_info(asset_metadata)")
            }
            if "source_app" not in existing:
                connection.execute("ALTER TABLE asset_metadata ADD COLUMN source_app TEXT")
            connection.execute(
                """CREATE INDEX IF NOT EXISTS asset_metadata_source_app_idx
                   ON asset_metadata(source_id, source_app)"""
            )
            connection.execute("PRAGMA user_version = 23")
        connection.commit()
    except Exception:
        connection.rollback()
        raise


def migrate_schema_v23_to_v24(connection: sqlite3.Connection) -> None:
    """Expand the asset state constraint while preserving existing rows and indexes."""
    with connection:
        connection.execute("BEGIN IMMEDIATE")
        if connection.execute("PRAGMA user_version").fetchone()[0] != 23:
            return
        assets = connection.execute("SELECT sql FROM sqlite_master WHERE name='assets'").fetchone()
        old_states = "'active', 'missing'"
        if assets and old_states + ")" in assets[0]:
            relations = connection.execute("""
                SELECT sql FROM sqlite_master WHERE tbl_name='assets'
                AND type IN ('index', 'trigger') AND sql IS NOT NULL
            """).fetchall()
            fields = list(connection.execute("PRAGMA table_info(assets)"))
            columns = ", ".join('"' + col[1].replace('"', '""') + '"' for col in fields)
            sql = re.sub(r"^CREATE TABLE\s+[^ (]+", "CREATE TABLE assets_v24", assets[0], count=1)
            connection.execute(sql.replace(old_states + ")", old_states + ", 'trashed')"))
            connection.execute(f"INSERT INTO assets_v24 ({columns}) SELECT {columns} FROM assets")
            connection.execute("DROP TABLE assets")
            connection.execute("ALTER TABLE assets_v24 RENAME TO assets")
            for (sql,) in relations:
                connection.execute(sql)
        connection.execute("PRAGMA user_version = 24")


def _create_transfer_tables(connection):
    for sql in _LIBRARY_TRANSFER_SCHEMA:
        connection.execute(sql)


def _upgrade_pattern_manual_versions(connection):
    # Early v28 catalogs tracked manual changes in the general privacy counter.
    columns = {row[1] for row in connection.execute("PRAGMA table_info(pattern_source_versions)")}
    if "manual" not in columns:
        connection.execute("ALTER TABLE pattern_source_versions ADD COLUMN manual INTEGER NOT NULL DEFAULT 0")
    for event in ("INSERT", "UPDATE", "DELETE"):
        connection.execute(f"DROP TRIGGER IF EXISTS pattern_version_manual_privacy_state_privacy_{event}")


def _create_pattern_versions(connection):
    """Invalidate template data in the transaction that changes its inputs."""
    connection.execute("""
        CREATE TABLE IF NOT EXISTS pattern_source_versions (
            source_id INTEGER PRIMARY KEY REFERENCES sources(id) ON DELETE CASCADE,
            corpus INTEGER NOT NULL DEFAULT 0,
            privacy INTEGER NOT NULL DEFAULT 0,
            examples INTEGER NOT NULL DEFAULT 0,
            manual INTEGER NOT NULL DEFAULT 0
        )
    """)
    connection.execute("""
        CREATE TABLE IF NOT EXISTS pattern_manual_changes (
            source_id INTEGER NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
            digest TEXT NOT NULL,
            version INTEGER NOT NULL,
            PRIMARY KEY(source_id, digest)
        ) WITHOUT ROWID
    """)
    connection.execute("""
        CREATE INDEX IF NOT EXISTS pattern_manual_change_version ON pattern_manual_changes(source_id, version)
    """)
    changes = (
        ("assets", "corpus", ("sha256", "relative_path", "state")),
        ("assets", "privacy", ("sensitivity",)),
        ("asset_embeddings", "corpus", ("sha256", "model_id", "dim", "vector_f16")),
        ("asset_ocr_text", "corpus", ("sha256", "full_text")),
        ("asset_metadata", "corpus", ("sha256", "width", "height")),
        ("manual_privacy_state", "manual", ("sha256", "tag")),
        ("specialized_analysis", "privacy", ("sha256", "analysis_kind", "status", "rating", "result_json", "analyzed_at")),
        ("pattern_templates", "examples",
         ("parent_id", "positive_shas_json", "negative_shas_json", "ocr_anchors_json", "threshold")),
        ("pattern_template_samples", "examples",
         ("label", "model_id", "dim", "vector_f16", "ocr_terms_json", "width", "height")),
    )
    for table, field, columns in changes:
        for event in ("INSERT", "UPDATE", "DELETE"):
            row = "OLD" if event == "DELETE" else "NEW"
            source = f"{row}.source_id"
            if table == "pattern_template_samples":
                source = f"(SELECT source_id FROM pattern_templates WHERE id={row}.template_id)"
            on_event = event + (" OF " + ", ".join(columns) if event == "UPDATE" else "")
            conditions = [f"{source} IS NOT NULL"]
            if event == "UPDATE":
                conditions.append("(" + " OR ".join(f"OLD.{column} IS NOT NEW.{column}" for column in columns) + ")")
            if table == "specialized_analysis":
                kinds = "('nsfw_blue_eye_classifier','wd_tagger','text_safety_ocr','vlm_safety_arbiter','nsfw_image_classifier')"
                condition = f"{row}.analysis_kind IN {kinds}"
                if event == "UPDATE":
                    condition = f"({condition} OR OLD.analysis_kind IN {kinds})"
                conditions.append(condition)
            record = ""
            if field == "manual":
                record = f"""
                    INSERT INTO pattern_manual_changes(source_id,digest,version)
                    SELECT {source},{row}.sha256,manual FROM pattern_source_versions WHERE source_id={source}
                    ON CONFLICT(source_id,digest) DO UPDATE SET version=excluded.version;
                """
            connection.execute(f"""
                CREATE TRIGGER IF NOT EXISTS pattern_version_{table}_{field}_{event}
                AFTER {on_event} ON {table}
                WHEN {" AND ".join(conditions)}
                BEGIN
                    INSERT INTO pattern_source_versions(source_id, {field}) VALUES ({source}, 1)
                    ON CONFLICT(source_id) DO UPDATE SET {field}={field}+1;
                    {record}
                END
            """)


def _create_pattern_tables(connection):
    connection.execute(_PATTERN_TEMPLATES_SQL)
    connection.execute(_PATTERN_SAMPLES_SQL)
    for sql in _PATTERN_INDEXES:
        connection.execute(sql)


def migrate_schema_v24_to_v25(connection, ocr_index_path=None):
    with connection:
        connection.execute("BEGIN IMMEDIATE")
        if connection.execute("PRAGMA user_version").fetchone()[0] != 24:
            return
        columns = {row[1] for row in connection.execute("PRAGMA table_info(pattern_templates)")}
        if "sub_scope" in columns:
            from pattern_templates import migrate_samples
            from ocr_semantic_index import DEFAULT_INDEX_DB

            names = {}
            for _, source_id, name in connection.execute("""
                SELECT id, source_id, name FROM pattern_templates WHERE parent_id IS NULL AND sub_scope=''
            """):
                names.setdefault(source_id, set()).add(name)
            for template_id, source_id, name, scope in connection.execute("""
                SELECT id, source_id, name, sub_scope FROM pattern_templates
                WHERE parent_id IS NULL AND sub_scope<>'' ORDER BY id
            """).fetchall():
                used = names.setdefault(source_id, set())
                updated = name
                if name in used:
                    updated = f"{name}（{scope} 旧）"
                    suffix = 2
                    while updated in used:
                        updated = f"{name}（{scope} 旧 {suffix}）"
                        suffix += 1
                    connection.execute("UPDATE pattern_templates SET name=? WHERE id=?", (updated, template_id))
                used.add(updated)
            connection.execute("DROP INDEX IF EXISTS pattern_scope")
            connection.execute("ALTER TABLE pattern_templates DROP COLUMN sub_scope")
            _create_pattern_tables(connection)
            migrate_samples(connection, ocr_index_path or DEFAULT_INDEX_DB)
        else:
            _create_pattern_tables(connection)
        connection.execute("PRAGMA user_version = 25")


def derive_artwork_presence(content_type: str, visual_medium: str) -> str:
    """Derive a conservative catalog axis; future human/model evidence may override it."""
    if content_type == "artwork":
        return "dominant"
    if content_type in {"screenshot", "mixed"} and visual_medium in {
        "illustration", "painting", "manga", "3d_render",
    }:
        return "embedded"
    if content_type in {"photo", "screenshot", "document"}:
        return "absent"
    return "unknown"


def propose_main_category(
    content_type: Any, archive_category: Any = None
) -> str:
    """Deterministic fallback mapping used when no human main-category exists."""
    if archive_category:
        return ARCHIVE_CATEGORY_TO_MAIN_CATEGORY.get(str(archive_category), "other")
    return CONTENT_TYPE_TO_MAIN_CATEGORY.get(str(content_type or ""), "other")


def cover_risk_sql(alias: str = "a") -> str:
    """Find evidence that raises a cover candidate's otherwise safe general rating."""
    return f"""EXISTS (
        SELECT 1 FROM specialized_analysis sa
        WHERE sa.source_id = {alias}.source_id AND sa.sha256 = {alias}.sha256
          AND sa.status = 'succeeded'
          AND CASE sa.analysis_kind
              WHEN 'nsfw_image_classifier' THEN lower(json_extract(sa.result_json, '$.label')) = 'nsfw'
              WHEN 'nsfw_blue_eye_classifier' THEN
                  lower(COALESCE(NULLIF(sa.rating, ''), json_extract(sa.result_json, '$.label')))
                    IN ('suggestive', 'explicit')
              WHEN 'explicit_region_detector' THEN json_extract(sa.result_json, '$.explicitCandidate') = 1
              WHEN 'wd_tagger' THEN
                  lower(COALESCE(NULLIF(sa.rating, ''), json_extract(sa.result_json, '$.rating')))
                    IN ('explicit', 'questionable')
              WHEN 'text_safety_ocr' THEN EXISTS (
                  SELECT 1 FROM json_each(sa.result_json, '$.privacyTags')
                  WHERE value NOT IN ('', 'none', 'None')
                  UNION ALL
                  SELECT 1 FROM json_each(sa.result_json, '$.adultTags')
                  WHERE value NOT IN ('', 'none', 'None')
              )
          END
    )"""


CoverRank = tuple[bool, bool, bool, float, str]


def cover_candidate_ranks(
    connection: sqlite3.Connection, source_id: int, shas: Iterable[str], *, check_safety: bool = True,
) -> dict[str, CoverRank]:
    """Rank eligible content by safety, photo type, sharpness, score, and SHA."""
    candidates = sorted(set(shas))
    if not candidates:
        return {}
    analyses = {"aesthetic": "aesthetic_quality"}
    if check_safety:
        analyses.update({
            "marqo": "nsfw_image_classifier",
            "blue_eye": "nsfw_blue_eye_classifier",
            "wd": "wd_tagger",
            "vlm": "vlm_safety_arbiter",
            "regions": "explicit_region_detector",
            "ocr": "text_safety_ocr",
        })
    latest = "\n".join(
        f"""LEFT JOIN specialized_analysis {alias} ON {alias}.id = (
            SELECT sa.id FROM specialized_analysis sa
            WHERE sa.source_id = :source AND sa.sha256 = c.sha256
              AND sa.analysis_kind = '{kind}' AND sa.status = 'succeeded'
            ORDER BY sa.analyzed_at DESC, sa.id DESC LIMIT 1
        )"""
        for alias, kind in analyses.items()
    )
    unsafe = """CASE mp.tag
                   WHEN 'normal' THEN 0
                   WHEN 'nsfw' THEN 1
                   WHEN 'private_self' THEN 1
                   ELSE (
                   c.is_sensitive
                   OR COALESCE(CAST(json_extract(marqo.result_json, '$.nsfwScore') AS REAL) >= 0.35, 0)
                   OR COALESCE(lower(json_extract(marqo.result_json, '$.label')) = 'nsfw', 0)
                   OR COALESCE(lower(COALESCE(NULLIF(blue_eye.rating, ''),
                       json_extract(blue_eye.result_json, '$.label'))) IN ('suggestive', 'explicit'), 0)
                   OR COALESCE(lower(COALESCE(NULLIF(wd.rating, ''),
                       json_extract(wd.result_json, '$.rating'))) IN ('questionable', 'explicit'), 0)
                   OR COALESCE(lower(vlm.rating) IN ('suggestive', 'explicit'), 0)
                   OR COALESCE(json_extract(regions.result_json, '$.explicitCandidate') = 1, 0)
                   OR EXISTS (
                       SELECT 1 FROM json_each(ocr.result_json, '$.privacyTags')
                       WHERE value NOT IN ('', 'none', 'None')
                       UNION ALL
                       SELECT 1 FROM json_each(ocr.result_json, '$.adultTags')
                       WHERE value NOT IN ('', 'none', 'None')
                   )
               ) END""" if check_safety else "0"
    manual_privacy = (
        "LEFT JOIN manual_privacy_state mp ON mp.source_id = :source AND mp.sha256 = c.sha256"
        if check_safety else ""
    )
    rows = connection.execute(
        f"""WITH candidates AS (
            SELECT requested.value AS sha256,
                   MAX(COALESCE(a.content_type = 'photo', 0)) AS is_photo,
                   MAX(COALESCE(a.sensitivity, '') NOT IN ('', 'normal', 'unknown')) AS is_sensitive
            FROM json_each(:shas) requested
            CROSS JOIN assets a INDEXED BY assets_sha256_idx
              ON a.source_id = :source AND a.sha256 = requested.value
            GROUP BY requested.value
        )
        SELECT c.sha256, {unsafe} AS is_unsafe,
               c.is_photo,
               COALESCE(json_extract(aesthetic.result_json, '$.isBlurry'), 0) <> 0 AS is_blurry,
               CAST(json_extract(aesthetic.result_json, '$.aestheticScore') AS REAL) AS score
        FROM candidates c
        {manual_privacy}
        {latest}""",
        {"source": source_id, "shas": json.dumps(candidates)},
    )
    return {
        sha: (bool(unsafe), not is_photo, bool(blurry), -score if score is not None else float("inf"), sha)
        for sha, unsafe, is_photo, blurry, score in rows
    }


def best_cover_ranks(
    connection: sqlite3.Connection, source_id: int, groups: dict[str, list[str]],
) -> dict[str, CoverRank]:
    """Find each group's first safe cover in rank order or use its best unsafe cover."""
    visual_ranks = cover_candidate_ranks(
        connection, source_id, (sha for group in groups.values() for sha in group),
        check_safety=False,
    )
    remaining = {}
    for key, group in groups.items():
        ranked = sorted(visual_ranks[sha] for sha in group if sha in visual_ranks)
        if ranked:
            remaining[key] = [rank[-1] for rank in ranked]

    best: dict[str, CoverRank] = {}
    offset, batch_size = 0, 8
    while remaining:
        batches = {key: group[offset:offset + batch_size] for key, group in remaining.items()}
        ranks = cover_candidate_ranks(
            connection, source_id, (sha for batch in batches.values() for sha in batch),
        )
        for key, batch in batches.items():
            candidate = min(ranks[sha] for sha in batch)
            best[key] = min(candidate, best.get(key, candidate))
            if not best[key][0] or offset + batch_size >= len(remaining[key]):
                del remaining[key]
        offset += batch_size
        batch_size *= 2
    return best


def cover_fields(rank: CoverRank | None) -> dict[str, Any]:
    return {"coverSha256": rank[-1] if rank else "", "coverSensitive": rank[0] if rank else False}


# Sensitivity displayed on organization items. Specialized evidence is keyed by SHA.
_COVER_SENSITIVE_SQL = f"""CASE mp.tag
    WHEN 'normal' THEN 0
    WHEN 'nsfw' THEN 1
    WHEN 'private_self' THEN 1
    ELSE (COALESCE(c.sensitivity, '') NOT IN ('normal', 'unknown', '') OR {cover_risk_sql("c")})
END"""


ORGANIZATION_BASE_SQL = f"""
WITH content AS (
    SELECT source_id, sha256,
        MAX(CASE WHEN classification_status = 'classified' THEN content_type END) AS content_type,
        CASE
            WHEN SUM(classification_status = 'classified') > 0 THEN 'classified'
            WHEN SUM(classification_status = 'error') > 0 THEN 'error'
            WHEN SUM(classifier_supported = 1) > 0 THEN 'pending'
            ELSE 'unsupported'
        END AS content_status,
        MAX(CASE WHEN is_meme = 1 OR EXISTS (
            SELECT 1 FROM json_each(
                CASE WHEN json_valid(purpose_tags_json) THEN purpose_tags_json END
            ) tag WHERE tag.value = 'meme'
        ) THEN 1 ELSE 0 END) AS has_meme_evidence,
        COALESCE(MAX(CASE WHEN sensitivity NOT IN ('normal', 'unknown', '') THEN sensitivity END),
                 MAX(NULLIF(sensitivity, ''))) AS sensitivity,
        MAX(CASE WHEN state = 'active' THEN 1 ELSE 0 END) AS has_active,
        MIN(CASE WHEN state = 'active' THEN relative_path END) AS active_path,
        GROUP_CONCAT(CASE WHEN state = 'active' THEN relative_path END, char(31)) AS active_paths,
        MIN(relative_path) AS any_path,
        MAX(classified_at) AS classified_at,
        MAX(last_seen_at) AS last_seen_at,
        MAX(CASE WHEN classification_status = 'classified' THEN summary END) AS summary
    FROM assets WHERE source_id = ? GROUP BY sha256
),
archive AS (
    SELECT ai.source_id, ai.sha256,
        (SELECT b2.category FROM archive_items ai2
         JOIN archive_batches b2 ON b2.id = ai2.batch_id
         WHERE ai2.source_id = ai.source_id AND ai2.sha256 = ai.sha256 AND ai2.state = 'archived'
         ORDER BY ai2.id DESC LIMIT 1) AS archive_category,
        MAX(CASE WHEN ai.state = 'archived' THEN 1 ELSE 0 END) AS is_archived
    FROM archive_items ai WHERE ai.source_id = ? GROUP BY ai.sha256
)
SELECT c.source_id, c.sha256, c.content_type, c.content_status, c.has_active,
    COALESCE(c.active_path, c.any_path) AS relative_path,
    c.classified_at, c.last_seen_at, c.summary, c.has_meme_evidence,
    c.sensitivity, mp.tag AS manual_privacy, {_COVER_SENSITIVE_SQL} AS is_sensitive,
    COALESCE(ar.is_archived, 0) AS is_archived, ar.archive_category,
    o.category AS manual_category, o.status AS manual_status, o.basis, o.note,
    o.updated_at AS organization_updated_at,
    c.active_paths AS active_paths
FROM content c
LEFT JOIN archive ar ON ar.source_id = c.source_id AND ar.sha256 = c.sha256
LEFT JOIN organization_state o ON o.source_id = c.source_id AND o.sha256 = c.sha256
LEFT JOIN manual_privacy_state mp ON mp.source_id = c.source_id AND mp.sha256 = c.sha256
"""

ORGANIZATION_PROJECTION_SQL = f"""
SELECT r.*, COALESCE(r.manual_category, r.suggested_category) AS category,
    CASE
        WHEN r.manual_category IS NOT NULL THEN 'manual'
        WHEN r.archive_category IS NOT NULL THEN 'archive'
        WHEN r.has_meme_evidence = 1 OR r.content_type IN ('photo', 'artwork', 'screenshot', 'game', 'meme', 'document', 'figure') THEN 'model'
        ELSE 'fallback' END AS category_source,
    CASE
        WHEN r.manual_status IS NOT NULL THEN r.manual_status
        WHEN r.is_archived = 1 THEN 'done'
        ELSE 'pending' END AS status,
    CASE
        WHEN r.manual_status IS NOT NULL THEN 'manual'
        WHEN r.is_archived = 1 THEN 'archive'
        ELSE 'default' END AS status_source
FROM (
    SELECT r.*,
        CASE
            WHEN r.archive_category IS NOT NULL THEN
                CASE r.archive_category
                    WHEN 'artwork' THEN 'artwork' WHEN 'figure' THEN 'figure'
                    WHEN 'screenshot' THEN 'screenshot' WHEN 'document' THEN 'document'
                    WHEN 'game' THEN 'game' WHEN 'meme' THEN 'meme' ELSE 'other' END
            WHEN r.has_meme_evidence = 1 THEN 'meme'
            WHEN r.content_type IN ('photo', 'artwork', 'screenshot', 'game', 'meme', 'document', 'figure') THEN r.content_type
            ELSE 'other' END AS suggested_category
    FROM ({ORGANIZATION_BASE_SQL}) r
) r
"""


def organization_item(row: sqlite3.Row) -> dict[str, Any]:
    """Normalize one unified projection row for the console and tests."""
    raw_paths = str(row["active_paths"] or row["relative_path"] or "")
    paths = [value for value in raw_paths.split(chr(31)) if value]
    content_type = str(row["content_type"] or "")
    category = str(row["category"])
    status = str(row["status"])
    return {
        "sha256": str(row["sha256"]),
        "paths": paths,
        "relativePath": str(row["relative_path"] or ""),
        "contentType": content_type or "unknown",
        "contentStatus": str(row["content_status"]),
        "isArchived": bool(row["is_archived"]),
        "status": status,
        "statusLabel": ORGANIZATION_STATUS_LABELS.get(status, status),
        "statusSource": str(row["status_source"]),
        "category": category,
        "categoryLabel": MAIN_CATEGORY_LABELS.get(category, category),
        "categorySource": str(row["category_source"]),
        "suggestedCategory": str(row["suggested_category"]),
        "hasSuggestion": bool(row["is_archived"] or row["has_meme_evidence"])
        or content_type in CONTENT_TYPE_TO_MAIN_CATEGORY,
        "sensitivity": row["sensitivity"] or "normal",
        "manualPrivacy": row["manual_privacy"] or "",
        "isSensitive": bool(row["is_sensitive"]),
        "manualCategory": str(row["manual_category"] or ""),
        "basis": str(row["basis"] or ""),
        "note": str(row["note"] or ""),
        "updatedAt": row["organization_updated_at"],
        "classifiedAt": row["classified_at"],
        "lastSeenAt": row["last_seen_at"],
        "summary": str(row["summary"] or ""),
    }


def query_organization(
    connection: sqlite3.Connection, source_id: int, scope: str = "all",
    status: str = "", category: str = "", category_source: str = "",
    search: str = "", sha256s: Iterable[str] | None = None,
    sort: str = "recent", limit: int = 50, offset: int = 0,
    classification: str = "", hide_unanalyzed: bool = False,
    date_source: str = "metadata", date_year: str = "", date_month: str = "",
    date_day: str = "", date_unknown: bool = False, space: str = "all",
) -> dict[str, Any]:
    """Read the single unified main-category / work-status projection."""
    if scope not in {"active", "archived", "all"}:
        raise ValueError(f"unknown scope: {scope}")
    if classification:
        classification = normalize_classification_scope(classification)
    if status and status not in ORGANIZATION_STATUSES:
        raise ValueError(f"unknown organization status: {status}")
    if category and category not in MAIN_CATEGORIES:
        raise ValueError(f"unknown main category: {category}")
    if category_source and category_source not in {"manual", "archive", "model", "fallback"}:
        raise ValueError(f"unknown category source: {category_source}")
    if date_source not in {"metadata", "file-mtime"}:
        raise ValueError("unknown date source")
    if date_year and not (len(date_year) == 4 and date_year.isdigit()):
        raise ValueError("invalid date year")
    if date_month and date_month not in {f"{value:02d}" for value in range(1, 13)}:
        raise ValueError("invalid date month")
    if date_day and not (len(date_day) == 2 and date_day.isdigit() and 1 <= int(date_day) <= 31):
        raise ValueError("invalid date day")
    order_by = {
        "recent": "COALESCE(q.organization_updated_at, q.classified_at, q.last_seen_at) DESC, q.relative_path",
        "oldest": "COALESCE(q.organization_updated_at, q.classified_at, q.last_seen_at), q.relative_path",
        "path-asc": "q.relative_path COLLATE NOCASE, q.sha256",
        "path-desc": "q.relative_path COLLATE NOCASE DESC, q.sha256",
        "category": "q.category, q.relative_path COLLATE NOCASE",
    }
    if sort not in order_by:
        raise ValueError(f"unknown organization sort: {sort}")
    limit = min(max(int(limit), 1), 200)
    offset = max(int(offset), 0)
    conditions = [space_filter_sql(space, "q")]
    parameters: list[Any] = [source_id, source_id]
    if scope == "active":
        conditions.append("q.has_active = 1")
    elif scope == "archived":
        conditions.append("q.has_active = 0 AND q.is_archived = 1")
    else:
        conditions.append("(q.has_active = 1 OR q.is_archived = 1)")
    if status:
        conditions.append("q.status = ?")
        parameters.append(status)
    if classification == "uncategorized":
        conditions.append("q.status IN ('pending', 'deferred')")
    elif classification == "categorized":
        conditions.append("q.status = 'done'")
    if hide_unanalyzed:
        conditions.append(analyzed_or_unsupported_condition("q", "q"))
    if date_unknown:
        if date_source == "file-mtime":
            conditions.append("0 = 1")
        else:
            conditions.append(
                "NOT EXISTS (SELECT 1 FROM asset_metadata am WHERE am.source_id = q.source_id "
                "AND am.sha256 = q.sha256 AND am.taken_at IS NOT NULL "
                "AND TRIM(am.taken_at) <> '' "
                "AND substr(am.taken_at, 1, 4) GLOB '[0-9][0-9][0-9][0-9]')"
            )
    elif date_year:
        if date_source == "file-mtime":
            parts = [
                "am.source_id = q.source_id", "am.sha256 = q.sha256", "am.state = 'active'",
                "am.media_kind = 'image'",
                "strftime('%Y', am.mtime_ns / 1000000000, 'unixepoch') = ?",
            ]
            parameters.append(date_year)
            if date_month:
                parts.append("strftime('%m', am.mtime_ns / 1000000000, 'unixepoch') = ?")
                parameters.append(date_month)
            if date_day:
                parts.append("strftime('%d', am.mtime_ns / 1000000000, 'unixepoch') = ?")
                parameters.append(date_day)
            conditions.append("EXISTS (SELECT 1 FROM assets am WHERE " + " AND ".join(parts) + ")")
        else:
            parts = [
                "am.source_id = q.source_id", "am.sha256 = q.sha256",
                "am.taken_at IS NOT NULL", "TRIM(am.taken_at) <> ''",
                "substr(am.taken_at, 1, 4) = ?",
            ]
            parameters.append(date_year)
            if date_month:
                parts.append("substr(am.taken_at, 6, 2) = ?")
                parameters.append(date_month)
            if date_day:
                parts.append("substr(am.taken_at, 9, 2) = ?")
                parameters.append(date_day)
            conditions.append(
                "EXISTS (SELECT 1 FROM asset_metadata am WHERE " + " AND ".join(parts) + ")"
            )
    if category:
        conditions.append("q.category = ?")
        parameters.append(category)
    if category_source:
        conditions.append("q.category_source = ?")
        parameters.append(category_source)
    if sha256s is not None:
        selected = list(dict.fromkeys(str(value) for value in sha256s))
        if not selected:
            return {"total": 0, "offset": offset, "limit": limit, "items": []}
        placeholders = ",".join("?" for _ in selected)
        conditions.append(f"q.sha256 IN ({placeholders})")
        parameters.extend(selected)
    if search:
        escaped = search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        pattern = f"%{escaped}%"
        conditions.append(
            "(COALESCE(q.relative_path, '') LIKE ? ESCAPE '\\' "
            "OR COALESCE(q.summary, '') LIKE ? ESCAPE '\\' "
            "OR COALESCE(q.content_type, '') LIKE ? ESCAPE '\\')"
        )
        parameters.extend([pattern, pattern, pattern])
    where_sql = " AND ".join(conditions)
    total = int(
        connection.execute(
            f"SELECT COUNT(*) FROM ({ORGANIZATION_PROJECTION_SQL}) q WHERE {where_sql}",
            parameters,
        ).fetchone()[0]
    )
    rows = connection.execute(
        f"SELECT * FROM ({ORGANIZATION_PROJECTION_SQL}) q WHERE {where_sql} "
        f"ORDER BY {order_by[sort]} LIMIT ? OFFSET ?",
        [*parameters, limit, offset],
    ).fetchall()
    return {
        "total": total,
        "offset": offset,
        "limit": limit,
        "classification": classification or "all",
        "items": [organization_item(row) for row in rows],
    }


def organization_scope_condition(scope: str) -> str:
    if scope == "active":
        return "q.has_active = 1"
    if scope == "archived":
        return "q.has_active = 0 AND q.is_archived = 1"
    if scope == "all":
        return "(q.has_active = 1 OR q.is_archived = 1)"
    raise ValueError(f"unknown scope: {scope}")


def normalize_classification_scope(value: Any, default: str = "uncategorized") -> str:
    """Normalize the human organization axis, independent from physical scope."""
    classification = str(value or "").strip().lower() or default
    if classification not in CLASSIFICATION_SCOPES:
        raise ValueError("未知分类范围：仅支持 uncategorized、categorized、all")
    return classification


def classification_done_predicate(alias: str = "a") -> str:
    """SQL predicate that is true when content is already categorized (done).

    Manual state wins; legacy physical archive counts as done by default; every
    other case (including deferred) is treated as uncategorized. This is a
    separate axis from scope_condition, which describes physical location.
    """
    archived = (
        f"EXISTS (SELECT 1 FROM archive_items ai WHERE ai.source_id = {alias}.source_id "
        f"AND ai.sha256 = {alias}.sha256 AND ai.state = 'archived')"
    )
    manual = (
        f"(SELECT os.status FROM organization_state os "
        f"WHERE os.source_id = {alias}.source_id AND os.sha256 = {alias}.sha256)"
    )
    return (
        f"COALESCE({manual}, CASE WHEN {archived} THEN 'done' ELSE 'pending' END) = 'done'"
    )


def classification_scope_condition(classification: str, alias: str = "a") -> str:
    """SQL predicate for 未分类 / 已分类 / 全部, orthogonal to active/archived/all."""
    classification = normalize_classification_scope(classification, default="all")
    if classification == "uncategorized":
        return f"NOT ({classification_done_predicate(alias)})"
    if classification == "categorized":
        return classification_done_predicate(alias)
    return "1 = 1"


def analyzed_or_unsupported_condition(content_alias: str, asset_alias: str) -> str:
    """Predicate for "hide unanalyzed" that keeps content with an effective result.

    Content counts as analyzed when the base classifier succeeded
    (``content_status = 'classified'``) or when any ``specialized_analysis`` row
    succeeded, including a successful OCR pass with no recognised text. Failed
    or still-queued records never count, and neither do metadata, perceptual
    hashes or thumbnails (they live in separate tables). Plain ``unsupported``
    content cannot be analyzed at all, so it is always retained instead of
    being hidden forever. ``content_alias`` names the CTE row exposing
    ``content_status``; ``asset_alias`` names the assets row carrying
    ``source_id``/``sha256`` for the specialized lookup.
    """
    return (
        f"({content_alias}.content_status IN ('classified', 'unsupported') "
        f"OR EXISTS (SELECT 1 FROM specialized_analysis sk "
        f"WHERE sk.source_id = {asset_alias}.source_id "
        f"AND sk.sha256 = {asset_alias}.sha256 AND sk.status = 'succeeded'))"
    )


def organization_counts(
    connection: sqlite3.Connection, source_id: int, scope: str = "all",
    classification: str = "", *, space: str = "all", include_covers: bool = True,
) -> dict[str, Any]:
    """Main-category and work-status counts for the album entry points."""
    where_sql = organization_scope_condition(scope) + " AND " + space_filter_sql(space, "q")
    if classification:
        classification = normalize_classification_scope(classification)
        if classification == "uncategorized":
            where_sql += " AND q.status IN ('pending', 'deferred')"
        elif classification == "categorized":
            where_sql += " AND q.status = 'done'"
    candidates_sql = """GROUP_CONCAT(CASE WHEN EXISTS (
        SELECT 1 FROM assets a INDEXED BY assets_sha256_idx
        WHERE a.source_id = q.source_id AND a.sha256 = q.sha256
          AND a.media_kind = 'image' AND (a.state = 'active' OR q.has_active = 0)
    ) THEN q.sha256 END)""" if include_covers else "NULL"
    rows = connection.execute(
        f"""SELECT q.category, q.category_source, q.status, COUNT(*) AS count,
                   {candidates_sql} AS cover_candidates
            FROM ({ORGANIZATION_PROJECTION_SQL}) q WHERE {where_sql}
            GROUP BY q.category, q.category_source, q.status""",
        (source_id, source_id),
    ).fetchall()
    category_totals = {key: 0 for key in MAIN_CATEGORIES}
    status_totals = {key: 0 for key in ORGANIZATION_STATUSES}
    category_sources = {"manual": 0, "archive": 0, "model": 0, "fallback": 0}
    manual_category_counts = {key: 0 for key in MAIN_CATEGORIES}
    category_candidates: dict[str, list[str]] = {}
    total = 0
    for row in rows:
        count = int(row["count"])
        category = str(row["category"])
        status = str(row["status"])
        source = str(row["category_source"])
        total += count
        category_totals[category] = category_totals.get(category, 0) + count
        if row["cover_candidates"]:
            category_candidates.setdefault(category, []).extend(row["cover_candidates"].split(","))
        status_totals[status] = status_totals.get(status, 0) + count
        category_sources[source] = category_sources.get(source, 0) + count
        if source == "manual":
            manual_category_counts[category] = manual_category_counts.get(category, 0) + count
    uncategorized_total = status_totals.get("pending", 0) + status_totals.get("deferred", 0)
    category_covers = best_cover_ranks(connection, source_id, category_candidates)
    return {
        "scope": scope,
        "classification": classification or "all",
        "total": total,
        "allCover": cover_fields(min(category_covers.values(), default=None)),
        "classificationTotals": {
            "uncategorized": uncategorized_total,
            "categorized": status_totals.get("done", 0),
            "all": total,
        },
        "categories": [
            {
                "key": key,
                "label": MAIN_CATEGORY_LABELS[key],
                "count": category_totals.get(key, 0),
                **cover_fields(category_covers.get(key)),
            }
            for key in MAIN_CATEGORIES
        ],
        "manualCategories": [
            {"key": key, "label": MAIN_CATEGORY_LABELS[key], "count": manual_category_counts[key]}
            for key in MAIN_CATEGORIES
        ],
        "statuses": [
            {
                "key": key,
                "label": ORGANIZATION_STATUS_LABELS[key],
                "count": status_totals.get(key, 0),
            }
            for key in ORGANIZATION_STATUSES
        ],
        "categorySources": category_sources,
    }


def register_model_profile(
    connection: sqlite3.Connection, profile_key: str, analysis_kind: str,
    model_id: str, model_revision: str, preprocessing_version: int,
    result_schema_version: int, profile: dict[str, Any],
) -> None:
    """Enable one exact profile for a role without deleting previous profiles or evidence."""
    now = utc_now()
    connection.execute(
        "UPDATE model_profiles SET enabled = 0 WHERE analysis_kind = ? AND profile_key <> ?",
        (analysis_kind, profile_key),
    )
    connection.execute(
        """
        INSERT INTO model_profiles(
          profile_key, analysis_kind, model_id, model_revision,
          preprocessing_version, result_schema_version, profile_json,
          enabled, registered_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?)
        ON CONFLICT(profile_key) DO UPDATE SET
          analysis_kind = excluded.analysis_kind,
          model_id = excluded.model_id,
          model_revision = excluded.model_revision,
          preprocessing_version = excluded.preprocessing_version,
          result_schema_version = excluded.result_schema_version,
          profile_json = excluded.profile_json,
          enabled = 1
        """,
        (
            profile_key, analysis_kind, model_id, model_revision,
            int(preprocessing_version), int(result_schema_version),
            json.dumps(profile, ensure_ascii=False, sort_keys=True), now,
        ),
    )
    connection.commit()


def append_analysis_run(
    connection: sqlite3.Connection, source_id: int, sha256: str,
    profile_key: str, status: str, provider: str,
    result: dict[str, Any] | None, error: str | None, analyzed_at: str,
) -> None:
    """Keep every execution while specialized_analysis remains the current materialized result."""
    connection.execute(
        """
        INSERT INTO analysis_run_history(
          source_id, sha256, profile_key, status, provider,
          result_json, error, analyzed_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            source_id, sha256, profile_key, status, provider,
            None if result is None else json.dumps(result, ensure_ascii=False, sort_keys=True),
            error, analyzed_at,
        ),
    )


def invalidate_stale_classifications(connection: sqlite3.Connection) -> None:
    connection.execute(
        """
        UPDATE assets SET classification_status = 'pending', classification_error = NULL
        WHERE state = 'active' AND classifier_supported = 1
          AND classification_status IN ('classified', 'error')
          AND (
              classification_schema_version < ?
              OR preprocessing_version < CASE
                  WHEN extension IN ('.heic', '.heif') THEN ? ELSE ? END
          )
        """,
        (
            CLASSIFICATION_SCHEMA_VERSION,
            HEIF_PREPROCESSING_VERSION,
            DEFAULT_PREPROCESSING_VERSION,
        ),
    )
    connection.execute(
        """
        UPDATE assets SET model = NULL, model_version = NULL, content_type = NULL,
            capture_type = NULL, visual_medium = NULL, artwork_presence = NULL,
            purpose_tags_json = NULL,
            subject_tags_json = NULL, scene_tags_json = NULL, document_tags_json = NULL,
            ui_tags_json = NULL, privacy_signals_json = NULL, quality_tags_json = NULL,
            artwork_tags_json = NULL, sensitivity = NULL, metadata_status = NULL,
            content_confidence = NULL, sensitivity_confidence = NULL,
            real_person = NULL, is_meme = NULL, meme_confidence = NULL,
            face_candidate = NULL, artwork_candidate = NULL, review_required = NULL,
            summary = NULL, signals_json = NULL, classified_at = NULL,
            classification_error = NULL
        WHERE classification_status = 'pending'
          AND (model IS NOT NULL OR content_type IS NOT NULL OR capture_type IS NOT NULL)
        """,
    )
    connection.commit()


def resolve_source(raw_path: str, database_path: Path | None = None) -> Path:
    source = Path(raw_path).resolve(strict=True)
    if not source.is_dir():
        raise ValueError(f"source is not a directory: {source}")
    if database_path is not None and database_path.is_relative_to(source):
        raise ValueError("catalog database cannot be stored inside the source directory")
    return source


def iter_source_files(source: Path) -> Iterable[Path]:
    def fail(error):
        raise error

    for current, directory_names, file_names in os.walk(source, followlinks=False, onerror=fail):
        current_path = Path(current)
        for name in directory_names:
            if (current_path / name).is_symlink():
                raise ValueError(f"source contains a symbolic link: {current_path / name}")
        for name in file_names:
            path = current_path / name
            if path.is_symlink():
                raise ValueError(f"source contains a symbolic link: {path}")
            if path.is_file():
                yield path


def scan_files(source: Path, directory: Path):
    try:
        paths = sorted(iter_source_files(directory), key=lambda item: item.as_posix().casefold())
    except OSError:
        if not re.match(r"^/mnt/[a-z]/", str(directory)):
            raise
        from windows_scan import inventory

        entries = sorted(inventory(directory), key=lambda item: item["path"].casefold())
        for entry in entries:
            path = directory / entry["path"]
            relative = path.relative_to(source).as_posix()
            if entry["sha256"]:
                mtime_ns = (entry["ticks"] - 621355968000000000) * 100
                yield path, relative, entry["size"], mtime_ns, entry["sha256"]
            else:
                stat = path.stat()
                yield path, relative, stat.st_size, stat.st_mtime_ns, None
        return
    for path in paths:
        stat = path.stat()
        yield path, path.relative_to(source).as_posix(), stat.st_size, stat.st_mtime_ns, None


def hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def ensure_source(connection: sqlite3.Connection, identity: str, linux_root: Path) -> int:
    row = connection.execute("SELECT id FROM sources WHERE identity=?", (identity,)).fetchone()
    if row is not None:
        connection.execute("UPDATE sources SET linux_root=? WHERE id=?", (str(linux_root), row[0]))
        return int(row[0])
    # A deleted source ID must never be reassigned to another gallery.
    next_id = int(connection.execute("SELECT coalesce(max(id),0) + 1 FROM sources").fetchone()[0])
    if connection.execute("SELECT 1 FROM sqlite_schema WHERE name='deleted_source_ids'").fetchone():
        next_id = max(next_id, int(connection.execute(
            "SELECT coalesce(max(id),0) + 1 FROM deleted_source_ids"
        ).fetchone()[0]))
    connection.execute("INSERT INTO sources(id,identity,linux_root,created_at) VALUES (?,?,?,?)",
                       (next_id, identity, str(linux_root), utc_now()))
    return next_id


def enable_line_buffered_stdio() -> None:
    """Flush every progress line even when stdout is a pipe (console task log)."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(line_buffering=True)
        except (ValueError, OSError):
            pass


def scope_condition(scope: str, alias: str = "a") -> str:
    """SQL predicate for active-only, archived-only or both content scopes."""
    archived = (
        f"EXISTS (SELECT 1 FROM archive_items ai WHERE ai.source_id = {alias}.source_id "
        f"AND ai.sha256 = {alias}.sha256 AND ai.state = 'archived')"
    )
    if scope == "active":
        return f"{alias}.state = 'active'"
    if scope == "archived":
        return f"{alias}.state = 'missing' AND {archived}"
    if scope == "all":
        return f"({alias}.state = 'active' OR ({alias}.state = 'missing' AND {archived}))"
    raise ValueError(f"unknown scope: {scope}")


def content_path_candidates(
    connection: sqlite3.Connection, source_id: int, source_root: Path,
    sha256: str | None = None, *, ingest_selected: bool = False,
) -> Iterable[tuple[str, Path, str]]:
    """List active paths first, then the most recent archived copies."""
    sha_filter = "AND sha256 = ?" if sha256 is not None else ""
    if ingest_selected:
        sha_filter += " AND sha256 IN (SELECT sha256 FROM temp.ingest_selection)"
    parameters = (source_id, sha256) if sha256 is not None else (source_id,)
    active_filter = "" if sha256 is not None else "AND media_kind = 'image'"
    for row in connection.execute(
        f"""SELECT sha256, relative_path, NULL AS archive_root, NULL AS batch_name, 0 AS archived, 0 AS archive_id
            FROM assets WHERE source_id = ? AND state = 'active' {active_filter} {sha_filter}
            UNION ALL
            SELECT i.sha256, i.original_relative_path, b.archive_root, b.name, 1, i.id
            FROM archive_items i JOIN archive_batches b ON b.id = i.batch_id
            WHERE i.source_id = ? AND i.state = 'archived' {sha_filter}
            ORDER BY sha256, archived, archive_id DESC, relative_path""",
        parameters + parameters,
    ):
        root = source_root
        if row["archive_root"] is not None:
            root = Path(row["archive_root"]) / row["batch_name"]
        yield row["sha256"], root, row["relative_path"]


def existing_content_path(root: Path, relative_path: str) -> Path | None:
    """Return an existing regular file contained by its source or archive root."""
    root = root.resolve()
    unresolved = root / relative_path
    try:
        candidate = unresolved.resolve(strict=True)
        if candidate == unresolved and candidate.is_relative_to(root) and candidate.is_file():
            return candidate
    except (OSError, RuntimeError):
        pass
    return None


def archived_source_path(
    connection: sqlite3.Connection, source_id: int, sha256: str, relative_path: str,
) -> Path | None:
    """Return the archived file location for a moved item, if the file still exists."""
    row = connection.execute(
        """SELECT b.archive_root, b.name, i.original_relative_path FROM archive_items i
           JOIN archive_batches b ON b.id = i.batch_id
           WHERE i.source_id = ? AND i.sha256 = ? AND i.original_relative_path = ?
             AND i.state = 'archived'
           ORDER BY i.id DESC LIMIT 1""",
        (source_id, sha256, relative_path),
    ).fetchone()
    if row is None:
        row = connection.execute(
            """SELECT b.archive_root, b.name, i.original_relative_path FROM archive_items i
               JOIN archive_batches b ON b.id = i.batch_id
               WHERE i.source_id = ? AND i.sha256 = ? AND i.state = 'archived'
               ORDER BY i.id DESC LIMIT 1""",
            (source_id, sha256),
        ).fetchone()
    if row is None:
        return None
    return existing_content_path(Path(str(row["archive_root"])) / str(row["name"]), row["original_relative_path"])


def resolve_content_file(
    root: Path, relative_path: str, expected_sha256: str,
    connection: sqlite3.Connection | None = None, source_id: int | None = None,
) -> Path:
    """Resolve a catalog path from the library root, falling back to the archive."""
    unresolved = root / relative_path
    try:
        candidate = unresolved.resolve(strict=True)
        if (
            candidate == unresolved and candidate != root
            and candidate.is_relative_to(root) and candidate.is_file()
            and hash_file(candidate) == expected_sha256
        ):
            return candidate
    except OSError:
        pass
    if connection is not None and source_id is not None:
        archived = archived_source_path(connection, source_id, expected_sha256, relative_path)
        if archived is not None and hash_file(archived) == expected_sha256:
            return archived
    raise FileNotFoundError(relative_path)


def reuse_classifications_by_hash(
    connection: sqlite3.Connection, source_id: int
) -> int:
    """Copy a current classification to active paths with identical file bytes."""
    donors: dict[str, sqlite3.Row] = {}
    donor_rows = connection.execute(
        """
        SELECT * FROM assets
        WHERE source_id = ? AND classification_status = 'classified'
          AND classification_schema_version = ?
        ORDER BY CASE state WHEN 'active' THEN 0 ELSE 1 END,
                 classified_at DESC, id
        """,
        (source_id, CLASSIFICATION_SCHEMA_VERSION),
    ).fetchall()
    for donor in donor_rows:
        if int(donor["preprocessing_version"]) >= required_preprocessing_version(
            str(donor["extension"])
        ):
            donors.setdefault(str(donor["sha256"]), donor)

    assignments = ", ".join(f"{column} = ?" for column in CLASSIFICATION_COPY_COLUMNS)
    candidates = connection.execute(
        """
        SELECT id, sha256, extension FROM assets
        WHERE source_id = ? AND state = 'active' AND classifier_supported = 1
          AND NOT (
              classification_status = 'classified'
              AND classification_schema_version = ?
          )
        """,
        (source_id, CLASSIFICATION_SCHEMA_VERSION),
    ).fetchall()
    reused = 0
    for candidate in candidates:
        donor = donors.get(str(candidate["sha256"]))
        if donor is None or int(donor["preprocessing_version"]) < required_preprocessing_version(
            str(candidate["extension"])
        ):
            continue
        values = [donor[column] for column in CLASSIFICATION_COPY_COLUMNS]
        connection.execute(
            f"UPDATE assets SET {assignments} WHERE id = ?",
            (*values, candidate["id"]),
        )
        reused += 1
    return reused


def active_content_counts(
    connection: sqlite3.Connection, source_id: int
) -> tuple[int, int]:
    row = connection.execute(
        """
        SELECT COUNT(*) AS path_count, COUNT(DISTINCT sha256) AS content_count
        FROM assets WHERE source_id = ? AND state = 'active'
        """,
        (source_id,),
    ).fetchone()
    return int(row["content_count"]), int(row["path_count"] - row["content_count"])


def insert_asset(connection, source_id, relative_path, sha256, size_bytes, mtime_ns, now, run_id):
    extension = Path(relative_path).suffix.lower()
    supported = int(extension in SUPPORTED_VISION_EXTENSIONS)
    return connection.execute("""
        INSERT INTO assets(source_id, relative_path, size_bytes, mtime_ns, sha256, extension,
            media_kind, classifier_supported, state, first_seen_at, last_seen_at, last_seen_run_id, classification_status)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?, ?, ?)
    """, (source_id, relative_path, size_bytes, mtime_ns, sha256, extension,
          "image" if extension in IMAGE_EXTENSIONS else "other", supported,
          now, now, run_id, "pending" if supported else "unsupported")).lastrowid


def latest_asset_run(connection, source_id, now):
    run_id = connection.execute("SELECT max(id) FROM scan_runs WHERE source_id=?", (source_id,)).fetchone()[0]
    if run_id is not None:
        return run_id
    return connection.execute("""
        INSERT INTO scan_runs(source_id, started_at, completed_at, status) VALUES (?, ?, ?, 'complete')
    """, (source_id, now, now)).lastrowid


def command_scan(arguments: argparse.Namespace) -> dict[str, Any]:
    connection, database_path = connect_database(arguments.database)
    source = resolve_source(arguments.source, database_path)
    sub_scope = getattr(arguments, "sub_scope", "")
    directory = source
    path_filter = ""
    path_parameters = ()
    if sub_scope:
        from library_registry import paths_below, resolve_directory

        try:
            directory = resolve_directory(source, sub_scope)
        except (OSError, ValueError):
            connection.close()
            raise
        path_filter = " AND relative_path COLLATE BINARY >= ? AND relative_path COLLATE BINARY < ?"
        path_parameters = paths_below(sub_scope)
    now = utc_now()
    try:
        def scan_state():
            source_row = connection.execute("SELECT id, linux_root FROM sources WHERE identity = ?",
                                            (arguments.source_identity,)).fetchone()
            rows = {}
            if source_row is not None:
                rows = {
                    row["relative_path"]: row
                    for row in connection.execute(
                        "SELECT id, relative_path, size_bytes, mtime_ns, sha256, state, "
                        "last_seen_run_id, classification_status FROM assets WHERE source_id = ?" + path_filter,
                        (source_row["id"], *path_parameters),
                    )
                }
            ignored = {str(row[0]) for row in connection.execute("SELECT sha256 FROM ignored_contents")}
            transferred = {row[0] for row in connection.execute(
                "SELECT sha256 FROM transferred_contents WHERE from_source_id=?",
                (source_row["id"] if source_row else None,),
            )}
            return source_row, rows, ignored, transferred

        with connection:
            connection.execute("BEGIN")
            initial_source, existing, ignored_hashes, transferred_hashes = scan_state()
            if sub_scope and (initial_source is None or Path(initial_source["linux_root"]) != source):
                raise ValueError("扫描根目录与登记的图库不符")
            expected = os.environ.get("IMAGE_LIBRARY_REVIEW_TARGET")
            if expected and str(directory) != expected:
                raise ValueError("扫描目标目录已改变")

        observations = []
        counts = {"files": 0, "supported": 0, "new": 0, "changed": 0, "unchanged": 0, "ignored": 0, "transferred": 0}
        limit = getattr(arguments, "limit", 0)
        report_progress = os.environ.get("IMAGE_LIBRARY_INGEST_SCAN") == "1"
        if report_progress:
            import timing_events
        checked = 0
        for path, relative_path, size_bytes, mtime_ns, native_hash in scan_files(source, directory):
            checked += 1
            if report_progress and checked % 128 == 0:
                timing_events.progress(checked)
            previous = existing.get(relative_path)
            if previous is not None and previous['state'] == 'trashed':
                if previous["sha256"] in transferred_hashes:
                    counts["files"] += 1
                    counts["transferred"] += 1
                continue
            same_metadata = (
                previous is not None
                and int(previous["size_bytes"]) == size_bytes
                and int(previous["mtime_ns"]) == mtime_ns
            )
            if limit and same_metadata and previous["state"] == "active" and previous["sha256"] not in transferred_hashes:
                continue
            if limit and counts["files"] - counts["ignored"] - counts["transferred"] >= limit:
                break
            digest = previous["sha256"] if same_metadata else native_hash or hash_file(path)
            extension = path.suffix.lower()
            media_kind = "image" if extension in IMAGE_EXTENSIONS else "other"
            classifier_supported = int(extension in SUPPORTED_VISION_EXTENSIONS)
            counts["files"] += 1
            counts["supported"] += classifier_supported

            if digest in transferred_hashes:
                counts["transferred"] += 1
                continue
            if digest in ignored_hashes:
                counts["ignored"] += 1
                continue

            observations.append((previous, relative_path, size_bytes, mtime_ns, digest,
                                 extension, media_kind, classifier_supported))

        connection.execute("BEGIN IMMEDIATE")
        if sub_scope:
            resolve_directory(source, sub_scope)
        if scan_state() != (initial_source, existing, ignored_hashes, transferred_hashes):
            raise RuntimeError("Catalog changed during enumeration; retry the scan")
        source_id = ensure_source(connection, arguments.source_identity, source)
        cursor = connection.execute(
            "INSERT INTO scan_runs(source_id, started_at, status) VALUES (?, ?, 'running')",
            (source_id, now),
        )
        run_id = int(cursor.lastrowid)
        for (previous, relative_path, size_bytes, mtime_ns, digest,
             extension, media_kind, classifier_supported) in observations:
            if previous is None:
                counts["new"] += 1
                insert_asset(connection, source_id, relative_path, digest, size_bytes, mtime_ns, now, run_id)
                continue

            content_changed = digest != previous["sha256"]
            if content_changed:
                counts["changed"] += 1
                classification_status = "pending" if classifier_supported else "unsupported"
                connection.execute(
                    """
                    UPDATE assets SET
                        size_bytes = ?, mtime_ns = ?, sha256 = ?, extension = ?,
                        media_kind = ?, classifier_supported = ?, state = 'active',
                        last_seen_at = ?, last_seen_run_id = ?, classification_status = ?,
                        classification_schema_version = 0, preprocessing_version = 0,
                        model = NULL, model_version = NULL, content_type = NULL,
                        capture_type = NULL, visual_medium = NULL, artwork_presence = NULL,
                        purpose_tags_json = NULL, subject_tags_json = NULL,
                        scene_tags_json = NULL, document_tags_json = NULL,
                        ui_tags_json = NULL, privacy_signals_json = NULL,
                        quality_tags_json = NULL, artwork_tags_json = NULL,
                        sensitivity = NULL, metadata_status = NULL,
                        content_confidence = NULL, sensitivity_confidence = NULL,
                        real_person = NULL, is_meme = NULL, meme_confidence = NULL,
                        face_candidate = NULL,
                        artwork_candidate = NULL, review_required = NULL, summary = NULL,
                        signals_json = NULL, classified_at = NULL, classification_error = NULL
                    WHERE id = ?
                    """,
                    (
                        size_bytes, mtime_ns, digest, extension, media_kind,
                        classifier_supported, now, run_id, classification_status, previous["id"],
                    ),
                )
            else:
                counts["unchanged"] += 1
                classification_status = previous["classification_status"]
                if classifier_supported and classification_status == "unsupported":
                    classification_status = "pending"
                elif not classifier_supported:
                    classification_status = "unsupported"
                connection.execute(
                    """
                    UPDATE assets SET size_bytes = ?, mtime_ns = ?, extension = ?,
                        media_kind = ?, classifier_supported = ?, state = 'active',
                        last_seen_at = ?, last_seen_run_id = ?, classification_status = ?
                    WHERE id = ?
                    """,
                    (
                        size_bytes, mtime_ns, extension, media_kind,
                        classifier_supported, now, run_id, classification_status, previous["id"],
                    ),
                )

        # A bounded scan has not refreshed every existing row's last-seen marker.
        missing_count = 0 if limit else int(
            connection.execute(
                "SELECT COUNT(*) FROM assets WHERE source_id = ? AND last_seen_run_id <> ? AND state = 'active'" + path_filter,
                (source_id, run_id, *path_parameters),
            ).fetchone()[0]
        )
        if not limit:
            connection.execute(
                "UPDATE assets SET state = 'missing' WHERE source_id = ? AND last_seen_run_id <> ? AND state = 'active'" + path_filter,
                (source_id, run_id, *path_parameters),
            )
        reused_classifications = 0 if limit or sub_scope else reuse_classifications_by_hash(connection, source_id)
        if sub_scope:
            unique_content_count, active_paths = connection.execute(
                "SELECT count(DISTINCT sha256), count(*) FROM assets WHERE source_id=? AND state='active'" + path_filter,
                (source_id, *path_parameters),
            ).fetchone()
            duplicate_path_count = active_paths - unique_content_count
        else:
            unique_content_count, duplicate_path_count = active_content_counts(connection, source_id)
        completed_at = utc_now()
        connection.execute(
            """
            UPDATE scan_runs SET completed_at = ?, status = 'complete', file_count = ?,
                new_count = ?, changed_count = ?, unchanged_count = ?, missing_count = ?
            WHERE id = ?
            """,
            (
                completed_at, counts["files"], counts["new"], counts["changed"],
                counts["unchanged"], missing_count, run_id,
            ),
        )
        if not sub_scope:
            connection.execute(
                "UPDATE sources SET last_scan_at = ? WHERE id = ?", (completed_at, source_id)
            )
        connection.commit()
        if report_progress:
            timing_events.progress(checked, written=counts["new"] + counts["changed"],
                                   skipped=counts["ignored"] + counts["transferred"] + counts["unchanged"], failed=0)
        return {
            "database": str(database_path),
            "sourceIdentity": arguments.source_identity,
            "sourceRoot": str(source),
            "scanRunId": run_id,
            "fileCount": counts["files"],
            "supportedCount": counts["supported"],
            "newCount": counts["new"],
            "changedCount": counts["changed"],
            "unchangedCount": counts["unchanged"],
            "missingCount": missing_count,
            "boundedScan": bool(limit),
            "ignoredCount": counts["ignored"],
            "transferredCount": counts["transferred"],
            **({"message": f'{counts["transferred"]} 张已移到其他图库，已跳过'} if counts["transferred"] else {}),
            "reusedClassificationCount": reused_classifications,
            "uniqueContentCount": unique_content_count,
            "duplicatePathCount": duplicate_path_count,
        }
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def get_source_id(connection: sqlite3.Connection, identity: str) -> int:
    row = connection.execute("SELECT id FROM sources WHERE identity = ?", (identity,)).fetchone()
    if row is None:
        raise ValueError(f"source has not been scanned: {identity}")
    return int(row[0])


def normalize_relative_filter(raw_path: str | None) -> str | None:
    if not raw_path:
        return None
    normalized = raw_path.replace("\\", "/").strip("/")
    parts = normalized.split("/")
    if not normalized or ".." in parts or "." in parts:
        raise ValueError("input path must be a safe source-relative path")
    return normalized


def classification_pending_filter(source_id: int, arguments: argparse.Namespace) -> tuple[str, list[Any]]:
    relative_filter = normalize_relative_filter(arguments.input_path)
    classification_sql = classification_scope_condition(
        getattr(arguments, "classification", "uncategorized"), "assets"
    )
    conditions = [
        "source_id = ?", "state = 'active'", "classifier_supported = 1", classification_sql,
    ]
    parameters: list[Any] = [source_id]
    if arguments.retry_errors:
        conditions.append("classification_status = 'error'")
    elif not arguments.force:
        conditions.append("classification_status = 'pending'")
    if relative_filter:
        conditions.append("(relative_path = ? OR relative_path LIKE ? ESCAPE '\\')")
        escaped = relative_filter.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        parameters.extend([relative_filter, escaped + "/%"])
    if getattr(arguments, "extension", None):
        extensions = []
        for raw_extension in arguments.extension:
            extension = "." + raw_extension.strip().lstrip(".").lower()
            if extension not in SUPPORTED_VISION_EXTENSIONS:
                raise ValueError(f"unsupported extension filter: {raw_extension}")
            if extension not in extensions:
                extensions.append(extension)
        placeholders = ",".join("?" for _ in extensions)
        conditions.append(f"extension IN ({placeholders})")
        parameters.extend(extensions)
    return " AND ".join(conditions), parameters


def command_pending(arguments: argparse.Namespace) -> dict[str, Any]:
    connection, database_path = connect_database(arguments.database)
    try:
        source_id = get_source_id(connection, arguments.source_identity)
        connection.execute("BEGIN IMMEDIATE")
        reused_classifications = reuse_classifications_by_hash(connection, source_id)
        connection.commit()
        where_sql, parameters = classification_pending_filter(source_id, arguments)
        classification_sql = classification_scope_condition(getattr(arguments, "classification", "uncategorized"), "assets")
        rows = connection.execute(
            "SELECT relative_path, sha256, size_bytes FROM assets WHERE "
            + where_sql
            + " ORDER BY relative_path",
            parameters,
        ).fetchall()
        unique_rows: list[sqlite3.Row] = []
        seen_hashes: set[str] = set()
        for row in rows:
            digest = str(row["sha256"])
            if digest not in seen_hashes:
                seen_hashes.add(digest)
                unique_rows.append(row)
        if arguments.random:
            random.SystemRandom().shuffle(unique_rows)
        if arguments.limit != 0:
            unique_rows = unique_rows[:arguments.limit]

        pending_path_total = int(
            connection.execute(
                f"SELECT COUNT(*) FROM assets WHERE source_id = ? AND state = 'active' AND classifier_supported = 1 AND classification_status = 'pending' AND {classification_sql}",
                (source_id,),
            ).fetchone()[0]
        )
        pending_total = int(
            connection.execute(
                f"SELECT COUNT(DISTINCT sha256) FROM assets WHERE source_id = ? AND state = 'active' AND classifier_supported = 1 AND classification_status = 'pending' AND {classification_sql}",
                (source_id,),
            ).fetchone()[0]
        )
        error_path_total = int(
            connection.execute(
                f"SELECT COUNT(*) FROM assets WHERE source_id = ? AND state = 'active' AND classifier_supported = 1 AND classification_status = 'error' AND {classification_sql}",
                (source_id,),
            ).fetchone()[0]
        )
        error_total = int(
            connection.execute(
                f"SELECT COUNT(DISTINCT sha256) FROM assets WHERE source_id = ? AND state = 'active' AND classifier_supported = 1 AND classification_status = 'error' AND {classification_sql}",
                (source_id,),
            ).fetchone()[0]
        )
        return {
            "database": str(database_path),
            "sourceIdentity": arguments.source_identity,
            "pendingTotal": pending_total,
            "pendingPathTotal": pending_path_total,
            "errorTotal": error_total,
            "errorPathTotal": error_path_total,
            "reusedClassificationCount": reused_classifications,
            "selectedCount": len(unique_rows),
            "files": [dict(row) for row in unique_rows],
        }
    finally:
        connection.close()


def command_import(arguments: argparse.Namespace) -> dict[str, Any]:
    connection, database_path = connect_database(arguments.database)
    manifest_path = Path(arguments.manifest).resolve(strict=True)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if int(manifest.get("schemaVersion", 0)) != CLASSIFICATION_SCHEMA_VERSION:
        raise ValueError("unsupported classification manifest schema")
    try:
        connection.execute("BEGIN IMMEDIATE")
        source_id = get_source_id(connection, arguments.source_identity)
        imported = 0
        reused_paths = 0
        skipped = 0
        errors = 0
        entries = list(manifest.get("files", []))
        if arguments.last_only:
            entries = entries[-1:]
        for entry in entries:
            relative_path = normalize_relative_filter(str(entry.get("path", "")))
            row = connection.execute(
                "SELECT id, sha256, extension FROM assets WHERE source_id = ? AND relative_path = ? AND state = 'active'",
                (source_id, relative_path),
            ).fetchone()
            if row is None or (entry.get("sha256") and entry["sha256"] != row["sha256"]):
                skipped += 1
                continue
            preprocessing_version = int(entry.get("preprocessingVersion", 0))
            required_version = required_preprocessing_version(str(row["extension"]))
            if preprocessing_version < required_version:
                skipped += 1
                connection.execute(
                    """
                    UPDATE assets SET classification_status = 'pending',
                        preprocessing_version = 0, classification_error = NULL
                    WHERE source_id = ? AND state = 'active' AND sha256 = ?
                      AND classifier_supported = 1
                    """,
                    (source_id, row["sha256"]),
                )
                continue
            if entry.get("status") != "classified":
                errors += 1
                connection.execute(
                    """
                    UPDATE assets SET classification_status = 'error', preprocessing_version = ?,
                        classification_error = ?
                    WHERE source_id = ? AND state = 'active' AND sha256 = ?
                      AND classifier_supported = 1
                    """,
                    (
                        preprocessing_version,
                        str(entry.get("error", "classification failed")),
                        source_id, row["sha256"],
                    ),
                )
                continue

            purpose_tags = [str(tag) for tag in entry["purposeTags"]]
            subject_tags = [str(tag) for tag in entry["subjectTags"]]
            scene_tags = [str(tag) for tag in entry["sceneTags"]]
            document_tags = [str(tag) for tag in entry["documentTags"]]
            ui_tags = [str(tag) for tag in entry["uiTags"]]
            privacy_signals = [str(tag) for tag in entry["privacySignals"]]
            quality_tags = [str(tag) for tag in entry["qualityTags"]]
            artwork_tags = [str(tag) for tag in entry["artworkTags"]]
            is_meme = "meme" in purpose_tags
            content_type = str(entry["contentType"])
            artwork_presence = derive_artwork_presence(content_type, str(entry["visualMedium"]))
            blocked_artwork_purposes = {"meme", "social_post", "app_ui", "chat", "poster"}
            artwork_candidate = (
                content_type == "artwork"
                and entry["captureType"] != "screenshot"
                and entry["visualMedium"] in {"illustration", "painting", "manga", "3d_render"}
                and not blocked_artwork_purposes.intersection(purpose_tags)
                and "text_heavy" not in subject_tags
            )
            classified_at = utc_now()
            cursor = connection.execute(
                """
                UPDATE assets SET classification_status = 'classified',
                    classification_schema_version = ?, preprocessing_version = ?, model = ?,
                    model_version = ?, content_type = ?, capture_type = ?,
                    visual_medium = ?, artwork_presence = ?, purpose_tags_json = ?, subject_tags_json = ?,
                    scene_tags_json = ?, document_tags_json = ?, ui_tags_json = ?,
                    privacy_signals_json = ?, quality_tags_json = ?, artwork_tags_json = ?,
                    sensitivity = ?,
                    metadata_status = ?, content_confidence = ?,
                    sensitivity_confidence = ?, real_person = ?, is_meme = ?,
                    meme_confidence = ?, face_candidate = ?, artwork_candidate = ?, review_required = ?,
                    summary = ?, signals_json = ?, classified_at = ?,
                    classification_error = NULL
                WHERE source_id = ? AND state = 'active' AND sha256 = ?
                  AND classifier_supported = 1
                """,
                (
                    CLASSIFICATION_SCHEMA_VERSION, preprocessing_version, manifest.get("model"),
                    manifest.get("ollamaVersion"), content_type,
                    entry["captureType"], entry["visualMedium"], artwork_presence,
                    json.dumps(purpose_tags, ensure_ascii=False),
                    json.dumps(subject_tags, ensure_ascii=False),
                    json.dumps(scene_tags, ensure_ascii=False),
                    json.dumps(document_tags, ensure_ascii=False),
                    json.dumps(ui_tags, ensure_ascii=False),
                    json.dumps(privacy_signals, ensure_ascii=False),
                    json.dumps(quality_tags, ensure_ascii=False),
                    json.dumps(artwork_tags, ensure_ascii=False),
                    entry["sensitivity"], entry["metadataStatus"],
                    float(entry["contentConfidence"]), float(entry["sensitivityConfidence"]),
                    entry["realPerson"], int(is_meme), float(entry["memeConfidence"]),
                    int(bool(entry["faceAnalysisCandidate"])),
                    int(artwork_candidate), int(bool(entry["reviewRequired"])),
                    entry.get("summary"), json.dumps(entry.get("signals", []), ensure_ascii=False),
                    classified_at, source_id, row["sha256"],
                ),
            )
            general_result = {
                "contentType": content_type,
                "captureType": str(entry["captureType"]),
                "visualMedium": str(entry["visualMedium"]),
                "artworkPresence": artwork_presence,
                "purposeTags": purpose_tags,
                "subjectTags": subject_tags,
                "sceneTags": scene_tags,
                "documentTags": document_tags,
                "uiTags": ui_tags,
                "privacySignals": privacy_signals,
                "qualityTags": quality_tags,
                "artworkTags": artwork_tags,
                "sensitivity": str(entry["sensitivity"]),
                "metadataStatus": str(entry["metadataStatus"]),
                "contentConfidence": float(entry["contentConfidence"]),
                "sensitivityConfidence": float(entry["sensitivityConfidence"]),
                "realPerson": str(entry["realPerson"]),
                "isMeme": is_meme,
                "memeConfidence": float(entry["memeConfidence"]),
                "faceAnalysisCandidate": bool(entry["faceAnalysisCandidate"]),
                "artworkCandidate": artwork_candidate,
                "reviewRequired": bool(entry["reviewRequired"]),
                "summary": str(entry.get("summary") or ""),
                "signals": list(entry.get("signals", [])),
            }
            ollama_version = str(manifest.get("ollamaVersion") or "unknown")
            model_revision = str(
                manifest.get("modelDigest") or f"legacy-ollama:{ollama_version}"
            )
            upsert_general_vision_evidence(
                connection, source_id, str(row["sha256"]),
                str(manifest.get("model") or "unknown-general-vision-model"),
                model_revision, preprocessing_version, classified_at, general_result,
                ollama_version,
            )
            imported += 1
            reused_paths += max(0, int(cursor.rowcount) - 1)
        connection.commit()
        return {
            "database": str(database_path),
            "importedCount": imported,
            "reusedPathCount": reused_paths,
            "errorCount": errors,
            "skippedCount": skipped,
        }
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def grouped_counts(
    connection: sqlite3.Connection, source_id: int, column: str
) -> dict[str, int]:
    allowed = {
        "state", "classification_status", "content_type", "capture_type",
        "visual_medium", "artwork_presence", "sensitivity",
    }
    if column not in allowed:
        raise ValueError(f"unsupported group column: {column}")
    classified_only = column in {
        "content_type", "capture_type", "visual_medium", "artwork_presence", "sensitivity"
    }
    where_clause = "source_id = ?"
    if classified_only:
        where_clause += " AND state = 'active' AND classification_status = 'classified'"
    elif column == "classification_status":
        where_clause += " AND state = 'active'"
    rows = connection.execute(
        f"SELECT COALESCE({column}, 'unset') AS label, COUNT(*) AS count "
        f"FROM assets WHERE {where_clause} GROUP BY label ORDER BY label",
        (source_id,),
    )
    return {str(row["label"]): int(row["count"]) for row in rows}


def tag_counts(
    connection: sqlite3.Connection, source_id: int, column: str
) -> dict[str, int]:
    if column not in {
        "purpose_tags_json", "subject_tags_json", "scene_tags_json",
        "document_tags_json", "ui_tags_json", "privacy_signals_json",
        "quality_tags_json", "artwork_tags_json",
    }:
        raise ValueError(f"unsupported tag column: {column}")
    counts: dict[str, int] = {}
    rows = connection.execute(
        f"SELECT {column} FROM assets WHERE source_id = ? AND state = 'active' "
        "AND classification_status = 'classified'",
        (source_id,),
    )
    for row in rows:
        for tag in json.loads(row[0] or "[]"):
            counts[str(tag)] = counts.get(str(tag), 0) + 1
    return dict(sorted(counts.items()))


def command_status(arguments: argparse.Namespace) -> dict[str, Any]:
    connection, database_path = connect_database(arguments.database)
    try:
        integrity_check = str(connection.execute("PRAGMA quick_check").fetchone()[0])
        if integrity_check != "ok":
            raise RuntimeError(f"SQLite quick_check failed: {integrity_check}")
        source_id = get_source_id(connection, arguments.source_identity)
        source = connection.execute("SELECT * FROM sources WHERE id = ?", (source_id,)).fetchone()
        active = int(
            connection.execute(
                "SELECT COUNT(*) FROM assets WHERE source_id = ? AND state = 'active'", (source_id,)
            ).fetchone()[0]
        )
        unique_content_count, duplicate_path_count = active_content_counts(
            connection, source_id
        )
        pending_unique_count = int(
            connection.execute(
                """
                SELECT COUNT(DISTINCT sha256) FROM assets
                WHERE source_id = ? AND state = 'active' AND classifier_supported = 1
                  AND classification_status = 'pending'
                """,
                (source_id,),
            ).fetchone()[0]
        )
        flags = connection.execute(
            """
            SELECT
                COALESCE(SUM(CASE WHEN a.is_meme = 1 AND a.state = 'active' THEN 1 ELSE 0 END), 0),
                COALESCE(SUM(CASE WHEN a.artwork_candidate = 1 AND a.state = 'active' THEN 1 ELSE 0 END), 0),
                COALESCE(SUM(CASE WHEN a.review_required = 1 AND a.state = 'active' AND r.status IS NULL THEN 1 ELSE 0 END), 0),
                COALESCE(SUM(CASE WHEN a.face_candidate = 1 AND a.state = 'active' THEN 1 ELSE 0 END), 0)
            FROM assets a LEFT JOIN review_state r
              ON r.source_id = a.source_id AND r.sha256 = a.sha256
            WHERE a.source_id = ? AND a.classification_status = 'classified'
            """,
            (source_id,),
        ).fetchone()
        human_review_states = {
            str(row[0]): int(row[1])
            for row in connection.execute(
                "SELECT status, COUNT(*) FROM review_state WHERE source_id = ? GROUP BY status ORDER BY status",
                (source_id,),
            )
        }
        return {
            "database": str(database_path),
            "schemaVersion": SCHEMA_VERSION,
            "integrityCheck": integrity_check,
            "sourceIdentity": source["identity"],
            "sourceRoot": source["linux_root"],
            "lastScanAt": source["last_scan_at"],
            "activeCount": active,
            "uniqueContentCount": unique_content_count,
            "duplicatePathCount": duplicate_path_count,
            "pendingUniqueCount": pending_unique_count,
            "states": grouped_counts(connection, source_id, "state"),
            "classificationStates": grouped_counts(connection, source_id, "classification_status"),
            "contentTypes": grouped_counts(connection, source_id, "content_type"),
            "captureTypes": grouped_counts(connection, source_id, "capture_type"),
            "visualMedia": grouped_counts(connection, source_id, "visual_medium"),
            "artworkPresence": grouped_counts(connection, source_id, "artwork_presence"),
            "purposeTags": tag_counts(connection, source_id, "purpose_tags_json"),
            "subjectTags": tag_counts(connection, source_id, "subject_tags_json"),
            "sceneTags": tag_counts(connection, source_id, "scene_tags_json"),
            "documentTags": tag_counts(connection, source_id, "document_tags_json"),
            "uiTags": tag_counts(connection, source_id, "ui_tags_json"),
            "privacySignals": tag_counts(connection, source_id, "privacy_signals_json"),
            "qualityTags": tag_counts(connection, source_id, "quality_tags_json"),
            "artworkTags": tag_counts(connection, source_id, "artwork_tags_json"),
            "sensitivities": grouped_counts(connection, source_id, "sensitivity"),
            "memeCount": int(flags[0]),
            "artworkCandidateCount": int(flags[1]),
            "reviewRequiredCount": int(flags[2]),
            "faceCandidateCount": int(flags[3]),
            "humanReviewStates": human_review_states,
        }
    finally:
        connection.close()


def command_organization(arguments: argparse.Namespace) -> dict[str, Any]:
    """Read the unified main-category / work-status projection from the CLI."""
    connection, database_path = connect_database(arguments.database)
    try:
        source_id = get_source_id(connection, arguments.source_identity)
        classification = getattr(arguments, "classification", "") or ""
        counts = organization_counts(connection, source_id, arguments.scope, classification)
        payload: dict[str, Any] = {
            "database": str(database_path),
            "sourceIdentity": arguments.source_identity,
            "scope": arguments.scope,
            "classification": classification or "all",
            "counts": counts,
        }
        if arguments.counts_only:
            return payload
        payload.update(
            query_organization(
                connection, source_id, scope=arguments.scope,
                status=arguments.status or "", category=arguments.category or "",
                category_source=arguments.category_source or "",
                search=arguments.search or "", sort=arguments.sort,
                limit=arguments.limit, offset=arguments.offset,
                classification=classification,
            )
        )
        return payload
    finally:
        connection.close()


def write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(payload, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary_name, path)
    except Exception:
        try:
            os.unlink(temporary_name)
        except FileNotFoundError:
            pass
        raise


def command_export(arguments: argparse.Namespace) -> dict[str, Any]:
    connection, database_path = connect_database(arguments.database)
    output_directory = Path(arguments.output_directory).resolve()
    try:
        source_id = get_source_id(connection, arguments.source_identity)
        source = connection.execute("SELECT * FROM sources WHERE id = ?", (source_id,)).fetchone()
        source_root = Path(source["linux_root"]).resolve()
        if output_directory == source_root or output_directory.is_relative_to(source_root):
            raise ValueError("manifest output directory cannot be inside the source directory")

        rows = connection.execute(
            """
            SELECT a.relative_path, a.sha256, a.size_bytes, a.classification_status,
                a.classification_schema_version, a.preprocessing_version,
                a.content_type, a.capture_type, a.visual_medium, a.artwork_presence,
                a.purpose_tags_json, a.subject_tags_json, a.scene_tags_json,
                a.document_tags_json, a.ui_tags_json, a.privacy_signals_json,
                a.quality_tags_json, a.artwork_tags_json,
                a.sensitivity, a.metadata_status, a.content_confidence, a.sensitivity_confidence,
                a.real_person, a.is_meme, a.meme_confidence, a.face_candidate,
                a.artwork_candidate, a.review_required, a.model, a.model_version,
                a.summary, a.classified_at,
                r.status AS human_review_status, r.standard_json AS human_standard_json,
                r.note AS human_review_note, r.updated_at AS human_reviewed_at,
                ma.decision AS manual_artwork_decision,
                ma.basis AS manual_artwork_basis,
                ma.definition_version AS manual_artwork_definition_version,
                ma.source_model AS manual_artwork_source_model,
                ma.source_model_version AS manual_artwork_source_model_version,
                ma.updated_at AS manual_artwork_updated_at
            FROM assets a LEFT JOIN review_state r
              ON r.source_id = a.source_id AND r.sha256 = a.sha256
            LEFT JOIN manual_artwork_state ma
              ON ma.source_id = a.source_id AND ma.sha256 = a.sha256
            WHERE a.source_id = ? AND a.state = 'active'
            ORDER BY a.relative_path
            """,
            (source_id,),
        ).fetchall()
        entries = []
        for row in rows:
            item = dict(row)
            item["purpose_tags"] = json.loads(item.pop("purpose_tags_json") or "[]")
            item["subject_tags"] = json.loads(item.pop("subject_tags_json") or "[]")
            item["scene_tags"] = json.loads(item.pop("scene_tags_json") or "[]")
            item["document_tags"] = json.loads(item.pop("document_tags_json") or "[]")
            item["ui_tags"] = json.loads(item.pop("ui_tags_json") or "[]")
            item["privacy_signals"] = json.loads(item.pop("privacy_signals_json") or "[]")
            item["quality_tags"] = json.loads(item.pop("quality_tags_json") or "[]")
            item["artwork_tags"] = json.loads(item.pop("artwork_tags_json") or "[]")
            human_standard = json.loads(item.pop("human_standard_json") or "null")
            for key in ("is_meme", "face_candidate", "artwork_candidate", "review_required"):
                item[key] = None if item[key] is None else bool(item[key])
            review_status = item.get("human_review_status")
            item["human_standard"] = human_standard
            if review_status in {"approved", "corrected"} and human_standard:
                item["model_output"] = {
                    "contentType": item["content_type"],
                    "captureType": item["capture_type"],
                    "visualMedium": item["visual_medium"],
                    "artworkPresence": item["artwork_presence"],
                    "purposeTags": item["purpose_tags"],
                    "subjectTags": item["subject_tags"],
                    "sceneTags": item["scene_tags"],
                    "documentTags": item["document_tags"],
                    "uiTags": item["ui_tags"],
                    "privacySignals": item["privacy_signals"],
                    "qualityTags": item["quality_tags"],
                    "artworkTags": item["artwork_tags"],
                    "sensitivity": item["sensitivity"],
                    "realPerson": item["real_person"],
                    "summary": item["summary"],
                }
                scalar_mapping = {
                    "contentType": "content_type", "captureType": "capture_type",
                    "visualMedium": "visual_medium", "artworkPresence": "artwork_presence",
                    "sensitivity": "sensitivity",
                    "realPerson": "real_person", "summary": "summary",
                }
                tag_mapping = {
                    "purposeTags": "purpose_tags", "subjectTags": "subject_tags",
                    "sceneTags": "scene_tags", "documentTags": "document_tags",
                    "uiTags": "ui_tags", "privacySignals": "privacy_signals",
                    "qualityTags": "quality_tags", "artworkTags": "artwork_tags",
                }
                for standard_key, item_key in scalar_mapping.items():
                    if standard_key in human_standard:
                        item[item_key] = human_standard[standard_key]
                for standard_key, item_key in tag_mapping.items():
                    if standard_key in human_standard:
                        item[item_key] = list(human_standard[standard_key])
                item["custom_tags"] = list(human_standard.get("customTags", []))
                item["is_meme"] = "meme" in item["purpose_tags"]
                item["face_candidate"] = item["content_type"] == "photo" and item["real_person"] == "present"
                blocked_artwork_purposes = {"meme", "social_post", "app_ui", "chat", "poster"}
                item["artwork_candidate"] = (
                    item["content_type"] == "artwork"
                    and item["capture_type"] != "screenshot"
                    and item["visual_medium"] in {"illustration", "painting", "manga", "3d_render"}
                    and not blocked_artwork_purposes.intersection(item["purpose_tags"])
                    and "text_heavy" not in item["subject_tags"]
                )
                item["review_required"] = False
            else:
                item["custom_tags"] = []
            manual_artwork = item.get("manual_artwork_decision")
            item["model_artwork"] = item["content_type"] == "artwork"
            item["effective_artwork"] = (
                manual_artwork == "artwork" if manual_artwork else item["model_artwork"]
            )
            item["artwork_decision_source"] = (
                item.get("manual_artwork_basis") if manual_artwork else "general_model"
            )
            if manual_artwork == "artwork":
                item["artwork_candidate"] = True
            elif manual_artwork == "not_artwork":
                item["artwork_candidate"] = False
            entries.append(item)

        groups = {
            "all-active": entries,
            "photos": [item for item in entries if item["classification_status"] == "classified" and item["content_type"] == "photo"],
            "artworks": [item for item in entries if item["classification_status"] == "classified" and item["effective_artwork"] is True],
            "screenshots": [item for item in entries if item["classification_status"] == "classified" and item["content_type"] == "screenshot"],
            "documents": [item for item in entries if item["classification_status"] == "classified" and item["content_type"] == "document"],
            "memes": [item for item in entries if item["classification_status"] == "classified" and item["is_meme"] is True],
            "social-posts": [item for item in entries if item["classification_status"] == "classified" and "social_post" in item["purpose_tags"]],
            "app-ui": [item for item in entries if item["classification_status"] == "classified" and "app_ui" in item["purpose_tags"]],
            "chat": [item for item in entries if item["classification_status"] == "classified" and "chat" in item["purpose_tags"]],
            "posters": [item for item in entries if item["classification_status"] == "classified" and "poster" in item["purpose_tags"]],
            "text-heavy": [item for item in entries if item["classification_status"] == "classified" and "text_heavy" in item["subject_tags"]],
            "review": [item for item in entries if item["classification_status"] == "classified" and item["review_required"] is True],
            "human-reviewed": [
                item for item in entries
                if item["classification_status"] == "classified"
                and item["human_review_status"] in {"approved", "corrected"}
            ],
            "human-standards": [
                item for item in entries
                if item["classification_status"] == "classified"
                and item["human_review_status"] in {"approved", "corrected"}
            ],
            "unknown": [
                item for item in entries
                if item["classification_status"] != "classified"
                or item["content_type"] in (None, "mixed", "unknown")
            ],
            "artwork-export-candidates": [
                item for item in entries
                if item["classification_status"] == "classified" and item["artwork_candidate"] is True
            ],
        }
        generated_at = utc_now()
        files = {}
        for name, group_entries in groups.items():
            output_path = output_directory / f"{name}.json"
            write_json_atomic(
                output_path,
                {
                    "schemaVersion": SCHEMA_VERSION,
                    "generatedAtUtc": generated_at,
                    "sourceIdentity": arguments.source_identity,
                    "catalogDatabase": str(database_path),
                    "manifest": name,
                    "fileCount": len(group_entries),
                    "files": group_entries,
                },
            )
            files[name] = {"path": str(output_path), "count": len(group_entries)}
        return {"database": str(database_path), "outputDirectory": str(output_directory), "manifests": files}
    finally:
        connection.close()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="WSL-local image catalog")
    parser.add_argument(
        "--database", default="~/.local/share/image-library/catalog.sqlite3"
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    scan = subparsers.add_parser("scan")
    scan.add_argument("--source", required=True)
    scan.add_argument("--source-identity", required=True)
    scan.add_argument("--limit", type=int, default=0)
    scan.add_argument("--sub-scope", default="")
    scan.set_defaults(handler=command_scan)

    pending = subparsers.add_parser("pending")
    pending.add_argument("--source-identity", required=True)
    pending.add_argument("--input-path")
    pending.add_argument("--extension", action="append")
    pending.add_argument("--limit", type=int, default=20)
    pending.add_argument("--force", action="store_true")
    pending.add_argument("--retry-errors", action="store_true")
    pending.add_argument("--random", action="store_true")
    pending.add_argument(
        "--classification", choices=CLASSIFICATION_SCOPES, default="uncategorized"
    )
    pending.set_defaults(handler=command_pending)

    importer = subparsers.add_parser("import")
    importer.add_argument("--source-identity", required=True)
    importer.add_argument("--manifest", required=True)
    importer.add_argument("--last-only", action="store_true")
    importer.set_defaults(handler=command_import)

    status = subparsers.add_parser("status")
    status.add_argument("--source-identity", required=True)
    status.set_defaults(handler=command_status)

    organization = subparsers.add_parser("organization")
    organization.add_argument("--source-identity", required=True)
    organization.add_argument("--scope", default="all", choices=["active", "archived", "all"])
    organization.add_argument("--classification", default="", choices=["", *CLASSIFICATION_SCOPES])
    organization.add_argument("--status", default="")
    organization.add_argument("--category", default="")
    organization.add_argument("--category-source", default="")
    organization.add_argument("--search", default="")
    organization.add_argument("--sort", default="recent")
    organization.add_argument("--limit", type=int, default=50)
    organization.add_argument("--offset", type=int, default=0)
    organization.add_argument("--counts-only", action="store_true")
    organization.set_defaults(handler=command_organization)

    export = subparsers.add_parser("export")
    export.add_argument("--source-identity", required=True)
    export.add_argument("--output-directory", required=True)
    export.set_defaults(handler=command_export)

    return parser


def main() -> int:
    enable_line_buffered_stdio()
    parser = build_parser()
    arguments = parser.parse_args()
    if getattr(arguments, "limit", 0) < 0:
        parser.error("--limit must be zero or greater")
    try:
        emit(arguments.handler(arguments))
        return 0
    except Exception as error:
        print(f"catalog error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
