from __future__ import annotations

import json
import math
import queue
import signal
import sqlite3
import catalog
import multimodel_insights
from contextlib import closing
from typing import Any
from pattern_templates import threshold_value
from catalog import utc_now
from review_common import (
    SHA256_RE,
    FAST_CONFIRM_LIMIT,
    OPEN_REVIEW_EXISTS_SQL,
    ORGANIZATION_SCOPES,
    pattern_conditions,
)


class ReviewOrganization:
    def list_organization(
        self, scope: str = "all", status: str = "", category: str = "",
        search: str = "", sort: str = "recent", limit: int = 60, offset: int = 0,
        classification: str = "", hide_unanalyzed: bool = False,
        date_source: str = "metadata", date_year: str = "", date_month: str = "",
        date_day: str = "", date_unknown: bool = False,
        space: str = "all",
    ) -> dict[str, Any]:
        """Read the unified main-category / work-status projection for the console."""
        if scope not in ORGANIZATION_SCOPES:
            raise ValueError("未知整理范围")
        connection = self.connect()
        try:
            connection.execute("BEGIN")
            source_id = self.source_id(connection)
            result = catalog.query_organization(
                connection, source_id, scope=scope, status=status, category=category,
                search=search, sort=sort, limit=limit, offset=offset,
                classification=classification, hide_unanalyzed=hide_unanalyzed,
                date_source=date_source, date_year=date_year, date_month=date_month,
                date_day=date_day, date_unknown=date_unknown, space=space,
            )
            result["cards"] = catalog.organization_counts(connection, source_id, scope, classification, space=space)["categories"]
            return result
        finally:
            connection.close()

    def organization_counts(
        self, scope: str = "all", classification: str = "", *, space: str = "all", visual_rating: bool = False, patterns=None,
    ) -> dict[str, Any]:
        if scope not in ORGANIZATION_SCOPES:
            raise ValueError("未知整理范围")
        if classification and classification not in catalog.CLASSIFICATION_SCOPES:
            raise ValueError("未知分类范围")
        connection = self.connect()
        try:
            connection.execute("BEGIN")
            source_id = self.source_id(connection)
            visible = None
            if patterns and visual_rating and not self.sub_scope and space in ("safe", "mild", "private"):
                visible = patterns.current_members(connection, source_id, space, include_archived=True)
            return catalog.organization_counts(
                connection, source_id, scope, classification, space=space, visual_rating=visual_rating, visible_hashes=visible,
            )
        finally:
            connection.close()

    @staticmethod
    def _smart_collection(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"], "name": row["name"], "queryText": row["query_text"],
            "patternMode": row["pattern_mode"], "patternType": row["pattern_type"],
            "minScore": row["min_score"], "createdAt": row["created_at"],
            "updatedAt": row["updated_at"],
        }

    def list_smart_collections(self) -> dict[str, Any]:
        with closing(self.connect_readonly()) as connection:
            connection.execute("BEGIN")
            scope = (self.find_source_id(connection), self.sub_scope)
            rows = connection.execute(
                "SELECT * FROM smart_collections WHERE source_id = ? AND sub_scope = ? ORDER BY id", scope)
            entries = {row["id"]: self._smart_collection(row) for row in rows}
            terms = connection.execute("""SELECT t.collection_id,t.template_id,t.excluded,t.threshold
                FROM collection_terms t JOIN smart_collections c ON c.id=t.collection_id
                WHERE c.source_id=? AND c.sub_scope=? ORDER BY t.collection_id,t.position""", scope)
            for cid, tid, excluded, threshold in terms:
                entry = entries[cid]
                if "combination" not in entry:
                    entry["combination"] = dict(pattern=str(tid), patternMode=entry["patternMode"],
                        type=entry["patternType"], patternThreshold="" if threshold is None else str(threshold),
                        withinPattern="", excludePattern="")
                else:
                    draft = entry["combination"]
                    field = "excludePattern" if excluded else "withinPattern"
                    draft[field] = ",".join(filter(None, (draft[field], str(tid))))
            return {"collections": list(entries.values())}

    def get_smart_collection(self, collection_id: str) -> dict[str, Any] | None:
        with closing(self.connect_readonly()) as connection:
            row = connection.execute(
                "SELECT * FROM smart_collections WHERE source_id = ? AND sub_scope = ? AND id = ?",
                (self.find_source_id(connection), self.sub_scope, collection_id),
            ).fetchone()
            return self._smart_collection(row) if row is not None else None

    def save_smart_collection(self, body: dict[str, Any]) -> dict[str, Any]:
        name = body.get("name")
        rule = body.get("combination")
        query = body.get("queryText")
        min_score = body.get("minScore", 0.08)
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 48:
            raise ValueError("name must contain 1 to 48 characters")
        if rule is None and (not isinstance(query, str) or not 1 <= len(query.strip()) <= 200):
            raise ValueError("queryText must contain 1 to 200 characters")
        if type(min_score) not in (int, float) or (
            isinstance(min_score, float) and not math.isfinite(min_score)
        ):
            raise ValueError("minScore must be a finite number")
        name = name.strip()
        now = utc_now()
        with closing(self.connect()) as connection, connection:
            source_id = self.source_id(connection)
            connection.execute("BEGIN IMMEDIATE")
            if rule is not None:
                if not isinstance(rule, dict):
                    raise ValueError("组合条件无效")
                conditions, mode, excluded = pattern_conditions(lambda key: str(rule.get(key, "")))
                kind = rule.get("type", "")
                if not conditions or kind not in ("", "photo", "artwork", "screenshot", "video", "no-screenshot"):
                    raise ValueError("组合条件无效")
                terms = [(i, 0, threshold_value(t) if t is not None else None) for i, t in conditions]
                terms.extend((i, 1, None) for i in excluded)
                ids = {t[0] for t in terms}
                available = {r[0] for r in connection.execute(
                    "SELECT id FROM pattern_templates WHERE source_id=?", (source_id,))}
                if len(ids) != len(terms) or not ids <= available:
                    raise ValueError("相册重复或已不存在")
                try:
                    cid = connection.execute("""INSERT INTO smart_collections(
                        source_id,sub_scope,name,query_text,pattern_mode,pattern_type,created_at,updated_at)
                        VALUES(?,?,?,'',?,?,?,?)""", (source_id, self.sub_scope, name, mode, kind, now, now)).lastrowid
                except sqlite3.IntegrityError as error:
                    raise ValueError("智能相册名称已存在，请换个名字") from error
                connection.executemany("""INSERT INTO collection_terms
                    (collection_id,position,template_id,excluded,threshold) VALUES(?,?,?,?,?)""",
                    [(cid, pos, *term) for pos, term in enumerate(terms)])
                row = connection.execute("SELECT * FROM smart_collections WHERE id=?", (cid,)).fetchone()
                return {"collection": self._smart_collection(row)}
            try:
                connection.execute(
                    """INSERT INTO smart_collections(source_id, sub_scope, name, query_text, min_score, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    (source_id, self.sub_scope, name, query.strip(), min(max(min_score, 0.0), 0.9), now, now),
                )
            except sqlite3.IntegrityError as error:
                raise ValueError("智能相册名称已存在，请换个名字") from error
            row = connection.execute(
                "SELECT * FROM smart_collections WHERE source_id = ? AND sub_scope = ? AND name = ?", (source_id, self.sub_scope, name),
            ).fetchone()
            return {"collection": self._smart_collection(row)}

    def correct_collection(self, cid: int, body: dict[str, Any]) -> dict[str, int]:
        mode, ids = body.get("mode"), body.get("sha256s")
        if mode not in ("include", "exclude", "auto") or not isinstance(ids, list) or not ids:
            raise ValueError("请选择图片和纠错方式")
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            source = self.source_id(db)
            if not db.execute("SELECT 1 FROM smart_collections WHERE id=? AND source_id=? AND sub_scope=?",
                              (cid, source, self.sub_scope)).fetchone():
                raise ValueError("找不到这个智能相册")
            allowed = {r[0] for r in db.execute("""SELECT sha256 FROM assets
                WHERE source_id=? AND state='active' AND sha256 IN (SELECT value FROM json_each(?))""",
                (source, json.dumps(ids)))}
            if not allowed or allowed != set(ids):
                raise ValueError("部分图片已不在当前图库，请重新选择")
            if mode == "auto":
                db.executemany("DELETE FROM collection_overrides WHERE collection_id=? AND sha256=?",
                               ((cid, sha) for sha in allowed))
            else:
                db.executemany("""INSERT INTO collection_overrides VALUES(?,?,?)
                    ON CONFLICT(collection_id,sha256) DO UPDATE SET included=excluded.included""",
                    ((cid, sha, int(mode == "include")) for sha in allowed))
        return {"updated": len(allowed)}

    def corrections(self, cid: int) -> tuple[set[str], set[str]]:
        with closing(self.connect_readonly()) as db:
            added, removed = set(), set()
            for sha, included in db.execute("""SELECT sha256,included FROM collection_overrides o
                JOIN smart_collections c ON c.id=o.collection_id
                WHERE c.id=? AND c.source_id=? AND c.sub_scope=?""",
                (cid, self.find_source_id(db), self.sub_scope)):
                (added if included else removed).add(sha)
            return added, removed

    def delete_smart_collection(self, collection_id: str) -> dict[str, Any]:
        with closing(self.connect()) as connection, connection:
            result = connection.execute(
                "DELETE FROM smart_collections WHERE source_id = ? AND sub_scope = ? AND id = ?",
                (self.find_source_id(connection), self.sub_scope, collection_id),
            )
            return {"deleted": result.rowcount > 0}

    def save_organization_decisions(
        self, sha256_values: Any, action: str, category: Any = None,
    ) -> dict[str, Any]:
        """Apply one atomic main-category / work-status decision with undo history."""
        if action not in catalog.ORGANIZATION_ACTIONS or not isinstance(sha256_values, list):
            raise ValueError("无效的整理请求")
        unique_sha256 = list(dict.fromkeys(str(value) for value in sha256_values))
        if not unique_sha256 or len(unique_sha256) > 200:
            raise ValueError("每次必须选择 1–200 张图片")
        if any(not SHA256_RE.fullmatch(value) for value in unique_sha256):
            raise ValueError("整理请求包含无效 SHA-256")
        selected_category: str | None = None
        if action == "categorize_complete":
            selected_category = str(category or "")
            if selected_category not in catalog.MAIN_CATEGORIES:
                raise ValueError("请选择有效的大类")
        elif category not in (None, ""):
            raise ValueError("该操作不接受大类参数")
        connection = self.connect()
        try:
            # Lock before reading state so history reflects the preceding committed action.
            connection.execute("BEGIN IMMEDIATE")
            source_id = self.source_id(connection)
            current = catalog.query_organization(
                connection, source_id, scope="all", sha256s=unique_sha256,
            )
            by_sha = {item["sha256"]: item for item in current["items"]}
            missing = [value for value in unique_sha256 if value not in by_sha]
            if missing:
                raise ValueError("所选内容不在当前图片库")
            if action == "complete":
                blocked = [
                    value for value in unique_sha256
                    if not by_sha[value]["hasSuggestion"]
                ]
                if blocked:
                    raise ValueError("所选内容尚无有效分类建议，请先选择大类并完成")
            now = utc_now()
            history_ids: dict[str, int] = {}
            for sha256 in unique_sha256:
                item = by_sha[sha256]
                before_row = connection.execute(
                    "SELECT * FROM organization_state WHERE source_id = ? AND sha256 = ?",
                    (source_id, sha256),
                ).fetchone()
                before = dict(before_row) if before_row else None
                manual_category = item["manualCategory"] or None
                if before:
                    base_basis = before.get("basis")
                else:
                    base_basis = None
                if action == "categorize_complete":
                    new_category = selected_category
                    new_status = "done"
                    basis = "manual"
                elif action == "complete":
                    new_category = manual_category or item["category"]
                    new_status = "done"
                    basis = "manual" if manual_category else "accepted_model"
                elif action == "defer":
                    new_category = manual_category
                    new_status = "deferred"
                    basis = base_basis if manual_category else None
                else:
                    new_category = manual_category
                    new_status = "pending"
                    basis = base_basis if manual_category else None
                history_ids[sha256] = self._write_organization_decision(
                    connection, source_id, sha256, action, new_category, new_status, basis, now, before,
                )
            connection.commit()
            return {
                "action": action, "updated": len(unique_sha256),
                "category": selected_category, "updatedAt": now, "historyIds": history_ids,
            }
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    @staticmethod
    def _write_organization_decision(
        connection: sqlite3.Connection, source_id: int, sha256: str, action: str,
        new_category: str | None, new_status: str, basis: str | None, now: str,
        before: dict[str, Any] | None,
    ) -> int:
        before_json = json.dumps(before, ensure_ascii=False) if before else None
        after = {
            "source_id": source_id, "sha256": sha256,
            "category": new_category, "status": new_status,
            "basis": basis, "note": before.get("note") if before else None,
            "updated_at": now,
        }
        connection.execute(
            """
            INSERT INTO organization_state(
              source_id, sha256, category, status, basis, note, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(source_id, sha256) DO UPDATE SET
              category = excluded.category, status = excluded.status,
              basis = excluded.basis, note = excluded.note,
              updated_at = excluded.updated_at
            """,
            (
                source_id, sha256, new_category, new_status, basis,
                before.get("note") if before else None, now,
            ),
        )
        history = connection.execute(
            """
            INSERT INTO organization_history(
              source_id, sha256, action, before_json, after_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                source_id, sha256, action, before_json,
                json.dumps(after, ensure_ascii=False), now,
            ),
        )
        return int(history.lastrowid)

    def fast_confirm(self, body: dict[str, Any]) -> dict[str, Any]:
        resolve_review = body.get("resolveReview", True)
        if not isinstance(resolve_review, bool):
            raise ValueError("resolveReview must be a boolean")
        use_suggestions = body.get("useSuggestions", False)
        if not isinstance(use_suggestions, bool) or (use_suggestions and ("items" in body or "category" in body)):
            raise ValueError("请指定所选内容或明确分类")
        if "items" in body:
            if "sha256s" in body or "category" in body:
                raise ValueError("Use either items or sha256s with category")
            items = body["items"]
        else:
            shas = body.get("sha256s")
            items = (
                [{"sha256": sha256, "category": body.get("category")} for sha256 in shas]
                if isinstance(shas, list) and len(shas) <= FAST_CONFIRM_LIMIT else None
            )
        if not isinstance(items, list) or not 1 <= len(items) <= FAST_CONFIRM_LIMIT:
            raise ValueError(f"Select 1 to {FAST_CONFIRM_LIMIT} items")
        categories: dict[str, str | None] = {}
        for item in items:
            if not isinstance(item, dict):
                raise ValueError("Each item must be an object")
            sha256, category = item.get("sha256"), item.get("category")
            if not isinstance(sha256, str) or not SHA256_RE.fullmatch(sha256):
                raise ValueError("Invalid SHA-256")
            if not use_suggestions and (not isinstance(category, str) or category not in catalog.MAIN_CATEGORY_LABELS):
                raise ValueError("Invalid main category")
            if categories.setdefault(sha256, category) != category:
                raise ValueError("Conflicting categories for the same SHA-256")

        connection = self.connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            source_id = self.source_id(connection)
            placeholders = ",".join("?" for _ in categories)
            scope = catalog.organization_scope_condition("all")
            rows = connection.execute(
                f"""
                SELECT q.sha256, q.category, (
                    r.status = 'deferred' OR (r.status IS NULL AND {OPEN_REVIEW_EXISTS_SQL})
                ) AS needs_review
                FROM ({catalog.ORGANIZATION_PROJECTION_SQL}) q
                LEFT JOIN review_state r ON r.source_id = q.source_id AND r.sha256 = q.sha256
                WHERE {scope} AND q.sha256 IN ({placeholders})
                """,
                (source_id, source_id, *categories),
            ).fetchall()
            if len(rows) != len(categories):
                raise ValueError("Selected content is outside the current library")
            if use_suggestions:
                categories = {row["sha256"]: row["category"] for row in rows}
            needs_review = {row["sha256"] for row in rows if row["needs_review"]}

            now = utc_now()
            organization_undo = []
            review_undo = []
            for sha256, category in categories.items():
                before = connection.execute(
                    "SELECT * FROM organization_state WHERE source_id = ? AND sha256 = ?",
                    (source_id, sha256),
                ).fetchone()
                history_id = self._write_organization_decision(
                    connection, source_id, sha256, "categorize_complete", category,
                    "done", "manual", now, dict(before) if before else None,
                )
                organization_undo.append({"sha256": sha256, "historyId": history_id})
                if resolve_review and sha256 in needs_review:
                    history_id = self._write_review_decision(
                        connection, source_id, sha256, "approved", None,
                        f"fast_category_confirm:{category}", now,
                    )
                    review_undo.append({"sha256": sha256, "historyId": history_id})
            connection.commit()
            return {
                "updated": len(organization_undo), "resolvedReviews": len(review_undo),
                "organizationUndo": organization_undo, "reviewUndo": review_undo,
            }
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def batch_suggestions(
        self, queue: str = "open", category: str | None = None, limit: int = 60, offset: int = 0,
        space: str = "all", *, extended_queues: bool = False,
    ) -> dict[str, Any]:
        supported_queues = {"open", "uncategorized", "deferred", "completed"} if extended_queues else {"open", "uncategorized"}
        if queue not in supported_queues:
            raise ValueError("Invalid review queue")
        labels = catalog.MAIN_CATEGORY_LABELS
        if category is not None and category not in labels:
            raise ValueError("Invalid main category")
        if offset < 0:
            raise ValueError("Offset must be non-negative")
        limit = min(max(limit, 1), 200)
        scope = catalog.organization_scope_condition("all")
        queue_filter = ""
        if queue == "open":
            queue_filter = f"""AND {OPEN_REVIEW_EXISTS_SQL} AND NOT EXISTS (
                SELECT 1 FROM review_state r
                WHERE r.source_id = q.source_id AND r.sha256 = q.sha256
            )"""
        elif queue in {"deferred", "completed"}:
            state_condition = "r.status = 'deferred'" if queue == "deferred" else "r.status IN ('approved', 'corrected')"
            queue_filter = f"""AND EXISTS (SELECT 1 FROM review_state r
                WHERE r.source_id = q.source_id AND r.sha256 = q.sha256 AND {state_condition})"""
        pending_only = "AND COALESCE(q.manual_status, 'pending') <> 'done'" if queue in {"open", "uncategorized"} else ""
        space_condition = multimodel_insights.space_filter_sql(space, "q")
        eligible = f"""
            WITH eligible AS (
                SELECT q.* FROM ({catalog.ORGANIZATION_PROJECTION_SQL}) q
                WHERE {scope} {pending_only}
                  AND {space_condition} {queue_filter}
            )
        """
        connection = self.connect_readonly()
        try:
            connection.execute("BEGIN")
            source_id = self.source_id(connection)
            counts = dict(connection.execute(
                eligible + "SELECT suggested_category, COUNT(*) FROM eligible GROUP BY suggested_category",
                (source_id, source_id),
            ))
            buckets = [
                {"category": key, "label": label, "count": counts[key]}
                for key, label in labels.items() if key in counts
            ]
            buckets.sort(key=lambda bucket: -bucket["count"])
            selected = category if category is not None else (buckets[0]["category"] if buckets else None)
            selected_total = counts.get(selected, 0)
            items = []
            if offset < selected_total:
                rows = connection.execute(
                    eligible + f"""
                    SELECT q.*, a.classification_status,
                           {multimodel_insights.visual_risk_sql("q")} AS visual_risk,
                           {multimodel_insights.ocr_privacy_sql("q")} AS ocr_privacy, a.capture_type, a.visual_medium,
                           a.purpose_tags_json, a.real_person, a.privacy_signals_json,
                           a.content_confidence, a.sensitivity_confidence
                    FROM (
                        SELECT * FROM eligible WHERE suggested_category = ?
                        ORDER BY relative_path, sha256 LIMIT ? OFFSET ?
                    ) q
                    LEFT JOIN assets a ON a.id = (
                        SELECT id FROM assets
                        WHERE source_id = q.source_id AND sha256 = q.sha256
                          AND classification_status = 'classified'
                        ORDER BY (state = 'active') DESC, relative_path LIMIT 1
                    )
                    ORDER BY q.relative_path, q.sha256
                    """,
                    (source_id, source_id, selected, limit, offset),
                )
                for row in rows:
                    item = catalog.organization_item(row)
                    items.append({
                        "sha256": item["sha256"], "relativePath": item["relativePath"],
                        "paths": item["paths"], "suggestedCategory": selected,
                        "suggestedLabel": labels[selected], "summary": item["summary"],
                        "reasons": self.review_reasons(row) if row["classification_status"] else [],
                        "sensitivity": row["sensitivity"] or "normal",
                        "manualPrivacy": row["manual_privacy"] or "",
                        "visualRating": ("safe", "mild", "private")[row["visual_risk"]],
                        "ocrPrivacy": bool(row["ocr_privacy"]),
                        "confidence": row["content_confidence"],
                    })
            return {
                "queue": queue, "total": sum(counts.values()), "buckets": buckets,
                "selectedCategory": selected, "selectedTotal": selected_total, "items": items,
            }
        finally:
            connection.close()

    def safe_cover_hashes(self, candidates=None) -> set[str]:
        subset = "AND a.sha256 IN (SELECT value FROM json_each(?))" if candidates is not None else ""
        with closing(self.connect_readonly()) as connection:
            source_id = self.find_source_id(connection)
            return {row[0] for row in connection.execute(
                f"""SELECT DISTINCT a.sha256 FROM assets a
                    WHERE a.source_id = ? AND a.state='active' {subset} AND {multimodel_insights.space_filter_sql("safe", "a")}
                      AND NOT ({multimodel_insights.ocr_privacy_sql("a")})""",
                (source_id, json.dumps(list(candidates))) if subset else (source_id,),
            )}

    def protect_v2_duplicates(self, payload: dict[str, Any]) -> dict[str, Any]:
        items = [item for group in payload.get("groups", []) for item in group.get("items", [])]
        if not items:
            return payload
        hashes = sorted({item["sha256"] for item in items})
        with closing(self.connect_readonly()) as connection:
            source_id = self.find_source_id(connection)
            signals = {row["sha256"]: row for row in connection.execute(
                f"""SELECT a.sha256, {multimodel_insights.visual_risk_sql("a")} AS risk,
                       {multimodel_insights.ocr_privacy_sql("a")} AS ocr
                    FROM (SELECT ? AS source_id, value AS sha256 FROM json_each(?)) a""",
                (source_id, json.dumps(hashes)),
            )}
        for item in items:
            signal = signals[item["sha256"]]
            item.update(visualRating=("safe", "mild", "private")[signal["risk"]], ocrPrivacy=bool(signal["ocr"]))
        return payload

    def protect_v2_covers(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Add the independent visual and OCR protection flag to v2 covers."""
        entries = [entry for key in ("categories", "places", "events", "clusters", "months")
                   for entry in payload.get(key, []) if entry.get("coverSha256")]
        unknown = payload.get("unknownCoverSha256")
        hashes = {entry["coverSha256"] for entry in entries}
        if unknown:
            hashes.add(unknown)
        if not hashes:
            return payload
        with closing(self.connect_readonly()) as connection:
            source_id = self.find_source_id(connection)
            risks = {row["sha"]: bool(row["shield"]) for row in connection.execute(
                f"""SELECT a.sha256 AS sha,
                       ({multimodel_insights.visual_risk_sql("a")}) > 0
                       OR ({multimodel_insights.ocr_privacy_sql("a")}) AS shield
                    FROM (SELECT ? AS source_id, value AS sha256 FROM json_each(?)) a""",
                (source_id, json.dumps(sorted(hashes))),
            )}
        for entry in entries:
            entry["coverSensitive"] = risks[entry["coverSha256"]]
        if unknown:
            payload["unknownCoverSensitive"] = risks[unknown]
        return payload
