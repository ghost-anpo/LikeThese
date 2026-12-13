"""Feature tables shared by initial catalog creation and independent workers."""

ALIASES = """
CREATE TABLE IF NOT EXISTS library_aliases (
    source_id INTEGER PRIMARY KEY REFERENCES sources(id) ON DELETE CASCADE,
    name TEXT NOT NULL
)
"""

SCOPES = """
CREATE TABLE IF NOT EXISTS library_scope_aliases (
    source_id INTEGER PRIMARY KEY REFERENCES sources(id) ON DELETE CASCADE,
    parent_id INTEGER NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
    scope TEXT NOT NULL,
    CHECK (source_id <> parent_id)
)
"""

TRASH = """
CREATE TABLE IF NOT EXISTS project_preferences (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS trash_items (
    id INTEGER PRIMARY KEY, batch_id TEXT NOT NULL,
    source_id INTEGER NOT NULL REFERENCES sources(id),
    asset_id INTEGER, sha256 TEXT NOT NULL,
    source_root TEXT NOT NULL, original_relative_path TEXT NOT NULL,
    original_path TEXT NOT NULL, trash_path TEXT NOT NULL UNIQUE, trash_root TEXT NOT NULL,
    size_bytes INTEGER NOT NULL, reason TEXT NOT NULL, moved_at TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('moving','trashed','restoring','restored','emptying','emptied')),
    updated_at TEXT NOT NULL, error TEXT
);
CREATE INDEX IF NOT EXISTS trash_items_source_state_idx ON trash_items(source_id, state)
"""

FACES = """
CREATE TABLE IF NOT EXISTS face_clusters (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_id INTEGER NOT NULL REFERENCES sources(id),
    name TEXT NOT NULL,
    is_named INTEGER NOT NULL DEFAULT 0,
    face_count INTEGER NOT NULL DEFAULT 0,
    cover_face_id INTEGER,
    centroid BLOB,
    is_pinned INTEGER NOT NULL DEFAULT 0,
    is_hidden INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS face_cluster_pending (
    source_id INTEGER PRIMARY KEY REFERENCES sources(id),
    generation INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS face_clusters_source_idx
    ON face_clusters(source_id, face_count DESC);

CREATE TABLE IF NOT EXISTS face_detections (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_id INTEGER NOT NULL REFERENCES sources(id),
    sha256 TEXT NOT NULL,
    face_index INTEGER NOT NULL,
    bbox_json TEXT NOT NULL,
    det_score REAL NOT NULL,
    age INTEGER,
    gender TEXT,
    embedding BLOB NOT NULL,
    crop_relpath TEXT NOT NULL DEFAULT '',
    cluster_id INTEGER REFERENCES face_clusters(id) ON DELETE SET NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(source_id, sha256, face_index)
);
CREATE INDEX IF NOT EXISTS face_detections_source_sha_idx
    ON face_detections(source_id, sha256);
CREATE INDEX IF NOT EXISTS face_detections_source_cluster_idx
    ON face_detections(source_id, cluster_id)
"""

PURGE = """
CREATE TABLE IF NOT EXISTS asset_purge_ocr_pending (
    index_path TEXT NOT NULL, source_id INTEGER NOT NULL, sha256 TEXT NOT NULL,
    PRIMARY KEY(index_path, source_id, sha256)
) WITHOUT ROWID
"""

PROMPTS = """
CREATE TABLE IF NOT EXISTS zero_shot_prompt_cache (
        model_id TEXT, prompt_key TEXT, vectors_json TEXT NOT NULL,
        PRIMARY KEY (model_id, prompt_key)
    )
"""

PROVENANCE = """
CREATE TABLE IF NOT EXISTS ai_input_provenance (
    source_id INTEGER NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
    sha256 TEXT NOT NULL,
    tool_id TEXT NOT NULL,
    result_json TEXT NOT NULL CHECK (json_valid(result_json)),
    PRIMARY KEY (source_id, sha256, tool_id)
) WITHOUT ROWID
"""

APPLE = """
CREATE TABLE IF NOT EXISTS apple_asset_metadata (
    source_id INTEGER NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
    sha256 TEXT NOT NULL,
    added_date TEXT,
    source_app_bundle TEXT,
    apple_device_hint TEXT,
    apple_timezone_name TEXT,
    apple_timezone_offset INTEGER,
    apple_favorite INTEGER CHECK(apple_favorite IN (0,1)),
    apple_hidden INTEGER CHECK(apple_hidden IN (0,1)),
    apple_screenshot INTEGER CHECK(apple_screenshot IN (0,1)),
    apple_albums_json TEXT,
    apple_persons_json TEXT,
    apple_place TEXT,
    PRIMARY KEY (source_id, sha256)
) WITHOUT ROWID
"""

SPECTRUM = """
CREATE TABLE IF NOT EXISTS asset_color_spectrum (
    source_id INTEGER NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
    sha256 TEXT NOT NULL,
    palette_json TEXT NOT NULL,
    dominant_hue_deg REAL,
    dominant_chroma REAL NOT NULL,
    dominant_lightness REAL NOT NULL,
    dominant_hex TEXT NOT NULL,
    is_achromatic INTEGER NOT NULL CHECK (is_achromatic IN (0, 1)),
    purity_score REAL NOT NULL CHECK (purity_score BETWEEN 0 AND 1),
    sample_width INTEGER NOT NULL,
    sample_height INTEGER NOT NULL,
    PRIMARY KEY (source_id, sha256)
) WITHOUT ROWID
"""

FEATURES = (ALIASES, SCOPES, TRASH, FACES, PURGE, PROMPTS, PROVENANCE, APPLE, SPECTRUM)
