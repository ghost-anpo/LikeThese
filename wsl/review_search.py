from __future__ import annotations

import hashlib
import json
import math
import re
import catalog
import clipstral_index
import multimodel_insights
import ocr_semantic_index
import query_planner
import semantic_index
from contextlib import closing
from typing import Any


class ReviewSearch:
    def semantic_status(self) -> dict[str, Any]:
        model_id = clipstral_index.MODEL_ID
        count = total = 0
        with closing(self.store.connect_readonly()) as connection:
            source_id = self.store.find_source_id(connection)
            ocr_status = ocr_semantic_index.index_status(connection, source_id, self.ocr_index_path or ocr_semantic_index.DEFAULT_INDEX_DB)
            clipstral_status = clipstral_index.clipstral_status(connection, source_id)
            if source_id is not None:
                count = semantic_index.indexed_count(connection, source_id, model_id)
                total = semantic_index.total_assets(connection, source_id)
        return {
            "ready": bool(ocr_status["ready"] or clipstral_status["ready"]),
            "indexedCount": count, "totalAssets": total,
            "modelId": model_id, "ocrIndex": ocr_status,
            "clipstralStatus": clipstral_status,
        }

    def collection_vector(self, cid, text):
        model = clipstral_index.MODEL_ID
        path = self.store.database_path.parent / "collection-queries" / f"{int(cid)}.json"
        key = hashlib.sha256(json.dumps([model, text]).encode()).hexdigest()
        try:
            cached = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(cached, dict) and cached.get("key") == key and cached.get("vector"):
                return cached["vector"]
        except (OSError, ValueError):
            pass
        vector = self.clipstral_encoder.encode(text, model)
        try:
            catalog.write_json_atomic(path, {"key": key, "vector": vector})
        except OSError:
            pass
        return vector

    def semantic_search(
        self, query: str, limit: int, min_score: float, *, category: str = "",
        year: str = "", has_note: bool = False, privacy: str = "",
        collection: bool = False, person_id: str = "", space: str = "all",
        gallery_shas: set[str] | None = None, collection_id=None, ids_only=False,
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
        model_id = clipstral_index.MODEL_ID
        with closing(self.store.connect_readonly()) as connection:
            source_id = self.store.find_source_id(connection)
            clipstral_count = semantic_index.indexed_count(connection, source_id, clipstral_index.MODEL_ID) if source_id is not None else 0
            index_db = self.store.ocr_index_path or ocr_semantic_index.DEFAULT_INDEX_DB
            if collection and ids_only:
                ocr_status = {"ready": ocr_semantic_index.has_searchable_text(connection, source_id, index_db)}
            else:
                ocr_status = ocr_semantic_index.index_status(connection, source_id, index_db)
            parsed = query_planner.parse_natural_query(query, connection, source_id) if source_id is not None else {"rawQuery": query, "softQuery": query, "constraints": {}}
        use_ocr = ocr_status["ready"] and not collection
        response = {"ready": False, "indexedCount": clipstral_count, "query": query, "modelId": model_id,
                    "parsedQuery": parsed, "ocrIndex": ocr_status, "clipstralIndexedCount": clipstral_count, "items": []}
        if not ocr_status["ready"] and not clipstral_count:
            return response
        constraints = parsed.get("constraints") or {}
        eff_year = year or constraints.get("year") or ""
        eff_loc = constraints.get("location") or ""
        if person_id and not re.fullmatch(r"[0-9]{1,18}", person_id):
            raise ValueError("人物编号无效")
        eff_person = person_id or constraints.get("personId") or ""
        eff_app = constraints.get("sourceApp") or ""
        soft_query = parsed.get("softQuery") or ""
        ocr_vector = None
        clipstral_vector = None
        if soft_query and clipstral_count:
            try:
                clipstral_vector = (self.collection_vector(collection_id, soft_query) if collection_id
                                    else self.clipstral_encoder.encode(soft_query, model_id))
            except Exception:
                pass
        if soft_query and clipstral_vector is None and not ocr_status["ready"]:
            return dict(response, error="画面搜索暂不可用")
        if soft_query and use_ocr:
            try:
                ocr_vector = self.ocr_encoder.encode(soft_query, ocr_status["modelId"])
            except Exception:
                pass  # The sidecar can still answer lexical queries.
        with closing(self.store.connect_readonly()) as connection:
            connection.execute("BEGIN")
            filters = {"category": category, "year": eff_year, "has_note": has_note, "privacy": privacy, "space": space}
            # Saved albums intersect both indexes with the already scoped gallery below.
            if collection and gallery_shas is not None:
                filters["space"] = "all"
            image_shas = semantic_index.searchable_image_shas(
                connection, source_id, **filters,
            ) if ocr_status["ready"] else set()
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
            clipstral_rank = [sha for sha, _ in semantic_index.rank_cached_embeddings(
                connection, source_id, clipstral_index.MODEL_ID, clipstral_vector,
                allowed_shas=allowed_shas & clipstral_shas, limit=candidate_limit, min_score=min_score,
            )] if clipstral_vector is not None else []
            match_sources: dict[str, str] = {}
            matches: list[tuple[str, float]] = []
            if use_ocr:
                lexical, dense, metadata = ocr_semantic_index.search_ocr_index(
                    index_db, source_id, soft_query, query_vector=ocr_vector, limit=candidate_limit,
                    allowed_shas=allowed_shas & image_shas, model_id=ocr_status["modelId"],
                )
                matches = ocr_semantic_index.fuse_ocr_and_visual(
                    lexical, dense, query=soft_query, limit=top_limit,
                    exact_matches={sha for sha, value in metadata.items() if value["exactId"]},
                    match_sources=match_sources, clipstral_rank=clipstral_rank,
                )
                if len(matches) == top_limit:
                    items = self.store.semantic_cards(connection, source_id, matches, match_sources)
                    return dict(response, ready=True, items=items)

            # Keep tag and note matches available without giving them votes in OCR fusion.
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
                {"clipstral": clipstral_rank if not use_ocr else [],
                 "wd": wd_rank, "ocr": ocr_rank, "note": note_rank},
                weights={"clipstral": 1.25,
                         "wd": 0.80, "ocr": 0.90, "note": 0.60},
                limit=top_limit,
            )
            fallback_scale = matches[-1][1] * 0.99 if matches else 1.0
            for sha, score, reasons in fused_rrf:
                if sha not in match_sources:
                    matches.append((sha, score * fallback_scale))
                    match_sources[sha] = "高清画面" if "clipstral" in reasons else {
                        "wd": "标签匹配", "ocr": "文字匹配", "note": "备注匹配",
                    }[reasons[0]]
            if ids_only:
                items = [{"sha256": sha} for sha, _ in matches[:top_limit]]
            else:
                items = self.store.semantic_cards(connection, source_id, matches[:top_limit], match_sources)
        return dict(response, ready=True, items=items)
