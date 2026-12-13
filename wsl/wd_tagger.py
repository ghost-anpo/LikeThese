#!/usr/bin/env python3
"""Local, versioned WD Tagger inference for indexed image content."""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import random
import re
import sqlite3
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from platform_compat import fast_temp_dir, onnx_providers

import numpy as np
from PIL import Image, ImageOps

import catalog
from batch_prefetch import prefetch_batches
from library_scope import worker_connection
from worker_handoff import ResultBatches
import heif_decode
import timing_events


MODEL_ID = "SmilingWolf/wd-eva02-large-tagger-v3"
MODEL_REVISION = "b25b82a03f7282e41aa2f257a52c7583b710bd1c"
PREPROCESSING_VERSION = 1
DEFAULT_GENERAL_THRESHOLD = 0.35
DEFAULT_CHARACTER_THRESHOLD = 0.85
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def json_text(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def normalize_album(value: str) -> str:
    normalized = str(value or "").replace("\\", "/").strip("/")
    if normalized and any(part in {"", ".", ".."} for part in normalized.split("/")):
        raise ValueError("album path is unsafe")
    return normalized


def normalize_extensions(value: str) -> list[str]:
    extensions: list[str] = []
    for raw in str(value or "").split(","):
        normalized = raw.strip().lower().lstrip(".")
        if not normalized:
            continue
        if not re.fullmatch(r"[a-z0-9]{2,8}", normalized):
            raise ValueError(f"unsafe file extension: {raw}")
        extension = f".{normalized}"
        if extension not in catalog.IMAGE_EXTENSIONS:
            raise ValueError(f"unsupported image extension: {raw}")
        if extension not in extensions:
            extensions.append(extension)
    return extensions


class WdTagger:
    def __init__(
        self, model_dir: Path, general_threshold: float, character_threshold: float,
    ) -> None:
        self.model_dir = model_dir.expanduser().resolve(strict=True)
        self.model_path = self.model_dir / "model.onnx"
        self.labels_path = self.model_dir / "selected_tags.csv"
        if not self.model_path.is_file() or not self.labels_path.is_file():
            raise FileNotFoundError("model.onnx or selected_tags.csv is missing")
        self.general_threshold = float(general_threshold)
        self.character_threshold = float(character_threshold)
        if not 0.0 <= self.general_threshold <= 1.0 or not 0.0 <= self.character_threshold <= 1.0:
            raise ValueError("tag thresholds must be between 0 and 1")
        self.labels = self._read_labels()
        self.label_data_sha256 = file_sha256(self.labels_path)
        import onnxruntime as ort

        if hasattr(ort, "preload_dlls"):
            ort.preload_dlls(directory="")
        # CoreML compilation of these graphs can exhaust unified memory on 16 GB Macs.
        providers = onnx_providers(ort, coreml=False)
        if not providers:
            raise RuntimeError("ONNX Runtime has no usable execution provider")
        options = ort.SessionOptions()
        options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        self.session = ort.InferenceSession(str(self.model_path), sess_options=options, providers=providers)
        self.provider = self.session.get_providers()[0]
        if "CUDAExecutionProvider" in providers and self.provider != "CUDAExecutionProvider":
            raise RuntimeError("CUDA provider was requested but ONNX Runtime fell back to CPU")
        self.input = self.session.get_inputs()[0]
        self.output = self.session.get_outputs()[0]
        shape = self.input.shape
        self.image_size = int(shape[1]) if len(shape) == 4 and isinstance(shape[1], int) else 448
        output_shape = self.output.shape
        if len(output_shape) != 2:
            raise RuntimeError(f"unexpected model output shape: {output_shape}")

    def _read_labels(self) -> list[dict[str, Any]]:
        with self.labels_path.open("r", encoding="utf-8", newline="") as stream:
            rows = [
                {"name": str(row["name"]), "category": int(row["category"])}
                for row in csv.DictReader(stream)
            ]
        if not rows:
            raise RuntimeError("selected_tags.csv is empty")
        return rows

    @staticmethod
    def _open_image(path: Path) -> Image.Image:
        try:
            with Image.open(path) as source:
                source.load()
                return ImageOps.exif_transpose(source).convert("RGBA")
        except Image.DecompressionBombError:
            raise
        except Exception as pillow_error:
            if path.suffix.casefold() in {".heic", ".heif"}:
                try:
                    with tempfile.TemporaryDirectory(
                        prefix="image-library-heif-",
                        dir=fast_temp_dir(),
                    ) as directory:
                        decoded_path = Path(directory) / "frame.png"
                        if heif_decode.decode_heif(path, decoded_path):
                            with Image.open(decoded_path) as source:
                                source.load()
                                return source.convert("RGBA")
                except (FileNotFoundError, OSError, subprocess.SubprocessError):
                    pass
            result = subprocess.run(
                [
                    "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error",
                    "-i", str(path), "-frames:v", "1", "-map_metadata", "-1",
                    "-f", "image2pipe", "-vcodec", "png", "-",
                ],
                capture_output=True, check=False, timeout=90,
            )
            if result.returncode != 0 or not result.stdout:
                detail = result.stderr.decode("utf-8", errors="replace").strip()
                raise RuntimeError(f"image decode failed: {detail or pillow_error}") from pillow_error
            with Image.open(io.BytesIO(result.stdout)) as source:
                source.load()
                return source.convert("RGBA")

    def _prepare(self, path: Path) -> np.ndarray:
        image = self._open_image(path)
        background = Image.new("RGBA", image.size, (255, 255, 255, 255))
        background.alpha_composite(image)
        rgb = background.convert("RGB")
        side = max(rgb.width, rgb.height)
        square = Image.new("RGB", (side, side), (255, 255, 255))
        square.paste(rgb, ((side - rgb.width) // 2, (side - rgb.height) // 2))
        resized = square.resize((self.image_size, self.image_size), Image.Resampling.BICUBIC)
        bgr = np.asarray(resized, dtype=np.float32)[:, :, ::-1]
        return np.expand_dims(np.ascontiguousarray(bgr), axis=0)

    def analyze(self, path: Path) -> dict[str, Any]:
        probabilities = np.asarray(
            self.session.run([self.output.name], {self.input.name: self._prepare(path)})[0]
        )[0]
        if len(probabilities) != len(self.labels):
            raise RuntimeError(
                f"model emitted {len(probabilities)} values for {len(self.labels)} labels"
            )
        ratings: list[dict[str, Any]] = []
        general: list[dict[str, Any]] = []
        characters: list[dict[str, Any]] = []
        for label, raw_score in zip(self.labels, probabilities, strict=True):
            score = float(raw_score)
            item = {"name": label["name"], "score": round(score, 7)}
            if label["category"] == 9:
                ratings.append(item)
            elif label["category"] == 0 and score >= self.general_threshold:
                general.append(item)
            elif label["category"] == 4 and score >= self.character_threshold:
                characters.append(item)
        ratings.sort(key=lambda item: item["score"], reverse=True)
        general.sort(key=lambda item: item["score"], reverse=True)
        characters.sort(key=lambda item: item["score"], reverse=True)
        return {
            "rating": ratings[0]["name"] if ratings else "unknown",
            "ratingScores": ratings,
            "generalTags": general,
            "characterTags": characters,
            "thresholds": {
                "general": self.general_threshold,
                "character": self.character_threshold,
            },
        }


def source_record(connection: sqlite3.Connection, identity: str) -> sqlite3.Row:
    row = connection.execute(
        "SELECT id, linux_root FROM sources WHERE identity = ?", (identity,)
    ).fetchone()
    if row is None:
        raise ValueError("catalog source does not exist")
    return row


def load_only_failed_shas(path: str) -> list[str]:
    """Read a server-generated, bounded list of failure SHAs to re-run exactly.

    The file is produced by the review server from its own preview; the worker
    never accepts arbitrary client SHAs.  Each entry is re-validated so a
    malformed plan fails closed instead of widening the queue.
    """
    shas: list[str] = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        token = line.strip().lower()
        if not token:
            continue
        if not SHA256_RE.fullmatch(token):
            raise ValueError("only-failed SHA list contains an invalid SHA-256")
        shas.append(token)
    return shas


def select_candidates(
    connection: sqlite3.Connection, source_id: int, arguments: argparse.Namespace,
) -> list[sqlite3.Row]:
    manual = bool(arguments.sha256)
    only_failed_file = str(getattr(arguments, "only_failed_file", "") or "")
    retry_shas = load_only_failed_shas(only_failed_file) if only_failed_file else []
    conditions = [
        "a.source_id = ?",
        (catalog.scope_condition(getattr(arguments, "scope", "active")) if not manual else "1 = 1"),
        (catalog.classification_scope_condition(
            getattr(arguments, "classification", "uncategorized"), "a"
        ) if not manual else "1 = 1"),
        "a.media_kind = 'image'",
    ]
    parameters: list[Any] = [source_id]
    if arguments.sha256:
        if not SHA256_RE.fullmatch(arguments.sha256):
            raise ValueError("invalid SHA-256")
        conditions.append("a.sha256 = ?")
        parameters.append(arguments.sha256)
    elif only_failed_file:
        if retry_shas:
            placeholders = ",".join("?" for _ in retry_shas)
            conditions.append(f"a.sha256 IN ({placeholders})")
            parameters.extend(retry_shas)
        else:
            conditions.append("0 = 1")
    elif not arguments.all_content:
        conditions.append(
            "(a.content_type = 'artwork' OR a.visual_medium IN ('illustration','painting','manga') "
            "OR a.artwork_candidate = 1)"
        )
    album = normalize_album(arguments.album)
    if album:
        escaped = album.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        conditions.append("(a.relative_path = ? OR a.relative_path LIKE ? ESCAPE '\\')")
        parameters.extend([album, escaped + "/%"])
    extensions = normalize_extensions(arguments.extension)
    if extensions:
        placeholders = ",".join("?" for _ in extensions)
        conditions.append(f"LOWER(a.extension) IN ({placeholders})")
        parameters.extend(extensions)
    if not arguments.force:
        conditions.append(
            "NOT EXISTS (SELECT 1 FROM specialized_analysis sa WHERE sa.source_id = a.source_id "
            "AND sa.sha256 = a.sha256 AND sa.analysis_kind = 'wd_tagger' AND sa.model_id = ? AND sa.model_revision = ? "
            "AND sa.preprocessing_version = ? AND sa.status = 'succeeded')"
        )
        parameters.extend([MODEL_ID, MODEL_REVISION, PREPROCESSING_VERSION])
    order = "RANDOM()" if arguments.random else "MIN(a.relative_path) COLLATE NOCASE"
    query = f"""
        SELECT a.sha256, MIN(a.relative_path) AS relative_path
        FROM assets a WHERE {' AND '.join(conditions)}
        GROUP BY a.sha256 ORDER BY {order} LIMIT ?
    """
    parameters.append(catalog.sqlite_limit(arguments.limit))
    return connection.execute(query, parameters).fetchall()


def resolve_source_file(root: Path, relative_path: str, expected_sha256: str) -> Path:
    unresolved = root / relative_path
    path = unresolved.resolve(strict=True)
    if unresolved.is_symlink() or path == root or not path.is_relative_to(root) or not path.is_file():
        raise ValueError("catalog path escaped the read-only source root")
    actual = file_sha256(path)
    if actual != expected_sha256:
        raise ValueError("source bytes changed after the last catalog scan")
    return path


def save_result(
    connection: sqlite3.Connection, source_id: int, sha256: str, tagger: WdTagger,
    result: dict[str, Any] | None, error: str | None,
    *, commit: bool = True,
) -> None:
    now = utc_now()
    status = "error" if error else "succeeded"
    connection.execute(
        """
        INSERT INTO specialized_analysis(
          source_id, sha256, model_id, model_revision, preprocessing_version, provider,
          status, rating, rating_scores_json, general_tags_json, character_tags_json,
          thresholds_json, label_data_sha256, analyzed_at, error, analysis_kind,
          result_schema_version, result_json, artifact_versions_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'wd_tagger', 1, ?, ?)
        ON CONFLICT(source_id, sha256, analysis_kind, model_id, model_revision, preprocessing_version)
        DO UPDATE SET provider = excluded.provider, status = excluded.status,
          rating = excluded.rating, rating_scores_json = excluded.rating_scores_json,
          general_tags_json = excluded.general_tags_json,
          character_tags_json = excluded.character_tags_json,
          thresholds_json = excluded.thresholds_json,
          label_data_sha256 = excluded.label_data_sha256,
          analyzed_at = excluded.analyzed_at, error = excluded.error,
          analysis_kind = excluded.analysis_kind,
          result_schema_version = excluded.result_schema_version,
          result_json = excluded.result_json,
          artifact_versions_json = excluded.artifact_versions_json
        """,
        (
            source_id, sha256, MODEL_ID, MODEL_REVISION, PREPROCESSING_VERSION,
            tagger.provider, status, None if result is None else result["rating"],
            None if result is None else json_text(result["ratingScores"]),
            None if result is None else json_text(result["generalTags"]),
            None if result is None else json_text(result["characterTags"]),
            None if result is None else json_text(result["thresholds"]),
            tagger.label_data_sha256, now, error,
            None if result is None else json_text(result),
            json_text({
                "modelId": MODEL_ID,
                "modelRevision": MODEL_REVISION,
                "labelDataSha256": tagger.label_data_sha256,
            }),
        ),
    )
    if commit:
        connection.commit()


def command_doctor(arguments: argparse.Namespace) -> int:
    tagger = WdTagger(Path(arguments.model_dir), arguments.general_threshold, arguments.character_threshold)
    print(json_text({
        "modelId": MODEL_ID, "modelRevision": MODEL_REVISION,
        "provider": tagger.provider, "imageSize": tagger.image_size,
        "labelCount": len(tagger.labels), "labelDataSha256": tagger.label_data_sha256,
    }))
    return 0


def command_analyze(arguments: argparse.Namespace) -> int:
    database_path = arguments.database
    connection = worker_connection(database_path, readonly=True)
    decoder = worker_connection(database_path, readonly=True, check_same_thread=False)
    decoder.row_factory = sqlite3.Row
    results = ResultBatches(connection, arguments.worker_run, ("specialized_analysis",))
    try:
        source = source_record(connection, arguments.source_identity)
        source_id = int(source["id"])
        root = Path(source["linux_root"]).resolve(strict=True)
        candidates = select_candidates(connection, source_id, arguments)
        only_failed_file = str(getattr(arguments, "only_failed_file", "") or "")
        if only_failed_file and not arguments.force:
            failed_rows = connection.execute(
                "SELECT DISTINCT sa.sha256 AS sha256 FROM specialized_analysis sa "
                "WHERE sa.source_id = ? AND sa.analysis_kind = 'wd_tagger' AND sa.model_id = ? AND sa.model_revision = ? "
                "AND sa.preprocessing_version = ? AND sa.status = 'error'",
                (source_id, MODEL_ID, MODEL_REVISION, PREPROCESSING_VERSION),
            ).fetchall()
            retry_set = {str(row["sha256"]) for row in failed_rows}
            candidates = [row for row in candidates if str(row["sha256"]) in retry_set]
        if arguments.sha256 and not candidates and not arguments.force:
            print("WD Tagger: current model revision already has a result for this SHA-256")
            return 0
        if arguments.sha256 and not candidates:
            raise ValueError("SHA-256 is not active in this catalog")
        timing_events.stage(
            analysis_kind="wd_tagger", stage="load", state="start",
            task="wd-tagger", model_id=MODEL_ID, model_revision=MODEL_REVISION,
        )
        load_started = time.monotonic()
        tagger = WdTagger(Path(arguments.model_dir), arguments.general_threshold, arguments.character_threshold)
        timing_events.stage(
            analysis_kind="wd_tagger", stage="load", state="end",
            seconds=time.monotonic() - load_started, task="wd-tagger",
            model_id=MODEL_ID, model_revision=MODEL_REVISION,
            provider=getattr(tagger, "provider", ""),
        )
        preview_root_raw = str(getattr(arguments, "preview_root", "") or "").strip()
        thumbs_dir = (Path(preview_root_raw).expanduser().resolve() / "thumbs") if preview_root_raw else None
        workers = max(1, int(getattr(arguments, "workers", 8) or 8))
        pace_ms = max(0, int(getattr(arguments, "pace_ms", 0) or 0))
        print(
            f"WD Tagger: {len(candidates)} item(s); {MODEL_ID}@{MODEL_REVISION[:12]}; "
            f"provider={tagger.provider}; workers={workers}; thumbs={'on' if thumbs_dir else 'off'}; source is read-only"
        )
        succeeded = 0
        failed = 0
        total = len(candidates)

        def load_tensor(row: sqlite3.Row) -> tuple[str, Any, str | None]:
            sha = str(row["sha256"])
            try:
                thumb = (thumbs_dir / f"{sha}.jpg") if thumbs_dir else None
                if thumb is not None and thumb.is_file() and thumb.stat().st_size > 100:
                    return sha, tagger._prepare(thumb), None
                path = catalog.resolve_content_file(root, str(row["relative_path"]), sha, decoder, source_id)
                return sha, tagger._prepare(path), None
            except Image.DecompressionBombError:
                return sha, None, timing_events.IMAGE_TOO_LARGE
            except Exception as error:
                return sha, None, str(error)[:1000]

        def parse_probs(probs: np.ndarray) -> dict[str, Any]:
            ratings: list[dict[str, Any]] = []
            general_tags: list[dict[str, Any]] = []
            character_tags: list[dict[str, Any]] = []
            for label, raw_score in zip(tagger.labels, probs, strict=True):
                score = float(raw_score)
                item = {"name": label["name"], "score": round(score, 7)}
                cat = label["category"]
                if cat == 9:
                    ratings.append(item)
                elif cat == 0 and score >= tagger.general_threshold:
                    general_tags.append(item)
                elif cat == 4 and score >= tagger.character_threshold:
                    character_tags.append(item)
            ratings.sort(key=lambda item: item["score"], reverse=True)
            general_tags.sort(key=lambda item: item["score"], reverse=True)
            character_tags.sort(key=lambda item: item["score"], reverse=True)
            return {
                "rating": ratings[0]["name"] if ratings else "unknown",
                "ratingScores": ratings,
                "generalTags": general_tags,
                "characterTags": character_tags,
                "thresholds": {
                    "general": tagger.general_threshold,
                    "character": tagger.character_threshold,
                },
            }

        batch_size = arguments.batch_size if (sys.platform != "darwin" and len(tagger.input.shape) == 4 and not isinstance(tagger.input.shape[0], int)) else 1
        for start, chunk, loaded in prefetch_batches(
            candidates, max(batch_size, 16), load_tensor, workers=workers,
        ):
            t0 = time.monotonic()
            ok_items = [(sha, arr) for sha, arr, err in loaded if err is None and arr is not None]
            err_map = {sha: err for sha, arr, err in loaded if err is not None or arr is None}
            results_map: dict[str, dict[str, Any]] = {}
            if ok_items:
                if batch_size > 1:
                    for b0 in range(0, len(ok_items), batch_size):
                        sub = ok_items[b0:b0 + batch_size]
                        batched = np.concatenate([arr for _, arr in sub], axis=0)
                        outs = tagger.session.run([tagger.output.name], {tagger.input.name: batched})[0]
                        for (sha, _), row_probs in zip(sub, outs):
                            results_map[sha] = parse_probs(row_probs)
                else:
                    for sha, arr in ok_items:
                        outs = tagger.session.run([tagger.output.name], {tagger.input.name: arr})[0][0]
                        results_map[sha] = parse_probs(outs)
            per_item_sec = (time.monotonic() - t0) / max(1, len(chunk))
            for offset_i, row in enumerate(chunk, start=1):
                idx = start + offset_i
                sha256 = str(row["sha256"])
                if err_map.get(sha256) == timing_events.IMAGE_TOO_LARGE:
                    timing_events.skip_large_image(sha256)
                    continue
                if sha256 in results_map:
                    result = results_map[sha256]
                    with results.writing():
                        save_result(results.db, source_id, sha256, tagger, result, None, commit=False)
                    succeeded += 1
                    if offset_i == len(chunk) or idx <= 5 or idx % 50 == 0:
                        timing_events.emit(
                            type="item", analysisKind="wd_tagger", task="wd-tagger",
                            modelId=MODEL_ID, modelRevision=MODEL_REVISION,
                            provider=getattr(tagger, "provider", ""),
                            index=idx, total=total, status="succeeded",
                            seconds=round(per_item_sec, 4),
                        )
                        print(
                            f"[{idx}/{total}] {sha256[:12]} rating={result['rating']} "
                            f"general={len(result['generalTags'])} character={len(result['characterTags'])}",
                            flush=True,
                        )
                else:
                    failed += 1
                    message = err_map.get(sha256, "decode failed")
                    with results.writing():
                        save_result(results.db, source_id, sha256, tagger, None, message, commit=False)
                    print(f"[{idx}/{total}] {sha256[:12]} ERROR: {message}", file=sys.stderr, flush=True)
            if pace_ms > 0:
                time.sleep(pace_ms / 1000.0)
        results.close(publish=True)
        print(f"WD Tagger complete: succeeded={succeeded}; failed={failed}")
        return 1 if failed else 0
    except KeyboardInterrupt:
        print("WD Tagger stopped safely; completed SHA results were committed", file=sys.stderr)
        return 130
    finally:
        results.close(publish=False)
        decoder.close()
        connection.close()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Local WD EVA02 tagger")
    parser.add_argument("--database")
    parser.add_argument("--worker-run", type=Path)
    parser.add_argument("--model-dir", required=True)
    parser.add_argument("--general-threshold", type=float, default=DEFAULT_GENERAL_THRESHOLD)
    parser.add_argument("--character-threshold", type=float, default=DEFAULT_CHARACTER_THRESHOLD)
    subparsers = parser.add_subparsers(dest="command", required=True)
    doctor = subparsers.add_parser("doctor")
    doctor.set_defaults(handler=command_doctor)
    analyze = subparsers.add_parser("analyze")
    analyze.add_argument("--source-identity", required=True)
    analyze.add_argument("--sha256")
    analyze.add_argument("--album", default="")
    analyze.add_argument("--extension", default="")
    analyze.add_argument("--limit", type=int, default=20)
    analyze.add_argument("--preview-root", default="")
    analyze.add_argument("--batch-size", type=int, choices=(1, 2, 4), default=4)
    analyze.add_argument("--workers", type=int, default=8)
    analyze.add_argument("--pace-ms", type=int, default=0)
    analyze.add_argument("--random", action="store_true")
    analyze.add_argument("--force", action="store_true")
    analyze.add_argument("--scope", choices=("active", "archived", "all"), default="active")
    analyze.add_argument("--classification", choices=catalog.CLASSIFICATION_SCOPES, default="uncategorized")
    analyze.add_argument("--all-content", action="store_true")
    analyze.add_argument(
        "--only-failed-file", default="",
        help="server-generated list of current failure SHAs to re-run exactly",
    )
    analyze.set_defaults(handler=command_analyze)
    return parser


def main() -> int:
    catalog.enable_line_buffered_stdio()
    parser = build_parser()
    arguments = parser.parse_args()
    if arguments.command == "analyze" and (arguments.database is None or arguments.worker_run is None):
        parser.error("analyze requires --database and --worker-run")
    if getattr(arguments, "limit", 0) < 0:
        parser.error("--limit must be nonnegative")
    try:
        return int(arguments.handler(arguments))
    except Exception as error:
        print(f"WD Tagger error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
