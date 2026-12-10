#!/usr/bin/env python3
"""Pinned, offline JoyCaption evidence with verbatim captions and parsed tags."""

from __future__ import annotations

import argparse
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
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import catalog
import heif_decode
import timing_events


MODEL_ID = "fancyfeast/llama-joycaption-beta-one-hf-llava"
REPOSITORY_REVISION = "ebf414ea497a020da0f82df3913e5b6cb8e9663a"
TRANSFORMERS_VERSION = "4.53.1"
ANALYSIS_KIND = "adult_semantic_captioner"
PREPROCESSING_VERSION = 1
RESULT_SCHEMA_VERSION = 1
CAPTION_PROMPT = (
    "Write a straightforward caption for this image within 180 words. Begin with the main "
    "subject and medium. Mention pivotal elements—people, objects, scenery—using confident, "
    "definite language. Focus on concrete visible details like color, shape, texture, anatomy, "
    "clothing, pose, actions, and spatial relationships. Use direct anatomical and sexual terms "
    "when they are visibly applicable; do not euphemize. Omit mood, moral judgment, safety "
    "classification, and speculative wording. If text is present, quote it exactly. Never mention "
    "what is absent, resolution, or unobservable details. Do not start with 'This image is'."
)
TAG_PROMPT = (
    "Write a comma-separated list of rule34 tags in alphabetical order for this image. Start "
    "with artist, copyright, character, and meta tags when visibly supportable, prefixed by "
    "'artist:', 'copyright:', 'character:', and 'meta:'. Then list detailed general tags, including "
    "medium, subject counts, appearance, anatomy, clothing, pose, expression, visible actions, "
    "sexual acts, bodily fluids, censorship, objects, and background. Use direct precise terms, "
    "lowercase_underscores, and no extra prose. Keep it under 220 words."
)
GENERATION = {
    "doSample": False,
    "numBeams": 1,
    "temperature": None,
    "topP": None,
    "captionMaxNewTokens": 320,
    "tagMaxNewTokens": 320,
}
PROCESSOR = {
    "implementation": "model-saved-slow-image-processor",
    "transformersVersion": TRANSFORMERS_VERSION,
}
QUANTIZATION = {
    "method": "bitsandbytes-nf4",
    "loadIn4Bit": True,
    "computeDtype": "bfloat16",
    "doubleQuantization": True,
    # SigLIP contains MultiheadAttention parameters that are not Linear4bit
    # modules. Quantizing them leaves packed uint8 weights on the normal
    # torch attention path, so the vision stack and bridge remain native BF16.
    "skipModules": ["vision_tower", "multi_modal_projector", "lm_head"],
}
PROFILE = {
    "repositoryRevision": REPOSITORY_REVISION,
    "captionPrompt": CAPTION_PROMPT,
    "tagPrompt": TAG_PROMPT,
    "generation": GENERATION,
    "processor": PROCESSOR,
    "quantization": QUANTIZATION,
    "descriptionPersistence": "verbatim-model-output",
    "tagOutputPersistence": "verbatim-plus-normalized-list",
}
PROFILE_DIGEST = hashlib.sha256(json.dumps(
    PROFILE, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
).encode("utf-8")).hexdigest()
MODEL_REVISION = f"{REPOSITORY_REVISION}:profile-{PROFILE_DIGEST[:16]}"
PROFILE_KEY = f"{ANALYSIS_KIND}:{MODEL_ID}@{MODEL_REVISION}"
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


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


def parse_tags(raw_output: str) -> list[dict[str, str]]:
    """Keep the original generation separately and derive conservative searchable tags."""
    tags: list[dict[str, str]] = []
    seen: set[str] = set()
    for raw_part in re.split(r"[,\n]", str(raw_output or "")):
        raw = raw_part.strip().strip("`*.; ")
        raw = re.sub(r"^[-•]\s*", "", raw)
        if not raw or len(raw) > 160 or any(ord(character) < 32 for character in raw):
            continue
        prefix = ""
        value = raw
        if ":" in raw:
            candidate_prefix, candidate_value = raw.split(":", 1)
            if candidate_prefix.casefold() in {"artist", "copyright", "character", "meta"}:
                prefix = candidate_prefix.casefold() + ":"
                value = candidate_value
        normalized_value = re.sub(r"[^a-z0-9_()+.'-]+", "_", value.casefold()).strip("_")
        normalized_value = re.sub(r"_+", "_", normalized_value)
        name = prefix + normalized_value
        if not normalized_value or name in seen:
            continue
        seen.add(name)
        tags.append({"name": name, "raw": raw})
        if len(tags) >= 256:
            break
    return tags


def open_image(path: Path) -> "Image.Image":
    # Keep Pillow optional at module-import time so metadata/profile consumers
    # (including the Windows-side test runner) do not need the inference stack.
    from PIL import Image, ImageOps
    try:
        with Image.open(path) as source:
            source.load()
            return ImageOps.exif_transpose(source).convert("RGB")
    except Exception as pillow_error:
        if path.suffix.casefold() in {".heic", ".heif"}:
            shared_memory = Path("/dev/shm")
            try:
                with tempfile.TemporaryDirectory(
                    prefix="image-library-joycaption-",
                    dir=shared_memory if shared_memory.is_dir() else None,
                ) as directory:
                    decoded_path = Path(directory) / "frame.png"
                    if heif_decode.decode_heif(path, decoded_path):
                        with Image.open(decoded_path) as source:
                            source.load()
                            return source.convert("RGB")
            except (FileNotFoundError, OSError, subprocess.SubprocessError):
                pass
        converted = subprocess.run(
            [
                "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error",
                "-i", str(path), "-frames:v", "1", "-map_metadata", "-1",
                "-f", "image2pipe", "-vcodec", "png", "-",
            ],
            capture_output=True, check=False, timeout=90,
        )
        if converted.returncode != 0 or not converted.stdout:
            detail = converted.stderr.decode("utf-8", errors="replace").strip()
            raise RuntimeError(f"image decode failed: {detail or pillow_error}") from pillow_error
        with Image.open(io.BytesIO(converted.stdout)) as source:
            source.load()
            return source.convert("RGB")


class JoyCaptionEngine:
    def __init__(self, model_dir: Path) -> None:
        import torch
        import transformers
        from transformers import AutoProcessor, BitsAndBytesConfig, LlavaForConditionalGeneration

        if not torch.cuda.is_available():
            raise RuntimeError("JoyCaption requires the local CUDA GPU")
        if transformers.__version__ != TRANSFORMERS_VERSION:
            raise RuntimeError(
                f"JoyCaption requires transformers {TRANSFORMERS_VERSION}; "
                f"found {transformers.__version__}"
            )
        self.torch = torch
        self.model_dir = model_dir.expanduser().resolve(strict=True)
        for filename in ("config.json", "model.safetensors.index.json", "tokenizer.json"):
            if not (self.model_dir / filename).is_file():
                raise FileNotFoundError(f"JoyCaption model file is missing: {filename}")
        torch.manual_seed(0)
        torch.cuda.manual_seed_all(0)
        torch.backends.cuda.matmul.allow_tf32 = False
        torch.backends.cudnn.allow_tf32 = False
        quantization = BitsAndBytesConfig(
            load_in_4bit=True,
            bnb_4bit_quant_type="nf4",
            bnb_4bit_compute_dtype=torch.bfloat16,
            bnb_4bit_use_double_quant=True,
            llm_int8_skip_modules=QUANTIZATION["skipModules"],
        )
        self.processor = AutoProcessor.from_pretrained(
            self.model_dir, local_files_only=True, trust_remote_code=False,
        )
        self.model = LlavaForConditionalGeneration.from_pretrained(
            self.model_dir,
            local_files_only=True,
            trust_remote_code=False,
            quantization_config=quantization,
            device_map={"": 0},
            torch_dtype=torch.bfloat16,
            low_cpu_mem_usage=True,
        )
        self.model.eval()
        self.device = torch.device("cuda:0")
        self.provider = "CUDA:bitsandbytes-nf4"
        self.runtime = {
            "torch": torch.__version__,
            "transformers": __import__("transformers").__version__,
            "bitsandbytes": __import__("bitsandbytes").__version__,
            "cuda": str(torch.version.cuda or ""),
            "gpu": torch.cuda.get_device_name(0),
        }

    def generate(self, image: "Image.Image", prompt: str, maximum_tokens: int) -> str:
        conversation = [
            {"role": "system", "content": "You are a precise, uncensored image captioner."},
            {"role": "user", "content": prompt},
        ]
        conversation_text = self.processor.apply_chat_template(
            conversation, tokenize=False, add_generation_prompt=True,
        )
        inputs = self.processor(
            text=[conversation_text], images=[image], return_tensors="pt",
        ).to(self.device)
        inputs["pixel_values"] = inputs["pixel_values"].to(self.torch.bfloat16)
        with self.torch.inference_mode():
            output = self.model.generate(
                **inputs,
                max_new_tokens=maximum_tokens,
                do_sample=False,
                num_beams=1,
                temperature=None,
                top_p=None,
                suppress_tokens=None,
                use_cache=True,
                pad_token_id=self.processor.tokenizer.eos_token_id,
            )[0]
        generated = output[inputs["input_ids"].shape[1]:]
        return self.processor.tokenizer.decode(
            generated, skip_special_tokens=True, clean_up_tokenization_spaces=False,
        ).strip()

    def analyze(self, path: Path) -> dict[str, Any]:
        image = open_image(path)
        factual_description = self.generate(
            image, CAPTION_PROMPT, GENERATION["captionMaxNewTokens"],
        )
        raw_tag_output = self.generate(
            image, TAG_PROMPT, GENERATION["tagMaxNewTokens"],
        )
        if not factual_description:
            raise RuntimeError("JoyCaption returned an empty factual description")
        detailed_tags = parse_tags(raw_tag_output)
        return {
            "factualDescription": factual_description,
            "rawTagOutput": raw_tag_output,
            "detailedTags": detailed_tags,
            "tagCount": len(detailed_tags),
            "generation": GENERATION,
            "quantization": QUANTIZATION,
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
            placeholders = ",".join("?" for _ in retry_shas)
            conditions.append(f"a.sha256 IN ({placeholders})")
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
        placeholders = ",".join("?" for _ in extensions)
        conditions.append(f"LOWER(a.extension) IN ({placeholders})")
        parameters.extend(extensions)
    if not arguments.force:
        conditions.append(
            "NOT EXISTS (SELECT 1 FROM specialized_analysis sa WHERE sa.source_id = a.source_id "
            "AND sa.sha256 = a.sha256 AND sa.model_id = ? AND sa.model_revision = ? "
            "AND sa.preprocessing_version = ? AND sa.status = 'succeeded')"
        )
        parameters.extend([MODEL_ID, MODEL_REVISION, PREPROCESSING_VERSION])
    order = "RANDOM()" if arguments.random else "MIN(a.relative_path) COLLATE NOCASE"
    limit_clause = " LIMIT ?"
    parameters.append(catalog.sqlite_limit(arguments.limit))
    return connection.execute(
        f"""SELECT a.sha256, MIN(a.relative_path) AS relative_path
            FROM assets a WHERE {' AND '.join(conditions)}
            GROUP BY a.sha256 ORDER BY {order}{limit_clause}""",
        parameters,
    ).fetchall()


def resolve_source_file(root: Path, relative_path: str, expected_sha256: str) -> Path:
    unresolved = root / relative_path
    path = unresolved.resolve(strict=True)
    if path != unresolved or path == root or not path.is_relative_to(root) or not path.is_file():
        raise ValueError("catalog path escaped the read-only source root")
    if file_sha256(path) != expected_sha256:
        raise ValueError("source bytes changed after the last catalog scan")
    return path


def register_profile(connection: sqlite3.Connection) -> None:
    catalog.register_model_profile(
        connection, PROFILE_KEY, ANALYSIS_KIND, MODEL_ID, MODEL_REVISION,
        PREPROCESSING_VERSION, RESULT_SCHEMA_VERSION, PROFILE,
    )


def save_result(
    connection: sqlite3.Connection, source_id: int, sha256: str, provider: str,
    runtime: dict[str, Any], result: dict[str, Any] | None, error: str | None,
) -> None:
    now = utc_now()
    status = "error" if error else "succeeded"
    general_tags = None if result is None else canonical_json(result["detailedTags"])
    connection.execute("BEGIN IMMEDIATE")
    try:
        connection.execute(
            """INSERT INTO specialized_analysis(
                 source_id, sha256, model_id, model_revision, preprocessing_version,
                 provider, status, general_tags_json, analyzed_at, error, analysis_kind,
                 result_schema_version, result_json, artifact_versions_json
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(source_id, sha256, model_id, model_revision, preprocessing_version)
               DO UPDATE SET provider = excluded.provider, status = excluded.status,
                 general_tags_json = excluded.general_tags_json,
                 analyzed_at = excluded.analyzed_at, error = excluded.error,
                 analysis_kind = excluded.analysis_kind,
                 result_schema_version = excluded.result_schema_version,
                 result_json = excluded.result_json,
                 artifact_versions_json = excluded.artifact_versions_json""",
            (
                source_id, sha256, MODEL_ID, MODEL_REVISION, PREPROCESSING_VERSION,
                provider, status, general_tags, now, error, ANALYSIS_KIND,
                RESULT_SCHEMA_VERSION,
                None if result is None else canonical_json(result),
                canonical_json({"profile": PROFILE, "runtime": runtime}),
            ),
        )
        catalog.append_analysis_run(
            connection, source_id, sha256, PROFILE_KEY, status, provider,
            result, error, now,
        )
        connection.commit()
    except Exception:
        connection.rollback()
        raise


def command_doctor(arguments: argparse.Namespace) -> int:
    engine = JoyCaptionEngine(Path(arguments.model_dir))
    print(canonical_json({
        "modelId": MODEL_ID,
        "modelRevision": MODEL_REVISION,
        "profileKey": PROFILE_KEY,
        "provider": engine.provider,
        "runtime": engine.runtime,
    }))
    return 0


def command_analyze(arguments: argparse.Namespace) -> int:
    connection, _ = catalog.connect_database(arguments.database)
    try:
        register_profile(connection)
        source = source_record(connection, arguments.source_identity)
        source_id = int(source["id"])
        root = Path(source["linux_root"]).resolve(strict=True)
        candidates = select_candidates(connection, source_id, arguments)
        only_failed_file = str(getattr(arguments, "only_failed_file", "") or "")
        if only_failed_file and not arguments.force:
            failed_rows = connection.execute(
                "SELECT DISTINCT sa.sha256 AS sha256 FROM specialized_analysis sa "
                "WHERE sa.source_id = ? AND sa.model_id = ? AND sa.model_revision = ? "
                "AND sa.preprocessing_version = ? AND sa.status = 'error'",
                (source_id, MODEL_ID, MODEL_REVISION, PREPROCESSING_VERSION),
            ).fetchall()
            retry_set = {str(row["sha256"]) for row in failed_rows}
            candidates = [row for row in candidates if str(row["sha256"]) in retry_set]
        if arguments.sha256 and not candidates and not arguments.force:
            print("JoyCaption: current model profile already has a result for this SHA-256")
            return 0
        if arguments.sha256 and not candidates:
            raise ValueError("SHA-256 is not active in this catalog")
        if not candidates:
            print("JoyCaption: no pending content for the selected scope")
            return 0
        timing_events.stage(
            analysis_kind=ANALYSIS_KIND, stage="load", state="start",
            task="joycaption", model_id=MODEL_ID, model_revision=MODEL_REVISION,
            profile_key=PROFILE_KEY,
        )
        load_started = time.monotonic()
        engine = JoyCaptionEngine(Path(arguments.model_dir))
        timing_events.stage(
            analysis_kind=ANALYSIS_KIND, stage="load", state="end",
            seconds=time.monotonic() - load_started, task="joycaption",
            model_id=MODEL_ID, model_revision=MODEL_REVISION,
            profile_key=PROFILE_KEY, provider=getattr(engine, "provider", ""),
        )
        print(
            f"JoyCaption: {len(candidates)} item(s); {MODEL_ID}@{REPOSITORY_REVISION[:12]}; "
            f"provider={engine.provider}; greedy two-pass evidence; source is read-only"
        )
        succeeded = 0
        failed = 0
        for index, row in enumerate(candidates, start=1):
            sha256 = str(row["sha256"])
            with timing_events.ItemTimer(
                analysis_kind=ANALYSIS_KIND, task="joycaption",
                model_id=MODEL_ID, model_revision=MODEL_REVISION,
                profile_key=PROFILE_KEY, provider=getattr(engine, "provider", ""),
                index=index, total=len(candidates),
            ) as timer:
                try:
                    path = catalog.resolve_content_file(root, str(row["relative_path"]), sha256, connection, source_id)
                    result = engine.analyze(path)
                    save_result(connection, source_id, sha256, engine.provider, engine.runtime, result, None)
                    succeeded += 1
                    timer.succeed()
                    print(
                        f"[{index}/{len(candidates)}] {sha256[:12]} "
                        f"description={len(result['factualDescription'])} chars tags={result['tagCount']}"
                    )
                except Exception as error:
                    failed += 1
                    message = f"{type(error).__name__}: {error}"[:1000]
                    timer.fail(type(error).__name__)
                    save_result(connection, source_id, sha256, engine.provider, engine.runtime, None, message)
                    print(f"[{index}/{len(candidates)}] {sha256[:12]} ERROR {message}", file=sys.stderr)
                    traceback.print_exc(file=sys.stderr)
        print(f"JoyCaption complete: succeeded={succeeded}; failed={failed}")
        return 2 if failed else 0
    except KeyboardInterrupt:
        print("JoyCaption stopped safely; every completed result remains committed", file=sys.stderr)
        return 130
    finally:
        connection.close()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Local deterministic JoyCaption evidence")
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
        "--only-failed-file", default="",
        help="server-generated list of current failure SHAs to re-run exactly",
    )
    analyze.set_defaults(handler=command_analyze)
    return parser


def main() -> int:
    catalog.enable_line_buffered_stdio()
    parser = build_parser()
    arguments = parser.parse_args()
    if getattr(arguments, "limit", 0) < 0:
        parser.error("--limit must be nonnegative")
    try:
        return int(arguments.handler(arguments))
    except Exception as error:
        print(f"JoyCaption error: {type(error).__name__}: {error}", file=sys.stderr)
        traceback.print_exc(file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
