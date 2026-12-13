#!/usr/bin/env python3
"""Independent lexical and dense retrieval over a private OCR sidecar index."""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import signal
import shutil
import sqlite3
import sys
import threading
from tempfile import TemporaryDirectory
import time
from collections import Counter, defaultdict
from collections.abc import Callable, Sequence, Set
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, NamedTuple

import semantic_index
from library_scope import restrict, shared_sha_sql, worker_connection
from platform_compat import default_data_root, local_model, torch_device, torch_inference_dtype
from worker_handoff import ResultBatches, WorkerHandoff
import timing_events

_VECTOR_MATRIX_LOCK = threading.Lock()
_VECTOR_MATRIX_CACHE: dict[tuple[str, int, str], tuple[tuple, dict]] = {}

DEFAULT_MODEL_ID = "Qwen/Qwen3-Embedding-0.6B"
DEFAULT_INDEX_DB = default_data_root() / "ocr-semantic-index.sqlite3"
TASK = "ocr-semantic-index"
ANALYSIS_KIND = "ocr_semantic_index"
QUERY_INSTRUCTION = "Given a user search query, retrieve the OCR text that best matches it"
_ID_RE = re.compile(r"(?<![A-Za-z0-9])(?=[A-Za-z0-9-]*[A-Za-z])(?=[A-Za-z0-9-]*[0-9])[A-Za-z0-9]+(?:-[A-Za-z0-9]+)+(?![A-Za-z0-9])|(?<![A-Za-z0-9])(?=[A-Za-z0-9]{5,24}(?![A-Za-z0-9]))(?=[A-Za-z0-9]*[A-Za-z])(?=[A-Za-z0-9]*[0-9])[A-Za-z0-9]+|(?<![0-9])[0-9]{5,20}(?![0-9])")
_LATIN_RE = re.compile(r"[A-Za-z0-9]+(?:['._/-][A-Za-z0-9]+)*")
_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\u3040-\u30ff\u31f0-\u31ff\uac00-\ud7af]+")


def _normalise_box(value: Any) -> list[list[float]] | None:
    if not isinstance(value, (list, tuple)) or not value:
        return None
    if len(value) == 4 and all(isinstance(number, (int, float)) for number in value):
        x1, y1, x2, y2 = map(float, value)
        return [[x1, y1], [x2, y1], [x2, y2], [x1, y2]]
    points = []
    for point in value:
        if isinstance(point, (list, tuple)) and len(point) >= 2:
            try:
                points.append([float(point[0]), float(point[1])])
            except (TypeError, ValueError):
                pass
    return points or None


def load_sidecar_lines(sidecar_path: str | Path, *, expected_sha: str | None = None) -> list[dict[str, Any]]:
    """Load useful OCR lines from a PP-OCR sidecar, retaining its coordinates."""
    payload = json.loads(Path(sidecar_path).read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or not isinstance(payload.get("lines"), list):
        raise ValueError("OCR sidecar must contain a lines array")
    if expected_sha and payload.get("sha256", expected_sha) != expected_sha:
        raise ValueError("OCR sidecar belongs to a different image")
    result = []
    for source in payload["lines"]:
        if not isinstance(source, dict):
            continue
        text = str(source.get("text", "")).strip()
        if not text:
            continue
        try:
            confidence = float(source.get("confidence", source.get("score", 0.0)))
        except (TypeError, ValueError):
            confidence = 0.0
        result.append({
            "text": text,
            "confidence": max(0.0, min(1.0, confidence)) if math.isfinite(confidence) else 0.0,
            "bbox": _normalise_box(source.get("box", source.get("bbox"))),
        })
    return result


def _merged_bbox(lines: Sequence[dict[str, Any]]) -> list[float] | None:
    points = [point for line in lines for point in (line.get("bbox") or [])]
    if not points:
        return None
    return [
        min(float(point[0]) for point in points),
        min(float(point[1]) for point in points),
        max(float(point[0]) for point in points),
        max(float(point[1]) for point in points),
    ]


def build_ocr_chunks(
    lines: Sequence[dict[str, Any]], short_char_limit: int = 300,
    chunk_chars: int = 260, overlap_lines: int = 2,
) -> list[dict[str, Any]]:
    """Build whole-image or overlapping line chunks; lineEnd is exclusive."""
    if short_char_limit < 1 or chunk_chars < 1 or overlap_lines < 0:
        raise ValueError("chunk limits must be positive and overlap_lines nonnegative")
    clean = [dict(line, text=str(line.get("text", "")).strip()) for line in lines if str(line.get("text", "")).strip()]
    if not clean:
        return []
    total_chars = sum(len(line["text"]) for line in clean)
    if total_chars <= short_char_limit:
        return [{
            "text": "\n".join(line["text"] for line in clean),
            "lineStart": 0, "lineEnd": len(clean), "bbox": _merged_bbox(clean),
        }]

    chunks = []
    start = 0
    while start < len(clean):
        end = start
        used = 0
        while end < len(clean):
            added = len(clean[end]["text"]) + (1 if end > start else 0)
            if end > start and used + added > chunk_chars:
                break
            used += added
            end += 1
            if used >= chunk_chars:
                break
        selected = clean[start:end]
        chunks.append({
            "text": "\n".join(line["text"] for line in selected),
            "lineStart": start, "lineEnd": end, "bbox": _merged_bbox(selected),
        })
        if end >= len(clean):
            break
        start = max(start + 1, end - min(overlap_lines, max(0, end - start - 1)))
    return chunks


def exact_ids(text: str) -> set[str]:
    return {match.group(0).casefold() for match in _ID_RE.finditer(text)}


def lexical_tokens(text: str) -> list[str]:
    """Mixed-script tokens: words/IDs plus CJK unigrams, bigrams and trigrams."""
    folded = text.casefold()
    tokens = [match.group(0) for match in _LATIN_RE.finditer(folded)]
    for match in _CJK_RE.finditer(folded):
        run = match.group(0)
        tokens.extend(run)
        tokens.extend(run[index:index + 2] for index in range(max(0, len(run) - 1)))
        tokens.extend(run[index:index + 3] for index in range(max(0, len(run) - 2)))
    tokens.extend(f"id:{value}" for value in exact_ids(folded))
    return tokens


class OcrLexicalIndex:
    """Small-sample BM25 index with max-chunk aggregation per image."""

    def __init__(self, k1: float = 1.5, b: float = 0.75, exact_id_boost: float = 8.0) -> None:
        self.k1, self.b, self.exact_id_boost = k1, b, exact_id_boost
        self.documents: list[dict[str, Any]] = []
        self.term_frequencies: list[Counter[str]] = []
        self.document_frequency: Counter[str] = Counter()
        self.average_length = 0.0

    def add(self, image_id: str, chunks: Sequence[dict[str, Any]]) -> None:
        for chunk in chunks:
            text = str(chunk.get("text", ""))
            terms = Counter(lexical_tokens(text))
            if not terms:
                continue
            self.documents.append({"image_id": str(image_id), "chunk": dict(chunk), "ids": exact_ids(text)})
            self.term_frequencies.append(terms)
            self.document_frequency.update(terms.keys())
        self.average_length = (
            sum(sum(terms.values()) for terms in self.term_frequencies) / len(self.term_frequencies)
            if self.term_frequencies else 0.0
        )

    def search(self, query: str, limit: int = 20) -> list[tuple[str, float]]:
        query_terms = Counter(lexical_tokens(query))
        if not query_terms or limit <= 0 or not self.documents:
            return []
        query_ids = exact_ids(query)
        count = len(self.documents)
        image_scores: dict[str, float] = {}
        for document, frequencies in zip(self.documents, self.term_frequencies):
            length = sum(frequencies.values())
            score = 0.0
            for term, query_frequency in query_terms.items():
                frequency = frequencies.get(term, 0)
                if not frequency:
                    continue
                df = self.document_frequency[term]
                inverse_frequency = math.log(1.0 + (count - df + 0.5) / (df + 0.5))
                denominator = frequency + self.k1 * (1.0 - self.b + self.b * length / self.average_length)
                score += query_frequency * inverse_frequency * frequency * (self.k1 + 1.0) / denominator
            if query_ids:
                score += self.exact_id_boost * len(query_ids & document["ids"])
            image_id = document["image_id"]
            image_scores[image_id] = max(image_scores.get(image_id, 0.0), score)
        return sorted(
            ((image_id, score) for image_id, score in image_scores.items() if score > 0.0),
            key=lambda item: (-item[1], item[0]),
        )[:limit]


def dense_max_sim_ranking(
    query_vector: Sequence[float], chunk_records: Sequence[dict[str, Any]], limit: int = 20,
) -> list[tuple[str, float]]:
    """Cosine-rank chunks and keep the best-scoring chunk for each image."""
    if limit <= 0 or not query_vector:
        return []
    qnorm = math.sqrt(sum(float(value) ** 2 for value in query_vector))
    if not qnorm:
        return []
    scores: dict[str, float] = {}
    for record in chunk_records:
        vector = record.get("vector") or []
        if len(vector) != len(query_vector):
            continue
        norm = math.sqrt(sum(float(value) ** 2 for value in vector))
        if not norm:
            continue
        score = sum(float(a) * float(b) for a, b in zip(query_vector, vector)) / (qnorm * norm)
        image_id = str(record["image_id"])
        scores[image_id] = max(scores.get(image_id, -1.0), score)
    return sorted(scores.items(), key=lambda item: (-item[1], item[0]))[:limit]


class FusionChannels(NamedTuple):
    lexical: list[str]
    dense: list[str]


def gate_fusion_channels(
    lexical: Sequence[tuple[str, float]], dense: Sequence[tuple[str, float]],
    *, min_lexical_score: float = 0.05, min_dense_score: float = 0.20,
) -> tuple[FusionChannels, bool]:
    def passing(ranking: Sequence[tuple[str, float]], threshold: float) -> list[str]:
        return list(dict.fromkeys(sha for sha, score in ranking if math.isfinite(score) and score >= threshold))

    lexical_rank = passing(lexical, min_lexical_score)
    dense_top = max((score for _, score in dense if math.isfinite(score)), default=0.0)
    dense_leads = not lexical_rank and dense_top >= 0.42
    if dense_leads:
        min_dense_score = max(min_dense_score, dense_top - 0.12)
    return FusionChannels(lexical_rank, passing(dense, min_dense_score)), dense_leads


def fuse_ocr_and_visual(
    lexical: Sequence[tuple[str, float]], dense: Sequence[tuple[str, float]],
    *, query: str = "", limit: int = 20,
    rrf_k: int = 60, exact_id_boost: float = 0.05,
    exact_matches: Set[str] | None = None, match_sources: dict[str, str] | None = None,
    clipstral_rank: Sequence[Any] = (),
) -> list[tuple[str, float]]:
    """Fuse only credible votes and report which channels contributed to each hit."""
    channels, dense_leads = gate_fusion_channels(lexical, dense)
    clipstral_ids = list(dict.fromkeys(
        (item[0] if isinstance(item, (tuple, list)) else str(item)) for item in clipstral_rank
    ))
    lexical_weight, dense_weight = (1.4, 1.6) if dense_leads else (1.15, 1.0)
    weights = (lexical_weight, dense_weight, 1.25)
    scores: defaultdict[str, float] = defaultdict(float)
    for weight, ranking in zip(weights, (*channels, clipstral_ids)):
        for rank, image_id in enumerate(ranking, 1):
            scores[image_id] += weight / (rrf_k + rank)
    verified: Set[str] = set()
    if exact_ids(query):
        # The in-memory benchmark ranker adds 8 for a verified exact code.
        verified = exact_matches if exact_matches is not None else {sha for sha, score in lexical if score >= 8.0}
        for sha in verified.intersection(channels.lexical):
            scores[sha] += exact_id_boost
    ranked = sorted(scores.items(), key=lambda item: (-item[1], item[0]))[:max(0, limit)]
    if match_sources is not None:
        lexical_shas, dense_shas = map(set, channels)
        clipstral_shas = set(clipstral_ids)
        for sha, _ in ranked:
            if sha in clipstral_shas:
                match_sources[sha] = "画面和文字" if sha in lexical_shas or sha in dense_shas else "高清画面"
            else:
                match_sources[sha] = (
                    "编号完全相符" if sha in lexical_shas and sha in verified
                    else "文字匹配" if sha in lexical_shas else "文字意思相近"
                )
    return ranked


class Qwen3EmbeddingEncoder:
    """Qwen3-Embedding encoder using the official instruction and last-token pooling."""

    def __init__(
        self, model_id: str = DEFAULT_MODEL_ID, device: str | None = None,
        max_length: int = 2048, pooling: str = "last_token",
    ) -> None:
        import torch
        from transformers import AutoModel, AutoTokenizer

        if pooling not in {"last_token", "mean"}:
            raise ValueError("pooling must be last_token or mean")
        self.torch = torch
        self.device = torch.device(device or torch_device(torch))
        self.dtype = torch_inference_dtype(torch, self.device.type)
        if model_id == DEFAULT_MODEL_ID:
            model_id = local_model("qwen3-text-embedding", model_id)
        self.max_length = max_length
        self.pooling = pooling
        started = time.perf_counter()
        from huggingface_hub.constants import HF_HUB_OFFLINE

        def load(local_only: bool) -> tuple[Any, Any]:
            return (
                AutoTokenizer.from_pretrained(model_id, padding_side="left", local_files_only=local_only),
                AutoModel.from_pretrained(model_id, torch_dtype=self.dtype, local_files_only=local_only),
            )

        try:
            self.tokenizer, model = load(True)
        except OSError:
            if HF_HUB_OFFLINE:
                raise
            self.tokenizer, model = load(False)
        self.model = model.to(self.device).eval()
        self.load_seconds = time.perf_counter() - started

    @staticmethod
    def query_prompt(query: str, instruction: str = QUERY_INSTRUCTION) -> str:
        return f"Instruct: {instruction}\nQuery:{query.strip()}"

    def _pool(self, hidden_state: Any, attention_mask: Any) -> Any:
        if self.pooling == "mean":
            mask = attention_mask.unsqueeze(-1).to(hidden_state.dtype)
            return (hidden_state * mask).sum(dim=1) / mask.sum(dim=1).clamp(min=1)
        if bool((attention_mask[:, -1].sum() == attention_mask.shape[0]).item()):
            return hidden_state[:, -1]
        sequence_lengths = attention_mask.sum(dim=1) - 1
        return hidden_state[self.torch.arange(hidden_state.shape[0], device=hidden_state.device), sequence_lengths]

    def encode(
        self, texts: Sequence[str], *, is_query: bool = False, batch_size: int = 16,
        instruction: str = QUERY_INSTRUCTION,
    ) -> list[list[float]]:
        if batch_size < 1:
            raise ValueError("batch_size must be positive")
        prepared = [self.query_prompt(text, instruction) if is_query else str(text) for text in texts]
        result: list[list[float]] = []
        for start in range(0, len(prepared), batch_size):
            batch = self.tokenizer(
                prepared[start:start + batch_size], padding=True, truncation=True,
                max_length=self.max_length, return_tensors="pt",
            ).to(self.device)
            with self.torch.inference_mode():
                hidden = self.model(**batch).last_hidden_state
                pooled = self._pool(hidden, batch["attention_mask"])
                pooled = self.torch.nn.functional.normalize(pooled.float(), p=2, dim=1)
            result.extend(pooled.cpu().tolist())
        return result

    def encode_queries(self, queries: Sequence[str], batch_size: int = 16) -> list[list[float]]:
        return self.encode(queries, is_query=True, batch_size=batch_size)

    def encode_documents(self, texts: Sequence[str], batch_size: int = 16) -> list[list[float]]:
        return self.encode(texts, is_query=False, batch_size=batch_size)


_INDEX_SCHEMA = """
CREATE TABLE IF NOT EXISTS ocr_indexed_assets (
    source_id INTEGER NOT NULL,
    sha256 TEXT NOT NULL,
    sidecar_mtime_ns INTEGER NOT NULL,
    model_id TEXT NOT NULL,
    chunk_count INTEGER NOT NULL,
    indexed_at TEXT NOT NULL,
    artifact_id TEXT,
    PRIMARY KEY (source_id, sha256)
);
CREATE TABLE IF NOT EXISTS ocr_chunks (
    id INTEGER PRIMARY KEY,
    source_id INTEGER NOT NULL,
    sha256 TEXT NOT NULL,
    chunk_index INTEGER NOT NULL,
    line_start INTEGER NOT NULL,
    line_end INTEGER NOT NULL,
    bbox_json TEXT,
    text TEXT NOT NULL,
    vector_f16 BLOB NOT NULL,
    UNIQUE (source_id, sha256, chunk_index)
);
CREATE VIRTUAL TABLE IF NOT EXISTS ocr_lexical USING fts5(terms);
"""


def _readonly(path: str | Path) -> sqlite3.Connection:
    return sqlite3.connect(Path(path).expanduser().resolve().as_uri() + "?mode=ro", uri=True)


def has_searchable_text(connection, source_id, index_db):
    """Smart albums need only the readiness bit, not all sidecar paths and counts."""
    if source_id is None or not Path(index_db).expanduser().is_file():
        return False
    with closing(_readonly(index_db)) as index:
        index.execute("BEGIN")
        if not index.execute("SELECT 1 FROM sqlite_master WHERE name='ocr_indexed_assets'").fetchone():
            return False
        rows = index.execute(
            "SELECT sha256 FROM ocr_indexed_assets WHERE source_id=? AND chunk_count>0", (source_id,))
        # Probe a small indexed sample first. A stale index needs the full scope check.
        sample = [row[0] for row in rows.fetchmany(32)]
        if not sample:
            return False
        if _candidates(connection, source_id, sample=sample):
            return True
        remaining = {row[0] for row in rows}
        return bool(remaining and remaining.intersection(_candidates(connection, source_id)))


def _candidates(connection: sqlite3.Connection, source_id: int, *, sample=None) -> dict[str, tuple[str, str | None]]:
    shared = shared_sha_sql(getattr(connection, "sub_scope", ""), ":source_id", "s.sha256")
    params = {"source_id": source_id}
    probe = ""
    if sample is not None:
        probe = "AND s.sha256 IN (SELECT value FROM json_each(:sample))"
        params["sample"] = json.dumps(sample)
    rows = connection.execute(
        semantic_index._IMAGE_PATHS_CTE + f"""
        SELECT s.sha256, json_extract(s.result_json, '$.ocrSidecar.relativePath'),
               json_extract(s.result_json, '$.ocrSidecar.artifactId')
        FROM specialized_analysis s
        JOIN (SELECT DISTINCT sha256 FROM image_paths) p ON p.sha256 = s.sha256
        WHERE s.source_id = :source_id {probe} AND s.analysis_kind = 'text_safety_ocr'
          AND s.status = 'succeeded'
          AND NOT ({shared})
          AND CASE WHEN json_valid(s.result_json)
                   THEN json_type(s.result_json, '$.ocrSidecar.relativePath') = 'text'
                   ELSE 0 END
        ORDER BY s.analyzed_at DESC, s.id DESC
        """, params,
    )
    candidates = {}
    for sha, path, artifact_id in rows:
        if path:
            candidates.setdefault(sha, (path, artifact_id))
    return candidates


def _latest_model(connection: sqlite3.Connection, source_id: int) -> str:
    row = connection.execute(
        """SELECT model_id FROM ocr_indexed_assets WHERE source_id = ?
           ORDER BY (chunk_count > 0) DESC, indexed_at DESC, model_id LIMIT 1""", (source_id,),
    ).fetchone()
    return row[0] if row else DEFAULT_MODEL_ID


def index_status(
    connection: sqlite3.Connection, source_id: int | None, index_db: str | Path,
) -> dict[str, Any]:
    candidates = _candidates(connection, source_id) if source_id is not None else {}
    model_id = DEFAULT_MODEL_ID
    indexed = chunks = 0
    if candidates and Path(index_db).expanduser().is_file():
        with closing(_readonly(index_db)) as index:
            index.execute("BEGIN")
            if index.execute("SELECT 1 FROM sqlite_master WHERE name = 'ocr_indexed_assets'").fetchone():
                models: dict[str, list[int]] = {}
                for sha, model, count in index.execute(
                    """SELECT sha256, model_id, chunk_count FROM ocr_indexed_assets
                       WHERE source_id = ? ORDER BY indexed_at DESC, model_id""", (source_id,),
                ):
                    if sha in candidates:
                        totals = models.setdefault(model, [0, 0])
                        totals[0] += 1
                        totals[1] += count
                if models:
                    model_id = next((model for model, totals in models.items() if totals[1]), next(iter(models)))
                    indexed, chunks = models[model_id]
    return {
        "indexedCount": indexed, "candidateCount": len(candidates), "chunkCount": chunks,
        "modelId": model_id, "ready": chunks > 0,
    }


def index_work_plan(connection, source_id, index_path, *, force=False):
    candidates = _candidates(connection, source_id)
    applicable = semantic_index.total_assets(connection, source_id)
    source_root = connection.execute("SELECT linux_root FROM sources WHERE id=?", (source_id,)).fetchone()[0]
    indexed = 0
    unavailable = 0
    existing = {}
    if candidates and Path(index_path).expanduser().is_file():
        with closing(_readonly(index_path)) as index:
            columns = {row[1] for row in index.execute("PRAGMA table_info(ocr_indexed_assets)")}
            if columns:
                artifact = "artifact_id" if "artifact_id" in columns else "NULL"
                existing = {sha: (mtime, artifact_id) for sha, mtime, artifact_id in index.execute(f"""
                    SELECT sha256, sidecar_mtime_ns, {artifact} FROM ocr_indexed_assets
                    WHERE source_id=? AND model_id=?
                """, (source_id, DEFAULT_MODEL_ID))}
    sidecar_root = Path(f"{source_root}.ocr").resolve()
    for sha, (relative, artifact) in candidates.items():
        if not force and artifact and existing.get(sha, (None, None))[1] == artifact:
            indexed += 1
            continue
        try:
            sidecar = (sidecar_root / relative.replace("\\", "/")).resolve()
            if not sidecar.is_relative_to(sidecar_root):
                raise ValueError("文字识别产物路径无效")
            mtime = sidecar.stat().st_mtime_ns
        except (OSError, ValueError):
            unavailable += 1
            continue
        if not force and not artifact and existing.get(sha) == (mtime, None):
            indexed += 1
    pending = len(candidates) - unavailable - indexed
    state = ("no_applicable_content" if not applicable else "pending" if pending else
             "missing_ocr" if not candidates or unavailable else "fully_indexed")
    return {"ocrState": state, "ocrResultCount": len(candidates), "ocrUnavailableCount": unavailable,
            "ocrIndexedCount": indexed, "applicableCount": applicable, "pendingCount": pending}



def _index_terms(text: str) -> str:
    return " ".join(term.encode().hex() for term in lexical_tokens(text))


def _write_asset(
    index: sqlite3.Connection, source_id: int, sha: str, mtime: int, model_id: str,
    chunks: list[dict[str, Any]], vectors: Sequence[Sequence[float]], artifact_id: str | None = None,
) -> None:
    params = (source_id, sha)
    for chunk_index, (chunk, vector) in enumerate(zip(chunks, vectors, strict=True)):
        row = index.execute(
            """INSERT INTO ocr_chunks
               (source_id, sha256, chunk_index, line_start, line_end, bbox_json, text, vector_f16)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (*params, chunk_index, chunk["lineStart"], chunk["lineEnd"], json.dumps(chunk["bbox"]),
             chunk["text"], semantic_index.pack_vector_f16(semantic_index.normalize_vector(vector))),
        )
        index.execute("INSERT INTO ocr_lexical(rowid, terms) VALUES (?, ?)", (row.lastrowid, _index_terms(chunk["text"])))
    index.execute(
        """INSERT OR REPLACE INTO ocr_indexed_assets
           (source_id, sha256, sidecar_mtime_ns, model_id, chunk_count, indexed_at, artifact_id)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (*params, mtime, model_id, len(chunks), datetime.now(timezone.utc).isoformat(), artifact_id),
    )


def initialize_index(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    os.close(os.open(path, os.O_RDWR | os.O_CREAT, 0o600))
    with closing(sqlite3.connect(path)) as index:
        index.execute("PRAGMA journal_mode=WAL")
        index.executescript(_INDEX_SCHEMA)
        if "artifact_id" not in {row[1] for row in index.execute("PRAGMA table_info(ocr_indexed_assets)")}:
            index.execute("ALTER TABLE ocr_indexed_assets ADD COLUMN artifact_id TEXT")


def _sidecar_path(root, relative):
    path = (root / relative.replace(chr(92), "/")).resolve()
    if not path.is_relative_to(root):
        raise ValueError("无效的文字识别文件路径")
    return path


def stage_index_sidecars(catalog_snapshot, index_snapshot, directory, command, source_id, scope):
    source_identity = command[command.index("--source-identity") + 1]
    model_id = command[command.index("--model-id") + 1] if "--model-id" in command else DEFAULT_MODEL_ID
    limit = int(command[command.index("--limit") + 1]) if "--limit" in command else 0
    with closing(worker_connection(catalog_snapshot, readonly=True)) as catalog_db:
        if scope:
            restrict(catalog_db, source_id, scope)
        source_id, root = catalog_db.execute(
            "SELECT id, linux_root FROM sources WHERE identity=?", (source_identity,)
        ).fetchone()
        candidates = _candidates(catalog_db, source_id)
    source = Path(f"{root}.ocr").resolve()
    with closing(_readonly(index_snapshot)) as index:
        existing = _existing(index, source_id, model_id)
    copied = 0
    for sha, (relative, artifact) in candidates.items():
        if limit and copied >= limit:
            break
        if "--force" not in command and artifact and existing.get(sha, (None, None))[1] == artifact:
            continue
        try:
            path = _sidecar_path(source, relative)
            mtime = path.stat().st_mtime_ns
            unchanged = "--force" not in command and not artifact and existing.get(sha) == (mtime, None)
            target = _sidecar_path(directory, relative)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)
            copied += int(not unchanged)
        except (FileNotFoundError, ValueError):
            continue


def _existing(index, source_id, model_id):
    return {
        sha: (mtime, artifact_id)
        for sha, mtime, artifact_id in index.execute(
            "SELECT sha256, sidecar_mtime_ns, artifact_id FROM ocr_indexed_assets WHERE source_id=? AND model_id=?",
            (source_id, model_id),
        )
    }


def build_index(
    database: str | Path, source_identity: str, index_db: str | Path, *,
    model_id: str = DEFAULT_MODEL_ID, limit: int = 0, batch_size: int = 16,
    performance_tier: str = "balanced", force: bool = False,
    encoder_factory: Callable[[str], Any] = Qwen3EmbeddingEncoder,
    should_stop: Callable[[], bool] = lambda: False,
    worker_run: Path | None = None,
) -> dict[str, int]:
    if limit < 0 or batch_size < 1:
        raise ValueError("处理数量不能为负，批次大小必须大于零")
    if worker_run is None:
        with TemporaryDirectory(prefix="image-library-ocr-") as directory:
            handoff = WorkerHandoff(database, Path(directory) / "run", index_database=index_db)
            command, _ = handoff.prepare([
                "--database", str(database), "--index-db", str(index_db), "--source-identity", source_identity,
                "--model-id", model_id, "--limit", str(limit), *(["--force"] if force else []),
            ], {})
            catalog_snapshot = command[command.index("--database") + 1]
            index_snapshot = command[command.index("--index-db") + 1]
            with handoff.collecting():
                return build_index(
                    catalog_snapshot, source_identity, index_snapshot, model_id=model_id, limit=limit,
                    batch_size=batch_size, performance_tier=performance_tier, force=force,
                    encoder_factory=encoder_factory, should_stop=should_stop, worker_run=handoff.directory,
                )
    pace = {"balanced": 0.03, "full": 0, "quiet": 0.08}[performance_tier]
    with closing(worker_connection(database, readonly=True)) as catalog_db:
        catalog_db.execute("BEGIN")
        source = catalog_db.execute("SELECT id, linux_root FROM sources WHERE identity = ?", (source_identity,)).fetchone()
        if source is None:
            raise ValueError("图片库尚未建立目录索引")
        source_id, source_root = source
        candidates = _candidates(catalog_db, source_id)
    sidecar_root = worker_run / "ocr-input"
    stats = {"indexed": 0, "skipped": 0, "failed": 0}
    identity = {"analysis_kind": ANALYSIS_KIND, "task": TASK, "model_id": model_id}
    with closing(_readonly(index_db)) as index, ResultBatches(
        index, worker_run, ("ocr_indexed_assets", "ocr_chunks", "ocr_lexical")
    ) as results:
        existing = _existing(index, source_id, model_id)
        pending = []
        for sha, (relative, artifact_id) in candidates.items():
            if should_stop():
                break
            if limit and len(pending) >= limit:
                break
            if not force and artifact_id and existing.get(sha, (None, None))[1] == artifact_id:
                stats["skipped"] += 1
                continue
            try:
                sidecar = (sidecar_root / relative.replace("\\", "/")).resolve()
                if not sidecar.is_relative_to(sidecar_root):
                    raise ValueError("无效的文字识别文件路径")
                mtime = sidecar.stat().st_mtime_ns
            except (OSError, ValueError):
                stats["failed"] += 1
                continue
            if not force and not artifact_id and existing.get(sha) == (mtime, None):
                stats["skipped"] += 1
                continue
            pending.append((sha, sidecar, mtime, artifact_id))
        total = len(pending)
        print(f"文字索引：待处理 {total} 张，跳过 {stats['skipped']} 张，缺少识别结果 {stats['failed']} 张", flush=True)
        encoder = None
        current = 0
        # Bound the number of images held while embedding their chunks.
        asset_batch_size = min(batch_size, 50)
        for start in range(0, total, asset_batch_size):
            if should_stop():
                break
            assets = []
            started = time.monotonic()
            for sha, sidecar, mtime, artifact_id in pending[start:start + asset_batch_size]:
                try:
                    chunks = build_ocr_chunks(load_sidecar_lines(sidecar, expected_sha=sha))
                    if sidecar.stat().st_mtime_ns != mtime:
                        raise ValueError("文字识别文件已更新")
                    assets.append((sha, mtime, chunks, artifact_id))
                except (OSError, ValueError):
                    assets.append((sha, mtime, None, artifact_id))
            texts = [chunk["text"] for _, _, chunks, _ in assets if chunks for chunk in chunks]
            vectors = []
            if texts:
                if encoder is None:
                    load_started = time.monotonic()
                    timing_events.stage(**identity, stage="load", state="start")
                    encoder = encoder_factory(model_id)
                    load_seconds = time.monotonic() - load_started
                    timing_events.stage(**identity, stage="load", state="end", seconds=load_seconds)
                    started += load_seconds
                for offset in range(0, len(texts), batch_size):
                    if should_stop():
                        break
                    vectors.extend(encoder.encode_documents(texts[offset:offset + batch_size], batch_size))
            if should_stop():
                break
            if len(vectors) != len(texts):
                raise ValueError("文字索引生成的结果数量不符")
            offset = 0
            for sha, mtime, chunks, artifact_id in assets:
                if chunks is not None:
                    end = offset + len(chunks)
                    with results.writing():
                        _write_asset(results.db, source_id, sha, mtime, model_id, chunks, vectors[offset:end], artifact_id)
                    offset = end
                else:
                    results.item()
            for sha, _, chunks, _ in assets:
                current += 1
                if chunks is None:
                    status, error = "failed", "sidecar_unavailable"
                    stats["failed"] += 1
                else:
                    status, error = "succeeded", ""
                    stats["indexed"] += 1
                timing_events.item(**identity, status=status, seconds=(time.monotonic() - started) / len(assets),
                                   index=current, total=total, error_code=error, sha256=sha)
                if current % 50 == 0 or current == total:
                    print(f"[{current}/{total}] 已建索引 {stats['indexed']} 张，未能读取 {stats['failed']} 张", flush=True)
            if pace and current < total and not should_stop():
                time.sleep(pace)
        if should_stop():
            results.close(publish=False)
    return stats


def _query_terms(query: str) -> set[str]:
    terms = set(lexical_tokens(query))
    # Shared individual characters are poor evidence for multi-character queries.
    substantive = {term for term in terms if len(term) > 1 or not _CJK_RE.fullmatch(term)}
    return substantive or terms


def search_ocr_index(
    index_db: str | Path, source_id: int, query: str, *,
    query_vector: Sequence[float] | None = None, limit: int = 80,
    allowed_shas: Set[str] | None = None, model_id: str | None = None,
) -> tuple[list[tuple[str, float]], list[tuple[str, float]], dict[str, dict]]:
    """Search each channel independently and return only coordinate metadata."""
    if limit <= 0 or not Path(index_db).expanduser().is_file():
        return [], [], {}
    lexical: dict[str, tuple[float, int]] = {}
    dense: dict[str, tuple[float, int]] = {}
    verified: set[str] = set()
    terms = sorted(_query_terms(query), key=lambda term: (not term.startswith("id:"), -len(term), term))[:16]
    query_ids = exact_ids(query)
    with closing(_readonly(index_db)) as index:
        index.execute("BEGIN")
        if not index.execute("SELECT 1 FROM sqlite_master WHERE name = 'ocr_indexed_assets'").fetchone():
            return [], [], {}
        model_id = model_id or _latest_model(index, source_id)
        if terms:
            expression = " OR ".join(term.encode().hex() for term in terms)
            rows = index.execute(
                """SELECT c.sha256, c.id, c.text, -bm25(ocr_lexical)
                   FROM ocr_lexical JOIN ocr_chunks c ON c.id = ocr_lexical.rowid
                   JOIN ocr_indexed_assets a ON a.source_id = c.source_id AND a.sha256 = c.sha256
                   WHERE ocr_lexical MATCH ? AND c.source_id = ? AND a.model_id = ?""",
                (expression, source_id, model_id),
            )
            search_terms = set(terms)
            for sha, chunk_id, chunk_text, score in rows:
                if allowed_shas is not None and sha not in allowed_shas:
                    continue
                matched_ids = query_ids & exact_ids(chunk_text) if query_ids else set()
                coverage = len(search_terms.intersection(lexical_tokens(chunk_text))) / len(search_terms)
                if matched_ids:
                    verified.add(sha)
                    score += 8.0 * len(matched_ids)
                elif coverage < 0.40:
                    continue
                # Keep common but complete matches eligible even when BM25
                # assigns near-zero IDF to terms shared by most screenshots.
                score = max(score, 0.2 * coverage)
                if sha not in lexical or score > lexical[sha][0]:
                    lexical[sha] = (score, chunk_id)
        if query_vector is not None and len(query_vector) and model_id:
            import numpy as np
            db_path = next(path for _, name, path in index.execute("PRAGMA database_list") if name == "main")
            cache_key = (db_path, source_id, model_id)
            with _VECTOR_MATRIX_LOCK:
                sig = index.execute(
                    """SELECT COUNT(*), MAX(c.id), MAX(a.indexed_at) FROM ocr_chunks c
                       JOIN ocr_indexed_assets a ON a.source_id = c.source_id AND a.sha256 = c.sha256
                       WHERE c.source_id = ? AND a.model_id = ?""",
                    (source_id, model_id),
                ).fetchone()
                cached = _VECTOR_MATRIX_CACHE.get(cache_key)
                if cached is not None and cached[0] == sig:
                    matrices = cached[1]
                else:
                    rows = index.execute(
                        """SELECT c.sha256, c.id, c.vector_f16 FROM ocr_chunks c
                           JOIN ocr_indexed_assets a ON a.source_id = c.source_id AND a.sha256 = c.sha256
                           WHERE c.source_id = ? AND a.model_id = ?
                           ORDER BY c.sha256, c.chunk_index""",
                        (source_id, model_id),
                    )
                    matrices = semantic_index._normalized_matrices(
                        ((sha, int(chunk_id)), blob, len(blob) // 2) for sha, chunk_id, blob in rows
                    )
                    _VECTOR_MATRIX_CACHE[cache_key] = (sig, matrices)
            entry = matrices.get(len(query_vector))
            if entry is not None:
                matrix, keys = entry
                q = np.asarray(semantic_index.normalize_vector(query_vector), dtype=np.float32)
                scores = matrix @ q
                for idx, (sha, chunk_id) in enumerate(keys):
                    if allowed_shas is not None and sha not in allowed_shas:
                        continue
                    score = float(scores[idx])
                    if math.isfinite(score):
                        previous = dense.get(sha)
                        if previous is None or score > previous[0]:
                            dense[sha] = (score, chunk_id)

        def rank(scores: dict[str, tuple[float, int]]) -> list[tuple[str, float]]:
            return [(sha, score) for sha, (score, _) in sorted(
                scores.items(), key=lambda item: (-item[1][0], item[0]),
            )[:limit]]

        lexical_hits, dense_hits = rank(lexical), rank(dense)
        selected = {sha: dense[sha][1] for sha, _ in dense_hits}
        selected.update({sha: lexical[sha][1] for sha, _ in lexical_hits})
        snippets = {}
        # Keep arbitrary helper limits below SQLite's parameter ceiling.
        ids = list(selected.values())
        for start in range(0, len(ids), 500):
            batch_ids = ids[start:start + 500]
            placeholders = ",".join("?" for _ in batch_ids)
            for sha, chunk_index, line_start, line_end, bbox in index.execute(
                f"""SELECT sha256, chunk_index, line_start, line_end, bbox_json
                    FROM ocr_chunks WHERE id IN ({placeholders})""", batch_ids,
            ):
                snippets[sha] = {"chunkIndex": chunk_index, "lineStart": line_start,
                                 "lineEnd": line_end, "bbox": json.loads(bbox), "exactId": sha in verified}
    return lexical_hits, dense_hits, snippets


def _text_worker(model_id: str) -> int:
    encoder = None
    for line in sys.stdin:
        try:
            query = json.loads(line)
            if encoder is None:
                encoder = Qwen3EmbeddingEncoder(model_id)
            response = {"vector": encoder.encode_queries([query], 1)[0]}
        except Exception:
            response = {"error": "截图文字搜索暂不可用"}
        print(json.dumps(response), flush=True)
    return 0


def main() -> int:
    if len(sys.argv) == 3 and sys.argv[1] == "_text-worker":
        return _text_worker(sys.argv[2])
    parser = argparse.ArgumentParser(description="为截图文字建立本地搜索索引")
    parser.add_argument("--database", required=True)
    parser.add_argument("--source-identity", required=True)
    parser.add_argument("--index-db", required=True)
    parser.add_argument("--worker-run", required=True, type=Path)
    parser.add_argument("--model-id", default=DEFAULT_MODEL_ID)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--batch-size", type=int, default=16)
    parser.add_argument("--performance-tier", choices=("balanced", "full", "quiet"), default="balanced")
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    stop = threading.Event()

    def request_stop(signum: int, frame: Any) -> None:
        stop.set()

    signal.signal(signal.SIGINT, request_stop)
    signal.signal(signal.SIGTERM, request_stop)
    identity = {"analysis_kind": ANALYSIS_KIND, "task": TASK, "model_id": args.model_id}
    started = time.monotonic()
    status = "failed"
    try:
        stats = build_index(args.database, args.source_identity, args.index_db, model_id=args.model_id,
                            limit=args.limit, batch_size=args.batch_size, performance_tier=args.performance_tier,
                            force=args.force, should_stop=stop.is_set, worker_run=args.worker_run)
        status = "stopped" if stop.is_set() else "succeeded"
        ending = "已停止" if stop.is_set() else "已完成"
        print(f"{ending}：新建 {stats['indexed']} 张，跳过 {stats['skipped']} 张，"
              f"未能读取 {stats['failed']} 张", flush=True)
        return 130 if stop.is_set() else 0
    except BlockingIOError:
        print("已有文字索引任务正在运行", file=sys.stderr, flush=True)
        return 1
    finally:
        timing_events.run(**identity, status=status, total_seconds=time.monotonic() - started)


if __name__ == "__main__":
    raise SystemExit(main())
