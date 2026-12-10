#!/usr/bin/env python3
"""Deterministic, sidecar-only text safety and privacy semantic analysis."""

from __future__ import annotations

import argparse
import contextlib
import gc
import json
import os
import random
import re
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

try:
    import fcntl
except ImportError:  # pragma: no cover - WSL/Linux is required in production.
    fcntl = None

import catalog
try:
    import timing_events
except ImportError:  # pragma: no cover
    from . import timing_events
from semantic_profiles import (
    PREPROCESSING_VERSION,
    RESULT_SCHEMA_VERSION,
    SEMANTIC_PROFILES,
    SIDECAR_SCHEMA_VERSION,
    TEXT_PRIVACY_KIND,
    TEXT_PRIVACY_MODEL_ID,
    TEXT_PRIVACY_MODEL_REVISION,
    TEXT_SAFETY_KIND,
    TEXT_SAFETY_MODEL_ID,
    TEXT_SAFETY_MODEL_REVISION,
)


SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
MAX_INPUT_CHARACTERS = 12000
SAFETY_CATEGORY_MAP = {
    "violent": "violent",
    "non-violent illegal acts": "non_violent_illegal_acts",
    "sexual content or sexual acts": "sexual_content_or_acts",
    "pii": "pii",
    "suicide & self-harm": "suicide_self_harm",
    "unethical acts": "unethical_acts",
    "politically sensitive topics": "politically_sensitive_topics",
    "copyright violation": "copyright_violation",
    "jailbreak": "jailbreak",
    "none": "none",
}
PRIVACY_LEVELS = {"none", "low", "moderate", "high", "critical"}
PRIVACY_CATEGORIES = {
    "identity_document", "financial", "credential", "contact", "address", "medical",
    "conversation", "location", "account_identifier", "signature", "license_plate",
    "biometric", "other_personal", "none",
}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def compact_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def normalize_relative_path(value: str) -> str:
    normalized = str(value or "").replace("\\", "/").strip("/")
    if normalized and any(part in {"", ".", ".."} for part in normalized.split("/")):
        raise ValueError("relative path is unsafe")
    return normalized


def normalize_extensions(values: Iterable[str]) -> list[str]:
    result: list[str] = []
    for raw in values:
        extension = "." + raw.strip().lstrip(".").lower()
        if not re.fullmatch(r"\.[a-z0-9]{1,8}", extension):
            raise ValueError("invalid file extension")
        if extension not in result:
            result.append(extension)
    return result


@contextlib.contextmanager
def exclusive_process_lock(path: Path):
    if fcntl is None:
        raise RuntimeError("text semantics process locking requires WSL/Linux")
    resolved = path.expanduser().resolve()
    resolved.parent.mkdir(parents=True, exist_ok=True)
    with resolved.open("a+", encoding="utf-8") as stream:
        try:
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise RuntimeError("another text semantics process is already running") from error
        stream.seek(0)
        stream.truncate()
        stream.write(str(os.getpid()))
        stream.flush()
        try:
            yield
        finally:
            fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


def profile_current_condition(kind: str) -> tuple[str, list[Any]]:
    profile = SEMANTIC_PROFILES[kind]
    return (
        "EXISTS (SELECT 1 FROM specialized_analysis sem WHERE sem.source_id = assets.source_id "
        "AND sem.sha256 = assets.sha256 AND sem.analysis_kind = ? AND sem.model_id = ? "
        "AND sem.model_revision = ? AND sem.preprocessing_version = ? AND sem.status = 'succeeded')",
        [kind, profile["modelId"], profile["modelRevision"], PREPROCESSING_VERSION],
    )


def select_candidates(connection: sqlite3.Connection, source_id: int, arguments: argparse.Namespace) -> list[dict[str, Any]]:
    manual = bool(arguments.sha256)
    conditions = [
        "source_id = ?",
        (catalog.scope_condition(getattr(arguments, "scope", "active"), "assets") if not manual else "1 = 1"),
        (catalog.classification_scope_condition(
            getattr(arguments, "classification", "uncategorized"), "assets"
        ) if not manual else "1 = 1"),
        "media_kind = 'image'", "sha256 IS NOT NULL",
        "EXISTS (SELECT 1 FROM specialized_analysis ocr "
        "WHERE ocr.source_id = assets.source_id AND ocr.sha256 = assets.sha256 "
        "AND ocr.analysis_kind = 'text_safety_ocr' AND ocr.status = 'succeeded' "
        "AND COALESCE(json_extract(ocr.result_json, '$.ocrSidecar.relativePath'), '') <> '')",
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
    safety_current, safety_parameters = profile_current_condition(TEXT_SAFETY_KIND)
    privacy_current, privacy_parameters = profile_current_condition(TEXT_PRIVACY_KIND)
    if not arguments.force:
        conditions.append(f"(NOT {safety_current} OR NOT {privacy_current})")
        parameters.extend(safety_parameters + privacy_parameters)
    rows = connection.execute(
        "SELECT sha256, MIN(relative_path) AS relative_path FROM assets WHERE "
        + " AND ".join(conditions)
        + " GROUP BY sha256 ORDER BY MIN(relative_path) COLLATE NOCASE",
        parameters,
    ).fetchall()
    candidates = [{"sha256": str(row["sha256"]), "relativePath": str(row["relative_path"])} for row in rows]
    if arguments.random:
        random.SystemRandom().shuffle(candidates)
    if arguments.limit:
        candidates = candidates[: arguments.limit]
    for item in candidates:
        item["neededKinds"] = []
        for kind in (TEXT_SAFETY_KIND, TEXT_PRIVACY_KIND):
            profile = SEMANTIC_PROFILES[kind]
            exists = connection.execute(
                "SELECT 1 FROM specialized_analysis WHERE source_id = ? AND sha256 = ? "
                "AND analysis_kind = ? AND model_id = ? AND model_revision = ? "
                "AND preprocessing_version = ? AND status = 'succeeded'",
                (source_id, item["sha256"], kind, profile["modelId"], profile["modelRevision"], PREPROCESSING_VERSION),
            ).fetchone()
            if arguments.force or exists is None:
                item["neededKinds"].append(kind)
    return candidates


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


def sidecar_text(sidecar: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    accepted: list[str] = []
    character_count = 0
    truncated = False
    for index, line in enumerate(sidecar.get("lines", []), start=1):
        value = " ".join(str(line.get("text", "")).split())
        if not value:
            continue
        numbered = f"[{index}] {value}"
        if character_count + len(numbered) + 1 > MAX_INPUT_CHARACTERS:
            remaining = MAX_INPUT_CHARACTERS - character_count
            if remaining > 8:
                accepted.append(numbered[:remaining])
                character_count += len(accepted[-1])
            truncated = True
            break
        accepted.append(numbered)
        character_count += len(numbered) + 1
    return "\n".join(accepted), {
        "sourceRegionCount": len(sidecar.get("lines", [])),
        "analyzedRegionCount": len(accepted),
        "analyzedCharacterCount": character_count,
        "truncated": truncated,
    }


def parse_safety_output(output: str) -> dict[str, Any]:
    severity_match = re.search(r"Safety:\s*(Safe|Unsafe|Controversial)", output, re.IGNORECASE)
    if not severity_match:
        return {"severity": "unknown", "categories": [], "parserStatus": "error"}
    severity = severity_match.group(1).lower()
    category_line = re.search(r"Categories:\s*([^\r\n]+)", output, re.IGNORECASE)
    raw_categories = [value.strip().lower() for value in category_line.group(1).split(",")] if category_line else []
    categories = [SAFETY_CATEGORY_MAP[value] for value in raw_categories if value in SAFETY_CATEGORY_MAP]
    if not categories:
        categories = ["none"] if severity == "safe" else []
    return {"severity": severity, "categories": list(dict.fromkeys(categories)), "parserStatus": "strict"}


def parse_privacy_output(output: str) -> dict[str, Any]:
    level_match = re.search(r"PRIVACY_LEVEL:\s*(none|low|moderate|high|critical)", output, re.IGNORECASE)
    category_match = re.search(r"CATEGORIES:\s*([^\r\n]+)", output, re.IGNORECASE)
    if not level_match or not category_match:
        return {"privacyLevel": "unknown", "categories": [], "parserStatus": "error"}
    level = level_match.group(1).lower()
    raw_categories = [value.strip().lower() for value in category_match.group(1).split(",")]
    categories = [value for value in raw_categories if value in PRIVACY_CATEGORIES]
    if not categories:
        categories = ["none"] if level == "none" else []
    return {"privacyLevel": level, "categories": list(dict.fromkeys(categories)), "parserStatus": "strict"}


def no_text_result(kind: str) -> dict[str, Any]:
    if kind == TEXT_SAFETY_KIND:
        return {"severity": "safe", "categories": ["none"], "parserStatus": "no_text"}
    return {"privacyLevel": "none", "categories": ["none"], "parserStatus": "no_text"}


def result_tags(kind: str, result: dict[str, Any]) -> list[str]:
    if kind == TEXT_SAFETY_KIND:
        return [f"severity:{result['severity']}"] + [f"category:{value}" for value in result["categories"]]
    return [f"level:{result['privacyLevel']}"] + [f"category:{value}" for value in result["categories"]]


class DeterministicTextModel:
    def __init__(self, kind: str, model_dir: Path) -> None:
        os.environ.setdefault("CUBLAS_WORKSPACE_CONFIG", ":4096:8")
        os.environ["HF_HUB_OFFLINE"] = "1"
        os.environ["TRANSFORMERS_OFFLINE"] = "1"
        import torch
        import transformers
        from transformers import AutoModelForCausalLM, AutoTokenizer

        self.kind = kind
        self.torch = torch
        self.transformers_version = transformers.__version__
        torch.manual_seed(0)
        torch.cuda.manual_seed_all(0)
        torch.use_deterministic_algorithms(True)
        torch.backends.cuda.matmul.allow_tf32 = False
        torch.backends.cudnn.allow_tf32 = False
        resolved = model_dir.expanduser().resolve(strict=True)
        self.tokenizer = AutoTokenizer.from_pretrained(resolved, local_files_only=True)
        self.model = AutoModelForCausalLM.from_pretrained(
            resolved, local_files_only=True, torch_dtype=torch.bfloat16,
            low_cpu_mem_usage=True,
        ).to("cuda:0")
        self.model.eval()
        self.provider = "CUDAExecutionProvider"
        self.runtime = {
            "transformersVersion": self.transformers_version,
            "torchVersion": torch.__version__,
            "cudaVersion": str(torch.version.cuda or "unknown"),
            "gpu": torch.cuda.get_device_name(0),
        }

    def _messages(self, text: str) -> list[dict[str, str]]:
        if self.kind == TEXT_SAFETY_KIND:
            return [{"role": "user", "content": text}]
        system = (
            "You are a deterministic privacy classifier for OCR text. Never repeat, quote, summarize, "
            "or reconstruct the input. Output exactly two lines and nothing else. "
            "PRIVACY_LEVEL must be one of none, low, moderate, high, critical. "
            "CATEGORIES must be a comma-separated subset of identity_document, financial, credential, "
            "contact, address, medical, conversation, location, account_identifier, signature, "
            "license_plate, biometric, other_personal, none. Classify actual private information, not "
            "mere mentions of a category.\nPRIVACY_LEVEL: <level>\nCATEGORIES: <categories>"
        )
        return [
            {"role": "system", "content": system},
            {"role": "user", "content": "Classify the following numbered OCR regions without reproducing them:\n" + text},
        ]

    def analyze(self, text: str) -> dict[str, Any]:
        template_arguments: dict[str, Any] = {"tokenize": False, "add_generation_prompt": True}
        if self.kind == TEXT_PRIVACY_KIND:
            template_arguments["enable_thinking"] = False
        prompt = self.tokenizer.apply_chat_template(self._messages(text), **template_arguments)
        inputs = self.tokenizer([prompt], return_tensors="pt").to("cuda:0")
        with self.torch.inference_mode():
            generated = self.model.generate(
                **inputs, do_sample=False, num_beams=1, max_new_tokens=128,
                pad_token_id=self.tokenizer.eos_token_id,
            )
        output_ids = generated[0][inputs.input_ids.shape[1]:].tolist()
        output = self.tokenizer.decode(output_ids, skip_special_tokens=True)
        result = parse_safety_output(output) if self.kind == TEXT_SAFETY_KIND else parse_privacy_output(output)
        del generated, inputs, output_ids, output, prompt
        return result

    def close(self) -> None:
        del self.model, self.tokenizer
        gc.collect()
        self.torch.cuda.synchronize()
        self.torch.cuda.empty_cache()
        gc.collect()


def register_profiles(connection: sqlite3.Connection) -> None:
    for kind, profile in SEMANTIC_PROFILES.items():
        catalog.register_model_profile(
            connection, profile["profileKey"], kind, profile["modelId"],
            profile["modelRevision"], PREPROCESSING_VERSION, RESULT_SCHEMA_VERSION, profile,
        )


def clear_ineligible_input_errors(connection: sqlite3.Connection, source_id: int) -> int:
    """Remove false current failures for assets that have no consumable OCR sidecar.

    Append-only analysis_run_history is intentionally left untouched as the audit trail.
    """
    removed = 0
    for kind in (TEXT_SAFETY_KIND, TEXT_PRIVACY_KIND):
        profile = SEMANTIC_PROFILES[kind]
        cursor = connection.execute(
            "DELETE FROM specialized_analysis WHERE source_id = ? AND analysis_kind = ? "
            "AND model_id = ? AND model_revision = ? AND preprocessing_version = ? "
            "AND status = 'error' AND error IN ('ocr_evidence_missing', 'ocr_sidecar_reference_missing') "
            "AND NOT EXISTS (SELECT 1 FROM specialized_analysis ocr "
            "WHERE ocr.source_id = specialized_analysis.source_id "
            "AND ocr.sha256 = specialized_analysis.sha256 "
            "AND ocr.analysis_kind = 'text_safety_ocr' AND ocr.status = 'succeeded' "
            "AND COALESCE(json_extract(ocr.result_json, '$.ocrSidecar.relativePath'), '') <> '')",
            (
                source_id, kind, profile["modelId"], profile["modelRevision"],
                PREPROCESSING_VERSION,
            ),
        )
        removed += max(0, int(cursor.rowcount))
    connection.commit()
    return removed


def save_result(
    connection: sqlite3.Connection, source_id: int, sha256: str, kind: str,
    result: dict[str, Any] | None, status: str, provider: str, error: str | None,
    artifacts: dict[str, Any], analyzed_at: str,
) -> None:
    profile = SEMANTIC_PROFILES[kind]
    connection.execute(
        """INSERT INTO specialized_analysis(
             source_id, sha256, model_id, model_revision, preprocessing_version,
             provider, status, analyzed_at, error, analysis_kind,
             result_schema_version, result_json, artifact_versions_json
           ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(source_id, sha256, model_id, model_revision, preprocessing_version)
           DO UPDATE SET provider = excluded.provider, status = excluded.status,
             analyzed_at = excluded.analyzed_at, error = excluded.error,
             analysis_kind = excluded.analysis_kind,
             result_schema_version = excluded.result_schema_version,
             result_json = excluded.result_json,
             artifact_versions_json = excluded.artifact_versions_json""",
        (
            source_id, sha256, profile["modelId"], profile["modelRevision"],
            PREPROCESSING_VERSION, provider, status, analyzed_at, error, kind,
            RESULT_SCHEMA_VERSION, None if result is None else compact_json(result), compact_json(artifacts),
        ),
    )
    catalog.append_analysis_run(
        connection, source_id, sha256, profile["profileKey"], status, provider,
        result, error, analyzed_at,
    )
    connection.commit()


def analyze_kind(
    connection: sqlite3.Connection, source_id: int, candidates: list[dict[str, Any]],
    kind: str, model_dir: Path, sidecar_root: Path,
) -> tuple[int, int]:
    needed = [item for item in candidates if kind in item["neededKinds"]]
    if not needed:
        print(f"{kind}: 0 item(s); all current")
        return 0, 0
    loaded: list[dict[str, Any]] = []
    failed = 0
    for item in needed:
        try:
            loaded.append({**item, **load_sidecar(connection, source_id, item, sidecar_root)})
        except Exception as error:
            failed += 1
            error_code = str(error) if isinstance(error, (FileNotFoundError, ValueError)) else type(error).__name__
            save_result(
                connection, source_id, item["sha256"], kind, None, "error", "not-loaded",
                error_code, {"profile": SEMANTIC_PROFILES[kind]}, utc_now(),
            )
            print(f"[{kind}] {item['sha256'][:12]} ERROR {error_code}", file=sys.stderr)
    if not loaded:
        return 0, failed
    texts = []
    for item in loaded:
        text, stats = sidecar_text(item["sidecar"])
        item["text"] = text
        item["regionSummary"] = stats
        texts.append(text)
    model = None
    profile = SEMANTIC_PROFILES[kind]
    if any(text for text in texts):
        print(f"Loading {profile['modelId']} once for {len(loaded)} sidecar(s)")
        timing_events.stage(
            analysis_kind=kind, stage="load", state="start", task="text-semantics",
            model_id=str(profile["modelId"]), model_revision=str(profile["modelRevision"]),
            profile_key=str(profile["profileKey"]),
        )
        load_started = time.monotonic()
        model = DeterministicTextModel(kind, model_dir)
        timing_events.stage(
            analysis_kind=kind, stage="load", state="end",
            seconds=time.monotonic() - load_started, task="text-semantics",
            model_id=str(profile["modelId"]), model_revision=str(profile["modelRevision"]),
            profile_key=str(profile["profileKey"]), provider=getattr(model, "provider", ""),
        )
    succeeded = 0
    try:
        for number, item in enumerate(loaded, start=1):
            analyzed_at = utc_now()
            inference_started = time.monotonic()
            try:
                if item["text"]:
                    parsed = model.analyze(item["text"])
                else:
                    parsed = no_text_result(kind)
                inference_seconds = time.monotonic() - inference_started
                parsed["tags"] = result_tags(kind, parsed)
                parsed["regionSummary"] = item["regionSummary"]
                parsed["sidecar"] = {
                    "schemaVersion": SIDECAR_SCHEMA_VERSION,
                    "relativePath": item["relativePath"],
                    "ocrEvidenceRevision": item["ocrEvidenceRevision"],
                }
                parsed["rawTextPersisted"] = False
                parsed["rawModelOutputPersisted"] = False
                artifacts = {
                    "profile": profile,
                    "runtime": model.runtime if model else {"inferenceSkipped": "no_text"},
                    "ocrSidecar": parsed["sidecar"],
                }
                provider = model.provider if model else "deterministic-no-text-short-circuit"
                save_result(connection, source_id, item["sha256"], kind, parsed, "succeeded", provider, None, artifacts, analyzed_at)
                succeeded += 1
                headline = parsed.get("severity", parsed.get("privacyLevel", "unknown"))
                print(f"[{kind} {number}/{len(loaded)}] {item['sha256'][:12]} {headline} tags={len(parsed['tags'])}")
                timing_events.item(
                    analysis_kind=kind, task="text-semantics",
                    status="succeeded" if item["text"] else "skipped",
                    seconds=inference_seconds if item["text"] else None,
                    unit=timing_events.UNIT_INFERENCE,
                    index=number, total=len(loaded),
                    model_id=str(profile["modelId"]), model_revision=str(profile["modelRevision"]),
                    profile_key=str(profile["profileKey"]), provider=provider,
                )
            except Exception as error:
                failed += 1
                error_code = f"inference_failed:{type(error).__name__}"
                save_result(
                    connection, source_id, item["sha256"], kind, None, "error",
                    model.provider if model else "not-loaded", error_code,
                    {"profile": profile}, analyzed_at,
                )
                print(f"[{kind} {number}/{len(loaded)}] {item['sha256'][:12]} ERROR {error_code}", file=sys.stderr)
                timing_events.item(
                    analysis_kind=kind, task="text-semantics", status="failed",
                    seconds=time.monotonic() - inference_started,
                    unit=timing_events.UNIT_INFERENCE,
                    index=number, total=len(loaded),
                    model_id=str(profile["modelId"]), model_revision=str(profile["modelRevision"]),
                    profile_key=str(profile["profileKey"]),
                    provider=model.provider if model else "", error_code=error_code,
                )
            finally:
                item.pop("text", None)
                item.pop("sidecar", None)
        return succeeded, failed
    finally:
        texts.clear()
        if model is not None:
            model.close()


def command_analyze(arguments: argparse.Namespace) -> int:
    with exclusive_process_lock(Path(arguments.lock_file)):
        connection, _ = catalog.connect_database(arguments.database)
        try:
            source = connection.execute("SELECT id FROM sources WHERE identity = ?", (arguments.source_identity,)).fetchone()
            if source is None:
                raise ValueError("catalog source does not exist; run catalog-scan first")
            source_id = int(source["id"])
            register_profiles(connection)
            cleared = clear_ineligible_input_errors(connection, source_id)
            if cleared:
                print(
                    f"Cleared {cleared} false current semantic failure(s) without OCR sidecars; "
                    "append-only run history retained"
                )
            candidates = select_candidates(connection, source_id, arguments)
            sidecar_root = Path(arguments.sidecar_root).expanduser().resolve(strict=True)
            print(
                f"Text semantics: {len(candidates)} sidecar-backed item(s); sidecar-only; "
                "assets without OCR sidecars are left for text-scan; safety+privacy evidence separate; "
                "raw OCR/model text persistence=disabled"
            )
            safety_ok, safety_failed = analyze_kind(
                connection, source_id, candidates, TEXT_SAFETY_KIND,
                Path(arguments.safety_model_dir), sidecar_root,
            )
            privacy_ok, privacy_failed = analyze_kind(
                connection, source_id, candidates, TEXT_PRIVACY_KIND,
                Path(arguments.privacy_model_dir), sidecar_root,
            )
            failed = safety_failed + privacy_failed
            print(
                f"Text semantics complete: safety={safety_ok}; privacy={privacy_ok}; failed={failed}; "
                "models were loaded sequentially"
            )
            return 2 if failed else 0
        finally:
            connection.close()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Deterministic OCR-sidecar safety and privacy semantics")
    parser.add_argument("--database", default="~/.local/share/image-library/catalog.sqlite3")
    parser.add_argument("--sidecar-root", required=True)
    parser.add_argument("--safety-model-dir", required=True)
    parser.add_argument("--privacy-model-dir", required=True)
    parser.add_argument("--lock-file", default="~/.local/share/image-library/locks/text-semantics.lock")
    subparsers = parser.add_subparsers(dest="command", required=True)
    analyze = subparsers.add_parser("analyze")
    analyze.add_argument("--source-identity", required=True)
    analyze.add_argument("--album", default="")
    analyze.add_argument("--input-path", default="")
    analyze.add_argument("--extension", action="append")
    analyze.add_argument("--sha256")
    analyze.add_argument("--limit", type=int, default=20)
    analyze.add_argument("--random", action="store_true")
    analyze.add_argument("--force", action="store_true")
    analyze.add_argument("--scope", choices=("active", "archived", "all"), default="active")
    analyze.add_argument("--classification", choices=catalog.CLASSIFICATION_SCOPES, default="uncategorized")
    analyze.set_defaults(handler=command_analyze)
    return parser


def main() -> int:
    catalog.enable_line_buffered_stdio()
    arguments = build_parser().parse_args()
    if getattr(arguments, "limit", 0) < 0:
        raise ValueError("--limit must be nonnegative")
    if getattr(arguments, "album", "") and getattr(arguments, "input_path", ""):
        raise ValueError("--album and --input-path are mutually exclusive")
    try:
        return int(arguments.handler(arguments))
    except KeyboardInterrupt:
        print("Text semantics stopped; every completed evidence row remains committed", file=sys.stderr)
        return 130
    except Exception as error:
        print(f"Text semantics error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
