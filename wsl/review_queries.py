from __future__ import annotations

import queue
import sqlite3
import blue_eye_scanner
import catalog
import clipstral_index
import multimodel_insights
import ocr_semantic_index
import hq_cache
import sensitivity_fusion
from contextlib import closing
from typing import Any
from review_common import OPEN_REVIEW_ASSET_SQL, REVIEW_CATALOG_ASSET_SQL, ANALYSIS_MODEL_LABELS


class ReviewQueries:
    def rating_compare(self, models: list[str], rule: str) -> dict[str, Any]:
        with closing(self.connect_readonly()) as connection:
            return multimodel_insights.build_rating_compare(connection, self.source_id(connection), models, rule)

    def list_items(
        self, queue: str, limit: int, offset: int, search: str, cross_filter: str = "",
        space: str = "all", *, privacy: str = "", votes: list[str] | None = None, pattern: str = "",
    ) -> dict[str, Any]:
        if queue not in {"open", "deferred", "completed", "all", "catalog"}:
            raise ValueError("未知队列")
        if privacy and privacy not in catalog.MANUAL_PRIVACY_TAGS:
            raise ValueError("未知人工隐私标记")
        limit = min(max(limit, 1), 200)
        offset = max(offset, 0)
        space_condition = multimodel_insights.space_filter_sql(space)
        connection = self.connect()
        try:
            source_id = self.source_id(connection)
            queue_condition = {
                "open": f"{OPEN_REVIEW_ASSET_SQL} AND r.status IS NULL",
                "deferred": "r.status = 'deferred'",
                "completed": "r.status IN ('approved', 'corrected')",
                "all": "a.review_required = 1 OR r.status IS NOT NULL",
                "catalog": "1 = 1",
            }[queue]
            parameters: list[Any] = [source_id]
            vote_ctes = ""
            asset_condition = REVIEW_CATALOG_ASSET_SQL
            if votes:
                vote_ctes = multimodel_insights.rating_vote_ctes(votes)
                asset_condition = """a.media_kind = 'image' AND a.sha256 IN (
                    SELECT sha256 FROM rating_votes WHERE pattern = ?
                )"""
                parameters = [source_id, source_id, pattern]
            search_condition = ""
            if search:
                escaped = search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                search_pattern = f"%{escaped}%"
                search_condition = """AND (
                  EXISTS (SELECT 1 FROM assets sx WHERE sx.source_id = a.source_id
                    AND sx.sha256 = a.sha256 AND sx.state = 'active'
                    AND sx.relative_path LIKE ? ESCAPE '\\')
                  OR COALESCE(a.summary, '') LIKE ? ESCAPE '\\'
                  OR COALESCE(a.content_type, '') LIKE ? ESCAPE '\\'
                  OR COALESCE(a.purpose_tags_json, '') LIKE ? ESCAPE '\\'
                  OR COALESCE(a.subject_tags_json, '') LIKE ? ESCAPE '\\'
                  OR EXISTS (SELECT 1 FROM specialized_analysis ss
                    WHERE ss.source_id = a.source_id AND ss.sha256 = a.sha256
                    AND (ss.analysis_kind LIKE ? ESCAPE '\\'
                      OR ss.model_id LIKE ? ESCAPE '\\'
                      OR COALESCE(ss.rating, '') LIKE ? ESCAPE '\\'
                      OR COALESCE(ss.general_tags_json, '') LIKE ? ESCAPE '\\'
                      OR COALESCE(ss.character_tags_json, '') LIKE ? ESCAPE '\\'
                      OR COALESCE(ss.result_json, '') LIKE ? ESCAPE '\\'))
                )"""
                parameters.extend([search_pattern] * 11)
            cross_condition, cross_parameters = multimodel_insights.cross_filter_sql(
                cross_filter, source_id, "a",
            )
            cross_condition = f"AND ({cross_condition})" if cross_condition else ""
            parameters.extend(cross_parameters)
            if privacy:
                space_condition += """ AND EXISTS (
                    SELECT 1 FROM manual_privacy_state mp
                    WHERE mp.source_id = a.source_id AND mp.sha256 = a.sha256 AND mp.tag = ?
                )"""
                parameters.append(privacy)
            count_row = connection.execute(
                f"""
                {f"WITH {vote_ctes}" if vote_ctes else ""}
                SELECT COUNT(*) FROM (
                    SELECT a.sha256
                    FROM assets a LEFT JOIN review_state r
                      ON r.source_id = a.source_id AND r.sha256 = a.sha256
                    WHERE a.source_id = ? AND a.state = 'active'
                      AND {asset_condition}
                      AND ({queue_condition}) {search_condition} {cross_condition} AND {space_condition}
                    GROUP BY a.sha256
                )
                """,
                parameters,
            ).fetchone()
            query_parameters = [*parameters, limit, offset]
            rows = connection.execute(
                f"""
                WITH {f"{vote_ctes}," if vote_ctes else ""} selected AS (
                    SELECT MIN(a.id) AS asset_id, a.sha256
                    FROM assets a LEFT JOIN review_state r
                      ON r.source_id = a.source_id AND r.sha256 = a.sha256
                    WHERE a.source_id = ? AND a.state = 'active'
                      AND {asset_condition}
                      AND ({queue_condition}) {search_condition} {cross_condition} AND {space_condition}
                    GROUP BY a.sha256
                    ORDER BY COALESCE(r.updated_at, a.classified_at) DESC, a.sha256
                    LIMIT ? OFFSET ?
                )
                SELECT a.*, r.status AS human_status, r.standard_json AS human_standard_json,
                       {multimodel_insights.visual_risk_sql("a")} AS visual_risk,
                       {multimodel_insights.ocr_privacy_sql("a")} AS ocr_privacy,
                       r.note AS human_note, r.updated_at AS human_updated_at,
                       mp.tag AS manual_privacy,
                       (SELECT GROUP_CONCAT(p.relative_path, char(31)) FROM assets p
                        WHERE p.source_id = a.source_id AND p.sha256 = a.sha256 AND p.state = 'active') AS paths
                FROM selected s JOIN assets a ON a.id = s.asset_id
                LEFT JOIN review_state r ON r.source_id = a.source_id AND r.sha256 = a.sha256
                LEFT JOIN manual_privacy_state mp ON mp.source_id = a.source_id AND mp.sha256 = a.sha256
                ORDER BY COALESCE(r.updated_at, a.classified_at) DESC, a.sha256
                """,
                query_parameters,
            ).fetchall()
            specialized = self.specialized_results(
                connection, source_id, [str(row["sha256"]) for row in rows]
            )
            items = []
            for row in rows:
                analyses = specialized.get(str(row["sha256"]), [])
                model_standard = self.standard_from_row(row)
                human_standard = self.human_standard(row["human_standard_json"], model_standard)
                items.append({
                    "sha256": row["sha256"],
                    "paths": str(row["paths"] or "").split(chr(31)),
                    "reviewStatus": row["human_status"] or "open",
                    "reviewNote": row["human_note"] or "",
                    "reviewUpdatedAt": row["human_updated_at"],
                    "reviewReasons": self.review_reasons(row),
                    "model": model_standard,
                    "standard": human_standard,
                    "contentConfidence": row["content_confidence"],
                    "sensitivityConfidence": row["sensitivity_confidence"],
                    "classifiedAt": row["classified_at"],
                    "manualPrivacy": row["manual_privacy"] or "",
                    "analyses": analyses,
                    "specialized": self.wd_result(analyses),
                })
                if votes:
                    items[-1].update(
                        visualRating=("safe", "mild", "private")[row["visual_risk"]],
                        ocrPrivacy=bool(row["ocr_privacy"]),
                    )
            return {"queue": queue, "total": int(count_row[0]), "offset": offset, "items": items}
        finally:
            connection.close()

    def stats(self, space: str = "all") -> dict[str, int]:
        space_condition = multimodel_insights.space_filter_sql(space)
        connection = self.connect()
        try:
            source_id = self.source_id(connection)
            row = connection.execute(
                f"""
                SELECT
                  COUNT(DISTINCT CASE WHEN {OPEN_REVIEW_ASSET_SQL} AND r.status IS NULL THEN a.sha256 END),
                  COUNT(DISTINCT CASE WHEN r.status = 'deferred' THEN a.sha256 END),
                  COUNT(DISTINCT CASE WHEN r.status = 'approved' THEN a.sha256 END),
                  COUNT(DISTINCT CASE WHEN r.status = 'corrected' THEN a.sha256 END)
                FROM assets a LEFT JOIN review_state r
                  ON r.source_id = a.source_id AND r.sha256 = a.sha256
                WHERE a.source_id = ? AND a.state = 'active' AND {REVIEW_CATALOG_ASSET_SQL}
                  AND {space_condition}
                """,
                (source_id,),
            ).fetchone()
            return {"open": int(row[0]), "deferred": int(row[1]), "approved": int(row[2]), "corrected": int(row[3])}
        finally:
            connection.close()

    def overview(self, space: str = "all") -> dict[str, Any]:
        space_condition = multimodel_insights.space_filter_sql(space)
        connection = self.connect()
        try:
            source_id = self.source_id(connection)
            rows = connection.execute(
                f"""
                WITH content AS (
                    SELECT sha256,
                      CASE
                        WHEN SUM(classification_status = 'classified') > 0 THEN 'classified'
                        WHEN SUM(classification_status = 'error') > 0 THEN 'error'
                        WHEN SUM(classifier_supported = 1) > 0 THEN 'pending'
                        ELSE 'unsupported'
                      END AS content_status,
                      COUNT(*) AS path_count
                    FROM assets a WHERE source_id = ? AND state = 'active' AND {space_condition}
                    GROUP BY sha256
                )
                SELECT content_status, COUNT(*) AS content_count, SUM(path_count) AS path_count
                FROM content GROUP BY content_status
                """,
                (source_id,),
            ).fetchall()
            status_counts = {
                "classified": 0, "pending": 0, "error": 0, "unsupported": 0,
            }
            active_paths = 0
            for row in rows:
                status_counts[str(row["content_status"])] = int(row["content_count"])
                active_paths += int(row["path_count"])
            organization = catalog.organization_counts(
                connection, source_id, "active", space=space, include_covers=False,
            )
            return {
                "activePaths": active_paths,
                "uniqueContent": sum(status_counts.values()),
                "classification": status_counts,
                "classificationScope": organization["classificationTotals"],
                "review": self.stats(space),
            }
        finally:
            connection.close()

    def queue_overview(self, space: str = "all") -> dict[str, Any]:
        """Report per-model queue states plus the general classification queue."""
        connection = self.connect()
        try:
            source_id = self.source_id(connection)
            overview = self.overview(space)
            profiles = self.active_model_profiles(connection)
            models: list[dict[str, Any]] = []
            vlm = multimodel_insights.build_multimodel_insights(connection, source_id, space=space)["vlmArbiter"]
            for kind in ANALYSIS_MODEL_LABELS:
                if kind == "general_vision_classifier":
                    continue
                profile = profiles.get(kind)
                if kind == "vlm_safety_arbiter":
                    counts = {"current": vlm["covered"], "not_run": vlm["disputedPending"]}
                elif profile:
                    counts = self._queue_counts_with_profile(connection, source_id, kind, profile, space)
                else:
                    counts = self._queue_counts_without_profile(connection, source_id, kind, space)
                if kind == blue_eye_scanner.ANALYSIS_KIND:
                    counts.update(self._blue_eye_video_counts(connection, source_id, space))
                models.append({
                    "analysisKind": kind,
                    "label": ANALYSIS_MODEL_LABELS.get(kind, kind),
                    "counts": counts,
                })
            return {
                "classification": overview["classification"],
                "models": models,
                "hqCache": hq_cache.hq_cache_stats(connection, source_id, cache_root=self.hq_cache_root),
                "ocrIndex": ocr_semantic_index.index_status(connection, source_id, self.ocr_index_path or ocr_semantic_index.DEFAULT_INDEX_DB),
                "clipstralStatus": clipstral_index.clipstral_status(connection, source_id),
            }
        finally:
            connection.close()

    @staticmethod
    def _blue_eye_video_counts(
        connection: sqlite3.Connection, source_id: int, space: str,
    ) -> dict[str, int]:
        total, current = connection.execute(
            f"""
            SELECT COUNT(DISTINCT a.sha256),
                   COUNT(DISTINCT CASE WHEN EXISTS (
                       SELECT 1 FROM specialized_analysis sa
                       WHERE sa.source_id = a.source_id AND sa.sha256 = a.sha256
                         AND sa.analysis_kind = ? AND sa.model_id = ? AND sa.model_revision = ?
                         AND sa.preprocessing_version = ? AND sa.status = 'succeeded'
                   ) THEN a.sha256 END)
            FROM assets a WHERE a.source_id = ? AND {catalog.scope_condition("active")}
              AND {blue_eye_scanner.VIDEO_ASSET_SQL}
              AND {multimodel_insights.space_filter_sql(space)}
            """,
            (blue_eye_scanner.ANALYSIS_KIND, blue_eye_scanner.MODEL_ID,
             blue_eye_scanner.MODEL_REVISION, blue_eye_scanner.PREPROCESSING_VERSION, source_id),
        ).fetchone()
        return {"videoCurrent": current, "videoPending": total - current}

    @staticmethod
    def _queue_counts_with_profile(
        connection: sqlite3.Connection, source_id: int, kind: str, profile: dict[str, Any],
        space: str = "all",
    ) -> dict[str, int]:
        exact_parameters = [
            kind, profile["modelId"], profile["modelRevision"],
            profile["preprocessingVersion"], profile["resultSchemaVersion"],
        ]
        exact = (
            "SELECT 1 FROM specialized_analysis sk WHERE sk.source_id = a.source_id "
            "AND sk.sha256 = a.sha256 AND sk.analysis_kind = ? AND sk.model_id = ? "
            "AND sk.model_revision = ? AND sk.preprocessing_version = ? "
            "AND sk.result_schema_version = ?"
        )
        row = connection.execute(
            f"""
            WITH content AS (
                SELECT sha256, MIN(id) AS asset_id
                FROM assets a WHERE source_id = ? AND state = 'active'
                  AND classification_status = 'classified'
                  AND {multimodel_insights.space_filter_sql(space)}
                GROUP BY sha256
            )
            SELECT
              SUM(CASE WHEN EXISTS ({exact} AND sk.status = 'succeeded') THEN 1 ELSE 0 END),
              SUM(CASE WHEN EXISTS ({exact} AND sk.status = 'error') THEN 1 ELSE 0 END),
              SUM(CASE WHEN EXISTS (SELECT 1 FROM specialized_analysis old
                    WHERE old.source_id = a.source_id AND old.sha256 = a.sha256
                      AND old.analysis_kind = ?) AND NOT EXISTS ({exact})
                  THEN 1 ELSE 0 END),
              SUM(CASE WHEN NOT EXISTS (SELECT 1 FROM specialized_analysis old
                    WHERE old.source_id = a.source_id AND old.sha256 = a.sha256
                      AND old.analysis_kind = ?)
                  THEN 1 ELSE 0 END)
            FROM content c JOIN assets a ON a.id = c.asset_id
            """,
            (
                source_id,
                *exact_parameters, *exact_parameters,
                kind, *exact_parameters, kind,
            ),
        ).fetchone()
        return {
            "current": int(row[0] or 0),
            "failed": int(row[1] or 0),
            "needs_rerun": int(row[2] or 0),
            "not_run": int(row[3] or 0),
        }

    @staticmethod
    def _queue_counts_without_profile(
        connection: sqlite3.Connection, source_id: int, kind: str,
        space: str = "all",
    ) -> dict[str, int]:
        extra_asset_filter = (
            " AND LOWER(COALESCE(extension, '')) != '.gif'"
            if kind == "face_detection"
            else ""
        )
        row = connection.execute(
            f"""
            WITH content AS (
                SELECT sha256, MIN(id) AS asset_id
                FROM assets a WHERE source_id = ? AND state = 'active'
                  AND classification_status = 'classified'{extra_asset_filter}
                  AND {multimodel_insights.space_filter_sql(space)}
                GROUP BY sha256
            )
            SELECT
              SUM(CASE WHEN EXISTS (SELECT 1 FROM specialized_analysis sk
                    WHERE sk.source_id = a.source_id AND sk.sha256 = a.sha256
                      AND sk.analysis_kind = ? AND sk.status = 'succeeded')
                  THEN 1 ELSE 0 END),
              SUM(CASE WHEN EXISTS (SELECT 1 FROM specialized_analysis sk
                    WHERE sk.source_id = a.source_id AND sk.sha256 = a.sha256
                      AND sk.analysis_kind = ? AND sk.status = 'error')
                   AND NOT EXISTS (SELECT 1 FROM specialized_analysis sk2
                    WHERE sk2.source_id = a.source_id AND sk2.sha256 = a.sha256
                      AND sk2.analysis_kind = ? AND sk2.status = 'succeeded')
                  THEN 1 ELSE 0 END),
              SUM(CASE WHEN NOT EXISTS (SELECT 1 FROM specialized_analysis sk3
                    WHERE sk3.source_id = a.source_id AND sk3.sha256 = a.sha256
                      AND sk3.analysis_kind = ?)
                  THEN 1 ELSE 0 END)
            FROM content c JOIN assets a ON a.id = c.asset_id
            """,
            (source_id, kind, kind, kind, kind),
        ).fetchone()
        return {
            "current": int(row[0] or 0),
            "failed": int(row[1] or 0),
            "needs_rerun": 0,
            "not_run": int(row[2] or 0),
        }

    @staticmethod
    def build_projection(row: sqlite3.Row, analyses: list[dict[str, Any]]) -> dict[str, Any]:
        """Fuse stored evidence into a versioned sensitivity projection."""
        record: dict[str, Any] = {
            "contentType": row["content_type"],
            "sensitivity": row["sensitivity"],
            "artworkPresence": row["artwork_presence"],
        }
        if "manual_privacy_tag" in row.keys():
            record["manualPrivacy"] = row["manual_privacy_tag"] or ""
        for analysis in analyses:
            if analysis.get("status") != "succeeded":
                continue
            kind = str(analysis.get("analysisKind", ""))
            result = analysis.get("result") or {}
            if kind == "nsfw_image_classifier":
                record["marqo"] = result
            elif kind == "explicit_region_detector":
                record["nudenet"] = result
            elif kind == "wd_tagger":
                record["wdRating"] = str(analysis.get("rating") or result.get("rating") or "")
            elif kind == "text_safety_ocr":
                record["ocr"] = result
        return sensitivity_fusion.project(record)

    def _organization_map(
        self, connection: sqlite3.Connection, source_id: int, sha256_values: list[str],
    ) -> dict[str, dict[str, Any]]:
        if not sha256_values:
            return {}
        result = catalog.query_organization(
            connection, source_id, scope="all", sha256s=sha256_values, limit=200,
        )
        return {item["sha256"]: item for item in result["items"]}
