#!/usr/bin/env python3
"""Loopback-only human review server for image-library."""

from __future__ import annotations

import argparse
import base64
import hashlib
import importlib.util
import json
import hmac
import ipaddress
import math
import mimetypes
import os
import re
import select
import signal
import shutil
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from contextlib import closing
from copy import copy
from functools import lru_cache
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from itertools import combinations
from pathlib import Path, PureWindowsPath
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, unquote, urlparse
from urllib.request import Request, urlopen

import asset_purge
import blue_eye_scanner
import catalog
import clipstral_index
import color_spectrum
from ai_tool_registry import CatalogToolSpec, ToolSpec, TOOLS
import apple_metadata_importer
from ai_tool_runner import upgrade_options
from task_commands import (
    RESUME_PENDING_TASKS, SUB_SCOPE_TASKS, TASK_CAPABILITIES, TaskDefinitions, bounded_integer, build_command,
    normalize_relative_path, task_batch_limit,
)
import copier
import events_and_value
from library_registry import LibraryRegistry, local_path, paths_below, resolve_directory
from library_scope import ScopeConnection, restrict
from library_transfers import LibraryTransfers
import background_prep
import overview_tiles
from pattern_templates import DEFAULT_SCORE_FLOOR, PRUNE_LIMITS, PatternTemplates, threshold_value
from project_trash import ProjectTrash, selected_hashes
import multimodel_insights
import ocr_semantic_index
import query_planner
import semantic_index
import text_scanner
import text_semantics
import vlm_safety_arbiter
from catalog import utc_now
from task_history import TASK_HISTORY_MAX, TaskHistory, TaskQueue, task_target_key
from task_timings import (
    TIMING_MAX_SAMPLES, TIMING_MIN_SAMPLES, TIMING_WINDOW, TaskTimings,
    timing_item_count, valid_timing_seconds,
)

try:
    import hq_cache
except ModuleNotFoundError:
    hq_cache_spec = importlib.util.spec_from_file_location(
        "image_library_hq_cache", Path(__file__).with_name("hq_cache.py")
    )
    if hq_cache_spec is None or hq_cache_spec.loader is None:
        raise
    hq_cache = importlib.util.module_from_spec(hq_cache_spec)
    hq_cache_spec.loader.exec_module(hq_cache)
try:
    import heif_decode
except ModuleNotFoundError:
    heif_spec = importlib.util.spec_from_file_location(
        "image_library_heif_decode", Path(__file__).with_name("heif_decode.py")
    )
    if heif_spec is None or heif_spec.loader is None:
        raise
    heif_decode = importlib.util.module_from_spec(heif_spec)
    heif_spec.loader.exec_module(heif_decode)
try:
    import sensitivity_fusion
except ModuleNotFoundError:
    fusion_spec = importlib.util.spec_from_file_location(
        "image_library_sensitivity_fusion", Path(__file__).with_name("sensitivity_fusion.py")
    )
    if fusion_spec is None or fusion_spec.loader is None:
        raise
    sensitivity_fusion = importlib.util.module_from_spec(fusion_spec)
    fusion_spec.loader.exec_module(sensitivity_fusion)
try:
    import archiver
except ModuleNotFoundError:
    archiver_spec = importlib.util.spec_from_file_location(
        "image_library_archiver", Path(__file__).with_name("archiver.py")
    )
    if archiver_spec is None or archiver_spec.loader is None:
        raise
    archiver = importlib.util.module_from_spec(archiver_spec)
    archiver_spec.loader.exec_module(archiver)
try:
    import joycaption
except ModuleNotFoundError:
    joycaption_spec = importlib.util.spec_from_file_location(
        "image_library_joycaption", Path(__file__).with_name("joycaption.py")
    )
    if joycaption_spec is None or joycaption_spec.loader is None:
        raise
    joycaption = importlib.util.module_from_spec(joycaption_spec)
    joycaption_spec.loader.exec_module(joycaption)
try:
    import timing_events
except ModuleNotFoundError:
    timing_events_spec = importlib.util.spec_from_file_location(
        "image_library_timing_events", Path(__file__).with_name("timing_events.py")
    )
    if timing_events_spec is None or timing_events_spec.loader is None:
        raise
    timing_events = importlib.util.module_from_spec(timing_events_spec)
    timing_events_spec.loader.exec_module(timing_events)
try:
    import diagnose_failures
except ModuleNotFoundError:
    diagnose_spec = importlib.util.spec_from_file_location(
        "image_library_diagnose_failures", Path(__file__).with_name("diagnose_failures.py")
    )
    if diagnose_spec is None or diagnose_spec.loader is None:
        raise
    diagnose_failures = importlib.util.module_from_spec(diagnose_spec)
    diagnose_spec.loader.exec_module(diagnose_failures)
try:
    import perceptual_hash
except ModuleNotFoundError:
    hash_spec = importlib.util.spec_from_file_location(
        "image_library_perceptual_hash", Path(__file__).with_name("perceptual_hash.py")
    )
    if hash_spec is None or hash_spec.loader is None:
        raise
    perceptual_hash = importlib.util.module_from_spec(hash_spec)
    hash_spec.loader.exec_module(perceptual_hash)


SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
FAST_CONFIRM_LIMIT = 500
OPEN_REVIEW_ASSET_SQL = "a.state = 'active' AND a.classification_status = 'classified' AND a.review_required = 1"
REVIEW_CATALOG_ASSET_SQL = f"(a.classification_status = 'classified' OR {blue_eye_scanner.VIDEO_ASSET_SQL})"
REGULAR_LIVE_VIDEO_SQL = f"""EXISTS (
    SELECT 1 FROM assets v WHERE v.source_id = lp.source_id AND v.sha256 = lp.video_sha256
      AND {multimodel_insights.space_filter_sql("sfw", "v")}
)"""
OPEN_REVIEW_EXISTS_SQL = f"""EXISTS (
    SELECT 1 FROM assets a WHERE a.source_id = q.source_id AND a.sha256 = q.sha256
      AND {OPEN_REVIEW_ASSET_SQL}
)"""
FINAL_STATUSES = {"approved", "corrected"}
ALL_STATUSES = FINAL_STATUSES | {"deferred"}
ARTWORK_DEFINITION_VERSION = 1
ARTWORK_ACTIONS = {"artwork", "not_artwork", "accept_model", "clear"}
PRIVACY_ACTIONS = (*catalog.MANUAL_PRIVACY_TAGS, "clear")
ORGANIZATION_SCOPES = {"active", "archived", "all"}
TAG_FIELDS = (
    "purposeTags", "subjectTags", "sceneTags", "documentTags", "uiTags",
    "privacySignals", "qualityTags", "artworkTags",
)
SCALAR_FIELDS = (
    "contentType", "captureType", "visualMedium", "artworkPresence",
    "sensitivity", "realPerson",
)
FALLBACK_TAGS = {
    "purposeTags": {"ordinary", "unknown"},
    "sceneTags": {"unknown"},
    "documentTags": {"none"},
    "uiTags": {"none"},
    "privacySignals": {"none"},
    "qualityTags": {"clear"},
    "artworkTags": {"none"},
}
PRIVACY_REVIEW_SIGNALS = {
    "address", "phone_number", "email_address", "account_identifier",
    "credential", "signature", "location", "license_plate", "medical_information",
}
WD_MODEL_ID = "SmilingWolf/wd-eva02-large-tagger-v3"
WD_MODEL_REVISION = "b25b82a03f7282e41aa2f257a52c7583b710bd1c"
WD_MODEL_KEY = f"{WD_MODEL_ID}@{WD_MODEL_REVISION}"
RAM_MODEL_ID = "xinyu1205/recognize-anything-plus-model"
RAM_REPOSITORY_REVISION = "84d4aee3a0265c4e0df1f714f0572011d1bf2ec3"
RAM_CODE_REVISION = "7cb804a8609e9f4b1a50b7f31436d2df40bb9481"
RAM_TOKENIZER_ID = "bert-base-uncased"
RAM_TOKENIZER_REVISION = "86b5e0934494bd15c9632b12f734a8a67f723594"
RAM_CHECKPOINT_SHA256 = "497c178836ba66698ca226c7895317e6e800034be986452dbd2593298d50e87d"
RAM_PREPROCESSING_VERSION = 1
RAM_RESULT_SCHEMA_VERSION = 1
RAM_PROFILE = {
    "analysisKind": "general_dense_tagger",
    "modelId": RAM_MODEL_ID,
    "modelRepositoryRevision": RAM_REPOSITORY_REVISION,
    "modelCodeRevision": RAM_CODE_REVISION,
    "checkpointSha256": RAM_CHECKPOINT_SHA256,
    "tokenizerId": RAM_TOKENIZER_ID,
    "tokenizerRevision": RAM_TOKENIZER_REVISION,
    "preprocessingVersion": RAM_PREPROCESSING_VERSION,
    "resultSchemaVersion": RAM_RESULT_SCHEMA_VERSION,
    "imageSize": 384,
    "thresholdMode": "official-per-class",
    "candidateScoreFloor": 0.15,
    "maximumCandidateTags": 128,
    "deterministicAlgorithms": True,
    "cublasWorkspaceConfig": ":4096:8",
}
RAM_PROFILE_DIGEST = hashlib.sha256(json.dumps(
    RAM_PROFILE, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
).encode("utf-8")).hexdigest()
RAM_MODEL_REVISION = f"{RAM_REPOSITORY_REVISION}:profile-{RAM_PROFILE_DIGEST[:16]}"
RAM_PROFILE_KEY = f"general_dense_tagger:{RAM_MODEL_ID}@{RAM_MODEL_REVISION}"
SUMMARY_MODEL_ID = "image-library/important-tag-summary"
SUMMARY_POLICY_VERSION = "2026-08-07.2"
SUMMARY_POLICY_FINGERPRINT = "runtime-registered-by-ram-tagger"
ANALYSIS_MODEL_LABELS = {
    "general_vision_classifier": "通用视觉模型",
    "general_dense_tagger": "RAM++ 通用密集标签",
    "important_tag_summary": "确定性重要摘要",
    "wd_tagger": "WD 动漫/漫画标签",
    "adult_semantic_captioner": "JoyCaption 成人语义描述",
    "text_safety_semantics": "文本安全语义",
    "text_privacy_semantics": "隐私语义评级",
    "text_safety_ocr": "PP-OCR 文字区域",
    "explicit_region_detector": "NudeNet 显式部位",
    "nsfw_image_classifier": "Marqo 全图 NSFW",
    "nsfw_blue_eye_classifier": "Blue-Eye 高清安全复核",
    "vlm_safety_arbiter": "Qwen3.6 争议图终审",
    "nsfw_secondary_classifier": "Freepik 通用安全复核",
    "aesthetic_quality": "Aesthetic V2.5 美学与画质",
    "face_detection": "InsightFace 人物聚类",
}
# Whitelisted retry tasks map to the exact analysis roles they re-run. The
# preview never accepts arbitrary SHAs or cross-library parameters.
RETRY_TASK_KINDS: dict[str, tuple[str, ...]] = {
    "retry": ("general_vision_classifier",),
    "ram-tagger": ("general_dense_tagger", "important_tag_summary"),
    "wd-tagger": ("wd_tagger",),
    "joycaption": ("adult_semantic_captioner",),
    "text-scan": ("text_safety_ocr",),
    "text-scan-random": ("text_safety_ocr",),
    "text-semantics": ("text_safety_semantics", "text_privacy_semantics"),
    "text-semantics-random": ("text_safety_semantics", "text_privacy_semantics"),
    "photo-safety": ("explicit_region_detector", "nsfw_image_classifier"),
    "nudenet-scan": ("explicit_region_detector",),
    "marqo-nsfw": ("nsfw_image_classifier",),
    "blue-eye-nsfw": ("nsfw_blue_eye_classifier",),
    "vlm-safety-arbiter": ("vlm_safety_arbiter",),
    "freepik-nsfw": ("nsfw_secondary_classifier",),
    "aesthetic-scan": ("aesthetic_quality",),
    "face-scan": ("face_detection",),
}
RETRY_NOT_RECOMMENDED = {diagnose_failures.MISSING_FILE, diagnose_failures.DECODE}
MEMORY_NOTE_MAX = 1000
# Tasks whose worker can be executed against the exact previewed failure set.
# Others intentionally refuse exact retry instead of rescanning un-analyzed or
# successful content.
RETRY_EXACT_TASKS = {"wd-tagger", "ram-tagger", "joycaption", "vlm-safety-arbiter"}
# Bound the previewed failure set so a preview/execution never becomes an
# unbounded scan. A larger scope must be narrowed before it can be launched.
RETRY_PREVIEW_LIMIT = 500

# Bound the perceptual-hash scan so a similar-candidates request can never
# become an unbounded O(N) pass over a very large library.  When the scoped set
# is larger than this budget the scan is a deterministic sample and the response
# marks ``scanTruncated`` so the limitation is explicit.
SIMILAR_SCAN_BUDGET = 5000
# Lightweight preflight capabilities. Paths/revisions mirror the install
# scripts and existing spec helpers (never a second runtime definition).
PREFLIGHT_CACHE_SECONDS = 20
PREFLIGHT_GPU_TIMEOUT = 3
TEXT_SCAN_DETECTION_REVISION = "61323801669c338b7891481ec7bac61ce31b576a"
TEXT_SCAN_RECOGNITION_REVISION = "50c7eacafc52fa7bcf4194e8cd08e46f8558504b"
TEXT_SEMANTIC_SAFETY_REVISION = "6ec42827da0c1ff11e7a49dc269d2e810d27e108"
TEXT_SEMANTIC_PRIVACY_REVISION = "cdbee75f17c01a7cc42f958dc650907174af0554"
MARQO_MODEL_REVISION = "0c26ec22111b83f106d72a55f611ec35962bcb65"
NUDENET_MODEL_VERSION = "3.4.2"


def joycaption_model_spec() -> dict[str, Any]:
    model_dir = (
        Path.home() / ".local/share/image-library/models/llama-joycaption-beta-one-hf-llava"
        / joycaption.REPOSITORY_REVISION
    )
    python = Path.home() / ".local/share/image-library/venvs/joycaption/bin/python"
    installed = (
        python.is_file() and (model_dir / "config.json").is_file()
        and (model_dir / "model.safetensors.index.json").is_file()
        and (model_dir / "tokenizer.json").is_file()
    )
    return {
        "id": joycaption.MODEL_ID,
        "revision": joycaption.MODEL_REVISION,
        "profileKey": joycaption.PROFILE_KEY,
        "label": "JoyCaption Beta One · 事实描述 + Rule34 详细标签",
        "installed": installed,
        "modelDir": str(model_dir),
        "python": str(python),
    }


def ram_model_spec() -> dict[str, Any]:
    model_dir = (
        Path.home() / ".local/share/image-library/models/recognize-anything-plus"
        / RAM_REPOSITORY_REVISION
    )
    python = Path.home() / ".local/share/image-library/venvs/photo-safety/bin/python"
    return {
        "id": RAM_MODEL_ID,
        "revision": RAM_MODEL_REVISION,
        "profileKey": RAM_PROFILE_KEY,
        "label": "RAM++ Swin-Large · 通用密集标签",
        "installed": python.is_file() and (model_dir / "ram_plus_swin_large_14m.pth").is_file(),
        "modelDir": str(model_dir),
        "python": str(python),
    }


def specialized_model_specs() -> list[dict[str, Any]]:
    model_dir = (
        Path.home() / ".local/share/image-library/models/wd-eva02-large-tagger-v3"
        / WD_MODEL_REVISION
    )
    python = Path.home() / ".local/share/image-library/venvs/wd-tagger/bin/python"
    installed = (
        python.is_file() and (model_dir / "model.onnx").is_file()
        and (model_dir / "selected_tags.csv").is_file()
    )
    return [{
        "key": WD_MODEL_KEY,
        "id": WD_MODEL_ID,
        "revision": WD_MODEL_REVISION,
        "label": "WD EVA02-Large Tagger v3 · Danbooru",
        "installed": installed,
        "modelDir": str(model_dir),
        "python": str(python),
    }]


def decode_config(encoded: str) -> dict[str, Any]:
    return json.loads(base64.urlsafe_b64decode(encoded.encode("ascii")).decode("utf-8"))


def json_array(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        value = json.loads(value or "[]")
    return [str(item) for item in value]


def _normalize_linux_runtime_path(value: str) -> str:
    if os.name == "posix" and re.match(r"^[A-Za-z]:[\\/]", value):
        path = PureWindowsPath(value)
        return "/".join(("/mnt", path.drive[0].lower(), *path.parts[1:]))
    return value


def _linux_to_windows_path(path: Path) -> str:
    parts = path.parts
    if len(parts) >= 3 and parts[:2] == ("/", "mnt") and re.fullmatch(r"[A-Za-z]", parts[2]):
        return str(PureWindowsPath(parts[2].upper() + ":\\", *parts[3:]))
    return subprocess.check_output(["wslpath", "-w", str(path)], text=True).rstrip("\r\n")


def _launch_explorer(command: list[str]) -> None:
    # The Windows-started WSL service may have a Linux-only PATH.
    executable = shutil.which(command[0]) or "/mnt/c/Windows/explorer.exe"
    subprocess.Popen([executable, *command[1:]], stdin=subprocess.DEVNULL, close_fds=True)


def load_album_registry(path: Path | None, source_identity: str) -> list[dict[str, str]]:
    """Read the small local registry on demand so a running console sees new albums."""
    if path is None or not path.is_file():
        return []
    payload = json.loads(path.read_text(encoding="utf-8"))
    if int(payload.get("schemaVersion", 0)) != 1:
        raise ValueError("不支持的相册注册表版本")
    registry_identity = re.sub(r"[\\/]", "", str(payload.get("sourceRoot", ""))).casefold()
    catalog_identity = re.sub(r"[\\/]", "", source_identity).casefold()
    if not registry_identity or registry_identity != catalog_identity:
        # WSL-native library identities can be stored alongside the UNC form
        # which the Windows album launcher uses for the same directory.
        if not source_identity.startswith("/") or local_path(payload.get("sourceRoot")) != local_path(source_identity):
            raise ValueError("相册注册表不属于当前图片源")
    albums: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in payload.get("albums", []):
        name = str(item.get("name", "")).strip()
        if not name or len(name) > 120 or any(ord(character) < 32 for character in name):
            raise ValueError("相册名称不安全")
        folded = name.casefold()
        if folded in seen:
            raise ValueError("相册名称重复")
        seen.add(folded)
        albums.append({"name": name, "path": normalize_relative_path(str(item.get("path", "")))})
    return sorted(albums, key=lambda item: item["name"].casefold())


class TaskManager(TaskDefinitions):
    _joycaption_model_spec = staticmethod(joycaption_model_spec)
    _ram_model_spec = staticmethod(ram_model_spec)
    _marqo_model_revision = MARQO_MODEL_REVISION
    _wd_model_key = WD_MODEL_KEY

    def __init__(self, config: dict[str, Any]) -> None:
        self.windows_entry = str(config["windowsEntry"])
        self.windows_powershell = str(config.get("windowsPowerShell", "pwsh.exe"))
        self.windows_runtime_root = str(config["runtimeRoot"])
        self.runtime_root = _normalize_linux_runtime_path(self.windows_runtime_root)
        self.distribution = str(config.get("distribution", "Ubuntu"))
        self.ollama_uri = str(config.get("ollamaUri", "http://127.0.0.1:11434")).rstrip("/")
        self.ollama_model = str(config.get("ollamaModel", "gemma3:12b"))
        registry_value = str(config.get("albumRegistryPath", "")).strip()
        self.album_registry_path = Path(registry_value) if registry_value else None
        self.albums = {
            str(item["name"]): str(item.get("path", "")) for item in config.get("albums", [])
        }
        self.database = str(config["database"])
        self.scoped_library = bool(config.get("scopedLibrary"))
        self.sub_scope = config.get("subScope", "")
        self.source_id = config.get("sourceId")
        self.windows_library = str(config.get("libraryName") or "default")
        self.ocr_index_path = Path(config["ocrIndexPath"]).expanduser() if config.get("ocrIndexPath") else None
        self.hq_cache_root = Path(config.get("hqCacheRoot", hq_cache.DEFAULT_CACHE_ROOT)).expanduser().resolve()
        self.source_identity = str(config["sourceIdentity"])
        self.preview_root = str(config.get("previewRoot", Path(self.runtime_root) / "preview"))
        self.specialized_models = {item["key"]: item for item in specialized_model_specs()}
        state_root = Path(config.get("taskStateRoot", self.runtime_root))
        self.timings = TaskTimings(state_root / "analysis-timings.json")
        self.history = TaskHistory(state_root / "task-history.json")
        self.retry_plan_root = state_root / "retry-plans"
        self.retry_plan_root.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.other_running = lambda: None
        self.resolve_target = lambda: None
        self.on_available = self._advance_locked
        self.process: subprocess.Popen[str] | None = None
        self.queue = TaskQueue()
        self._shutting_down = False
        self.job: dict[str, Any] | None = None
        self._job_started_monotonic: float | None = None
        self._pipeline_step_started: float | None = None
        self._pipeline_typical: list[float] = []
        self._seen_item_events: set[tuple[Any, ...]] = set()

    def _refresh_albums(self) -> None:
        if self.album_registry_path is None:
            return
        self.albums = {
            item["name"]: item["path"]
            for item in load_album_registry(self.album_registry_path, self.source_identity)
        }

    def _clear_general_model_cache(self) -> dict[str, Any]:
        result = {"requested": True, "cleared": False, "model": self.ollama_model}
        try:
            request = Request(
                f"{self.ollama_uri}/api/generate",
                data=json.dumps({
                    "model": self.ollama_model, "prompt": "", "stream": False, "keep_alive": 0,
                }).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urlopen(request, timeout=15) as response:
                response.read()
            result["cleared"] = True
        except (HTTPError, URLError, TimeoutError, OSError) as error:
            result["warning"] = f"{type(error).__name__}: {error}"
        return result

    def task_pending_count(self, name: str, parameters: dict[str, Any], *, details=None) -> int | None:
        if name in self.NO_LIMIT_TASKS or name in {"scan", "archive-execute", "archive-restore"}:
            return None
        album_name = str(parameters.get("album", "")).strip()
        album = ""
        if album_name and name in self.ALBUM_TASKS:
            self._refresh_albums()
            if album_name not in self.albums:
                raise ValueError("相册名称未注册")
            album = normalize_relative_path(self.albums[album_name])
        extensions = [item.strip() for item in str(parameters.get("extension", "")).split(",") if item.strip()]
        classification = self._classification(parameters)
        scope = self._scope(parameters)
        force = parameters.get("force") is True
        arguments = argparse.Namespace(
            album=album, input_path="", extension=extensions, scope=scope, classification=classification,
            force=force, sha256="", limit=0, random=False, all_content=name not in {"photo-safety", "nudenet-scan"},
        )
        database = Path(self.database).expanduser().resolve().as_uri()
        with closing(sqlite3.connect(database + "?mode=ro", uri=True, timeout=4, factory=ScopeConnection)) as connection:
            connection.row_factory = sqlite3.Row
            source_id = catalog.get_source_id(connection, self.source_identity)
            if self.sub_scope:
                restrict(connection, source_id, self.sub_scope)
            if name == "ingest":
                from ingest import pending_shas

                root = connection.execute("SELECT linux_root FROM sources WHERE id = ?", (source_id,)).fetchone()[0]
                return len(pending_shas(connection, source_id, Path(root), Path(self.preview_root)))
            if name in self.GENERAL_MODEL_TASKS and name != "classify-one":
                arguments.input_path = album
                arguments.retry_errors = name == "retry"
                arguments.force = False  # Batch classification always selects its pending or failed queue.
                if name == "heic":
                    arguments.extension = ["heic", "heif"]
                where, bindings = catalog.classification_pending_filter(source_id, arguments)
                return connection.execute(f"SELECT COUNT(DISTINCT sha256) FROM assets WHERE {where}", bindings).fetchone()[0]
            if name in {"text-scan", "text-scan-random"}:
                arguments.ocr_selection = parameters.get("ocrSelection", "all")
                rules_file = Path(__file__).resolve().parent.parent / "config/text_scan_rules.json"
                rules, rules_sha = text_scanner.load_rules(rules_file)
                signature = text_scanner.scan_signature(
                    rules, parameters.get("orientationMode", "auto"), parameters.get("inputQuality", "auto"),
                )
                revision = text_scanner.analysis_revision(signature, rules_sha)
                return len(text_scanner.select_candidates(connection, source_id, arguments, revision))
            if name in {"text-semantics", "text-semantics-random"}:
                return len(text_semantics.select_candidates(connection, source_id, arguments))
            if spec := TOOLS.get(name):
                if isinstance(spec, CatalogToolSpec):
                    if name == apple_metadata_importer.REUSE and details is not None:
                        _, report = apple_metadata_importer.reuse_plan(connection, source_id)
                        details.update(report)
                        return report["matched"]
                    return spec.plan(connection, source_id, parameters)
                classification = catalog.normalize_classification_scope(
                    parameters.get("classification"), spec.default_classification,
                )
                return len(spec.pending(connection, source_id, classification, *upgrade_options(parameters)))
            if name == "hq-cache-build":
                return sum(1 for _ in hq_cache.pending_images(
                    connection, source_id, cache_root=hq_cache.DEFAULT_CACHE_ROOT,
                    extensions=hq_cache._extensions(extensions), force=force, scope=scope, classification=classification,
                ))
            if name == "clipstral-index":
                candidates, skipped = clipstral_index.candidate_plan(
                    connection, source_id, parameters.get("mediaMode", "videos"),
                    force=force, scope=scope,
                    classification=self._classification({"classification": "all", **parameters}),
                )
                if details is not None:
                    details["scopeSkippedCount"] = skipped
                return len(candidates)
            if name == "ocr-semantic-index":
                state = ocr_semantic_index.index_work_plan(
                    connection, source_id, self.ocr_index_path or ocr_semantic_index.DEFAULT_INDEX_DB, force=force,
                )
                if details is not None:
                    details.update(state)
                return state["pendingCount"]
            if name == "semantic-index":
                return len(semantic_index.select_unindexed_assets(connection, source_id, semantic_index.DEFAULT_MODEL_ID, 0))
            if name == "zero-shot-triage":
                return connection.execute(
                    """SELECT COUNT(DISTINCT a.sha256) FROM assets a JOIN asset_embeddings e
                       ON e.source_id = a.source_id AND e.sha256 = a.sha256 AND e.model_id = ?
                       WHERE a.source_id = ? AND a.state = 'active' AND a.classification_status = 'pending'""",
                    (semantic_index.DEFAULT_MODEL_ID, source_id),
                ).fetchone()[0]
            if name == "preview":
                return connection.execute(
                    "SELECT COUNT(*) FROM assets WHERE source_id = ? AND state = 'active' AND classification_status = 'classified'",
                    (source_id,),
                ).fetchone()[0]
            if name in {"wd-tagger", "ram-tagger", "joycaption"}:
                if name == "wd-tagger":
                    from wd_tagger import select_candidates
                elif name == "ram-tagger":
                    from ram_tagger import select_candidates
                else:
                    select_candidates = joycaption.select_candidates
                return len(select_candidates(connection, source_id, arguments))
            if name in {"aesthetic-scan", "face-scan"}:
                if name == "aesthetic-scan":
                    from aesthetic_scanner import _select_candidates
                    return len(_select_candidates(connection, source_id, 0, force, scope, classification))
                from face_scanner import _select_candidates
                return len(_select_candidates(connection, source_id, 0, force, scope, classification, False))
            if name == "blue-eye-nsfw":
                arguments.videos_only = parameters.get("videosOnly") is True
                arguments.include_videos = parameters.get("includeVideos") is True
                return len(blue_eye_scanner.select_candidates(connection, source_id, arguments))
            if name == "vlm-safety-arbiter":
                return len(vlm_safety_arbiter.select_candidates(
                    connection, source_id,
                    dispute_mode=parameters.get("disputeMode", "disputed"), limit=0, force=force, scope=scope,
                    classification=self._classification({"classification": "all", **parameters}),
                ))
            if name in {"freepik-nsfw", "nudenet-scan", "marqo-nsfw", "photo-safety"}:
                import freepik_nsfw_scanner
                import photo_safety_scanner as safety

                models = {
                    "freepik-nsfw": [(freepik_nsfw_scanner.MODEL_ID, freepik_nsfw_scanner.MODEL_REVISION)],
                    "nudenet-scan": [(safety.NUDENET_MODEL_ID, safety.NUDENET_MODEL_REVISION)],
                    "marqo-nsfw": [(safety.MARQO_MODEL_ID, safety.MARQO_MODEL_REVISION)],
                    "photo-safety": [(safety.NUDENET_MODEL_ID, safety.NUDENET_MODEL_REVISION),
                                     (safety.MARQO_MODEL_ID, safety.MARQO_MODEL_REVISION)],
                }
                return len({row["sha256"] for model in models[name]
                            for row in safety.select_candidates(connection, source_id, arguments, *model)})
        return None

    _command = build_command

    @staticmethod
    def _reject_internal_parameters(parameters: dict[str, Any]) -> None:
        """Refuse client-supplied internal control fields.

        The public task API must never accept internal keys such as
        ``_retryShaFile``; those are only injected by the server through the
        trusted :meth:`start_retry_plan` path.  Rejecting (rather than silently
        dropping) makes a forged request fail closed.
        """
        reserved = sorted(str(key) for key in parameters if str(key).startswith("_"))
        if reserved:
            raise ValueError(f"任务参数不接受内部字段：{', '.join(reserved)}")

    def _write_retry_plan_locked(self, shas: list[str]) -> Path:
        """Write a content-addressed retry plan inside the task lock.

        The file name is derived from the exact SHA set, so a default retry and
        an ``includeRisky`` retry can never overwrite each other's plan even
        when they share a preview fingerprint.
        """
        payload = "\n".join(sorted(shas)) + "\n"
        content_key = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]
        plan_path = self.retry_plan_root / f"plan-{content_key}.sha256"
        temporary = plan_path.with_suffix(plan_path.suffix + ".tmp")
        temporary.write_text(payload, encoding="utf-8")
        os.replace(temporary, plan_path)
        return plan_path

    def start(self, name: str, parameters: Any, *, enqueue: bool = False) -> dict[str, Any]:
        if not isinstance(parameters, dict):
            raise ValueError("任务参数必须是对象")
        self._reject_internal_parameters(parameters)
        with self.lock:
            if self._shutting_down:
                raise ValueError("复核服务正在关闭")
            if not enqueue or (self.process is None and not self.other_running()):
                return self._launch(name, parameters, None)
            self.queue.check_capacity()
            target = self.resolve_target()
            command = self._command(name, parameters)
            return self.queue.enqueue(name, self.TASK_LABELS[name], parameters, command, target=target)

    def remove_queued(self, job_id: str | None = None) -> dict[str, Any]:
        with self.lock:
            if job_id is None:
                self.queue.clear()
            else:
                self.queue.remove(job_id)
            return {"queue": self.queue.snapshot()}

    def jobs_snapshot(self, *, include_raw=True) -> dict[str, Any]:
        with self.lock:
            current = self.snapshot(include_timing=include_raw)
            return {
                "current": current,
                "occupiedBy": self.other_running(),
                "queue": self.queue.snapshot(),
                "history": [
                    {key: value for key, value in entry.items() if key != "parameters"}
                    | {"canReplay": entry.get("parameters") is not None and entry.get("target") is not None}
                    for entry in self.history.snapshot()["entries"] if entry["status"] != "running"
                ],
            }

    def _advance_locked(self) -> None:
        while (entry := self.queue.pop_next()) is not None:
            try:
                self._launch(entry["name"], entry["parameters"], None, queued=entry)
            except (OSError, ValueError) as error:
                if self.job is None or self.job.get("id") != entry["id"]:
                    now = utc_now()
                    job = {"id": entry["id"], "name": entry["name"], "label": entry["label"],
                           "target": entry.get("target"), "startedAt": now, "finishedAt": now,
                           "status": "failed", "error": str(error)}
                    self.history.start(job, entry["parameters"], replayable=False)
                    self.history.finalize(job)
                    self.job = job
                continue
            return

    def start_retry_plan(self, name: str, parameters: Any, shas: Any) -> dict[str, Any]:
        """Trusted internal entry point for a previewed failure-set retry.

        Only the server calls this with SHAs it derived from its own preview.
        The bounded plan file is written and consumed inside the same task lock,
        so two selections can never race over a shared file, and no
        client-supplied path is accepted.
        """
        if not isinstance(parameters, dict):
            raise ValueError("任务参数必须是对象")
        self._reject_internal_parameters(parameters)
        if not isinstance(shas, (list, tuple, set)):
            raise ValueError("内部续跑计划必须是 SHA-256 列表")
        cleaned: list[str] = []
        for value in shas:
            token = str(value).strip().lower()
            if not SHA256_RE.fullmatch(token):
                raise ValueError("内部续跑计划包含无效 SHA-256")
            if token not in cleaned:
                cleaned.append(token)
        if not cleaned:
            raise ValueError("内部续跑计划为空")
        return self._launch(name, parameters, cleaned)

    def _pipeline_estimate(self, target, parameters):
        limit = task_batch_limit(parameters.get("limit"))
        durations = []
        for entry in self.history.snapshot()["entries"]:
            if (entry["name"] != "ingest" or entry["status"] != "succeeded" or entry.get("partial")
                    or task_target_key(entry.get("target")) != task_target_key(target)
                    or not isinstance(entry.get("parameters"), dict)
                    or task_batch_limit(entry["parameters"].get("limit")) != limit):
                continue
            steps = entry.get("steps") or []
            if len(steps) == 7 and all(valid_timing_seconds(step.get("seconds")) for step in steps):
                durations.append([step["seconds"] for step in steps])
            if len(durations) == 5:
                break
        return [statistics.median(samples) for samples in zip(*durations)] if len(durations) >= 3 else []

    def _launch(
        self, name: str, parameters: dict[str, Any], retry_shas: list[str] | None,
        *, queued: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        with self.lock:
            if self._shutting_down:
                raise ValueError("复核服务正在关闭")
            if self.process is not None or self.other_running():
                raise ValueError("已有任务正在运行")
            target = self.resolve_target()
            if queued and task_target_key(queued.get("target")) != task_target_key(target):
                raise ValueError("排队任务的目标目录已改变，无法启动")
            retry_plan_path = (
                self._write_retry_plan_locked(retry_shas) if retry_shas else None
            )
            command = self._command(name, parameters, retry_plan_path)
            cache_cleanup = None
            if name in self.SPECIALIZED_GPU_TASKS:
                cache_cleanup = self._clear_general_model_cache()
            now = utc_now()
            self.job = {
                "id": queued["id"] if queued else uuid.uuid4().hex,
                "name": name,
                "label": self.TASK_LABELS[name],
                "status": "running",
                "startedAt": now,
                "finishedAt": None,
                "exitCode": None,
                "stopRequested": False,
                "log": [],
                "progress": None,
                "timing": None,
                "timingKey": None,
                "stage": None,
                "totalSeconds": None,
                "workerTotalSeconds": None,
                "cacheCleanup": cache_cleanup,
                "target": target,
            }
            if name.startswith("library-transfer"):
                self.job["transferId"] = parameters["transferId"]
            if cache_cleanup is not None:
                if cache_cleanup.get("cleared"):
                    self.job["log"].append(
                        f"已清理通用模型缓存：{self.ollama_model}；正在启动专项任务。"
                    )
                else:
                    self.job["log"].append(
                        "未检测到可清理的通用模型缓存，或 Ollama 暂不可达；继续启动专项任务。"
                    )
            environment = dict(os.environ)
            environment["NO_COLOR"] = "1"
            environment["PYTHONUNBUFFERED"] = "1"
            if target:
                environment.update(
                    IMAGE_LIBRARY_REVIEW_SOURCE_ID=str(target["sourceId"]),
                    IMAGE_LIBRARY_REVIEW_IDENTITY=target["identity"],
                    IMAGE_LIBRARY_REVIEW_CATALOG=str(Path(self.database).expanduser().resolve()),
                    IMAGE_LIBRARY_REVIEW_TARGET=target["directory"],
                )
                if self.sub_scope and name != "scan":
                    environment["IMAGE_LIBRARY_REVIEW_SUB_SCOPE"] = self.sub_scope
            self._seen_item_events = set()
            self._pipeline_step_started = None
            self._pipeline_typical = self._pipeline_estimate(target, parameters) if name == "ingest" else []
            self._job_started_monotonic = time.monotonic()
            self.history.start(self.job, parameters, replayable=not retry_shas and not name.startswith("library-transfer"))
            try:
                self.process = subprocess.Popen(
                    command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    text=True, encoding="utf-8", errors="replace", bufsize=1,
                    start_new_session=True, env=environment,
                )
            except (OSError, ValueError) as error:
                self.process = None
                self.job["status"] = "failed"
                self.job["finishedAt"] = utc_now()
                self.job["totalSeconds"] = round(time.monotonic() - self._job_started_monotonic, 3)
                self.job["error"] = f"{type(error).__name__}: {error}"
                self.history.finalize(self.job)
                raise ValueError(f"无法启动本地任务进程：{type(error).__name__}") from error
            process = self.process
            job_id = str(self.job["id"])
            task_name = str(self.job["name"])
            threading.Thread(
                target=self._run_collector, args=(process, job_id, task_name), daemon=True
            ).start()
            result = json.loads(json.dumps(self.job, ensure_ascii=False))
        return result

    def _run_collector(
        self, process: subprocess.Popen[str], job_id: str, task_name: str,
    ) -> None:
        """Run ``_collect`` but never let a background exception wedge the job.

        If the collector raises (for example a metadata serialization error),
        the job would otherwise stay ``running`` forever.  Capture the error,
        surface it in the job log and finalize the job as failed.
        """
        try:
            self._collect(process, job_id, task_name)
        except Exception as error:  # noqa: BLE001 - collector must not die silently
            message = f"{type(error).__name__}: {error}"
            with self.lock:
                if self.job is not None and self.job.get("id") == job_id:
                    self.job.setdefault("log", []).append(f"采集线程异常：{message}")
                    self.job["collectorError"] = message
            exit_code: Any = process.poll()
            if exit_code is None:
                try:
                    exit_code = process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    exit_code = process.wait()
            with self.lock:
                self._finalize_locked(
                    int(exit_code) if isinstance(exit_code, int) else -1, process, job_id,
                )

    def _live_timing_locked(self) -> dict[str, Any] | None:
        if self.job is None:
            return None
        key = self.job.get("timingKey")
        if not key:
            return None
        estimate = self.timings.estimate(str(key))
        if not estimate:
            return None
        stage = self.job.get("stage")
        result: dict[str, Any] = {
            **estimate,
            "stage": stage,
            "totalSeconds": self.job.get("totalSeconds"),
        }
        progress_value = self.job.get("progress")
        loading = bool(stage) and stage.get("state") == "running"
        if progress_value and progress_value.get("total") is not None:
            remaining = max(0, int(progress_value["total"]) - int(progress_value["current"]))
            result["remaining"] = remaining
            # Parallel pipeline depth makes the stored wall latency overlap, so it
            # cannot be multiplied by the remaining count as serial throughput.
            if not loading and not estimate.get("parallel"):
                result["etaSeconds"] = round(estimate["averageSeconds"] * remaining, 1)
        return result

    def _record_progress_event(self, event):
        job = self.job
        kind = event.get("type")
        if kind == "pipeline":
            step = {"name": event["step"], "index": event["index"], "total": event["total"],
                    "state": event["state"], "exitCode": event.get("exitCode"), "seconds": event.get("seconds")}
            steps = job.setdefault("steps", [])
            if step["state"] == "start":
                steps.append(step)
                job["pipelineStep"] = step
                self._pipeline_step_started = time.monotonic()
                job["progress"] = job["stage"] = job["timing"] = job["timingKey"] = None
            elif steps and steps[-1]["name"] == step["name"]:
                steps[-1].update(step)
                if step["state"] == "failed":
                    job.setdefault("failureStage", step["name"])
                    job.setdefault("error", f"{step['name']}: 退出码 {step['exitCode']}")
            return
        step = job.get("pipelineStep")
        outcome = step if step is not None else job.setdefault("counts", {})
        if kind == "progress":
            for field, key in (("checked", "current"), ("written", "written"), ("failed", "failed"), ("skipped", "skipped")):
                value = event.get(key)
                if type(value) is int and value >= 0:
                    outcome[field] = value
            if isinstance(event.get("writtenByType"), dict):
                outcome["writtenByType"] = {key: value for key, value in event["writtenByType"].items()
                                            if type(value) is int and value >= 0}
            if type(event.get("current")) is int:
                job["progress"] = {"current": event["current"], "total": event.get("total")}
        elif kind == "item":
            status = event.get("status")
            count = timing_item_count(event)
            field = {"succeeded": "written", "failed": "failed", "skipped": "skipped"}.get(status)
            if field is not None:
                for key in ("checked", "written", "failed", "skipped"):
                    outcome.setdefault(key, 0)
                outcome[field] += count
                if event.get("checked", True):
                    outcome["checked"] += count
        if outcome.get("failed"):
            failure_stage = step["name"] if step else (job.get("stage") or {}).get("name") or "process"
            job.setdefault("failureStage", failure_stage)
        if event.get("status") == "failed" and event.get("errorCode"):
            job.setdefault("error", str(event["errorCode"])[:120])
        sha = event.get("sha256")
        if isinstance(sha, str) and SHA256_RE.fullmatch(sha):
            sample = {"sha256": sha, "status": event.get("status"), "errorCode": str(event.get("errorCode", ""))[:120]}
            samples = job.setdefault("samples", [])
            samples[:] = [item for item in samples if item["sha256"] != sha]
            samples.append(sample)
            for status, cap in (("failed", 8), ("succeeded", 4), ("skipped", 4)):
                subset = [item for item in samples if item["status"] == status]
                if len(subset) > cap:
                    samples.remove(subset[0])
        if step is not None:
            job["outcome"] = {key: sum(item.get(key, 0) for item in job["steps"])
                              for key in ("checked", "written", "failed", "skipped")
                              if any(key in item for item in job["steps"])}
        else:
            job["outcome"] = outcome

    def _handle_timing_event(
        self, raw: str, process: subprocess.Popen[str], job_id: str,
    ) -> None:
        try:
            event = json.loads(raw)
        except ValueError:
            return
        if not isinstance(event, dict):
            return
        etype = str(event.get("type", ""))
        with self.lock:
            if self.process is not process or self.job is None or self.job.get("id") != job_id:
                return
            if etype == "item":
                dedupe = (
                    str(event.get("analysisKind", "")), event.get("index"),
                    event.get("total"), str(event.get("task", "")),
                )
                if event.get("index") is not None and dedupe in self._seen_item_events:
                    return
                if event.get("index") is not None:
                    self._seen_item_events.add(dedupe)
                self._record_progress_event(event)
                key = self.timings.record_event(event)
                self.history.record_event(job_id, event)
                if key:
                    self.job["timingKey"] = key
                index, total = event.get("index"), event.get("total")
                if type(index) is int:
                    self.job["progress"] = {"current": index, "total": total}
                self.job["lastItemStatus"] = str(event.get("status", ""))
                self.job["timing"] = self._live_timing_locked()
            elif etype in {"progress", "pipeline", "sample"}:
                self._record_progress_event(event)
            elif etype == "stage":
                stage = str(event.get("stage", ""))
                state = str(event.get("state", ""))
                if state == "start":
                    self.job["stage"] = {"name": stage, "state": "running", "startedAt": utc_now()}
                elif state == "end":
                    self.job["stage"] = {
                        "name": stage, "state": "done", "seconds": event.get("seconds"),
                        "finishedAt": utc_now(),
                    }
                    self.history.record_stage(job_id, stage, state, event.get("seconds"))
                    if stage == "load" and self.job.get("pipelineStep") is not None:
                        self.job["pipelineStep"]["modelLoadSeconds"] = event.get("seconds")
                self.job["timing"] = self._live_timing_locked()
            elif etype == "run":
                self.job["workerTotalSeconds"] = event.get("totalSeconds")

    def _collect(self, process: subprocess.Popen[str], job_id: str, task_name: str) -> None:
        ansi = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
        progress = re.compile(r"\[(\d+)\s*/\s*(\d+)\]")
        for line in process.stdout or ():
            cleaned = ansi.sub("", line.rstrip("\r\n"))
            structured = cleaned.startswith(timing_events.EVENT_PREFIX)
            if structured:
                self._handle_timing_event(
                    cleaned[len(timing_events.EVENT_PREFIX):].strip(), process, job_id
                )
            match = progress.search(cleaned)
            with self.lock:
                if self.process is process and self.job is not None and self.job.get("id") == job_id:
                    detailed = self.job.setdefault("detailedLog", self.job["log"].copy())
                    detailed.append(cleaned)
                    del detailed[:-1200]
                    if structured:
                        continue
                    self.job["log"].append(cleaned)
                    del self.job["log"][:-1200]
                    if match:
                        current = int(match.group(1))
                        total = int(match.group(2))
                        if total > 0 and 0 < current <= total:
                            self.job["progress"] = {"current": current, "total": total}
                            self.job["timing"] = self._live_timing_locked()
        exit_code = process.wait()
        close_stream = getattr(process.stdout, "close", None)
        if callable(close_stream):
            try:
                close_stream()
            except (OSError, ValueError):
                pass
        with self.lock:
            self._finalize_locked(exit_code, process, job_id)

    def _finalize_locked(
        self, exit_code: int, process: subprocess.Popen[str] | None = None,
        job_id: str | None = None,
    ) -> None:
        if (
            self.job is None or self.job.get("status") != "running"
            or (process is not None and self.process is not process)
            or (job_id is not None and self.job.get("id") != job_id)
        ):
            return
        self.job["exitCode"] = exit_code
        self.job["finishedAt"] = utc_now()
        self.job["status"] = (
            "stopped" if self.job["stopRequested"] else
            "succeeded" if exit_code == 0 and not self.job.get("collectorError") else "failed"
        )
        if self._job_started_monotonic is not None:
            self.job["totalSeconds"] = round(time.monotonic() - self._job_started_monotonic, 3)
        outcome = self.job.get("outcome") or {}
        self.job["partial"] = bool((outcome.get("failed") and self.job["status"] == "succeeded")
                                   or (outcome.get("written") and self.job["status"] == "failed"))
        if self.job.get("pipelineStep", {}).get("state") == "start":
            self.job["pipelineStep"]["state"] = self.job["status"]
            if self.job["status"] == "failed":
                self.job.setdefault("failureStage", self.job["pipelineStep"]["name"])
        if exit_code and not self.job["stopRequested"]:
            self.job.setdefault("error", f"任务进程退出码 {exit_code}")
        self.timings.record_run_key(str(self.job.get("timingKey") or ""))
        self.history.finalize(self.job)
        if self.history.last_error:
            self.job.setdefault("log", []).append(
                f"任务历史写入失败（不影响任务终态）：{self.history.last_error}"
            )
        self.process = None
        next_task = self.queue.next_name()
        if (next_task and self.job["name"] in {"classify", "classify-random", "classify-one", "heic", "retry"}
                and next_task not in self.SPECIALIZED_GPU_TASKS):
            self._clear_general_model_cache()
        self.on_available()

    def _escalate_cancel(self, process: subprocess.Popen[str], job_id: str) -> None:
        time.sleep(5)
        with self.lock:
            if (
                self.process is not process or self.job is None or self.job.get("id") != job_id
                or self.job.get("status") != "running"
            ):
                return
            try:
                os.killpg(process.pid, signal.SIGTERM)
            except ProcessLookupError:
                return
        time.sleep(5)
        with self.lock:
            if (
                self.process is process and self.job is not None and self.job.get("id") == job_id
                and self.job.get("status") == "running"
            ):
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass

    def snapshot(self, *, include_timing: bool = False) -> dict[str, Any]:
        with self.lock:
            if self.job is None:
                return {"status": "idle", "log": []}
            result = json.loads(json.dumps(self.job, ensure_ascii=False))
            step = result.get("pipelineStep")
            if result["status"] == "running" and step and self._pipeline_typical and self._pipeline_step_started is not None:
                index = step["index"] - 1
                elapsed = time.monotonic() - self._pipeline_step_started
                remaining = sum(self._pipeline_typical[index + 1:])
                if step["state"] == "start":
                    remaining += max(0, self._pipeline_typical[index] - elapsed)
                if remaining:
                    result["overallEtaSeconds"] = round(remaining, 1)
            detailed = result.pop("detailedLog", None)
            if include_timing and detailed is not None:
                result["log"] = detailed
            return result

    def cancel(self) -> dict[str, Any]:
        with self.lock:
            process = self.process
            if process is None or self.job is None or self.job.get("stopRequested"):
                return self.snapshot()
            try:
                os.killpg(process.pid, signal.SIGINT)
            except ProcessLookupError:
                return self.snapshot()
            self.job["stopRequested"] = True
            job_id = str(self.job["id"])
            threading.Thread(target=self._escalate_cancel, args=(process, job_id), daemon=True).start()
        return self.snapshot()

    def shutdown(self) -> None:
        with self.lock:
            self._shutting_down = True
            self.queue.clear()
            self.cancel()


class PreflightChecker:
    """Lightweight, read-only readiness check for one selected task.

    It checks local files, tools and installed Ollama models, and can sample
    free GPU memory with ``nvidia-smi``. It never loads model weights. Results are
    cached briefly so clicking a task does not run an expensive doctor.
    """

    def __init__(
        self, task_manager: "TaskManager", *, home: Path | None = None,
        which: Any = None, run: Any = None,
    ) -> None:
        self.tasks = task_manager
        self.home = home or Path.home()
        self.which = which or shutil.which
        self.run = run or subprocess.run
        self.lock = threading.Lock()
        self.cache: dict[tuple[str, str], tuple[float, list[dict[str, Any]]]] = {}
        self.gpu_cache: tuple[float, dict[str, Any]] | None = None

    def _base(self) -> Path:
        return self.home / ".local" / "share" / "image-library"

    @staticmethod
    def _check(
        key: str, label: str, problems: list[str], *, state: str | None = None,
        detail: str = "", fix: str = "", blocking: bool = True,
    ) -> dict[str, Any]:
        if state is None:
            state = "ok" if not problems else "missing"
        return {
            "key": key, "label": label, "state": state,
            "detail": detail or ("、".join(problems) if problems else "已具备"),
            "fix": fix if state != "ok" else "", "blocking": blocking and state == "missing",
        }

    def _model_check(
        self, key: str, label: str, python: Path, files: list[Path], fix: str,
        *, modules: tuple[str, ...] = (), index_file: Path | None = None,
        model_dir: Path | None = None,
    ) -> dict[str, Any]:
        problems: list[str] = []
        unknown_detail = ""
        if not python.is_file():
            problems.append("运行环境缺少可执行解释器")
        missing = [path.name for path in files if not path.is_file()]
        if missing:
            problems.append("缺少文件 " + "、".join(sorted(set(missing))))
        if modules and python.is_file():
            state, detail = self._venv_dependency(python, modules)
            if state == "missing":
                problems.append(detail)
            elif state == "unknown":
                unknown_detail = detail
        if index_file is not None and model_dir is not None and index_file.is_file():
            shards = self._safetensors_shards(index_file)
            if shards is None:
                unknown_detail = unknown_detail or "权重索引无法解析，分片完整性未知"
            else:
                missing_shards = sorted(name for name in shards if not (model_dir / name).is_file())
                if missing_shards:
                    problems.append(
                        "缺少权重分片 " + "、".join(missing_shards[:4])
                        + ("…" if len(missing_shards) > 4 else "")
                    )
        if problems:
            return self._check(key, label, problems, fix=fix)
        if unknown_detail:
            return self._check(
                key, label, [], state="unknown", detail=unknown_detail, fix=fix, blocking=False,
            )
        return self._check(key, label, [], fix=fix)

    @staticmethod
    def _safetensors_shards(index_path: Path) -> list[str] | None:
        """Return the weight shard filenames listed by a safetensors index.

        ``None`` means the index exists but cannot be trusted/parsed, so shard
        completeness must be reported as unknown rather than complete.
        """
        try:
            payload = json.loads(index_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        weight_map = payload.get("weight_map") if isinstance(payload, dict) else None
        if not isinstance(weight_map, dict) or not weight_map:
            return None
        return sorted({str(name) for name in weight_map.values() if str(name)})

    @staticmethod
    def _venv_dependency(python: Path, modules: tuple[str, ...]) -> tuple[str, str]:
        """Cheaply check a venv's site-packages for required top-level modules.

        This never imports the module or the model: it only stats directories.
        A missing site-packages is reported as *unknown*, never as runnable.
        """
        venv_root = python.parent.parent
        site_packages = sorted(venv_root.glob("lib/python*/site-packages"))
        if not site_packages:
            return "unknown", "未找到 site-packages，依赖未核实"
        site = site_packages[-1]
        search_dirs = [site]
        pyvenv_cfg = venv_root / "pyvenv.cfg"
        try:
            if pyvenv_cfg.is_file() and "include-system-site-packages = true" in pyvenv_cfg.read_text(
                encoding="utf-8", errors="ignore"
            ).lower():
                import site as _site_mod
                for extra in [_site_mod.getusersitepackages(), *_site_mod.getsitepackages()]:
                    cand = Path(extra)
                    if cand.is_dir() and cand not in search_dirs:
                        search_dirs.append(cand)
        except OSError:
            pass
        for pth in sorted(site.glob("*.pth")):
            try:
                for raw_line in pth.read_text(encoding="utf-8", errors="ignore").splitlines():
                    line = raw_line.strip()
                    if not line or line.startswith("#") or line.startswith("import "):
                        continue
                    candidate = Path(line) if os.path.isabs(line) else (site / line)
                    if candidate.is_dir() and candidate not in search_dirs:
                        search_dirs.append(candidate)
            except OSError:
                continue
        missing: list[str] = []
        for module in modules:
            names = {module, module.replace("_", "-"), module.replace("-", "_")}
            found = any(
                next(directory.glob(name), None) is not None
                or next(directory.glob(name + ".py"), None) is not None
                or next(directory.glob(name + "*dist-info"), None) is not None
                for directory in search_dirs
                for name in names
            )
            if not found:
                missing.append(module)
        if missing:
            return "missing", "运行环境缺少依赖 " + "、".join(missing)
        return "ok", "已具备"

    def _capability(self, key: str, model_key: str = "") -> dict[str, Any]:
        base = self._base()
        if key == "vlm_arbiter":
            label = "Qwen3.6 争议图终审"
            try:
                with urlopen(f"{self.tasks.ollama_uri}/api/tags", timeout=3) as response:
                    models = json.load(response)["models"]
                installed = any(
                    vlm_safety_arbiter.DEFAULT_MODEL in (model.get("name"), model.get("model"))
                    for model in models
                )
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                return self._check(key, label, ["无法连接本地模型服务"], fix="请检查 Ollama 是否已启动")
            if not installed:
                return self._check(key, label, ["本地模型服务缺少终审模型"])
            return self._check(key, label, [], detail="本地模型已就绪")
        if key == "general":
            return {
                "key": "general", "label": "通用分类运行环境（Ollama）", "state": "unknown",
                "detail": "预检不联网，实际启动时校验本地模型服务与固定模型", "fix": "", "blocking": False,
            }
        if key == "heif":
            found = self.which("heif-convert") or self.which("ffmpeg")
            return self._check(
                "heif", "HEIC/HEIF 解码工具",
                [] if found else ["未找到 heif-convert 或 ffmpeg"],
                fix="可选：安装 ffmpeg 或 libheif 以处理 HEIC/HEIF 原图", blocking=False,
            )
        if key == "joycaption":
            spec = joycaption_model_spec()
            model_dir = Path(spec["modelDir"])
            return self._model_check(
                "joycaption", "JoyCaption 模型与运行环境", Path(spec["python"]),
                [model_dir / "config.json", model_dir / "model.safetensors.index.json",
                 model_dir / "tokenizer.json"],
                "运行 make joycaption-install 安装固定版本",
                modules=("torch", "transformers"),
                index_file=model_dir / "model.safetensors.index.json", model_dir=model_dir,
            )
        if key == "ram":
            spec = ram_model_spec()
            model_dir = Path(spec["modelDir"])
            return self._model_check(
                "ram", "RAM++ 模型与运行环境", Path(spec["python"]),
                [model_dir / "ram_plus_swin_large_14m.pth"],
                "运行 make ram-install 安装固定版本",
                modules=("torch",),
            )
        if key == "wd":
            specs = {item["key"]: item for item in specialized_model_specs()}
            spec = specs.get(model_key) or (next(iter(specs.values())) if specs else None)
            if spec is None:
                return self._check(
                    "wd", "WD 模型与运行环境", [], state="unknown",
                    detail="未找到 WD 模型定义", fix="检查模型配置", blocking=False,
                )
            model_dir = Path(spec["modelDir"])
            return self._model_check(
                "wd", "WD 模型与运行环境", Path(spec["python"]),
                [model_dir / "model.onnx", model_dir / "selected_tags.csv"],
                "运行 wd 模型安装脚本安装固定版本",
                modules=("onnxruntime",),
            )
        if key == "text_ocr":
            det = base / "models/pp-ocrv6-medium/det" / TEXT_SCAN_DETECTION_REVISION
            rec = base / "models/pp-ocrv6-medium/rec" / TEXT_SCAN_RECOGNITION_REVISION
            return self._model_check(
                "text_ocr", "OCR 模型与运行环境", base / "venvs/text-scan/bin/python",
                [det / "inference.onnx", det / "inference.json",
                 rec / "inference.onnx", rec / "inference.json"],
                "运行 text-scan-install 安装固定版本 PP-OCRv6",
                modules=("onnxruntime",),
            )
        if key == "text_semantics":
            safety = base / "models/qwen3guard-gen-4b" / TEXT_SEMANTIC_SAFETY_REVISION
            privacy = base / "models/qwen3-4b-instruct-2507" / TEXT_SEMANTIC_PRIVACY_REVISION
            return self._model_check(
                "text_semantics", "文本语义模型与运行环境", base / "venvs/photo-safety/bin/python",
                [safety / "config.json", privacy / "config.json"],
                "运行 semantic-models-download 下载固定版本",
                modules=("torch", "transformers"),
            )
        if key == "nudenet":
            nudenet = base / "models/nudenet-320n" / NUDENET_MODEL_VERSION / "320n.onnx"
            return self._model_check(
                "nudenet", "NudeNet 模型与运行环境", base / "venvs/wd-tagger/bin/python",
                [nudenet], "运行 photo-safety-install 安装固定版本",
                modules=("onnxruntime",),
            )
        if key == "marqo":
            marqo = base / "models/marqo-nsfw-image-detection-384" / MARQO_MODEL_REVISION
            return self._model_check(
                "marqo", "Marqo 模型与运行环境", base / "venvs/photo-safety/bin/python",
                [marqo / "config.json", marqo / "model.safetensors"],
                "运行 photo-safety-install 安装固定版本",
                modules=("torch", "transformers"),
            )
        if key == "freepik":
            return self._model_check(
                "freepik", "Freepik 安全复核运行环境",
                base / "venvs/photo-safety/bin/python", [],
                "检查照片安全运行环境；模型会在首次运行时下载",
                modules=("torch", "timm", "transformers", "PIL"),
            )
        if key == "blue_eye":
            return self._model_check(
                "blue_eye", "Blue-Eye 高清安全复核运行环境",
                base / "venvs/blue-eye/bin/python", [],
                "检查 Blue-Eye 运行环境与模型访问权限",
                modules=("torch", "transformers", "safetensors", "huggingface_hub"),
            )
        return self._check(key, key, [], state="unknown", detail="未登记的检查项", blocking=False)

    def _probe_gpu(self, refresh: bool = False) -> dict[str, Any]:
        now = time.monotonic()
        with self.lock:
            if not refresh and self.gpu_cache and now - self.gpu_cache[0] < PREFLIGHT_CACHE_SECONDS:
                return dict(self.gpu_cache[1])
        if not self.which("nvidia-smi"):
            result = {"state": "unknown", "freeMiB": None, "totalMiB": None,
                      "detail": "未找到 nvidia-smi，显存未知"}
        else:
            try:
                completed = self.run(
                    ["nvidia-smi", "--query-gpu=name,memory.total,memory.free", "--format=csv,noheader,nounits"],
                    capture_output=True, text=True, timeout=PREFLIGHT_GPU_TIMEOUT,
                )
                if completed.returncode == 0 and str(completed.stdout).strip():
                    first = str(completed.stdout).strip().splitlines()[0]
                    fields = first.rsplit(",", 2)
                    total, free = (int(value.strip()) for value in fields[-2:])
                    name = fields[0].strip() if len(fields) == 3 else None
                    result = {"state": "available", "name": name, "freeMiB": free, "totalMiB": total,
                              "detail": f"空闲显存 {free} MiB / 共 {total} MiB"}
                else:
                    result = {"state": "unavailable", "freeMiB": None, "totalMiB": None,
                              "detail": "未检测到可用 GPU，将使用 CPU 或失败"}
            except subprocess.TimeoutExpired:
                result = {"state": "unknown", "freeMiB": None, "totalMiB": None,
                          "detail": "GPU 查询超时，显存未知"}
            except (OSError, ValueError):
                result = {"state": "unknown", "freeMiB": None, "totalMiB": None,
                          "detail": "GPU 信息解析失败，显存未知"}
        with self.lock:
            self.gpu_cache = (now, result)
        return dict(result)

    def _capabilities(self, task: str, model_key: str, refresh: bool = False) -> list[dict[str, Any]]:
        cache_key = (task, model_key)
        now = time.monotonic()
        with self.lock:
            cached = self.cache.get(cache_key)
            if not refresh and cached and now - cached[0] < PREFLIGHT_CACHE_SECONDS:
                return [dict(item) for item in cached[1]]
        if isinstance(spec := TOOLS.get(task), ToolSpec):
            return [self._check(spec.id, spec.label, spec.preflight())]
        keys = TASK_CAPABILITIES.get(task)
        checks = [self._capability(key, model_key) for key in keys] if keys is not None else []
        with self.lock:
            self.cache[cache_key] = (now, checks)
        return [dict(item) for item in checks]

    @staticmethod
    def _inputs(task, parameters):
        if task == "scan":
            return ["原图及视频目录"]
        if task == "ingest":
            return ["原图和视频", "提取色彩、查重和准备搜索时优先使用已有缩略图"]
        if task == "clipstral-index":
            return ["图片依次使用 1280px 缓存、原图、浏览缩略图", "视频原文件与抽取帧缓存"]
        if task in {"ocr-semantic-index", "text-semantics", "text-semantics-random"}:
            return ["图片里已识别的文字"]
        if task == "hq-cache-build":
            return ["原图"]
        if task == apple_metadata_importer.REUSE:
            return ["这个文件夹里的文件", "其他图库中相同文件的分析结果"]
        if task == apple_metadata_importer.IMPORT:
            return ["相册导出清单", "图库中的文件标识"]
        if task.startswith("text-scan"):
            return (["原图"] if parameters.get("inputQuality") == "original"
                    else ["读取原图尺寸和方向", "JPEG 优先使用 1280px 缓存，缺少缓存时解码原图"])
        if task == "zero-shot-triage":
            return ["SigLIP 2 图像向量"]
        if task == "semantic-index":
            return ["浏览缩略图优先", "缺少缩略图时读取原图"]
        if task == "face-scan":
            return ["1280px 缓存", "浏览缩略图", "原图（缓存缺失时）"]
        if task == "preview":
            return ["原图"]
        if isinstance(TOOLS.get(task), ToolSpec):
            if parameters.get("sourceTier") == "original":
                return ["原图"]
            if parameters.get("sourceTier") == "hq_cache":
                return ["原图优先，其次使用 1280px 缓存"]
            if parameters.get("sourceTier") == "thumbnail":
                return ["依次使用原图、1280px 缓存、浏览缩略图"]
            return (["依次使用浏览缩略图、1280px 缓存、原图"] if task == "color-spectrum"
                    else ["依次使用 1280px 缓存、浏览缩略图、原图"])
        return []

    @staticmethod
    def _outputs(task):
        return {
            "scan": ["图库中的照片和视频列表"],
            "ingest": ["照片和视频列表、缩略图、拍摄信息，以及查重、搜索和初分结果"],
            "hq-cache-build": ["1280px 缓存"],
            "ocr-semantic-index": ["可按意思或跨语言搜索的图片文字"],
            "clipstral-index": ["图片和视频的内容搜索数据"],
            "semantic-index": ["图片的内容搜索数据"],
            "zero-shot-triage": ["预分类记录"],
            "text-scan": ["OCR 识别结果"],
            apple_metadata_importer.REUSE: ["各类型分析缺项"],
            apple_metadata_importer.IMPORT: ["相册元数据缺项"],
        }.get(task, [])

    def job_running(self) -> dict[str, Any]:
        manager = self.tasks
        with manager.lock:
            process = manager.process
            running = process is not None or getattr(manager, "other_running", lambda: False)()
            label = ""
            if manager.job is not None:
                label = str(manager.job.get("label", ""))
        return {"running": running, "label": label}

    def check(
        self, task: str, parameters: dict[str, Any] | None = None, *, include_plan: bool = False, refresh: bool = False,
    ) -> dict[str, Any]:
        parameters = parameters or {}
        model_key = str(parameters.get("modelKey", "") or "")
        supported = (task in TASK_CAPABILITIES or task in TOOLS) and (
            not getattr(self.tasks, "sub_scope", "") or task in SUB_SCOPE_TASKS
        )
        checks = self._capabilities(task, model_key, refresh=refresh) if supported else []
        limit = task_batch_limit(parameters.get("limit"))
        if not limit and (spec := TOOLS.get(task)) and not spec.allow_full:
            checks.append(self._check("limit", "数量", ["此工具需要指定正整数"]))
        target = None
        if supported:
            try:
                target = self.tasks.resolve_target() if hasattr(self.tasks, "resolve_target") else None
            except (OSError, ValueError) as error:
                checks.append(self._check("directory", "工作目录", [str(error)]))
        plan = {}
        if include_plan and supported:
            pending = None
            details = {}
            try:
                if task in {"clipstral-index", "ocr-semantic-index", apple_metadata_importer.REUSE}:
                    pending = self.tasks.task_pending_count(task, parameters, details=details)
                else:
                    pending = self.tasks.task_pending_count(task, parameters)
            except (sqlite3.Error, OSError, ImportError):
                pass
            planned = min(pending, limit) if pending is not None and limit else pending
            timing = self.tasks.task_timing(task)
            rate = timing.get("itemsPerSecond") if timing else None
            average = timing.get("averageSeconds") if timing else None
            per_item = 1 / rate if rate else average
            plan = {
                "pendingCount": pending, "plannedCount": planned, "timing": timing, **details,
                "countUnit": "文件" if task in {"scan", "preview"} else "SHA-256 内容",
                "scanCount": None,
                "workDirectory": target["directory"] if target else None,
                "inputs": self._inputs(task, parameters), "outputs": self._outputs(task),
                "estimatedSeconds": (0 if planned == 0 else
                                     round(planned * per_item, 1) if planned is not None and per_item else None),
            }
        gpu = self._probe_gpu(refresh=refresh)
        job = self.job_running()
        blocking = any(item.get("blocking") for item in checks)
        unknown = any(item.get("state") == "unknown" for item in checks)
        if not supported:
            status = "unknown"
        elif blocking:
            status = "needs_attention"
        elif unknown:
            status = "unknown"
        else:
            status = "runnable"
        return {
            "task": task,
            "supported": supported,
            "status": status,
            "blocking": blocking,
            "canStart": supported and not blocking and not job["running"],
            "checks": checks,
            "gpu": gpu,
            "job": job,
            "checkedAt": utc_now(),
            **plan,
        }


def _split_search_tokens(search: str) -> list[str]:
    return search.split(maxsplit=6)[:6]


def text_bigram_jaccard(a: str, b: str) -> float:
    left, right = ("".join(text.lower().split()) for text in (a, b))
    left_bigrams = set(zip(left, left[1:]))
    right_bigrams = set(zip(right, right[1:]))
    union = left_bigrams | right_bigrams
    return len(left_bigrams & right_bigrams) / len(union) if union else float(left == right)


def _verified_duplicate_groups(
    hashes: dict[str, int], evidence: dict[str, sqlite3.Row], max_distance: int,
) -> list[list[str]]:
    @lru_cache(maxsize=2048)
    def vector(sha: str) -> list[float]:
        row = evidence[sha]
        try:
            return semantic_index.normalize_vector(
                semantic_index.unpack_vector_f16(row["vector_f16"], row["dim"])
            )
        except ValueError:
            return []

    def verified(left: str, right: str) -> bool:
        if (hashes[left] ^ hashes[right]).bit_count() > max_distance:
            return False
        a, b = evidence[left], evidence[right]
        if all((row[key] or 0) > 0 for row in (a, b) for key in ("width", "height")):
            ratio = (a["width"] * b["height"]) / (b["width"] * a["height"])
            if max(ratio, 1 / ratio) > 1.35:
                return False
        has_ocr = (a["text_len"] or 0) >= 12 and (b["text_len"] or 0) >= 12
        if has_ocr and text_bigram_jaccard(a["full_text"], b["full_text"]) < 0.72:
            return False
        if a["vector_f16"] is not None and b["vector_f16"] is not None:
            text_types = {"document", "screenshot"}
            text_image = any(row[key] in text_types for row in (a, b) for key in ("category", "content_type"))
            threshold = 0.96 if text_image and not has_ocr else 0.88
            x, y = vector(left), vector(right)
            return bool(x) and len(x) == len(y) and sum(u * v for u, v in zip(x, y)) >= threshold
        return True

    # Nearby hashes share a band. Index group anchors and enforce the
    # distance and evidence checks against every member before appending.
    band_count = max(perceptual_hash.BAND_COUNT, max_distance + 1)
    bands = [
        (band * perceptual_hash.HASH_BITS // band_count,
         (1 << ((band + 1) * perceptual_hash.HASH_BITS // band_count
                - band * perceptual_hash.HASH_BITS // band_count)) - 1)
        for band in range(band_count)
    ]
    anchors: dict[tuple[int, int], list[str]] = {}
    groups: dict[str, list[str]] = {}
    for sha in sorted(hashes):
        value = hashes[sha]
        keys = [(start, (value >> start) & mask) for start, mask in bands]
        candidates = {anchor for key in keys for anchor in anchors.get(key, ())}
        for anchor in sorted(candidates):
            if all(verified(member, sha) for member in groups[anchor]):
                groups[anchor].append(sha)
                break
        else:
            groups[sha] = [sha]
            for key in keys:
                anchors.setdefault(key, []).append(sha)
    return sorted(
        (members for members in groups.values() if len(members) > 1),
        key=lambda members: (-len(members), members[0]),
    )


class ReviewStore:
    sub_scope = ""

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
    _GALLERY_CARD_ROWS = f"""
        SELECT a.*, c.sha256 AS card_sha256, c.content_status, r.status AS human_status,
          r.standard_json AS human_standard_json, r.updated_at AS human_updated_at,
          ma.decision AS manual_artwork_decision,
          ma.basis AS manual_artwork_basis,
          ma.definition_version AS manual_artwork_definition_version,
          ma.source_model AS manual_artwork_source_model,
          ma.source_model_version AS manual_artwork_source_model_version,
          ma.updated_at AS manual_artwork_updated_at,
          mp.tag AS manual_privacy_tag,
          CASE WHEN {_valid_taken_at("am_sort")} THEN am_sort.taken_at END AS gallery_taken_at,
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
    """ + _GALLERY_JOINS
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

    def __init__(self, database: str, source_identity: str, taxonomy_path: str, *, ocr_index_path=None) -> None:
        initialized, self.database_path = catalog.connect_database(database, ocr_index_path=ocr_index_path)
        catalog.register_model_profile(
            initialized, RAM_PROFILE_KEY, "general_dense_tagger", RAM_MODEL_ID,
            RAM_MODEL_REVISION, RAM_PREPROCESSING_VERSION,
            RAM_RESULT_SCHEMA_VERSION, RAM_PROFILE,
        )
        catalog.register_model_profile(
            initialized, joycaption.PROFILE_KEY, joycaption.ANALYSIS_KIND,
            joycaption.MODEL_ID, joycaption.MODEL_REVISION,
            joycaption.PREPROCESSING_VERSION, joycaption.RESULT_SCHEMA_VERSION,
            joycaption.PROFILE,
        )
        with initialized:
            initialized.execute("BEGIN IMMEDIATE")
            if not any(column[1] == "sub_scope" for column in initialized.execute("PRAGMA table_info(smart_collections)")):
                initialized.execute("ALTER TABLE smart_collections RENAME TO smart_collections_old")
                initialized.execute("""
                    CREATE TABLE smart_collections (
                        id INTEGER PRIMARY KEY AUTOINCREMENT, source_id INTEGER NOT NULL,
                        sub_scope TEXT NOT NULL DEFAULT '', name TEXT NOT NULL, query_text TEXT NOT NULL,
                        min_score REAL NOT NULL DEFAULT 0.08, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                        UNIQUE(source_id, sub_scope, name)
                    )""")
                initialized.execute("""
                    INSERT INTO smart_collections(id,source_id,name,query_text,min_score,created_at,updated_at)
                    SELECT id,source_id,name,query_text,min_score,created_at,updated_at FROM smart_collections_old
                """)
                initialized.execute("DROP TABLE smart_collections_old")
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
            default="all" if task == vlm_safety_arbiter.TASK else "uncategorized",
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
            if task == vlm_safety_arbiter.TASK:
                profiles[vlm_safety_arbiter.ANALYSIS_KIND] = {
                    "profileKey": vlm_safety_arbiter.ANALYSIS_KIND,
                    "modelId": vlm_safety_arbiter.DEFAULT_MODEL,
                    "modelRevision": vlm_safety_arbiter.MODEL_REVISION,
                    "preprocessingVersion": vlm_safety_arbiter.PREPROCESSING_VERSION,
                    "resultSchemaVersion": vlm_safety_arbiter.RESULT_SCHEMA_VERSION,
                }
                eligible_shas = {
                    row["sha256"] for row in vlm_safety_arbiter.select_candidates(
                        connection, source_id, dispute_mode=parameters.get("disputeMode", "disputed"),
                        classification=classification, scope=parameters.get("scope", "active"),
                    )
                }
            by_kind: list[dict[str, Any]] = []
            category_totals: dict[str, int] = {}
            retryable = 0
            not_recommended = 0
            retryable_shas: list[str] = []
            risky_shas: list[str] = []
            truncated = False
            for kind in kinds:
                if kind == "general_vision_classifier":
                    rows = connection.execute(
                        f"""SELECT a.sha256 AS sha256, a.classification_error AS error
                              FROM assets a
                             WHERE a.source_id = ? AND a.state = 'active'
                               AND a.classifier_supported = 1
                               AND a.classification_status = 'error'{where_extra}
                             GROUP BY a.sha256""",
                        [source_id, *base_params],
                    ).fetchall()
                    profile_key = kind
                    model_id = model_revision = ""
                    preprocessing_version = result_schema_version = None
                    available = True
                else:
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
                    if kind == vlm_safety_arbiter.ANALYSIS_KIND and sha not in eligible_shas:
                        continue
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

    @staticmethod
    def standard_from_row(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "contentType": str(row["content_type"] or "unknown"),
            "captureType": str(row["capture_type"] or "unknown"),
            "visualMedium": str(row["visual_medium"] or "unknown"),
            "artworkPresence": str(row["artwork_presence"] or "unknown"),
            "purposeTags": json_array(row["purpose_tags_json"]),
            "subjectTags": json_array(row["subject_tags_json"]),
            "sceneTags": json_array(row["scene_tags_json"]),
            "documentTags": json_array(row["document_tags_json"]),
            "uiTags": json_array(row["ui_tags_json"]),
            "privacySignals": json_array(row["privacy_signals_json"]),
            "qualityTags": json_array(row["quality_tags_json"]),
            "artworkTags": json_array(row["artwork_tags_json"]),
            "sensitivity": str(row["sensitivity"] or "unknown"),
            "realPerson": str(row["real_person"] or "uncertain"),
            "customTags": [],
            "summary": str(row["summary"] or ""),
        }

    @staticmethod
    def human_standard(value: str | None, model_standard: dict[str, Any] | None) -> dict[str, Any] | None:
        """Load older human decisions without discarding newly added dimensions."""
        if not value:
            return None
        standard = json.loads(value)
        if model_standard:
            standard.setdefault("artworkPresence", model_standard.get("artworkPresence", "unknown"))
        else:
            standard.setdefault("artworkPresence", "unknown")
        return standard

    @staticmethod
    def artwork_decision_from_row(row: sqlite3.Row) -> dict[str, Any]:
        """Keep the human pure-artwork route separate from every model result."""
        model_artwork = None
        if row["content_status"] == "classified":
            model_artwork = str(row["content_type"] or "unknown") == "artwork"
        manual_decision = row["manual_artwork_decision"]
        if manual_decision:
            effective = str(manual_decision) == "artwork"
            source = str(row["manual_artwork_basis"])
            manual = {
                "decision": str(manual_decision),
                "basis": source,
                "definitionVersion": int(row["manual_artwork_definition_version"]),
                "sourceModel": str(row["manual_artwork_source_model"] or ""),
                "sourceModelVersion": str(row["manual_artwork_source_model_version"] or ""),
                "updatedAt": str(row["manual_artwork_updated_at"]),
            }
        else:
            effective = model_artwork
            source = "general_model" if model_artwork is not None else "unclassified"
            manual = None
        return {
            "manualArtwork": manual,
            "modelArtwork": model_artwork,
            "effectiveArtwork": effective,
            "artworkDecisionSource": source,
        }

    @staticmethod
    def _specialized_value(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "status": str(row["status"]),
            "analysisKind": str(row["analysis_kind"]),
            "modelId": str(row["model_id"]),
            "modelRevision": str(row["model_revision"]),
            "preprocessingVersion": int(row["preprocessing_version"]),
            "resultSchemaVersion": int(row["result_schema_version"]),
            "provider": str(row["provider"]),
            "rating": str(row["rating"] or "unknown"),
            "ratingScores": json.loads(row["rating_scores_json"] or "[]"),
            "generalTags": json.loads(row["general_tags_json"] or "[]"),
            "characterTags": json.loads(row["character_tags_json"] or "[]"),
            "thresholds": json.loads(row["thresholds_json"] or "{}"),
            "labelDataSha256": str(row["label_data_sha256"] or ""),
            "result": json.loads(row["result_json"] or "null"),
            "artifacts": json.loads(row["artifact_versions_json"] or "{}"),
            "analyzedAt": str(row["analyzed_at"]),
            "error": str(row["error"] or ""),
        }

    @staticmethod
    def active_model_profiles(connection: sqlite3.Connection) -> dict[str, dict[str, Any]]:
        rows = connection.execute(
            """SELECT * FROM model_profiles WHERE enabled = 1
               ORDER BY analysis_kind, registered_at DESC"""
        ).fetchall()
        profiles: dict[str, dict[str, Any]] = {}
        for row in rows:
            kind = str(row["analysis_kind"])
            if kind in profiles:
                continue
            profiles[kind] = {
                "profileKey": str(row["profile_key"]),
                "analysisKind": kind,
                "modelId": str(row["model_id"]),
                "modelRevision": str(row["model_revision"]),
                "preprocessingVersion": int(row["preprocessing_version"]),
                "resultSchemaVersion": int(row["result_schema_version"]),
                "profile": json.loads(row["profile_json"] or "{}"),
            }
        return profiles

    @staticmethod
    def analysis_states(
        analyses: list[dict[str, Any]], profiles: dict[str, dict[str, Any]],
    ) -> dict[str, str]:
        states: dict[str, str] = {}
        for kind, profile in profiles.items():
            same_kind = [value for value in analyses if value["analysisKind"] == kind]
            exact = next((value for value in same_kind if
                value["modelId"] == profile["modelId"]
                and value["modelRevision"] == profile["modelRevision"]
                and value["preprocessingVersion"] == profile["preprocessingVersion"]
                and value["resultSchemaVersion"] == profile["resultSchemaVersion"]
            ), None)
            if exact and exact["status"] == "succeeded":
                states[kind] = "current"
            elif exact and exact["status"] == "error":
                states[kind] = "failed"
            elif same_kind:
                states[kind] = "needs_rerun"
            else:
                states[kind] = "not_run"
        return states

    def specialized_results(
        self, connection: sqlite3.Connection, source_id: int, sha256_values: list[str],
    ) -> dict[str, list[dict[str, Any]]]:
        if not sha256_values:
            return {}
        placeholders = ",".join("?" for _ in sha256_values)
        rows = connection.execute(
            f"""
            SELECT * FROM (
              SELECT sa.*, ROW_NUMBER() OVER (
                PARTITION BY sa.sha256, sa.analysis_kind,
                    CASE WHEN sa.analysis_kind != 'vlm_safety_arbiter' THEN sa.model_id END
                ORDER BY (sa.analysis_kind = 'vlm_safety_arbiter' AND sa.status = 'succeeded') DESC,
                    sa.analyzed_at DESC, sa.id DESC
              ) AS result_order
              FROM specialized_analysis sa
              WHERE sa.source_id = ? AND sa.sha256 IN ({placeholders})
            ) WHERE result_order = 1
            """,
            [source_id, *sha256_values],
        ).fetchall()
        results: dict[str, list[dict[str, Any]]] = {}
        for row in rows:
            results.setdefault(str(row["sha256"]), []).append(self._specialized_value(row))
        return results

    @staticmethod
    def wd_result(analyses: list[dict[str, Any]]) -> dict[str, Any] | None:
        return next((item for item in analyses if item["analysisKind"] == "wd_tagger"), None)

    @staticmethod
    def review_reasons(row: sqlite3.Row) -> list[str]:
        reasons: list[str] = []
        if row["content_type"] in ("mixed", "unknown"):
            reasons.append("一级分类不确定")
        if row["capture_type"] in ("mixed", "unknown"):
            reasons.append("获取方式不确定")
        if row["visual_medium"] in ("mixed", "unknown"):
            reasons.append("视觉媒介不确定")
        if "unknown" in json_array(row["purpose_tags_json"]):
            reasons.append("用途不确定")
        if row["sensitivity"] and row["sensitivity"] != "normal":
            reasons.append(f"敏感候选：{row['sensitivity']}")
        if row["real_person"] == "uncertain":
            reasons.append("真人判断不确定")
        visible_privacy = PRIVACY_REVIEW_SIGNALS.intersection(
            json_array(row["privacy_signals_json"])
        )
        if visible_privacy:
            reasons.append("可见隐私线索")
        if row["content_confidence"] is not None and float(row["content_confidence"]) < 0.75:
            reasons.append("内容判断较弱")
        if row["sensitivity_confidence"] is not None and float(row["sensitivity_confidence"]) < 0.75:
            reasons.append("敏感判断较弱")
        return reasons or ["模型请求人工确认"]

    def validate_standard(self, value: Any) -> dict[str, Any]:
        if not isinstance(value, dict):
            raise ValueError("人工标准必须是对象")
        result: dict[str, Any] = {}
        for field in SCALAR_FIELDS:
            raw = str(value.get(field, "unknown" if field == "artworkPresence" else ""))
            if raw not in self.taxonomy[field]:
                raise ValueError(f"{field} 不是允许值")
            result[field] = raw
        for field in TAG_FIELDS:
            raw_tags = value.get(field)
            if not isinstance(raw_tags, list) or not raw_tags:
                raise ValueError(f"{field} 至少选择一项")
            allowed = set(self.taxonomy[field])
            tags = list(dict.fromkeys(str(tag) for tag in raw_tags))
            if any(tag not in allowed for tag in tags):
                raise ValueError(f"{field} 包含未定义标签")
            specific = [tag for tag in tags if tag not in FALLBACK_TAGS.get(field, set())]
            result[field] = specific or tags[:1]
        custom_tags = value.get("customTags", [])
        if not isinstance(custom_tags, list) or len(custom_tags) > 20:
            raise ValueError("自定义标签最多 20 个")
        normalized_custom: list[str] = []
        for tag in custom_tags:
            normalized = " ".join(str(tag).strip().split())
            if not normalized or len(normalized) > 40 or any(ord(char) < 32 for char in normalized):
                raise ValueError("自定义标签必须为 1–40 个可见字符")
            if normalized not in normalized_custom:
                normalized_custom.append(normalized)
        result["customTags"] = normalized_custom
        summary = str(value.get("summary", "")).strip()
        if len(summary) > 160:
            raise ValueError("摘要不能超过 160 个字符")
        result["summary"] = summary
        return result

    def _canonical_row(self, connection: sqlite3.Connection, source_id: int, sha256: str) -> sqlite3.Row:
        row = connection.execute(
            """
            SELECT * FROM assets
            WHERE source_id = ? AND sha256 = ?
              AND classification_status = 'classified'
            ORDER BY relative_path LIMIT 1
            """,
            (source_id, sha256),
        ).fetchone()
        if row is None:
            raise ValueError("图片不存在或尚未成功分类")
        return row

    def save_decision(self, sha256: str, action: str, standard: Any, note: Any) -> dict[str, Any]:
        if not SHA256_RE.fullmatch(sha256) or action not in ALL_STATUSES:
            raise ValueError("无效的人工复核请求")
        note_text = str(note or "").strip()
        if len(note_text) > 500:
            raise ValueError("备注不能超过 500 个字符")
        connection = self.connect()
        try:
            source_id = self.source_id(connection)
            connection.execute("BEGIN IMMEDIATE")
            row = self._canonical_row(connection, source_id, sha256)
            normalized_standard = None
            if action == "approved":
                normalized_standard = self.standard_from_row(row)
            elif action == "corrected":
                normalized_standard = self.validate_standard(standard)
            now = utc_now()
            history_id = self._write_review_decision(
                connection, source_id, sha256, action, normalized_standard, note_text, now,
            )
            connection.commit()
            return {"sha256": sha256, "status": action, "updatedAt": now, "historyId": history_id}
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    @staticmethod
    def _write_review_decision(
        connection: sqlite3.Connection, source_id: int, sha256: str, action: str,
        normalized_standard: dict[str, Any] | None, note_text: str, now: str,
    ) -> int:
        before = connection.execute(
            "SELECT status, standard_json, note, updated_at FROM review_state WHERE source_id = ? AND sha256 = ?",
            (source_id, sha256),
        ).fetchone()
        before_json = json.dumps(dict(before), ensure_ascii=False) if before else None
        after_payload = {
            "status": action,
            "standard": normalized_standard,
            "note": note_text,
        }
        connection.execute(
            """
            INSERT INTO review_state(source_id, sha256, status, standard_json, note, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(source_id, sha256) DO UPDATE SET
                status = excluded.status, standard_json = excluded.standard_json,
                note = excluded.note, updated_at = excluded.updated_at
            """,
            (
                source_id, sha256, action,
                None if normalized_standard is None else json.dumps(normalized_standard, ensure_ascii=False),
                note_text or None, now,
            ),
        )
        history = connection.execute(
            """
            INSERT INTO review_history(source_id, sha256, action, before_json, after_json, note, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (source_id, sha256, action, before_json, json.dumps(after_payload, ensure_ascii=False), note_text or None, now),
        )
        return int(history.lastrowid)

    def reopen(self, sha256: str) -> dict[str, Any]:
        if not SHA256_RE.fullmatch(sha256):
            raise ValueError("无效的 SHA-256")
        connection = self.connect()
        try:
            source_id = self.source_id(connection)
            before = connection.execute(
                "SELECT status, standard_json, note, updated_at FROM review_state WHERE source_id = ? AND sha256 = ?",
                (source_id, sha256),
            ).fetchone()
            if before is None:
                return {"sha256": sha256, "status": "open"}
            now = utc_now()
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                "DELETE FROM review_state WHERE source_id = ? AND sha256 = ?",
                (source_id, sha256),
            )
            connection.execute(
                """INSERT INTO review_history(source_id, sha256, action, before_json, after_json, created_at)
                   VALUES (?, ?, 'reopened', ?, NULL, ?)""",
                (source_id, sha256, json.dumps(dict(before), ensure_ascii=False), now),
            )
            connection.commit()
            return {"sha256": sha256, "status": "open", "updatedAt": now}
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def save_artwork_decisions(self, sha256_values: Any, action: str) -> dict[str, Any]:
        """Atomically apply one lightweight artwork-route decision to selected content."""
        if action not in ARTWORK_ACTIONS or not isinstance(sha256_values, list):
            raise ValueError("无效的 artwork 人工判断请求")
        unique_sha256 = list(dict.fromkeys(str(value) for value in sha256_values))
        if not unique_sha256 or len(unique_sha256) > 200:
            raise ValueError("每次必须选择 1–200 张图片")
        if any(not SHA256_RE.fullmatch(value) for value in unique_sha256):
            raise ValueError("artwork 人工判断包含无效 SHA-256")
        connection = self.connect()
        try:
            source_id = self.source_id(connection)
            placeholders = ",".join("?" for _ in unique_sha256)
            rows = connection.execute(
                f"""
                SELECT sha256, content_type, model, model_version
                FROM assets WHERE source_id = ? AND sha256 IN ({placeholders})
                  AND state = 'active' AND classification_status = 'classified'
                GROUP BY sha256 ORDER BY relative_path
                """,
                [source_id, *unique_sha256],
            ).fetchall()
            rows_by_sha = {str(row["sha256"]): row for row in rows}
            missing = [value for value in unique_sha256 if value not in rows_by_sha]
            if missing:
                raise ValueError("所选图片不存在或尚未成功完成通用分类")
            existing_rows = connection.execute(
                f"""SELECT * FROM manual_artwork_state
                    WHERE source_id = ? AND sha256 IN ({placeholders})""",
                [source_id, *unique_sha256],
            ).fetchall()
            existing = {str(row["sha256"]): dict(row) for row in existing_rows}
            now = utc_now()
            history_ids: dict[str, int] = {}
            connection.execute("BEGIN IMMEDIATE")
            for sha256 in unique_sha256:
                row = rows_by_sha[sha256]
                before = existing.get(sha256)
                before_json = json.dumps(before, ensure_ascii=False) if before else None
                if action == "clear":
                    connection.execute(
                        "DELETE FROM manual_artwork_state WHERE source_id = ? AND sha256 = ?",
                        (source_id, sha256),
                    )
                    after = None
                    history_action = "cleared"
                else:
                    if action == "accept_model":
                        decision = "artwork" if str(row["content_type"] or "") == "artwork" else "not_artwork"
                        basis = "accepted_general_model"
                        source_model = str(row["model"] or "") or None
                        source_model_version = str(row["model_version"] or "") or None
                        history_action = "accept_model"
                    else:
                        decision = action
                        basis = "manual"
                        source_model = None
                        source_model_version = None
                        history_action = "set_artwork" if action == "artwork" else "set_not_artwork"
                    after = {
                        "decision": decision, "basis": basis,
                        "definition_version": ARTWORK_DEFINITION_VERSION,
                        "source_model": source_model,
                        "source_model_version": source_model_version,
                        "updated_at": now,
                    }
                    connection.execute(
                        """
                        INSERT INTO manual_artwork_state(
                          source_id, sha256, decision, basis, definition_version,
                          source_model, source_model_version, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(source_id, sha256) DO UPDATE SET
                          decision = excluded.decision, basis = excluded.basis,
                          definition_version = excluded.definition_version,
                          source_model = excluded.source_model,
                          source_model_version = excluded.source_model_version,
                          updated_at = excluded.updated_at
                        """,
                        (source_id, sha256, decision, basis, ARTWORK_DEFINITION_VERSION,
                         source_model, source_model_version, now),
                    )
                connection.execute(
                    """
                    INSERT INTO manual_artwork_history(
                      source_id, sha256, action, before_json, after_json, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (source_id, sha256, history_action, before_json,
                     json.dumps(after, ensure_ascii=False) if after else None, now),
                )
                history_ids[sha256] = int(connection.execute(
                    "SELECT last_insert_rowid()"
                ).fetchone()[0])
            connection.commit()
            return {
                "action": action, "updated": len(unique_sha256),
                "updatedAt": now, "historyIds": history_ids,
            }
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def save_privacy_decisions(self, sha256_values: Any, action: str) -> dict[str, Any]:
        """Set or clear the manual privacy tag for known content."""
        if action not in PRIVACY_ACTIONS or not isinstance(sha256_values, list):
            raise ValueError("无效的人工隐私标记请求")
        unique_sha256 = list(dict.fromkeys(str(value) for value in sha256_values))
        if not unique_sha256 or len(unique_sha256) > 200:
            raise ValueError("每次必须选择 1–200 张图片")
        if any(not SHA256_RE.fullmatch(value) for value in unique_sha256):
            raise ValueError("所选图片的编号无效")
        connection = self.connect()
        try:
            # Lock before reading state so history reflects the preceding committed action.
            connection.execute("BEGIN IMMEDIATE")
            source_id = self.source_id(connection)
            placeholders = ",".join("?" for _ in unique_sha256)
            rows = connection.execute(
                f"""
                SELECT sha256 FROM assets WHERE source_id = ? AND sha256 IN ({placeholders})
                GROUP BY sha256
                """,
                [source_id, *unique_sha256],
            ).fetchall()
            present = {str(row["sha256"]) for row in rows}
            missing = [value for value in unique_sha256 if value not in present]
            if missing:
                raise ValueError("所选图片不存在")
            existing_rows = connection.execute(
                f"""SELECT * FROM manual_privacy_state
                    WHERE source_id = ? AND sha256 IN ({placeholders})""",
                [source_id, *unique_sha256],
            ).fetchall()
            existing = {str(row["sha256"]): dict(row) for row in existing_rows}
            now = utc_now()
            history_ids: dict[str, int] = {}
            for sha256 in unique_sha256:
                before = existing.get(sha256)
                before_json = json.dumps(before, ensure_ascii=False) if before else None
                if action == "clear":
                    connection.execute(
                        "DELETE FROM manual_privacy_state WHERE source_id = ? AND sha256 = ?",
                        (source_id, sha256),
                    )
                    after = None
                    history_action = "cleared"
                else:
                    after = {"tag": action, "basis": "manual", "updated_at": now}
                    connection.execute(
                        """
                        INSERT INTO manual_privacy_state(source_id, sha256, tag, basis, updated_at)
                        VALUES (?, ?, ?, 'manual', ?)
                        ON CONFLICT(source_id, sha256) DO UPDATE SET
                          tag = excluded.tag, basis = excluded.basis, updated_at = excluded.updated_at
                        """,
                        (source_id, sha256, action, now),
                    )
                    history_action = f"set_{action}"
                connection.execute(
                    """
                    INSERT INTO manual_privacy_history(
                      source_id, sha256, action, before_json, after_json, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        source_id, sha256, history_action, before_json,
                        json.dumps(after, ensure_ascii=False) if after else None, now,
                    ),
                )
                history_ids[sha256] = int(connection.execute(
                    "SELECT last_insert_rowid()"
                ).fetchone()[0])
            connection.commit()
            return {
                "action": action, "updated": len(unique_sha256),
                "updatedAt": now, "historyIds": history_ids,
            }
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def list_organization(
        self, scope: str = "all", status: str = "", category: str = "",
        search: str = "", sort: str = "recent", limit: int = 60, offset: int = 0,
        classification: str = "", hide_unanalyzed: bool = False,
        date_source: str = "metadata", date_year: str = "", date_month: str = "",
        date_day: str = "", date_unknown: bool = False,
        space: str = "all",
    ) -> dict[str, Any]:
        """Read the unified main-category / work-status projection for the console."""
        if scope not in ORGANIZATION_SCOPES:
            raise ValueError("未知整理范围")
        connection = self.connect()
        try:
            connection.execute("BEGIN")
            source_id = self.source_id(connection)
            result = catalog.query_organization(
                connection, source_id, scope=scope, status=status, category=category,
                search=search, sort=sort, limit=limit, offset=offset,
                classification=classification, hide_unanalyzed=hide_unanalyzed,
                date_source=date_source, date_year=date_year, date_month=date_month,
                date_day=date_day, date_unknown=date_unknown, space=space,
            )
            result["cards"] = catalog.organization_counts(connection, source_id, scope, classification, space=space)["categories"]
            return result
        finally:
            connection.close()

    def organization_counts(
        self, scope: str = "all", classification: str = "", *, space: str = "all",
    ) -> dict[str, Any]:
        if scope not in ORGANIZATION_SCOPES:
            raise ValueError("未知整理范围")
        if classification and classification not in catalog.CLASSIFICATION_SCOPES:
            raise ValueError("未知分类范围")
        connection = self.connect()
        try:
            connection.execute("BEGIN")
            source_id = self.source_id(connection)
            return catalog.organization_counts(connection, source_id, scope, classification, space=space)
        finally:
            connection.close()

    @staticmethod
    def _smart_collection(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"], "name": row["name"], "queryText": row["query_text"],
            "minScore": row["min_score"], "createdAt": row["created_at"],
            "updatedAt": row["updated_at"],
        }

    def list_smart_collections(self) -> dict[str, Any]:
        with closing(self.connect_readonly()) as connection:
            rows = connection.execute(
                "SELECT * FROM smart_collections WHERE source_id = ? AND sub_scope = ? ORDER BY id",
                (self.find_source_id(connection), self.sub_scope),
            )
            return {"collections": [self._smart_collection(row) for row in rows]}

    def get_smart_collection(self, collection_id: str) -> dict[str, Any] | None:
        with closing(self.connect_readonly()) as connection:
            row = connection.execute(
                "SELECT * FROM smart_collections WHERE source_id = ? AND sub_scope = ? AND id = ?",
                (self.find_source_id(connection), self.sub_scope, collection_id),
            ).fetchone()
            return self._smart_collection(row) if row is not None else None

    def save_smart_collection(self, body: dict[str, Any]) -> dict[str, Any]:
        name = body.get("name")
        query = body.get("queryText")
        min_score = body.get("minScore", 0.08)
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 48:
            raise ValueError("name must contain 1 to 48 characters")
        if not isinstance(query, str) or not 1 <= len(query.strip()) <= 200:
            raise ValueError("queryText must contain 1 to 200 characters")
        if type(min_score) not in (int, float) or (
            isinstance(min_score, float) and not math.isfinite(min_score)
        ):
            raise ValueError("minScore must be a finite number")
        name = name.strip()
        now = utc_now()
        with closing(self.connect()) as connection, connection:
            source_id = self.source_id(connection)
            connection.execute(
                """INSERT INTO smart_collections(source_id, sub_scope, name, query_text, min_score, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(source_id, sub_scope, name) DO UPDATE SET
                       query_text = excluded.query_text, min_score = excluded.min_score,
                       updated_at = excluded.updated_at""",
                (source_id, self.sub_scope, name, query.strip(), min(max(min_score, 0.0), 0.9), now, now),
            )
            row = connection.execute(
                "SELECT * FROM smart_collections WHERE source_id = ? AND sub_scope = ? AND name = ?", (source_id, self.sub_scope, name),
            ).fetchone()
            return {"collection": self._smart_collection(row)}

    def delete_smart_collection(self, collection_id: str) -> dict[str, Any]:
        with closing(self.connect()) as connection, connection:
            result = connection.execute(
                "DELETE FROM smart_collections WHERE source_id = ? AND sub_scope = ? AND id = ?",
                (self.find_source_id(connection), self.sub_scope, collection_id),
            )
            return {"deleted": result.rowcount > 0}

    def save_organization_decisions(
        self, sha256_values: Any, action: str, category: Any = None,
    ) -> dict[str, Any]:
        """Apply one atomic main-category / work-status decision with undo history."""
        if action not in catalog.ORGANIZATION_ACTIONS or not isinstance(sha256_values, list):
            raise ValueError("无效的整理请求")
        unique_sha256 = list(dict.fromkeys(str(value) for value in sha256_values))
        if not unique_sha256 or len(unique_sha256) > 200:
            raise ValueError("每次必须选择 1–200 张图片")
        if any(not SHA256_RE.fullmatch(value) for value in unique_sha256):
            raise ValueError("整理请求包含无效 SHA-256")
        selected_category: str | None = None
        if action == "categorize_complete":
            selected_category = str(category or "")
            if selected_category not in catalog.MAIN_CATEGORIES:
                raise ValueError("请选择有效的大类")
        elif category not in (None, ""):
            raise ValueError("该操作不接受大类参数")
        connection = self.connect()
        try:
            # Lock before reading state so history reflects the preceding committed action.
            connection.execute("BEGIN IMMEDIATE")
            source_id = self.source_id(connection)
            current = catalog.query_organization(
                connection, source_id, scope="all", sha256s=unique_sha256,
            )
            by_sha = {item["sha256"]: item for item in current["items"]}
            missing = [value for value in unique_sha256 if value not in by_sha]
            if missing:
                raise ValueError("所选内容不在当前图片库")
            if action == "complete":
                blocked = [
                    value for value in unique_sha256
                    if not by_sha[value]["hasSuggestion"]
                ]
                if blocked:
                    raise ValueError("所选内容尚无有效分类建议，请先选择大类并完成")
            now = utc_now()
            history_ids: dict[str, int] = {}
            for sha256 in unique_sha256:
                item = by_sha[sha256]
                before_row = connection.execute(
                    "SELECT * FROM organization_state WHERE source_id = ? AND sha256 = ?",
                    (source_id, sha256),
                ).fetchone()
                before = dict(before_row) if before_row else None
                manual_category = item["manualCategory"] or None
                if before:
                    base_basis = before.get("basis")
                else:
                    base_basis = None
                if action == "categorize_complete":
                    new_category = selected_category
                    new_status = "done"
                    basis = "manual"
                elif action == "complete":
                    new_category = manual_category or item["category"]
                    new_status = "done"
                    basis = "manual" if manual_category else "accepted_model"
                elif action == "defer":
                    new_category = manual_category
                    new_status = "deferred"
                    basis = base_basis if manual_category else None
                else:
                    new_category = manual_category
                    new_status = "pending"
                    basis = base_basis if manual_category else None
                history_ids[sha256] = self._write_organization_decision(
                    connection, source_id, sha256, action, new_category, new_status, basis, now, before,
                )
            connection.commit()
            return {
                "action": action, "updated": len(unique_sha256),
                "category": selected_category, "updatedAt": now, "historyIds": history_ids,
            }
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    @staticmethod
    def _write_organization_decision(
        connection: sqlite3.Connection, source_id: int, sha256: str, action: str,
        new_category: str | None, new_status: str, basis: str | None, now: str,
        before: dict[str, Any] | None,
    ) -> int:
        before_json = json.dumps(before, ensure_ascii=False) if before else None
        after = {
            "source_id": source_id, "sha256": sha256,
            "category": new_category, "status": new_status,
            "basis": basis, "note": before.get("note") if before else None,
            "updated_at": now,
        }
        connection.execute(
            """
            INSERT INTO organization_state(
              source_id, sha256, category, status, basis, note, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(source_id, sha256) DO UPDATE SET
              category = excluded.category, status = excluded.status,
              basis = excluded.basis, note = excluded.note,
              updated_at = excluded.updated_at
            """,
            (
                source_id, sha256, new_category, new_status, basis,
                before.get("note") if before else None, now,
            ),
        )
        history = connection.execute(
            """
            INSERT INTO organization_history(
              source_id, sha256, action, before_json, after_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                source_id, sha256, action, before_json,
                json.dumps(after, ensure_ascii=False), now,
            ),
        )
        return int(history.lastrowid)

    def fast_confirm(self, body: dict[str, Any]) -> dict[str, Any]:
        resolve_review = body.get("resolveReview", True)
        if not isinstance(resolve_review, bool):
            raise ValueError("resolveReview must be a boolean")
        use_suggestions = body.get("useSuggestions", False)
        if not isinstance(use_suggestions, bool) or (use_suggestions and ("items" in body or "category" in body)):
            raise ValueError("请指定所选内容或明确分类")
        if "items" in body:
            if "sha256s" in body or "category" in body:
                raise ValueError("Use either items or sha256s with category")
            items = body["items"]
        else:
            shas = body.get("sha256s")
            items = (
                [{"sha256": sha256, "category": body.get("category")} for sha256 in shas]
                if isinstance(shas, list) and len(shas) <= FAST_CONFIRM_LIMIT else None
            )
        if not isinstance(items, list) or not 1 <= len(items) <= FAST_CONFIRM_LIMIT:
            raise ValueError(f"Select 1 to {FAST_CONFIRM_LIMIT} items")
        categories: dict[str, str | None] = {}
        for item in items:
            if not isinstance(item, dict):
                raise ValueError("Each item must be an object")
            sha256, category = item.get("sha256"), item.get("category")
            if not isinstance(sha256, str) or not SHA256_RE.fullmatch(sha256):
                raise ValueError("Invalid SHA-256")
            if not use_suggestions and (not isinstance(category, str) or category not in catalog.MAIN_CATEGORY_LABELS):
                raise ValueError("Invalid main category")
            if categories.setdefault(sha256, category) != category:
                raise ValueError("Conflicting categories for the same SHA-256")

        connection = self.connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            source_id = self.source_id(connection)
            placeholders = ",".join("?" for _ in categories)
            scope = catalog.organization_scope_condition("all")
            rows = connection.execute(
                f"""
                SELECT q.sha256, q.category, (
                    r.status = 'deferred' OR (r.status IS NULL AND {OPEN_REVIEW_EXISTS_SQL})
                ) AS needs_review
                FROM ({catalog.ORGANIZATION_PROJECTION_SQL}) q
                LEFT JOIN review_state r ON r.source_id = q.source_id AND r.sha256 = q.sha256
                WHERE {scope} AND q.sha256 IN ({placeholders})
                """,
                (source_id, source_id, *categories),
            ).fetchall()
            if len(rows) != len(categories):
                raise ValueError("Selected content is outside the current library")
            if use_suggestions:
                categories = {row["sha256"]: row["category"] for row in rows}
            needs_review = {row["sha256"] for row in rows if row["needs_review"]}

            now = utc_now()
            organization_undo = []
            review_undo = []
            for sha256, category in categories.items():
                before = connection.execute(
                    "SELECT * FROM organization_state WHERE source_id = ? AND sha256 = ?",
                    (source_id, sha256),
                ).fetchone()
                history_id = self._write_organization_decision(
                    connection, source_id, sha256, "categorize_complete", category,
                    "done", "manual", now, dict(before) if before else None,
                )
                organization_undo.append({"sha256": sha256, "historyId": history_id})
                if resolve_review and sha256 in needs_review:
                    history_id = self._write_review_decision(
                        connection, source_id, sha256, "approved", None,
                        f"fast_category_confirm:{category}", now,
                    )
                    review_undo.append({"sha256": sha256, "historyId": history_id})
            connection.commit()
            return {
                "updated": len(organization_undo), "resolvedReviews": len(review_undo),
                "organizationUndo": organization_undo, "reviewUndo": review_undo,
            }
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def batch_suggestions(
        self, queue: str = "open", category: str | None = None, limit: int = 60, offset: int = 0,
        space: str = "all", *, extended_queues: bool = False,
    ) -> dict[str, Any]:
        supported_queues = {"open", "uncategorized", "deferred", "completed"} if extended_queues else {"open", "uncategorized"}
        if queue not in supported_queues:
            raise ValueError("Invalid review queue")
        labels = catalog.MAIN_CATEGORY_LABELS
        if category is not None and category not in labels:
            raise ValueError("Invalid main category")
        if offset < 0:
            raise ValueError("Offset must be non-negative")
        limit = min(max(limit, 1), 200)
        scope = catalog.organization_scope_condition("all")
        queue_filter = ""
        if queue == "open":
            queue_filter = f"""AND {OPEN_REVIEW_EXISTS_SQL} AND NOT EXISTS (
                SELECT 1 FROM review_state r
                WHERE r.source_id = q.source_id AND r.sha256 = q.sha256
            )"""
        elif queue in {"deferred", "completed"}:
            state_condition = "r.status = 'deferred'" if queue == "deferred" else "r.status IN ('approved', 'corrected')"
            queue_filter = f"""AND EXISTS (SELECT 1 FROM review_state r
                WHERE r.source_id = q.source_id AND r.sha256 = q.sha256 AND {state_condition})"""
        pending_only = "AND COALESCE(q.manual_status, 'pending') <> 'done'" if queue in {"open", "uncategorized"} else ""
        space_condition = multimodel_insights.space_filter_sql(space, "q")
        eligible = f"""
            WITH eligible AS (
                SELECT q.* FROM ({catalog.ORGANIZATION_PROJECTION_SQL}) q
                WHERE {scope} {pending_only}
                  AND {space_condition} {queue_filter}
            )
        """
        connection = self.connect_readonly()
        try:
            connection.execute("BEGIN")
            source_id = self.source_id(connection)
            counts = dict(connection.execute(
                eligible + "SELECT suggested_category, COUNT(*) FROM eligible GROUP BY suggested_category",
                (source_id, source_id),
            ))
            buckets = [
                {"category": key, "label": label, "count": counts[key]}
                for key, label in labels.items() if key in counts
            ]
            buckets.sort(key=lambda bucket: -bucket["count"])
            selected = category if category is not None else (buckets[0]["category"] if buckets else None)
            selected_total = counts.get(selected, 0)
            items = []
            if offset < selected_total:
                rows = connection.execute(
                    eligible + f"""
                    SELECT q.*, a.classification_status,
                           {multimodel_insights.visual_risk_sql("q")} AS visual_risk,
                           {multimodel_insights.ocr_privacy_sql("q")} AS ocr_privacy, a.capture_type, a.visual_medium,
                           a.purpose_tags_json, a.real_person, a.privacy_signals_json,
                           a.content_confidence, a.sensitivity_confidence
                    FROM (
                        SELECT * FROM eligible WHERE suggested_category = ?
                        ORDER BY relative_path, sha256 LIMIT ? OFFSET ?
                    ) q
                    LEFT JOIN assets a ON a.id = (
                        SELECT id FROM assets
                        WHERE source_id = q.source_id AND sha256 = q.sha256
                          AND classification_status = 'classified'
                        ORDER BY (state = 'active') DESC, relative_path LIMIT 1
                    )
                    ORDER BY q.relative_path, q.sha256
                    """,
                    (source_id, source_id, selected, limit, offset),
                )
                for row in rows:
                    item = catalog.organization_item(row)
                    items.append({
                        "sha256": item["sha256"], "relativePath": item["relativePath"],
                        "paths": item["paths"], "suggestedCategory": selected,
                        "suggestedLabel": labels[selected], "summary": item["summary"],
                        "reasons": self.review_reasons(row) if row["classification_status"] else [],
                        "sensitivity": row["sensitivity"] or "normal",
                        "manualPrivacy": row["manual_privacy"] or "",
                        "visualRating": ("safe", "mild", "private")[row["visual_risk"]],
                        "ocrPrivacy": bool(row["ocr_privacy"]),
                        "confidence": row["content_confidence"],
                    })
            return {
                "queue": queue, "total": sum(counts.values()), "buckets": buckets,
                "selectedCategory": selected, "selectedTotal": selected_total, "items": items,
            }
        finally:
            connection.close()

    def safe_cover_hashes(self) -> set[str]:
        with closing(self.connect_readonly()) as connection:
            source_id = self.find_source_id(connection)
            return {row[0] for row in connection.execute(
                f"""SELECT DISTINCT a.sha256 FROM assets a
                    WHERE a.source_id = ? AND {multimodel_insights.space_filter_sql("safe", "a")}
                      AND NOT ({multimodel_insights.ocr_privacy_sql("a")})""",
                (source_id,),
            )}

    def protect_v2_duplicates(self, payload: dict[str, Any]) -> dict[str, Any]:
        items = [item for group in payload.get("groups", []) for item in group.get("items", [])]
        if not items:
            return payload
        hashes = sorted({item["sha256"] for item in items})
        with closing(self.connect_readonly()) as connection:
            source_id = self.find_source_id(connection)
            signals = {row["sha256"]: row for row in connection.execute(
                f"""SELECT a.sha256, {multimodel_insights.visual_risk_sql("a")} AS risk,
                       {multimodel_insights.ocr_privacy_sql("a")} AS ocr
                    FROM (SELECT ? AS source_id, value AS sha256 FROM json_each(?)) a""",
                (source_id, json.dumps(hashes)),
            )}
        for item in items:
            signal = signals[item["sha256"]]
            item.update(visualRating=("safe", "mild", "private")[signal["risk"]], ocrPrivacy=bool(signal["ocr"]))
        return payload

    def protect_v2_covers(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Add the independent visual and OCR protection flag to v2 covers."""
        entries = [entry for key in ("categories", "places", "events", "clusters", "months")
                   for entry in payload.get(key, []) if entry.get("coverSha256")]
        unknown = payload.get("unknownCoverSha256")
        hashes = {entry["coverSha256"] for entry in entries}
        if unknown:
            hashes.add(unknown)
        if not hashes:
            return payload
        with closing(self.connect_readonly()) as connection:
            source_id = self.find_source_id(connection)
            risks = {row["sha"]: bool(row["shield"]) for row in connection.execute(
                f"""SELECT a.sha256 AS sha,
                       ({multimodel_insights.visual_risk_sql("a")}) > 0
                       OR ({multimodel_insights.ocr_privacy_sql("a")}) AS shield
                    FROM (SELECT ? AS source_id, value AS sha256 FROM json_each(?)) a""",
                (source_id, json.dumps(sorted(hashes))),
            )}
        for entry in entries:
            entry["coverSensitive"] = bool(entry.get("coverSensitive") or risks[entry["coverSha256"]])
        if unknown:
            payload["unknownCoverSensitive"] = risks[unknown]
        return payload

    def recent_operation_history(self, kind: str = "all", limit: int = 50) -> dict[str, Any]:
        if kind not in {"all", "privacy", "category"}:
            raise ValueError("未知操作类型")
        with closing(self.connect_readonly()) as connection:
            source_id = self.find_source_id(connection)
            rows = connection.execute(
                f"""
                WITH recent AS (
                    SELECT h.*, 'privacy' AS kind, 'privacy' AS scope,
                           EXISTS (SELECT 1 FROM manual_privacy_undo_entries u
                                   WHERE u.history_id = h.id) AS is_undo,
                           NOT EXISTS (SELECT 1 FROM manual_privacy_history last
                                       WHERE last.source_id = h.source_id AND last.sha256 = h.sha256
                                         AND last.id > h.id) AS latest
                    FROM manual_privacy_history h WHERE h.source_id = ? AND ? IN ('all', 'privacy')
                    UNION ALL
                    SELECT h.*, 'category', 'organization', h.action = 'undo',
                           NOT EXISTS (SELECT 1 FROM organization_history last
                                       WHERE last.source_id = h.source_id AND last.sha256 = h.sha256
                                         AND last.id > h.id)
                    FROM organization_history h WHERE h.source_id = ? AND ? IN ('all', 'category')
                    UNION ALL
                    SELECT h.id, h.source_id, h.sha256, h.action, h.before_json, h.after_json,
                           h.created_at, 'category', 'review', h.action = 'reopened',
                           NOT EXISTS (SELECT 1 FROM review_history last
                                       WHERE last.source_id = h.source_id AND last.sha256 = h.sha256
                                         AND last.id > h.id)
                    FROM review_history h WHERE h.source_id = ? AND ? IN ('all', 'category')
                      AND (h.action IN ('approved', 'corrected', 'deferred') OR (h.action = 'reopened' AND h.note = 'undo'))
                    ORDER BY created_at DESC, id DESC, kind LIMIT ?
                )
                SELECT recent.*, (SELECT a.relative_path FROM assets a
                    WHERE a.source_id = recent.source_id AND a.sha256 = recent.sha256
                    ORDER BY (a.state = 'active') DESC, a.id LIMIT 1) AS path,
                    (SELECT {multimodel_insights.visual_risk_sql('a')} FROM assets a
                    WHERE a.source_id = recent.source_id AND a.sha256 = recent.sha256 LIMIT 1) AS risk,
                    (SELECT {multimodel_insights.ocr_privacy_sql('a')} FROM assets a
                    WHERE a.source_id = recent.source_id AND a.sha256 = recent.sha256 LIMIT 1) AS ocr_privacy
                FROM recent ORDER BY created_at DESC, id DESC, kind
                """,
                (source_id, kind, source_id, kind, source_id, kind, min(max(limit, 1), 200)),
            ).fetchall()
        return {"items": [{
            "historyId": row["id"], "sha256": row["sha256"], "kind": row["kind"],
            "scope": row["scope"], "name": Path(row["path"] or "").name or row["sha256"][:12],
            "before": json.loads(row["before_json"] or "null"),
            "after": json.loads(row["after_json"] or "null"),
            "createdAt": row["created_at"], "undoneAction": bool(row["is_undo"]),
            "thumbnail": f"/thumb/{row['sha256']}.jpg",
            "ocrPrivacy": bool(row["ocr_privacy"]),
            "rating": {0: "safe", 1: "mild", 2: "private"}.get(row["risk"], "all"),
            "canUndo": bool(row["latest"] and not row["is_undo"] and row["before_json"] != row["after_json"]),
        } for row in rows]}

    def undo_last(self, entries: Any, scope: str, *, recent: bool = False) -> dict[str, Any]:
        """Revert exactly the recorded human action per content; stale cursors are ignored."""
        if scope not in {"review", "artwork", "privacy", "organization"} or not isinstance(entries, list):
            raise ValueError("无效的撤销请求")
        limit = FAST_CONFIRM_LIMIT if scope in {"organization", "review"} else 200
        if not entries or len(entries) > limit:
            raise ValueError(f"每次必须撤销 1–{limit} 张图片")
        normalized: list[tuple[str, int]] = []
        for entry in entries:
            if not isinstance(entry, dict) or not SHA256_RE.fullmatch(str(entry.get("sha256", ""))):
                raise ValueError("撤销请求包含无效 SHA-256")
            try:
                history_id = int(entry.get("historyId"))
            except (TypeError, ValueError):
                raise ValueError("撤销请求缺少有效历史游标") from None
            normalized.append((str(entry["sha256"]), history_id))
        connection = self.connect()
        try:
            source_id = self.source_id(connection)
            now = utc_now()
            reverted = 0
            connection.execute("BEGIN IMMEDIATE")
            for sha256, history_id in normalized:
                if recent and scope == "review" and not connection.execute(
                    "SELECT 1 FROM review_history WHERE id = ? AND source_id = ? AND sha256 = ? AND action IN ('approved', 'corrected', 'deferred')",
                    (history_id, source_id, sha256),
                ).fetchone():
                    continue
                if scope == "review":
                    reverted += self._undo_review_one(connection, source_id, sha256, history_id, now)
                elif scope == "artwork":
                    reverted += self._undo_artwork_one(connection, source_id, sha256, history_id, now)
                elif scope == "privacy":
                    reverted += self._undo_privacy_one(connection, source_id, sha256, history_id, now)
                else:
                    reverted += self._undo_organization_one(connection, source_id, sha256, history_id, now)
            connection.commit()
            return {"scope": scope, "reverted": reverted, "updatedAt": now}
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def undo_review_operation(self, body: dict[str, Any]) -> dict[str, int]:
        operations = []
        for key, revert in (("organizationUndo", self._undo_organization_one),
                            ("reviewUndo", self._undo_review_one), ("privacyUndo", self._undo_privacy_one)):
            entries = body.get(key, [])
            if not isinstance(entries, list) or len(entries) > FAST_CONFIRM_LIMIT:
                raise ValueError("撤回记录无效")
            for entry in entries:
                if not isinstance(entry, dict) or not SHA256_RE.fullmatch(str(entry.get("sha256", ""))):
                    raise ValueError("撤回记录缺少有效图片")
                history_id = entry.get("historyId")
                if type(history_id) is not int or history_id <= 0:
                    raise ValueError("撤回记录缺少有效游标")
                operations.append((revert, entry["sha256"], history_id))
        if not operations:
            raise ValueError("没有可撤回的操作")
        with closing(self.connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            source_id = self.source_id(connection)
            now = utc_now()
            for revert, sha, history_id in operations:
                if not revert(connection, source_id, sha, history_id, now):
                    connection.rollback()
                    return {"reverted": 0}
        return {"reverted": len(operations)}

    def _undo_review_one(
        self, connection: sqlite3.Connection, source_id: int, sha256: str,
        history_id: int, now: str,
    ) -> int:
        latest = connection.execute(
            """
            SELECT id, action, before_json FROM review_history
            WHERE source_id = ? AND sha256 = ? ORDER BY id DESC LIMIT 1
            """,
            (source_id, sha256),
        ).fetchone()
        if latest is None or int(latest["id"]) != history_id or str(latest["action"]) == "reopened":
            return 0
        before = json.loads(latest["before_json"]) if latest["before_json"] else None
        current = connection.execute(
            "SELECT status, standard_json, note, updated_at FROM review_state WHERE source_id = ? AND sha256 = ?",
            (source_id, sha256),
        ).fetchone()
        current_payload = dict(current) if current else None
        connection.execute(
            "DELETE FROM review_state WHERE source_id = ? AND sha256 = ?", (source_id, sha256)
        )
        if before:
            connection.execute(
                """
                INSERT INTO review_state(source_id, sha256, status, standard_json, note, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    source_id, sha256, str(before.get("status") or ""),
                    before.get("standard_json"), before.get("note"), now,
                ),
            )
        connection.execute(
            """
            INSERT INTO review_history(source_id, sha256, action, before_json, after_json, note, created_at)
            VALUES (?, ?, 'reopened', ?, ?, 'undo', ?)
            """,
            (
                source_id, sha256,
                json.dumps(current_payload, ensure_ascii=False) if current_payload else None,
                json.dumps(before, ensure_ascii=False) if before else None, now,
            ),
        )
        return 1

    def _undo_artwork_one(
        self, connection: sqlite3.Connection, source_id: int, sha256: str,
        history_id: int, now: str,
    ) -> int:
        latest = connection.execute(
            """
            SELECT id, action, before_json FROM manual_artwork_history
            WHERE source_id = ? AND sha256 = ? ORDER BY id DESC LIMIT 1
            """,
            (source_id, sha256),
        ).fetchone()
        if latest is None or int(latest["id"]) != history_id:
            return 0
        before = json.loads(latest["before_json"]) if latest["before_json"] else None
        if str(latest["action"]) == "cleared" and before is None:
            return 0
        current = connection.execute(
            "SELECT * FROM manual_artwork_state WHERE source_id = ? AND sha256 = ?",
            (source_id, sha256),
        ).fetchone()
        current_payload = dict(current) if current else None
        if before:
            decision = str(before.get("decision") or "")
            basis = str(before.get("basis") or "")
            if decision not in {"artwork", "not_artwork"} or basis not in {"manual", "accepted_general_model"}:
                raise ValueError("历史 artwork 状态无效，无法撤销")
            definition_version = int(before.get("definition_version") or ARTWORK_DEFINITION_VERSION)
            connection.execute(
                """
                INSERT INTO manual_artwork_state(
                  source_id, sha256, decision, basis, definition_version,
                  source_model, source_model_version, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(source_id, sha256) DO UPDATE SET
                  decision = excluded.decision, basis = excluded.basis,
                  definition_version = excluded.definition_version,
                  source_model = excluded.source_model,
                  source_model_version = excluded.source_model_version,
                  updated_at = excluded.updated_at
                """,
                (
                    source_id, sha256, decision, basis, definition_version,
                    before.get("source_model"), before.get("source_model_version"), now,
                ),
            )
            history_action = (
                "accept_model" if basis == "accepted_general_model"
                else ("set_artwork" if decision == "artwork" else "set_not_artwork")
            )
        else:
            connection.execute(
                "DELETE FROM manual_artwork_state WHERE source_id = ? AND sha256 = ?",
                (source_id, sha256),
            )
            history_action = "cleared"
        connection.execute(
            """
            INSERT INTO manual_artwork_history(source_id, sha256, action, before_json, after_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                source_id, sha256, history_action,
                json.dumps(current_payload, ensure_ascii=False) if current_payload else None,
                json.dumps(before, ensure_ascii=False) if before else None, now,
            ),
        )
        return 1

    def _undo_privacy_one(
        self, connection: sqlite3.Connection, source_id: int, sha256: str,
        history_id: int, now: str,
    ) -> int:
        latest = connection.execute(
            """
            SELECT id, action, before_json FROM manual_privacy_history
            WHERE source_id = ? AND sha256 = ? ORDER BY id DESC LIMIT 1
            """,
            (source_id, sha256),
        ).fetchone()
        if latest is None or int(latest["id"]) != history_id:
            return 0
        if connection.execute(
            "SELECT 1 FROM manual_privacy_undo_entries WHERE history_id = ?", (history_id,),
        ).fetchone():
            return 0
        before = json.loads(latest["before_json"]) if latest["before_json"] else None
        if str(latest["action"]) == "cleared" and before is None:
            return 0
        current = connection.execute(
            "SELECT * FROM manual_privacy_state WHERE source_id = ? AND sha256 = ?",
            (source_id, sha256),
        ).fetchone()
        current_payload = dict(current) if current else None
        if before:
            tag = before.get("tag") or "private_self"
            connection.execute(
                """
                INSERT INTO manual_privacy_state(source_id, sha256, tag, basis, updated_at)
                VALUES (?, ?, ?, 'manual', ?)
                ON CONFLICT(source_id, sha256) DO UPDATE SET
                  tag = excluded.tag, basis = excluded.basis, updated_at = excluded.updated_at
                """,
                (source_id, sha256, tag, now),
            )
            history_action = f"set_{tag}"
        else:
            connection.execute(
                "DELETE FROM manual_privacy_state WHERE source_id = ? AND sha256 = ?",
                (source_id, sha256),
            )
            history_action = "cleared"
        undo_entry = connection.execute(
            """
            INSERT INTO manual_privacy_history(source_id, sha256, action, before_json, after_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                source_id, sha256, history_action,
                json.dumps(current_payload, ensure_ascii=False) if current_payload else None,
                json.dumps(before, ensure_ascii=False) if before else None, now,
            ),
        )
        connection.execute(
            "INSERT INTO manual_privacy_undo_entries(history_id) VALUES (?)", (undo_entry.lastrowid,),
        )
        return 1

    def _undo_organization_one(
        self, connection: sqlite3.Connection, source_id: int, sha256: str,
        history_id: int, now: str,
    ) -> int:
        latest = connection.execute(
            """
            SELECT id, action, before_json FROM organization_history
            WHERE source_id = ? AND sha256 = ? ORDER BY id DESC LIMIT 1
            """,
            (source_id, sha256),
        ).fetchone()
        if latest is None or int(latest["id"]) != history_id or latest["action"] == "undo":
            return 0
        before = json.loads(latest["before_json"]) if latest["before_json"] else None
        current = connection.execute(
            "SELECT * FROM organization_state WHERE source_id = ? AND sha256 = ?",
            (source_id, sha256),
        ).fetchone()
        current_payload = dict(current) if current else None
        connection.execute(
            "DELETE FROM organization_state WHERE source_id = ? AND sha256 = ?",
            (source_id, sha256),
        )
        if before:
            category = before.get("category")
            if category is not None and str(category) not in catalog.MAIN_CATEGORIES:
                raise ValueError("历史大分类无效，无法撤销")
            connection.execute(
                """
                INSERT INTO organization_state(
                  source_id, sha256, category, status, basis, note, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    source_id, sha256, category, str(before.get("status") or "pending"),
                    before.get("basis"), before.get("note"), now,
                ),
            )
        connection.execute(
            """
            INSERT INTO organization_history(
              source_id, sha256, action, before_json, after_json, created_at
            ) VALUES (?, ?, 'undo', ?, ?, ?)
            """,
            (
                source_id, sha256,
                json.dumps(current_payload, ensure_ascii=False) if current_payload else None,
                json.dumps(before, ensure_ascii=False) if before else None, now,
            ),
        )
        return 1

    def list_items(
        self, queue: str, limit: int, offset: int, search: str, cross_filter: str = "",
        space: str = "all", *, privacy: str = "",
    ) -> dict[str, Any]:
        if queue not in {"open", "deferred", "completed", "all", "catalog"}:
            raise ValueError("未知队列")
        if privacy and privacy not in catalog.MANUAL_PRIVACY_TAGS:
            raise ValueError("未知人工隐私标记")
        limit = min(max(limit, 1), 200)
        offset = max(offset, 0)
        space_condition = multimodel_insights.space_filter_sql(space)
        connection = self.connect()
        try:
            source_id = self.source_id(connection)
            queue_condition = {
                "open": f"{OPEN_REVIEW_ASSET_SQL} AND r.status IS NULL",
                "deferred": "r.status = 'deferred'",
                "completed": "r.status IN ('approved', 'corrected')",
                "all": "a.review_required = 1 OR r.status IS NOT NULL",
                "catalog": "1 = 1",
            }[queue]
            parameters: list[Any] = [source_id]
            search_condition = ""
            if search:
                escaped = search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                pattern = f"%{escaped}%"
                search_condition = """AND (
                  EXISTS (SELECT 1 FROM assets sx WHERE sx.source_id = a.source_id
                    AND sx.sha256 = a.sha256 AND sx.state = 'active'
                    AND sx.relative_path LIKE ? ESCAPE '\\')
                  OR COALESCE(a.summary, '') LIKE ? ESCAPE '\\'
                  OR COALESCE(a.content_type, '') LIKE ? ESCAPE '\\'
                  OR COALESCE(a.purpose_tags_json, '') LIKE ? ESCAPE '\\'
                  OR COALESCE(a.subject_tags_json, '') LIKE ? ESCAPE '\\'
                  OR EXISTS (SELECT 1 FROM specialized_analysis ss
                    WHERE ss.source_id = a.source_id AND ss.sha256 = a.sha256
                    AND (ss.analysis_kind LIKE ? ESCAPE '\\'
                      OR ss.model_id LIKE ? ESCAPE '\\'
                      OR COALESCE(ss.rating, '') LIKE ? ESCAPE '\\'
                      OR COALESCE(ss.general_tags_json, '') LIKE ? ESCAPE '\\'
                      OR COALESCE(ss.character_tags_json, '') LIKE ? ESCAPE '\\'
                      OR COALESCE(ss.result_json, '') LIKE ? ESCAPE '\\'))
                )"""
                parameters.extend([pattern] * 11)
            cross_condition, cross_parameters = multimodel_insights.cross_filter_sql(
                cross_filter, source_id, "a",
            )
            cross_condition = f"AND ({cross_condition})" if cross_condition else ""
            parameters.extend(cross_parameters)
            if privacy:
                space_condition += """ AND EXISTS (
                    SELECT 1 FROM manual_privacy_state mp
                    WHERE mp.source_id = a.source_id AND mp.sha256 = a.sha256 AND mp.tag = ?
                )"""
                parameters.append(privacy)
            count_row = connection.execute(
                f"""
                SELECT COUNT(*) FROM (
                    SELECT a.sha256
                    FROM assets a LEFT JOIN review_state r
                      ON r.source_id = a.source_id AND r.sha256 = a.sha256
                    WHERE a.source_id = ? AND a.state = 'active'
                      AND {REVIEW_CATALOG_ASSET_SQL}
                      AND ({queue_condition}) {search_condition} {cross_condition} AND {space_condition}
                    GROUP BY a.sha256
                )
                """,
                parameters,
            ).fetchone()
            query_parameters = [*parameters, limit, offset]
            rows = connection.execute(
                f"""
                WITH selected AS (
                    SELECT MIN(a.id) AS asset_id, a.sha256
                    FROM assets a LEFT JOIN review_state r
                      ON r.source_id = a.source_id AND r.sha256 = a.sha256
                    WHERE a.source_id = ? AND a.state = 'active'
                      AND {REVIEW_CATALOG_ASSET_SQL}
                      AND ({queue_condition}) {search_condition} {cross_condition} AND {space_condition}
                    GROUP BY a.sha256
                    ORDER BY COALESCE(r.updated_at, a.classified_at) DESC, a.sha256
                    LIMIT ? OFFSET ?
                )
                SELECT a.*, r.status AS human_status, r.standard_json AS human_standard_json,
                       {multimodel_insights.visual_risk_sql("a")} AS visual_risk,
                       {multimodel_insights.ocr_privacy_sql("a")} AS ocr_privacy,
                       r.note AS human_note, r.updated_at AS human_updated_at,
                       mp.tag AS manual_privacy,
                       (SELECT GROUP_CONCAT(p.relative_path, char(31)) FROM assets p
                        WHERE p.source_id = a.source_id AND p.sha256 = a.sha256 AND p.state = 'active') AS paths
                FROM selected s JOIN assets a ON a.id = s.asset_id
                LEFT JOIN review_state r ON r.source_id = a.source_id AND r.sha256 = a.sha256
                LEFT JOIN manual_privacy_state mp ON mp.source_id = a.source_id AND mp.sha256 = a.sha256
                ORDER BY COALESCE(r.updated_at, a.classified_at) DESC, a.sha256
                """,
                query_parameters,
            ).fetchall()
            specialized = self.specialized_results(
                connection, source_id, [str(row["sha256"]) for row in rows]
            )
            items = []
            for row in rows:
                analyses = specialized.get(str(row["sha256"]), [])
                model_standard = self.standard_from_row(row)
                human_standard = self.human_standard(row["human_standard_json"], model_standard)
                items.append({
                    "sha256": row["sha256"],
                    "paths": str(row["paths"] or "").split(chr(31)),
                    "reviewStatus": row["human_status"] or "open",
                    "reviewNote": row["human_note"] or "",
                    "reviewUpdatedAt": row["human_updated_at"],
                    "reviewReasons": self.review_reasons(row),
                    "model": model_standard,
                    "standard": human_standard,
                    "contentConfidence": row["content_confidence"],
                    "sensitivityConfidence": row["sensitivity_confidence"],
                    "classifiedAt": row["classified_at"],
                    "manualPrivacy": row["manual_privacy"] or "",
                    "analyses": analyses,
                    "specialized": self.wd_result(analyses),
                })
            return {"queue": queue, "total": int(count_row[0]), "offset": offset, "items": items}
        finally:
            connection.close()

    def stats(self, space: str = "all") -> dict[str, int]:
        space_condition = multimodel_insights.space_filter_sql(space)
        connection = self.connect()
        try:
            source_id = self.source_id(connection)
            row = connection.execute(
                f"""
                SELECT
                  COUNT(DISTINCT CASE WHEN {OPEN_REVIEW_ASSET_SQL} AND r.status IS NULL THEN a.sha256 END),
                  COUNT(DISTINCT CASE WHEN r.status = 'deferred' THEN a.sha256 END),
                  COUNT(DISTINCT CASE WHEN r.status = 'approved' THEN a.sha256 END),
                  COUNT(DISTINCT CASE WHEN r.status = 'corrected' THEN a.sha256 END)
                FROM assets a LEFT JOIN review_state r
                  ON r.source_id = a.source_id AND r.sha256 = a.sha256
                WHERE a.source_id = ? AND a.state = 'active' AND {REVIEW_CATALOG_ASSET_SQL}
                  AND {space_condition}
                """,
                (source_id,),
            ).fetchone()
            return {"open": int(row[0]), "deferred": int(row[1]), "approved": int(row[2]), "corrected": int(row[3])}
        finally:
            connection.close()

    def overview(self, space: str = "all") -> dict[str, Any]:
        space_condition = multimodel_insights.space_filter_sql(space)
        connection = self.connect()
        try:
            source_id = self.source_id(connection)
            rows = connection.execute(
                f"""
                WITH content AS (
                    SELECT sha256,
                      CASE
                        WHEN SUM(classification_status = 'classified') > 0 THEN 'classified'
                        WHEN SUM(classification_status = 'error') > 0 THEN 'error'
                        WHEN SUM(classifier_supported = 1) > 0 THEN 'pending'
                        ELSE 'unsupported'
                      END AS content_status,
                      COUNT(*) AS path_count
                    FROM assets a WHERE source_id = ? AND state = 'active' AND {space_condition}
                    GROUP BY sha256
                )
                SELECT content_status, COUNT(*) AS content_count, SUM(path_count) AS path_count
                FROM content GROUP BY content_status
                """,
                (source_id,),
            ).fetchall()
            status_counts = {
                "classified": 0, "pending": 0, "error": 0, "unsupported": 0,
            }
            active_paths = 0
            for row in rows:
                status_counts[str(row["content_status"])] = int(row["content_count"])
                active_paths += int(row["path_count"])
            organization = catalog.organization_counts(
                connection, source_id, "active", space=space, include_covers=False,
            )
            return {
                "activePaths": active_paths,
                "uniqueContent": sum(status_counts.values()),
                "classification": status_counts,
                "classificationScope": organization["classificationTotals"],
                "review": self.stats(space),
            }
        finally:
            connection.close()

    def queue_overview(self, space: str = "all") -> dict[str, Any]:
        """Report per-model queue states plus the general classification queue."""
        connection = self.connect()
        try:
            source_id = self.source_id(connection)
            overview = self.overview(space)
            profiles = self.active_model_profiles(connection)
            models: list[dict[str, Any]] = []
            vlm = multimodel_insights.build_multimodel_insights(connection, source_id, space=space)["vlmArbiter"]
            for kind in ANALYSIS_MODEL_LABELS:
                if kind == "general_vision_classifier":
                    continue
                profile = profiles.get(kind)
                if kind == vlm_safety_arbiter.ANALYSIS_KIND:
                    counts = {"current": vlm["covered"], "not_run": vlm["disputedPending"]}
                elif profile:
                    counts = self._queue_counts_with_profile(connection, source_id, kind, profile, space)
                else:
                    counts = self._queue_counts_without_profile(connection, source_id, kind, space)
                if kind == blue_eye_scanner.ANALYSIS_KIND:
                    counts.update(self._blue_eye_video_counts(connection, source_id, space))
                models.append({
                    "analysisKind": kind,
                    "label": ANALYSIS_MODEL_LABELS.get(kind, kind),
                    "counts": counts,
                })
            return {
                "classification": overview["classification"],
                "models": models,
                "hqCache": hq_cache.hq_cache_stats(connection, source_id),
                "ocrIndex": ocr_semantic_index.index_status(connection, source_id, self.ocr_index_path or ocr_semantic_index.DEFAULT_INDEX_DB),
                "clipstralStatus": clipstral_index.clipstral_status(connection, source_id),
            }
        finally:
            connection.close()

    @staticmethod
    def _blue_eye_video_counts(
        connection: sqlite3.Connection, source_id: int, space: str,
    ) -> dict[str, int]:
        total, current = connection.execute(
            f"""
            SELECT COUNT(DISTINCT a.sha256),
                   COUNT(DISTINCT CASE WHEN EXISTS (
                       SELECT 1 FROM specialized_analysis sa
                       WHERE sa.source_id = a.source_id AND sa.sha256 = a.sha256
                         AND sa.analysis_kind = ? AND sa.model_id = ? AND sa.model_revision = ?
                         AND sa.preprocessing_version = ? AND sa.status = 'succeeded'
                   ) THEN a.sha256 END)
            FROM assets a WHERE a.source_id = ? AND {catalog.scope_condition("active")}
              AND {blue_eye_scanner.VIDEO_ASSET_SQL}
              AND {multimodel_insights.space_filter_sql(space)}
            """,
            (blue_eye_scanner.ANALYSIS_KIND, blue_eye_scanner.MODEL_ID,
             blue_eye_scanner.MODEL_REVISION, blue_eye_scanner.PREPROCESSING_VERSION, source_id),
        ).fetchone()
        return {"videoCurrent": current, "videoPending": total - current}

    @staticmethod
    def _queue_counts_with_profile(
        connection: sqlite3.Connection, source_id: int, kind: str, profile: dict[str, Any],
        space: str = "all",
    ) -> dict[str, int]:
        exact_parameters = [
            kind, profile["modelId"], profile["modelRevision"],
            profile["preprocessingVersion"], profile["resultSchemaVersion"],
        ]
        exact = (
            "SELECT 1 FROM specialized_analysis sk WHERE sk.source_id = a.source_id "
            "AND sk.sha256 = a.sha256 AND sk.analysis_kind = ? AND sk.model_id = ? "
            "AND sk.model_revision = ? AND sk.preprocessing_version = ? "
            "AND sk.result_schema_version = ?"
        )
        row = connection.execute(
            f"""
            WITH content AS (
                SELECT sha256, MIN(id) AS asset_id
                FROM assets a WHERE source_id = ? AND state = 'active'
                  AND classification_status = 'classified'
                  AND {multimodel_insights.space_filter_sql(space)}
                GROUP BY sha256
            )
            SELECT
              SUM(CASE WHEN EXISTS ({exact} AND sk.status = 'succeeded') THEN 1 ELSE 0 END),
              SUM(CASE WHEN EXISTS ({exact} AND sk.status = 'error') THEN 1 ELSE 0 END),
              SUM(CASE WHEN EXISTS (SELECT 1 FROM specialized_analysis old
                    WHERE old.source_id = a.source_id AND old.sha256 = a.sha256
                      AND old.analysis_kind = ?) AND NOT EXISTS ({exact})
                  THEN 1 ELSE 0 END),
              SUM(CASE WHEN NOT EXISTS (SELECT 1 FROM specialized_analysis old
                    WHERE old.source_id = a.source_id AND old.sha256 = a.sha256
                      AND old.analysis_kind = ?)
                  THEN 1 ELSE 0 END)
            FROM content c JOIN assets a ON a.id = c.asset_id
            """,
            (
                source_id,
                *exact_parameters, *exact_parameters,
                kind, *exact_parameters, kind,
            ),
        ).fetchone()
        return {
            "current": int(row[0] or 0),
            "failed": int(row[1] or 0),
            "needs_rerun": int(row[2] or 0),
            "not_run": int(row[3] or 0),
        }

    @staticmethod
    def _queue_counts_without_profile(
        connection: sqlite3.Connection, source_id: int, kind: str,
        space: str = "all",
    ) -> dict[str, int]:
        extra_asset_filter = (
            " AND LOWER(COALESCE(extension, '')) != '.gif'"
            if kind == "face_detection"
            else ""
        )
        row = connection.execute(
            f"""
            WITH content AS (
                SELECT sha256, MIN(id) AS asset_id
                FROM assets a WHERE source_id = ? AND state = 'active'
                  AND classification_status = 'classified'{extra_asset_filter}
                  AND {multimodel_insights.space_filter_sql(space)}
                GROUP BY sha256
            )
            SELECT
              SUM(CASE WHEN EXISTS (SELECT 1 FROM specialized_analysis sk
                    WHERE sk.source_id = a.source_id AND sk.sha256 = a.sha256
                      AND sk.analysis_kind = ? AND sk.status = 'succeeded')
                  THEN 1 ELSE 0 END),
              SUM(CASE WHEN EXISTS (SELECT 1 FROM specialized_analysis sk
                    WHERE sk.source_id = a.source_id AND sk.sha256 = a.sha256
                      AND sk.analysis_kind = ? AND sk.status = 'error')
                   AND NOT EXISTS (SELECT 1 FROM specialized_analysis sk2
                    WHERE sk2.source_id = a.source_id AND sk2.sha256 = a.sha256
                      AND sk2.analysis_kind = ? AND sk2.status = 'succeeded')
                  THEN 1 ELSE 0 END),
              SUM(CASE WHEN NOT EXISTS (SELECT 1 FROM specialized_analysis sk3
                    WHERE sk3.source_id = a.source_id AND sk3.sha256 = a.sha256
                      AND sk3.analysis_kind = ?)
                  THEN 1 ELSE 0 END)
            FROM content c JOIN assets a ON a.id = c.asset_id
            """,
            (source_id, kind, kind, kind, kind),
        ).fetchone()
        return {
            "current": int(row[0] or 0),
            "failed": int(row[1] or 0),
            "needs_rerun": 0,
            "not_run": int(row[2] or 0),
        }

    def list_archive_items(
        self, category: str = "", search: str = "", evidence_tag: str = "",
        sensitivity: str = "", conflict: bool = False, limit: int = 60, offset: int = 0,
        manual_privacy: str = "", space: str = "all",
    ) -> dict[str, Any]:
        """Browse archived content like an album using the existing evidence."""
        if category and category not in archiver.ARCHIVE_CATEGORIES:
            raise ValueError("未知归档类型")
        if sensitivity not in {
            "", "normal", "personal_private", "adult", "conversation",
            "financial", "identity_document", "unknown",
        }:
            raise ValueError("未知敏感性筛选")
        limit = min(max(limit, 1), 200)
        offset = max(offset, 0)
        connection = self.connect()
        try:
            source_id = self.source_id(connection)
            conditions = [
                "i.state = 'archived'", "i.source_id = ?",
                multimodel_insights.space_filter_sql(space, "i"),
            ]
            parameters: list[Any] = [source_id]
            if category:
                conditions.append("b.category = ?")
                parameters.append(category)
            if sensitivity:
                conditions.append("a.sensitivity = ?")
                parameters.append(sensitivity)
            if evidence_tag:
                tag_condition, tag_parameters = self.evidence_tag_condition(evidence_tag)
                conditions.append(tag_condition)
                parameters.extend(tag_parameters)
            if conflict:
                conditions.append(sensitivity_fusion.conflict_sql("a"))
            if manual_privacy == "unset":
                conditions.append("mp.tag IS NULL")
            elif manual_privacy:
                if manual_privacy not in catalog.MANUAL_PRIVACY_TAGS:
                    raise ValueError("未知人工隐私标记")
                conditions.append("mp.tag = ?")
                parameters.append(manual_privacy)
            if search:
                escaped = search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                pattern = f"%{escaped}%"
                conditions.append(
                    "(i.original_relative_path LIKE ? ESCAPE '\\' "
                    "OR COALESCE(a.summary, '') LIKE ? ESCAPE '\\' "
                    "OR COALESCE(a.content_type, '') LIKE ? ESCAPE '\\' "
                    "OR COALESCE(a.sensitivity, '') LIKE ? ESCAPE '\\' "
                    "OR EXISTS (SELECT 1 FROM specialized_analysis ss "
                    "WHERE ss.source_id = a.source_id AND ss.sha256 = a.sha256 "
                    "AND (ss.analysis_kind LIKE ? ESCAPE '\\' OR ss.model_id LIKE ? ESCAPE '\\' "
                    "OR COALESCE(ss.rating, '') LIKE ? ESCAPE '\\' "
                    "OR COALESCE(ss.general_tags_json, '') LIKE ? ESCAPE '\\' "
                    "OR COALESCE(ss.character_tags_json, '') LIKE ? ESCAPE '\\' "
                    "OR COALESCE(ss.result_json, '') LIKE ? ESCAPE '\\')))"
                )
                parameters.extend([pattern] * 10)
            where_sql = " AND ".join(conditions)
            base = (
                "FROM archive_items i JOIN archive_batches b ON b.id = i.batch_id "
                "JOIN assets a ON a.source_id = i.source_id AND a.sha256 = i.sha256 "
                "LEFT JOIN manual_privacy_state mp "
                "ON mp.source_id = a.source_id AND mp.sha256 = a.sha256 "
                f"WHERE {where_sql}"
            )
            count_row = connection.execute(
                f"SELECT COUNT(*) FROM (SELECT i.sha256 {base} GROUP BY i.sha256)",
                parameters,
            ).fetchone()
            rows = connection.execute(
                f"""
                SELECT i.sha256, MIN(i.id) AS item_id, MIN(i.batch_id) AS batch_id,
                  MIN(b.category) AS category, MIN(b.name) AS batch_name,
                  MIN(i.original_relative_path) AS relative_path,
                  MIN(a.content_type) AS content_type, MIN(a.sensitivity) AS sensitivity,
                  MIN(a.artwork_presence) AS artwork_presence,
                  MIN(a.size_bytes) AS size_bytes,
                  MIN(mp.tag) AS manual_privacy_tag
                {base}
                GROUP BY i.sha256 ORDER BY relative_path COLLATE NOCASE LIMIT ? OFFSET ?
                """,
                [*parameters, limit, offset],
            ).fetchall()
            specialized = self.specialized_results(
                connection, source_id, [str(row["sha256"]) for row in rows]
            )
            items: list[dict[str, Any]] = []
            for row in rows:
                analyses = specialized.get(str(row["sha256"]), [])
                items.append({
                    "sha256": str(row["sha256"]),
                    "itemId": int(row["item_id"]),
                    "batchId": int(row["batch_id"]),
                    "batchName": str(row["batch_name"]),
                    "category": str(row["category"]),
                    "categoryLabel": archiver.category_label(str(row["category"])),
                    "relativePath": str(row["relative_path"]),
                    "contentType": str(row["content_type"] or "unknown"),
                    "sensitivity": str(row["sensitivity"] or "unknown"),
                    "sizeBytes": int(row["size_bytes"] or 0),
                    "state": "archived",
                    "manualPrivacy": str(row["manual_privacy_tag"] or ""),
                    "projection": self.build_projection(row, analyses),
                })
            return {"total": int(count_row[0]), "offset": offset, "limit": limit, "items": items}
        finally:
            connection.close()

    def list_archive_batches(self) -> dict[str, Any]:
        connection = self.connect()
        try:
            return archiver.list_batches(connection, self.source_identity)
        finally:
            connection.close()

    def archive_batch_detail(self, batch_id: int, *, space: str = "all") -> dict[str, Any]:
        space = multimodel_insights.validate_space(space)
        connection = self.connect()
        try:
            connection.execute("BEGIN")
            result = archiver.batch_detail(connection, self.source_identity, batch_id)
            if space != "all":
                visible_ids = {row[0] for row in connection.execute(
                    f"""SELECT i.id FROM archive_items i WHERE i.batch_id = ?
                        AND {multimodel_insights.space_filter_sql(space, "i")}""",
                    (batch_id,),
                )}
                result["items"] = [item for item in result["items"] if item["itemId"] in visible_ids]
            return result
        finally:
            connection.close()

    def create_archive_batch(
        self, name: Any, sha256_values: Any, archive_root: Any, note: Any, category: Any = "artwork",
    ) -> dict[str, Any]:
        if not isinstance(sha256_values, list):
            raise ValueError("归档请求缺少内容列表")
        connection = self.connect()
        try:
            return archiver.create_batch(
                connection, self.source_identity, str(name or ""),
                [str(value) for value in sha256_values],
                str(archive_root or ""), str(note or ""), str(category or "artwork"),
            )
        finally:
            connection.close()

    def exclude_archive_items(self, batch_id: int, item_ids: Any) -> dict[str, Any]:
        if not isinstance(item_ids, list):
            raise ValueError("剔除请求缺少项目编号")
        connection = self.connect()
        try:
            return archiver.remove_items(connection, self.source_identity, batch_id, item_ids)
        finally:
            connection.close()

    def delete_archive_batch(self, batch_id: int) -> dict[str, Any]:
        connection = self.connect()
        try:
            return archiver.delete_batch(connection, self.source_identity, batch_id)
        finally:
            connection.close()

    @staticmethod
    def build_projection(row: sqlite3.Row, analyses: list[dict[str, Any]]) -> dict[str, Any]:
        """Fuse stored evidence into a versioned sensitivity projection."""
        record: dict[str, Any] = {
            "contentType": row["content_type"],
            "sensitivity": row["sensitivity"],
            "artworkPresence": row["artwork_presence"],
        }
        if "manual_privacy_tag" in row.keys():
            record["manualPrivacy"] = row["manual_privacy_tag"] or ""
        for analysis in analyses:
            if analysis.get("status") != "succeeded":
                continue
            kind = str(analysis.get("analysisKind", ""))
            result = analysis.get("result") or {}
            if kind == "nsfw_image_classifier":
                record["marqo"] = result
            elif kind == "explicit_region_detector":
                record["nudenet"] = result
            elif kind == "wd_tagger":
                record["wdRating"] = str(analysis.get("rating") or result.get("rating") or "")
            elif kind == "text_safety_ocr":
                record["ocr"] = result
        return sensitivity_fusion.project(record)

    def _organization_map(
        self, connection: sqlite3.Connection, source_id: int, sha256_values: list[str],
    ) -> dict[str, dict[str, Any]]:
        if not sha256_values:
            return {}
        result = catalog.query_organization(
            connection, source_id, scope="all", sha256s=sha256_values, limit=200,
        )
        return {item["sha256"]: item for item in result["items"]}

    def _gallery_cards(
        self, connection: sqlite3.Connection, source_id: int, rows: list[sqlite3.Row],
        active_profiles: dict[str, dict[str, Any]],
    ) -> list[dict[str, Any]]:
        shas = [row["card_sha256"] for row in rows]
        specialized = self.specialized_results(connection, source_id, shas)
        organization_map = self._organization_map(connection, source_id, shas)
        live_map: dict[str, str] = {}
        if shas:
            placeholders = ",".join("?" for _ in shas)
            for lp in connection.execute(
                f"SELECT photo_sha256, video_sha256 FROM live_photo_pairs lp "
                f"WHERE source_id = ? AND photo_sha256 IN ({placeholders}) AND {REGULAR_LIVE_VIDEO_SQL}",
                (source_id, *shas),
            ).fetchall():
                live_map[str(lp["photo_sha256"])] = str(lp["video_sha256"])
        items = []
        for row in rows:
            sha = row["card_sha256"]
            analyses = specialized.get(sha, [])
            model = self.standard_from_row(row) if row["content_status"] == "classified" else None
            paths = str(row["paths"] or row["relative_path"]).split(chr(31))
            item = {
                "sha256": sha,
                "paths": paths,
                "status": row["content_status"],
                "classificationError": row["classification_error"] or "",
                "model": model,
                "standard": self.human_standard(row["human_standard_json"], model),
                "reviewStatus": row["human_status"] or "open",
                "reviewRequired": bool(row["review_required"]),
                "contentConfidence": row["content_confidence"],
                "sensitivityConfidence": row["sensitivity_confidence"],
                "classifiedAt": row["classified_at"],
                "lastSeenAt": row["last_seen_at"],
                "takenAt": row["gallery_taken_at"] or "",
                "mtimeNs": row["mtime_ns"],
                "sizeBytes": row["size_bytes"],
                "durationSeconds": row["gallery_duration"],
                "visualRating": ("safe", "mild", "private")[row["gallery_visual_risk"]],
                "ocrPrivacy": bool(row["gallery_ocr_privacy"]),
                "width": row["gallery_width"],
                "height": row["gallery_height"],
                "cameraModel": row["gallery_camera"] or "",
                "sourceApp": row["gallery_app"] or "",
                "hasNote": bool(row["gallery_has_note"]),
                "extension": row["extension"] if row["extension"] is not None else Path(paths[0]).suffix.lower(),
                "liveVideoSha256": live_map.get(sha, ""),
                "analyses": analyses,
                "analysisStates": self.analysis_states(analyses, active_profiles),
                "specialized": self.wd_result(analyses),
                "projection": self.build_projection(row, analyses),
                "manualPrivacy": str(row["manual_privacy_tag"] or ""),
                "organization": organization_map.get(sha),
            }
            item.update(self.artwork_decision_from_row(row))
            items.append(item)
        return items

    def _cards_for_shas(
        self, connection: sqlite3.Connection, source_id: int, shas: list[str], *, active_images: bool = False,
    ) -> dict[str, dict[str, Any]]:
        if not shas:
            return {}
        placeholders = ", ".join("(?)" for _ in shas)
        active_only = "AND a.state = 'active' AND a.media_kind = 'image'"
        include_archived = """AND (a.state = 'active' OR (a.state = 'missing' AND NOT EXISTS (
            SELECT 1 FROM assets active
            WHERE active.source_id = a.source_id AND active.sha256 = a.sha256
              AND active.state = 'active'
        )))"""
        rows = connection.execute(
            f"""
            WITH selected(sha256) AS (VALUES {placeholders}), content AS (
                SELECT ? AS source_id, s.sha256, {self._GALLERY_CONTENT_COLUMNS}
                FROM selected s LEFT JOIN assets a
                  ON a.source_id = ? AND a.sha256 = s.sha256
                  {active_only if active_images else include_archived}
                GROUP BY s.sha256
            )
            {self._GALLERY_CARD_ROWS}
            """,
            [*shas, source_id, source_id],
        ).fetchall()
        cards = self._gallery_cards(connection, source_id, rows, self.active_model_profiles(connection))
        return {item["sha256"]: item for item in cards}

    def semantic_cards(
        self, connection: sqlite3.Connection, source_id: int, matches: list[tuple[str, float]],
        match_sources: dict[str, str] | None = None,
    ) -> list[dict[str, Any]]:
        if not matches:
            return []
        by_sha = self._cards_for_shas(connection, source_id, [sha for sha, _ in matches])
        results = []
        for sha, score in matches:
            card = dict(by_sha[sha], semanticScore=round(score, 4))
            if match_sources and sha in match_sources:
                card["matchSource"] = match_sources[sha]
                if card["matchSource"] == "高清画面" and card["extension"].lower() in clipstral_index.VIDEO_EXTENSIONS:
                    card["matchSource"] = "视频语义"
            results.append(card)
        return results

    def list_spectrum(self, query: dict[str, list[str]]) -> dict[str, Any]:
        def value(key: str, default: str) -> str:
            return query.get(key, [default])[0]

        def choice(key: str, default: str, choices: set[str]) -> str:
            result = value(key, default)
            if result not in choices:
                raise ValueError(f"无效的色谱参数：{key}")
            return result

        def number(key: str, default: str, low: float, high: float) -> float:
            result = float(value(key, default))
            if not low <= result <= high:
                raise ValueError(f"无效的色谱参数：{key}")
            return result

        space = multimodel_insights.rating_space(value("rating", "safe"))
        mode = choice("mode", "rainbow", {"hue", "achromatic", "rainbow"})
        hue = number("hue", "0", 0, 360) % 360
        tolerance = number("tolerance", "20", 5, 60)
        purity = number("minPurity", "0", 0, 1)
        content_type = choice("type", "all", {"all", "photo", "artwork", "screenshot", "no-screenshot"})
        sort = choice("sort", "match", {"match", "purity", "hue"})
        limit = min(max(int(value("limit", "60")), 1), 200)
        scope_key = hashlib.sha256(json.dumps(
            [space, mode, hue, tolerance, purity, content_type, sort],
        ).encode()).hexdigest()
        after = value("cursor", "")
        position: tuple[float, str] | None = None
        if after:
            try:
                if len(after) > 512:
                    raise ValueError()
                signature, key, sha = json.loads(base64.urlsafe_b64decode(after))
                if (signature != scope_key or type(key) not in (int, float)
                        or not math.isfinite(key) or not SHA256_RE.fullmatch(sha)):
                    raise ValueError()
                position = (key, sha)
            except (TypeError, ValueError, OverflowError) as error:
                raise ValueError("此加载位置已失效，请刷新色谱") from error

        result = {"items": [], "total": 0, "indexedCount": 0, "libraryTotal": 0,
                  "limit": limit, "nextCursor": None}
        with closing(self.connect_readonly()) as connection:
            connection.execute("BEGIN")
            source_id = self.find_source_id(connection)
            if source_id is None:
                return result
            active = "source_id = ? AND state = 'active' AND media_kind = 'image'"
            result["libraryTotal"] = connection.execute(
                f"SELECT count(DISTINCT sha256) FROM assets WHERE {active}", (source_id,),
            ).fetchone()[0]
            if not connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'asset_color_spectrum'",
            ).fetchone():
                return result
            result["indexedCount"] = connection.execute(f"""
                SELECT count(*) FROM asset_color_spectrum s WHERE s.source_id = ?
                  AND EXISTS (SELECT 1 FROM assets WHERE {active} AND sha256 = s.sha256)
            """, (source_id, source_id)).fetchone()[0]
            if not result["indexedCount"]:
                return result

            conditions = [multimodel_insights.space_filter_sql(space, "c"), "s.purity_score >= :purity"]
            artwork = "(CASE WHEN ma.decision IS NOT NULL THEN ma.decision = 'artwork' ELSE a.content_type = 'artwork' END)"
            if content_type == "artwork":
                conditions.append(artwork)
            elif content_type in {"photo", "screenshot"}:
                conditions.append(f"a.content_type = :type AND NOT {artwork}")
            elif content_type == "no-screenshot":
                conditions.append(f"(COALESCE(a.content_type, '') <> 'screenshot' OR {artwork})")
            if mode != "rainbow":
                conditions.append("s.is_achromatic = " + ("1" if mode == "achromatic" else "0"))

            distance = "0"
            if mode == "hue":
                connection.create_function("spectrum_distance", 2, color_spectrum.matching_distance, deterministic=True)
                connection.create_function("hue_distance", 2, color_spectrum.hue_distance, deterministic=True)
                distance = ("min(hue_distance(s.dominant_hue_deg, :hue), "
                            "spectrum_distance(s.palette_json, :hue))")
                conditions.append("s.dominant_hue_deg IS NOT NULL")
            rank = {
                "match": "distance" if mode == "hue" else "coalesce(dominant_hue_deg, 361)",
                "purity": "-purity_score",
                "hue": "coalesce(dominant_hue_deg, 361)",
            }[sort]
            rows_where = "WHERE distance <= :tolerance" if mode == "hue" else ""
            ordered_where = "WHERE (sort_key > :key OR (sort_key = :key AND sha256 > :sha))" if position else ""
            # Narrow the gallery to indexed active stills before evaluating rating and type.
            # Use the standard card projection only for the page being returned.
            sql = f"""
                WITH content AS (
                    SELECT a.source_id, a.sha256, {self._GALLERY_CONTENT_COLUMNS}
                    FROM asset_color_spectrum s JOIN assets a
                      ON a.source_id = s.source_id AND a.sha256 = s.sha256
                    WHERE s.source_id = :source AND a.state = 'active' AND a.media_kind = 'image'
                    GROUP BY a.sha256
                ), colors AS MATERIALIZED (
                    SELECT c.sha256, s.palette_json, s.dominant_hue_deg, s.dominant_hex,
                        s.purity_score, s.sample_width, s.sample_height, {distance} AS distance
                    {self._GALLERY_JOINS}
                    JOIN asset_color_spectrum s ON s.source_id = c.source_id AND s.sha256 = c.sha256
                    WHERE {" AND ".join(conditions)}
                ), matched AS MATERIALIZED (
                    SELECT *, {rank} AS sort_key FROM colors {rows_where}
                ), page AS (
                    SELECT * FROM matched {ordered_where} ORDER BY sort_key, sha256 LIMIT :window
                )
                SELECT (SELECT count(*) FROM matched) AS total, page.* FROM (SELECT 1)
                LEFT JOIN page ON 1 = 1 ORDER BY sort_key, sha256
            """
            rows = connection.execute(sql, {
                "source": source_id, "purity": purity, "type": content_type, "hue": hue,
                "tolerance": tolerance, "window": limit + 1,
                "key": position[0] if position else None, "sha": position[-1] if position else None,
            }).fetchall()
            result["total"] = rows[0]["total"]
            if rows[0]["sha256"] is None:
                return result
            page = rows[:limit]
            by_sha = self._cards_for_shas(connection, source_id, [row["sha256"] for row in page], active_images=True)
            cards = []
            for row in page:
                card = by_sha[row["sha256"]]
                if not card["width"] or not card["height"]:
                    card.update(width=row["sample_width"], height=row["sample_height"])
                card.update(dominantHex=row["dominant_hex"], palette=json.loads(row["palette_json"]),
                            purityScore=row["purity_score"], dominantHueDeg=row["dominant_hue_deg"])
                cards.append(card)
            result["items"] = cards
            if len(rows) > limit:
                last = page[-1]
                result["nextCursor"] = base64.urlsafe_b64encode(json.dumps(
                    [scope_key, last["sort_key"], last["sha256"]],
                ).encode()).decode()
        return result

    def list_gallery(
        self, status: str, content_type: str, album: str, search: str,
        sort: str, limit: int, offset: int, analysis_kind: str = "", evidence_tag: str = "",
        analysis_status: str = "all", artwork_presence: str = "", manual_artwork: str = "",
        sha_only: bool = False, conflict: bool = False, manual_privacy: str = "",
        classification: str = "all", hide_unanalyzed: bool = False, has_note: bool = False,
        date_source: str = "metadata", date_year: str = "", date_month: str = "",
        date_day: str = "", date_unknown: bool = False, color: str = "",
        location: str = "", camera: str = "", has_gps: str = "", source_app: str = "",
        nsfw_level: str = "", person_id: str = "", cross_filter: str = "",
        space: str = "all", cursor: str | None = None, *,
        dates: str = "", category: str = "", covers: bool = True,
        matching_shas: bool = False, ranked: dict[str, dict[str, Any]] | None = None,
        ordered_all: bool = False,
        within_dates: tuple[tuple[str, str, str, str, bool], ...] = (),
        ocr_only: bool = False, media_kind: str = "", focus_sha: str = "", album_location: str = "",
        event_shas: list[str] | None = None, sort_ranked: bool = False,
    ) -> dict[str, Any]:
        if status not in {"all", "classified", "pending", "error", "unsupported"}:
            raise ValueError("未知分类状态")
        if classification and classification not in catalog.CLASSIFICATION_SCOPES:
            raise ValueError("未知分类范围")
        if content_type not in {"", "photo", "artwork", "screenshot", "game", "meme", "document", "figure", "mixed", "unknown"}:
            raise ValueError("未知内容类型")
        if media_kind not in {"", "image", "video"}:
            raise ValueError("未知媒体类型")
        if color and color not in catalog.PRIMARY_COLOR_BUCKETS:
            raise ValueError("未知颜色")
        if artwork_presence not in {"", "dominant", "embedded", "absent", "unknown"}:
            raise ValueError("未知绘画存在状态")
        if manual_artwork not in {"", "unset", "artwork", "not_artwork"}:
            raise ValueError("未知人工 artwork 状态")
        if sort not in {"recent", "oldest", "path-asc", "path-desc", "content-desc", "sensitivity-desc", "aesthetic-desc", "sharpness-asc",
                        "taken_desc", "taken_asc", "mtime_desc", "mtime_asc", "aesthetic_desc", "aesthetic_asc", "size_desc", "size_asc"}:
            raise ValueError("未知排序方式")
        if analysis_kind and not re.fullmatch(r"[a-z0-9_]{1,64}", analysis_kind):
            raise ValueError("模型证据筛选无效")
        if analysis_status not in {"all", "current", "not_run", "needs_rerun", "failed"}:
            raise ValueError("模型分析状态筛选无效")
        if analysis_status != "all" and not analysis_kind:
            raise ValueError("请先选择分析模型")
        if evidence_tag and (len(evidence_tag) > 180 or any(ord(character) < 32 for character in evidence_tag)):
            raise ValueError("模型标签筛选无效")
        album = normalize_relative_path(album)
        limit = min(max(limit, 1), 200)
        offset = max(offset, 0)
        if category and category not in catalog.MAIN_CATEGORIES:
            raise ValueError("未知大类")
        if dates not in {"", "taken", "unknown", "mtime"}:
            raise ValueError("未知日期来源")
        connection = self.connect_readonly()
        try:
            connection.execute("BEGIN")
            source_id = self.source_id(connection)
            active_profiles = self.active_model_profiles(connection) if analysis_kind or not (dates or matching_shas) else {}
            conditions = [
                "(NOT EXISTS (SELECT 1 FROM live_photo_pairs lp "
                "WHERE lp.source_id = a.source_id AND lp.video_sha256 = a.sha256) "
                f"OR {multimodel_insights.space_filter_sql('nsfw')})"
            ]
            parameters: list[Any] = [source_id]
            cross_condition, cross_parameters = multimodel_insights.cross_filter_sql(
                cross_filter, source_id, "a",
            )
            if cross_condition:
                conditions.append(cross_condition)
                parameters.extend(cross_parameters)
            conditions.append(multimodel_insights.space_filter_sql(space))
            if focus_sha:
                if not SHA256_RE.fullmatch(focus_sha):
                    raise ValueError("无效的图片定位")
                conditions.append("a.sha256 = ?")
                parameters.append(focus_sha)
            if event_shas is not None:
                conditions.append("a.sha256 IN (SELECT value FROM json_each(?))")
                parameters.append(json.dumps(event_shas))
            if media_kind:
                conditions.append("a.media_kind = ?")
                parameters.append(media_kind)
            if ocr_only:
                conditions.append(multimodel_insights.ocr_privacy_sql("a"))
            if ranked is not None:
                conditions.append("a.sha256 IN (SELECT value FROM json_each(?))")
                parameters.append(json.dumps(list(ranked)))
            if category:
                conditions.append(
                    "EXISTS (SELECT 1 FROM (" + catalog.ORGANIZATION_PROJECTION_SQL + ") q "
                    "WHERE q.source_id = a.source_id AND q.sha256 = a.sha256 AND q.category = ?)"
                )
                parameters.extend([source_id, source_id, category])
            if classification and classification != "all":
                conditions.append(catalog.classification_scope_condition(classification, "a"))
            if hide_unanalyzed:
                conditions.append(catalog.analyzed_or_unsupported_condition("c", "a"))
            if has_note:
                conditions.append(
                    "EXISTS (SELECT 1 FROM memory_notes mn WHERE mn.source_id = a.source_id "
                    "AND mn.sha256 = a.sha256 AND mn.note <> '')"
                )
            if color:
                conditions.append(
                    "EXISTS (SELECT 1 FROM asset_colors ac WHERE ac.source_id = a.source_id "
                    "AND ac.sha256 = a.sha256 AND ac.primary_color = ?)"
                )
                parameters.append(color)
            for selected_location in dict.fromkeys(filter(None, (album_location, location))):
                escaped_loc = selected_location.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                loc_prefix = f"{escaped_loc} · %"
                conditions.append(
                    "EXISTS (SELECT 1 FROM asset_metadata am WHERE am.source_id = a.source_id "
                    "AND am.sha256 = a.sha256 AND ("
                    "am.location_label = ? OR COALESCE(am.location_label, '') LIKE ? ESCAPE '\\' "
                    "OR am.country_name = ? OR am.admin1 = ? OR am.city = ?))"
                )
                parameters.extend([selected_location, loc_prefix, selected_location, selected_location, selected_location])
            if camera:
                conditions.append(
                    "EXISTS (SELECT 1 FROM asset_metadata am WHERE am.source_id = a.source_id "
                    "AND am.sha256 = a.sha256 AND am.camera_model = ?)"
                )
                parameters.append(camera)
            if source_app:
                conditions.append(
                    "EXISTS (SELECT 1 FROM asset_metadata am WHERE am.source_id = a.source_id "
                    "AND am.sha256 = a.sha256 AND am.source_app = ?)"
                )
                parameters.append(source_app)
            if has_gps == "1":
                conditions.append(
                    "EXISTS (SELECT 1 FROM asset_metadata am WHERE am.source_id = a.source_id "
                    "AND am.sha256 = a.sha256 AND am.gps_lat IS NOT NULL AND am.gps_lon IS NOT NULL)"
                )
            elif has_gps == "0":
                conditions.append(
                    "NOT EXISTS (SELECT 1 FROM asset_metadata am WHERE am.source_id = a.source_id "
                    "AND am.sha256 = a.sha256 AND am.gps_lat IS NOT NULL AND am.gps_lon IS NOT NULL)"
                )
            if nsfw_level:
                nsfw_sql = catalog.nsfw_level_condition(nsfw_level, "a")
                if nsfw_sql:
                    conditions.append(nsfw_sql)
            person_assets = ""
            if person_id:
                if not re.fullmatch(r"[0-9]{1,18}", person_id):
                    raise ValueError("人物编号无效")
                # Restrict the input to the gallery aggregates using the cluster index.
                person_assets = """AND sha256 IN (
                    SELECT sha256 FROM face_detections WHERE source_id = ? AND cluster_id = ?
                )"""
                parameters[1:1] = [source_id, int(person_id)]
            for basis, year, month, day, unknown in (
                (date_source, date_year, date_month, date_day, date_unknown), *within_dates,
            ):
                if basis not in {"metadata", "file-mtime"}:
                    raise ValueError("未知日期来源")
                if year and not re.fullmatch(r"[0-9]{4}", year):
                    raise ValueError("日期年份无效")
                if month and not re.fullmatch(r"(0[1-9]|1[0-2])", month):
                    raise ValueError("日期月份无效")
                if day and not re.fullmatch(r"(0[1-9]|[12][0-9]|3[01])", day):
                    raise ValueError("日期日无效")
                valid = self._valid_taken_at("am_sort")
                if unknown:
                    conditions.append("0 = 1" if basis == "file-mtime" else f"NOT ({valid})")
                elif year:
                    if basis == "file-mtime":
                        stamp = "strftime('%Y-%m-%d', a.mtime_ns / 1000000000, 'unixepoch')"
                    else:
                        stamp = "am_sort.taken_at"
                        conditions.append(valid)
                    for start, length, value in ((1, 4, year), (6, 2, month), (9, 2, day)):
                        if value:
                            conditions.append(f"substr({stamp}, {start}, {length}) = ?")
                            parameters.append(value)
            if status != "all":
                conditions.append("c.content_status = ?")
                parameters.append(status)
            if content_type:
                effective_artwork = (
                    "CASE WHEN ma.decision IS NOT NULL THEN ma.decision = 'artwork' "
                    "ELSE a.content_type = 'artwork' END"
                )
                if content_type == "artwork":
                    conditions.append(f"({effective_artwork})")
                else:
                    conditions.append(f"a.content_type = ? AND NOT ({effective_artwork})")
                    parameters.append(content_type)
            if artwork_presence:
                conditions.append("a.artwork_presence = ?")
                parameters.append(artwork_presence)
            if manual_artwork == "unset":
                conditions.append("ma.decision IS NULL")
            elif manual_artwork:
                conditions.append("ma.decision = ?")
                parameters.append(manual_artwork)
            if manual_privacy == "unset":
                conditions.append("mp.tag IS NULL")
            elif manual_privacy:
                if manual_privacy not in catalog.MANUAL_PRIVACY_TAGS:
                    raise ValueError("未知人工隐私标记")
                conditions.append("mp.tag = ?")
                parameters.append(manual_privacy)
            if album:
                escaped_album = album.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                conditions.append(
                    "EXISTS (SELECT 1 FROM assets ap WHERE ap.source_id = a.source_id AND ap.sha256 = a.sha256 "
                    "AND ap.state = 'active' AND (ap.relative_path = ? OR ap.relative_path LIKE ? ESCAPE '\\'))"
                )
                parameters.extend([album, escaped_album + "/%"])
            for token in _split_search_tokens(search):
                escaped_search = token.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                pattern = f"%{escaped_search}%"
                conditions.append(
                    "(COALESCE(a.summary, '') LIKE ? ESCAPE '\\' "
                    "OR COALESCE(a.content_type, '') LIKE ? ESCAPE '\\' "
                    "OR COALESCE(a.capture_type, '') LIKE ? ESCAPE '\\' "
                    "OR COALESCE(a.visual_medium, '') LIKE ? ESCAPE '\\' "
                    "OR COALESCE(a.artwork_presence, '') LIKE ? ESCAPE '\\' "
                    "OR COALESCE(a.purpose_tags_json, '') LIKE ? ESCAPE '\\' "
                    "OR COALESCE(a.subject_tags_json, '') LIKE ? ESCAPE '\\' "
                    "OR COALESCE(a.scene_tags_json, '') LIKE ? ESCAPE '\\' "
                    "OR EXISTS (SELECT 1 FROM assets sp WHERE sp.source_id = a.source_id "
                    "AND sp.sha256 = a.sha256 AND sp.state = 'active' "
                    "AND sp.relative_path LIKE ? ESCAPE '\\') "
                    "OR EXISTS (SELECT 1 FROM specialized_analysis ss "
                    "WHERE ss.source_id = a.source_id AND ss.sha256 = a.sha256 "
                    "AND (ss.analysis_kind LIKE ? ESCAPE '\\' OR ss.model_id LIKE ? ESCAPE '\\' "
                    "OR COALESCE(ss.rating, '') LIKE ? ESCAPE '\\' "
                    "OR COALESCE(ss.general_tags_json, '') LIKE ? ESCAPE '\\' "
                    "OR COALESCE(ss.character_tags_json, '') LIKE ? ESCAPE '\\' "
                    "OR COALESCE(CASE WHEN ss.analysis_kind = 'vlm_safety_arbiter' THEN json_remove(ss.result_json, '$.reason') ELSE ss.result_json END, '') LIKE ? ESCAPE '\\')) "
                    "OR EXISTS (SELECT 1 FROM memory_notes mn "
                    "WHERE mn.source_id = a.source_id AND mn.sha256 = a.sha256 "
                    "AND mn.note <> '' AND mn.note LIKE ? ESCAPE '\\') "
                    "OR EXISTS (SELECT 1 FROM asset_metadata am "
                    "WHERE am.source_id = a.source_id AND am.sha256 = a.sha256 "
                    "AND (COALESCE(am.taken_at, '') LIKE ? ESCAPE '\\' "
                    "OR COALESCE(am.location_label, '') LIKE ? ESCAPE '\\' "
                    "OR COALESCE(am.country_name, '') LIKE ? ESCAPE '\\' "
                    "OR COALESCE(am.admin1, '') LIKE ? ESCAPE '\\' "
                    "OR COALESCE(am.city, '') LIKE ? ESCAPE '\\' "
                    "OR COALESCE(am.camera_model, '') LIKE ? ESCAPE '\\' "
                    "OR COALESCE(am.lens_model, '') LIKE ? ESCAPE '\\' "
                    "OR COALESCE(am.source_app, '') LIKE ? ESCAPE '\\')) "
                    "OR EXISTS (SELECT 1 FROM asset_ocr_text ao "
                    "WHERE ao.source_id = a.source_id AND ao.sha256 = a.sha256 "
                    "AND ao.full_text LIKE ? ESCAPE '\\'))"
                )
                parameters.extend([pattern] * 25)
            if analysis_kind and analysis_status != "all":
                profile = active_profiles.get(analysis_kind)
                if profile:
                    exact = (
                        "SELECT 1 FROM specialized_analysis sk WHERE sk.source_id = a.source_id "
                        "AND sk.sha256 = a.sha256 AND sk.analysis_kind = ? "
                        "AND sk.model_id = ? AND sk.model_revision = ? "
                        "AND sk.preprocessing_version = ? AND sk.result_schema_version = ?"
                    )
                    exact_parameters = [
                        analysis_kind, profile["modelId"], profile["modelRevision"],
                        profile["preprocessingVersion"], profile["resultSchemaVersion"],
                    ]
                    if analysis_status == "current":
                        conditions.append(f"EXISTS ({exact} AND sk.status = 'succeeded')")
                        parameters.extend(exact_parameters)
                    elif analysis_status == "failed":
                        conditions.append(f"EXISTS ({exact} AND sk.status = 'error')")
                        parameters.extend(exact_parameters)
                    elif analysis_status == "not_run":
                        conditions.append(
                            "NOT EXISTS (SELECT 1 FROM specialized_analysis sk WHERE "
                            "sk.source_id = a.source_id AND sk.sha256 = a.sha256 "
                            "AND sk.analysis_kind = ?)"
                        )
                        parameters.append(analysis_kind)
                    else:
                        conditions.append(
                            f"NOT EXISTS ({exact}) AND EXISTS (SELECT 1 FROM specialized_analysis old "
                            "WHERE old.source_id = a.source_id AND old.sha256 = a.sha256 "
                            "AND old.analysis_kind = ?)"
                        )
                        parameters.extend([*exact_parameters, analysis_kind])
                elif analysis_status in {"current", "not_run", "failed"}:
                    status_value = "succeeded" if analysis_status == "current" else "error"
                    predicate = "NOT EXISTS" if analysis_status == "not_run" else "EXISTS"
                    conditions.append(
                        f"{predicate} (SELECT 1 FROM specialized_analysis sk WHERE sk.source_id = a.source_id "
                        "AND sk.sha256 = a.sha256 AND sk.analysis_kind = ?"
                        + ("" if analysis_status == "not_run" else " AND sk.status = ?") + ")"
                    )
                    parameters.append(analysis_kind)
                    if analysis_status != "not_run":
                        parameters.append(status_value)
                else:
                    conditions.append("0 = 1")
            if evidence_tag:
                tag_condition, tag_parameters = self.evidence_tag_condition(evidence_tag)
                conditions.append(tag_condition)
                parameters.extend(tag_parameters)
            if conflict:
                conditions.append(sensitivity_fusion.conflict_sql("a"))
            where_sql = " AND ".join(conditions)
            # Share the representative asset and all filters across cards, counts and dates.
            scope_sql = f"""
                WITH content AS (
                    SELECT source_id, sha256, {self._GALLERY_CONTENT_COLUMNS}
                    FROM assets WHERE source_id = ? AND state = 'active' {person_assets} GROUP BY sha256
                )
            """
            matched_sql = self._GALLERY_JOINS + " WHERE " + where_sql
            if dates:
                return self._gallery_dates(connection, source_id, dates, covers, scope_sql, matched_sql, parameters)
            taken = f"CASE WHEN {self._valid_taken_at('am_sort')} THEN am_sort.taken_at END"
            aesthetic = (
                "COALESCE((SELECT CAST(json_extract(sa_q.result_json, '$.aestheticScore') AS REAL) "
                "FROM specialized_analysis sa_q WHERE sa_q.source_id = a.source_id AND sa_q.sha256 = a.sha256 "
                "AND sa_q.analysis_kind = 'aesthetic_quality' AND sa_q.status = 'succeeded' "
                "ORDER BY sa_q.analyzed_at DESC, sa_q.id DESC LIMIT 1), -1)"
            )
            legacy_date = (
                "COALESCE(NULLIF(am_sort.taken_at, ''), "
                "strftime('%Y-%m-%dT%H:%M:%S', a.mtime_ns / 1000000000, 'unixepoch'), '')"
            )
            sort_key, direction = {
                "recent": (legacy_date, "DESC"),
                "oldest": (legacy_date, "ASC"),
                "taken_desc": (f"COALESCE({taken}, '')", "DESC"),
                "taken_asc": (f"COALESCE({taken}, '~')", "ASC"),
                "mtime_desc": ("a.mtime_ns", "DESC"),
                "mtime_asc": ("a.mtime_ns", "ASC"),
                "size_desc": ("a.size_bytes", "DESC"),
                "size_asc": ("a.size_bytes", "ASC"),
                "path-asc": ("lower(a.relative_path)", "ASC"),
                "path-desc": ("lower(a.relative_path)", "DESC"),
                "content-desc": ("COALESCE(a.content_confidence, -1)", "DESC"),
                "sensitivity-desc": ("COALESCE(a.sensitivity_confidence, -1)", "DESC"),
                "aesthetic_desc": (aesthetic, "DESC"),
                "aesthetic_asc": (aesthetic, "ASC"),
                "aesthetic-desc": (aesthetic, "DESC"),
                "sharpness-asc": (
                    "COALESCE((SELECT CAST(json_extract(sa_q.result_json, '$.sharpnessScore') AS REAL) "
                    "FROM specialized_analysis sa_q WHERE sa_q.source_id = a.source_id AND sa_q.sha256 = a.sha256 "
                    "AND sa_q.analysis_kind = 'aesthetic_quality' AND sa_q.status = 'succeeded' "
                    "ORDER BY sa_q.analyzed_at DESC, sa_q.id DESC LIMIT 1), 999)", "ASC"
                ),
            }[sort]
            order_by = f"{sort_key} {direction}, a.sha256 ASC"
            if matching_shas or ranked is not None:
                ordered_matches = [row[0] for row in connection.execute(
                    scope_sql + "SELECT a.sha256 " + matched_sql + (f" ORDER BY {order_by}" if sort_ranked else ""), parameters,
                )]
                if matching_shas:
                    return {"sha256s": set(ordered_matches)}
                if sort_ranked:
                    ordered = [ranked[sha] for sha in ordered_matches]
                else:
                    matched = set(ordered_matches)
                    ordered = [item for sha, item in ranked.items() if sha in matched]
                if ordered_all:
                    return {"sha256s": [item["sha256"] for item in ordered]}
                if sha_only:
                    return {"sha256s": [item["sha256"] for item in ordered], "cappedAt": 200}
                return {"total": len(ordered), "offset": offset, "limit": limit,
                        "items": ordered[offset:offset + limit],
                        "nextOffset": offset + limit if offset + limit < len(ordered) else None}

            page_where = where_sql
            page_parameters = list(parameters)
            scope_key = hashlib.sha256(json.dumps([sort, where_sql, parameters]).encode()).hexdigest()
            if cursor is not None:
                offset = 0
                if cursor:
                    try:
                        if len(cursor) > 4096:
                            raise ValueError()
                        signature, key, sha = json.loads(base64.urlsafe_b64decode(cursor))
                        if signature != scope_key or type(key) not in (int, float, str) or not re.fullmatch(r"[0-9a-f]{64}", sha):
                            raise ValueError()
                    except (TypeError, ValueError) as error:
                        raise ValueError("此加载位置已失效，请刷新图库") from error
                    comparison = "<" if direction == "DESC" else ">"
                    page_where += f" AND ({sort_key} {comparison} ? OR ({sort_key} = ? AND a.sha256 > ?))"
                    page_parameters.extend([key, key, sha])
            if ordered_all:
                return {"sha256s": [str(row[0]) for row in connection.execute(
                    scope_sql + "SELECT a.sha256 " + matched_sql + f" ORDER BY {order_by}", parameters,
                )]}
            if sha_only:
                rows = connection.execute(
                    scope_sql + "SELECT a.sha256 " + matched_sql + f" ORDER BY {order_by} LIMIT 200",
                    parameters,
                )
                return {"sha256s": [str(row["sha256"]) for row in rows], "cappedAt": 200}
            count_row = connection.execute(scope_sql + "SELECT COUNT(*) " + matched_sql, parameters).fetchone()
            card_sql = self._GALLERY_CARD_ROWS.replace("SELECT a.*", f"SELECT {sort_key} AS gallery_sort_key, a.*", 1)
            rows = connection.execute(
                scope_sql + card_sql + f" WHERE {page_where} ORDER BY {order_by} LIMIT ? OFFSET ?",
                [*page_parameters, limit + 1, offset],
            ).fetchall()
            next_cursor = None
            if len(rows) > limit:
                rows = rows[:limit]
                last = rows[-1]
                next_cursor = base64.urlsafe_b64encode(json.dumps(
                    [scope_key, last["gallery_sort_key"], last["card_sha256"]]
                ).encode()).decode()
            items = self._gallery_cards(connection, source_id, rows, active_profiles)
            return {"total": int(count_row[0]), "offset": offset, "limit": limit,
                    "items": items, "nextCursor": next_cursor}
        finally:
            connection.close()

    def _gallery_dates(
        self, connection: sqlite3.Connection, source_id: int, dates: str, covers: bool,
        scope_sql: str, matched_sql: str, parameters: list[Any],
    ) -> dict[str, Any]:
        valid = self._valid_taken_at("am_sort")
        taken = f"CASE WHEN {valid} THEN substr(am_sort.taken_at, 1, 7) END"
        month = (
            "strftime('%Y-%m', a.mtime_ns / 1000000000, 'unixepoch')" if dates == "mtime"
            else "NULL" if dates == "unknown" else taken
        )
        # Do not select a cover from the private space, including when browsing 全部.
        safe = f"CASE WHEN {multimodel_insights.space_filter_sql('sfw')} THEN a.sha256 END" if covers else "NULL"
        grouped = connection.execute(
            scope_sql + f"""SELECT {month} AS month, COUNT(*) AS count,
                SUM(CASE WHEN {valid} THEN 0 ELSE 1 END) AS unknown_count,
                GROUP_CONCAT({safe}) AS candidates """ + matched_sql
            + (f" AND NOT ({valid})" if dates == "unknown" else "")
            + " GROUP BY month ORDER BY month DESC",
            parameters,
        ).fetchall()
        candidates = {row["month"] or "unknown": row["candidates"].split(",")
                      for row in grouped if row["candidates"]}
        ranks = catalog.best_cover_ranks(connection, source_id, candidates) if candidates else {}
        months, years = [], {}
        unknown = sum(row["unknown_count"] for row in grouped)
        for row in grouped:
            if not row["month"]:
                continue
            year, month_number = row["month"].split("-")
            entry = {"year": year, "month": month_number, "count": row["count"]}
            if covers:
                cover = ranks.get(row["month"])
                entry.update(yearMonth=row["month"], coverSha256=cover[-1] if cover and not cover[0] else "")
            months.append(entry)
            years[year] = years.get(year, 0) + row["count"]
        unknown_cover = ranks.get("unknown") if dates != "mtime" else None
        return {
            "source": "file-mtime" if dates == "mtime" else "metadata",
            "timeBasis": dates,
            "years": [{"year": year, "count": count} for year, count in years.items()],
            "months": months,
            "unknown": unknown,
            "unknownCoverSha256": unknown_cover[-1] if unknown_cover and not unknown_cover[0] else "",
            "resultCount": sum(row["count"] for row in grouped),
            "notes": ["按文件修改时间统计。" if dates == "mtime" else "按拍摄日期统计，缺少有效日期的内容单列。"],
        }

    def list_dates(
        self, source: str = "metadata", album: str = "", classification: str = "all",
        hide_unanalyzed: bool = False, category: str = "", space: str = "all",
        **filters: Any,
    ) -> dict[str, Any]:
        """Date overview through the gallery scope, including legacy album callers."""
        bases = {"metadata": "taken", "file-mtime": "mtime", "taken": "taken", "mtime": "mtime", "unknown": "unknown"}
        if source not in bases:
            raise ValueError("未知日期来源")
        report = self.list_gallery(
            filters.pop("status", "all"), filters.pop("content_type", ""), album,
            filters.pop("search", ""), filters.pop("sort", "taken_desc"), 1, 0,
            classification=classification, hide_unanalyzed=hide_unanalyzed, category=category,
            space=space, dates=bases[source], covers=filters.pop("covers", source not in {"metadata", "file-mtime"}),
            **filters,
        )
        return dict(report, scope={"album": album, "classification": classification,
                                   "hideUnanalyzed": hide_unanalyzed, "category": category})

    def _duplicate_cards(
        self, connection: sqlite3.Connection, source_id: int, shas: list[str], *, semantic: bool = False,
    ) -> dict[str, dict[str, Any]]:
        if not shas:
            return {}
        scope = catalog.scope_condition("all")
        quality_columns = ""
        if semantic:
            sensitive = multimodel_insights.space_filter_sql("nsfw", "a")
            quality_columns = f""",
                (q.is_sensitive OR {sensitive}) AS is_sensitive,
                (SELECT json_object(
                     'sharpnessScore', CAST(json_extract(sa.result_json, '$.sharpnessScore') AS REAL),
                     'aestheticScore', CAST(json_extract(sa.result_json, '$.aestheticScore') AS REAL)
                 ) FROM specialized_analysis sa
                 WHERE sa.source_id = a.source_id AND sa.sha256 = a.sha256
                   AND sa.analysis_kind = 'aesthetic_quality' AND sa.status = 'succeeded'
                   AND json_valid(sa.result_json)
                 ORDER BY sa.analyzed_at DESC, sa.id DESC LIMIT 1) AS quality"""
        # Look up each requested hash directly, even when SQLite favors the source index.
        rows = connection.execute(
            f"""WITH organization AS ({catalog.ORGANIZATION_PROJECTION_SQL})
                SELECT a.sha256, a.relative_path, a.size_bytes, a.extension, a.sensitivity,
                       m.width, m.height, m.taken_at, q.category, q.has_active,
                       mp.tag AS manual_privacy {quality_columns}
                FROM json_each(?) requested
                JOIN organization q ON q.sha256 = requested.value
                JOIN assets a INDEXED BY assets_sha256_idx
                  ON a.source_id = q.source_id AND a.sha256 = q.sha256
                LEFT JOIN asset_metadata m ON m.source_id = a.source_id AND m.sha256 = a.sha256
                LEFT JOIN manual_privacy_state mp ON mp.source_id = a.source_id AND mp.sha256 = a.sha256
                WHERE {scope}
                ORDER BY a.sha256, a.state <> 'active', a.relative_path""",
            (source_id, source_id, json.dumps(shas)),
        )
        items = {}
        for row in rows:
            sha = row["sha256"]
            if sha not in items:
                category = row["category"]
                items[sha] = {
                    "sha256": sha, "relativePath": row["relative_path"], "paths": [],
                    "width": row["width"], "height": row["height"],
                    "sizeBytes": row["size_bytes"], "extension": row["extension"],
                    "takenAt": row["taken_at"], "category": category,
                    "categoryLabel": catalog.MAIN_CATEGORY_LABELS[category],
                    "archived": not row["has_active"],
                    "sensitivity": row["sensitivity"] or "normal",
                    "manualPrivacy": row["manual_privacy"] or "",
                }
                if semantic:
                    quality = json.loads(row["quality"] or "{}")
                    items[sha].update(
                        isSensitive=bool(row["is_sensitive"]),
                        sharpnessScore=quality.get("sharpnessScore"),
                        aestheticScore=quality.get("aestheticScore"),
                    )
            items[sha]["paths"].append(row["relative_path"])
        return items

    def list_duplicates(
        self, max_distance: int = 6, limit: int = 50, offset: int = 0, *, space: str = "all",
    ) -> dict[str, Any]:
        max_distance = min(16, max(0, max_distance))
        limit = min(200, max(1, limit))
        offset = max(0, offset)
        scope = catalog.scope_condition("all")
        connection = self.connect_readonly()
        try:
            connection.execute("BEGIN")
            source_id = self.source_id(connection)
            evidence = {
                row["sha256"]: row
                for row in connection.execute(
                    f"""WITH organization AS ({catalog.ORGANIZATION_PROJECTION_SQL})
                        SELECT p.sha256, p.hash_hex, q.category, q.content_type,
                               m.width, m.height, o.full_text, o.text_len, e.dim, e.vector_f16
                        FROM perceptual_hashes p
                        JOIN organization q ON q.source_id = p.source_id AND q.sha256 = p.sha256
                        LEFT JOIN asset_metadata m ON m.source_id = p.source_id AND m.sha256 = p.sha256
                        LEFT JOIN asset_ocr_text o ON o.source_id = p.source_id AND o.sha256 = p.sha256
                        LEFT JOIN asset_embeddings e ON e.source_id = p.source_id AND e.sha256 = p.sha256
                                                    AND e.model_id = ?
                        WHERE p.source_id = ? AND p.algorithm = ?
                          AND {multimodel_insights.space_filter_sql(space, "p")}
                          AND EXISTS (SELECT 1 FROM assets a
                                      WHERE a.source_id = p.source_id AND a.sha256 = p.sha256
                                        AND {scope})""",
                    (source_id, source_id, semantic_index.DEFAULT_MODEL_ID, source_id, perceptual_hash.ALGORITHM),
                )
            }
            hashes = {sha: int(row["hash_hex"], 16) for sha, row in evidence.items()}
            groups = _verified_duplicate_groups(hashes, evidence, max_distance)
            page = groups[offset:offset + limit]
            items = self._duplicate_cards(connection, source_id, [sha for group in page for sha in group])
        finally:
            connection.close()

        result = []
        for group_number, members in enumerate(page, start=offset + 1):
            recommended = min(members, key=lambda sha: (
                -(items[sha]["width"] or 0) * (items[sha]["height"] or 0),
                -items[sha]["sizeBytes"], sha,
            ))
            first_hash = hashes[members[0]]
            values = {hashes[sha] for sha in members}
            diameter = max(
                ((left ^ right).bit_count() for left, right in combinations(values, 2)), default=0,
            )
            result.append({
                "groupId": f"dup-{group_number}", "count": len(members), "maxDistance": diameter,
                "recommendedSha": recommended,
                "items": [
                    {**items[sha], "isRecommended": sha == recommended,
                     "distanceFromFirst": (hashes[sha] ^ first_hash).bit_count()}
                    for sha in members
                ],
            })
        return {
            "totalGroups": len(groups), "totalItems": sum(map(len, groups)),
            "hashedAssets": len(hashes), "maxDistance": max_distance, "groups": result,
        }

    def list_semantic_duplicates(
        self, limit: int = 50, offset: int = 0, *, min_similarity: str | float = 0.94, space: str = "sfw",
    ) -> dict[str, Any]:
        try:
            threshold = float(min_similarity)
        except (TypeError, ValueError):
            raise ValueError("相似度必须是数字") from None
        if not math.isfinite(threshold):
            raise ValueError("相似度必须是数字")
        threshold = min(0.995, max(0.85, threshold))
        limit = min(80, max(1, limit))
        offset = max(0, offset)
        with closing(self.connect_readonly()) as connection:
            connection.execute("BEGIN")
            source_id = self.source_id(connection)
            model_id = clipstral_index.MODEL_ID
            allowed_shas = semantic_index.searchable_asset_shas(
                connection, source_id, model_id=model_id, space=space,
                video_extensions=clipstral_index.VIDEO_EXTENSIONS,
            )
            groups = semantic_index.find_semantic_duplicate_groups(
                connection, source_id, model_id, allowed_shas=allowed_shas, min_similarity=threshold,
            )
            page = groups[offset:offset + limit]
            items = self._duplicate_cards(
                connection, source_id, [sha for group in page for sha in group["shas"]], semantic=True,
            )

        def keep_rank(item: dict) -> tuple:
            return (
                -(item["width"] or 0) * (item["height"] or 0), -item["sizeBytes"],
                -(item["sharpnessScore"] or 0), -(item["aestheticScore"] or 0), item["sha256"],
            )

        result = []
        for group in page:
            cards = [items[sha] for sha in group["shas"]]
            recommended = min(cards, key=keep_rank)["sha256"]
            result.append({
                "groupId": group["groupId"], "count": len(cards),
                "maxSimilarity": round(group["maxSimilarity"], 4),
                "minSimilarity": round(group["minSimilarity"], 4),
                "recommendedSha": recommended,
                "items": [{**card, "isRecommended": card["sha256"] == recommended} for card in cards],
            })
        return {
            "mode": "semantic", "minSimilarity": threshold, "indexedAssets": len(allowed_shas),
            "totalGroups": len(groups), "totalItems": sum(len(group["shas"]) for group in groups),
            "groups": result,
        }

    def list_events(self, space: str = "all") -> dict[str, Any]:
        connection = self.connect_readonly()
        try:
            connection.execute("BEGIN")
            source_id = self.source_id(connection)
            return {
                "events": events_and_value.detect_trips_and_events(connection, source_id, space=space),
                "personalValue": events_and_value.personal_value_summary(connection, source_id, space=space),
            }
        finally:
            connection.close()

    def list_people(self, space: str = "all", *, active_only: bool = False, include_illustrated: bool = False) -> dict[str, Any]:
        space = multimodel_insights.validate_space(space)
        connection = self.connect_readonly()
        try:
            source_id = self.find_source_id(connection)
            exists = connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='face_clusters'"
            ).fetchone()
            if source_id is None or not exists:
                return {"clusters": [], "totalFaces": 0}
            trash_history = connection.execute("""
                SELECT 1 FROM sqlite_master WHERE name='trash_items'
            """).fetchone() and connection.execute("""
                SELECT 1 FROM trash_items WHERE source_id=? AND state IN ('trashed','emptying','emptied')
                LIMIT 1
            """, (source_id,)).fetchone()
            if active_only or self.sub_scope or space != "all" or trash_history:
                rows, total_faces = self._people_in_space(connection, source_id, space)
            else:
                rows, total_faces = self._people_all(connection, source_id)
            illustrated = sum(bool(row["is_illustrated"]) for row in rows) if active_only else 0
            return {
                "totalFaces": total_faces,
                **({"illustratedClusterCount": illustrated} if active_only else {}),
                "clusters": [
                    {
                        "id": int(r["id"]),
                        "name": str(r["name"]),
                        "isNamed": bool(r["is_named"]),
                        "faceCount": int(r["face_count"]),
                        "photoCount": int(r["photo_count"]),
                        "isPinned": bool(r["is_pinned"]),
                        "isHidden": bool(r["is_hidden"]),
                        "coverUrl": f"/faces/{r['crop_relpath']}" if r["crop_relpath"] else "",
                        "coverSha256": str(r["cover_sha256"] or ""),
                        **({"isIllustrated": bool(r["is_illustrated"])} if active_only else {}),
                    }
                    for r in rows if r["id"] is not None
                    and (not active_only or include_illustrated or not r["is_illustrated"])
                ],
            }
        finally:
            connection.close()

    @staticmethod
    def _people_all(connection: sqlite3.Connection, source_id: int) -> tuple[list[sqlite3.Row], int]:
        rows = connection.execute(
            """
            SELECT fc.id, fc.name, fc.is_named, fc.face_count, fc.cover_face_id,
                   fc.is_pinned, fc.is_hidden, fd.crop_relpath, fd.sha256 AS cover_sha256,
                   COALESCE(photos.photo_count, 0) AS photo_count
            FROM face_clusters fc
            LEFT JOIN face_detections fd ON fd.id = fc.cover_face_id
            LEFT JOIN (
                SELECT cluster_id, COUNT(DISTINCT sha256) AS photo_count
                FROM face_detections WHERE source_id = :source_id AND cluster_id IS NOT NULL
                GROUP BY cluster_id
            ) photos ON photos.cluster_id = fc.id
            WHERE fc.source_id = :source_id
            ORDER BY fc.is_pinned DESC, photo_count DESC, fc.id ASC
            """,
            {"source_id": source_id},
        ).fetchall()
        total_faces = int(connection.execute(
            "SELECT COUNT(*) FROM face_detections WHERE source_id = ?", (source_id,)
        ).fetchone()[0])
        return rows, total_faces

    @staticmethod
    def _people_in_space(
        connection: sqlite3.Connection, source_id: int, space: str,
    ) -> tuple[list[sqlite3.Row], int]:
        predicate = multimodel_insights.space_filter_sql(space, "a")
        rows = connection.execute(
            f"""
            WITH detected_content AS (
                SELECT DISTINCT source_id, sha256 FROM face_detections WHERE source_id = :source_id
            ), photos AS MATERIALIZED (
                SELECT a.sha256 FROM detected_content a WHERE {predicate} AND EXISTS (
                    SELECT 1 FROM assets active WHERE active.source_id = a.source_id
                      AND active.sha256 = a.sha256 AND active.state = 'active'
                )
            ), photo_signals AS MATERIALIZED (
                SELECT p.sha256, CASE
                    WHEN o.category IN ('artwork','game','anime') THEN 1
                    WHEN o.category = 'photo' THEN 0
                    WHEN EXISTS (SELECT 1 FROM assets a WHERE a.source_id=:source_id AND a.sha256=p.sha256
                              AND a.state='active' AND a.classification_status='classified'
                              AND a.content_type IN ('artwork','game','anime')) THEN 1
                    WHEN EXISTS (SELECT 1 FROM assets a WHERE a.source_id=:source_id AND a.sha256=p.sha256
                              AND a.state='active' AND (a.content_type='photo' OR a.real_person='present')) THEN 0
                    WHEN EXISTS (
                        SELECT 1 FROM specialized_analysis sa
                        JOIN json_each(CASE WHEN json_valid(sa.general_tags_json) THEN sa.general_tags_json END) tag
                        WHERE sa.source_id=:source_id AND sa.sha256=p.sha256
                          AND sa.analysis_kind='wd_tagger' AND sa.status='succeeded'
                          AND CASE WHEN tag.type='object' THEN json_extract(tag.value, '$.name') END IN (
                            'anime','anime_style','manga','comic','monochrome_comic','illustration',
                            'traditional_media','watercolor_(medium)','sketch','2d'
                          )
                          AND CASE WHEN tag.type='object' THEN CAST(json_extract(tag.value, '$.score') AS REAL) END>=0.65
                    ) THEN 1 ELSE 0 END AS is_illustrated
                FROM photos p LEFT JOIN organization_state o ON o.source_id=:source_id AND o.sha256=p.sha256
            ), faces AS MATERIALIZED (
                SELECT fd.id, fd.cluster_id, fd.sha256, fd.crop_relpath, p.is_illustrated
                FROM photo_signals p JOIN face_detections fd ON fd.source_id = :source_id AND fd.sha256 = p.sha256
            ), clusters AS (
                SELECT fd.cluster_id, COUNT(*) AS face_count, COUNT(DISTINCT fd.sha256) AS photo_count,
                       MIN(fd.is_illustrated) AS is_illustrated,
                       COALESCE(MAX(CASE WHEN fd.id = fc.cover_face_id THEN fd.id END),
                                MIN(CASE WHEN fd.crop_relpath <> '' THEN fd.id END), MIN(fd.id)) AS cover_id
                FROM faces fd JOIN face_clusters fc ON fc.id = fd.cluster_id AND fc.source_id = :source_id
                GROUP BY fd.cluster_id
            )
            SELECT fc.id, fc.name, fc.is_named, fc.is_pinned, fc.is_hidden, c.photo_count, c.face_count,
                   fd.crop_relpath, fd.sha256 AS cover_sha256, totals.total_faces, c.is_illustrated
            FROM (SELECT COUNT(*) AS total_faces FROM faces) totals
            LEFT JOIN clusters c ON 1 = 1
            LEFT JOIN face_clusters fc ON fc.id = c.cluster_id
            LEFT JOIN face_detections fd ON fd.id = c.cover_id
            ORDER BY fc.is_pinned DESC, c.photo_count DESC, fc.id ASC
            """,
            {"source_id": source_id},
        ).fetchall()
        return rows, int(rows[0]["total_faces"])

    def set_person_preference(self, cluster_id: int, action: str, body: dict[str, Any]) -> dict[str, Any]:
        column, field, response_key = {
            "pin": ("is_pinned", "pinned", "isPinned"),
            "hide": ("is_hidden", "hidden", "isHidden"),
        }[action]
        value = body.get(field)
        if type(value) is not bool:
            raise ValueError("请选择开启或关闭")
        with closing(self.connect()) as connection, connection:
            catalog.ensure_face_cluster_preferences(connection)
            if not connection.execute("PRAGMA table_info(face_clusters)").fetchone():
                raise FileNotFoundError("人物分组不存在")
            result = connection.execute(
                f"UPDATE face_clusters SET {column} = ?, updated_at = ? WHERE id = ? AND source_id = ?",
                (int(value), utc_now(), cluster_id, self.find_source_id(connection)),
            )
            if result.rowcount == 0:
                raise FileNotFoundError("人物分组不存在")
        return {"id": cluster_id, response_key: value}

    def rename_person(self, cluster_id: int, name: str) -> dict[str, Any]:
        clean = str(name or "").strip()
        if not clean or len(clean) > 48:
            raise ValueError("人物名称需为 1–48 个字符")
        connection = self.connect()
        try:
            source_id = self.source_id(connection)
            cur = connection.execute(
                "UPDATE face_clusters SET name = ?, is_named = 1, updated_at = ? WHERE id = ? AND source_id = ?",
                (clean, catalog.utc_now(), int(cluster_id), source_id),
            )
            if cur.rowcount == 0:
                raise FileNotFoundError("人物分组不存在")
            connection.commit()
            return {"id": int(cluster_id), "name": clean, "isNamed": True}
        finally:
            connection.close()

    def insights(self, space: str = "all") -> dict[str, Any]:
        """Summarize live content once per SHA using the catalog organization rules."""
        scope = catalog.organization_scope_condition("all")
        library = f"""WITH library AS (
            SELECT q.source_id, q.sha256, q.has_active, q.content_status, q.category, q.status,
                   q.relative_path
            FROM ({catalog.ORGANIZATION_PROJECTION_SQL}) q
            WHERE {scope} AND {multimodel_insights.space_filter_sql(space, "q")}
        )"""
        video_extensions = (
            ".mov", ".mp4", ".m4v", ".avi", ".mkv", ".webm", ".wmv", ".flv",
            ".3gp", ".3g2", ".mts", ".m2ts", ".mpg", ".mpeg", ".ogv", ".ts",
        )
        video_placeholders = ",".join("?" for _ in video_extensions)
        connection = self.connect_readonly()
        try:
            source_id = self.source_id(connection)
            source_params = (source_id, source_id)
            categories = connection.execute(
                f"""{library}
                SELECT q.category, COUNT(*) AS totalAssets, SUM(q.has_active) AS activeAssets,
                       COUNT(*) - SUM(q.has_active) AS archivedAssets,
                       SUM(q.content_status = 'classified' OR EXISTS (
                           SELECT 1 FROM specialized_analysis s WHERE s.source_id = q.source_id
                             AND s.sha256 = q.sha256 AND s.status = 'succeeded'
                       )) AS analyzedAssets,
                       SUM(q.status = 'done') AS categorizedAssets,
                       SUM(q.status <> 'done') AS uncategorizedAssets,
                       COUNT(n.sha256) AS notedAssets, COUNT(p.sha256) AS hashedAssets,
                       SUM(LOWER(a.extension) IN ({video_placeholders})) AS videoAssets,
                       SUM(a.size_bytes) AS totalSizeBytes,
                       SUM(gm.gps_lat IS NOT NULL AND gm.gps_lon IS NOT NULL) AS gpsAssets
                FROM library q
                JOIN assets a ON a.source_id = q.source_id AND a.relative_path = q.relative_path
                LEFT JOIN memory_notes n ON n.source_id = q.source_id AND n.sha256 = q.sha256 AND TRIM(COALESCE(n.note, '')) <> ''
                LEFT JOIN perceptual_hashes p ON p.source_id = q.source_id AND p.sha256 = q.sha256
                                             AND p.algorithm = ?
                LEFT JOIN asset_metadata gm ON gm.source_id = q.source_id AND gm.sha256 = q.sha256
                GROUP BY q.category ORDER BY q.category""",
                (*source_params, *video_extensions, perceptual_hash.ALGORITHM),
            ).fetchall()
            years = connection.execute(
                f"""{library}
                SELECT CASE WHEN {self._valid_taken_at("m")} THEN substr(m.taken_at, 1, 4) END AS year,
                       COUNT(*) AS count
                FROM library q LEFT JOIN asset_metadata m
                  ON m.source_id = q.source_id AND m.sha256 = q.sha256
                GROUP BY year ORDER BY year""",
                source_params,
            ).fetchall()
            formats = connection.execute(
                f"""{library}, ranked_formats AS (
                    SELECT LOWER(a.extension) AS extension, COUNT(*) AS count,
                           SUM(a.size_bytes) AS sizeBytes,
                           ROW_NUMBER() OVER (ORDER BY COUNT(*) DESC, LOWER(a.extension)) AS rank
                    FROM library q
                    JOIN assets a ON a.source_id = q.source_id AND a.relative_path = q.relative_path
                    GROUP BY LOWER(a.extension)
                )
                SELECT CASE WHEN rank > 8 THEN '其他' ELSE extension END AS extension,
                       SUM(count) AS count, SUM(sizeBytes) AS sizeBytes
                FROM ranked_formats GROUP BY MIN(rank, 9) ORDER BY MIN(rank)""",
                source_params,
            ).fetchall()
            location_rows = connection.execute(
                f"""{library}, place_rows AS (
                SELECT CASE
                           WHEN TRIM(COALESCE(m.country_name, '')) <> ''
                            AND TRIM(COALESCE(m.admin1, '')) <> ''
                            AND m.admin1 <> m.country_name
                           THEN m.country_name || ' · ' || m.admin1
                           ELSE m.location_label
                       END AS primaryLabel,
                       COALESCE(m.country_name, '') AS secondaryLabel,
                       COUNT(*) AS count
                FROM library q
                JOIN asset_metadata m ON m.source_id = q.source_id AND m.sha256 = q.sha256
                WHERE TRIM(COALESCE(m.location_label, '')) <> ''
                GROUP BY primaryLabel
                ORDER BY count DESC, primaryLabel ASC LIMIT 12
                ), camera_rows AS (
                SELECT m.camera_model AS primaryLabel,
                       COALESCE(m.camera_make, '') AS secondaryLabel,
                       COUNT(*) AS count
                FROM library q
                JOIN asset_metadata m ON m.source_id = q.source_id AND m.sha256 = q.sha256
                WHERE TRIM(COALESCE(m.camera_model, '')) <> ''
                GROUP BY m.camera_model
                ORDER BY count DESC, primaryLabel ASC LIMIT 10
                )
                SELECT 'place' AS kind, primaryLabel, secondaryLabel, count FROM place_rows
                UNION ALL
                SELECT 'camera' AS kind, primaryLabel, secondaryLabel, count FROM camera_rows""",
                source_params,
            ).fetchall()
            top_places = [
                {"locationLabel": row["primaryLabel"], "countryName": row["secondaryLabel"], "count": row["count"]}
                for row in location_rows if row["kind"] == "place"
            ]
            top_cameras = [
                {"cameraModel": row["primaryLabel"], "cameraMake": row["secondaryLabel"], "count": row["count"]}
                for row in location_rows if row["kind"] == "camera"
            ]
            nsfw_rows = connection.execute(
                f"""{library}, marqo AS (
                    SELECT q.sha256, q.category,
                           CAST(json_extract(sa.result_json, '$.nsfwScore') AS REAL) AS nsfw_score
                    FROM library q
                    LEFT JOIN specialized_analysis sa
                      ON sa.source_id = q.source_id AND sa.sha256 = q.sha256
                     AND sa.analysis_kind = 'nsfw_image_classifier' AND sa.status = 'succeeded'
                )
                SELECT category, COUNT(nsfw_score) AS scored,
                       SUM(CASE WHEN nsfw_score IS NULL THEN 1 ELSE 0 END) AS unscored,
                       SUM(CASE WHEN nsfw_score < 0.20 THEN 1 ELSE 0 END) AS tier_safe,
                       SUM(CASE WHEN nsfw_score >= 0.20 AND nsfw_score < 0.50 THEN 1 ELSE 0 END) AS tier_low,
                       SUM(CASE WHEN nsfw_score >= 0.50 AND nsfw_score < 0.75 THEN 1 ELSE 0 END) AS tier_suggestive,
                       SUM(CASE WHEN nsfw_score >= 0.75 AND nsfw_score < 0.90 THEN 1 ELSE 0 END) AS tier_moderate,
                       SUM(CASE WHEN nsfw_score >= 0.90 THEN 1 ELSE 0 END) AS tier_explicit,
                       SUM(CASE WHEN nsfw_score >= 0.50 THEN 1 ELSE 0 END) AS nsfw_count
                FROM marqo GROUP BY category ORDER BY nsfw_count DESC, category""",
                source_params,
            ).fetchall()
            nsfw_row = {
                key: sum(int(row[key] or 0) for row in nsfw_rows)
                for key in ("scored", "unscored", "tier_safe", "tier_low", "tier_suggestive", "tier_moderate", "tier_explicit")
            }
            nsfw_by_cat = [
                {"category": row["category"], "count": int(row["nsfw_count"] or 0)}
                for row in nsfw_rows if int(row["nsfw_count"] or 0) > 0
            ]
            personal_value = events_and_value.personal_value_summary(connection, source_id, space=space)
            multimodel = multimodel_insights.build_multimodel_insights(connection, source_id, space=space)
        finally:
            connection.close()

        totals = {
            key: sum(row[key] for row in categories)
            for key in (
                "totalAssets", "activeAssets", "archivedAssets", "analyzedAssets", "categorizedAssets",
                "uncategorizedAssets", "notedAssets", "hashedAssets", "videoAssets", "totalSizeBytes",
            )
        }
        gps_count = sum(int(row["gpsAssets"] or 0) for row in categories)
        scored = int(nsfw_row["scored"] or 0) if nsfw_row else 0
        unscored = int(nsfw_row["unscored"] or 0) if nsfw_row else 0
        t_safe = int(nsfw_row["tier_safe"] or 0) if nsfw_row else 0
        t_low = int(nsfw_row["tier_low"] or 0) if nsfw_row else 0
        t_sug = int(nsfw_row["tier_suggestive"] or 0) if nsfw_row else 0
        t_mod = int(nsfw_row["tier_moderate"] or 0) if nsfw_row else 0
        t_exp = int(nsfw_row["tier_explicit"] or 0) if nsfw_row else 0
        sfw_count = t_safe + t_low
        nsfw_count = t_sug + t_mod + t_exp
        denom = max(scored, 1)
        nsfw_stats = {
            "scoredCount": scored,
            "unscoredCount": unscored,
            "sfwCount": sfw_count,
            "nsfwCount": nsfw_count,
            "sfwRatioPct": round(sfw_count * 100.0 / denom, 1) if scored else 0.0,
            "nsfwRatioPct": round(nsfw_count * 100.0 / denom, 1) if scored else 0.0,
            "tiers": [
                {"key": "safe", "label": "安全 SFW", "range": "< 0.20", "group": "sfw", "count": t_safe, "percent": round(t_safe * 100.0 / denom, 1) if scored else 0.0},
                {"key": "low", "label": "轻度临界", "range": "0.20–0.50", "group": "sfw", "count": t_low, "percent": round(t_low * 100.0 / denom, 1) if scored else 0.0},
                {"key": "suggestive", "label": "疑似 / 性感", "range": "0.50–0.75", "group": "nsfw", "count": t_sug, "percent": round(t_sug * 100.0 / denom, 1) if scored else 0.0},
                {"key": "moderate", "label": "明确 NSFW", "range": "0.75–0.90", "group": "nsfw", "count": t_mod, "percent": round(t_mod * 100.0 / denom, 1) if scored else 0.0},
                {"key": "explicit", "label": "高置信显性", "range": "≥ 0.90", "group": "nsfw", "count": t_exp, "percent": round(t_exp * 100.0 / denom, 1) if scored else 0.0},
            ],
            "byCategory": [
                {"category": row["category"], "label": catalog.MAIN_CATEGORY_LABELS.get(row["category"], row["category"]), "count": int(row["count"])}
                for row in nsfw_by_cat
            ],
        }
        return {
            **totals,
            "gpsCount": int(gps_count),
            "nsfwStats": nsfw_stats,
            "personalValue": personal_value,
            "multimodel": multimodel,
            "byCategory": [
                {"category": row["category"], "label": catalog.MAIN_CATEGORY_LABELS[row["category"]],
                 "count": row["totalAssets"]}
                for row in categories
            ],
            "byYear": [dict(row) for row in years if row["year"] is not None],
            "unknownDateCount": sum(row["count"] for row in years if row["year"] is None),
            "byFormat": [dict(row) for row in formats],
            "topPlaces": [dict(row) for row in top_places],
            "topCameras": [dict(row) for row in top_cameras],
        }

    def list_places(self, space: str = "all") -> dict[str, Any]:
        """Aggregate offline-geocoded shooting locations and camera models with privacy-safe covers."""
        library = """WITH library AS (
            SELECT sha256 FROM assets WHERE source_id = :source AND state = 'active'
            UNION
            SELECT ai.sha256 FROM archive_items ai
            WHERE ai.source_id = :source AND ai.state = 'archived'
              AND EXISTS (
                  SELECT 1 FROM assets a INDEXED BY assets_sha256_idx
                  WHERE a.source_id = ai.source_id AND a.sha256 = ai.sha256
              )
        )"""
        space_condition = multimodel_insights.space_filter_sql(space, "q")
        library += f""", scoped_library AS (
            SELECT q.sha256 FROM (SELECT :source AS source_id, sha256 FROM library) q
            WHERE {space_condition}
        )"""
        connection = self.connect_readonly()
        try:
            connection.execute("BEGIN")
            source_id = self.source_id(connection)
            source_params = {"source": source_id}
            rows = connection.execute(
                f"""{library}
                SELECT m.location_label AS locationLabel,
                       COALESCE(m.country_code, '') AS countryCode,
                       COALESCE(m.country_name, '') AS countryName,
                       COALESCE(m.admin1, '') AS admin1,
                       COALESCE(m.city, '') AS city,
                       COUNT(*) AS count,
                       MIN(CASE WHEN {self._valid_taken_at("m")} THEN substr(m.taken_at, 1, 10) END) AS minDate,
                       MAX(CASE WHEN {self._valid_taken_at("m")} THEN substr(m.taken_at, 1, 10) END) AS maxDate,
                       AVG(m.gps_lat) AS lat,
                       AVG(m.gps_lon) AS lon,
                       GROUP_CONCAT(q.sha256) AS coverCandidates
                FROM scoped_library q
                JOIN asset_metadata m ON m.source_id = :source AND m.sha256 = q.sha256
                WHERE TRIM(COALESCE(m.location_label, '')) <> ''
                GROUP BY m.location_label
                ORDER BY count DESC, m.location_label ASC""",
                source_params,
            ).fetchall()
            ranks = catalog.best_cover_ranks(
                connection, source_id, {
                    row["locationLabel"]: row["coverCandidates"].split(",") for row in rows
                },
            )
            facets = connection.execute(
                f"""{library}, metadata AS MATERIALIZED (
                    SELECT m.camera_model, m.camera_make, m.source_app, m.gps_lat, m.gps_lon
                    FROM scoped_library q
                    JOIN asset_metadata m ON m.source_id = :source AND m.sha256 = q.sha256
                ), cameras AS (
                    SELECT camera_model AS value, COALESCE(camera_make, '') AS make, COUNT(*) AS count
                    FROM metadata WHERE TRIM(COALESCE(camera_model, '')) <> ''
                    GROUP BY camera_model ORDER BY count DESC, value LIMIT 30
                ), apps AS (
                    SELECT source_app AS value, COUNT(*) AS count
                    FROM metadata WHERE TRIM(COALESCE(source_app, '')) <> ''
                    GROUP BY source_app ORDER BY count DESC, value LIMIT 30
                )
                SELECT 'camera' AS kind, value, make, count FROM cameras
                UNION ALL
                SELECT 'app', value, '', count FROM apps
                UNION ALL
                SELECT 'gps', '', '', COUNT(*) FROM metadata WHERE gps_lat IS NOT NULL AND gps_lon IS NOT NULL
                ORDER BY kind, count DESC, value""",
                source_params,
            ).fetchall()
        finally:
            connection.close()
        country_ranks: dict[str, catalog.CoverRank] = {}
        region_ranks: dict[tuple[str, str], catalog.CoverRank] = {}
        ranked_places = []
        for row in rows:
            rank = ranks[row["locationLabel"]]
            country = (row["countryName"] or row["locationLabel"]).strip()
            admin1 = row["admin1"].strip()
            region = admin1 if admin1 and admin1 != country else (row["city"].strip() or country)
            region_key = (country, region)
            country_ranks[country] = min(country_ranks.get(country, rank), rank)
            region_ranks[region_key] = min(region_ranks.get(region_key, rank), rank)
            ranked_places.append((row, rank, region_key))
        places = [
            {
                "locationLabel": row["locationLabel"],
                "countryCode": row["countryCode"],
                "countryName": row["countryName"],
                "admin1": row["admin1"],
                "city": row["city"],
                "count": int(row["count"]),
                "minDate": row["minDate"] or "",
                "maxDate": row["maxDate"] or "",
                "lat": round(float(row["lat"]), 4) if row["lat"] is not None else None,
                "lon": round(float(row["lon"]), 4) if row["lon"] is not None else None,
                **catalog.cover_fields(rank),
                "countryCover": catalog.cover_fields(country_ranks[region_key[0]]),
                "regionCover": catalog.cover_fields(region_ranks[region_key]),
            }
            for row, rank, region_key in ranked_places[:200]
        ]
        return {
            "gpsCount": next(row["count"] for row in facets if row["kind"] == "gps"),
            "places": places,
            "cameras": [
                {"cameraModel": row["value"], "cameraMake": row["make"], "count": row["count"]}
                for row in facets if row["kind"] == "camera"
            ],
            "sourceApps": [
                {"sourceApp": row["value"], "count": row["count"]} for row in facets if row["kind"] == "app"
            ],
        }

    def _similar_details(
        self, connection: sqlite3.Connection, source_id: int, shas: list[str],
    ) -> dict[str, dict[str, Any]]:
        """Batch-load paths/date/size/hash for a bounded set of SHAs.

        Called only for the target and the already-selected candidate page, so
        the common case never runs a per-row path subquery over the whole
        library.
        """
        unique: list[str] = []
        for sha in shas:
            if sha and sha not in unique:
                unique.append(sha)
        if not unique:
            return {}
        placeholders = ",".join("?" for _ in unique)
        rows = connection.execute(
            f"""SELECT a.sha256 AS sha256, a.relative_path AS relative_path,
                       a.size_bytes AS size_bytes, a.mtime_ns AS mtime_ns,
                       a.extension AS extension, am.taken_at AS taken_at,
                       p.hash_hex AS hash_hex
                  FROM assets a
                  LEFT JOIN asset_metadata am
                    ON am.source_id = a.source_id AND am.sha256 = a.sha256
                  LEFT JOIN perceptual_hashes p
                    ON p.source_id = a.source_id AND p.sha256 = a.sha256 AND p.algorithm = ?
                 WHERE a.source_id = ? AND a.sha256 IN ({placeholders}) AND a.state = 'active'
                 ORDER BY a.sha256, a.relative_path""",
            [perceptual_hash.ALGORITHM, source_id, *unique],
        ).fetchall()
        details: dict[str, dict[str, Any]] = {}
        sensitivity = catalog.cover_candidate_ranks(connection, source_id, unique)
        for row in rows:
            sha = str(row["sha256"])
            entry = details.setdefault(sha, {
                "sha256": sha, "paths": [], "isSensitive": sensitivity[sha][0], "sizeBytes": int(row["size_bytes"]),
                "mtimeNs": int(row["mtime_ns"]), "extension": str(row["extension"] or ""),
                "takenAt": None, "hash": str(row["hash_hex"] or ""),
            })
            entry["paths"].append(str(row["relative_path"]))
            taken = str(row["taken_at"] or "").strip()
            if len(taken) >= 4 and taken[:4].isdigit():
                entry["takenAt"] = taken
        return details

    def list_similar(
        self, sha256: str, album: str = "", classification: str = "all",
        hide_unanalyzed: bool = False, max_distance: int = 6, limit: int = 12,
        offset: int = 0, scan_budget: int = SIMILAR_SCAN_BUDGET, *, space: str = "all",
    ) -> dict[str, Any]:
        """Read-only perceptual-hash candidates for one content SHA.

        Uses only already-stored hashes: it never starts a model or hashes
        originals.  SHA-identical paths are reported separately from
        perceptually similar (different SHA) candidates, and the distance is a
        candidate ranking, never a "correctness" score.

        The comparison is a *bounded* scan: at most ``scan_budget`` scoped
        hashes are compared in one query, and only the returned page loads its
        paths, capture date and size (one batch query).  When the scoped set is
        larger than the budget the response sets ``scanTruncated`` so a huge
        library never turns into an unbounded O(N) request.
        """
        if not SHA256_RE.fullmatch(sha256):
            raise ValueError("无效的 SHA-256")
        if max_distance < 0 or max_distance > 16:
            raise ValueError("相似阈值无效")
        limit = min(max(int(limit), 1), 50)
        offset = max(int(offset), 0)
        scan_budget = min(max(int(scan_budget), 1), 50000)
        album = normalize_relative_path(album)
        if classification and classification not in catalog.CLASSIFICATION_SCOPES:
            raise ValueError("未知分类范围")
        scope = {"album": album, "classification": classification,
                 "hideUnanalyzed": hide_unanalyzed}
        score_note = (
            "分数为感知哈希距离，仅用于候选排序，不代表正确率；SHA 完全相同与感知相似分开显示。"
        )
        connection = self.connect()
        try:
            source_id = self.source_id(connection)
            target = connection.execute(
                "SELECT hash_hex FROM perceptual_hashes WHERE source_id = ? AND sha256 = ? "
                "AND algorithm = ?",
                (source_id, sha256, perceptual_hash.ALGORITHM),
            ).fetchone()
            target_paths = [
                str(row["relative_path"]) for row in connection.execute(
                    "SELECT relative_path FROM assets WHERE source_id = ? AND sha256 = ? "
                    "AND state = 'active' ORDER BY relative_path",
                    (source_id, sha256),
                ).fetchall()
            ]
            identical = [{"sha256": sha256, "path": path} for path in target_paths[1:]]
            target_detail = self._similar_details(connection, source_id, [sha256]).get(
                sha256, {
                    "sha256": sha256, "paths": target_paths, "sizeBytes": None,
                    "mtimeNs": None, "extension": "", "takenAt": None, "hash": "",
                },
            )
            if target is None:
                return {
                    "ready": False, "algorithm": perceptual_hash.ALGORITHM,
                    "sha256": sha256, "paths": target_paths, "target": target_detail,
                    "reason": "该内容尚未生成感知哈希；请先运行 hash-scan（不自动启动模型）。",
                    "identical": identical, "candidates": [], "missingHash": 0,
                    "candidateTotal": 0, "offset": offset, "limit": limit,
                    "scanned": 0, "scanBudget": scan_budget, "scanTruncated": False,
                    "scoreNote": score_note, "scope": scope,
                    "performanceNote": "只读取已存储的感知哈希；目标缺哈希时仅返回相同内容的路径，不启动模型、不重新哈希原图。",
                }
            content = (
                "SELECT sha256, COALESCE("
                "MIN(CASE WHEN classification_status = 'classified' THEN id END), "
                "MIN(CASE WHEN classification_status = 'error' THEN id END), "
                "MIN(CASE WHEN classifier_supported = 1 THEN id END), MIN(id)) AS asset_id, "
                "CASE WHEN SUM(classification_status = 'classified') > 0 THEN 'classified' "
                "WHEN SUM(classification_status = 'error') > 0 THEN 'error' "
                "WHEN SUM(classifier_supported = 1) > 0 THEN 'pending' ELSE 'unsupported' END "
                "AS content_status "
                "FROM assets WHERE source_id = ? AND state = 'active' GROUP BY sha256"
            )
            scope_conditions = ["a.media_kind = 'image'", multimodel_insights.space_filter_sql(space)]
            scope_parameters: list[Any] = []
            if classification and classification != "all":
                scope_conditions.append(catalog.classification_scope_condition(classification, "a"))
            if hide_unanalyzed:
                scope_conditions.append(catalog.analyzed_or_unsupported_condition("c", "a"))
            if album:
                escaped = album.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                scope_conditions.append(
                    "EXISTS (SELECT 1 FROM assets ap WHERE ap.source_id = a.source_id "
                    "AND ap.sha256 = a.sha256 AND ap.state = 'active' "
                    "AND (ap.relative_path = ? OR ap.relative_path LIKE ? ESCAPE '\\'))"
                )
                scope_parameters.extend([album, escaped + "/%"])
            scope_sql = (" AND " + " AND ".join(scope_conditions)) if scope_conditions else ""
            scan_rows = connection.execute(
                f"""WITH content AS ({content})
                    SELECT p.sha256 AS sha256, p.hash_hex AS hash_hex
                      FROM perceptual_hashes p
                      JOIN content c ON c.sha256 = p.sha256
                      JOIN assets a ON a.id = c.asset_id
                     WHERE p.source_id = ? AND p.algorithm = ? AND p.sha256 <> ?
                       {scope_sql}
                     ORDER BY p.sha256 LIMIT ?""",
                [source_id, source_id, perceptual_hash.ALGORITHM, sha256,
                 *scope_parameters, scan_budget + 1],
            ).fetchall()
            scan_truncated = len(scan_rows) > scan_budget
            scan_rows = scan_rows[:scan_budget]
            missing = int(connection.execute(
                f"""WITH content AS ({content})
                    SELECT COUNT(*) FROM content c JOIN assets a ON a.id = c.asset_id
                    LEFT JOIN perceptual_hashes p
                      ON p.source_id = a.source_id AND p.sha256 = a.sha256 AND p.algorithm = ?
                    WHERE p.sha256 IS NULL{scope_sql}""",
                [source_id, perceptual_hash.ALGORITHM, *scope_parameters],
            ).fetchone()[0])
            target_value = int(str(target["hash_hex"]), 16)
            matched: list[dict[str, Any]] = []
            for row in scan_rows:
                value = int(str(row["hash_hex"]), 16)
                distance = (value ^ target_value).bit_count()
                if distance <= max_distance:
                    matched.append({"sha256": str(row["sha256"]), "distance": distance})
            matched.sort(key=lambda item: (item["distance"], item["sha256"]))
            candidate_total = len(matched)
            page = matched[offset:offset + limit]
            details = self._similar_details(
                connection, source_id, [item["sha256"] for item in page],
            )
            candidates: list[dict[str, Any]] = []
            for item in page:
                detail = details.get(item["sha256"], {})
                candidates.append({
                    "sha256": item["sha256"], "distance": item["distance"],
                    "hash": detail.get("hash", ""),
                    "paths": detail.get("paths", []),
                    "takenAt": detail.get("takenAt"),
                    "sizeBytes": detail.get("sizeBytes"),
                    "extension": detail.get("extension", ""),
                })
            performance_note = (
                "只读取已存储的感知哈希：单次有界扫描至多 {budget} 个范围内哈希，"
                "仅对返回候选批量读取路径/日期/尺寸；不启动模型、不重新哈希原图。"
            ).format(budget=scan_budget)
            if scan_truncated:
                performance_note += " 当前范围哈希数超过扫描预算，结果是最佳近似而非全量精确最近邻。"
            return {
                "ready": True,
                "algorithm": perceptual_hash.ALGORITHM,
                "sha256": sha256,
                "hash": str(target["hash_hex"]),
                "paths": target_paths,
                "target": target_detail,
                "maxDistance": max_distance,
                "identical": identical,
                "candidates": candidates,
                "candidateTotal": candidate_total,
                "missingHash": missing,
                "offset": offset,
                "limit": limit,
                "scanned": len(scan_rows),
                "scanBudget": scan_budget,
                "scanTruncated": scan_truncated,
                "scoreNote": score_note,
                "performanceNote": performance_note,
                "scope": scope,
            }
        finally:
            connection.close()

    def _detail_people(self, connection: sqlite3.Connection, source_id: int, sha: str) -> list[dict[str, Any]]:
        if connection.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE type = 'table' AND name IN ('face_detections', 'face_clusters')"
        ).fetchone()[0] != 2:
            return []
        return [{
            "id": row["id"], "name": row["name"],
            "coverUrl": f"/faces/{row['crop']}" if row["crop"] else "",
        } for row in connection.execute(
            """SELECT c.id, c.name, MIN(NULLIF(f.crop_relpath, '')) AS crop
                 FROM face_detections f JOIN face_clusters c
                   ON c.id = f.cluster_id AND c.source_id = f.source_id
                WHERE f.source_id = ? AND f.sha256 = ? AND COALESCE(c.is_hidden, 0) = 0
                GROUP BY c.id, c.name ORDER BY c.is_named DESC, c.id""",
            (source_id, sha),
        )]

    def preview_in_scope(self, sha256: str, space: str) -> bool:
        """Check the catalog scope before serving a file from the shared cache."""
        predicate = multimodel_insights.space_filter_sql(space, "a")
        with closing(self.connect_readonly()) as connection:
            source_id = self.find_source_id(connection)
            return connection.execute(
                f"SELECT 1 FROM assets a WHERE a.source_id = ? AND a.sha256 = ? "
                f"AND a.state <> 'trashed' AND {predicate} LIMIT 1",
                (source_id, sha256),
            ).fetchone() is not None

    def get_gallery_item(self, sha256: str, space: str = "all", *, v2_detail: bool = False) -> dict[str, Any]:
        """Return one content record with every current model result."""
        if not SHA256_RE.fullmatch(sha256):
            raise ValueError("无效的 SHA-256")
        space_condition = multimodel_insights.space_filter_sql(space)
        connection = self.connect()
        try:
            source_id = self.source_id(connection)
            row = connection.execute(
                f"""
                WITH content AS (
                  SELECT COALESCE(
                    MIN(CASE WHEN classification_status = 'classified' THEN id END),
                    MIN(CASE WHEN classification_status = 'error' THEN id END),
                    MIN(CASE WHEN classifier_supported = 1 THEN id END), MIN(id)
                  ) AS asset_id,
                  CASE
                    WHEN SUM(classification_status = 'classified') > 0 THEN 'classified'
                    WHEN SUM(classification_status = 'error') > 0 THEN 'error'
                    WHEN SUM(classifier_supported = 1) > 0 THEN 'pending'
                    ELSE 'unsupported'
                  END AS content_status
                  FROM assets WHERE source_id = ? AND sha256 = ? AND state <> 'trashed'
                )
                SELECT a.*, c.content_status, r.status AS human_status,
                  {multimodel_insights.visual_risk_sql("a")} AS gallery_visual_risk,
                  {multimodel_insights.ocr_privacy_sql("a")} AS gallery_ocr_privacy,
                  r.standard_json AS human_standard_json, r.note AS human_note,
                  r.updated_at AS human_updated_at,
                  ma.decision AS manual_artwork_decision,
                  ma.basis AS manual_artwork_basis,
                  ma.definition_version AS manual_artwork_definition_version,
                  ma.source_model AS manual_artwork_source_model,
                  ma.source_model_version AS manual_artwork_source_model_version,
                  ma.updated_at AS manual_artwork_updated_at,
                  mp.tag AS manual_privacy_tag,
                  (SELECT GROUP_CONCAT(p.relative_path, char(31)) FROM assets p
                   WHERE p.source_id = a.source_id AND p.sha256 = a.sha256 AND p.state = 'active') AS paths
                FROM content c JOIN assets a ON a.id = c.asset_id
                LEFT JOIN review_state r ON r.source_id = a.source_id AND r.sha256 = a.sha256
                LEFT JOIN manual_artwork_state ma
                  ON ma.source_id = a.source_id AND ma.sha256 = a.sha256
                LEFT JOIN manual_privacy_state mp
                  ON mp.source_id = a.source_id AND mp.sha256 = a.sha256
                WHERE {space_condition}
                """,
                (source_id, sha256),
            ).fetchone()
            if row is None:
                raise FileNotFoundError(sha256)
            analyses = self.specialized_results(connection, source_id, [sha256]).get(sha256, [])
            active_profiles = self.active_model_profiles(connection)
            metadata_row = connection.execute(
                "SELECT * FROM asset_metadata WHERE source_id = ? AND sha256 = ?",
                (source_id, sha256),
            ).fetchone()
            live_row = connection.execute(
                f"SELECT video_sha256 FROM live_photo_pairs lp WHERE source_id = ? AND photo_sha256 = ? "
                f"AND {REGULAR_LIVE_VIDEO_SQL}",
                (source_id, sha256),
            ).fetchone()
            archive_row = connection.execute(
                """SELECT i.batch_id, i.state, i.original_relative_path,
                          b.name AS batch_name, b.category AS batch_category
                   FROM archive_items i JOIN archive_batches b ON b.id = i.batch_id
                   WHERE i.source_id = ? AND i.sha256 = ? ORDER BY i.id DESC LIMIT 1""",
                (source_id, sha256),
            ).fetchone()
            model = self.standard_from_row(row) if row["content_status"] == "classified" else None
            standard = self.human_standard(row["human_standard_json"], model)
            result = {
                "sha256": sha256,
                "visualRating": ("safe", "mild", "private")[row["gallery_visual_risk"]],
                "ocrPrivacy": bool(row["gallery_ocr_privacy"]),
                "paths": str(row["paths"] or row["relative_path"]).split(chr(31)),
                "status": row["content_status"],
                "classificationError": row["classification_error"] or "",
                "model": model,
                "standard": standard,
                "reviewStatus": row["human_status"] or "open",
                "reviewNote": row["human_note"] or "",
                "reviewRequired": bool(row["review_required"]),
                "reviewReasons": self.review_reasons(row) if model else [],
                "contentConfidence": row["content_confidence"],
                "sensitivityConfidence": row["sensitivity_confidence"],
                "classifiedAt": row["classified_at"],
                "lastSeenAt": row["last_seen_at"],
                "extension": row["extension"],
                "fileSize": row["size_bytes"],
                "mtimeNs": row["mtime_ns"],
                "liveVideoSha256": str(live_row["video_sha256"]) if live_row else "",
                "metadata": dict(metadata_row) if metadata_row else None,
                "archive": ({
                    "batchId": int(archive_row["batch_id"]),
                    "batchName": str(archive_row["batch_name"]),
                    "category": str(archive_row["batch_category"]),
                    "categoryLabel": archiver.category_label(str(archive_row["batch_category"])),
                    "state": str(archive_row["state"]),
                    "relativePath": str(archive_row["original_relative_path"]),
                } if archive_row else None),
                "analyses": analyses,
                "analysisStates": self.analysis_states(analyses, active_profiles),
                "specialized": self.wd_result(analyses),
                "projection": self.build_projection(row, analyses),
                "manualPrivacy": str(row["manual_privacy_tag"] or ""),
                "memoryNote": self.get_memory_note(sha256),
            }
            if v2_detail:
                apple = apple_metadata_importer.detail_fields(connection, source_id, sha256)
                if apple:
                    result["metadata"] = {**(result["metadata"] or {}), **apple}
                result["toolDetails"] = [
                    {"id": spec.id, "label": spec.label, **details}
                    for spec in TOOLS.values() if isinstance(spec, ToolSpec)
                    and (details := spec.detail(connection, source_id, sha256))
                ]
                color = connection.execute(
                    "SELECT primary_color FROM asset_colors WHERE source_id = ? AND sha256 = ?",
                    (source_id, sha256),
                ).fetchone()
                result["primaryColor"] = (color[0] or "") if color else ""
                result["people"] = self._detail_people(connection, source_id, sha256)
                if live_row:
                    live_signal = connection.execute(
                        f"""SELECT ({multimodel_insights.visual_risk_sql("a")}) > 0
                                   OR ({multimodel_insights.ocr_privacy_sql("a")})
                            FROM (SELECT ? AS source_id, ? AS sha256) a""",
                        (source_id, result["liveVideoSha256"]),
                    ).fetchone()
                    result["liveVideoProtected"] = bool(live_signal[0])
            result.update(self.artwork_decision_from_row(row))
            result["organization"] = self._organization_map(
                connection, source_id, [sha256]
            ).get(sha256)
            return result
        finally:
            connection.close()

    def ocr_snippets(self, sha256: str) -> list[str]:
        """Read bounded text from the current catalog source's OCR sidecar."""
        with closing(self.connect_readonly()) as connection:
            source = connection.execute(
                "SELECT id, linux_root FROM sources WHERE identity = ?", (self.source_identity,),
            ).fetchone()
            if source is None:
                return []
            root = Path(f"{source['linux_root']}.ocr").resolve()
            try:
                sidecar = text_semantics.load_sidecar(connection, source["id"], {"sha256": sha256}, root)["sidecar"]
            except (OSError, ValueError):
                return []
        lines = []
        remaining = 4000
        for line in sidecar["lines"]:
            if not isinstance(line, dict) or not isinstance(line.get("text"), str):
                continue
            text = line["text"].strip()[:remaining]
            if text:
                lines.append(text)
                remaining -= len(text) + 1
            if remaining <= 0 or len(lines) >= 40:
                break
        return lines

    def original_exif(self, sha256: str, *, include_gps: bool = False, capture: bool = False) -> dict[str, str]:
        """Read EXIF via Pillow without decoding pixels or creating media caches."""
        if capture:
            from photo_exif import capture_tags
            return capture_tags(self.source_path(sha256), include_gps)

        from PIL import ExifTags, Image

        try:
            with Image.open(self.source_path(sha256)) as image:
                exif = image.getexif()
                if not exif:
                    return {}
                tags = {**exif, **exif.get_ifd(0x8769)}
                tags.pop(0x8769, None)
                tags.pop(0x8825, None)
                readable = {
                    ExifTags.TAGS.get(tag, str(tag)): str(value)[:500]
                    for tag, value in list(tags.items())[:128] if not isinstance(value, bytes)
                }
                if include_gps:
                    readable.update({
                        ExifTags.GPSTAGS.get(tag, f"GPS {tag}"): str(value)[:500]
                        for tag, value in exif.get_ifd(0x8825).items() if not isinstance(value, bytes)
                    })
                return readable
        except (OSError, ValueError, SyntaxError):
            return {}

    def get_memory_note(self, sha256: str) -> dict[str, Any] | None:
        """Return the personal memory note for one content SHA, if any.

        A cleared note keeps a *tombstone* row with ``note = ''`` and a
        monotonically increasing revision, so a stale editor holding the
        pre-clear revision can never satisfy the version check (no ABA reset).
        Callers display ``note == ''`` as "no note" while still using the
        revision for the next optimistic write.
        """
        if not SHA256_RE.fullmatch(sha256):
            raise ValueError("无效的 SHA-256")
        connection = self.connect()
        try:
            source_id = self.source_id(connection)
            row = connection.execute(
                "SELECT note, revision, updated_at FROM memory_notes "
                "WHERE source_id = ? AND sha256 = ?",
                (source_id, sha256),
            ).fetchone()
            if row is None:
                return None
            return {
                "sha256": sha256, "note": str(row["note"]),
                "revision": int(row["revision"]), "updatedAt": str(row["updated_at"]),
                "cleared": str(row["note"]) == "",
            }
        finally:
            connection.close()

    def save_memory_note(
        self, sha256: str, note: Any, expected_revision: Any = None,
    ) -> dict[str, Any]:
        """Save a short personal memory note with atomic optimistic control.

        The revision check and the upsert run inside one ``BEGIN IMMEDIATE``
        write transaction, so two requests that present the same
        ``expected_revision`` cannot both succeed and cannot silently overwrite
        each other.  The note is independent from the review and organization
        notes: saving it never marks the content as classified and never touches
        model evidence or the original image.
        """
        if not SHA256_RE.fullmatch(sha256):
            raise ValueError("无效的 SHA-256")
        if not isinstance(note, str):
            raise ValueError("备注必须是文本")
        text = note.strip()
        if not text:
            raise ValueError("备注为空；如需移除请使用清除")
        if len(text) > MEMORY_NOTE_MAX:
            raise ValueError(f"备注最多 {MEMORY_NOTE_MAX} 字")
        expected = self._required_revision(expected_revision)
        now = utc_now()
        connection = self.connect()
        try:
            source_id = self.source_id(connection)
            connection.execute("BEGIN IMMEDIATE")
            try:
                self._require_source_content(connection, source_id, sha256)
                existing = connection.execute(
                    "SELECT revision FROM memory_notes WHERE source_id = ? AND sha256 = ?",
                    (source_id, sha256),
                ).fetchone()
                current = int(existing["revision"]) if existing else 0
                if expected != current:
                    raise ValueError("备注已在其他地方被修改，请刷新后重试（乐观版本冲突）")
                revision = current + 1
                connection.execute(
                    """INSERT INTO memory_notes(source_id, sha256, note, revision, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?)
                       ON CONFLICT(source_id, sha256) DO UPDATE SET
                         note = excluded.note, revision = excluded.revision, updated_at = excluded.updated_at""",
                    (source_id, sha256, text, revision, now, now),
                )
                connection.commit()
            except Exception:
                connection.rollback()
                raise
            return {"sha256": sha256, "note": text, "revision": revision, "updatedAt": now}
        finally:
            connection.close()

    @staticmethod
    def _required_revision(value: Any) -> int:
        """The optimistic version is mandatory so no write can bypass the check."""
        if value is None:
            raise ValueError("缺少乐观版本 revision")
        try:
            revision = int(value)
        except (TypeError, ValueError):
            raise ValueError("无效的 revision")
        if revision < 0:
            raise ValueError("无效的 revision")
        return revision

    @staticmethod
    def _require_source_content(
        connection: sqlite3.Connection, source_id: int, sha256: str,
    ) -> None:
        """Fail closed when a SHA does not belong to active content of this library."""
        owner = connection.execute(
            "SELECT 1 FROM assets WHERE source_id = ? AND sha256 = ? AND state = 'active' LIMIT 1",
            (source_id, sha256),
        ).fetchone()
        if owner is None:
            raise ValueError("该内容不属于当前图片库或已不可用")

    def clear_memory_note(self, sha256: str, expected_revision: Any = None) -> dict[str, Any]:
        """Clear a note using a tombstone so the revision never rewinds (no ABA)."""
        if not SHA256_RE.fullmatch(sha256):
            raise ValueError("无效的 SHA-256")
        expected = self._required_revision(expected_revision)
        now = utc_now()
        connection = self.connect()
        try:
            source_id = self.source_id(connection)
            connection.execute("BEGIN IMMEDIATE")
            try:
                self._require_source_content(connection, source_id, sha256)
                existing = connection.execute(
                    "SELECT revision FROM memory_notes WHERE source_id = ? AND sha256 = ?",
                    (source_id, sha256),
                ).fetchone()
                current = int(existing["revision"]) if existing else 0
                if expected != current:
                    raise ValueError("备注已在其他地方被修改，请刷新后重试（乐观版本冲突）")
                if existing is None:
                    connection.commit()
                    return {"sha256": sha256, "cleared": False, "revision": 0}
                revision = current + 1
                connection.execute(
                    "UPDATE memory_notes SET note = '', revision = ?, updated_at = ? "
                    "WHERE source_id = ? AND sha256 = ?",
                    (revision, now, source_id, sha256),
                )
                connection.commit()
            except Exception:
                connection.rollback()
                raise
            return {"sha256": sha256, "cleared": True, "revision": revision}
        finally:
            connection.close()

    def plan_output(
        self, target: str, category: str = "", sha256s: Any = None, scope: str = "all",
        classification: str = "categorized", nsfw_level: str = "",
        exclude_gray_false_positives: bool = False, include_wd_missed_nsfw: bool = False,
        prefer_vlm_arbiter: bool = False, *, match_selection=False,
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
                exclude_gray_false_positives, include_wd_missed_nsfw, prefer_vlm_arbiter,
                match_selection=match_selection,
            )
        finally:
            connection.close()

    def execute_output(self, plan: dict[str, Any]) -> dict[str, Any]:
        connection = self.connect()
        try:
            return copier.execute_output(plan, connection)
        finally:
            connection.close()

    @staticmethod
    def evidence_tag_condition(tag: str) -> tuple[str, list[Any]]:
        """Build an exact, namespaced model-tag predicate."""
        parts = tag.split(":", 2)
        if len(parts) < 2:
            raise ValueError("模型标签必须带来源前缀")
        source = parts[0].lower()
        if source == "vision" and len(parts) == 3:
            scalar_fields = {
                "content": "contentType", "capture": "captureType",
                "medium": "visualMedium", "sensitivity": "sensitivity",
                "person": "realPerson", "metadata": "metadataStatus",
            }
            array_fields = {
                "purpose": "purposeTags", "subject": "subjectTags",
                "scene": "sceneTags", "document": "documentTags",
                "ui": "uiTags", "privacy": "privacySignals",
                "quality": "qualityTags", "artwork": "artworkTags",
            }
            if parts[1] in scalar_fields:
                return (
                    "EXISTS (SELECT 1 FROM specialized_analysis st WHERE "
                    "st.source_id = a.source_id AND st.sha256 = a.sha256 "
                    "AND st.analysis_kind = 'general_vision_classifier' "
                    "AND st.status = 'succeeded' "
                    f"AND json_extract(st.result_json, '$.{scalar_fields[parts[1]]}') = ?)",
                    [parts[2]],
                )
            if parts[1] in array_fields:
                return (
                    "EXISTS (SELECT 1 FROM specialized_analysis st, "
                    f"json_each(json_extract(st.result_json, '$.{array_fields[parts[1]]}')) jt "
                    "WHERE st.source_id = a.source_id AND st.sha256 = a.sha256 "
                    "AND st.analysis_kind = 'general_vision_classifier' "
                    "AND st.status = 'succeeded' AND jt.value = ?)", [parts[2]],
                )
        if source == "wd" and len(parts) == 3 and parts[1] in {"general", "character"}:
            column = "general_tags_json" if parts[1] == "general" else "character_tags_json"
            return (
                "EXISTS (SELECT 1 FROM specialized_analysis st, json_each(st.%s) jt "
                "WHERE st.source_id = a.source_id AND st.sha256 = a.sha256 "
                "AND st.analysis_kind = 'wd_tagger' AND st.status = 'succeeded' "
                "AND json_extract(jt.value, '$.name') = ?)" % column,
                [parts[2]],
            )
        if source == "wd" and len(parts) == 3 and parts[1] == "rating":
            return (
                "EXISTS (SELECT 1 FROM specialized_analysis st WHERE st.source_id = a.source_id "
                "AND st.sha256 = a.sha256 AND st.analysis_kind = 'wd_tagger' "
                "AND st.status = 'succeeded' AND st.rating = ?)", [parts[2]],
            )
        if source == "ram" and len(parts) == 3 and parts[1] in {"selected", "candidate"}:
            field = "selectedTags" if parts[1] == "selected" else "candidateTags"
            return (
                "EXISTS (SELECT 1 FROM specialized_analysis st, "
                f"json_each(json_extract(st.result_json, '$.{field}')) jt "
                "WHERE st.source_id = a.source_id AND st.sha256 = a.sha256 "
                "AND st.analysis_kind = 'general_dense_tagger' AND st.status = 'succeeded' "
                "AND json_extract(jt.value, '$.name') = ?)", [parts[2]],
            )
        if source == "summary" and len(parts) == 3 and parts[1] == "tag":
            return (
                "EXISTS (SELECT 1 FROM specialized_analysis st, "
                "json_each(json_extract(st.result_json, '$.summaryTags')) jt "
                "WHERE st.source_id = a.source_id AND st.sha256 = a.sha256 "
                "AND st.analysis_kind = 'important_tag_summary' AND st.status = 'succeeded' "
                "AND json_extract(jt.value, '$.name') = ?)", [parts[2]],
            )
        if source == "ocr" and len(parts) == 3 and parts[1] in {"privacy", "adult", "content"}:
            field = {"privacy": "privacyTags", "adult": "adultTags", "content": "contentTags"}[parts[1]]
            return (
                "EXISTS (SELECT 1 FROM specialized_analysis st, "
                f"json_each(json_extract(st.result_json, '$.{field}')) jt "
                "WHERE st.source_id = a.source_id AND st.sha256 = a.sha256 "
                "AND st.analysis_kind = 'text_safety_ocr' AND st.status = 'succeeded' "
                "AND jt.value = ?)", [parts[2]],
            )
        if source == "textsafe" and len(parts) == 3 and parts[1] in {"severity", "category"}:
            if parts[1] == "severity":
                return (
                    "EXISTS (SELECT 1 FROM specialized_analysis st WHERE st.source_id = a.source_id "
                    "AND st.sha256 = a.sha256 AND st.analysis_kind = 'text_safety_semantics' "
                    "AND st.status = 'succeeded' AND json_extract(st.result_json, '$.severity') = ?)",
                [parts[2]],
            )
        if source == "joy" and len(parts) == 3 and parts[1] == "tag":
            return (
                "EXISTS (SELECT 1 FROM specialized_analysis st, "
                "json_each(json_extract(st.result_json, '$.detailedTags')) jt "
                "WHERE st.source_id = a.source_id AND st.sha256 = a.sha256 "
                "AND st.analysis_kind = 'adult_semantic_captioner' AND st.status = 'succeeded' "
                "AND json_extract(jt.value, '$.name') = ?)", [parts[2]],
            )
            return (
                "EXISTS (SELECT 1 FROM specialized_analysis st, "
                "json_each(json_extract(st.result_json, '$.categories')) jt "
                "WHERE st.source_id = a.source_id AND st.sha256 = a.sha256 "
                "AND st.analysis_kind = 'text_safety_semantics' AND st.status = 'succeeded' "
                "AND jt.value = ?)", [parts[2]],
            )
        if source == "textprivacy" and len(parts) == 3 and parts[1] in {"level", "category"}:
            if parts[1] == "level":
                return (
                    "EXISTS (SELECT 1 FROM specialized_analysis st WHERE st.source_id = a.source_id "
                    "AND st.sha256 = a.sha256 AND st.analysis_kind = 'text_privacy_semantics' "
                    "AND st.status = 'succeeded' AND json_extract(st.result_json, '$.privacyLevel') = ?)",
                    [parts[2]],
                )
            return (
                "EXISTS (SELECT 1 FROM specialized_analysis st, "
                "json_each(json_extract(st.result_json, '$.categories')) jt "
                "WHERE st.source_id = a.source_id AND st.sha256 = a.sha256 "
                "AND st.analysis_kind = 'text_privacy_semantics' AND st.status = 'succeeded' "
                "AND jt.value = ?)", [parts[2]],
            )
        if source == "nudenet" and len(parts) == 2 and parts[1] == "explicit":
            return (
                "EXISTS (SELECT 1 FROM specialized_analysis st WHERE st.source_id = a.source_id "
                "AND st.sha256 = a.sha256 AND st.analysis_kind = 'explicit_region_detector' "
                "AND st.status = 'succeeded' AND json_extract(st.result_json, '$.explicitCandidate') = 1)", [],
            )
        if source == "nudenet" and len(parts) == 2:
            return (
                "EXISTS (SELECT 1 FROM specialized_analysis st, "
                "json_each(json_extract(st.result_json, '$.detections')) jt "
                "WHERE st.source_id = a.source_id AND st.sha256 = a.sha256 "
                "AND st.analysis_kind = 'explicit_region_detector' AND st.status = 'succeeded' "
                "AND json_extract(jt.value, '$.type') = ?)", [parts[1]],
            )
        if source == "marqo" and len(parts) == 2 and parts[1] in {"nsfw", "sfw"}:
            return (
                "EXISTS (SELECT 1 FROM specialized_analysis st WHERE st.source_id = a.source_id "
                "AND st.sha256 = a.sha256 AND st.analysis_kind = 'nsfw_image_classifier' "
                "AND st.status = 'succeeded' AND json_extract(st.result_json, '$.label') = ?)", [parts[1]],
            )
        raise ValueError("未知的模型标签筛选")

    def evidence_facets(self) -> dict[str, Any]:
        connection = self.connect()
        try:
            source_id = self.source_id(connection)
            active_profiles = self.active_model_profiles(connection)
            rows = connection.execute(
                """
                SELECT * FROM (
                  SELECT sa.*, ROW_NUMBER() OVER (
                    PARTITION BY sa.sha256, sa.analysis_kind, sa.model_id
                    ORDER BY sa.analyzed_at DESC, sa.id DESC
                  ) AS result_order
                  FROM specialized_analysis sa
                  WHERE sa.source_id = ? AND sa.status = 'succeeded'
                    AND EXISTS (
                      SELECT 1 FROM assets active_asset
                      WHERE active_asset.source_id = sa.source_id
                        AND active_asset.sha256 = sa.sha256
                        AND active_asset.state = 'active'
                    )
                ) WHERE result_order = 1
                """, (source_id,),
            ).fetchall()
            model_counts: dict[tuple[str, str], int] = {}
            tag_counts: dict[tuple[str, str], int] = {}
            for row in rows:
                kind = str(row["analysis_kind"])
                model_id = str(row["model_id"])
                profile = active_profiles.get(kind)
                if profile and (
                    model_id != profile["modelId"]
                    or str(row["model_revision"]) != profile["modelRevision"]
                    or int(row["preprocessing_version"]) != profile["preprocessingVersion"]
                    or int(row["result_schema_version"]) != profile["resultSchemaVersion"]
                ):
                    continue
                model_counts[(kind, model_id)] = model_counts.get((kind, model_id), 0) + 1
                result = json.loads(row["result_json"] or "{}")
                tags: set[str] = set()
                if kind == "general_vision_classifier":
                    scalar_fields = {
                        "content": "contentType", "capture": "captureType",
                        "medium": "visualMedium", "sensitivity": "sensitivity",
                        "person": "realPerson", "metadata": "metadataStatus",
                    }
                    array_fields = {
                        "purpose": "purposeTags", "subject": "subjectTags",
                        "scene": "sceneTags", "document": "documentTags",
                        "ui": "uiTags", "privacy": "privacySignals",
                        "quality": "qualityTags", "artwork": "artworkTags",
                    }
                    for prefix, field in scalar_fields.items():
                        if result.get(field):
                            tags.add(f"vision:{prefix}:{result[field]}")
                    for prefix, field in array_fields.items():
                        tags.update(f"vision:{prefix}:{value}" for value in result.get(field, []))
                elif kind == "wd_tagger":
                    if row["rating"]:
                        tags.add(f"wd:rating:{row['rating']}")
                    for item in json.loads(row["general_tags_json"] or "[]"):
                        tags.add(f"wd:general:{item['name']}")
                    for item in json.loads(row["character_tags_json"] or "[]"):
                        tags.add(f"wd:character:{item['name']}")
                elif kind == "general_dense_tagger":
                    tags.update(
                        f"ram:selected:{item['name']}"
                        for item in result.get("selectedTags", []) if item.get("name")
                    )
                    tags.update(
                        f"ram:candidate:{item['name']}"
                        for item in result.get("candidateTags", []) if item.get("name")
                    )
                elif kind == "important_tag_summary":
                    tags.update(
                        f"summary:tag:{item['name']}"
                        for item in result.get("summaryTags", []) if item.get("name")
                    )
                elif kind == "adult_semantic_captioner":
                    tags.update(
                        f"joy:tag:{item['name']}"
                        for item in result.get("detailedTags", []) if item.get("name")
                    )
                elif kind == "text_safety_ocr":
                    for group, field in (("privacy", "privacyTags"), ("adult", "adultTags"), ("content", "contentTags")):
                        tags.update(f"ocr:{group}:{value}" for value in result.get(field, []))
                elif kind == "text_safety_semantics":
                    if result.get("severity"):
                        tags.add(f"textsafe:severity:{result['severity']}")
                    tags.update(f"textsafe:category:{value}" for value in result.get("categories", []))
                elif kind == "text_privacy_semantics":
                    if result.get("privacyLevel"):
                        tags.add(f"textprivacy:level:{result['privacyLevel']}")
                    tags.update(f"textprivacy:category:{value}" for value in result.get("categories", []))
                elif kind == "explicit_region_detector":
                    if result.get("explicitCandidate"):
                        tags.add("nudenet:explicit")
                    tags.update(f"nudenet:{item['type']}" for item in result.get("detections", []))
                elif kind == "nsfw_image_classifier" and result.get("label"):
                    tags.add(f"marqo:{result['label']}")
                for value in tags:
                    key = (kind, value)
                    tag_counts[key] = tag_counts.get(key, 0) + 1
            labels = ANALYSIS_MODEL_LABELS
            represented_kinds = {kind for kind, _model_id in model_counts}
            models = []
            for (kind, model_id), count in sorted(model_counts.items()):
                profile = active_profiles.get(kind)
                models.append({
                    "value": kind, "label": labels.get(kind, kind),
                    "modelId": model_id, "count": count,
                    "profileKey": profile["profileKey"] if profile else "",
                    "modelRevision": profile["modelRevision"] if profile else "",
                })
            models.extend(
                {
                    "value": kind, "label": label,
                    "modelId": active_profiles.get(kind, {}).get("modelId", ""),
                    "modelRevision": active_profiles.get(kind, {}).get("modelRevision", ""),
                    "profileKey": active_profiles.get(kind, {}).get("profileKey", ""),
                    "count": 0,
                }
                for kind, label in labels.items() if kind not in represented_kinds
            )
            tags = [
                {"analysisKind": kind, "value": value, "count": count}
                for (kind, value), count in sorted(
                    tag_counts.items(), key=lambda item: (-item[1], item[0][1])
                )
            ]
            return {"models": models, "tags": tags}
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
                    if candidate is not None and (not self.sub_scope or candidate == root.resolve() / relative_path):
                        return candidate
        raise FileNotFoundError(sha256)


class PersistentQueryEncoder:
    def __init__(self, python: str | Path, script: str, *, fixed_model: bool = False) -> None:
        self.command = [str(python), str(Path(script).resolve()), "--query-worker" if fixed_model else "_text-worker"]
        self.fixed_model = fixed_model
        self.lock = threading.Lock()
        self.process: subprocess.Popen[str] | None = None
        self.model_id = ""

    def _close_locked(self) -> None:
        process, self.process = self.process, None
        if process is not None:
            process.kill()
            process.wait()
            process.stdin.close()
            process.stdout.close()

    def close(self) -> None:
        with self.lock:
            self._close_locked()

    def warmup(self, model_id: str) -> None:
        self._request(None, model_id)

    def encode(self, query: str, model_id: str) -> list[float]:
        return self._request(query, model_id)["vector"]

    def _request(self, query: str | None, model_id: str) -> dict[str, Any]:
        with self.lock:
            process = self.process
            if process is None or process.poll() is not None or self.model_id != model_id:
                self._close_locked()
                process = subprocess.Popen(
                    self.command if self.fixed_model else [*self.command, model_id],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf-8",
                )
                self.process = process
                self.model_id = model_id
            try:
                process.stdin.write(json.dumps(query) + "\n")
                process.stdin.flush()
                if not select.select([process.stdout], [], [], 120)[0]:
                    raise TimeoutError("搜索模型响应超时")
                result = json.loads(process.stdout.readline())
            except (OSError, ValueError):
                self._close_locked()
                raise
            if "error" in result:
                raise RuntimeError(result["error"])
            return result


class ReviewApplication:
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
                                 ocr_index_path=self.ocr_index_path)
        self.overview_store = overview_tiles.TileStore(
            Path(self.store.database_path).with_name("overview-tiles.sqlite3"))
        self.library_name = str(config.get("libraryName", "default"))
        self.hq_cache_root = Path(config.get("hqCacheRoot", hq_cache.DEFAULT_CACHE_ROOT)).expanduser().resolve()
        self.source_identity = str(config["sourceIdentity"])
        registry_value = str(config.get("albumRegistryPath", "")).strip()
        self.album_registry_path = Path(registry_value) if registry_value else None
        self.albums = list(config.get("albums", []))
        self.tasks = TaskManager(config)
        self.preflight = PreflightChecker(self.tasks)
        self.thumbnail_lock = threading.Lock()
        self.runtime_root = Path(self.tasks.runtime_root).expanduser().resolve()
        self.output_plan_root = self.runtime_root / "output-plans"
        self.output_plan_root.mkdir(parents=True, exist_ok=True)
        self.semantic_python = Path.home() / ".local/share/image-library/venvs/joycaption/bin/python3"
        self.visual_encoder = PersistentQueryEncoder(self.semantic_python, semantic_index.__file__)
        self.ocr_encoder = PersistentQueryEncoder("/usr/bin/python3", ocr_semantic_index.__file__)
        self.clipstral_encoder = PersistentQueryEncoder(
            clipstral_index.python_executable(), clipstral_index.__file__, fixed_model=True,
        )
        self.server: ThreadingHTTPServer | None = None
        self.config = config
        self.libraries = LibraryRegistry(self.store, self.tasks.distribution)
        self.patterns = PatternTemplates(self.ocr_index_path or ocr_semantic_index.DEFAULT_INDEX_DB)
        self.trash = ProjectTrash(self.store, config.get("trashRoot"))
        self.transfers = LibraryTransfers(self.store, self.trash, self.libraries)
        self.transfer_application = self
        asset_purge.recover_ocr(self.store, self.ocr_index_path or ocr_semantic_index.DEFAULT_INDEX_DB)
        self.library_lock = threading.RLock()
        self.contexts = {}
        with closing(self.store.connect_readonly()) as db:
            self.active_library_id = self.store.find_source_id(db)
            if self.active_library_id is not None:
                self.contexts[self.active_library_id, ""] = self
            else:
                row = db.execute("SELECT min(id) FROM sources").fetchone()
                self.active_library_id = row[0]
        self._configure_task_target(self.tasks, self.store.source_identity, "", self.active_library_id)
        self.background = background_prep.BackgroundPrep(self)

    def _task_managers(self):
        return list(dict.fromkeys([self.tasks, *(view.tasks for view in self.contexts.values())]))

    def _other_running(self, manager):
        with self.library_lock:
            for other in self._task_managers():
                if other is not manager and other.process is not None and other.job:
                    return {key: other.job.get(key) for key in ("id", "name", "label", "target")}

    def _advance_tasks(self):
        with self.library_lock:
            managers = self._task_managers()
            for manager in sorted((item for item in managers if item.queue.next_at() and not item._shutting_down),
                                  key=lambda item: item.queue.next_at()):
                if any(item.process is not None for item in managers):
                    break
                manager._advance_locked()

    def _configure_task_target(self, manager, identity, scope, source_id):
        manager.lock = self.library_lock
        manager.other_running = lambda: self._other_running(manager)
        def after_task():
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
                if self.active_library_id == library_id:
                    self.active_library_id = next((entry["id"] for entry in self.libraries.list(None)), None)
                for key in tuple(self.contexts):
                    if key[0] == library_id:
                        self.contexts.pop(key)
                return {"deleted": library_id, "activeId": self.active_library_id}
            root = self.libraries.rebind(library_id, body.get("path"), self.trash.root())
            for view in related:
                view.album_registry_path = self._album_registry_for(root)
                view.albums = []
                view.tasks.album_registry_path = view.album_registry_path
                view.tasks.albums = {}
                view.tasks.scoped_library = True
            return {"id": library_id, "linuxPath": root}

    def transfer_targets(self):
        with closing(self.store.connect_readonly()) as db:
            source_id = self.store.source_id(db)
        libraries = self.libraries.switcher(source_id, self.sub_scope, tree=False)["libraries"]
        return {"libraries": [{"id": item["id"], "name": item["name"], "offline": item["state"] == "offline"}
                              for item in libraries if item["id"] != source_id]}

    def transfer_preview(self, body, space):
        with closing(self.store.connect_readonly()) as db:
            source_id = self.store.source_id(db)
        target = body.get("targetLibrary")
        if type(target) is not int or target < 1:
            raise ValueError("请选择目标图库")
        template_id = body.get("templateId")
        selection = body.get("selection")
        if selection not in ("selected", "template"):
            raise ValueError("请选择要移动的范围")
        scores, threshold = None, None
        if template_id is not None:
            if type(template_id) is not int or template_id < 1:
                raise ValueError("当前图库里没有这个模板")
            threshold = body.get("threshold")
            scores = dict(self.pattern_matches(template_id, threshold, space)[0])
        if selection == "template":
            if scores is None:
                raise ValueError("请先打开一个模板")
            shas = list(scores)
        else:
            shas = selected_hashes(body)
            if scores is not None and any(sha not in scores for sha in shas):
                raise ValueError("有选中的图片不在当前匹配结果里，请刷新后重新选择")
        new_folder = multimodel_insights.require_boolean(body.get("newFolder", False), "新建子文件夹")
        plan = self.transfers.plan(source_id, target, shas, from_scope=self.sub_scope,
                                   to_scope=body.get("folder", ""), new_folder=new_folder,
                                   placement=body.get("placement"), conflict_mode=body.get("conflictMode"),
                                   template_id=template_id, threshold=threshold, scores=scores)
        if scores is not None:
            lowest = sorted(((sha, scores[sha]) for sha in shas), key=lambda result: (result[1], result[0]))[:12]
            plan["lowest"] = self.pattern_cards(lowest, space)
        return self._transfer_display(plan)

    def _transfer_display(self, batch):
        with closing(self.transfers.store.connect_readonly()) as db:
            target = db.execute("""SELECT s.linux_root,n.name FROM sources s
                LEFT JOIN library_aliases n ON n.source_id=s.id WHERE s.id=?""", (batch["to_source_id"],)).fetchone()
        batch["targetName"] = (target["name"] or Path(target["linux_root"]).name) if target else "已移除的图库"
        batch["targetDisplay"] = " / ".join(filter(None, (batch["targetName"], batch["to_scope"])))
        return batch

    @staticmethod
    def _transfer_job(manager, transfer):
        with manager.lock:
            current = manager.snapshot()
            if current.get("transferId") == transfer and current["status"] == "running":
                return {key: current[key] for key in ("id", "status", "name", "stopRequested")}
            queued = manager.queue.find(("library-transfer", "library-transfer-revert"), {"transferId": transfer})
            return queued or (current if current.get("transferId") == transfer else None)

    def transfer_status(self, source_id, transfer):
        batch = self.transfers.detail(transfer, source_id)
        application = self.transfer_application
        manager = application.for_library(source_id, batch["from_scope"], records_only=True).tasks
        job = self._transfer_job(manager, transfer)
        batch["job"] = {key: job[key] for key in ("id", "status", "name") if key in job} if job else None
        return self._transfer_display(batch)

    def transfer_pending(self, source_id, template_id):
        with closing(self.store.connect_readonly()) as db:
            rows = db.execute("""
                SELECT id FROM library_transfers
                WHERE from_source_id=? AND from_scope=? AND template_id IS ?
                  AND (status IN ('running','stopped') OR (status='planned' AND EXISTS (
                    SELECT 1 FROM library_transfer_items i WHERE i.transfer_id=library_transfers.id)))
                ORDER BY status='planned', created_at DESC LIMIT 2
            """, (source_id, self.sub_scope, template_id)).fetchall()
        for row in rows:
            batch = self.transfer_status(source_id, row["id"])
            if batch["status"] != "planned" or (batch["job"] and batch["job"]["status"] in ("running", "queued", "stopped")):
                return batch
        return None

    def transfer_control(self, source_id, transfer, action, body):
        batch = self.transfers.detail(transfer, source_id)
        application = self.transfer_application
        with application.library_lock:
            manager = application.for_library(source_id, batch["from_scope"], records_only=action == "stop").tasks
            job = self._transfer_job(manager, transfer)
            busy = job and job["status"] in ("running", "queued")
            if action == "stop":
                if busy and job["name"] == "library-transfer":
                    if job["status"] == "queued":
                        manager.remove_queued(job["id"])
                    else:
                        manager.cancel()
            elif busy:
                if action == "revert" or job["name"] != "library-transfer":
                    raise ValueError("请等当前操作完成，或先停止这批移动")
            elif action == "run":
                if batch["status"] in ("done", "reverted"):
                    raise ValueError("这批移动已经结束，请重新预览")
                remember = multimodel_insights.require_boolean(body.get("remember", False), "记住模板去向")
                if remember and batch["template_id"] is not None:
                    destination = self._transfer_display(batch)
                    value = json.dumps({"libraryId": batch["to_source_id"], "scope": batch["to_scope"],
                                        "label": destination["targetDisplay"], "placement": batch["placement"]},
                                       ensure_ascii=False)
                    with closing(self.transfers.store.connect()) as db, db:
                        db.execute("UPDATE pattern_templates SET transfer_destination_json=? WHERE id=? AND source_id=?",
                                   (value, batch["template_id"], source_id))
                manager.start("library-transfer", {"transferId": transfer}, enqueue=True)
            else:
                item_id = body.get("itemId")
                if item_id is not None and (type(item_id) is not int or not any(
                    item["id"] == item_id for item in batch["items"]
                )):
                    raise ValueError("这批移动里找不到要撤回的条目")
                if batch["status"] not in ("done", "stopped", "reverted"):
                    raise ValueError("请先继续上次移动，或停止当前批次")
                manager.start("library-transfer-revert", {"transferId": transfer, "itemId": item_id}, enqueue=True)
        return self.transfer_status(source_id, transfer)

    def pattern_matches(self, template_id, threshold, space):
        with closing(self.store.connect_readonly()) as db:
            db.execute("BEGIN")
            source_id = self.store.source_id(db)
            return self.patterns.match(db, source_id, self.sub_scope, template_id, threshold, space)

    def _pattern_root_connection(self):
        return self.store.connect_readonly(scoped=False)

    def pattern_scores(self, template_id, space, floor, defaults=False):
        with closing(self._pattern_root_connection()) as db:
            db.execute("BEGIN")
            source_id = self.store.source_id(db)
            visibility = self.patterns.visibility_for(db, source_id, self._pattern_root_connection)
            ranked, stamp = self.patterns.ranked(db, source_id, self.sub_scope, template_id, space,
                                                defaults=defaults, connect=self._pattern_root_connection,
                                                visibility=visibility)
            return {"scores": ranked.above(floor), "version": (stamp, visibility.stamp), "anchors": ranked.anchors}

    def pattern_version(self):
        with closing(self._pattern_root_connection()) as db:
            db.execute("BEGIN")
            source_id = self.store.source_id(db)
            stamp = self.patterns.warm(db, source_id, self._pattern_root_connection)
            visibility = self.patterns.visibility_for(db, source_id, self._pattern_root_connection)
            return stamp, visibility.stamp

    def pattern_group(self, template_id, kind, space, offset, limit):
        with closing(self._pattern_root_connection()) as db:
            db.execute("BEGIN")
            source_id = self.store.source_id(db)
            allowed = None
            if space != "all":
                visibility = self.patterns.visibility_for(db, source_id, self._pattern_root_connection)
                with self.patterns.visibility_lock:
                    allowed = set(visibility.allowed(space))
            find = self.patterns.unclaimed if kind == "unclaimed" else self.patterns.suggestions
            found = find(db, source_id, self.sub_scope, template_id, allowed, connect=self._pattern_root_connection)
        if kind == "unclaimed":
            return {"total": len(found), "items": self.pattern_cards(found[offset:offset + limit], space)}
        covers = {card["sha256"]: card for card in self.pattern_cards([(heap["shas"][0], None) for heap in found], space)}
        return {"heaps": [dict(heap, cover=covers.get(heap["shas"][0])) for heap in found]}

    def pattern_action(self, template_id, action, body):
        if action == "prune-plan":
            limit = body.get("maxChange", 0.03)
            if limit not in PRUNE_LIMITS:
                raise ValueError("精简幅度只能是稳妥、适中或大胆")
            with closing(self._pattern_root_connection()) as db:
                db.execute("BEGIN")
                return self.patterns.prune_plan(db, self.store.source_id(db), template_id, limit)
        with closing(self.store.connect()) as db:
            source_id = self.store.source_id(db)
            if action == "prune":
                template, removal = self.patterns.prune(db, source_id, template_id, body.get("sha256s"))
                return {"template": template, "removalId": removal}
            if action == "prune-restore":
                removal = body.get("removalId")
                if type(removal) is not int:
                    raise ValueError("恢复记录无效")
                return {"template": self.patterns.restore_pruned(db, source_id, template_id, removal)}
            template, previous = self.patterns.move(db, source_id, template_id, body.get("parentId"))
        with closing(self._pattern_root_connection()) as db:
            db.execute("BEGIN")
            return {"template": template, "previousParentId": previous,
                    "overlaps": self.patterns.overlaps(db, source_id, template_id)}

    def _pattern_path_sql(self):
        if self.sub_scope:
            return "AND a.relative_path COLLATE BINARY>=? AND a.relative_path COLLATE BINARY<?", paths_below(self.sub_scope)
        return "", ()

    def _pattern_sample_rows(self, template_id, space, sha=None):
        scope_filter, bounds = self._pattern_path_sql()
        with closing(self._pattern_root_connection()) as db:
            db.execute("BEGIN")
            source_id = self.store.source_id(db)
            if not db.execute("SELECT 1 FROM pattern_templates WHERE id=? AND source_id=?",
                              (template_id, source_id)).fetchone():
                raise ValueError("当前图库里没有这个模板")
            rows = db.execute(f"""
                SELECT p.sha256, p.origin_relative_path, p.label,
                       (SELECT min(a.relative_path) FROM main.assets a INDEXED BY assets_sha256_idx
                        WHERE a.source_id=? AND a.sha256=p.sha256
                        AND a.state='active' {scope_filter}) AS active_path,
                       coalesce(
                           (SELECT a.source_id FROM main.assets a INDEXED BY assets_sha256_idx WHERE a.sha256=p.sha256 AND a.state='active'
                            AND a.source_id=coalesce(t.to_source_id, p.origin_source_id) LIMIT 1),
                           (SELECT a.source_id FROM main.assets a INDEXED BY assets_sha256_idx WHERE a.sha256=p.sha256 AND a.state='active'
                            AND NOT EXISTS (SELECT 1 FROM library_scope_aliases l WHERE l.source_id=a.source_id)
                            ORDER BY a.source_id LIMIT 1),
                           p.origin_source_id
                       ) AS item_source
                FROM pattern_template_samples p
                LEFT JOIN transferred_contents m ON m.from_source_id=p.origin_source_id AND m.sha256=p.sha256
                LEFT JOIN library_transfers t ON t.id=m.transfer_id
                WHERE p.template_id=? AND (? IS NULL OR p.sha256=?)
                ORDER BY p.label DESC, p.pinned_at, p.sha256
            """, (source_id, *bounds, template_id, sha, sha)).fetchall()
            by_source = {}
            for row in rows:
                by_source.setdefault(row["item_source"], []).append(row["sha256"])
            visibility = {item_source: self.patterns.visibility_for(
                db, item_source, self._pattern_root_connection, samples=hashes,
            ) for item_source, hashes in by_source.items()}
            versions = {item_source: self.patterns.versions(db, item_source)[:2] for item_source in by_source}
            output = []
            for row in rows:
                item_source = row["item_source"]
                cached = visibility[item_source]
                flags = cached.rows.get(row["sha256"])
                if space != "all" and (flags is None or not flags.fits(space)):
                    continue
                stale = cached.stamp[:2] != versions[item_source]
                risk = flags.risk if flags is not None and not stale else 2
                output.append((row, risk, bool(flags and flags.ocr)))
            return output

    def pattern_samples(self, template_id, space):
        results = []
        for row, risk, ocr in self._pattern_sample_rows(template_id, space):
            sha = row["sha256"]
            active = row["active_path"]
            results.append(dict(sha256=sha, name=Path(active or row["origin_relative_path"] or "").name,
                                previewOnly=active is None, label=row["label"],
                                hasPreview=bool(active or self._valid_jpeg(self.thumbnail_root / f"{sha}.jpg")),
                                visualRating=("safe", "mild", "private")[risk], ocrPrivacy=ocr))
        return results

    def pattern_sample_thumbnail(self, template_id, sha, space):
        thumbnail = self.thumbnail_root / f"{sha}.jpg"
        if not self._pattern_sample_rows(template_id, space, sha) or not self._valid_jpeg(thumbnail):
            raise FileNotFoundError("找不到这张例图的缩略图")
        return thumbnail

    def _warm_patterns(self):
        active = self.for_library()
        with closing(active._pattern_root_connection()) as db:
            db.execute("BEGIN")
            source_id = active.store.find_source_id(db)
            if source_id is not None:
                self.patterns.warm(db, source_id, active._pattern_root_connection)
                self.patterns.visibility_for(db, source_id, active._pattern_root_connection)

    def pattern_cards(self, matches, space="all"):
        if not matches:
            return []
        scores = dict(matches)
        scope_filter, bounds = self._pattern_path_sql()
        predicate = multimodel_insights.space_filter_sql(space, "a")
        with closing(self._pattern_root_connection()) as db:
            source_id = self.store.source_id(db)
            rows = db.execute(f"""
                WITH visible AS MATERIALIZED (
                    SELECT a.source_id,a.sha256,min(a.relative_path) AS path
                    FROM json_each(?) wanted CROSS JOIN main.assets a
                    WHERE a.source_id=? AND a.sha256=wanted.value AND a.state='active' {scope_filter}
                      AND {predicate}
                    GROUP BY a.sha256
                )
                SELECT a.sha256,a.path,{multimodel_insights.visual_risk_sql("a")} AS risk,
                       {multimodel_insights.ocr_privacy_sql("a")} AS ocr
                FROM visible a
            """, (json.dumps(list(scores)), source_id, *bounds))
            cards = {sha: dict(sha256=sha, name=Path(path).name, score=scores[sha], hasPreview=True,
                               visualRating=("safe", "mild", "private")[risk], ocrPrivacy=bool(ocr))
                     for sha, path, risk, ocr in rows}
        return [cards[sha] for sha in scores if sha in cards]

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
                return self.trash.change(source_id, body.get("ids"), "emptying", all_items=body.get("all", False))
            if route == "/api/trash/restore":
                return self.trash.change(source_id, body.get("ids"), "restoring")
            if route == "/api/trash/retry":
                return self.trash.recover(source_id)
            shas = selected_hashes(body)
            reason = str(body.get("reason") or "工作台手动移入")[:250]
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
            )


    def static_asset(self, route: str) -> tuple[Path | None, bool]:
        if route in {"/", "/v2", "/v2/"}:
            return self.v2_assets_root / "index.html", True
        if route in {"/legacy", "/legacy/"}:
            return self.legacy_assets_root / "index.html", True
        if route in {"/app.js", "/styles.css", "/legacy/app.js", "/legacy/styles.css"}:
            return self.legacy_assets_root / route.rsplit("/", 1)[-1], False
        if route == "/v2/styles.css" or re.fullmatch(r"/(?:v2/)?js/[a-z]+(?:-[a-z]+)*[.]js", route):
            return self.v2_assets_root / route.removeprefix("/v2/").lstrip("/"), False
        return None, False

    def _semantic_venv_available(self) -> bool:
        return self.semantic_python.is_file() and os.access(self.semantic_python, os.X_OK)

    def _warm_visual_encoder(self) -> None:
        try:
            self.visual_encoder.warmup(semantic_index.DEFAULT_MODEL_ID)
        except (OSError, ValueError, RuntimeError):
            pass  # A later search can retry loading the model.

    def encode_semantic_query(self, query: str, model_id: str) -> list[float]:
        if not self._semantic_venv_available():
            raise RuntimeError("画面搜索暂不可用")
        return self.visual_encoder.encode(query, model_id)

    def semantic_status(self) -> dict[str, Any]:
        model_id = semantic_index.DEFAULT_MODEL_ID
        available = self._semantic_venv_available()
        count = total = 0
        with closing(self.store.connect_readonly()) as connection:
            source_id = self.store.find_source_id(connection)
            ocr_status = ocr_semantic_index.index_status(connection, source_id, self.ocr_index_path or ocr_semantic_index.DEFAULT_INDEX_DB)
            clipstral_status = clipstral_index.clipstral_status(connection, source_id)
            if source_id is not None:
                count = semantic_index.indexed_count(connection, source_id, model_id)
                total = semantic_index.total_assets(connection, source_id)
        return {
            "ready": bool((count and available) or ocr_status["ready"] or clipstral_status["ready"]),
            "indexedCount": count, "totalAssets": total,
            "modelId": model_id, "venvAvailable": available, "ocrIndex": ocr_status,
            "clipstralStatus": clipstral_status,
        }

    def semantic_search(
        self, query: str, limit: int, min_score: float, *, category: str = "",
        year: str = "", has_note: bool = False, privacy: str = "",
        collection: bool = False, person_id: str = "", space: str = "all",
        gallery_shas: set[str] | None = None,
    ) -> dict[str, Any]:
        multimodel_insights.validate_space(space)
        if not query:
            raise ValueError("Semantic search query must be non-empty")
        if not math.isfinite(min_score):
            raise ValueError("Semantic search minScore must be finite")
        if category and category not in catalog.MAIN_CATEGORIES:
            raise ValueError("Unknown semantic search category")
        if year and not re.fullmatch(r"[0-9]{4}", year):
            raise ValueError("Semantic search year must be four digits")
        if privacy and privacy not in (*catalog.MANUAL_PRIVACY_TAGS, "unset"):
            raise ValueError("未知人工隐私标记")
        model_id = semantic_index.DEFAULT_MODEL_ID
        with closing(self.store.connect_readonly()) as connection:
            source_id = self.store.find_source_id(connection)
            count = semantic_index.indexed_count(connection, source_id, model_id) if source_id is not None else 0
            clipstral_count = semantic_index.indexed_count(connection, source_id, clipstral_index.MODEL_ID) if source_id is not None else 0
            index_db = self.store.ocr_index_path or ocr_semantic_index.DEFAULT_INDEX_DB
            ocr_status = ocr_semantic_index.index_status(connection, source_id, index_db)
            parsed = query_planner.parse_natural_query(query, connection, source_id) if source_id is not None else {"rawQuery": query, "softQuery": query, "constraints": {}}
        use_ocr = ocr_status["ready"] and not collection
        response = {"ready": False, "indexedCount": count, "query": query, "modelId": model_id,
                    "parsedQuery": parsed, "ocrIndex": ocr_status, "clipstralIndexedCount": clipstral_count, "items": []}
        if not count and not ocr_status["ready"] and not clipstral_count:
            return response
        constraints = parsed.get("constraints") or {}
        eff_year = year or constraints.get("year") or ""
        eff_loc = constraints.get("location") or ""
        if person_id and not re.fullmatch(r"[0-9]{1,18}", person_id):
            raise ValueError("人物编号无效")
        eff_person = person_id or constraints.get("personId") or ""
        eff_app = constraints.get("sourceApp") or ""
        soft_query = parsed.get("softQuery") or ""
        vector = None
        ocr_vector = None
        clipstral_vector = None
        if soft_query and count:
            try:
                vector = self.encode_semantic_query(soft_query, model_id)
            except Exception:
                pass
        if soft_query and clipstral_count:
            try:
                clipstral_vector = self.clipstral_encoder.encode(soft_query, clipstral_index.MODEL_ID)
            except Exception:
                pass
        if soft_query and vector is None and clipstral_vector is None and not ocr_status["ready"]:
            return dict(response, error="画面搜索暂不可用")
        if soft_query and use_ocr:
            try:
                ocr_vector = self.ocr_encoder.encode(soft_query, ocr_status["modelId"])
            except Exception:
                pass  # The sidecar can still answer lexical queries.
        with closing(self.store.connect_readonly()) as connection:
            connection.execute("BEGIN")
            filters = {"category": category, "year": eff_year, "has_note": has_note, "privacy": privacy, "space": space}
            image_shas = semantic_index.searchable_image_shas(
                connection, source_id, model_id=None if ocr_status["ready"] else model_id, **filters,
            ) if count or ocr_status["ready"] else set()
            clipstral_shas = semantic_index.searchable_asset_shas(
                connection, source_id, model_id=clipstral_index.MODEL_ID,
                video_extensions=clipstral_index.VIDEO_EXTENSIONS, **filters,
            ) if clipstral_vector is not None or (clipstral_count and not soft_query) else set()
            allowed_shas = image_shas | clipstral_shas
            if gallery_shas is not None:
                allowed_shas &= gallery_shas
            # Apply parsed hard constraints (location, person, source_app)
            if eff_loc and allowed_shas:
                loc_pat = f"%{eff_loc}%"
                loc_shas = {
                    str(r[0]) for r in connection.execute(
                        """SELECT sha256 FROM asset_metadata WHERE source_id = ?
                           AND (country_name LIKE ? OR admin1 LIKE ? OR city LIKE ? OR location_label LIKE ?)""",
                        (source_id, loc_pat, loc_pat, loc_pat, loc_pat),
                    ).fetchall()
                }
                allowed_shas &= loc_shas
            if eff_person and allowed_shas:
                per_shas = {
                    str(r[0]) for r in connection.execute(
                        "SELECT sha256 FROM face_detections WHERE source_id = ? AND cluster_id = ?",
                        (source_id, int(eff_person)),
                    ).fetchall()
                }
                allowed_shas &= per_shas
            if eff_app and allowed_shas:
                app_shas = {
                    str(r[0]) for r in connection.execute(
                        "SELECT sha256 FROM asset_metadata WHERE source_id = ? AND source_app = ?",
                        (source_id, eff_app),
                    ).fetchall()
                }
                allowed_shas &= app_shas

            top_limit = min(max(limit, 1), 200)
            if not allowed_shas:
                return dict(response, ready=True, items=[])

            if not soft_query:
                # Pure structured constraint query (e.g. "2025 日本 人物 1")
                matches = [(sha, 1.0) for sha in sorted(allowed_shas)[:top_limit]]
                items = self.store.semantic_cards(connection, source_id, matches)
                return dict(response, ready=True, items=items)

            candidate_limit = max(top_limit * 3, 250)
            base_matches = semantic_index.rank_cached_embeddings(
                connection, source_id, model_id, vector, allowed_shas=allowed_shas & image_shas,
                limit=candidate_limit, min_score=min_score,
            ) if vector is not None else []
            clipstral_rank = [sha for sha, _ in semantic_index.rank_cached_embeddings(
                connection, source_id, clipstral_index.MODEL_ID, clipstral_vector,
                allowed_shas=allowed_shas & clipstral_shas, limit=candidate_limit, min_score=min_score,
            )] if clipstral_vector is not None else []
            visual_floor = min_score if collection else 0.18
            match_sources: dict[str, str] = {}
            matches: list[tuple[str, float]] = []
            if use_ocr:
                lexical, dense, metadata = ocr_semantic_index.search_ocr_index(
                    index_db, source_id, soft_query, query_vector=ocr_vector, limit=candidate_limit,
                    allowed_shas=allowed_shas & image_shas, model_id=ocr_status["modelId"],
                )
                matches = ocr_semantic_index.fuse_ocr_and_visual(
                    lexical, dense, base_matches, query=soft_query, limit=top_limit,
                    exact_matches={sha for sha, value in metadata.items() if value["exactId"]},
                    match_sources=match_sources, min_visual_score=visual_floor,
                    clipstral_rank=clipstral_rank,
                )
                if len(matches) == top_limit:
                    items = self.store.semantic_cards(connection, source_id, matches, match_sources)
                    return dict(response, ready=True, items=items)

            # Keep tag and note matches available without giving them votes in OCR fusion.
            legacy_visual = []
            if not use_ocr:
                legacy_channels, _ = ocr_semantic_index.gate_fusion_channels(
                    [], [], base_matches, min_visual_score=visual_floor,
                )
                legacy_visual = legacy_channels.visual
            wd_rank: list[str] = []
            wd_keywords = query_planner.wd_aliases_for_query(soft_query)
            if wd_keywords:
                wd_counts: dict[str, int] = {}
                for kw in wd_keywords:
                    like_pat = f'%"{kw}"%'
                    for r in connection.execute(
                        """SELECT sha256 FROM specialized_analysis
                           WHERE source_id = ? AND analysis_kind = 'wd_tagger' AND status = 'succeeded'
                             AND (general_tags_json LIKE ? OR character_tags_json LIKE ?)
                           LIMIT 400""",
                        (source_id, like_pat, like_pat),
                    ).fetchall():
                        s = str(r[0])
                        if s in allowed_shas:
                            wd_counts[s] = wd_counts.get(s, 0) + 1
                wd_rank = [s for s, _ in sorted(wd_counts.items(), key=lambda kv: -kv[1])]

            ocr_rank: list[str] = []
            note_rank: list[str] = []
            q_lower = soft_query.strip().lower()
            if q_lower:
                pat = f"%{q_lower}%"
                if not collection and not use_ocr:
                    ocr_rank = [
                        str(r[0]) for r in connection.execute(
                            "SELECT sha256 FROM asset_ocr_text WHERE source_id = ? AND LOWER(full_text) LIKE ? LIMIT 200",
                            (source_id, pat),
                        ).fetchall() if str(r[0]) in allowed_shas
                    ]
                note_rank = [
                    str(r[0]) for r in connection.execute(
                        "SELECT sha256 FROM memory_notes WHERE source_id = ? AND LOWER(note) LIKE ? LIMIT 200",
                        (source_id, pat),
                    ).fetchall() if str(r[0]) in allowed_shas
                ]

            fused_rrf = query_planner.reciprocal_rank_fusion(
                {"siglip": legacy_visual, "clipstral": clipstral_rank if not use_ocr else [],
                 "wd": wd_rank, "ocr": ocr_rank, "note": note_rank},
                weights={"siglip": 0.75 if clipstral_rank else 1.0, "clipstral": 1.25,
                         "wd": 0.80, "ocr": 0.90, "note": 0.60},
                limit=top_limit,
            )
            fallback_scale = matches[-1][1] * 0.99 if matches else 1.0
            for sha, score, reasons in fused_rrf:
                if sha not in match_sources:
                    matches.append((sha, score * fallback_scale))
                    match_sources[sha] = "高清画面" if "clipstral" in reasons else {
                        "siglip": "画面相符", "wd": "标签匹配", "ocr": "文字匹配", "note": "备注匹配",
                    }[reasons[0]]
            items = self.store.semantic_cards(connection, source_id, matches[:top_limit], match_sources)
        return dict(response, ready=True, items=items)

    def browse_gallery(self, query: dict[str, list[str]], *, space: str, dates: bool = False) -> dict[str, Any]:
        def value(key: str, default: str = "") -> str:
            return query.get(key, [default])[0].strip()

        filters = {
            name: value(key) for name, key in {
                "content_type": "contentType", "album": "album", "analysis_kind": "analysisKind",
                "evidence_tag": "evidenceTag", "artwork_presence": "artworkPresence",
                "manual_artwork": "manualArtwork", "date_year": "dateYear", "date_month": "dateMonth",
                "date_day": "dateDay", "color": "color", "location": "location", "camera": "camera",
                "has_gps": "hasGps", "source_app": "sourceApp", "nsfw_level": "nsfwLevel",
                "person_id": "personId", "cross_filter": "crossFilter", "media_kind": "mediaKind", "category": "albumCategory", "album_location": "albumLocation",
            }.items()
        }
        filters.update({
            name: value(key) == "1" for name, key in {
                "hide_unanalyzed": "hideUnanalyzed", "has_note": "hasNote", "conflict": "conflict",
                "date_unknown": "dateUnknown", "ocr_only": "ocrPrivacyOnly", "sort_ranked": "sortRanked",
            }.items()
        })
        page_size = min(max(int(value("limit") or value("pageSize") or "60"), 1), 200)
        offset = int(value("offset") or "0")
        if not value("offset") and value("page"):
            offset = max(0, int(value("page")) - 1) * page_size
        search = value("search")
        collection = None
        if value("collectionId"):
            collection = self.store.get_smart_collection(value("collectionId"))
            if collection is None:
                raise ValueError("找不到这个主题")
        search_semantic = bool(search and value("searchMode") == "semantic")
        semantic = bool(collection or search_semantic)
        if value("eventId"):
            with closing(self.store.connect_readonly()) as connection:
                source_id = self.store.find_source_id(connection)
                events = events_and_value.detect_trips_and_events(
                    connection, source_id, space=space, include_members=True,
                ) if source_id is not None else []
            filters["event_shas"] = next((event["sha256s"] for event in events
                                           if event["id"] == value("eventId")), [])
        if value("patternId"):
            if not value("patternId").isdecimal():
                raise ValueError("模板编号无效")
            matches, _ = self.pattern_matches(int(value("patternId")), value("patternThreshold") or None, space)
            pattern_shas = {sha for sha, _ in matches}
            if "event_shas" in filters:
                pattern_shas.intersection_update(filters["event_shas"])
            filters["event_shas"] = sorted(pattern_shas)
        filters["focus_sha"] = value("focusSha")
        filters.update(
            status=value("status") or "all", search="" if search_semantic else search,
            analysis_status=value("analysisStatus") or "all",
            manual_privacy=value("privacy", value("manualPrivacy")),
            classification=value("classification") or ("all" if dates else "uncategorized"),
            date_source=value("dateSource") or "metadata", sort=value("sort") or "taken_desc",
            space=space,
        )
        within = value("withinDate")
        if within:
            match = re.fullmatch(r"(mtime|taken):([0-9]{4})(?:-([0-9]{2}))?|unknown", within)
            if not match:
                raise ValueError("日期范围无效")
            basis, year, month = match.groups()
            filters["within_dates"] = (("file-mtime" if basis == "mtime" else "metadata",
                                       year or "", month or "", "", within == "unknown"),)
        semantic_result: dict[str, Any] = {}
        if semantic:
            # Rank the same bounded set in all three views. Date navigation selects
            # from that ranking, so opening a month preserves the count on its cover.
            scope = {**filters, "date_year": "", "date_month": "", "date_day": "",
                     "date_unknown": False, "within_dates": ()}
            allowed = self.store.list_gallery(limit=1, offset=0, matching_shas=True, **scope)["sha256s"]
            if collection:
                semantic_result = self.semantic_search(
                    collection["queryText"], 200, collection["minScore"],
                    collection=True, space=space, gallery_shas=allowed,
                )
                if search_semantic and semantic_result["items"]:
                    semantic_result = self.semantic_search(
                        search, 200, 0.05, space=space,
                        gallery_shas={item["sha256"] for item in semantic_result["items"]},
                    )
            else:
                semantic_result = self.semantic_search(search, 200, 0.05, space=space, gallery_shas=allowed)
            filters["ranked"] = {item["sha256"]: item for item in semantic_result["items"]}
        if dates:
            filters["category"] = filters["category"] or value("category")
            report = self.store.list_dates(
                value("source") or "taken",
                covers=value("covers", "1") != "0", **filters,
            )
            return dict(report, **{k: semantic_result[k] for k in ("ready", "parsedQuery") if k in semantic_result})
        if semantic:
            result = self.store.list_gallery(
                limit=page_size, offset=offset, sha_only=value("shaOnly") == "1",
                ordered_all=value("overview") == "1", **filters,
            )
            return {**semantic_result, **result}
        return self.store.list_gallery(
            limit=page_size, offset=offset, sha_only=value("shaOnly") == "1",
            ordered_all=value("overview") == "1",
            cursor=value("cursor") if "cursor" in query else None, **filters,
        )

    def gallery_overview(self, query: dict[str, list[str]], *, space: str) -> dict[str, Any]:
        """Everything the 全景 view needs for the whole filtered list in one response."""
        shas = self.browse_gallery({**query, "overview": ["1"]}, space=space)["sha256s"]
        with closing(self._pattern_root_connection()) as db:
            db.execute("BEGIN")
            source_id = self.store.source_id(db)
            tiles = overview_tiles.tile_numbers(db, source_id)
            colors = {sha: json.loads(palette)[0] for sha, palette in db.execute(
                "SELECT sha256, palette_json FROM asset_colors WHERE source_id=? AND json_valid(palette_json)",
                (source_id,),
            ) if palette and palette != "[]"}
            visibility = self.patterns.visibility_for(db, source_id, self._pattern_root_connection)
        with self.patterns.visibility_lock:
            rows = dict(visibility.rows)
        key = (source_id, space)
        if key not in self.overview_warmed:
            self.overview_warmed.add(key)
            allowed = None if space == "all" else {sha for sha, row in rows.items() if row.active and row.fits(space)}
            threading.Thread(target=overview_tiles.prewarm, args=(
                self._pattern_root_connection, source_id, space, allowed, self.thumbnail_root,
                self.preview_root / "overview"), daemon=True).start()
        def hidden(sha):
            row = rows.get(sha)
            return row is not None and (row.risk > 0 or row.ocr)
        return {
            "count": len(shas), "shas": shas,
            "tiles": [tiles.get(sha, -1) for sha in shas],
            "colors": "".join((colors.get(sha) or "#202024")[1:7] for sha in shas),
            "protected": "".join("1" if hidden(sha) else "0" for sha in shas),
        }

    def overview_pack(self, body: dict[str, Any], *, space: str) -> bytes:
        shape, size, shas = body.get("shape"), body.get("size"), body.get("sha256s")
        if shape not in overview_tiles.TIERS or size not in ("m", "l"):
            raise ValueError("全景小图的形状或尺寸无效")
        if not isinstance(shas, list) or len(shas) > 160 or not all(
                isinstance(sha, str) and SHA256_RE.fullmatch(sha) for sha in shas):
            raise ValueError("每次最多取 160 张")
        allowed = None
        if space != "all":
            with closing(self._pattern_root_connection()) as db:
                db.execute("BEGIN")
                source_id = self.store.source_id(db)
                visibility = self.patterns.visibility_for(db, source_id, self._pattern_root_connection)
            with self.patterns.visibility_lock:
                allowed = visibility.allowed(space)
        wanted = [sha for sha in shas if allowed is None or sha in allowed]
        return overview_tiles.pack(self.overview_store.fetch(wanted, shape, size, self.thumbnail_root), shas)

    def overview_sheet(self, shape: str, size: str, sheet: int, *, space: str) -> Path:
        with closing(self._pattern_root_connection()) as db:
            db.execute("BEGIN")
            source_id = self.store.source_id(db)
            allowed = None
            if space != "all":
                visibility = self.patterns.visibility_for(db, source_id, self._pattern_root_connection)
                with self.patterns.visibility_lock:
                    allowed = set(visibility.allowed(space))
            target, _ = overview_tiles.build_sheet(db, source_id, space, shape, size, sheet, allowed,
                                                   self.thumbnail_root, self.preview_root / "overview")
        return target

    def visual_similar(self, sha256: str, limit: int, *, space: str = "all") -> dict[str, Any]:
        multimodel_insights.validate_space(space)
        with closing(self.store.connect_readonly()) as connection:
            connection.execute("BEGIN")
            source_id = self.store.find_source_id(connection)
            row = connection.execute(
                """SELECT model_id, vector_f16, dim FROM asset_embeddings
                   WHERE source_id = ? AND sha256 = ?
                   ORDER BY model_id = ? DESC, model_id = ? DESC, indexed_at DESC, model_id
                   LIMIT 1""",
                (source_id, sha256, clipstral_index.MODEL_ID, semantic_index.DEFAULT_MODEL_ID),
            ).fetchone()
            if row is None:
                return {"ready": False, "items": []}
            vector = semantic_index.unpack_vector_f16(row["vector_f16"], row["dim"])
            model_id = row["model_id"]
            allowed_shas = semantic_index.searchable_asset_shas(
                connection, source_id, model_id=model_id, space=space,
                video_extensions=clipstral_index.VIDEO_EXTENSIONS if model_id == clipstral_index.MODEL_ID else (),
            )
            matches = semantic_index.rank_cached_embeddings(
                connection, source_id, model_id, vector, allowed_shas=allowed_shas,
                exclude_sha=sha256, limit=min(max(limit, 1), 200),
            )
            items = self.store.semantic_cards(connection, source_id, matches)
        return {"ready": True, "sha256": sha256, "modelId": model_id, "items": items}

    def plan_output(
        self, target: str, category: str = "", sha256s: Any = None, scope: str = "all",
        classification: str = "categorized", nsfw_level: str = "",
        exclude_gray_false_positives: bool = False, include_wd_missed_nsfw: bool = False,
        prefer_vlm_arbiter: bool = False, *, pattern_id=None, pattern_threshold=None, rating="all",
    ) -> dict[str, Any]:
        classification = catalog.normalize_classification_scope(classification, default="categorized")
        nsfw_level = catalog.normalize_nsfw_level(nsfw_level)
        exclude_gray_false_positives = multimodel_insights.require_boolean(
            exclude_gray_false_positives, "排除灰区疑似误报",
        )
        include_wd_missed_nsfw = multimodel_insights.require_boolean(
            include_wd_missed_nsfw, "补入可能漏判的敏感插画",
        )
        prefer_vlm_arbiter = multimodel_insights.require_boolean(prefer_vlm_arbiter, "优先采用终审结论")
        if pattern_id is not None:
            if type(pattern_id) is not int or pattern_id < 1 or sha256s is not None:
                raise ValueError("请选择一个模板作为输出来源")
            matches, _ = self.pattern_matches(pattern_id, pattern_threshold, multimodel_insights.rating_space(rating))
            sha256s = [sha for sha, _ in matches]
            scope = "active"
            if not sha256s:
                raise ValueError("该模板暂时没有匹配结果")
        plan = self.store.plan_output(
            target, category, sha256s, scope, classification, nsfw_level,
            exclude_gray_false_positives, include_wd_missed_nsfw, prefer_vlm_arbiter,
            match_selection=pattern_id is not None,
        )
        plan_path = self.output_plan_root / f"{plan['planId']}.json"
        plan_path.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
        summary = {key: value for key, value in plan.items() if key != "items"}
        summary["sample"] = plan["items"][:20]
        return summary

    def execute_output(
        self, plan_id: str, exclude_gray_false_positives: bool = False,
        include_wd_missed_nsfw: bool = False, prefer_vlm_arbiter: bool = False,
    ) -> dict[str, Any]:
        if not re.fullmatch(r"[0-9a-f]{64}", str(plan_id or "")):
            raise ValueError("输出计划编号无效")
        plan_path = self.output_plan_root / f"{plan_id}.json"
        if not plan_path.is_file():
            raise FileNotFoundError("输出计划不存在或已过期")
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
        requested_rules = (
            multimodel_insights.require_boolean(
                exclude_gray_false_positives, "排除灰区疑似误报",
            ),
            multimodel_insights.require_boolean(
                include_wd_missed_nsfw, "补入可能漏判的敏感插画",
            ),
            multimodel_insights.require_boolean(prefer_vlm_arbiter, "优先采用终审结论"),
        )
        planned_rules = (
            multimodel_insights.require_boolean(
                plan.get("excludeGrayFalsePositives", False), "计划中的排除灰区疑似误报",
            ),
            multimodel_insights.require_boolean(
                plan.get("includeWdMissedNsfw", False), "计划中的补入可能漏判的敏感插画",
            ),
            multimodel_insights.require_boolean(plan.get("preferVlmArbiter", False), "计划中的终审纠正规则"),
        )
        if requested_rules != planned_rules:
            raise ValueError("纠正规则已变化，请重新生成计划")
        execution = self.store.execute_output(plan)
        manifest = copier.write_manifest(plan, execution, Path(str(plan["target"])))
        return {
            **execution["summary"],
            "manifestPath": str(manifest),
            "manifestDisplay": copier.display_path(str(manifest)),
            "results": execution["results"][:50],
        }

    @staticmethod
    def _retry_safe_parameters(parameters: dict[str, Any]) -> dict[str, Any]:
        """Keep only whitelisted scope fields; never SHAs, paths or batch ids."""
        allowed = (
            "album", "classification", "scope", "extension", "limit",
            "modelKey", "depth", "gpuLimit", "ocrMaxSide", "disputeMode",
        )
        safe: dict[str, Any] = {}
        for key in allowed:
            value = parameters.get(key)
            if value not in (None, ""):
                safe[key] = value
        return safe

    def retry_preview(self, task: str, parameters: Any) -> dict[str, Any]:
        """Validate a retry scope and return counts plus an expiry fingerprint.

        The fingerprint is derived from the *actual* current failure SHA set
        (plus profile versions, scope and parameters), not just the counts, so
        two scopes with equal totals but different content cannot share a
        preview token.
        """
        if not isinstance(parameters, dict):
            raise ValueError("任务参数必须是对象")
        if task not in RETRY_TASK_KINDS:
            raise ValueError("该任务不支持失败续跑预览")
        safe = self._retry_safe_parameters(parameters)
        # Reuse the same scope validators (not a copied whitelist) so an unknown
        # scope or unregistered album is rejected before any preview is shown.
        self.tasks._scope(safe)
        album_name = str(safe.get("album", "")).strip()
        count_parameters = dict(safe)
        if album_name:
            self.tasks._refresh_albums()
            if album_name not in self.tasks.albums:
                raise ValueError("相册名称未注册")
            count_parameters["albumPath"] = normalize_relative_path(self.tasks.albums[album_name])
        preview = self.store.retry_counts(task, count_parameters)
        preview["safeParameters"] = safe
        preview["executable"] = task in RETRY_EXACT_TASKS and not preview.get("truncated")
        if preview.get("truncated"):
            preview["executionNote"] = "失败范围超过预览上限，请缩小相册/分类/扩展名范围后再续跑。"
        elif task not in RETRY_EXACT_TASKS:
            preview["executionNote"] = "该任务的精确续跑尚未接入，避免误扫未分析或已成功内容。"
        canonical = json.dumps(preview, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        preview["fingerprint"] = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:32]
        preview["notes"] = [
            "只统计当前启用 profile 的当前失败；已被成功结果覆盖的旧错误不计入。",
            "已成功与未分析内容不会重复分析；文件缺失或明显解码失败列为不建议直接重试。",
        ]
        return preview

    def start_retry(
        self, task: str, parameters: Any, fingerprint: str, include_risky: bool = False,
    ) -> dict[str, Any]:
        """Re-verify the preview, then launch only the previewed failure SHAs."""
        preview = self.retry_preview(task, parameters)
        if str(fingerprint or "") != preview["fingerprint"]:
            raise ValueError("续跑预览已过期，请重新预览后再启动")
        if task not in RETRY_EXACT_TASKS:
            raise ValueError("该任务的精确续跑尚未接入，避免误扫未分析或已成功内容")
        if preview.get("truncated"):
            raise ValueError("失败范围超过预览上限，请缩小范围后重新预览")
        selected = [str(sha) for sha in preview.get("retryableShas", [])]
        if include_risky:
            selected.extend(str(sha) for sha in preview.get("riskyShas", []))
        selected = sorted(set(selected))
        if not selected:
            raise ValueError("当前范围没有可重试的失败项")
        launch = dict(preview["safeParameters"])
        # The server computes the exact bounded set and hands it to the trusted
        # worker entry point; no client-supplied SHA or path is ever used.
        launch["limit"] = len(selected)
        return self.tasks.start_retry_plan(task, launch, selected)

    def current_albums(self) -> list[dict[str, str]]:
        if self.album_registry_path is not None:
            self.albums = load_album_registry(self.album_registry_path, self.source_identity)
        if self.sub_scope:
            return [entry for entry in self.albums
                    if entry["path"] == self.sub_scope or entry["path"].startswith(self.sub_scope + "/")]
        return self.albums

    def ensure_thumbnail(self, sha256: str, force: bool = False) -> Path:
        target = self.thumbnail_root / f"{sha256}.jpg"
        if not force and self._valid_jpeg(target):
            return target
        with self.thumbnail_lock:
            if not force and self._valid_jpeg(target):
                return target
            target.unlink(missing_ok=True)
            source = self.store.source_path(sha256)
            descriptor, temporary_name = tempfile.mkstemp(prefix=f".{sha256}.", suffix=".jpg", dir=self.thumbnail_root)
            os.close(descriptor)
            temporary = Path(temporary_name)
            try:
                if source.suffix.lower() in {".heic", ".heif"} and (
                    shutil.which("heif-convert") or shutil.which("heif-thumbnailer") or shutil.which("ffmpeg")
                ):
                    ram_root = Path("/dev/shm")
                    if ram_root.is_dir():
                        with tempfile.TemporaryDirectory(
                            prefix="image-library-review-heif-", dir=ram_root,
                        ) as directory:
                            primary = Path(directory) / "primary.jpg"
                            decoded_ok = heif_decode.decode_heif(source, primary, quality=95)
                            if decoded_ok and primary.is_file() and shutil.which("ffmpeg"):
                                resized = subprocess.run([
                                    "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
                                    "-i", str(primary),
                                    "-vf", "scale=720:720:force_original_aspect_ratio=decrease",
                                    "-frames:v", "1", "-map_metadata", "-1", "-pix_fmt", "yuvj420p",
                                    str(temporary),
                                ], capture_output=True, timeout=60, check=False)
                                if resized.returncode == 0 and self._valid_jpeg(temporary):
                                    os.replace(temporary, target)
                                    return target
                commands: list[list[str]] = []
                if source.suffix.lower() in {".heic", ".heif"} and shutil.which("heif-thumbnailer"):
                    commands.append(["heif-thumbnailer", "-s", "720", str(source), str(temporary)])
                if shutil.which("ffmpeg"):
                    commands.append([
                        "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
                        "-i", str(source), "-vf", "scale=720:720:force_original_aspect_ratio=decrease",
                        "-frames:v", "1", "-map_metadata", "-1", "-pix_fmt", "yuvj420p", str(temporary),
                    ])
                for command in commands:
                    temporary.unlink(missing_ok=True)
                    result = subprocess.run(command, capture_output=True, timeout=60, check=False)
                    if result.returncode == 0 and self._valid_jpeg(temporary):
                        os.replace(temporary, target)
                        return target
                raise RuntimeError("本地缩略图生成失败")
            finally:
                temporary.unlink(missing_ok=True)

    def sanitized_image(self, sha256: str, fmt: str = "png") -> tuple[bytes, str, str]:
        """Return a metadata-stripped (no EXIF/GPS/XMP/IPTC) copy in memory without touching originals."""
        import io
        from PIL import Image, ImageOps

        original, content_type = self.original_image(sha256, False)
        if content_type.startswith("video/"):
            raise ValueError("视频暂不支持去隐私图片复制")
        fmt_norm = "jpg" if fmt.lower() in {"jpg", "jpeg"} else "png"
        with Image.open(original) as im:
            transposed = ImageOps.exif_transpose(im)
            icc = im.info.get("icc_profile")
            buffer = io.BytesIO()
            if fmt_norm == "jpg":
                rgb = transposed.convert("RGB") if transposed.mode not in ("RGB", "L") else transposed
                save_kwargs: dict[str, Any] = {"format": "JPEG", "quality": 94, "subsampling": 0}
                if icc:
                    save_kwargs["icc_profile"] = icc
                rgb.save(buffer, **save_kwargs)
                mime = "image/jpeg"
                ext = "jpg"
            else:
                rgba = transposed.convert("RGBA") if transposed.mode in ("P", "LA") else transposed
                save_kwargs = {"format": "PNG", "compress_level": 4}
                if icc:
                    save_kwargs["icc_profile"] = icc
                rgba.save(buffer, **save_kwargs)
                mime = "image/png"
                ext = "png"
        return buffer.getvalue(), mime, f"{sha256[:12]}_clean.{ext}"

    def original_image(self, sha256: str, force: bool = False) -> tuple[Path, str]:
        """Return a browser-readable original; HEIC/HEIF is decoded locally at full resolution."""
        source = self.store.source_path(sha256)
        extension = source.suffix.lower()
        video_types = {
            ".mp4": "video/mp4", ".webm": "video/webm",
            ".mov": "video/quicktime", ".m4v": "video/mp4",
        }
        if extension in video_types:
            return source, video_types[extension]
        if extension not in {".heic", ".heif"}:
            return source, mimetypes.guess_type(source.name)[0] or "application/octet-stream"
        target = self.full_resolution_root / f"{sha256}.jpg"
        if not force and self._valid_jpeg(target):
            return target, "image/jpeg"
        with self.thumbnail_lock:
            if not force and self._valid_jpeg(target):
                return target, "image/jpeg"
            target.unlink(missing_ok=True)
            descriptor, temporary_name = tempfile.mkstemp(
                prefix=f".{sha256}.", suffix=".jpg", dir=self.full_resolution_root,
            )
            os.close(descriptor)
            temporary = Path(temporary_name)
            try:
                if shutil.which("heif-convert") or shutil.which("heif-thumbnailer") or shutil.which("ffmpeg"):
                    ram_root = Path("/dev/shm")
                    temporary_root = ram_root if ram_root.is_dir() else self.full_resolution_root
                    with tempfile.TemporaryDirectory(prefix="image-library-detail-heif-", dir=temporary_root) as directory:
                        decoded_target = Path(directory) / "primary.jpg"
                        decoded_ok = heif_decode.decode_heif(source, decoded_target, quality=100)
                        decoded_candidates = [decoded_target, *sorted(Path(directory).glob("primary-*.jpg"))]
                        primary = next((path for path in decoded_candidates if self._valid_jpeg(path)), None)
                        if decoded_ok and primary is not None and shutil.which("ffmpeg"):
                            stripped = subprocess.run([
                                "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
                                "-i", str(primary), "-frames:v", "1", "-map_metadata", "-1",
                                "-map_chapters", "-1", "-q:v", "1", "-pix_fmt", "yuvj420p",
                                str(temporary),
                            ], capture_output=True, timeout=180, check=False)
                            if stripped.returncode == 0 and self._valid_jpeg(temporary):
                                os.replace(temporary, target)
                                return target, "image/jpeg"
                if shutil.which("ffmpeg"):
                    temporary.unlink(missing_ok=True)
                    result = subprocess.run([
                        "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
                        "-i", str(source), "-frames:v", "1", "-map_metadata", "-1",
                        "-q:v", "1", "-pix_fmt", "yuvj420p", str(temporary),
                    ], capture_output=True, timeout=180, check=False)
                    if result.returncode == 0 and self._valid_jpeg(temporary):
                        os.replace(temporary, target)
                        return target, "image/jpeg"
                raise RuntimeError("HEIC/HEIF 全分辨率本地解码失败")
            finally:
                temporary.unlink(missing_ok=True)

    @staticmethod
    def _valid_jpeg(path: Path) -> bool:
        if not path.is_file() or path.is_symlink() or path.stat().st_size < 4:
            return False
        with path.open("rb") as stream:
            return stream.read(3) == b"\xff\xd8\xff"

    def run(self, *, start_background_warmup: bool = False) -> None:
        application = self

        class Handler(BaseHTTPRequestHandler):
            server_version = "image-library-review/1"

            def log_message(self, format_string: str, *args: Any) -> None:
                return

            def _host_is_local(self) -> bool:
                host = self.headers.get("Host", "")
                return bool(re.fullmatch(r"(?:127\.0\.0\.1|localhost|\[::1\])(?::[0-9]+)?", host, re.I))

            def _client_is_allowed(self) -> bool:
                return self.client_address[0] in application.allowed_clients

            def _token(self, query: dict[str, list[str]]) -> str:
                return self.headers.get("X-Review-Token", "") or (query.get("token") or [""])[0]

            def _authorized(self, query: dict[str, list[str]]) -> bool:
                return self._client_is_allowed() and self._host_is_local() and hmac.compare_digest(self._token(query), application.token)

            def _headers(
                self, status: int, content_type: str, length: int, *,
                cache_control: str = "no-store", **extra_headers: str,
            ) -> None:
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(length))
                self.send_header("Cache-Control", cache_control)
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("X-Frame-Options", "DENY")
                self.send_header("Content-Security-Policy", "default-src 'self'; img-src 'self' blob:; style-src 'self'; script-src 'self'; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'")
                for name, value in extra_headers.items():
                    self.send_header(name, value)
                self.end_headers()

            def _bytes(
                self, status: int, payload: bytes, content_type: str, **headers: str,
            ) -> None:
                self._headers(status, content_type, len(payload), **headers)
                self.wfile.write(payload)

            def _original_file(self, path: Path, content_type: str) -> None:
                with path.open("rb") as stream:
                    size = os.fstat(stream.fileno()).st_size
                    start, end = 0, size - 1
                    status = HTTPStatus.OK
                    headers = {"Accept-Ranges": "bytes"}
                    ranges = self.headers.get_all("Range")
                    if ranges is not None:
                        match = re.fullmatch(r"bytes=([0-9]*)-([0-9]*)", ",".join(ranges).strip(), re.IGNORECASE)
                        try:
                            if not match or not any(match.groups()):
                                raise ValueError("Invalid byte range")
                            first, last = match.groups()
                            if first:
                                start = int(first)
                                if last:
                                    end = min(end, int(last))
                            else:
                                start = max(0, size - int(last))
                            if start > end:
                                raise ValueError("Unsatisfiable byte range")
                        except ValueError:
                            headers["Content-Range"] = f"bytes */{size}"
                            self._headers(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE, content_type, 0, **headers)
                            return
                        status = HTTPStatus.PARTIAL_CONTENT
                        headers["Content-Range"] = f"bytes {start}-{end}/{size}"
                    remaining = end - start + 1
                    stream.seek(start)
                    self._headers(status, content_type, remaining, **headers)
                    while remaining:
                        chunk = stream.read(min(remaining, 1024 * 1024))
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        remaining -= len(chunk)

            def _json(self, status: int, payload: Any) -> None:
                self._bytes(status, json.dumps(payload, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

            def _error(self, status: int, message: str) -> None:
                self._json(status, {"error": message})

            def _body(self) -> dict[str, Any]:
                if self._parsed_body is not None:
                    return self._parsed_body
                length = int(self.headers.get("Content-Length", "0"))
                if length < 0 or length > 1_000_000:
                    raise ValueError("请求内容过大")
                value = json.loads(self.rfile.read(length) or b"{}")
                if not isinstance(value, dict):
                    raise ValueError("请求内容必须是对象")
                self._parsed_body = value
                return value

            @staticmethod
            def _library_id(query):
                values = query.get("sourceId", []) + query.get("library", [])
                if any(len(query.get(key, [])) > 1 for key in ("sourceId", "library")) or len(set(values)) > 1:
                    raise ValueError("只能选择一个图库")
                if values and values[0] and not re.fullmatch(r"[1-9][0-9]{0,17}", values[0]):
                    raise ValueError("图库编号无效")
                return values[0] if values and values[0] else None

            @staticmethod
            def _scope(query, body=None):
                values = query.get("subScope", []) + query.get("sub", [])
                if any(len(query.get(key, [])) > 1 for key in ("subScope", "sub")) or len(set(values)) > 1:
                    raise ValueError("只能选择一个图库子作用域")
                body_scope = (body or {}).get("subScope")
                if body_scope is not None and (
                    not isinstance(body_scope, str) or (values and body_scope != values[0])
                ):
                    raise ValueError("图库子作用域无效")
                return values[0] if values else body_scope or ""

            def _save_privacy(self, sha256: str | None = None) -> None:
                body = self._body()
                if "tag" in body:
                    tag = body["tag"]
                    if tag is not None and tag not in ("", *catalog.MANUAL_PRIVACY_TAGS):
                        raise ValueError("未知人工隐私标记")
                    action = tag or "clear"
                elif "privateSelf" in body:
                    if not isinstance(body["privateSelf"], bool):
                        raise ValueError("无效的人工隐私标记请求")
                    action = "private_self" if body["privateSelf"] else "clear"
                else:
                    action = body.get("action", "")
                shas = [sha256] if sha256 else body.get("sha256s")
                if shas is None and "sha256" in body:
                    shas = [body["sha256"]]
                self._json(HTTPStatus.OK, self.app.store.save_privacy_decisions(shas, action))

            def do_GET(self) -> None:
                parsed = urlparse(self.path)
                raw_query = parse_qs(parsed.query, keep_blank_values=True)
                space = raw_query.get("space", ["all"])[0]
                query = {key: [value for value in values if value] for key, values in raw_query.items()}
                if not self._client_is_allowed() or not self._host_is_local():
                    self._error(HTTPStatus.FORBIDDEN, "只允许本机复核连接")
                    return
                path, page = application.static_asset(parsed.path)
                if path is not None:
                    if not path.is_file():
                        self._error(HTTPStatus.NOT_FOUND, "界面资源不存在")
                        return
                    content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
                    body = path.read_bytes()
                    if page:
                        meta_tag = f'<meta name="review-token" content="{application.token}">\n</head>'.encode("utf-8")
                        body = body.replace(b"</head>", meta_tag, 1)
                    self._bytes(HTTPStatus.OK, body, content_type)
                    return
                if not self._authorized(query):
                    self._error(HTTPStatus.FORBIDDEN, "本地复核令牌无效")
                    return
                try:
                    selected = self._library_id(query)
                    scope = self._scope(raw_query)
                    selected_id = int(selected) if selected else application.active_library_id
                    if parsed.path == "/api/libraries":
                        switcher = application.libraries.switcher(selected_id, scope, tree=query.get("tree") != ["0"])
                        for legacy in switcher["legacyLibraries"]:
                            legacy["historyAvailable"] = (application.runtime_root / "libraries" / str(legacy["id"])
                                                          / "task-history.json").is_file()
                        self._json(HTTPStatus.OK, switcher)
                        return
                    if parsed.path == "/api/libraries/children":
                        if selected_id is None:
                            raise ValueError("图库未注册")
                        self._json(HTTPStatus.OK, {"children": application.libraries.children(selected_id, scope)})
                        return
                    records_only = (parsed.path in {"/api/jobs", "/api/jobs/current", "/api/jobs/history", "/api/jobs/queue"}
                                    or bool(re.fullmatch(r"/api/jobs/history/[0-9a-f]{32}/log", parsed.path)))
                    self.app = application.for_library(selected, scope, records_only=records_only)
                    scope = self.app.sub_scope
                    v2_rating = "rating" in raw_query
                    if v2_rating:
                        space = multimodel_insights.rating_space(raw_query["rating"][0])
                    if parsed.path == "/api/trash":
                        with closing(self.app.store.connect_readonly()) as db:
                            source_id = self.app.store.source_id(db)
                        self._json(HTTPStatus.OK, self.app.trash.list(source_id))
                    elif parsed.path == "/api/settings/trash":
                        self._json(HTTPStatus.OK, {"path": str(application.trash.root())})
                    elif parsed.path == "/api/background":
                        self._json(HTTPStatus.OK, application.background.snapshot())
                    elif parsed.path == "/api/transfers/targets":
                        self._json(HTTPStatus.OK, self.app.transfer_targets())
                    elif parsed.path in ("/api/transfers/history", "/api/transfers/pending"):
                        with closing(self.app.store.connect_readonly()) as db:
                            source_id = self.app.store.source_id(db)
                        if parsed.path.endswith("/history"):
                            self._json(HTTPStatus.OK, {"items": self.app.transfers.history(source_id)})
                        else:
                            template_id = query.get("templateId", [None])[0]
                            self._json(HTTPStatus.OK, {"batch": self.app.transfer_pending(
                                source_id, int(template_id) if template_id is not None else None,
                            )})
                    elif transfer_match := re.fullmatch(r"/api/transfers/([a-f0-9]{32})", parsed.path):
                        with closing(self.app.store.connect_readonly()) as db:
                            source_id = self.app.store.source_id(db)
                        self._json(HTTPStatus.OK, self.app.transfer_status(source_id, transfer_match[1]))
                    elif parsed.path == "/api/history/recent":
                        self._json(HTTPStatus.OK, self.app.store.recent_operation_history(
                            raw_query.get("kind", ["all"])[0], int(raw_query.get("limit", ["50"])[0]),
                        ))
                    elif parsed.path == "/api/config":
                        self._json(HTTPStatus.OK, {
                            "taxonomy": self.app.store.taxonomy,
                            "library": self.app.library_name,
                            "scopeCapabilities": {
                                "archiveWrite": not scope, "libraryMaintenance": not scope,
                                "personClustering": not scope, "subScope": scope,
                            },
                            "albums": self.app.current_albums(),
                            "tasks": (self.app.tasks.task_catalog() if v2_rating else
                                      [task for task in self.app.tasks.specs() if task["name"] not in TOOLS]),
                            "organization": {
                                "categories": [
                                    {"key": key, "label": catalog.MAIN_CATEGORY_LABELS[key]}
                                    for key in catalog.MAIN_CATEGORIES
                                ],
                                "statuses": [
                                    {"key": key, "label": catalog.ORGANIZATION_STATUS_LABELS[key]}
                                    for key in catalog.ORGANIZATION_STATUSES
                                ],
                                "classifications": [
                                    {"key": key, "label": catalog.CLASSIFICATION_SCOPE_LABELS[key]}
                                    for key in catalog.CLASSIFICATION_SCOPES
                                ],
                            },
                            "specializedModels": [
                                {key: model[key] for key in ("key", "id", "revision", "label", "installed")}
                                for model in specialized_model_specs()
                            ],
                        })
                    elif parsed.path == "/api/patterns":
                        with closing(self.app.store.connect_readonly()) as db:
                            templates = self.app.patterns.list(db, self.app.store.source_id(db))
                        self._json(HTTPStatus.OK, {"templates": templates})
                    elif parsed.path == "/api/patterns/version":
                        self._json(HTTPStatus.OK, {"version": self.app.pattern_version()})
                    elif score_match := re.fullmatch(r"/api/patterns/([0-9]+)/scores", parsed.path):
                        floor = threshold_value(query.get("floor", [DEFAULT_SCORE_FLOOR])[0])
                        self._json(HTTPStatus.OK, self.app.pattern_scores(int(score_match[1]), space, floor,
                                                                         query.get("defaults") == ["1"]))
                    elif parsed.path == "/api/patterns/candidates":
                        limit = min(120, max(1, int(query.get("limit", ["24"])[0])))
                        offset = max(0, int(query.get("offset", ["0"])[0]))
                        with closing(self.app.store.connect_readonly()) as db:
                            shas = self.app.patterns.candidates(db, self.app.store.source_id(db), space, query.get("search", [""])[0][:512], offset, limit + 1)
                        self._json(HTTPStatus.OK, {"items": self.app.pattern_cards([(sha, 1) for sha in shas[:limit]], space),
                                                  "more": len(shas) > limit})
                    elif group_view := re.fullmatch(r"/api/patterns/([0-9]+)/(unclaimed|suggestions)", parsed.path):
                        limit = min(120, max(1, int(query.get("limit", ["120"])[0])))
                        offset = max(0, int(query.get("offset", ["0"])[0]))
                        self._json(HTTPStatus.OK, self.app.pattern_group(
                            int(group_view[1]), group_view[2], space, offset, limit))
                    elif sample_thumb := re.fullmatch(r"/api/patterns/([0-9]+)/samples/([a-f0-9]{64})[.]jpg", parsed.path):
                        thumbnail = self.app.pattern_sample_thumbnail(int(sample_thumb[1]), sample_thumb[2], space)
                        self._bytes(HTTPStatus.OK, thumbnail.read_bytes(), "image/jpeg",
                                    cache_control="no-store", Vary="X-Review-Token")
                    elif sample_match := re.fullmatch(r"/api/patterns/([0-9]+)/samples", parsed.path):
                        self._json(HTTPStatus.OK, {"items": self.app.pattern_samples(int(sample_match[1]), space)})
                    elif pattern_match := re.fullmatch(r"/api/patterns/([0-9]+)/matches", parsed.path):
                        matches, anchors = self.app.pattern_matches(int(pattern_match[1]),
                            query.get("threshold", [None])[0], space)
                        if query.get("shaOnly") == ["1"]:
                            self._json(HTTPStatus.OK, {"sha256s": [sha for sha, _ in matches]})
                        else:
                            limit = min(120, max(1, int(query.get("limit", ["48"])[0])))
                            offset = max(0, int(query.get("offset", ["0"])[0]))
                            self._json(HTTPStatus.OK, {"total": len(matches), "anchors": anchors,
                                "items": self.app.pattern_cards(matches[offset:offset + limit], space)})
                    elif parsed.path == "/api/stats":
                        self._json(HTTPStatus.OK, self.app.store.stats(space))
                    elif parsed.path == "/api/overview":
                        self._json(HTTPStatus.OK, self.app.store.overview(space))
                    elif parsed.path == "/api/queues":
                        self._json(HTTPStatus.OK, self.app.store.queue_overview(space))
                    elif parsed.path == "/api/review/batch-suggestions":
                        filters = parse_qs(parsed.query, keep_blank_values=True)
                        self._json(HTTPStatus.OK, self.app.store.batch_suggestions(
                            filters.get("queue", ["open"])[0],
                            filters.get("category", [None])[0],
                            int(filters.get("limit", ["60"])[0]),
                            int(filters.get("offset", ["0"])[0]),
                            space=space, extended_queues=v2_rating,
                        ))
                    elif parsed.path in {"/api/albums", "/api/organization/counts"}:
                        result = self.app.store.organization_counts(
                            (query.get("scope") or ["all"])[0],
                            (query.get("classification") or [""])[0].strip(),
                            space=space,
                        )
                        self._json(HTTPStatus.OK, self.app.store.protect_v2_covers(result) if v2_rating else result)
                    elif parsed.path == "/api/organization":
                        self._json(HTTPStatus.OK, self.app.store.list_organization(
                            (query.get("scope") or ["all"])[0],
                            (query.get("status") or [""])[0].strip(),
                            (query.get("category") or [""])[0].strip(),
                            (query.get("search") or [""])[0].strip(),
                            (query.get("sort") or ["recent"])[0],
                            int((query.get("limit") or ["60"])[0]),
                            int((query.get("offset") or ["0"])[0]),
                            (query.get("classification") or [""])[0].strip(),
                            (query.get("hideUnanalyzed") or ["0"])[0] == "1",
                            (query.get("dateSource") or ["metadata"])[0].strip(),
                            (query.get("dateYear") or [""])[0].strip(),
                            (query.get("dateMonth") or [""])[0].strip(),
                            (query.get("dateDay") or [""])[0].strip(),
                            (query.get("dateUnknown") or ["0"])[0] == "1",
                            space=space,
                        ))
                    elif parsed.path == "/api/timings":
                        self._json(HTTPStatus.OK, self.app.tasks.timings.snapshot())
                    elif parsed.path == "/api/failures":
                        self._json(HTTPStatus.OK, self.app.store.failure_report(
                            (query.get("checkFiles") or ["0"])[0] == "1",
                        ))
                    elif parsed.path == "/api/archive/batches":
                        self._json(HTTPStatus.OK, self.app.store.list_archive_batches())
                    elif parsed.path == "/api/archive/items":
                        self._json(HTTPStatus.OK, self.app.store.list_archive_items(
                            (query.get("category") or [""])[0],
                            (query.get("search") or [""])[0].strip(),
                            (query.get("evidenceTag") or [""])[0].strip(),
                            (query.get("sensitivity") or [""])[0].strip(),
                            (query.get("conflict") or ["0"])[0] == "1",
                            int((query.get("limit") or ["60"])[0]),
                            int((query.get("offset") or ["0"])[0]),
                            (query.get("manualPrivacy") or [""])[0].strip(),
                            space=space,
                        ))
                    elif re.fullmatch(r"/api/archive/batches/\d+", parsed.path):
                        batch_id = int(parsed.path.rsplit("/", 1)[1])
                        self._json(HTTPStatus.OK, self.app.store.archive_batch_detail(batch_id, space=space))
                    elif parsed.path == "/api/evidence-facets":
                        self._json(HTTPStatus.OK, self.app.store.evidence_facets())
                    elif parsed.path == "/api/semantic-status":
                        self._json(HTTPStatus.OK, self.app.semantic_status())
                    elif parsed.path == "/api/semantic-search":
                        if raw_query.get("searchMode") == ["semantic"]:
                            self._json(HTTPStatus.OK, self.app.browse_gallery(raw_query, space=space))
                        else:
                            self._json(HTTPStatus.OK, self.app.semantic_search(
                                (query.get("q") or [""])[0].strip(),
                                int((query.get("limit") or ["60"])[0]),
                                float((query.get("minScore") or ["0.05"])[0]),
                                category=(query.get("category") or query.get("contentType") or [""])[0].strip(),
                                year=(query.get("year") or [""])[0].strip(),
                                has_note=(query.get("hasNote") or [""])[0].strip().lower() in {"1", "true"},
                                privacy=(query.get("privacy") or [""])[0].strip(),
                                person_id=(query.get("personId") or [""])[0].strip(),
                                space=space,
                            ))
                    elif parsed.path == "/api/smart-collections":
                        self._json(HTTPStatus.OK, self.app.store.list_smart_collections())
                    elif re.fullmatch(r"/api/smart-collections/[0-9]+/cover", parsed.path):
                        collection = self.app.store.get_smart_collection(parsed.path.split("/")[3])
                        if collection is None:
                            self._error(HTTPStatus.NOT_FOUND, "找不到这个主题")
                        else:
                            matches = self.app.semantic_search(
                                collection["queryText"], 1, collection["minScore"],
                                collection=True, space="safe",
                                gallery_shas=self.app.store.safe_cover_hashes(),
                            )
                            cover = next((item["sha256"] for item in matches["items"]), "")
                            self._json(HTTPStatus.OK, {"coverSha256": cover})
                    elif re.fullmatch(r"/api/smart-collections/[0-9]+/items", parsed.path):
                        multimodel_insights.validate_space(space)
                        collection = self.app.store.get_smart_collection(parsed.path.split("/")[3])
                        if collection is None:
                            self._error(HTTPStatus.NOT_FOUND, "找不到这个主题")
                        else:
                            result = self.app.semantic_search(
                                collection["queryText"], int((query.get("limit") or ["60"])[0]),
                                collection["minScore"], collection=True, space=space,
                            )
                            self._json(HTTPStatus.OK, dict(result, collection=collection))
                    elif parsed.path == "/api/spectrum":
                        self._json(HTTPStatus.OK, self.app.store.list_spectrum(raw_query))
                    elif parsed.path == "/api/gallery":
                        self._json(HTTPStatus.OK, self.app.browse_gallery(raw_query, space=space))
                    elif parsed.path == "/api/people":
                        result = self.app.store.list_people(
                            space, active_only=v2_rating,
                            include_illustrated=raw_query.get("includeIllustrated", [""])[0] == "1",
                        )
                        self._json(HTTPStatus.OK, self.app.store.protect_v2_covers(result) if v2_rating else result)
                    elif parsed.path == "/api/events":
                        result = self.app.store.list_events(space)
                        self._json(HTTPStatus.OK, self.app.store.protect_v2_covers(result) if v2_rating else result)
                    elif parsed.path == "/api/places":
                        result = self.app.store.list_places(space)
                        self._json(HTTPStatus.OK, self.app.store.protect_v2_covers(result) if v2_rating else result)
                    elif parsed.path == "/api/gallery/overview":
                        self._json(HTTPStatus.OK, self.app.gallery_overview(raw_query, space=space))
                    elif sheet_match := re.fullmatch(r"/api/overview/(square|wide)/(s)/([0-9]{1,5})[.]jpg", parsed.path):
                        sheet = self.app.overview_sheet(sheet_match[1], sheet_match[2], int(sheet_match[3]), space=space)
                        self._bytes(HTTPStatus.OK, sheet.read_bytes(), "image/jpeg",
                                    cache_control="private, max-age=300", Vary="X-Review-Token")
                    elif parsed.path in {"/api/dates", "/api/gallery/dates"}:
                        result = self.app.browse_gallery(raw_query, space=space, dates=True)
                        self._json(HTTPStatus.OK, self.app.store.protect_v2_covers(result) if v2_rating else result)
                    elif parsed.path == "/api/duplicates":
                        mode = (query.get("mode") or ["phash"])[0]
                        limit = int((query.get("limit") or ["50"])[0])
                        offset = int((query.get("offset") or ["0"])[0])
                        if mode == "semantic":
                            duplicates = self.app.store.list_semantic_duplicates(
                                limit, offset, min_similarity=(query.get("minSimilarity") or ["0.94"])[0],
                                space=space if v2_rating else raw_query.get("space", ["sfw"])[0] or "sfw",
                            )
                        elif mode == "phash":
                            duplicates = self.app.store.list_duplicates(
                                int((query.get("maxDistance") or ["6"])[0]), limit, offset, space=space,
                            )
                        else:
                            raise ValueError("未知比对方式")
                        self._json(HTTPStatus.OK, self.app.store.protect_v2_duplicates(duplicates) if v2_rating else duplicates)
                    elif parsed.path == "/api/insights":
                        self._json(HTTPStatus.OK, self.app.store.insights(space))
                    elif parsed.path == "/api/similar":
                        similar = self.app.store.list_similar(
                            (query.get("sha256") or [""])[0].strip(),
                            (query.get("album") or [""])[0].strip(),
                            (query.get("classification") or ["all"])[0].strip(),
                            (query.get("hideUnanalyzed") or ["0"])[0] == "1",
                            int((query.get("maxDistance") or ["6"])[0]),
                            int((query.get("limit") or ["12"])[0]),
                            int((query.get("offset") or ["0"])[0]),
                            space=space,
                        )
                        if v2_rating:
                            self.app.store.protect_v2_duplicates({"groups": [{"items": similar.get("candidates", [])}]})
                        self._json(HTTPStatus.OK, similar)
                    elif parsed.path == "/api/memory-notes":
                        sha256 = (query.get("sha256") or [""])[0]
                        self._json(HTTPStatus.OK, {
                            "note": self.app.store.get_memory_note(sha256),
                        })
                    elif hq_match := re.fullmatch(r"/api/preview/([0-9a-f]{64})", parsed.path):
                        sha256 = hq_match.group(1)
                        if query.get("tier", ["hq"]) != ["hq"]:
                            raise ValueError("未知预览档位")
                        if not self.app.store.preview_in_scope(sha256, space):
                            self._error(HTTPStatus.NOT_FOUND, "当前空间中找不到这张图片")
                        else:
                            cached = hq_cache.hq_cache_path(sha256, self.app.hq_cache_root)
                            hit = self.app._valid_jpeg(cached)
                            preview = cached if hit else self.app.thumbnail_root / f"{sha256}.jpg"
                            if not hit and not self.app._valid_jpeg(preview):
                                self._error(HTTPStatus.NOT_FOUND, "暂无已缓存的预览")
                            else:
                                self._bytes(
                                    HTTPStatus.OK, preview.read_bytes(), "image/jpeg",
                                    cache_control="private, max-age=300" if hit else "private, max-age=15",
                                    Vary="X-Review-Token", **{"X-Preview-Source": "hq-cache" if hit else "thumbnail"},
                                )
                    elif preview_match := re.fullmatch(r"/api/items/([0-9a-f]{64})/review-preview", parsed.path):
                        from io import BytesIO
                        from PIL import Image, ImageOps

                        original, _mime = self.app.original_image(preview_match.group(1))
                        with Image.open(original) as source:
                            preview = ImageOps.exif_transpose(source)
                            preview.thumbnail((1600, 1600))
                            data = BytesIO()
                            preview.convert("RGB").save(data, format="JPEG", quality=88)
                        self._bytes(HTTPStatus.OK, data.getvalue(), "image/jpeg", cache_control="private, max-age=3600")
                    elif evidence_match := re.fullmatch(r"/api/items/([0-9a-f]{64})/(ocr-snippets|exif)", parsed.path):
                        sha256, evidence = evidence_match.groups()
                        try:
                            self.app.store.get_gallery_item(sha256, space)
                        except FileNotFoundError:
                            self._error(HTTPStatus.NOT_FOUND, "当前空间中找不到这张图片")
                        else:
                            if evidence == "ocr-snippets":
                                payload = {"lines": self.app.store.ocr_snippets(sha256)}
                            else:
                                include_gps = query.get("includeGps") == ["1"]
                                capture = query.get("capture") == ["1"]
                                payload = {"tags": self.app.store.original_exif(
                                    sha256, include_gps=include_gps, capture=capture
                                )}
                            self._json(HTTPStatus.OK, payload)
                    elif visual_match := re.fullmatch(r"/api/items/([0-9a-f]{64})/visual-similar", parsed.path):
                        self._json(HTTPStatus.OK, self.app.visual_similar(
                            visual_match.group(1), int((query.get("limit") or ["24"])[0]),
                            space=space,
                        ))
                    elif parsed.path.startswith("/api/items/") and parsed.path.count("/") == 3:
                        sha256 = unquote(parsed.path[len("/api/items/"):])
                        try:
                            item = self.app.store.get_gallery_item(
                                sha256, space, v2_detail=query.get("detail") == ["1"],
                            )
                        except FileNotFoundError:
                            self._error(HTTPStatus.NOT_FOUND, "当前空间中找不到这张图片")
                        else:
                            self._json(HTTPStatus.OK, item)
                    elif parsed.path == "/api/items":
                        self._json(HTTPStatus.OK, self.app.store.list_items(
                            (query.get("queue") or ["open"])[0],
                            int((query.get("limit") or ["50"])[0]),
                            int((query.get("offset") or ["0"])[0]),
                            (query.get("search") or [""])[0].strip(),
                            (query.get("crossFilter") or [""])[0].strip(),
                            space=space, privacy=(query.get("privacy") or [""])[0].strip(),
                        ))
                    elif parsed.path.startswith("/faces/") and parsed.path.endswith(".jpg"):
                        rel = unquote(parsed.path[len("/faces/"):])
                        if not re.fullmatch(r"[0-9a-f]{2}/[0-9a-f]{64}_\d+\.jpg", rel):
                            self._json(HTTPStatus.BAD_REQUEST, {"error": "无效的人脸缩略图路径"})
                            return
                        if not self.app.store.preview_in_scope(rel.split("/")[1][:64], space):
                            raise FileNotFoundError("当前图库中找不到这张图片")
                        face_file = (Path.home() / ".local/share/image-library/faces" / rel).resolve()
                        face_root = (Path.home() / ".local/share/image-library/faces").resolve()
                        if not face_file.is_relative_to(face_root) or not face_file.is_file():
                            self._json(HTTPStatus.NOT_FOUND, {"error": "人脸缩略图不存在"})
                            return
                        self._bytes(
                            HTTPStatus.OK, face_file.read_bytes(), "image/jpeg",
                            cache_control="private, max-age=86400",
                            Vary="X-Review-Token",
                        )
                    elif parsed.path.startswith("/thumb/") and parsed.path.endswith(".jpg"):
                        sha256 = unquote(parsed.path[len("/thumb/"):-4])
                        if not SHA256_RE.fullmatch(sha256):
                            raise ValueError("无效的缩略图标识")
                        if not self.app.store.preview_in_scope(sha256, space):
                            raise FileNotFoundError("当前图库中找不到这张图片")
                        refresh = (query.get("refresh") or ["0"])[0] == "1"
                        thumbnail = self.app.ensure_thumbnail(sha256, refresh)
                        self._bytes(
                            HTTPStatus.OK, thumbnail.read_bytes(), "image/jpeg",
                            cache_control="no-store" if refresh else "private, max-age=86400",
                            Vary="X-Review-Token",
                        )
                    elif parsed.path.startswith("/sanitized/"):
                        sha256 = unquote(parsed.path[len("/sanitized/"):])
                        if not SHA256_RE.fullmatch(sha256):
                            raise ValueError("无效的图片标识")
                        fmt = (query.get("format") or ["png"])[0].strip().lower()
                        download = (query.get("download") or ["0"])[0] == "1"
                        payload, mime, filename = self.app.sanitized_image(sha256, fmt)
                        extra_headers: dict[str, str] = {"Vary": "X-Review-Token"}
                        if download:
                            extra_headers["Content-Disposition"] = f'attachment; filename="{filename}"'
                        self._bytes(
                            HTTPStatus.OK, payload, mime,
                            cache_control="no-store",
                            **extra_headers,
                        )
                    elif parsed.path.startswith("/original/"):
                        sha256 = unquote(parsed.path[len("/original/"):])
                        if not SHA256_RE.fullmatch(sha256):
                            raise ValueError("无效的原图标识")
                        original, content_type = self.app.original_image(
                            sha256, (query.get("refresh") or ["0"])[0] == "1"
                        )
                        self._original_file(original, content_type)
                    elif parsed.path == "/api/jobs":
                        self._json(HTTPStatus.OK, self.app.jobs_view(include_raw=query.get("raw") == ["1"]))
                    elif parsed.path == "/api/jobs/queue":
                        self._json(HTTPStatus.OK, {"queue": self.app.tasks.jobs_snapshot()["queue"]})
                    elif parsed.path == "/api/jobs/current":
                        self._json(HTTPStatus.OK, self.app._task_results([self.app.tasks.snapshot()])[0])
                    elif parsed.path == "/api/jobs/history":
                        self._json(HTTPStatus.OK, {"version": 1, "entries": self.app.jobs_view()["history"]})
                    elif job_log := re.fullmatch(r"/api/jobs/history/([0-9a-f]{32})/log", parsed.path):
                        self._json(HTTPStatus.OK, {"log": self.app.job_log(job_log[1], (query.get("legacySourceId") or [None])[0])})
                    elif parsed.path == "/api/preflight":
                        include_plan = (query.get("plan") or [""])[0] == "1"
                        fields = (
                            "modelKey", "gpuLimit", "limit", "album", "scope", "classification", "extension",
                            "orientationMode", "ocrSelection", "inputQuality", "mediaMode", "disputeMode",
                            "sourceTier", "processedWidth", "manifestPaths",
                        ) if include_plan else ("modelKey", "gpuLimit")
                        self._json(HTTPStatus.OK, self.app.preflight.check(
                            (query.get("task") or [""])[0],
                            {key: query[key][0] for key in fields if key in query},
                            include_plan=include_plan,
                            refresh=include_plan and (query.get("refresh") or [""])[0] == "1",
                        ))
                    elif parsed.path == "/api/health":
                        self._json(HTTPStatus.OK, {"status": "ok"})
                    else:
                        self._error(HTTPStatus.NOT_FOUND, "接口不存在")
                except (ValueError, FileNotFoundError) as error:
                    self._error(HTTPStatus.BAD_REQUEST, str(error))
                except ConnectionError:
                    return
                except Exception:
                    self._error(HTTPStatus.INTERNAL_SERVER_ERROR, "本地复核操作失败")

            def do_POST(self) -> None:
                parsed = urlparse(self.path)
                query = parse_qs(parsed.query, keep_blank_values=True)
                self._parsed_body = None
                if not self._authorized(query):
                    self._error(HTTPStatus.FORBIDDEN, "本地复核令牌无效")
                    return
                try:
                    selected = self._library_id(query)
                    scope = self._scope(query, self._body())
                    self.app = application.for_library(selected, scope, records_only=parsed.path in {
                        "/api/jobs/current/cancel", "/api/jobs/cancel",
                    })
                    scope = self.app.sub_scope
                    if parsed.path == "/api/overview/pack":
                        space = multimodel_insights.rating_space(query.get("rating", ["safe"])[0])
                        self._bytes(HTTPStatus.OK, self.app.overview_pack(self._body(), space=space),
                                    "application/octet-stream", cache_control="no-store")
                        return
                    if parsed.path == "/api/patterns/cards":
                        body = self._body()
                        shas = selected_hashes(body)
                        if len(shas) > 120:
                            raise ValueError("每次最多加载 120 张图片")
                        space = multimodel_insights.rating_space(query.get("rating", ["safe"])[0])
                        self._json(HTTPStatus.OK, {"items": self.app.pattern_cards([(sha, None) for sha in shas], space)})
                        return
                    if parsed.path == "/api/transfers/preview":
                        space = multimodel_insights.rating_space(query.get("rating", ["safe"])[0])
                        self._json(HTTPStatus.CREATED, self.app.transfer_preview(self._body(), space))
                        return
                    if transfer_match := re.fullmatch(r"/api/transfers/([a-f0-9]{32})/(run|stop|revert)", parsed.path):
                        with closing(self.app.store.connect_readonly()) as db:
                            source_id = self.app.store.source_id(db)
                        self._json(HTTPStatus.ACCEPTED, self.app.transfer_control(
                            source_id, transfer_match[1], transfer_match[2], self._body(),
                        ))
                        return
                    if parsed.path == "/api/libraries":
                        if scope:
                            raise ValueError("请在图库总览维护图库")
                        body = self._body()
                        activate = body.get("activate", True)
                        if type(activate) is not bool:
                            raise ValueError("切换选项必须为布尔值")
                        with application.library_lock:
                            source_id, registered_scope = application.libraries.register(
                                body.get("path"), body.get("name"), application.trash.root(),
                            )
                            if activate:
                                application.select_library(source_id)
                        self._json(HTTPStatus.CREATED, {"id": source_id, "subScope": registered_scope, "active": activate})
                        return
                    if library_match := re.fullmatch(r"/api/libraries/([0-9]+)", parsed.path):
                        if scope:
                            raise ValueError("请在图库总览维护图库")
                        self._json(HTTPStatus.OK, application.maintain_library(int(library_match[1]), self._body()))
                        return
                    if pattern_action := re.fullmatch(
                        r"/api/patterns/([0-9]+)/(move|prune-plan|prune|prune-restore)", parsed.path,
                    ):
                        self._json(HTTPStatus.OK, self.app.pattern_action(
                            int(pattern_action[1]), pattern_action[2], self._body()))
                        return
                    if pattern_match := re.fullmatch(r"/api/patterns(?:/([0-9]+))?", parsed.path):
                        template_id = int(pattern_match[1]) if pattern_match[1] is not None else None
                        with closing(self.app.store.connect()) as db:
                            template = self.app.patterns.save(db, self.app.store.source_id(db),
                                                              template_id, self._body())
                        self._json(HTTPStatus.CREATED if template_id is None else HTTPStatus.OK, template)
                        return
                    if parsed.path == "/api/libraries/active":
                        body_id = self._body().get("sourceId")
                        requested_scope = self._scope(query, self._body())
                        self._json(HTTPStatus.OK, application.select_library(body_id, requested_scope))
                        return
                    if parsed.path == "/api/background":
                        enabled = self._body().get("enabled")
                        if not isinstance(enabled, bool):
                            raise ValueError("请说明开或关")
                        self._json(HTTPStatus.OK, application.background.set_enabled(enabled))
                        return
                    if parsed.path == "/api/settings/trash":
                        if scope:
                            raise ValueError("请在图库总览设置项目回收站")
                        with application.library_lock:
                            path = application.trash.configure(self._body().get("path"))
                        self._json(HTTPStatus.OK, {"path": path})
                        return
                    if scope and (parsed.path.startswith("/api/archive/batches") or parsed.path == "/api/settings/trash"):
                        raise ValueError("请在图库总览执行此维护操作")
                    if parsed.path in {"/api/trash/move", "/api/trash/restore", "/api/trash/empty",
                                       "/api/trash/retry", "/api/assets/purge-db"}:
                        self._json(HTTPStatus.OK, self.app.asset_maintenance(parsed.path, self._body()))
                        return
                    reveal = re.fullmatch(r"/api/items/([0-9a-f]{64})/reveal-in-explorer", parsed.path)
                    if reveal:
                        try:
                            path = self.app.store.source_path(reveal.group(1))
                        except FileNotFoundError:
                            self._error(HTTPStatus.NOT_FOUND, "图片文件不存在")
                            return
                        windows_path = _linux_to_windows_path(path)
                        try:
                            self.app.explorer_launcher(["explorer.exe", f"/select,{windows_path}"])
                        except OSError:
                            self._error(HTTPStatus.SERVICE_UNAVAILABLE, "无法启动 Windows 文件资源管理器")
                            return
                        self._json(HTTPStatus.OK, {"opened": True, "windowsPath": windows_path})
                        return
                    match = re.fullmatch(r"/api/items/([0-9a-f]{64})/decision", parsed.path)
                    if match:
                        body = self._body()
                        result = self.app.store.save_decision(
                            match.group(1), str(body.get("action", "")), body.get("standard"), body.get("note")
                        )
                        self._json(HTTPStatus.OK, result)
                    elif parsed.path == "/api/review/fast-confirm":
                        self._json(HTTPStatus.OK, self.app.store.fast_confirm(self._body()))
                    elif parsed.path == "/api/smart-collections":
                        self._json(HTTPStatus.OK, self.app.store.save_smart_collection(self._body()))
                    elif parsed.path == "/api/memory-notes/clear":
                        body = self._body()
                        self._json(HTTPStatus.OK, self.app.store.clear_memory_note(
                            str(body.get("sha256", "")), body.get("revision"),
                        ))
                    elif parsed.path == "/api/memory-notes":
                        body = self._body()
                        self._json(HTTPStatus.OK, self.app.store.save_memory_note(
                            str(body.get("sha256", "")), body.get("note"),
                            body.get("revision"),
                        ))
                    elif parsed.path == "/api/artwork-decisions":
                        body = self._body()
                        self._json(HTTPStatus.OK, self.app.store.save_artwork_decisions(
                            body.get("sha256s"), str(body.get("action", ""))
                        ))
                    elif parsed.path == "/api/organization/decisions":
                        body = self._body()
                        self._json(HTTPStatus.OK, self.app.store.save_organization_decisions(
                            body.get("sha256s"), str(body.get("action", "")), body.get("category"),
                        ))
                    elif parsed.path == "/api/privacy-decisions":
                        self._save_privacy()
                    elif privacy_match := re.fullmatch(r"/api/items/([0-9a-f]{64})/privacy", parsed.path):
                        self._save_privacy(privacy_match.group(1))
                    elif parsed.path == "/api/review/undo":
                        self._json(HTTPStatus.OK, self.app.store.undo_review_operation(self._body()))
                    elif parsed.path == "/api/history/undo":
                        body = self._body()
                        scope = body.get("scope")
                        if scope not in ("privacy", "organization", "review"):
                            raise ValueError("未知操作类型")
                        self._json(HTTPStatus.OK, self.app.store.undo_last([body], scope, recent=True))
                    elif parsed.path == "/api/undo":
                        body = self._body()
                        self._json(HTTPStatus.OK, self.app.store.undo_last(
                            body.get("entries"), str(body.get("scope", ""))
                        ))
                    elif parsed.path == "/api/output/plan":
                        body = self._body()
                        self._json(HTTPStatus.OK, self.app.plan_output(
                            str(body.get("target", "")), str(body.get("category", "")),
                            body.get("sha256s"), str(body.get("scope", "all")),
                            str(body.get("classification", "categorized")),
                            str(body.get("nsfwLevel", "")),
                            body.get("excludeGrayFalsePositives", False),
                            body.get("includeWdMissedNsfw", False),
                            body.get("preferVlmArbiter", False), pattern_id=body.get("patternId"),
                            pattern_threshold=body.get("patternThreshold"), rating=body.get("rating", "all"),
                        ))
                    elif people_match := re.fullmatch(r"/api/people/([0-9]{1,18})/(pin|hide)", parsed.path):
                        try:
                            person = self.app.store.set_person_preference(
                                int(people_match.group(1)), people_match.group(2), self._body(),
                            )
                        except FileNotFoundError as error:
                            self._error(HTTPStatus.NOT_FOUND, str(error))
                        else:
                            self._json(HTTPStatus.OK, person)
                    elif people_match := re.fullmatch(r"/api/people/(\d+)/rename", parsed.path):
                        body = self._body()
                        self._json(HTTPStatus.OK, self.app.store.rename_person(
                            int(people_match.group(1)), str(body.get("name", "")),
                        ))
                    elif parsed.path == "/api/output/execute":
                        body = self._body()
                        self._json(HTTPStatus.OK, self.app.execute_output(
                            str(body.get("planId", "")),
                            body.get("excludeGrayFalsePositives", False),
                            body.get("includeWdMissedNsfw", False),
                            body.get("preferVlmArbiter", False),
                        ))
                    elif parsed.path == "/api/archive/batches":
                        body = self._body()
                        self._json(HTTPStatus.OK, self.app.store.create_archive_batch(
                            body.get("name"), body.get("sha256s"),
                            body.get("archiveRoot"), body.get("note"), body.get("category"),
                        ))
                    elif re.fullmatch(r"/api/archive/batches/\d+/(exclude|execute|restore)", parsed.path):
                        archive_match = re.fullmatch(
                            r"/api/archive/batches/(\d+)/(exclude|execute|restore)", parsed.path
                        )
                        batch_id = int(archive_match.group(1))
                        action = archive_match.group(2)
                        if action == "exclude":
                            body = self._body()
                            self._json(HTTPStatus.OK, self.app.store.exclude_archive_items(
                                batch_id, body.get("itemIds")
                            ))
                        elif action == "execute":
                            self._json(HTTPStatus.ACCEPTED, self.app.tasks.start(
                                "archive-execute", {"batchId": batch_id}
                            ))
                        else:
                            body = self._body()
                            self._json(HTTPStatus.ACCEPTED, self.app.tasks.start(
                                "archive-restore",
                                {"batchId": batch_id, "itemIds": body.get("itemIds") or []},
                            ))
                    elif parsed.path in {"/api/jobs", "/api/jobs/queue"} or re.fullmatch(
                        r"/api/jobs/history/[0-9a-f]{32}/(?:replay|resume)", parsed.path
                    ):
                        body = self._body()
                        if parsed.path.startswith("/api/jobs/history/"):
                            task_name, task_parameters = self.app.tasks.history.replay(
                                parsed.path.split("/")[-2], target=self.app.tasks.resolve_target(), require_target=True,
                            )
                            if parsed.path.endswith("/resume"):
                                if task_name not in RESUME_PENDING_TASKS:
                                    raise ValueError("此任务没有按剩余缺项续跑的入口")
                                task_parameters["force"] = False
                            enqueue = True
                        else:
                            task_name = str(body.get("name", ""))
                            task_parameters = body.get("parameters", {})
                            enqueue = parsed.path == "/api/jobs/queue" or body.get("enqueue") is True
                        if not isinstance(task_parameters, dict):
                            raise ValueError("任务参数必须是对象")
                        preflight = self.app.preflight.check(task_name, task_parameters)
                        if scope and task_name not in SUB_SCOPE_TASKS:
                            raise ValueError("该任务须在图库总览运行")
                        if preflight["blocking"]:
                            fixes = "；".join(
                                item["fix"] for item in preflight["checks"]
                                if item.get("blocking") and item.get("fix")
                            )
                            raise ValueError(f"启动前预检未通过：{fixes or '缺少模型或运行环境'}")
                        self._json(HTTPStatus.ACCEPTED, self.app.tasks.start(
                            task_name, task_parameters, enqueue=enqueue,
                        ))
                    elif parsed.path == "/api/jobs/retry/preview":
                        body = self._body()
                        self._json(HTTPStatus.OK, self.app.retry_preview(
                            str(body.get("task", "")), body.get("parameters", {}),
                        ))
                    elif parsed.path == "/api/jobs/retry":
                        body = self._body()
                        self._json(HTTPStatus.ACCEPTED, self.app.start_retry(
                            str(body.get("task", "")), body.get("parameters", {}),
                            str(body.get("fingerprint", "")), bool(body.get("includeRisky", False)),
                        ))
                    elif parsed.path == "/api/jobs/current/cancel":
                        self._json(HTTPStatus.ACCEPTED, self.app.tasks.cancel())
                    elif parsed.path == "/api/shutdown":
                        with application.library_lock:
                            managers = {application.tasks, *(view.tasks for view in application.contexts.values())}
                        for manager in managers:
                            manager.shutdown()
                        self._json(HTTPStatus.OK, {"status": "stopping"})
                        threading.Thread(target=self.server.shutdown, daemon=True).start()
                    else:
                        self._error(HTTPStatus.NOT_FOUND, "接口不存在")
                except (ValueError, FileNotFoundError) as error:
                    self._error(HTTPStatus.BAD_REQUEST, str(error))
                except Exception:
                    self._error(HTTPStatus.INTERNAL_SERVER_ERROR, "本地复核操作失败")

            def do_DELETE(self) -> None:
                parsed = urlparse(self.path)
                query = parse_qs(parsed.query, keep_blank_values=True)
                self._parsed_body = None
                if not self._authorized(query):
                    self._error(HTTPStatus.FORBIDDEN, "本地复核令牌无效")
                    return
                decision_match = re.fullmatch(r"/api/items/([0-9a-f]{64})/decision", parsed.path)
                archive_match = re.fullmatch(r"/api/archive/batches/(\d+)", parsed.path)
                collection_match = re.fullmatch(r"/api/smart-collections/([0-9]+)", parsed.path)
                queue_match = re.fullmatch(r"/api/jobs/queue(?:/([0-9a-f]{32}))?", parsed.path)
                try:
                    selected = self._library_id(query)
                    scope = self._scope(query, self._body())
                    self.app = application.for_library(selected, scope, records_only=bool(queue_match))
                    scope = self.app.sub_scope
                    if library_match := re.fullmatch(r"/api/libraries/([0-9]+)", parsed.path):
                        if scope:
                            raise ValueError("请在图库总览维护图库")
                        self._json(HTTPStatus.OK, application.maintain_library(int(library_match[1]),
                                                                             self._body(), delete=True))
                    elif pattern_match := re.fullmatch(r"/api/patterns/([0-9]+)", parsed.path):
                        with closing(self.app.store.connect()) as db, db:
                            deleted = db.execute("DELETE FROM pattern_templates WHERE id=? AND source_id=?",
                                                 (int(pattern_match[1]), self.app.store.source_id(db))).rowcount
                        self._json(HTTPStatus.OK, {"deleted": bool(deleted)})
                    elif queue_match:
                        self._json(HTTPStatus.OK, self.app.tasks.remove_queued(queue_match.group(1)))
                    elif decision_match:
                        self._json(HTTPStatus.OK, self.app.store.reopen(decision_match.group(1)))
                    elif archive_match:
                        if scope:
                            raise ValueError("请在图库总览维护归档批次")
                        self._json(HTTPStatus.OK, self.app.store.delete_archive_batch(
                            int(archive_match.group(1))
                        ))
                    elif collection_match:
                        self._json(HTTPStatus.OK, self.app.store.delete_smart_collection(collection_match.group(1)))
                    else:
                        self._error(HTTPStatus.NOT_FOUND, "接口不存在")
                except (ValueError, FileNotFoundError) as error:
                    self._error(HTTPStatus.BAD_REQUEST, str(error))
                except Exception:
                    self._error(HTTPStatus.INTERNAL_SERVER_ERROR, "本地复核操作失败")

        self.server = ThreadingHTTPServer((self.host, self.port), Handler)
        try:
            threading.Thread(target=self._warm_patterns, daemon=True).start()
            if start_background_warmup and self._semantic_venv_available():
                threading.Thread(target=self._warm_visual_encoder, daemon=True).start()
            self.server.serve_forever(poll_interval=0.25)
        finally:
            self.server.server_close()
            self.visual_encoder.close()
            self.ocr_encoder.close()
            self.clipstral_encoder.close()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config-base64", required=True)
    arguments = parser.parse_args()
    ReviewApplication(decode_config(arguments.config_base64)).run(start_background_warmup=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
