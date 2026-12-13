#!/usr/bin/env python3
"""Image-only OCR scanner with versioned sidecars and safe catalog evidence.

Recognized strings are written only to a source-relative sidecar tree outside the
read-only image root. SQLite and logs retain categories, counts, coordinates and
version metadata, never the recognized strings themselves.
"""

from __future__ import annotations

import argparse
import gc
import contextlib
import hashlib
import io
import json
import os
import random
import re
import sqlite3
import subprocess
import sys
import tempfile
import time
import uuid
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from rendered_pixels import visible_pixels

from platform_compat import fast_temp_dir, lock_file, onnx_providers, unlock_file

from library_scope import worker_connection
from worker_handoff import ResultBatches
from typing import Any, Iterable

try:
    import catalog
except ImportError:  # pragma: no cover
    from . import catalog
try:
    import heif_decode
except ImportError:  # pragma: no cover
    from . import heif_decode
from PIL import Image

try:
    import timing_events
except ImportError:  # pragma: no cover
    from . import timing_events


DETECTION_MODEL_ID = "PaddlePaddle/PP-OCRv6_medium_det_onnx"
DETECTION_MODEL_REVISION = "61323801669c338b7891481ec7bac61ce31b576a"
RECOGNITION_MODEL_ID = "PaddlePaddle/PP-OCRv6_medium_rec_onnx"
RECOGNITION_MODEL_REVISION = "50c7eacafc52fa7bcf4194e8cd08e46f8558504b"
OUTPUT_SCHEMA_VERSION = 1
PREPROCESSING_VERSION = 1
ANALYSIS_KIND = "text_safety_ocr"
ANALYZER_ID = "image-library/pp-ocrv6-medium-text-safety"
RESULT_SCHEMA_VERSION = 3
SIDECAR_SCHEMA_VERSION = 1
DEFAULT_MAX_SIDE = 2560
DEFAULT_GPU_MEMORY_LIMIT_MIB = 8192
ADAPTIVE_OOM_SIDES = (2048, 1536, 1280, 1024, 768, 640, 512)
ADAPTIVE_RESIZE_POLICY_VERSION = "ort-arena-oom-v2"
ORIENTATION_THRESHOLD = 0.80
ORIENTATION_GAIN = 0.08
REC_BATCH_SIZE = 8 if sys.platform == "darwin" else 32
MAX_CONSECUTIVE_GPU_MEMORY_FAILURES = 3
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
EMAIL_RE = re.compile(r"(?<![\w.+-])[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}(?![\w.-])", re.I)
PHONE_RE = re.compile(r"(?<![A-Za-z0-9_+])(?:\+?\(?[0-9][0-9 ()-]{6,}[0-9])(?![A-Za-z0-9_])")
PHONE_CONTEXT_RE = re.compile(
    r"(?:电话|手机(?:号(?:码)?)?|联系电话|热线|tel(?:ephone)?|phone|mobile|hotline|điện thoại|số điện thoại)"
    r"\s*[:：=#-]?\s*\(?$", re.I,
)
NON_PHONE_CONTEXT_RE = re.compile(
    r"(?:s[đd]k|số\s*đăng\s*ký|批准文号|国药准字\s*[a-z]?|注册(?:证|号|编号)?|"
    r"商品编号|条[形识]?码|barcode|ean(?:-?\d{2})?|upc|sku|订单(?:号|编号)?|"
    r"order(?:\s+(?:no\.?|number|id))?|型号|model(?:\s+(?:no\.?|number))?|"
    r"规格|重量|净重|weight|net\s+wt\.?)\s*[:：=#-]?\s*$", re.I,
)
PHONE_UNIT_RE = re.compile(r"^\s*(?:mg|kg|g|lb[s]?|oz|ml|mm|cm|km|g/mol|克|千克|毫克|公斤|毫升|%)(?![a-z])", re.I)
CARD_RE = re.compile(r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)")
CN_ID_RE = re.compile(r"(?<!\d)\d{17}[0-9Xx](?!\d)")


def character_script(value: str) -> tuple[int, int]:
    """Count CJK and Latin letters without retaining recognized text."""
    cjk = 0
    latin = 0
    for character in value:
        codepoint = ord(character)
        if (
            0x3400 <= codepoint <= 0x4DBF
            or 0x4E00 <= codepoint <= 0x9FFF
            or 0xF900 <= codepoint <= 0xFAFF
            or 0x3040 <= codepoint <= 0x30FF
            or 0xAC00 <= codepoint <= 0xD7AF
        ):
            cjk += 1
        elif (
            0x0041 <= codepoint <= 0x005A
            or 0x0061 <= codepoint <= 0x007A
            or 0x00C0 <= codepoint <= 0x024F
        ):
            latin += 1
    return cjk, latin


class ImageDecodeError(RuntimeError):
    """The source bytes could not be converted into pixels locally."""


@contextlib.contextmanager
def exclusive_process_lock(path: Path):
    """Reject a second OCR process instead of competing for the same GPU."""
    resolved = path.expanduser().resolve()
    resolved.parent.mkdir(parents=True, exist_ok=True)
    with resolved.open("a+", encoding="utf-8") as stream:
        try:
            lock_file(stream, blocking=False)
        except BlockingIOError as error:
            raise RuntimeError(
                "another text-scan process is already running; wait for it or stop it first"
            ) from error
        stream.seek(0)
        stream.truncate()
        stream.write(str(os.getpid()))
        stream.flush()
        try:
            yield
        finally:
            unlock_file(stream)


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


def atomic_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{uuid.uuid4().hex}.tmp")
    try:
        with temporary.open("w", encoding="utf-8", newline="\n") as stream:
            json.dump(value, stream, ensure_ascii=False, separators=(",", ":"))
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def resolve_database(raw_path: str) -> Path:
    path = Path(raw_path).expanduser().resolve(strict=True)
    if not path.is_file():
        raise ValueError("catalog database is not a file")
    return path


def normalize_relative_path(value: str) -> str:
    normalized = str(value or "").replace("\\", "/").strip("/")
    if normalized and any(part in {"", ".", ".."} for part in normalized.split("/")):
        raise ValueError("relative path is unsafe")
    return normalized


def normalize_extensions(values: Iterable[str]) -> list[str]:
    result: list[str] = []
    for raw_value in values:
        extension = "." + raw_value.strip().lstrip(".").lower()
        if not re.fullmatch(r"\.[a-z0-9]{1,8}", extension):
            raise ValueError("invalid file extension")
        if extension not in result:
            result.append(extension)
    return result


def source_record(connection: sqlite3.Connection, identity: str) -> sqlite3.Row:
    row = connection.execute(
        "SELECT id, linux_root FROM sources WHERE identity = ?", (identity,)
    ).fetchone()
    if row is None:
        raise ValueError("catalog source does not exist; run catalog-scan first")
    return row


def analysis_signature(rules: dict[str, Any]) -> dict[str, Any]:
    return {
        "detectionModelId": DETECTION_MODEL_ID,
        "detectionModelRevision": DETECTION_MODEL_REVISION,
        "recognitionModelId": RECOGNITION_MODEL_ID,
        "recognitionModelRevision": RECOGNITION_MODEL_REVISION,
        "preprocessingVersion": PREPROCESSING_VERSION,
        "rulesetVersion": str(rules["rulesetVersion"]),
    }


def same_signature(record: dict[str, Any], signature: dict[str, Any]) -> bool:
    return record.get("status") == "succeeded" and all(
        record.get(key) == value for key, value in signature.items()
    )


def analysis_revision(signature: dict[str, Any], rules_sha256: str) -> str:
    payload = {**signature, "rulesSha256": rules_sha256, "resultSchemaVersion": RESULT_SCHEMA_VERSION}
    return "sha256:" + hashlib.sha256(compact_json(payload).encode("utf-8")).hexdigest()


def load_index(path: Path, source_key: str) -> dict[str, Any]:
    if not path.exists():
        return {"schemaVersion": OUTPUT_SCHEMA_VERSION, "sourceKey": source_key, "records": {}}
    value = json.loads(path.read_text(encoding="utf-8"))
    if int(value.get("schemaVersion", 0)) != OUTPUT_SCHEMA_VERSION:
        raise ValueError("unsupported text-scan index schema")
    if value.get("sourceKey") != source_key:
        raise ValueError("text-scan index belongs to another source")
    if not isinstance(value.get("records"), dict):
        raise ValueError("text-scan index records are invalid")
    return value


def select_candidates(
    connection: sqlite3.Connection,
    source_id: int,
    arguments: argparse.Namespace,
    revision: str,
) -> list[sqlite3.Row]:
    manual = bool(arguments.sha256)
    conditions = [
        "source_id = ?",
        (catalog.scope_condition(getattr(arguments, "scope", "active"), "assets") if not manual else "1 = 1"),
        (catalog.classification_scope_condition(
            getattr(arguments, "classification", "uncategorized"), "assets"
        ) if not manual else "1 = 1"),
        "media_kind = 'image'", "sha256 IS NOT NULL",
    ]
    parameters: list[Any] = [source_id]
    relative_filter = normalize_relative_path(arguments.input_path or arguments.album)
    if relative_filter:
        escaped = relative_filter.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        conditions.append("(relative_path = ? OR relative_path LIKE ? ESCAPE '\\')")
        parameters.extend([relative_filter, escaped + "/%"])
    extensions = normalize_extensions(arguments.extension or [])
    if extensions:
        conditions.append(f"extension IN ({','.join('?' for _ in extensions)})")
        parameters.extend(extensions)
    if arguments.sha256:
        digest = arguments.sha256.lower()
        if not SHA256_RE.fullmatch(digest):
            raise ValueError("invalid SHA-256")
        conditions.append("sha256 = ?")
        parameters.append(digest)
    if getattr(arguments, "ocr_selection", "all") == "suspect" and not manual:
        conditions.append(
            """COALESCE((
                SELECT CASE
                    WHEN json_extract(sa.result_json, '$.ocrStats.orientationSuspect') = 1 THEN 1
                    WHEN json_extract(sa.result_json, '$.ocrStats.regionCount') > 0 AND (
                        COALESCE(json_extract(sa.result_json, '$.ocrStats.meanConfidence'), 0) < ?
                        OR COALESCE(json_extract(sa.result_json, '$.ocrStats.acceptedRegionCount'), 0)
                            < json_extract(sa.result_json, '$.ocrStats.regionCount')
                    ) THEN 1 ELSE 0 END
                FROM specialized_analysis sa
                WHERE sa.source_id = assets.source_id AND sa.sha256 = assets.sha256
                  AND sa.model_id = ? AND sa.status = 'succeeded'
                ORDER BY sa.analyzed_at DESC LIMIT 1
            ), 0) = 1"""
        )
        parameters.extend([ORIENTATION_THRESHOLD, ANALYZER_ID])
    if not arguments.force:
        conditions.append(
            "NOT EXISTS (SELECT 1 FROM specialized_analysis sa "
            "WHERE sa.source_id = assets.source_id AND sa.sha256 = assets.sha256 "
            "AND sa.analysis_kind = ? AND sa.model_id = ? AND sa.model_revision = ? "
            "AND sa.preprocessing_version = ? AND sa.status = 'succeeded' "
            "AND COALESCE(json_extract(sa.result_json, '$.recognizedTextPersisted'), 0) = 1 "
            "AND COALESCE(json_extract(sa.result_json, '$.ocrSidecar.relativePath'), '') <> '')"
        )
        parameters.extend([ANALYSIS_KIND, ANALYZER_ID, revision, PREPROCESSING_VERSION])
    rows = connection.execute(
        "SELECT sha256, MIN(relative_path) AS relative_path FROM assets WHERE "
        + " AND ".join(conditions)
        + " GROUP BY sha256 ORDER BY MIN(relative_path) COLLATE NOCASE",
        parameters,
    ).fetchall()
    if arguments.random:
        random.SystemRandom().shuffle(rows)
    if arguments.limit:
        rows = rows[: arguments.limit]
    return rows


def catalog_result(record: dict[str, Any]) -> dict[str, Any] | None:
    if record.get("status") != "succeeded":
        return None
    return {
        "ocrStats": record.get("ocrStats", {}),
        "privacyTags": list(record.get("privacyTags", [])),
        "adultTags": list(record.get("adultTags", [])),
        "contentTags": list(record.get("contentTags", [])),
        "detections": list(record.get("detections", [])),
        "safetySignalMatched": bool(record.get("safetySignalMatched", False)),
        "recognizedTextPersisted": bool(record.get("recognizedTextPersisted", False)),
        "ocrSidecar": {
            "schemaVersion": int(record.get("sidecarSchemaVersion", SIDECAR_SCHEMA_VERSION)),
            "relativePath": str(record.get("sidecarRelativePath", "")),
            "artifactId": f"{record.get('runId', '')}:{record.get('analyzedAt', '')}",
        } if record.get("sidecarRelativePath") else None,
    }


def save_catalog_record(
    connection: sqlite3.Connection, source_id: int, record: dict[str, Any], revision: str,
    *, commit: bool = True, backfill: bool = False,
) -> None:
    result = catalog_result(record)
    artifacts = {
        "detectionModel": {
            "id": record["detectionModelId"], "revision": record["detectionModelRevision"],
        },
        "recognitionModel": {
            "id": record["recognitionModelId"], "revision": record["recognitionModelRevision"],
        },
        "rulesetVersion": record["rulesetVersion"],
        "rulesSha256": record["rulesSha256"],
    }
    connection.execute(
        """
        INSERT INTO specialized_analysis(
          source_id, sha256, model_id, model_revision, preprocessing_version, provider,
          status, label_data_sha256, analyzed_at, error, analysis_kind,
          result_schema_version, result_json, artifact_versions_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(source_id, sha256, analysis_kind, model_id, model_revision, preprocessing_version)
        DO UPDATE SET provider = excluded.provider, status = excluded.status,
          label_data_sha256 = excluded.label_data_sha256,
          analyzed_at = excluded.analyzed_at, error = excluded.error,
          analysis_kind = excluded.analysis_kind,
          result_schema_version = excluded.result_schema_version,
          result_json = excluded.result_json,
          artifact_versions_json = excluded.artifact_versions_json
        WHERE NOT ? OR specialized_analysis.analyzed_at < excluded.analyzed_at
        """,
        (
            source_id, record["sha256"], ANALYZER_ID, revision,
            int(record["preprocessingVersion"]), record["provider"], record["status"],
            record["rulesSha256"], record["analyzedAt"], record.get("errorCode"),
            ANALYSIS_KIND, RESULT_SCHEMA_VERSION,
            None if result is None else compact_json(result), compact_json(artifacts), backfill,
        ),
    )
    if commit:
        connection.commit()


def backfill_index_records(
    connection: sqlite3.Connection, source_id: int, index: dict[str, Any],
    signature: dict[str, Any], rules_sha256: str, revision: str,
) -> int:
    imported = 0
    for record in index["records"].values():
        if (
            isinstance(record, dict)
            and same_signature(record, signature)
            and record.get("rulesSha256") == rules_sha256
            and int(record.get("resultSchemaVersion", 0)) == RESULT_SCHEMA_VERSION
            and record.get("recognizedTextPersisted") is True
            and int(record.get("sidecarSchemaVersion", 0)) == SIDECAR_SCHEMA_VERSION
            and bool(record.get("sidecarRelativePath"))
        ):
            changes = connection.total_changes
            save_catalog_record(connection, source_id, record, revision, commit=False, backfill=True)
            imported += connection.total_changes - changes
    connection.commit()
    return imported


def resolve_source_file(root: Path, relative_path: str, expected_sha256: str) -> Path:
    unresolved = root / relative_path
    path = unresolved.resolve(strict=True)
    if unresolved.is_symlink() or path == root or not path.is_relative_to(root) or not path.is_file():
        raise ValueError("catalog path escaped the read-only source root")
    if file_sha256(path) != expected_sha256:
        raise ValueError("source bytes changed after catalog scan")
    return path


def normalize_box(value: Any) -> list[list[int]] | None:
    try:
        points = value.tolist() if hasattr(value, "tolist") else value
        if len(points) == 4 and all(not isinstance(item, (list, tuple)) for item in points):
            left, top, right, bottom = (int(round(float(item))) for item in points)
            return [[left, top], [right, top], [right, bottom], [left, bottom]]
        normalized = [[int(round(float(point[0]))), int(round(float(point[1])))] for point in points]
        return normalized if len(normalized) >= 4 else None
    except (TypeError, ValueError, IndexError):
        return None


def load_image_bgr(path: Path) -> Any:
    try:
        import numpy as np
        from PIL import Image
    except ImportError as error:
        raise RuntimeError("numpy and Pillow are required") from error
    data = path.read_bytes()
    try:
        with Image.open(io.BytesIO(data)) as source:
            source.load()
            image = visible_pixels(source)
            return np.ascontiguousarray(np.asarray(image)[:, :, ::-1])
    except Image.DecompressionBombError:
        raise
    except Exception as pillow_error:
        if path.suffix.casefold() in {".heic", ".heif"}:
            try:
                with tempfile.TemporaryDirectory(prefix="image-library-heif-", dir=fast_temp_dir()) as directory:
                    decoded_path = Path(directory) / "frame.png"
                    if heif_decode.decode_heif(path, decoded_path):
                        with Image.open(decoded_path) as source:
                            source.load()
                            image = visible_pixels(source)
                            return np.ascontiguousarray(np.asarray(image)[:, :, ::-1])
            except (FileNotFoundError, OSError, subprocess.SubprocessError):
                pass
        process = subprocess.run(
            [
                "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error",
                "-i", "pipe:0", "-frames:v", "1", "-map_metadata", "-1",
                "-f", "image2pipe", "-vcodec", "png", "pipe:1",
            ],
            input=data, capture_output=True, check=False, timeout=90,
        )
        if process.returncode != 0 or not process.stdout:
            raise ImageDecodeError("image decode failed") from pillow_error
        with Image.open(io.BytesIO(process.stdout)) as source:
            source.load()
            image = visible_pixels(source)
            return np.ascontiguousarray(np.asarray(image)[:, :, ::-1])
    finally:
        del data


def load_ocr_input(path: Path, sha256: str, quality: str) -> tuple[Any, tuple[int, int] | None]:
    if quality == "hq_cache" or (quality == "auto" and path.suffix.lower() in {".jpg", ".jpeg"}):
        from PIL import Image

        try:
            from hq_cache import hq_cache_path
        except ImportError:
            from .hq_cache import hq_cache_path
        cache = hq_cache_path(sha256)
        if cache.is_file():
            try:
                with Image.open(path) as source:
                    width, height = source.size
                    if source.getexif().get(274) in {5, 6, 7, 8}:
                        width, height = height, width
                image = load_image_bgr(cache)
                return image, (width, height)
            except (OSError, ImageDecodeError, ValueError):
                pass
    return load_image_bgr(path), None


def prior_ocr_stats(connection: sqlite3.Connection, source_id: int, sha256: str) -> dict[str, Any]:
    row = connection.execute(
        """SELECT json_extract(result_json, '$.ocrStats') FROM specialized_analysis
           WHERE source_id = ? AND sha256 = ? AND model_id = ? AND status = 'succeeded'
           ORDER BY analyzed_at DESC LIMIT 1""",
        (source_id, sha256, ANALYZER_ID),
    ).fetchone()
    return json.loads(row[0]) if row and row[0] else {}


def needs_original_resolution(
    lines: list[dict[str, Any]], previous: dict[str, Any], rules: dict[str, Any],
) -> bool:
    return (
        any(min(point[1] for point in line["box"][2:]) - max(point[1] for point in line["box"][:2]) < 12
            for line in lines if line.get("box"))
        or len(lines) < max(1, int(previous.get("regionCount") or 0))
        or any(line["score"] < ORIENTATION_THRESHOLD or text_structure(line["text"])[2] for line in lines)
        or len(lines) >= int(rules.get("manyRegionThreshold", 20))
        or sum(len(line["text"]) for line in lines) >= int(rules["denseTextCharacterThreshold"])
    )


def is_ort_cuda_memory_error(error: BaseException) -> bool:
    message = f"{type(error).__name__}: {error}".casefold()
    return (
        (("bfc_arena" in message or "bfcarena" in message)
         and "available memory" in message and "requested bytes" in message)
        or "cuda out of memory" in message
        or "cudaerror_memoryallocation" in message
    )


def resize_bgr_max_side(image: Any, max_side: int) -> tuple[Any, float, float]:
    import numpy as np
    from PIL import Image

    height, width = (int(value) for value in image.shape[:2])
    longest = max(height, width)
    if longest <= max_side:
        return image, 1.0, 1.0
    ratio = float(max_side) / float(longest)
    resized_width = max(1, int(round(width * ratio)))
    resized_height = max(1, int(round(height * ratio)))
    rgb = np.ascontiguousarray(image[:, :, ::-1])
    resized_rgb = Image.fromarray(rgb).resize((resized_width, resized_height), Image.Resampling.LANCZOS)
    resized_bgr = np.ascontiguousarray(np.asarray(resized_rgb)[:, :, ::-1])
    return resized_bgr, width / resized_width, height / resized_height


def rescale_line_boxes(lines: list[dict[str, Any]], scale_x: float, scale_y: float) -> None:
    if scale_x == 1.0 and scale_y == 1.0:
        return
    for line in lines:
        box = line.get("box")
        if not box:
            continue
        line["box"] = [
            [int(round(float(point[0]) * scale_x)), int(round(float(point[1]) * scale_y))]
            for point in box
        ]


def text_structure(text: str) -> tuple[int, float, bool]:
    chars = [char for char in text if not char.isspace()]
    useful = sum(char.isalnum() for char in chars)
    ratio = useful / max(1, len(chars))
    suspicious = not useful or ratio < 0.45 or any(
        char == "\ufffd" or unicodedata.category(char).startswith("C") for char in chars
    )
    return useful, ratio, suspicious


def rectify_crop(image: Any, box: list[list[int]]) -> Any:
    import cv2
    import numpy as np

    points = np.asarray(box, dtype=np.float32)
    width = round(max(np.linalg.norm(points[1] - points[0]), np.linalg.norm(points[2] - points[3])))
    height = round(max(np.linalg.norm(points[3] - points[0]), np.linalg.norm(points[2] - points[1])))
    if width < 2 or height < 2:
        return None
    target = np.float32([[0, 0], [width - 1, 0], [width - 1, height - 1], [0, height - 1]])
    transform = cv2.getPerspectiveTransform(points, target)
    return cv2.warpPerspective(image, transform, (width, height), flags=cv2.INTER_CUBIC,
                               borderMode=cv2.BORDER_REPLICATE)


def original_box(box: list[list[int]], turns: int, width: int, height: int) -> list[list[int]]:
    return [
        ([x, y], [width - 1 - y, x], [width - 1 - x, height - 1 - y],
         [y, height - 1 - x])[turns]
        for x, y in box
    ]


def merge_overlapping_lines(lines: list[dict[str, Any]], threshold: float = 0.50) -> list[dict[str, Any]]:
    import cv2
    import numpy as np

    kept = []
    for line in sorted(lines, key=lambda item: item["score"], reverse=True):
        polygon = cv2.convexHull(np.asarray(line["box"], dtype=np.float32))
        area = cv2.contourArea(polygon)
        x, y, width, height = cv2.boundingRect(polygon)
        for _, other, other_area, (ox, oy, ow, oh) in kept:
            if x + width <= ox or ox + ow <= x or y + height <= oy or oy + oh <= y:
                continue
            intersection, _ = cv2.intersectConvexConvex(polygon, other)
            if intersection > 0 and intersection >= threshold * (area + other_area - intersection):
                break
        else:
            kept.append((line, polygon, area, (x, y, width, height)))
    return [item[0] for item in sorted(kept, key=lambda item: (item[3][1], item[3][0]))]


class OcrEngine:
    def __init__(
        self, detection_model_dir: Path, recognition_model_dir: Path,
        max_side: int = DEFAULT_MAX_SIDE,
        gpu_memory_limit_mib: int = DEFAULT_GPU_MEMORY_LIMIT_MIB,
        orientation_mode: str = "auto",
    ) -> None:
        self.detection_model_dir = detection_model_dir.expanduser().resolve(strict=True)
        self.recognition_model_dir = recognition_model_dir.expanduser().resolve(strict=True)
        for model_dir in (self.detection_model_dir, self.recognition_model_dir):
            if not (model_dir / "inference.onnx").is_file() or not (model_dir / "inference.json").is_file():
                raise FileNotFoundError(f"incomplete local OCR model: {model_dir}")
        os.environ["HF_HUB_OFFLINE"] = "1"
        os.environ["TRANSFORMERS_OFFLINE"] = "1"
        os.environ["PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK"] = "True"
        try:
            import onnxruntime as ort
        except ImportError as error:
            raise RuntimeError("text-scan venv is missing onnxruntime") from error
        if sys.platform != "darwin" and hasattr(ort, "preload_dlls"):
            ort.preload_dlls(directory="")
        if hasattr(ort, "set_default_logger_severity"):
            # Suppress noisy C++ BFC-arena stderr lines during expected adaptive OOM retries;
            # unrecoverable errors still raise Python exceptions and are logged by the worker.
            ort.set_default_logger_severity(4)
        # CoreML compilation of these graphs can exhaust unified memory on 16 GB Macs.
        providers = onnx_providers(ort, coreml=False)
        if sys.platform == "linux" and "CUDAExecutionProvider" not in providers:
            raise RuntimeError("CUDAExecutionProvider is unavailable; refusing silent CPU fallback")
        self.max_side = int(max_side)
        self.orientation_mode = orientation_mode
        self.gpu_memory_limit_mib = int(gpu_memory_limit_mib)
        # Paddle creates one ORT session for detection and one for recognition.
        # Split the requested process budget between their CUDA memory arenas.
        self.session_gpu_memory_limit_mib = max(512, self.gpu_memory_limit_mib // 2)
        cuda_options = {
            "device_id": 0,
            "gpu_mem_limit": self.session_gpu_memory_limit_mib * 1024 * 1024,
            # Variable-size images should not reserve more arena space than requested.
            "arena_extend_strategy": "kSameAsRequested",
        }
        options = [cuda_options if provider == "CUDAExecutionProvider" else {} for provider in providers]
        probe = ort.InferenceSession(
            str(self.detection_model_dir / "inference.onnx"),
            providers=providers,
            provider_options=options,
        )
        self.providers = probe.get_providers()
        self.provider = self.providers[0]
        if sys.platform == "linux" and self.provider != "CUDAExecutionProvider":
            raise RuntimeError("ONNX Runtime silently fell back from CUDA to CPU")
        self.provider_options = [cuda_options if provider == "CUDAExecutionProvider" else {}
                                 for provider in self.providers]
        del probe
        self._pipeline_has_success = False
        self._pipeline_needs_reset = False
        self.pipeline = self._create_pipeline()

    def _create_pipeline(self) -> Any:
        try:
            from paddleocr import PaddleOCR
        except ImportError as error:
            raise RuntimeError("text-scan venv is missing paddleocr") from error
        return PaddleOCR(
            text_detection_model_dir=str(self.detection_model_dir),
            text_recognition_model_dir=str(self.recognition_model_dir),
            engine="onnxruntime",
            engine_config={
                "providers": self.providers,
                "provider_options": self.provider_options,
                "execution_mode": "sequential",
                "intra_op_num_threads": 1,
                "inter_op_num_threads": 1,
            },
            device="gpu:0" if self.provider == "CUDAExecutionProvider" else "cpu",
            text_recognition_batch_size=REC_BATCH_SIZE,
            text_det_limit_side_len=self.max_side,
            text_det_limit_type="max",
            use_doc_orientation_classify=False,
            use_doc_unwarping=False,
            use_textline_orientation=False,
        )

    def _reset_pipeline(self) -> None:
        pipeline = self.pipeline
        self.pipeline = None
        self._pipeline_has_success = False
        self._pipeline_needs_reset = True
        if pipeline is not None:
            pipeline.close()
            del pipeline
        gc.collect()
        self.pipeline = self._create_pipeline()
        self._pipeline_needs_reset = False

    def _recognize(self, crops: list[Any]) -> list[tuple[str, float]]:
        if not crops:
            return []
        import numpy as np

        recognizer = self.pipeline.paddlex_pipeline.text_rec_model
        indices = sorted(range(len(crops)), key=lambda i: crops[i].shape[1] / crops[i].shape[0])
        results = [("", 0.0)] * len(crops)
        # The pinned PaddleOCR pipeline already batches its first pass. Preserve
        # width sorting and also combine the orientation retries into batches.
        for start in range(0, len(indices), REC_BATCH_SIZE):
            batch = indices[start:start + REC_BATCH_SIZE]
            inputs = [np.ascontiguousarray(crops[i]) for i in batch]
            for index, result in zip(batch, recognizer(inputs), strict=True):
                results[index] = str(result["rec_text"]), float(result["rec_score"])
        return results

    def _detect(self, image: Any) -> Any:
        pipeline = self.pipeline.paddlex_pipeline
        params = pipeline.get_text_det_params(self.max_side, "max")
        result = next(iter(pipeline.text_det_model([image], **params)))
        return pipeline._sort_boxes(result["dt_polys"])

    def _scan_direction(self, image: Any) -> list[dict[str, Any]]:
        import numpy as np

        boxes, crops = [], []
        for detected in self._detect(image):
            box = normalize_box(detected)
            if not box or len(box) != 4:
                continue
            crop = rectify_crop(image, box)
            if crop is not None:
                boxes.append(box)
                crops.append(crop)
        initial = self._recognize(crops)
        lines, retries, retry_crops = [], [], []
        for index, (crop, box, (text, score)) in enumerate(zip(crops, boxes, initial)):
            height, width = crop.shape[:2]
            _, _, suspicious = text_structure(text)
            suspect = score < ORIENTATION_THRESHOLD or suspicious
            lines.append({"text": text, "score": score, "box": box, "orientationSuspect": suspect})
            if suspect:
                for turns in ((1, 3, 2) if width < 1.5 * height else (2,)):
                    retries.append(index)
                    retry_crops.append(np.rot90(crop, turns))
        for index, (text, score) in zip(retries, self._recognize(retry_crops), strict=True):
            base_text, base_score = initial[index]
            base_count, base_ratio, base_suspect = text_structure(base_text)
            count, ratio, suspect = text_structure(text)
            gain = ORIENTATION_GAIN
            cjk, _ = character_script(base_text)
            if crops[index].shape[0] > crops[index].shape[1] and cjk >= 2 and not base_suspect:
                gain = 0.14
            if (not suspect and ratio + 0.05 >= base_ratio
                    and count >= max(1, (base_count + 1) // 2)
                    and score >= base_score + gain - 1e-9 and score > lines[index]["score"]):
                lines[index].update(text=text, score=score)
        return lines

    def extract_lines(self, image: Any) -> list[dict[str, Any]]:
        if self.orientation_mode == "auto":
            return self._scan_direction(image)
        import numpy as np

        height, width = image.shape[:2]
        lines = []
        for turns in range(4):
            rotated = np.ascontiguousarray(np.rot90(image, turns))
            for line in self._scan_direction(rotated):
                line["box"] = original_box(line["box"], turns, width, height)
                lines.append(line)
        return merge_overlapping_lines(lines)

    def extract_lines_adaptive(self, image: Any) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        original_height, original_width = (int(value) for value in image.shape[:2])
        original_longest = max(original_height, original_width)
        initial_side = min(original_longest, self.max_side)
        sides = [initial_side]
        sides.extend(side for side in ADAPTIVE_OOM_SIDES if side < initial_side)
        attempted: list[int] = []
        rebuilt = self._pipeline_needs_reset
        if rebuilt:
            self._reset_pipeline()
        for attempt, side in enumerate(sides):
            prepared = image
            scale_x = 1.0
            scale_y = 1.0
            if attempt:
                prepared, scale_x, scale_y = resize_bgr_max_side(image, side)
            attempted.append(side)
            try:
                lines = self.extract_lines(prepared)
                rescale_line_boxes(lines, scale_x, scale_y)
                self._pipeline_has_success = True
                return lines, {
                    "adaptiveResizePolicy": ADAPTIVE_RESIZE_POLICY_VERSION,
                    "requestedMaxSide": self.max_side,
                    "originalMaxSide": original_longest,
                    "appliedMaxSide": side,
                    "gpuMemoryRetryCount": attempt,
                    "gpuSessionRebuilt": rebuilt,
                    "attemptedMaxSides": attempted,
                }
            except Exception as error:
                if not is_ort_cuda_memory_error(error):
                    raise
                retry_with_fresh_session = attempt == 0 and self._pipeline_has_success and not rebuilt
                if not retry_with_fresh_session and attempt == len(sides) - 1:
                    self._pipeline_needs_reset = True
                    raise
            finally:
                if prepared is not image:
                    del prepared

            # Leave the exception scope first so the failing inference can release its references.
            if retry_with_fresh_session:
                self._reset_pipeline()
                rebuilt = True
                sides.insert(attempt + 1, side)
        raise RuntimeError("adaptive OCR retry schedule was exhausted")


def luhn_valid(digits: str) -> bool:
    if not digits.isdigit() or not 13 <= len(digits) <= 19 or len(set(digits)) == 1:
        return False
    total = 0
    parity = len(digits) % 2
    for index, character in enumerate(digits):
        value = int(character)
        if index % 2 == parity:
            value *= 2
            if value > 9:
                value -= 9
        total += value
    return total % 10 == 0


def cn_id_valid(value: str) -> bool:
    normalized = value.upper()
    if not re.fullmatch(r"\d{17}[0-9X]", normalized):
        return False
    weights = (7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2)
    checks = "10X98765432"
    return checks[sum(int(number) * weight for number, weight in zip(normalized[:17], weights)) % 11] == normalized[-1]


def add_detection(
    detections: list[dict[str, Any]], seen: set[tuple[str, int]], kind: str,
    region_index: int, confidence: float, box: Any,
) -> None:
    key = (kind, region_index)
    if key in seen:
        return
    seen.add(key)
    item: dict[str, Any] = {
        "type": kind,
        "regionIndex": region_index,
        "confidence": round(max(0.0, min(1.0, confidence)), 4),
    }
    if box:
        item["box"] = box
    detections.append(item)


def is_phone_candidate(text: str, match: re.Match) -> bool:
    token = match[0]
    before = text[max(0, match.start() - 48):match.start()]
    after = text[match.end():]
    if NON_PHONE_CONTEXT_RE.search(before) or PHONE_UNIT_RE.match(after):
        return False
    if re.search(r"\d[.,/]$", before) or re.match(r"[.,/]\d", after):
        return False
    digits = re.sub(r"\D", "", token)
    if not 8 <= len(digits) <= 15 or len(set(digits)) < 3:
        return False
    if token.startswith("+"):
        return digits[0] != "0"
    if PHONE_CONTEXT_RE.search(before):
        return not digits.startswith("000")
    if re.fullmatch(r"1[3-9]\d{9}|0[789]0\d{8}|0[35789]\d{8}|[2-9]\d{2}[2-9]\d{6}", digits):
        return True
    return bool(re.search(r"[ ()-]", token) and re.fullmatch(r"0[1-9]\d{8,10}", digits))


def analyze_ephemeral_text(lines: list[dict[str, Any]], rules: dict[str, Any]) -> dict[str, Any]:
    minimum_confidence = float(rules["minimumOcrConfidence"])
    privacy_types = {
        "email_address", "phone_number_candidate", "bank_card", "identity_number",
        "address", "account_identifier", "credential", "credential_value",
    }
    adult_types = set(rules["adultKeywords"])
    detections: list[dict[str, Any]] = []
    seen: set[tuple[str, int]] = set()
    accepted_regions = 0
    character_count = 0
    cjk_character_count = 0
    latin_character_count = 0
    confidence_total = 0.0
    for region_index, line in enumerate(lines):
        score = float(line.get("score", 0.0))
        if score < minimum_confidence:
            continue
        value = str(line.get("text", ""))
        if not value.strip():
            continue
        accepted_regions += 1
        character_count += len(value)
        cjk_count, latin_count = character_script(value)
        cjk_character_count += cjk_count
        latin_character_count += latin_count
        confidence_total += score
        box = line.get("box")
        if EMAIL_RE.search(value):
            add_detection(detections, seen, "email_address", region_index, score * 0.98, box)
        normalized = unicodedata.normalize("NFKC", value)
        for match in PHONE_RE.finditer(normalized):
            if is_phone_candidate(normalized, match):
                add_detection(detections, seen, "phone_number_candidate", region_index, score * 0.72, box)
        for match in CARD_RE.finditer(value):
            digits = re.sub(r"\D", "", match.group(0))
            if luhn_valid(digits):
                add_detection(detections, seen, "bank_card", region_index, score * 0.99, box)
        for match in CN_ID_RE.finditer(value):
            if cn_id_valid(match.group(0)):
                add_detection(detections, seen, "identity_number", region_index, score * 0.99, box)
        folded = value.casefold()
        for kind, keywords in rules["privacyKeywords"].items():
            if any(str(keyword).casefold() in folded for keyword in keywords):
                add_detection(detections, seen, str(kind), region_index, score * 0.7, box)
                if kind == "credential" and score >= 0.8:
                    for keyword in keywords:
                        pattern = re.escape(str(keyword)) + r"\s*[:：=]\s*([A-Za-z0-9_@!#$%*+./=-]{4,})"
                        match = re.search(pattern, folded)
                        if match and (any(char.isdigit() for char in match[1])
                                      or len(match[1]) >= 8 and not match[1].isalpha()):
                            add_detection(detections, seen, "credential_value", region_index, score * 0.99, box)
                            break
        for kind, keywords in rules["adultKeywords"].items():
            if any(str(keyword).casefold() in folded for keyword in keywords):
                add_detection(detections, seen, str(kind), region_index, score * 0.82, box)
        del value, folded
    detected_types = sorted({item["type"] for item in detections})
    content_tags = [kind for kind in detected_types if kind == "conversation"]
    if accepted_regions:
        content_tags.append("text_present")
        dense_threshold = int(rules["denseTextCharacterThreshold"])
        medium_threshold = int(rules.get("mediumTextCharacterThreshold", 60))
        if character_count >= dense_threshold:
            content_tags.append("text_amount:dense")
        elif character_count >= medium_threshold:
            content_tags.append("text_amount:medium")
        else:
            content_tags.append("text_amount:low")

        many_region_threshold = int(rules.get("manyRegionThreshold", 20))
        moderate_region_threshold = int(rules.get("moderateRegionThreshold", 6))
        if accepted_regions >= many_region_threshold:
            content_tags.append("region_count:many")
        elif accepted_regions >= moderate_region_threshold:
            content_tags.append("region_count:moderate")
        else:
            content_tags.append("region_count:few")

        if cjk_character_count and latin_character_count:
            content_tags.append("script:mixed")
        elif cjk_character_count:
            content_tags.append("script:cjk")
        elif latin_character_count:
            content_tags.append("script:latin")
        else:
            content_tags.append("script:other")
    return {
        "ocrStats": {
            "regionCount": len(lines),
            "acceptedRegionCount": accepted_regions,
            "characterCount": character_count,
            "meanConfidence": round(confidence_total / accepted_regions, 4) if accepted_regions else 0.0,
            "orientationSuspect": any(line.get("orientationSuspect") for line in lines),
        },
        "privacyTags": sorted(privacy_types.intersection(detected_types)),
        "adultTags": sorted(adult_types.intersection(detected_types)),
        "contentTags": sorted(set(content_tags)),
        "detections": detections,
        "safetySignalMatched": bool(privacy_types.intersection(detected_types) or adult_types.intersection(detected_types)),
    }


def load_rules(path: Path) -> tuple[dict[str, Any], str]:
    resolved = path.expanduser().resolve(strict=True)
    raw = resolved.read_bytes()
    rules = json.loads(raw.decode("utf-8"))
    if int(rules.get("schemaVersion", 0)) != 1:
        raise ValueError("unsupported text-scan rules schema")
    for key in ("rulesetVersion", "privacyKeywords", "adultKeywords"):
        if key not in rules:
            raise ValueError(f"text-scan rules are missing {key}")
    return rules, hashlib.sha256(raw).hexdigest()


def source_storage(output_root: Path, source_identity: str) -> tuple[str, Path]:
    source_key = hashlib.sha256(source_identity.casefold().encode("utf-8")).hexdigest()[:16]
    return source_key, output_root / source_key


def ocr_evidence(connection: sqlite3.Connection, source_id: int, sha256: str) -> sqlite3.Row | None:
    return connection.execute(
        "SELECT result_json, model_revision, analyzed_at FROM specialized_analysis "
        "WHERE source_id = ? AND sha256 = ? AND analysis_kind = 'text_safety_ocr' "
        "AND status = 'succeeded' "
        "AND COALESCE(json_extract(result_json, '$.ocrSidecar.relativePath'), '') <> '' "
        "ORDER BY analyzed_at DESC, id DESC LIMIT 1",
        (source_id, sha256),
    ).fetchone()


def load_sidecar(connection: sqlite3.Connection, source_id: int, item: dict[str, Any], root: Path) -> dict[str, Any]:
    evidence = ocr_evidence(connection, source_id, item["sha256"])
    if evidence is None:
        raise FileNotFoundError("ocr_evidence_missing")
    result = json.loads(str(evidence["result_json"] or "{}"))
    relative = normalize_relative_path(str((result.get("ocrSidecar") or {}).get("relativePath", "")))
    if not relative:
        raise FileNotFoundError("ocr_sidecar_reference_missing")
    unresolved = root / relative
    path = unresolved.resolve(strict=True)
    if path == root or not path.is_relative_to(root) or not path.is_file():
        raise ValueError("ocr_sidecar_escaped_root")
    sidecar = json.loads(path.read_text(encoding="utf-8"))
    if int(sidecar.get("schemaVersion", 0)) != SIDECAR_SCHEMA_VERSION:
        raise ValueError("ocr_sidecar_schema_mismatch")
    if str(sidecar.get("sha256", "")).lower() != item["sha256"]:
        raise ValueError("ocr_sidecar_sha_mismatch")
    lines = sidecar.get("lines")
    if not isinstance(lines, list):
        raise ValueError("ocr_sidecar_lines_invalid")
    return {"sidecar": sidecar, "relativePath": relative, "ocrEvidenceRevision": str(evidence["model_revision"])}


def sidecar_relative_path(relative_path: str) -> str:
    normalized = normalize_relative_path(relative_path)
    if not normalized:
        raise ValueError("sidecar source path is empty")
    return normalized + ".ocr.json"


def build_sidecar(
    sha256: str, relative_path: str, run_id: str, engine: OcrEngine,
    signature: dict[str, Any], lines: list[dict[str, Any]],
    preprocessing: dict[str, Any] | None = None,
) -> dict[str, Any]:
    sidecar = {
        "schemaVersion": SIDECAR_SCHEMA_VERSION,
        "sha256": sha256,
        "relativePath": relative_path,
        "analyzedAt": utc_now(),
        "runId": run_id,
        "provider": engine.provider,
        "ocrModels": {
            "detection": {
                "id": signature["detectionModelId"],
                "revision": signature["detectionModelRevision"],
            },
            "recognition": {
                "id": signature["recognitionModelId"],
                "revision": signature["recognitionModelRevision"],
            },
        },
        "lines": [
            {
                "text": str(line.get("text", "")),
                "confidence": round(float(line.get("score", 0.0)), 6),
                "box": line.get("box"),
            }
            for line in lines
        ],
    }
    if preprocessing:
        sidecar["preprocessing"] = preprocessing
    return sidecar


def build_record(
    sha256: str, relative_path: str, run_id: str, engine: OcrEngine,
    signature: dict[str, Any], rules_sha256: str, analysis: dict[str, Any] | None,
    error_code: str | None, sidecar_relative: str = "",
) -> dict[str, Any]:
    record: dict[str, Any] = {
        "schemaVersion": OUTPUT_SCHEMA_VERSION,
        "resultSchemaVersion": RESULT_SCHEMA_VERSION,
        "sha256": sha256,
        "relativePath": relative_path,
        "status": "error" if error_code else "succeeded",
        **signature,
        "rulesSha256": rules_sha256,
        "provider": engine.provider,
        "analyzedAt": utc_now(),
        "runId": run_id,
        "recognizedTextPersisted": bool(sidecar_relative),
    }
    if error_code:
        record["errorCode"] = error_code
    else:
        record.update(analysis or {})
        record["sidecarSchemaVersion"] = SIDECAR_SCHEMA_VERSION
        record["sidecarRelativePath"] = sidecar_relative
    return record


def create_engine(arguments: argparse.Namespace) -> OcrEngine:
    return OcrEngine(
        Path(arguments.detection_model_dir), Path(arguments.recognition_model_dir),
        max_side=arguments.max_side,
        gpu_memory_limit_mib=arguments.gpu_memory_limit_mib,
        orientation_mode=getattr(arguments, "orientation_mode", "auto"),
    )


def command_doctor(arguments: argparse.Namespace) -> int:
    rules, rules_sha256 = load_rules(Path(arguments.rules))
    engine = create_engine(arguments)
    print(compact_json({
        **analysis_signature(rules),
        "rulesSha256": rules_sha256,
        "provider": engine.provider,
        "recognizedTextPersistence": "versioned-sidecar",
        "catalogAccess": "versioned-label-evidence-only",
        "maxInputSide": engine.max_side,
        "gpuMemoryLimitMiB": engine.gpu_memory_limit_mib,
        "perSessionGpuArenaLimitMiB": engine.session_gpu_memory_limit_mib,
    }))
    return 0


def scan_signature(rules: dict[str, Any], orientation: str, quality: str) -> dict[str, Any]:
    signature = analysis_signature(rules)
    return {**signature, "orientationMode": orientation, "inputQuality": quality, "orientationPolicyVersion": 1}


def backfill_scan_index(connection, source_identity, output_root, rules_path, orientation, quality):
    source_id = catalog.get_source_id(connection, source_identity)
    rules, rules_sha = load_rules(rules_path)
    signature = scan_signature(rules, orientation, quality)
    key, storage = source_storage(output_root, source_identity)
    index = load_index(storage / "index.json", key)
    return backfill_index_records(
        connection, source_id, index, signature, rules_sha, analysis_revision(signature, rules_sha),
    )


def command_analyze_unlocked(arguments: argparse.Namespace) -> int:
    rules, rules_sha256 = load_rules(Path(arguments.rules))
    orientation = getattr(arguments, "orientation_mode", "auto")
    quality = getattr(arguments, "input_quality", "original")
    signature = scan_signature(rules, orientation, quality)
    revision = analysis_revision(signature, rules_sha256)
    output_root = Path(arguments.output_root).expanduser().resolve()
    sidecar_root = Path(arguments.sidecar_root).expanduser().resolve()
    database_path = arguments.database
    connection = worker_connection(database_path, readonly=True)
    output = ResultBatches(connection, arguments.worker_run, ("specialized_analysis",))
    try:
        source = source_record(connection, arguments.source_identity)
        source_id = int(source["id"])
        source_root = Path(str(source["linux_root"])).resolve(strict=True)
        if output_root == source_root or output_root.is_relative_to(source_root):
            raise ValueError("text-scan output cannot be inside the image source")
        if sidecar_root == source_root or sidecar_root.is_relative_to(source_root):
            raise ValueError("OCR sidecar root cannot be inside the read-only image source")
        candidates = select_candidates(connection, source_id, arguments, revision)
        if not candidates:
            print("Text scan: 0 eligible images")
            return 0
        ocr_model_id = f"{DETECTION_MODEL_ID}+{RECOGNITION_MODEL_ID}"
        ocr_model_revision = f"{DETECTION_MODEL_REVISION}+{RECOGNITION_MODEL_REVISION}:{revision}"
        timing_events.stage(
            analysis_kind=ANALYSIS_KIND, stage="load", state="start", task="text-scan",
            model_id=ocr_model_id, model_revision=ocr_model_revision, profile_key=revision,
        )
        load_started = time.monotonic()
        engine = create_engine(arguments)
        timing_events.stage(
            analysis_kind=ANALYSIS_KIND, stage="load", state="end",
            seconds=time.monotonic() - load_started, task="text-scan",
            model_id=ocr_model_id, model_revision=ocr_model_revision,
            profile_key=revision, provider=getattr(engine, "provider", ""),
        )
        run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:8]
        workers = max(1, int(getattr(arguments, "workers", 4) or 4))
        pace_ms = max(0, int(getattr(arguments, "pace_ms", 0) or 0))
        print(
            f"Text scan: {len(candidates)} item(s); PP-OCRv6-medium; provider={engine.provider}; "
            f"workers={workers}; rec-batch=32; pace-ms={pace_ms}; "
            f"catalog labels=versioned; OCR text sidecars={sidecar_root}; max-side={engine.max_side}; "
            f"GPU arena budget={engine.gpu_memory_limit_mib} MiB total ({engine.session_gpu_memory_limit_mib} MiB/session)"
        )
        succeeded = 0
        failed = 0
        consecutive_gpu_failures = 0
        total = len(candidates)

        def decode_one(row: sqlite3.Row) -> tuple[str, str, Any, Any, Any, dict[str, Any], Exception | None]:
            sha = str(row["sha256"])
            rel = str(row["relative_path"])
            try:
                path = catalog.resolve_content_file(source_root, rel, sha, decoder_connection, source_id)
                previous = {}
                input_quality = quality
                if quality == "auto" and path.suffix.lower() in {".jpg", ".jpeg", ".png"}:
                    previous = prior_ocr_stats(decoder_connection, source_id, sha)
                    if (orientation == "four_way"
                            or (previous.get("regionCount") or 0) >= int(rules.get("manyRegionThreshold", 20))
                            or (previous.get("characterCount") or 0) >= int(rules["denseTextCharacterThreshold"])):
                        input_quality = "original"
                img, original_size = load_ocr_input(path, sha, input_quality)
                return sha, rel, path, img, original_size, previous, None
            except Exception as err:
                return sha, rel, None, None, None, {}, err

        chunk_size = max(4, workers * 2)
        with (
            contextlib.closing(worker_connection(database_path, readonly=True, check_same_thread=False)) as decoder_connection,
            ThreadPoolExecutor(max_workers=workers) as pool,
        ):
            item_number = 0
            for start in range(0, total, chunk_size):
                chunk = candidates[start:start + chunk_size]
                # Start OCR as soon as the first ordered decode is ready.
                for sha256, relative_path, path, image, original_size, previous, decode_error in pool.map(decode_one, chunk):
                    item_number += 1
                    lines = None
                    preprocessing = None
                    sidecar = None
                    item_started = time.monotonic()
                    item_status = "failed"
                    item_error = ""
                    try:
                        if decode_error is not None:
                            raise decode_error
                        lines, preprocessing = engine.extract_lines_adaptive(image)
                        preprocessing["inputSource"] = "original"
                        if original_size is not None:
                            use_original = quality == "auto" and needs_original_resolution(lines, previous, rules)
                            if use_original:
                                lines, preprocessing = engine.extract_lines_adaptive(load_image_bgr(path))
                                preprocessing["inputSource"] = "original_fallback"
                            else:
                                width, height = original_size
                                rescale_line_boxes(lines, width / image.shape[1], height / image.shape[0])
                                preprocessing["inputSource"] = "hq_cache"
                        sidecar_relative = sidecar_relative_path(relative_path)
                        sidecar = build_sidecar(
                            sha256, relative_path, run_id, engine, signature, lines, preprocessing,
                        )
                        analysis = analyze_ephemeral_text(lines, rules)
                        analysis["ocrStats"].update(preprocessing)
                        record = build_record(
                            sha256, relative_path, run_id, engine, signature, rules_sha256,
                            analysis, None, sidecar_relative,
                        )
                        succeeded += 1
                        item_status = "succeeded"
                        print(
                            f"[{item_number}/{total}] {sha256[:12]} "
                            f"regions={analysis['ocrStats']['acceptedRegionCount']} "
                            f"privacy={len(analysis['privacyTags'])} adult={len(analysis['adultTags'])} "
                            f"max-side={preprocessing['appliedMaxSide']} "
                            f"gpu-retries={preprocessing['gpuMemoryRetryCount']}"
                            + (" gpu-session=recreated" if preprocessing["gpuSessionRebuilt"] else ""),
                            flush=True,
                        )
                    except Image.DecompressionBombError:
                        timing_events.skip_large_image(sha256)
                        continue
                    except Exception as error:
                        failed += 1
                        if isinstance(error, ValueError):
                            error_code = "source_changed"
                        elif isinstance(error, ImageDecodeError):
                            error_code = "image_decode_failed"
                        elif is_ort_cuda_memory_error(error):
                            error_code = "ocr_gpu_memory_exhausted"
                        else:
                            error_code = f"ocr_inference_failed:{type(error).__name__}"
                        item_error = error_code
                        record = build_record(
                            sha256, relative_path, run_id, engine, signature, rules_sha256, None, error_code,
                        )
                        print(f"[{item_number}/{total}] {sha256[:12]} ERROR {error_code}", file=sys.stderr, flush=True)
                    finally:
                        if lines is not None:
                            for line in lines:
                                line.clear()
                            lines.clear()
                        del lines, image, preprocessing
                    with output.writing():
                        if item_status == "succeeded":
                            atomic_json(output.artifacts / "sidecars" / sidecar_relative, sidecar)
                        save_catalog_record(output.db, source_id, record, revision, commit=False)
                        output.artifacts.mkdir(exist_ok=True)
                        with (output.artifacts / f"{run_id}.jsonl").open("a", encoding="utf-8") as stream:
                            stream.write(compact_json(record) + "\n")
                    timing_events.item(
                        analysis_kind=ANALYSIS_KIND, task="text-scan", status=item_status,
                        seconds=time.monotonic() - item_started, index=item_number,
                        total=total, model_id=ocr_model_id,
                        model_revision=ocr_model_revision, profile_key=revision,
                        provider=getattr(engine, "provider", ""), error_code=item_error,
                    )
                    if item_error == "ocr_gpu_memory_exhausted":
                        consecutive_gpu_failures += 1
                    else:
                        consecutive_gpu_failures = 0
                    if consecutive_gpu_failures >= MAX_CONSECUTIVE_GPU_MEMORY_FAILURES:
                        print(
                            "Text scan halted after consecutive CUDA allocation failures; "
                            "completed OCR results are saved",
                            file=sys.stderr, flush=True,
                        )
                        output.close(publish=True)
                        return 2
                    if pace_ms > 0:
                        time.sleep(pace_ms / 1000.0)
        output.close(publish=True)
        print(f"Text scan complete: succeeded={succeeded}; failed={failed}; output={output_root}")
        return 2 if failed else 0
    finally:
        output.close(publish=False)
        connection.close()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Image-only PP-OCRv6 privacy and adult text scanner")
    parser.add_argument("--database")
    parser.add_argument("--worker-run", type=Path)
    parser.add_argument("--detection-model-dir", required=True)
    parser.add_argument("--recognition-model-dir", required=True)
    parser.add_argument("--rules", required=True)
    parser.add_argument("--output-root", required=True)
    parser.add_argument("--sidecar-root", required=True)
    parser.add_argument("--max-side", type=int, default=DEFAULT_MAX_SIDE)
    parser.add_argument("--gpu-memory-limit-mib", type=int, default=DEFAULT_GPU_MEMORY_LIMIT_MIB)
    parser.add_argument("--orientation-mode", choices=("auto", "four_way"), default="auto")
    parser.add_argument("--input-quality", choices=("auto", "original", "hq_cache"), default="auto")
    subparsers = parser.add_subparsers(dest="command", required=True)
    doctor = subparsers.add_parser("doctor")
    doctor.set_defaults(handler=command_doctor)
    analyze = subparsers.add_parser("analyze")
    analyze.add_argument("--source-identity", required=True)
    analyze.add_argument("--album", default="")
    analyze.add_argument("--input-path", default="")
    analyze.add_argument("--extension", action="append")
    analyze.add_argument("--sha256")
    analyze.add_argument("--limit", type=int, default=20)
    analyze.add_argument("--workers", type=int, default=4)
    analyze.add_argument("--pace-ms", type=int, default=0)
    analyze.add_argument("--random", action="store_true")
    analyze.add_argument("--force", action="store_true")
    analyze.add_argument("--ocr-selection", choices=("all", "suspect"), default="all")
    analyze.add_argument("--scope", choices=("active", "archived", "all"), default="active")
    analyze.add_argument("--classification", choices=catalog.CLASSIFICATION_SCOPES, default="uncategorized")
    analyze.set_defaults(handler=command_analyze_unlocked)
    return parser


def main() -> int:
    catalog.enable_line_buffered_stdio()
    parser = build_parser()
    arguments = parser.parse_args()
    if arguments.command == "analyze" and (arguments.database is None or arguments.worker_run is None):
        parser.error("analyze requires --database and --worker-run")
    if getattr(arguments, "limit", 0) < 0:
        parser.error("--limit must be nonnegative")
    if getattr(arguments, "album", "") and getattr(arguments, "input_path", ""):
        parser.error("--album and --input-path are mutually exclusive")
    if not 1024 <= arguments.max_side <= 4000:
        parser.error("--max-side must be between 1024 and 4000")
    if not 2048 <= arguments.gpu_memory_limit_mib <= 14336:
        parser.error("--gpu-memory-limit-mib must be between 2048 and 14336")
    try:
        return int(arguments.handler(arguments))
    except KeyboardInterrupt:
        print("Text scan stopped safely; completed JSONL and index checkpoints remain", file=sys.stderr)
        return 130
    except Exception as error:
        print(f"Text scan error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
