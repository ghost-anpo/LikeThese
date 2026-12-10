#!/usr/bin/env python3
"""Capped real-sidecar benchmark for OCR lexical, Qwen dense, and hybrid search."""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import statistics
import struct
import time
from collections import defaultdict
from contextlib import closing
from pathlib import Path
from typing import Any

import ocr_semantic_index as osi
import semantic_index

SOURCE_IDENTITY = "E:DocumentsPhotos"
MAX_REAL_IMAGES = 200

PARAPHRASE_SPECS = (
    ("退款", "买完东西后把钱原路退回来"),
    ("验证码", "登录时收到的一次性数字"),
    ("发票", "报销时需要的购物凭证"),
    ("快递", "查看包裹现在送到哪里"),
    ("余额", "账户里面还剩多少钱"),
)
CROSS_LINGUAL_SPECS = (
    (("password", "パスワード"), "修改账户的登录口令"),
    (("download", "ダウンロード"), "把文件保存到本地设备"),
    (("privacy", "プライバシー"), "谁可以看到个人资料"),
    (("subscription", "サブスクリプション"), "取消每月付费的服务"),
    (("invoice", "receipt", "領収書"), "购买以后得到的付款凭证"),
)


def _sidecar_path(root: Path, relative_path: str) -> Path:
    return root.joinpath(*relative_path.replace("\\", "/").split("/")).with_name(
        Path(relative_path.replace("\\", "/")).name + ".ocr.json"
    )


def _script_bucket(text: str) -> str:
    if re.search(r"[\u3040-\u30ff]", text):
        return "japanese"
    if re.search(r"[\u3400-\u9fff]", text):
        return "chinese"
    return "latin" if re.search(r"[A-Za-z]", text) else "other"


def _load_candidates(database: Path) -> tuple[Path, list[dict[str, Any]]]:
    with closing(sqlite3.connect(f"{database.as_uri()}?mode=ro&immutable=1", uri=True)) as connection:
        connection.row_factory = sqlite3.Row
        source = connection.execute(
            "SELECT id, linux_root FROM sources WHERE identity = ?", (SOURCE_IDENTITY,),
        ).fetchone()
        if source is None or int(source["id"]) != 2:
            raise ValueError("source_id=2 must be E:DocumentsPhotos")
        sidecar_root = Path(str(source["linux_root"]) + ".ocr")
        rows = connection.execute(
            """SELECT a.sha256, a.relative_path, COALESCE(a.content_type, 'other') AS category,
                      EXISTS(SELECT 1 FROM asset_embeddings e WHERE e.source_id=a.source_id
                             AND e.sha256=a.sha256 AND e.model_id=?) AS has_visual
               FROM assets a WHERE a.source_id=2 AND a.state='active' AND a.media_kind='image'
               ORDER BY a.sha256""",
            (semantic_index.DEFAULT_MODEL_ID,),
        )
        candidates = []
        for row in rows:
            path = _sidecar_path(sidecar_root, str(row["relative_path"]))
            if not path.is_file():
                continue
            try:
                lines = osi.load_sidecar_lines(path)
            except (OSError, ValueError, json.JSONDecodeError):
                continue
            text = "\n".join(line["text"] for line in lines)
            if len(text.strip()) < 20:
                continue
            candidates.append({
                "sha256": str(row["sha256"]), "relative_path": str(row["relative_path"]),
                "category": str(row["category"]), "has_visual": bool(row["has_visual"]),
                "lines": lines, "text": text, "script": _script_bucket(text),
                "length": "long" if len(text) > 600 else "short",
            })
    return sidecar_root, candidates


def _query_cases(candidates: list[dict[str, Any]]) -> tuple[list[dict[str, str]], list[dict[str, Any]]]:
    cases: list[dict[str, str]] = []
    targets: list[dict[str, Any]] = []
    used: set[str] = set()

    def add(bucket: str, query: str, label: str, candidate: dict[str, Any]) -> None:
        if candidate["sha256"] in used:
            return
        used.add(candidate["sha256"])
        targets.append(candidate)
        cases.append({"bucket": bucket, "query": query, "label": label, "target": candidate["sha256"]})

    for trigger, query in PARAPHRASE_SPECS:
        match = next((item for item in candidates if trigger in item["text"] and item["sha256"] not in used), None)
        if match:
            add("paraphrase", query, f"fuzzy memory {len([c for c in cases if c['bucket']=='paraphrase']) + 1}", match)
    for triggers, query in CROSS_LINGUAL_SPECS:
        match = next((item for item in candidates if any(word.casefold() in item["text"].casefold() for word in triggers) and item["sha256"] not in used), None)
        if match:
            add("cross-lingual", query, f"cross-language {len([c for c in cases if c['bucket']=='cross-lingual']) + 1}", match)
    for candidate in candidates:
        if len([case for case in cases if case["bucket"] == "exact-id"]) >= 5:
            break
        values = [value for value in osi.exact_ids(candidate["text"]) if 6 <= len(value) <= 24]
        if values and candidate["sha256"] not in used:
            add("exact-id", sorted(values, key=lambda value: (-len(value), value))[0],
                f"redacted exact code {len([c for c in cases if c['bucket']=='exact-id']) + 1}", candidate)
    counts = defaultdict(int)
    for case in cases:
        counts[case["bucket"]] += 1
    if any(counts[bucket] < 5 for bucket in ("paraphrase", "cross-lingual", "exact-id")):
        raise RuntimeError(f"could not construct five private-safe cases per bucket: {dict(counts)}")
    return cases, targets


def select_sample(candidates: list[dict[str, Any]], sample_size: int) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    if not 1 <= sample_size <= MAX_REAL_IMAGES:
        raise ValueError(f"sample_size must be between 1 and {MAX_REAL_IMAGES}")
    visual_candidates = [item for item in candidates if item["has_visual"]]
    cases, selected = _query_cases(visual_candidates)
    selected_ids = {item["sha256"] for item in selected}
    strata: defaultdict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for item in visual_candidates:
        if item["sha256"] not in selected_ids:
            strata[(item["category"], item["script"], item["length"])].append(item)
    keys = sorted(strata)
    cursor = 0
    while len(selected) < sample_size and keys:
        key = keys[cursor % len(keys)]
        if strata[key]:
            item = strata[key].pop(0)
            selected.append(item)
            selected_ids.add(item["sha256"])
        else:
            keys.remove(key)
            cursor -= 1
        cursor += 1
    return selected, cases


def _visual_entries(database: Path, image_ids: set[str]) -> dict[str, list[float]]:
    placeholders = ",".join("?" for _ in image_ids)
    with closing(sqlite3.connect(f"{database.as_uri()}?mode=ro&immutable=1", uri=True)) as connection:
        rows = connection.execute(
            f"SELECT sha256, vector_f16, dim FROM asset_embeddings WHERE source_id=2 AND model_id=? AND sha256 IN ({placeholders})",
            (semantic_index.DEFAULT_MODEL_ID, *sorted(image_ids)),
        )
        return {sha: list(struct.unpack(f"<{dim}e", blob)) for sha, blob, dim in rows}


def _rank_visual(query_vector: list[float], vectors: dict[str, list[float]]) -> list[tuple[str, float]]:
    entries = [(sha, semantic_index.pack_vector_f16(vector), len(vector)) for sha, vector in vectors.items()]
    return semantic_index.cosine_top_k(query_vector, entries, limit=len(entries), min_score=-1.0)


def _recall_at_5(rank: list[tuple[str, float]], target: str) -> float:
    return float(target in {image_id for image_id, _ in rank[:5]})


def _save_scratch_vectors(path: Path, chunk_records: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.executescript("DROP TABLE IF EXISTS chunk_vectors; CREATE TABLE chunk_vectors(image_id TEXT, chunk_no INTEGER, dim INTEGER, vector_f32 BLOB, PRIMARY KEY(image_id, chunk_no));")
        connection.executemany(
            "INSERT INTO chunk_vectors VALUES(?,?,?,?)",
            ((record["image_id"], record["chunk_no"], len(record["vector"]),
              struct.pack(f"<{len(record['vector'])}f", *record["vector"])) for record in chunk_records),
        )


def run(arguments: argparse.Namespace) -> dict[str, Any]:
    database = arguments.database.expanduser().resolve(strict=True)
    sidecar_root, candidates = _load_candidates(database)
    sample, cases = select_sample(candidates, arguments.sample_size)
    lexical = osi.OcrLexicalIndex()
    chunk_records = []
    for item in sample:
        chunks = osi.build_ocr_chunks(item["lines"])
        lexical.add(item["sha256"], chunks)
        for number, chunk in enumerate(chunks):
            chunk_records.append({"image_id": item["sha256"], "chunk_no": number, "text": chunk["text"]})

    encoder = osi.Qwen3EmbeddingEncoder(arguments.model_id, max_length=arguments.max_length)
    if encoder.device.type != "cuda":
        raise RuntimeError("CUDA is required for the real Qwen benchmark")
    encoder.torch.cuda.reset_peak_memory_stats()
    started = time.perf_counter()
    vectors = encoder.encode_documents([record["text"] for record in chunk_records], arguments.batch_size)
    encoder.torch.cuda.synchronize()
    encoding_seconds = time.perf_counter() - started
    for record, vector in zip(chunk_records, vectors):
        record["vector"] = vector
        del record["text"]
    peak_vram = encoder.torch.cuda.max_memory_allocated() / (1024 ** 3)
    _save_scratch_vectors(arguments.scratch_db, chunk_records)

    visual_vectors = _visual_entries(database, {item["sha256"] for item in sample})
    visual_encoder = semantic_index.Siglip2Encoder()
    metrics: defaultdict[str, defaultdict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
    for case in cases:
        query, target, bucket = case["query"], case["target"], case["bucket"]
        started = time.perf_counter(); visual_query = visual_encoder.encode_text(query); visual_rank = _rank_visual(visual_query, visual_vectors); visual_ms = (time.perf_counter()-started)*1000; metrics["visual"][bucket].append(_recall_at_5(visual_rank, target)); metrics["visual"][bucket + "_ms"].append(visual_ms)
        started = time.perf_counter(); lexical_rank = lexical.search(query, len(sample)); lexical_ms = (time.perf_counter()-started)*1000; metrics["lexical"][bucket].append(_recall_at_5(lexical_rank, target)); metrics["lexical"][bucket + "_ms"].append(lexical_ms)
        started = time.perf_counter(); dense_query = encoder.encode_queries([query], 1)[0]; dense_rank = osi.dense_max_sim_ranking(dense_query, chunk_records, len(sample)); dense_ms = (time.perf_counter()-started)*1000; metrics["dense"][bucket].append(_recall_at_5(dense_rank, target)); metrics["dense"][bucket + "_ms"].append(dense_ms)
        started = time.perf_counter(); hybrid_rank = osi.fuse_ocr_and_visual(lexical_rank, dense_rank, visual_rank, query=query, limit=len(sample)); fusion_ms = (time.perf_counter()-started)*1000; metrics["hybrid"][bucket].append(_recall_at_5(hybrid_rank, target)); metrics["hybrid"][bucket + "_ms"].append(visual_ms + lexical_ms + dense_ms + fusion_ms)

    table = []
    for pipeline in ("visual", "lexical", "dense", "hybrid"):
        row = {"pipeline": pipeline}
        all_recall, all_latency = [], []
        for bucket in ("paraphrase", "cross-lingual", "exact-id"):
            recall = metrics[pipeline][bucket]; latency = metrics[pipeline][bucket + "_ms"]
            row[bucket + "_recall5"] = sum(recall) / len(recall); row[bucket + "_latency_ms"] = statistics.median(latency)
            all_recall.extend(recall); all_latency.extend(latency)
        row["overall_recall5"] = sum(all_recall) / len(all_recall); row["overall_latency_ms"] = statistics.median(all_latency)
        table.append(row)
    result = {
        "sidecarRoot": str(sidecar_root), "candidateSidecars": len(candidates), "sampleImages": len(sample),
        "chunks": len(chunk_records), "queryCounts": dict((bucket, sum(c["bucket"] == bucket for c in cases)) for bucket in ("paraphrase", "cross-lingual", "exact-id")),
        "modelLoadSeconds": encoder.load_seconds, "encodingSeconds": encoding_seconds,
        "chunksPerSecond": len(chunk_records) / encoding_seconds, "imagesPerSecond": len(sample) / encoding_seconds,
        "peakVramGiB": peak_vram, "table": table,
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=Path.home() / ".local/share/image-library/catalog.sqlite3")
    parser.add_argument("--sample-size", type=int, default=180)
    parser.add_argument("--model-id", default=osi.DEFAULT_MODEL_ID)
    parser.add_argument("--batch-size", type=int, default=16)
    parser.add_argument("--max-length", type=int, default=2048)
    parser.add_argument("--scratch-db", type=Path, default=Path("scratch/ocr-semantic-eval.sqlite3"))
    arguments = parser.parse_args()
    if not 1 <= arguments.sample_size <= MAX_REAL_IMAGES:
        parser.error(f"--sample-size must be 1..{MAX_REAL_IMAGES}")
    if arguments.batch_size < 1:
        parser.error("--batch-size must be positive")
    try:
        run(arguments)
    except (OSError, ValueError, RuntimeError, sqlite3.Error) as error:
        parser.error(str(error))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
