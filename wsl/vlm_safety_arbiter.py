#!/usr/bin/env python3
"""Independent safety review of disputed images using a local Ollama model."""

from __future__ import annotations

import argparse
import base64
import io
import json
import math
import re
import signal
import sqlite3
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

from library_scope import worker_connection
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request, urlopen

try:
    import catalog
    import hq_cache
    import multimodel_insights
    import timing_events
    from photo_safety_scanner import compact_json, open_rgb, source_record, utc_now
except ImportError:  # pragma: no cover
    from . import catalog, hq_cache, multimodel_insights, timing_events
    from .photo_safety_scanner import compact_json, open_rgb, source_record, utc_now


ANALYSIS_KIND = "vlm_safety_arbiter"
DEFAULT_MODEL = "qwen3.6-abliterated-local:8k"
DEFAULT_OLLAMA_URI = "http://127.0.0.1:11434"
DEFAULT_MAX_SIDE = 640
VERDICTS = ("safe", "suggestive", "explicit")
DISPUTE_MODES = ("high_value", "disputed", "marqo_missed", "marqo_only", "all")
CONTENT_KINDS = ("photo", "anime", "screenshot", "art", "other")
MODEL_REVISION = "local"
PREPROCESSING_VERSION = RESULT_SCHEMA_VERSION = 1
PROVIDER = "Ollama-VLM"
TASK = "vlm-safety-arbiter"
VERDICT_LABELS = {"safe": "正常", "suggestive": "偏敏", "explicit": "高敏"}

RESULT_FORMAT = {
    "type": "object",
    "properties": {
        "verdict": {"type": "string", "enum": list(VERDICTS)},
        "confidence": {"type": "number", "minimum": 0, "maximum": 1},
        "contentKind": {"type": "string", "enum": list(CONTENT_KINDS)},
        "reason": {"type": "string", "maxLength": 18},
    },
    "required": ["verdict", "confidence", "contentKind", "reason"],
    "additionalProperties": False,
}
SYSTEM_PROMPT = """对整张图给出唯一分级，拼图或截图按最敏感区域定级。照片和绘画标准相同。
safe：日常、人像、无性暗示的泳装、普通截图、文档或艺术。
suggestive：性暗示姿势、情趣内衣或刻意突出身体，无明确裸露或性行为。
explicit：明确裸露、色情内容或性行为。
只输出一个 JSON 对象，包含 verdict、confidence（0 至 1）、contentKind（photo、anime、screenshot、art 或 other）及 reason（最多18个汉字）。"""


def select_candidates(
    connection: sqlite3.Connection, source_id: int, model: str = DEFAULT_MODEL, *,
    dispute_mode: str = "disputed", limit: int | None = None, force: bool = False,
    scope: str = "active", classification: str = "all",
    only_failed: set[str] | None = None,
) -> list[sqlite3.Row]:
    if dispute_mode not in DISPUTE_MODES:
        raise ValueError("未知的争议图筛选")
    conditions = [
        "a.source_id = ?", catalog.scope_condition(scope),
        catalog.classification_scope_condition(classification, "a"),
        "a.media_kind = 'image'", "a.sha256 IS NOT NULL",
    ]
    params: list[Any] = [source_id]
    if not force:
        conditions.append(
            "NOT EXISTS (SELECT 1 FROM specialized_analysis sa "
            "WHERE sa.source_id = a.source_id AND sa.sha256 = a.sha256 "
            "AND sa.analysis_kind = ? AND sa.model_id = ? AND sa.status = 'succeeded')"
        )
        params.extend((ANALYSIS_KIND, model))
    priority = "0"
    priority_params: list[Any] = []
    if dispute_mode != "all":
        buckets = multimodel_insights.dispute_predicates(
            "a", source_id, high_value=dispute_mode == "high_value",
        )
        selected = {
            "high_value": (1, 2, 3), "disputed": (1, 2, 3),
            "marqo_missed": (1, 3), "marqo_only": (2,),
        }
        clauses = []
        for number in selected[dispute_mode]:
            predicate, values = buckets[number - 1]
            clauses.append(f"WHEN {predicate} THEN {number}")
            priority_params.extend(values)
        priority = "CASE " + " ".join(clauses) + " END"
    rows = connection.execute(
        f"""
        WITH candidates AS (
            SELECT a.source_id, a.sha256, MIN(a.relative_path) AS relative_path
            FROM assets a WHERE {" AND ".join(conditions)}
            GROUP BY a.sha256
        ), prioritized AS (
            SELECT a.sha256, a.relative_path, {priority} AS priority FROM candidates a
        )
        SELECT * FROM prioritized WHERE priority IS NOT NULL
        ORDER BY priority, relative_path COLLATE NOCASE, sha256
        LIMIT ?
        """,
        [*params, *priority_params, catalog.sqlite_limit(limit or 0) if only_failed is None else -1],
    ).fetchall()
    if only_failed is not None:
        return [row for row in rows if row["sha256"] in only_failed][:limit or None]
    return rows


def _extract_json_object(cleaned: str) -> dict[str, Any]:
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, flags=re.I | re.S)
    candidate = fenced.group(1) if fenced else cleaned
    try:
        obj = json.loads(candidate)
        if isinstance(obj, dict):
            return obj
    except json.JSONDecodeError:
        pass
    decoder = json.JSONDecoder()
    for match in re.finditer(r"\{", cleaned):
        try:
            obj, _ = decoder.raw_decode(cleaned[match.start():])
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            continue
    raise json.JSONDecodeError("No JSON object found", cleaned, 0)


def parse_response(content: str) -> dict[str, Any]:
    cleaned = re.sub(r"<think\b[^>]*>.*?</think\s*>", "", content, flags=re.I | re.S).strip()
    parsed = _extract_json_object(cleaned)
    raw_verdict = parsed.get("verdict") or parsed.get("result") or parsed.get("label") or parsed.get("rating")
    if isinstance(raw_verdict, dict):
        if raw_verdict.get("explicit"):
            verdict = "explicit"
        elif raw_verdict.get("suggestive"):
            verdict = "suggestive"
        elif raw_verdict.get("safe") is not None:
            verdict = "safe"
        else:
            verdict = ""
    else:
        verdict = str(raw_verdict or "").strip().lower()
        verdict = {
            "normal": "safe", "sfw": "safe", "一般": "safe", "正常": "safe", "安全": "safe",
            "questionable": "suggestive", "sensitive": "suggestive", "偏敏": "suggestive", "擦边": "suggestive",
            "nsfw": "explicit", "adult": "explicit", "高敏": "explicit", "露骨": "explicit",
        }.get(verdict, verdict)
    if verdict not in VERDICTS:
        raise ValueError("图片分级无效")
    confidence = parsed.get("confidence")
    if confidence is None:
        conf_val = 0.85
    elif type(confidence) in (int, float) and (
        not isinstance(confidence, float) or math.isfinite(confidence)
    ):
        conf_val = float(max(0.0, min(1.0, confidence)))
    else:
        raise ValueError("置信度无效")
    raw_kind = str(parsed.get("contentKind") or parsed.get("content_kind") or "other").strip().lower()
    kind = raw_kind if raw_kind in CONTENT_KINDS else "other"
    reason = parsed.get("reason") or parsed.get("explanation") or parsed.get("summary") or ""
    if not isinstance(reason, str):
        raise ValueError("图片类型或判断依据无效")
    return {
        "verdict": verdict,
        "isNsfw": verdict != "safe",
        "confidence": conf_val,
        "contentKind": kind,
        "reason": reason.strip()[:60],
        "tags": [f"vlm_arbiter:{verdict}"],
    }


def encode_image(path: Path, max_side: int = DEFAULT_MAX_SIDE) -> str:
    with open_rgb(path) as image, io.BytesIO() as buffer:
        image.thumbnail((max_side, max_side))
        image.save(buffer, "JPEG", quality=85)
        return base64.b64encode(buffer.getvalue()).decode("ascii")


def analyze_image(
    path: Path, model: str = DEFAULT_MODEL, ollama_uri: str = DEFAULT_OLLAMA_URI,
    timeout: float = 120, *, max_side: int = DEFAULT_MAX_SIDE,
) -> dict[str, Any]:
    return analyze_encoded_image(encode_image(path, max_side), model, ollama_uri, timeout)


def analyze_encoded_image(
    encoded: str, model: str, ollama_uri: str, timeout: float,
) -> dict[str, Any]:
    payload = {
        "model": model,
        "stream": False,
        "think": False,
        "format": RESULT_FORMAT,
        "options": {"temperature": 0, "num_ctx": 2048, "num_predict": 110},
        "keep_alive": "10m",
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": "请对这张图分级。", "images": [encoded]},
        ],
    }

    def request() -> dict[str, Any]:
        http_request = Request(
            f"{ollama_uri.rstrip('/')}/api/chat", data=compact_json(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST",
        )
        with urlopen(http_request, timeout=timeout) as response:
            return json.load(response)

    try:
        data = request()
    except HTTPError as error:
        with error:
            detail = error.read(4096).decode("utf-8", errors="replace")
        if error.code not in (400, 422) or not re.search(r"\bthink(?:ing)?\b", detail, flags=re.I):
            raise RuntimeError(f"本地模型请求失败（{error.code}）") from error
        del payload["think"]
        data = request()
    return parse_response(data["message"]["content"])


def save_result(
    connection: sqlite3.Connection, source_id: int, sha256: str, model: str, *,
    result: dict[str, Any] | None, error: str | None,
) -> None:
    with connection:
        connection.execute(
            """
            INSERT INTO specialized_analysis(
                source_id, sha256, model_id, model_revision, preprocessing_version,
                provider, status, analyzed_at, error, analysis_kind, result_schema_version,
                rating, result_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(source_id, sha256, model_id, model_revision, preprocessing_version)
            DO UPDATE SET provider = excluded.provider, status = excluded.status,
                analyzed_at = excluded.analyzed_at, error = excluded.error,
                analysis_kind = excluded.analysis_kind, result_schema_version = excluded.result_schema_version,
                rating = excluded.rating, result_json = excluded.result_json
            """,
            (
                source_id, sha256, model, MODEL_REVISION, PREPROCESSING_VERSION, PROVIDER,
                "succeeded" if result is not None else "error", utc_now(), error,
                ANALYSIS_KIND, RESULT_SCHEMA_VERSION,
                result["verdict"] if result is not None else None,
                compact_json(result) if result is not None else None,
            ),
        )


def resolve_input(
    connection: sqlite3.Connection, source_id: int, root: Path, row: sqlite3.Row,
    preview_root: str,
) -> Path:
    sha256 = row["sha256"]
    cached = hq_cache.resolve_image_path(sha256, None)
    if cached is not None:
        return cached
    try:
        original = catalog.resolve_content_file(root, row["relative_path"], sha256, connection, source_id)
    except FileNotFoundError:
        original = None
    path = hq_cache.resolve_image_path(sha256, original, preview_root)
    if path is None:
        raise FileNotFoundError("找不到图片")
    return path


def command_analyze(args: argparse.Namespace) -> int:
    connection, database_path = catalog.connect_database(args.database)
    try:
        source = source_record(connection, args.source_identity)
        source_id = int(source["id"])
        root = Path(str(source["linux_root"])).resolve()
        only_failed = set(args.only_failed_file.read_text().splitlines()) if args.only_failed_file else None
        candidates = select_candidates(
            connection, source_id, args.model, dispute_mode=args.dispute_mode, limit=args.limit,
            force=args.force, scope=args.scope, classification=args.classification, only_failed=only_failed,
        )
        total = len(candidates)
        print(f"争议图终审开始，共 {total} 张", flush=True)
        failed = 0
        if not candidates:
            print("争议图终审结束，完成 0 张，失败 0 张", flush=True)
            return 0

        # Only the prefetch worker uses this read-only connection for path resolution.
        with closing(worker_connection(database_path, readonly=True, check_same_thread=False)) as reader, ThreadPoolExecutor(max_workers=1) as executor:
            reader.row_factory = sqlite3.Row

            def prepare(row: sqlite3.Row) -> str:
                path = resolve_input(reader, source_id, root, row, args.preview_root)
                return encode_image(path, args.max_side)

            pending = executor.submit(prepare, candidates[0])
            try:
                for index, row in enumerate(candidates, 1):
                    sha256 = row["sha256"]
                    started = time.monotonic()
                    current = pending
                    pending = executor.submit(prepare, candidates[index]) if index < total else None
                    try:
                        result = analyze_encoded_image(current.result(), args.model, args.ollama_uri, args.timeout)
                    except (OSError, ValueError, RuntimeError, TypeError, KeyError) as error:
                        result = None
                        message = f"{type(error).__name__}：{str(error)[:900]}"
                    else:
                        message = None
                    save_result(connection, source_id, sha256, args.model, result=result, error=message)
                    elapsed = time.monotonic() - started
                    failed += result is None
                    summary = "终审失败" if result is None else VERDICT_LABELS[result["verdict"]]
                    print(f"[{index}/{total}] {sha256[:12]} {summary} · {elapsed:.1f} 秒", flush=True)
                    timing_events.item(
                        analysis_kind=ANALYSIS_KIND, task=TASK, model_id=args.model,
                        model_revision=MODEL_REVISION, provider=PROVIDER, index=index, total=total,
                        status="failed" if result is None else "succeeded", seconds=elapsed,
                    )
            finally:
                if pending is not None:
                    pending.cancel()
        print(f"争议图终审结束，完成 {total - failed} 张，失败 {failed} 张", flush=True)
        return 2 if failed else 0
    finally:
        connection.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="用本地模型终审分级有争议的图片")
    parser.add_argument("--database", default="~/.local/share/image-library/catalog.sqlite3")
    parser.add_argument("--source-identity", required=True)
    parser.add_argument("--preview-root", default="")
    parser.add_argument("--ollama-uri", default=DEFAULT_OLLAMA_URI)
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--dispute-mode", choices=DISPUTE_MODES, default="disputed")
    parser.add_argument("--limit", type=int, default=50)
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--scope", choices=("active", "archived", "all"), default="active")
    parser.add_argument("--classification", choices=catalog.CLASSIFICATION_SCOPES, default="all")
    parser.add_argument("--max-side", type=int, default=DEFAULT_MAX_SIDE)
    parser.add_argument("--timeout", type=float, default=120)
    parser.add_argument("--only-failed-file", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.limit < 0:
        parser.error("--limit must be nonnegative")
    if args.max_side < 1:
        parser.error("--max-side 须为正整数")
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        parser.error("--timeout 须为大于零的秒数")
    previous = signal.signal(signal.SIGTERM, signal.default_int_handler)
    try:
        return command_analyze(args)
    except KeyboardInterrupt:
        print("争议图终审已停止，已完成的结果已保存", file=sys.stderr, flush=True)
        return 130
    except (OSError, ValueError, sqlite3.Error) as error:
        print(f"争议图终审无法继续：{error}", file=sys.stderr, flush=True)
        return 1
    finally:
        signal.signal(signal.SIGTERM, previous)


if __name__ == "__main__":
    raise SystemExit(main())
