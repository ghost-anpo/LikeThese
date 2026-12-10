#!/usr/bin/env python3
"""Deterministic RAM++ dense tagging for locally indexed image content."""

from __future__ import annotations

import argparse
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
import warnings
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageOps

import catalog
import heif_decode
import timing_events
from important_tag_summary import POLICY_VERSION, policy_fingerprint, summarize_tag_scores


MODEL_ID = "xinyu1205/recognize-anything-plus-model"
MODEL_REPO_REVISION = "84d4aee3a0265c4e0df1f714f0572011d1bf2ec3"
MODEL_CODE_REVISION = "7cb804a8609e9f4b1a50b7f31436d2df40bb9481"
TOKENIZER_ID = "bert-base-uncased"
TOKENIZER_REVISION = "86b5e0934494bd15c9632b12f734a8a67f723594"
CHECKPOINT_FILE = "ram_plus_swin_large_14m.pth"
CHECKPOINT_SHA256 = "497c178836ba66698ca226c7895317e6e800034be986452dbd2593298d50e87d"
PREPROCESSING_VERSION = 1
RESULT_SCHEMA_VERSION = 1
IMAGE_SIZE = 384
CANDIDATE_SCORE_FLOOR = 0.15
MAX_CANDIDATE_TAGS = 128
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


MODEL_PROFILE = {
    "analysisKind": "general_dense_tagger",
    "modelId": MODEL_ID,
    "modelRepositoryRevision": MODEL_REPO_REVISION,
    "modelCodeRevision": MODEL_CODE_REVISION,
    "checkpointSha256": CHECKPOINT_SHA256,
    "tokenizerId": TOKENIZER_ID,
    "tokenizerRevision": TOKENIZER_REVISION,
    "preprocessingVersion": PREPROCESSING_VERSION,
    "resultSchemaVersion": RESULT_SCHEMA_VERSION,
    "imageSize": IMAGE_SIZE,
    "thresholdMode": "official-per-class",
    "candidateScoreFloor": CANDIDATE_SCORE_FLOOR,
    "maximumCandidateTags": MAX_CANDIDATE_TAGS,
    "deterministicAlgorithms": True,
    "cublasWorkspaceConfig": ":4096:8",
}
MODEL_PROFILE_DIGEST = hashlib.sha256(canonical_json(MODEL_PROFILE).encode("utf-8")).hexdigest()
MODEL_REVISION = f"{MODEL_REPO_REVISION}:profile-{MODEL_PROFILE_DIGEST[:16]}"
MODEL_PROFILE_KEY = f"general_dense_tagger:{MODEL_ID}@{MODEL_REVISION}"

SUMMARY_MODEL_ID = "image-library/important-tag-summary"
SUMMARY_PROFILE = {
    "analysisKind": "important_tag_summary",
    "modelId": SUMMARY_MODEL_ID,
    "policyVersion": POLICY_VERSION,
    "policyFingerprint": policy_fingerprint(),
    "sourceProfileKey": MODEL_PROFILE_KEY,
    "resultSchemaVersion": 1,
}
SUMMARY_PROFILE_DIGEST = hashlib.sha256(canonical_json(SUMMARY_PROFILE).encode("utf-8")).hexdigest()
SUMMARY_MODEL_REVISION = f"{POLICY_VERSION}:profile-{SUMMARY_PROFILE_DIGEST[:16]}"
SUMMARY_PROFILE_KEY = f"important_tag_summary:{SUMMARY_MODEL_ID}@{SUMMARY_MODEL_REVISION}"


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def normalize_album(value: str) -> str:
    normalized = str(value or "").replace("\\", "/").strip("/")
    if normalized and any(part in {"", ".", ".."} for part in normalized.split("/")):
        raise ValueError("album path is unsafe")
    return normalized


def normalize_extensions(value: str) -> list[str]:
    values = [item.strip().lower().lstrip(".") for item in str(value or "").split(",") if item.strip()]
    if any(not re.fullmatch(r"[a-z0-9]{2,8}", item) for item in values):
        raise ValueError("extension filter is unsafe")
    return [f".{item}" for item in values]


class RamPlusTagger:
    def __init__(self, model_dir: Path) -> None:
        self.model_dir = model_dir.expanduser().resolve(strict=True)
        self.checkpoint = self.model_dir / CHECKPOINT_FILE
        if not self.checkpoint.is_file():
            raise FileNotFoundError(f"RAM++ checkpoint is missing: {self.checkpoint}")
        actual_checkpoint_sha = file_sha256(self.checkpoint)
        if actual_checkpoint_sha != CHECKPOINT_SHA256:
            raise RuntimeError("RAM++ checkpoint SHA-256 does not match the pinned artifact")
        tokenizer_path = (
            Path.home() / ".cache/huggingface/hub/models--bert-base-uncased/snapshots"
            / TOKENIZER_REVISION
        )
        if not (tokenizer_path / "vocab.txt").is_file():
            raise FileNotFoundError(f"pinned BERT tokenizer is missing: {tokenizer_path}")

        os.environ.setdefault("HF_HUB_OFFLINE", "1")
        os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
        os.environ.setdefault("CUBLAS_WORKSPACE_CONFIG", ":4096:8")
        import torch
        import torch.nn.functional as functional
        from transformers.utils import logging as transformers_logging
        warnings.filterwarnings("ignore", category=FutureWarning, module=r"timm\..*")
        transformers_logging.set_verbosity_error()
        from ram import get_transform
        from ram.models import ram_plus

        if not torch.cuda.is_available():
            raise RuntimeError("RAM++ requires the local CUDA runtime; CPU fallback is disabled")
        random.seed(0)
        np.random.seed(0)
        torch.manual_seed(0)
        torch.cuda.manual_seed_all(0)
        torch.backends.cudnn.benchmark = False
        torch.backends.cudnn.deterministic = True
        torch.use_deterministic_algorithms(True)
        self.torch = torch
        self.functional = functional
        self.device = torch.device("cuda:0")
        self.transform = get_transform(image_size=IMAGE_SIZE)
        self.model = ram_plus(
            pretrained=str(self.checkpoint), image_size=IMAGE_SIZE, vit="swin_l",
            text_encoder_type=str(tokenizer_path),
        ).eval().to(self.device)
        self.provider = f"PyTorch/{torch.__version__}/CUDA"
        self.labels = [str(value) for value in self.model.tag_list.tolist()]
        self.labels_zh = [str(value) for value in self.model.tag_list_chinese.tolist()]
        self.label_data_sha256 = hashlib.sha256(
            canonical_json({"en": self.labels, "zh": self.labels_zh}).encode("utf-8")
        ).hexdigest()

    @staticmethod
    def _open_image(path: Path) -> Image.Image:
        try:
            with Image.open(path) as source:
                source.load()
                return ImageOps.exif_transpose(source).convert("RGB")
        except Exception as pillow_error:
            if path.suffix.casefold() in {".heic", ".heif"}:
                ram_root = Path("/dev/shm")
                try:
                    with tempfile.TemporaryDirectory(
                        prefix="image-library-heif-",
                        dir=ram_root if ram_root.is_dir() else None,
                    ) as directory:
                        decoded_path = Path(directory) / "frame.png"
                        if heif_decode.decode_heif(path, decoded_path):
                            with Image.open(decoded_path) as source:
                                source.load()
                                return source.convert("RGB")
                except (FileNotFoundError, OSError, subprocess.SubprocessError):
                    pass
            result = subprocess.run(
                [
                    "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error",
                    "-i", str(path), "-frames:v", "1", "-map_metadata", "-1",
                    "-f", "image2pipe", "-vcodec", "png", "-",
                ],
                capture_output=True, check=False, timeout=120,
            )
            if result.returncode != 0 or not result.stdout:
                detail = result.stderr.decode("utf-8", errors="replace").strip()
                raise RuntimeError(f"image decode failed: {detail or pillow_error}") from pillow_error
            with Image.open(io.BytesIO(result.stdout)) as source:
                source.load()
                return source.convert("RGB")

    def _scores(self, image_tensor: Any) -> np.ndarray:
        torch = self.torch
        model = self.model
        with torch.inference_mode():
            image_embeds = model.image_proj(model.visual_encoder(image_tensor))
            image_atts = torch.ones(image_embeds.size()[:-1], dtype=torch.long, device=self.device)
            image_cls_embeds = image_embeds[:, 0, :]
            image_cls_embeds = image_cls_embeds / image_cls_embeds.norm(dim=-1, keepdim=True)
            descriptions_per_class = int(model.label_embed.shape[0] / model.num_class)
            logits_per_image = model.reweight_scale.exp() * image_cls_embeds @ model.label_embed.t()
            logits_per_image = logits_per_image.view(image_embeds.shape[0], -1, descriptions_per_class)
            weights = self.functional.softmax(logits_per_image, dim=2)
            reshaped = model.label_embed.view(-1, descriptions_per_class, 512)
            reweighted = torch.empty(
                image_embeds.shape[0], model.num_class, 512,
                device=self.device, dtype=image_embeds.dtype,
            )
            for index in range(image_embeds.shape[0]):
                reweighted[index] = (weights[index].unsqueeze(-1) * reshaped).sum(dim=1)
            label_embed = self.functional.relu(model.wordvec_proj(reweighted))
            tagging_embed = model.tagging_head(
                encoder_embeds=label_embed,
                encoder_hidden_states=image_embeds,
                encoder_attention_mask=image_atts,
                return_dict=False,
                mode="tagging",
            )
            logits = model.fc(tagging_embed[0]).squeeze(-1)
            return torch.sigmoid(logits)[0].float().cpu().numpy()

    def analyze(self, path: Path) -> dict[str, Any]:
        image = self._open_image(path)
        tensor = self.transform(image).unsqueeze(0).to(self.device)
        scores = self._scores(tensor)
        thresholds = self.model.class_threshold.float().cpu().numpy()
        if len(scores) != len(self.labels) or len(thresholds) != len(self.labels):
            raise RuntimeError("RAM++ label, threshold, and output sizes disagree")
        deleted = {int(value) for value in self.model.delete_tag_index}
        ranked = sorted(range(len(scores)), key=lambda index: (-float(scores[index]), self.labels[index]))
        selected: list[dict[str, Any]] = []
        candidates: list[dict[str, Any]] = []
        for index in ranked:
            if index in deleted:
                continue
            value = {
                "name": self.labels[index],
                "nameZh": self.labels_zh[index],
                "score": round(float(scores[index]), 7),
                "threshold": round(float(thresholds[index]), 7),
            }
            if scores[index] > thresholds[index]:
                selected.append(value)
            elif scores[index] >= CANDIDATE_SCORE_FLOOR and len(candidates) < MAX_CANDIDATE_TAGS:
                candidates.append(value)
        summary_input = [*selected, *candidates[: max(0, 24 - len(selected))]]
        important = summarize_tag_scores(summary_input)
        return {
            "selectedTags": selected,
            "candidateTags": candidates,
            "importantTags": important,
            "tagStats": {
                "labelCount": len(self.labels),
                "selectedCount": len(selected),
                "candidateCount": len(candidates),
            },
            "thresholds": {
                "mode": "official-per-class",
                "candidateScoreFloor": CANDIDATE_SCORE_FLOOR,
                "maximumCandidateTags": MAX_CANDIDATE_TAGS,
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
    """Read a server-generated list of current failure SHAs to re-run exactly."""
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
            conditions.append(f"a.sha256 IN ({','.join('?' for _ in retry_shas)})")
            parameters.extend(retry_shas)
        else:
            conditions.append("0 = 1")
    album = normalize_album(arguments.album)
    if album:
        escaped = album.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        conditions.append("(a.relative_path = ? OR a.relative_path LIKE ? ESCAPE '\\')")
        parameters.extend([album, escaped + "/%"])
    extensions = normalize_extensions(arguments.extension)
    if extensions:
        conditions.append(f"a.extension IN ({','.join('?' for _ in extensions)})")
        parameters.extend(extensions)
    if not arguments.force:
        conditions.append(
            "NOT EXISTS (SELECT 1 FROM specialized_analysis sa WHERE sa.source_id = a.source_id "
            "AND sa.sha256 = a.sha256 AND sa.model_id = ? AND sa.model_revision = ? "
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
    if file_sha256(path) != expected_sha256:
        raise ValueError("source bytes changed after the last catalog scan")
    return path


def register_profiles(connection: sqlite3.Connection) -> None:
    catalog.register_model_profile(
        connection, MODEL_PROFILE_KEY, "general_dense_tagger", MODEL_ID, MODEL_REVISION,
        PREPROCESSING_VERSION, RESULT_SCHEMA_VERSION, MODEL_PROFILE,
    )
    catalog.register_model_profile(
        connection, SUMMARY_PROFILE_KEY, "important_tag_summary", SUMMARY_MODEL_ID,
        SUMMARY_MODEL_REVISION, PREPROCESSING_VERSION, 1, SUMMARY_PROFILE,
    )


def upsert_analysis(
    connection: sqlite3.Connection, source_id: int, sha256: str,
    analysis_kind: str, model_id: str, model_revision: str, profile_key: str,
    provider: str, result: dict[str, Any] | None, error: str | None,
    label_data_sha256: str = "", result_schema_version: int = 1,
) -> None:
    now = utc_now()
    status = "error" if error else "succeeded"
    general_tags = None
    thresholds = None
    if result and analysis_kind == "general_dense_tagger":
        general_tags = canonical_json(result.get("selectedTags", []))
        thresholds = canonical_json(result.get("thresholds", {}))
    connection.execute(
        """
        INSERT INTO specialized_analysis(
          source_id, sha256, model_id, model_revision, preprocessing_version, provider,
          status, general_tags_json, thresholds_json, label_data_sha256, analyzed_at,
          error, analysis_kind, result_schema_version, result_json, artifact_versions_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(source_id, sha256, model_id, model_revision, preprocessing_version)
        DO UPDATE SET provider = excluded.provider, status = excluded.status,
          general_tags_json = excluded.general_tags_json,
          thresholds_json = excluded.thresholds_json,
          label_data_sha256 = excluded.label_data_sha256,
          analyzed_at = excluded.analyzed_at, error = excluded.error,
          analysis_kind = excluded.analysis_kind,
          result_schema_version = excluded.result_schema_version,
          result_json = excluded.result_json,
          artifact_versions_json = excluded.artifact_versions_json
        """,
        (
            source_id, sha256, model_id, model_revision, PREPROCESSING_VERSION,
            provider, status, general_tags, thresholds, label_data_sha256, now, error,
            analysis_kind, result_schema_version,
            None if result is None else canonical_json(result),
            canonical_json({
                "profileKey": profile_key,
                "modelProfileDigest": MODEL_PROFILE_DIGEST if analysis_kind == "general_dense_tagger" else SUMMARY_PROFILE_DIGEST,
                "checkpointSha256": CHECKPOINT_SHA256 if analysis_kind == "general_dense_tagger" else "",
                "sourceProfileKey": MODEL_PROFILE_KEY if analysis_kind == "important_tag_summary" else "",
            }),
        ),
    )
    catalog.append_analysis_run(
        connection, source_id, sha256, profile_key, status, provider,
        None if result is None else result, error, now,
    )
    connection.commit()


def save_success(
    connection: sqlite3.Connection, source_id: int, sha256: str,
    tagger: RamPlusTagger, result: dict[str, Any],
) -> None:
    upsert_analysis(
        connection, source_id, sha256, "general_dense_tagger", MODEL_ID,
        MODEL_REVISION, MODEL_PROFILE_KEY, tagger.provider, result, None,
        tagger.label_data_sha256, RESULT_SCHEMA_VERSION,
    )
    summary_result = {
        "summaryTags": result["importantTags"],
        "policyVersion": POLICY_VERSION,
        "policyFingerprint": policy_fingerprint(),
        "sourceProfileKey": MODEL_PROFILE_KEY,
        "sourceModelId": MODEL_ID,
        "sourceModelRevision": MODEL_REVISION,
    }
    upsert_analysis(
        connection, source_id, sha256, "important_tag_summary", SUMMARY_MODEL_ID,
        SUMMARY_MODEL_REVISION, SUMMARY_PROFILE_KEY, "deterministic-rules",
        summary_result, None, result_schema_version=1,
    )


def command_doctor(arguments: argparse.Namespace) -> int:
    tagger = RamPlusTagger(Path(arguments.model_dir))
    register_profiles(arguments.connection)
    print(canonical_json({
        "modelId": MODEL_ID,
        "modelRevision": MODEL_REVISION,
        "profileKey": MODEL_PROFILE_KEY,
        "provider": tagger.provider,
        "imageSize": IMAGE_SIZE,
        "labelCount": len(tagger.labels),
        "labelDataSha256": tagger.label_data_sha256,
        "summaryPolicy": POLICY_VERSION,
    }))
    return 0


def command_analyze(arguments: argparse.Namespace) -> int:
    connection, _ = catalog.connect_database(arguments.database)
    arguments.connection = connection
    try:
        register_profiles(connection)
        source = source_record(connection, arguments.source_identity)
        source_id = int(source["id"])
        root = Path(source["linux_root"]).resolve(strict=True)
        candidates = select_candidates(connection, source_id, arguments)
        only_failed_file = str(getattr(arguments, "only_failed_file", "") or "")
        if only_failed_file and not arguments.force:
            failed_rows = connection.execute(
                "SELECT DISTINCT sa.sha256 AS sha256 FROM specialized_analysis sa "
                "WHERE sa.source_id = ? AND sa.status = 'error' AND ("
                "  (sa.analysis_kind = 'general_dense_tagger' AND sa.model_id = ? "
                "     AND sa.model_revision = ? AND sa.preprocessing_version = ?) "
                "  OR (sa.analysis_kind = 'important_tag_summary' AND sa.model_id = ? "
                "     AND sa.model_revision = ?))",
                (
                    source_id, MODEL_ID, MODEL_REVISION, PREPROCESSING_VERSION,
                    SUMMARY_MODEL_ID, SUMMARY_MODEL_REVISION,
                ),
            ).fetchall()
            retry_set = {str(row["sha256"]) for row in failed_rows}
            candidates = [row for row in candidates if str(row["sha256"]) in retry_set]
        if arguments.sha256 and not candidates and not arguments.force:
            print("RAM++: current exact model profile already has a result for this SHA-256")
            return 0
        if arguments.sha256 and not candidates:
            raise ValueError("SHA-256 is not active in this catalog")
        timing_events.stage(
            analysis_kind="general_dense_tagger", stage="load", state="start",
            task="ram-tagger", model_id=MODEL_ID, model_revision=MODEL_REVISION,
            profile_key=MODEL_PROFILE_KEY,
        )
        load_started = time.monotonic()
        tagger = RamPlusTagger(Path(arguments.model_dir))
        timing_events.stage(
            analysis_kind="general_dense_tagger", stage="load", state="end",
            seconds=time.monotonic() - load_started, task="ram-tagger",
            model_id=MODEL_ID, model_revision=MODEL_REVISION,
            profile_key=MODEL_PROFILE_KEY, provider=getattr(tagger, "provider", ""),
        )
        print(
            f"RAM++ dense tagger: {len(candidates)} item(s); profile={MODEL_PROFILE_DIGEST[:12]}; "
            f"provider={tagger.provider}; source is read-only"
        )
        succeeded = 0
        failed = 0
        for index, row in enumerate(candidates, start=1):
            sha256 = str(row["sha256"])
            with timing_events.ItemTimer(
                analysis_kind="general_dense_tagger", task="ram-tagger",
                model_id=MODEL_ID, model_revision=MODEL_REVISION,
                profile_key=MODEL_PROFILE_KEY, provider=getattr(tagger, "provider", ""),
                index=index, total=len(candidates),
            ) as timer:
                try:
                    path = catalog.resolve_content_file(root, str(row["relative_path"]), sha256, connection, source_id)
                    result = tagger.analyze(path)
                    save_success(connection, source_id, sha256, tagger, result)
                    succeeded += 1
                    timer.succeed()
                    print(
                        f"[{index}/{len(candidates)}] {sha256[:12]} "
                        f"selected={len(result['selectedTags'])} candidates={len(result['candidateTags'])} "
                        f"important={len(result['importantTags'])}"
                    )
                except Exception as error:
                    failed += 1
                    message = f"{type(error).__name__}: {error}"[:1000]
                    timer.fail(type(error).__name__)
                    upsert_analysis(
                        connection, source_id, sha256, "general_dense_tagger", MODEL_ID,
                        MODEL_REVISION, MODEL_PROFILE_KEY,
                        getattr(tagger, "provider", "PyTorch/CUDA"), None, message,
                        getattr(tagger, "label_data_sha256", ""), RESULT_SCHEMA_VERSION,
                    )
                    print(f"[{index}/{len(candidates)}] {sha256[:12]} ERROR {message}", file=sys.stderr)
        print(f"RAM++ complete: succeeded={succeeded}; failed={failed}")
        return 1 if failed else 0
    except KeyboardInterrupt:
        print("RAM++ stopped safely; completed SHA results were committed", file=sys.stderr)
        return 130
    finally:
        connection.close()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Local deterministic RAM++ dense tagger")
    parser.add_argument("--database", default="~/.local/share/image-library/catalog.sqlite3")
    parser.add_argument("--model-dir", required=True)
    subparsers = parser.add_subparsers(dest="command", required=True)
    doctor = subparsers.add_parser("doctor")
    doctor.set_defaults(handler=command_doctor)
    analyze = subparsers.add_parser("analyze")
    analyze.add_argument("--source-identity", required=True)
    analyze.add_argument("--sha256")
    analyze.add_argument("--album", default="")
    analyze.add_argument("--extension", default="")
    analyze.add_argument("--limit", type=int, default=20)
    analyze.add_argument("--random", action="store_true")
    analyze.add_argument("--force", action="store_true")
    analyze.add_argument("--scope", choices=("active", "archived", "all"), default="active")
    analyze.add_argument("--classification", choices=catalog.CLASSIFICATION_SCOPES, default="uncategorized")
    analyze.add_argument(
        "--all-content", action="store_true",
        help="RAM++ already scans every decodable image; accepted for interface parity with WD and photo safety.",
    )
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
    arguments.database = str(Path(arguments.database).expanduser())
    if getattr(arguments, "limit", 0) < 0:
        parser.error("--limit must be nonnegative")
    try:
        if arguments.command == "doctor":
            connection, _ = catalog.connect_database(arguments.database)
            arguments.connection = connection
            try:
                return int(arguments.handler(arguments))
            finally:
                connection.close()
        return int(arguments.handler(arguments))
    except Exception as error:
        print(f"RAM++ error: {type(error).__name__}: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
