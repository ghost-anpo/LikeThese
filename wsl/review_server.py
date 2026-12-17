#!/usr/bin/env python3
"""Loopback-only human review server for image-library."""

from __future__ import annotations

import argparse
from http.server import ThreadingHTTPServer
import hashlib
import json
import ipaddress
import os
import re
import sqlite3
import subprocess
import sys
import threading
import asset_purge
import catalog
import clipstral_index
import copier
import background_prep
import overview_tiles
import multimodel_insights
import plugins
import ocr_semantic_index
import text_scanner
import hq_cache
import diagnose_failures
import perceptual_hash
from contextlib import closing
from copy import copy
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable
from task_commands import RESUME_PENDING_TASKS
from library_registry import LibraryRegistry, local_path, resolve_directory
from library_scope import ScopeConnection, restrict
from library_transfers import LibraryTransfers
from detail_cache import DetailCache
from auto_organize import AutoOrganizer, TASKS as ORGANIZE_TASKS
from pattern_templates import PatternTemplates
from project_trash import ProjectTrash, selected_hashes
from task_history import TASK_HISTORY_MAX, TaskHistory, task_target_key
from review_common import (
    SHA256_RE,
    ANALYSIS_MODEL_LABELS,
    RETRY_TASK_KINDS,
    RETRY_NOT_RECOMMENDED,
    RETRY_PREVIEW_LIMIT,
    decode_config,
    _launch_explorer,
)
from review_tasks import TaskManager
from review_preflight import PreflightChecker
from review_cache import PersistentQueryEncoder, AlbumCache
from review_decisions import ReviewDecisions
from review_organization import ReviewOrganization
from review_history import ReviewHistory
from review_queries import ReviewQueries
from gallery_queries import GalleryQueries
from gallery_insights import GalleryInsights
from gallery_details import GalleryDetails
from review_evidence import ReviewEvidence
from review_transfers import ReviewTransfers
from review_patterns import ReviewPatterns
from review_search import ReviewSearch
from review_gallery import ReviewGallery
from review_output import ReviewOutput
from review_images import ReviewImages
from review_http import ReviewHttp


class ReviewStore(
    ReviewDecisions,
    ReviewOrganization,
    ReviewHistory,
    ReviewQueries,
    GalleryQueries,
    GalleryInsights,
    GalleryDetails,
    ReviewEvidence,
):
    sub_scope = ""
    hq_cache_root = hq_cache.DEFAULT_CACHE_ROOT

    @staticmethod
    def _valid_taken_at(alias: str) -> str:
        """SQL predicate for a usable EXIF capture timestamp.

        Missing, blank and obviously malformed values all count as "日期未知"
        instead of leaking empty ``''`` year/month groups into the browser.
        """
        return (
            f"{alias}.taken_at IS NOT NULL "
            f"AND substr({alias}.taken_at, 1, 10) GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]' "
            f"AND substr({alias}.taken_at, 1, 4) <> '0000' "
            f"AND date(substr({alias}.taken_at, 1, 10), '+0 days') IS substr({alias}.taken_at, 1, 10) "
            f"AND (length({alias}.taken_at) = 10 OR datetime({alias}.taken_at) IS NOT NULL)"
        )

    _GALLERY_JOINS = """
        FROM content c LEFT JOIN assets a ON a.id = c.asset_id
        LEFT JOIN review_state r ON r.source_id = c.source_id AND r.sha256 = c.sha256
        LEFT JOIN manual_artwork_state ma
          ON ma.source_id = c.source_id AND ma.sha256 = c.sha256
        LEFT JOIN manual_privacy_state mp
          ON mp.source_id = c.source_id AND mp.sha256 = c.sha256
        LEFT JOIN asset_metadata am_sort
          ON am_sort.source_id = c.source_id AND am_sort.sha256 = c.sha256
    """

    def _gallery_card_rows(self) -> str:
        # The library's unrated preference and active raters are loaded after
        # import and can change while the server is running.
        return f"""
            SELECT a.*, c.sha256 AS card_sha256, c.content_status, r.status AS human_status,
              r.standard_json AS human_standard_json, r.updated_at AS human_updated_at,
              ma.decision AS manual_artwork_decision,
              ma.basis AS manual_artwork_basis,
              ma.definition_version AS manual_artwork_definition_version,
              ma.source_model AS manual_artwork_source_model,
              ma.source_model_version AS manual_artwork_source_model_version,
              ma.updated_at AS manual_artwork_updated_at,
              mp.tag AS manual_privacy_tag,
              CASE WHEN {self._valid_taken_at("am_sort")} THEN am_sort.taken_at END AS gallery_taken_at,
              {multimodel_insights.visual_risk_sql("c")} AS gallery_visual_risk,
              {multimodel_insights.ocr_privacy_sql("c")} AS gallery_ocr_privacy,
              am_sort.duration_seconds AS gallery_duration,
              am_sort.width AS gallery_width, am_sort.height AS gallery_height,
              am_sort.camera_model AS gallery_camera, am_sort.source_app AS gallery_app,
              EXISTS (SELECT 1 FROM memory_notes n WHERE n.source_id = c.source_id
                      AND n.sha256 = c.sha256 AND n.note <> '') AS gallery_has_note,
              COALESCE(
                c.active_paths,
                (SELECT i.original_relative_path FROM archive_items i
                 WHERE i.source_id = c.source_id AND i.sha256 = c.sha256 AND i.state = 'archived'
                 ORDER BY i.id DESC LIMIT 1)
              ) AS paths
        """ + self._GALLERY_JOINS

    _GALLERY_CONTENT_COLUMNS = """
        COALESCE(
          MIN(CASE WHEN classification_status = 'classified' THEN id END),
          MIN(CASE WHEN classification_status = 'error' THEN id END),
          MIN(CASE WHEN classifier_supported = 1 THEN id END), MIN(id)
        ) AS asset_id,
        GROUP_CONCAT(CASE WHEN state = 'active' THEN relative_path END, char(31)) AS active_paths,
        CASE
          WHEN SUM(classification_status = 'classified') > 0 THEN 'classified'
          WHEN SUM(classification_status = 'error') > 0 THEN 'error'
          WHEN SUM(classifier_supported = 1) > 0 OR COUNT(id) = 0 THEN 'pending'
          ELSE 'unsupported'
        END AS content_status
    """

    def __init__(self, database: str, source_identity: str, taxonomy_path: str, *, ocr_index_path=None, private_on_create=False) -> None:
        initialized, self.database_path = catalog.connect_database(
            database, private_on_create=private_on_create)
        initialized.close()
        self.source_identity = source_identity
        self.taxonomy = json.loads(Path(taxonomy_path).read_text(encoding="utf-8"))
        self.ocr_index_path = ocr_index_path

    def connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path.as_uri(), uri=True, timeout=30, factory=ScopeConnection)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA journal_mode = WAL")
        connection.execute("PRAGMA busy_timeout = 30000")
        connection.execute("PRAGMA cache_size = -32768")
        connection.execute("PRAGMA temp_store = MEMORY")
        connection.execute("PRAGMA mmap_size = 268435456")
        if self.sub_scope:
            restrict(connection, self.source_id(connection), self.sub_scope, writable=True)
        return connection

    def connect_readonly(self, *, scoped=True) -> sqlite3.Connection:
        connection = sqlite3.connect(f"{self.database_path.as_uri()}?mode=ro", uri=True, timeout=30, factory=ScopeConnection)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA cache_size = -32768")
        connection.execute("PRAGMA temp_store = MEMORY")
        connection.execute("PRAGMA mmap_size = 268435456")
        if scoped and self.sub_scope:
            restrict(connection, self.source_id(connection), self.sub_scope)
        return connection

    def find_source_id(self, connection: sqlite3.Connection) -> int | None:
        row = connection.execute(
            "SELECT id FROM sources WHERE identity = ?", (self.source_identity,)
        ).fetchone()
        return int(row[0]) if row is not None else None

    def source_id(self, connection: sqlite3.Connection) -> int:
        source_id = self.find_source_id(connection)
        if source_id is None:
            raise ValueError("图片库尚未建立目录索引")
        return source_id

    def failure_report(self, check_files: bool = False) -> dict[str, Any]:
        """Read-only failure diagnosis scoped to this catalog's source.

        The underlying module opens SQLite with ``mode=ro`` and never upgrades
        the schema, renames files or persists OCR/summary content.  Current
        failures use the enabled model profiles (plus the base classifier), and
        older-profile errors stay in a separate historical bucket so one old
        error and one new success are never double counted.
        """
        return diagnose_failures.diagnose(
            str(self.database_path), self.source_identity, check_files=check_files, connect=self.connect_readonly,
        )

    def retry_counts(self, task: str, parameters: dict[str, Any]) -> dict[str, Any]:
        """Read-only count of current failures a whitelisted retry would revisit.

        Only rows for the enabled profile of each role are counted, failures
        already superseded by a success are excluded, and missing-file/decode
        failures are reported separately as *not recommended* instead of being
        silently mixed in.  No SHA or cross-library parameter is accepted.
        """
        kinds = RETRY_TASK_KINDS.get(task)
        if not kinds:
            raise ValueError("该任务不支持失败续跑预览")
        album = str(parameters.get("albumPath", parameters.get("album", ""))).strip()
        extension = str(parameters.get("extension", "")).strip().lower()
        classification = catalog.normalize_classification_scope(
            parameters.get("classification"),
            default="uncategorized",
        )
        base_filters = [catalog.classification_scope_condition(classification, "a")]
        base_params: list[Any] = []
        if album:
            escaped = album.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            base_filters.append("(a.relative_path = ? OR a.relative_path LIKE ? ESCAPE '\\')")
            base_params.extend([album, escaped + "/%"])
        if extension:
            values = [item.strip().lstrip(".") for item in extension.split(",") if item.strip()]
            if not values or any(not re.fullmatch(r"[a-z0-9]{2,8}", item) for item in values):
                raise ValueError("扩展名筛选不安全")
            placeholders = ",".join("?" for _ in values)
            base_filters.append(f"LOWER(a.extension) IN ({placeholders})")
            base_params.extend(values)
        where_extra = " AND " + " AND ".join(base_filters)

        connection = self.connect()
        try:
            source_id = self.source_id(connection)
            profiles = self.active_model_profiles(connection)
            by_kind: list[dict[str, Any]] = []
            category_totals: dict[str, int] = {}
            retryable = 0
            not_recommended = 0
            retryable_shas: list[str] = []
            risky_shas: list[str] = []
            truncated = False
            for kind in kinds:
                profile = profiles.get(kind)
                if profile is None:
                    by_kind.append({
                        "analysisKind": kind, "label": ANALYSIS_MODEL_LABELS.get(kind, kind),
                        "profileKey": "", "modelId": "", "modelRevision": "",
                        "preprocessingVersion": None, "resultSchemaVersion": None,
                        "retryable": 0, "notRecommended": 0, "profileAvailable": False,
                    })
                    continue
                rows = connection.execute(
                    f"""SELECT sa.sha256 AS sha256, sa.error AS error
                          FROM specialized_analysis sa
                          JOIN assets a ON a.source_id = sa.source_id AND a.sha256 = sa.sha256
                         WHERE sa.source_id = ? AND sa.analysis_kind = ?
                           AND sa.model_id = ? AND sa.model_revision = ?
                           AND sa.preprocessing_version = ?
                           AND sa.result_schema_version = ?
                           AND sa.status = 'error'
                           AND NOT EXISTS (
                               SELECT 1 FROM specialized_analysis ok
                                WHERE ok.source_id = sa.source_id AND ok.sha256 = sa.sha256
                                  AND ok.analysis_kind = sa.analysis_kind
                                  AND ok.model_id = sa.model_id
                                  AND ok.model_revision = sa.model_revision
                                  AND ok.preprocessing_version = sa.preprocessing_version
                                  AND ok.status = 'succeeded'){where_extra}
                         GROUP BY sa.sha256""",
                    [
                        source_id, kind, profile["modelId"], profile["modelRevision"],
                        profile["preprocessingVersion"], profile["resultSchemaVersion"],
                        *base_params,
                    ],
                ).fetchall()
                profile_key = str(profile["profileKey"])
                model_id = str(profile["modelId"])
                model_revision = str(profile["modelRevision"])
                preprocessing_version = int(profile["preprocessingVersion"])
                result_schema_version = int(profile["resultSchemaVersion"])
                available = True
                kind_retryable = 0
                kind_risky = 0
                for row in rows:
                    sha = str(row["sha256"])
                    category = diagnose_failures.categorize_error(row["error"])
                    category_totals[category] = category_totals.get(category, 0) + 1
                    if category in RETRY_NOT_RECOMMENDED:
                        kind_risky += 1
                        if sha not in risky_shas:
                            risky_shas.append(sha)
                    else:
                        kind_retryable += 1
                        if sha not in retryable_shas:
                            retryable_shas.append(sha)
                retryable += kind_retryable
                not_recommended += kind_risky
                by_kind.append({
                    "analysisKind": kind, "label": ANALYSIS_MODEL_LABELS.get(kind, kind),
                    "profileKey": profile_key, "modelId": model_id,
                    "modelRevision": model_revision,
                    "preprocessingVersion": preprocessing_version,
                    "resultSchemaVersion": result_schema_version,
                    "retryable": kind_retryable, "notRecommended": kind_risky,
                    "profileAvailable": available,
                })
            if len(retryable_shas) + len(risky_shas) > RETRY_PREVIEW_LIMIT:
                truncated = True
            retryable_shas = sorted(retryable_shas)[:RETRY_PREVIEW_LIMIT]
            risky_shas = sorted(risky_shas)[:RETRY_PREVIEW_LIMIT]
            return {
                "task": task,
                "classification": classification,
                "album": str(parameters.get("album", "") or ""),
                "extension": extension,
                "scope": str(parameters.get("scope", "active") or "active"),
                "modelKey": str(parameters.get("modelKey", "") or ""),
                "retryable": retryable,
                "notRecommended": not_recommended,
                "total": retryable + not_recommended,
                "retryableShas": retryable_shas,
                "riskyShas": risky_shas,
                "truncated": truncated,
                "byKind": by_kind,
                "byCategory": category_totals,
                "categoryLabels": dict(diagnose_failures.CATEGORY_LABELS),
            }
        finally:
            connection.close()

    def plan_output(
        self, target: str, category: str = "", sha256s: Any = None, scope: str = "all",
        classification: str = "categorized", nsfw_level: str = "", *, match_selection=False,
    ) -> dict[str, Any]:
        """Read-only plan for copying an album or an explicit selection elsewhere."""
        selected = None
        if sha256s is not None:
            if not isinstance(sha256s, list):
                raise ValueError("手选输出必须是 SHA-256 列表")
            selected = sha256s
        connection = self.connect()
        try:
            return copier.plan_output(
                connection, self.source_identity, target, str(category or ""), selected, scope,
                classification, nsfw_level,
                match_selection=match_selection, sub_scope=self.sub_scope,
            )
        finally:
            connection.close()

    def execute_output(self, plan: dict[str, Any]) -> dict[str, Any]:
        connection = self.connect()
        try:
            return copier.execute_output(plan, connection)
        finally:
            connection.close()

    def source_path(self, sha256: str) -> Path:
        with closing(self.connect_readonly()) as connection:
            source = connection.execute(
                "SELECT id, linux_root FROM sources WHERE identity = ?", (self.source_identity,),
            ).fetchone()
            if source is not None:
                for _, root, relative_path in catalog.content_path_candidates(
                    connection, source["id"], Path(source["linux_root"]), sha256,
                ):
                    candidate = catalog.existing_content_path(root, relative_path)
                    if candidate is None or (self.sub_scope and candidate != root.resolve() / relative_path):
                        continue
                    # A path may now contain an unrelated private photo with the same size and mtime.
                    if candidate.suffix.lower() in catalog.IMAGE_EXTENSIONS and catalog.hash_file(candidate) != sha256:
                        continue
                    return candidate
        raise FileNotFoundError(sha256)


class ReviewApplication(
    ReviewTransfers,
    ReviewPatterns,
    ReviewSearch,
    ReviewGallery,
    ReviewOutput,
    ReviewImages,
    ReviewHttp,
):
    sub_scope = ""

    def __init__(
        self, config: dict[str, Any], explorer_launcher: Callable[[list[str]], object] | None = None,
    ) -> None:
        self.explorer_launcher = explorer_launcher if explorer_launcher is not None else _launch_explorer
        self.host = str(config.get("host", "127.0.0.1"))
        bridge_client = str(config.get("bridgeClient", ""))
        if self.host in {"127.0.0.1", "::1"}:
            self.allowed_clients = {"127.0.0.1", "::1"}
        elif self.host == "0.0.0.0" and bridge_client and ipaddress.ip_address(bridge_client).is_private:
            self.allowed_clients = {bridge_client, "127.0.0.1", "::1"}
        else:
            raise ValueError("人工复核后端只允许 loopback 或受限 WSL 本机桥接")
        self.port = int(config["port"])
        self.token = str(config["token"])
        if len(self.token) < 32:
            raise ValueError("复核令牌太短")
        repo_root = Path(__file__).resolve().parents[1]
        self.v2_assets_root = Path(config.get("v2AssetsRoot", repo_root / "review-ui-v2")).resolve()
        self.legacy_assets_root = Path(config.get(
            "legacyAssetsRoot", config.get("assetsRoot", repo_root / "archive" / "review-ui-v1"),
        )).resolve()
        self.preview_root = Path(config["previewRoot"]).resolve()
        self.thumbnail_root = self.preview_root / "thumbs"
        self.overview_warmed = set()
        self.thumbnail_root.mkdir(parents=True, exist_ok=True)
        self.full_resolution_root = self.preview_root / "full-resolution-v2"
        self.full_resolution_root.mkdir(parents=True, exist_ok=True)
        self.ocr_index_path = Path(config["ocrIndexPath"]).expanduser() if config.get("ocrIndexPath") else None
        self.store = ReviewStore(config["database"], config["sourceIdentity"], config["taxonomyPath"],
                                 ocr_index_path=self.ocr_index_path, private_on_create=config.get("privateOnCreate", False))
        self.overview_store = overview_tiles.TileStore(
            Path(self.store.database_path).with_name("overview-tiles.sqlite3"))
        self.library_name = str(config.get("libraryName", "default"))
        self.hq_cache_root = Path(config.get("hqCacheRoot", hq_cache.DEFAULT_CACHE_ROOT)).expanduser().resolve()
        self.store.hq_cache_root = self.hq_cache_root
        self.source_identity = str(config["sourceIdentity"])
        registry_value = str(config.get("albumRegistryPath", "")).strip()
        self.album_registry_path = Path(registry_value) if registry_value else None
        self.albums = list(config.get("albums", []))
        self.tasks = TaskManager(config)
        self.preflight = PreflightChecker(self.tasks)
        self.thumbnail_lock = threading.Lock()
        self.inspection_lock = threading.Lock()
        self.runtime_root = Path(self.tasks.runtime_root).expanduser().resolve()
        self.output_plan_root = self.runtime_root / "output-plans"
        self.output_plan_root.mkdir(parents=True, exist_ok=True)
        self.ocr_encoder = PersistentQueryEncoder(
            self.tasks.plugin_python("text-embedding", "/usr/bin/python3"), ocr_semantic_index.__file__,
            prefix=self.tasks.wsl_prefix, worker_root=self.tasks.worker_install,
        )
        self.clipstral_encoder = PersistentQueryEncoder(
            self.tasks.clipstral_python, clipstral_index.__file__, fixed_model=True,
            prefix=self.tasks.wsl_prefix, worker_root=self.tasks.worker_install,
        )
        self.server: ThreadingHTTPServer | None = None
        self.config = config
        self.album_cache = AlbumCache(self.store.database_path)
        self.libraries = LibraryRegistry(self.store, self.tasks.distribution)
        self.patterns = PatternTemplates(self.ocr_index_path or ocr_semantic_index.DEFAULT_INDEX_DB)
        self.face_root = (self.tasks.data_root if self.tasks.wsl_prefix else self.tasks.worker_install) / "faces"
        self.trash = ProjectTrash(self.store, config.get("trashRoot"))
        self.detail_cache = DetailCache(self.store, self.full_resolution_root)
        self.transfers = LibraryTransfers(self.store, self.trash, self.libraries)
        self.transfer_application = self
        asset_purge.recover_ocr(self.store, self.ocr_index_path or ocr_semantic_index.DEFAULT_INDEX_DB)
        self.library_lock = threading.RLock()
        self.stopping = threading.Event()
        self.contexts = {}
        with closing(self.store.connect_readonly()) as db:
            self.active_library_id = self.store.find_source_id(db)
            if self.active_library_id is not None:
                self.contexts[self.active_library_id, ""] = self
            else:
                row = db.execute("SELECT min(id) FROM sources").fetchone()
                self.active_library_id = row[0]
        self.organizer = AutoOrganizer(self)
        self._configure_task_target(self.tasks, self.store.source_identity, "", self.active_library_id)
        with closing(self.store.connect_readonly()) as db:
            row = db.execute("SELECT value FROM project_preferences WHERE key='unratedPictures'").fetchone()
        multimodel_insights.unrated_visible = row is None or row[0] != "private"
        self.background = background_prep.BackgroundPrep(self)

    def run(self, *, start_background_warmup=False):
        self.serve(ThreadingHTTPServer, start_background_warmup=start_background_warmup)

    def set_unrated(self, value):
        if value not in ("visible", "private"):
            raise ValueError("只能选默认可见或默认隐私")
        with closing(self.store.connect()) as db, db:
            db.execute("INSERT OR REPLACE INTO project_preferences VALUES ('unratedPictures', ?)", (value,))
        multimodel_insights.unrated_visible = value == "visible"
        with self.patterns.visibility_lock:  # ratings of unrated pictures changed: rebuild on next use
            self.patterns.visibility.clear()
        return {"unrated": value}

    def list_plugins(self):
        manifests = plugins.all_plugins()
        groups = []
        for capability, name in plugins._CAPABILITY_NAMES.items():
            active = set(plugins.active(capability))
            entries = [{
                "id": id, "name": manifest["name"], "installed": plugins.installed(id),
                "task": next((task for task in manifest["tasks"]["ids"] if task in ORGANIZE_TASKS[capability]), None),
                "recommended": manifest["recommended"], "active": id in active,
                "gated": manifest["model"]["gated"], "licenseUrl": manifest["model"]["license_url"],
            } for id, manifest in manifests.items() if manifest["capability"] == capability]
            groups.append({"capability": capability, "name": name, "plugins": entries})
        return {"groups": groups, "launcher": ".\\start.cmd" if os.name == "nt" else "./start.command",
                "platform": sys.platform, "python": f"{sys.version_info.major}.{sys.version_info.minor}",
                "requiresWsl": os.name == "nt" and not self.tasks.wsl_prefix}

    def set_plugin_selection(self, capability, ids):
        if not isinstance(capability, str) or capability not in plugins._CAPABILITY_NAMES:
            raise ValueError("没有这项模型能力")
        if not isinstance(ids, list) or not all(isinstance(id, str) for id in ids):
            raise ValueError("请提供模型清单里的 ID")
        plugins.set_active(capability, ids)
        with self.library_lock:
            self.organizer.selection_changed(capability)
        if capability == "rating":
            with self.patterns.visibility_lock:
                self.patterns.visibility.clear()
        return {"capability": capability, "ids": plugins.active(capability)}

    def _task_managers(self):
        return list(dict.fromkeys([self.tasks, *(view.tasks for view in self.contexts.values())]))

    def _other_running(self, manager):
        with self.library_lock:
            for other in self._task_managers():
                if other is not manager and other.process is not None and other.job:
                    return {key: other.job.get(key) for key in ("id", "name", "label", "target")}

    def _advance_tasks(self):
        with self.library_lock:
            if self.stopping.is_set():
                return
            managers = self._task_managers()
            for manager in sorted((item for item in managers if item.queue.next_at() and not item._shutting_down),
                                  key=lambda item: item.queue.next_at()):
                if any(item.process is not None for item in managers):
                    break
                manager._advance_locked()

    def _configure_task_target(self, manager, identity, scope, source_id):
        manager.lock = self.library_lock
        manager.stopping = self.stopping
        manager.organizer = self.organizer
        manager.other_running = lambda: self._other_running(manager)
        def after_task():
            if self.stopping.is_set():
                return
            self.organizer.finished(manager)
            self._advance_tasks()
            threading.Thread(target=self._warm_patterns, daemon=True).start()

        manager.on_available = after_task
        manager.transfer_trash_root = self.trash.root

        def target():
            row, resolved_scope, directory = self.libraries.resolve(source_id, scope)
            if row["id"] != source_id or row["identity"] != identity or resolved_scope != scope:
                raise ValueError("任务归属的图库目录已改变")
            resolve_directory(row["linux_root"], scope)
            return {"sourceId": source_id, "identity": identity, "subScope": scope, "directory": str(directory),
                    "label": (row["name"] or Path(row["linux_root"]).name) + (" / " + scope if scope else "")}

        if source_id is not None:
            manager.resolve_target = target
    def for_library(self, raw_id=None, scope="", *, records_only=False):
        with self.library_lock:
            library_id = self.active_library_id if raw_id is None else int(raw_id)
            if library_id is None:
                if scope:
                    raise ValueError("图库子作用域不存在")
                return self
            row, scope, _ = self.libraries.resolve(library_id, scope, records_only=records_only)
            library_id = row["id"]
            key = library_id, scope
            if key in self.contexts:
                return self.contexts[key]
            library_root = self.runtime_root / "libraries" / str(library_id)
            if scope:
                library_root /= "scope-" + hashlib.sha256(scope.encode()).hexdigest()
            if records_only and not (library_root / "task-history.json").is_file():
                resolve_directory(row["linux_root"], scope, allow_offline_root=True)
            view = copy(self)
            view.active_library_id = library_id
            view.store = copy(self.store)
            view.source_identity = view.store.source_identity = row["identity"]
            view.sub_scope = view.store.sub_scope = scope
            view.library_name = row["name"] or Path(row["linux_root"]).name
            if scope:
                view.library_name += " / " + scope
                view.trash = copy(self.trash)
                view.trash.store = view.store
            view.album_registry_path = self._album_registry_for(row["linux_root"])
            view.albums = []
            view.tasks = TaskManager({
                **self.config, "sourceIdentity": row["identity"], "scopedLibrary": True,
                "taskStateRoot": str(library_root), "albums": [],
                "subScope": scope, "sourceId": library_id,
                "albumRegistryPath": str(view.album_registry_path or ""),
            })
            self._configure_task_target(view.tasks, row["identity"], scope, library_id)
            view.preflight = PreflightChecker(view.tasks)
            view.output_plan_root = library_root / "output-plans"
            view.output_plan_root.mkdir(parents=True, exist_ok=True)
            self.contexts[key] = view
            return view

    def _legacy_sources(self):
        if not self.sub_scope:
            return []
        with closing(self.store.connect_readonly()) as db:
            source_id = self.store.find_source_id(db)
            return [row[0] for row in db.execute(
                "SELECT source_id FROM library_scope_aliases WHERE parent_id=? AND scope=?",
                (source_id, self.sub_scope),
            )]

    def _legacy_history_path(self, source_id):
        return self.runtime_root / "libraries" / str(source_id) / "task-history.json"

    def _legacy_history(self):
        entries = []
        for old_id in self._legacy_sources():
            original = self.libraries.get(old_id)
            path = self._legacy_history_path(old_id)
            if path.is_file():
                for entry in TaskHistory(path, reconcile=False).snapshot()["entries"]:
                    entry.pop("parameters", None)
                    entry.pop("samples", None)
                    entry.update(legacySourceId=old_id, legacyDirectory=original["linux_root"], canReplay=False)
                    entries.append(entry)
        return entries

    def job_log(self, job_id, legacy_id=None):
        if legacy_id is not None:
            if not re.fullmatch(r"[1-9][0-9]{0,17}", legacy_id) or int(legacy_id) not in self._legacy_sources():
                raise ValueError("旧任务历史超出当前图库目录")
            return TaskHistory(self._legacy_history_path(int(legacy_id)), reconcile=False).read_log(job_id)
        return self.tasks.history.read_log(job_id)

    def _task_results(self, results):
        samples = [sample for item in results for sample in item.get("samples") or []]
        if not samples:
            return results
        shas = sorted({sample["sha256"] for sample in samples if SHA256_RE.fullmatch(sample.get("sha256", ""))})
        with closing(self.store.connect_readonly()) as db:
            source_id = self.store.find_source_id(db)
            rows = db.execute(f"""
                SELECT a.sha256, a.relative_path, a.media_kind, a.extension,
                       ({multimodel_insights.visual_risk_sql("a")}) AS risk,
                       ({multimodel_insights.ocr_privacy_sql("a")}) AS private
                FROM json_each(?) wanted CROSS JOIN assets a ON wanted.value=a.sha256
                WHERE a.source_id=? AND a.state<>'trashed'
                ORDER BY a.relative_path DESC
            """, (json.dumps(shas), source_id))
            media = {row["sha256"]: row for row in rows}
        for item in results:
            if not item.get("samples"):
                continue
            verified = []
            for sample in item["samples"]:
                row = media.get(sample["sha256"])
                if row is None:
                    continue
                protected = bool(row["risk"] or row["private"])
                kind = ("视频" if str(row["extension"]).casefold() in clipstral_index.VIDEO_EXTENSIONS
                        else "图片" if row["media_kind"] == "image" else "其他文件")
                verified.append({
                    "id": sample["sha256"][:12], "status": sample["status"], "errorCode": sample["errorCode"],
                    "relativePath": None if protected else row["relative_path"], "mediaKind": kind,
                })
            item["samples"] = verified
        return results

    def jobs_view(self, *, include_raw=False):
        snapshot = self.tasks.jobs_snapshot(include_raw=include_raw)
        try:
            target = self.tasks.resolve_target()
        except (OSError, ValueError) as error:
            snapshot["nodeError"] = str(error)
            target = None
        for entry in snapshot["history"]:
            entry["canReplay"] &= bool(target) and task_target_key(entry.get("target")) == task_target_key(target)
            entry["canResumePending"] = entry["canReplay"] and entry["name"] in RESUME_PENDING_TASKS
        history = snapshot["history"] + self._legacy_history()
        history.sort(key=lambda item: item.get("startedAt") or "", reverse=True)
        snapshot["history"] = history[:TASK_HISTORY_MAX]
        self._task_results([snapshot["current"], *snapshot["history"]])
        return snapshot

    def maintain_library(self, library_id, body, *, delete=False):
        with self.library_lock:
            related = [view for (source_id, _), view in self.contexts.items() if source_id == library_id]
            if any(view.tasks.process is not None or (delete and view.tasks.queue.next_at()) for view in related):
                raise ValueError("请先完成或取消该图库的任务")
            if delete:
                if body.get("confirm") is not True:
                    raise ValueError("删除图库索引须二次确认")
                self.libraries.delete(library_id, self.ocr_index_path or ocr_semantic_index.DEFAULT_INDEX_DB)
                for view in related:
                    self.organizer.plans.pop(view.tasks, None)
                if self.active_library_id == library_id:
                    self.active_library_id = next((entry["id"] for entry in self.libraries.list(None)), None)
                for key in tuple(self.contexts):
                    if key[0] == library_id:
                        self.contexts.pop(key)
                return {"deleted": library_id, "activeId": self.active_library_id}
            root = self.libraries.rebind(library_id, body.get("path"), self.trash.root())
            for view in related:
                self.organizer.plans.pop(view.tasks, None)
                view.album_registry_path = self._album_registry_for(root)
                view.albums = []
                view.tasks.album_registry_path = view.album_registry_path
                view.tasks.albums = {}
                view.tasks.scoped_library = True
            return {"id": library_id, "linuxPath": root}

    def _album_registry_for(self, linux_root):
        paths = [self.runtime_root / "albums.json",
                 *sorted((self.runtime_root / "albums/libraries").glob("*.json"))]
        for path in paths:
            try:
                if local_path(json.loads(path.read_text(encoding="utf-8"))["sourceRoot"]) == Path(linux_root):
                    return path
            except (OSError, ValueError, KeyError, TypeError):
                continue
        return None

    def select_library(self, raw_id, scope=""):
        if type(raw_id) is not int or raw_id < 1:
            raise ValueError("图库编号无效")
        with self.library_lock:
            row, scope, _ = self.libraries.resolve(raw_id, scope)
            self.active_library_id = row["id"]
            return {"activeId": row["id"], "activeSubScope": scope}

    def asset_maintenance(self, route, body):
        with self.library_lock:
            if self.tasks.process is not None or self._other_running(self.tasks):
                raise ValueError("请等待当前运行的任务结束")
            with closing(self.store.connect_readonly()) as db:
                source_id = self.store.source_id(db)
            if route == "/api/trash/empty":
                if body.get("confirm") is not True:
                    raise ValueError("彻底删除须二次确认")
                return self.trash.change(source_id, body.get("ids"), "emptying", empty_snapshot=body.get("emptySnapshot"))
            if route == "/api/trash/restore":
                return self.trash.change(source_id, body.get("ids"), "restoring")
            if route == "/api/trash/retry":
                return self.trash.recover(source_id)
            single = route == "/api/trash/move-single"
            shas = selected_hashes(body, limit=1) if single else selected_hashes(body)
            reason = str(body.get("reason") or "工作台手动移入")[:250]
            if single:
                return self.trash.move(source_id, shas, reason, expected_files=body.get("confirmFiles") or 1)
            if route == "/api/trash/move":
                return self.trash.move(source_id, shas, reason)
            if self.sub_scope:
                raise ValueError("请在图库总览清除跨目录共享的内容索引")
            if body.get("confirm") is not True:
                raise ValueError("清除数据库记录须二次确认")
            move_original = body.get("moveOriginal", False)
            clean_cache = body.get("cleanCache", False)
            if type(move_original) is not bool or type(clean_cache) is not bool:
                raise ValueError("清除选项必须为布尔值")
            if move_original:
                result = self.trash.move(source_id, shas, "清除数据库记录", allow_trashed=True)
                if result["errors"]:
                    return result
            return asset_purge.purge(
                self.store, source_id, shas, index_path=self.ocr_index_path or ocr_semantic_index.DEFAULT_INDEX_DB,
                preview=self.preview_root, hq_root=self.hq_cache_root, clean_cache=clean_cache,
                tile_store=self.overview_store, face_root=self.face_root,
            )


    def static_asset(self, route: str) -> tuple[Path | None, bool]:
        if route in {"/", "/v2", "/v2/"}:
            return self.v2_assets_root / "index.html", True
        if route in {"/legacy", "/legacy/"}:
            return self.legacy_assets_root / "index.html", True
        if route in {"/app.js", "/styles.css", "/legacy/app.js", "/legacy/styles.css"}:
            return self.legacy_assets_root / route.rsplit("/", 1)[-1], False
        if route in {"/v2/styles.css", "/v2/favicon.svg"} or re.fullmatch(r"/(?:v2/)?js/[a-z]+(?:-[a-z]+)*[.]js", route):
            return self.v2_assets_root / route.removeprefix("/v2/").lstrip("/"), False
        return None, False

def run_service(config):
    from platform_compat import lock_file, unlock_file

    directory = catalog.resolve_database(config["database"]).parent
    # Lock before history reconciliation or loading privacy preferences, across all ports.
    with (directory / ".review-service.lock").open("a+b") as stream:
        try:
            lock_file(stream, blocking=False)
        except BlockingIOError as error:
            raise ValueError("该数据目录已在使用或正在关闭，请稍后再试。") from error
        try:
            application = ReviewApplication(config)
            plugins._preflight = application.preflight
            application.run(start_background_warmup=True)
        finally:
            unlock_file(stream)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config-base64", required=True)
    parser.add_argument("--stderr-log", type=Path)
    arguments = parser.parse_args()
    if arguments.stderr_log:
        sys.stderr = arguments.stderr_log.open("w", encoding="utf-8", buffering=1)
    run_service(decode_config(arguments.config_base64))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
