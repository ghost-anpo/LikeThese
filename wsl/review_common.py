from __future__ import annotations

import base64
import json
import os
import re
import shutil
import subprocess
import sys
import blue_eye_scanner
import catalog
import multimodel_insights
import diagnose_failures
from pathlib import Path
from typing import Any
from task_commands import normalize_relative_path
from library_registry import local_path
from platform_compat import to_windows_path, to_wsl_path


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
    "wd-tagger": ("wd_tagger",),
    "text-scan": ("text_safety_ocr",),
    "marqo-nsfw": ("nsfw_image_classifier",),
    "blue-eye-nsfw": ("nsfw_blue_eye_classifier",),
    "aesthetic-scan": ("aesthetic_quality",),
    "face-scan": ("face_detection",),
}
RETRY_NOT_RECOMMENDED = {diagnose_failures.MISSING_FILE, diagnose_failures.DECODE}
MEMORY_NOTE_MAX = 1000
# Tasks whose worker can be executed against the exact previewed failure set.
# Others intentionally refuse exact retry instead of rescanning un-analyzed or
# successful content.
RETRY_EXACT_TASKS = {"wd-tagger"}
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
MARQO_MODEL_REVISION = "0c26ec22111b83f106d72a55f611ec35962bcb65"


def specialized_model_specs(install: Path, is_executable) -> list[dict[str, Any]]:
    model_dir = (
        install / "models/wd-eva02-large-tagger-v3"
        / WD_MODEL_REVISION
    )
    python = install / "venvs/wd-tagger/bin/python"
    installed = (
        is_executable(python) and (model_dir / "model.onnx").is_file()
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
        return to_wsl_path(value)
    return value


def _linux_to_windows_path(path: Path) -> str:
    if os.name == "nt":
        return str(path)
    parts = path.parts
    if len(parts) >= 3 and parts[:2] == ("/", "mnt") and re.fullmatch(r"[A-Za-z]", parts[2]):
        return to_windows_path(path)
    return subprocess.check_output(["wslpath", "-w", str(path)], text=True).rstrip("\r\n")


def _launch_explorer(command: list[str]) -> None:
    # The Windows-started WSL service may have a Linux-only PATH.
    executable = command[0]
    if sys.platform == "linux":
        executable = shutil.which(executable) or "/mnt/c/Windows/explorer.exe"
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


def pattern_conditions(value):
    def pattern_ids(key):
        raw = value(key)
        if not raw:
            return []
        parts = raw.split(",")
        if len(parts) > 12 or any(not part.isdecimal() or len(part) > 18 for part in parts):
            raise ValueError("相册编号无效或组合条件过多")
        return [int(part) for part in parts]

    primary = pattern_ids("patternId")
    mode = value("patternMode") or "all"
    if len(primary) > 1 or mode not in ("all", "any"):
        raise ValueError("相册组合方式无效")
    conditions = [(i, value("patternThreshold") or None) for i in primary]
    conditions.extend((i, None) for i in pattern_ids("withinPatternId"))
    excluded = pattern_ids("excludePatternId")
    if excluded and not conditions:
        raise ValueError("请先选择要匹配的相册")
    return conditions, mode, excluded


def _split_search_tokens(search: str) -> list[str]:
    return search.split(maxsplit=6)[:6]


SHIELDED_EXIF = frozenset("""
    Make Model LensModel Orientation DateTime DateTimeOriginal DateTimeDigitized
    OffsetTimeOriginal SubsecTimeOriginal SubSecTimeOriginal FNumber ExposureTime
    ISOSpeedRatings PhotographicSensitivity FocalLength FocalLengthIn35mmFilm
    DigitalZoomRatio ExposureBiasValue WhiteBalance Flash MeteringMode ExposureMode
    ExposureProgram ColorSpace ExifImageWidth ExifImageHeight InteroperabilityIndex
""".split())
