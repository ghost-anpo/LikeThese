from __future__ import annotations

import json
import math
import sqlite3
import catalog
import clipstral_index
import events_and_value
import multimodel_insights
import semantic_index
import perceptual_hash
from contextlib import closing
from itertools import combinations
from typing import Any
from duplicate_detection import verified_duplicate_groups
from catalog import utc_now


class GalleryInsights:
    def _duplicate_cards(
        self, connection: sqlite3.Connection, source_id: int, shas: list[str], *, semantic: bool = False,
    ) -> dict[str, dict[str, Any]]:
        if not shas:
            return {}
        scope = catalog.scope_condition("all")
        quality_columns = ""
        if semantic:
            sensitive = multimodel_insights.space_filter_sql("nsfw", "a")
            quality_columns = f""",
                (q.is_sensitive OR {sensitive}) AS is_sensitive,
                (SELECT json_object(
                     'sharpnessScore', CAST(json_extract(sa.result_json, '$.sharpnessScore') AS REAL),
                     'aestheticScore', CAST(json_extract(sa.result_json, '$.aestheticScore') AS REAL)
                 ) FROM specialized_analysis sa
                 WHERE sa.source_id = a.source_id AND sa.sha256 = a.sha256
                   AND sa.analysis_kind = 'aesthetic_quality' AND sa.status = 'succeeded'
                   AND json_valid(sa.result_json)
                 ORDER BY sa.analyzed_at DESC, sa.id DESC LIMIT 1) AS quality"""
        # Look up each requested hash directly, even when SQLite favors the source index.
        rows = connection.execute(
            f"""WITH organization AS ({catalog.ORGANIZATION_PROJECTION_SQL})
                SELECT a.sha256, a.relative_path, a.size_bytes, a.extension, a.sensitivity,
                       m.width, m.height, m.taken_at, q.category, q.has_active,
                       mp.tag AS manual_privacy {quality_columns}
                FROM json_each(?) requested
                JOIN organization q ON q.sha256 = requested.value
                JOIN assets a INDEXED BY assets_sha256_idx
                  ON a.source_id = q.source_id AND a.sha256 = q.sha256
                LEFT JOIN asset_metadata m ON m.source_id = a.source_id AND m.sha256 = a.sha256
                LEFT JOIN manual_privacy_state mp ON mp.source_id = a.source_id AND mp.sha256 = a.sha256
                WHERE {scope}
                ORDER BY a.sha256, a.state <> 'active', a.relative_path""",
            (source_id, source_id, json.dumps(shas)),
        )
        items = {}
        for row in rows:
            sha = row["sha256"]
            if sha not in items:
                category = row["category"]
                items[sha] = {
                    "sha256": sha, "relativePath": row["relative_path"], "paths": [],
                    "width": row["width"], "height": row["height"],
                    "sizeBytes": row["size_bytes"], "extension": row["extension"],
                    "takenAt": row["taken_at"], "category": category,
                    "categoryLabel": catalog.MAIN_CATEGORY_LABELS[category],
                    "archived": not row["has_active"],
                    "sensitivity": row["sensitivity"] or "normal",
                    "manualPrivacy": row["manual_privacy"] or "",
                }
                if semantic:
                    quality = json.loads(row["quality"] or "{}")
                    items[sha].update(
                        isSensitive=bool(row["is_sensitive"]),
                        sharpnessScore=quality.get("sharpnessScore"),
                        aestheticScore=quality.get("aestheticScore"),
                    )
            items[sha]["paths"].append(row["relative_path"])
        return items

    def list_duplicates(
        self, max_distance: int = 6, limit: int = 50, offset: int = 0, *, space: str = "all",
    ) -> dict[str, Any]:
        max_distance = min(16, max(0, max_distance))
        limit = min(200, max(1, limit))
        offset = max(0, offset)
        scope = catalog.scope_condition("all")
        connection = self.connect_readonly()
        try:
            connection.execute("BEGIN")
            source_id = self.source_id(connection)
            evidence = {
                row["sha256"]: row
                for row in connection.execute(
                    f"""WITH organization AS ({catalog.ORGANIZATION_PROJECTION_SQL})
                        SELECT p.sha256, p.hash_hex, q.category, q.content_type,
                               m.width, m.height, o.full_text, o.text_len, e.dim, e.vector_f16
                        FROM perceptual_hashes p
                        JOIN organization q ON q.source_id = p.source_id AND q.sha256 = p.sha256
                        LEFT JOIN asset_metadata m ON m.source_id = p.source_id AND m.sha256 = p.sha256
                        LEFT JOIN asset_ocr_text o ON o.source_id = p.source_id AND o.sha256 = p.sha256
                        LEFT JOIN asset_embeddings e ON e.source_id = p.source_id AND e.sha256 = p.sha256
                                                    AND e.model_id = ?
                        WHERE p.source_id = ? AND p.algorithm = ?
                          AND {multimodel_insights.space_filter_sql(space, "p")}
                          AND EXISTS (SELECT 1 FROM assets a INDEXED BY assets_sha256_idx
                                      WHERE a.source_id = p.source_id AND a.sha256 = p.sha256
                                        AND {scope})""",
                    (source_id, source_id, clipstral_index.MODEL_ID, source_id, perceptual_hash.ALGORITHM),
                )
            }
            hashes = {sha: int(row["hash_hex"], 16) for sha, row in evidence.items()}
            groups = verified_duplicate_groups(hashes, evidence, max_distance)
            page = groups[offset:offset + limit]
            items = self._duplicate_cards(connection, source_id, [sha for group in page for sha in group])
        finally:
            connection.close()

        result = []
        for group_number, members in enumerate(page, start=offset + 1):
            recommended = min(members, key=lambda sha: (
                -(items[sha]["width"] or 0) * (items[sha]["height"] or 0),
                -items[sha]["sizeBytes"], sha,
            ))
            first_hash = hashes[members[0]]
            values = {hashes[sha] for sha in members}
            diameter = max(
                ((left ^ right).bit_count() for left, right in combinations(values, 2)), default=0,
            )
            result.append({
                "groupId": f"dup-{group_number}", "count": len(members), "maxDistance": diameter,
                "recommendedSha": recommended,
                "items": [
                    {**items[sha], "isRecommended": sha == recommended,
                     "distanceFromFirst": (hashes[sha] ^ first_hash).bit_count()}
                    for sha in members
                ],
            })
        return {
            "totalGroups": len(groups), "totalItems": sum(map(len, groups)),
            "hashedAssets": len(hashes), "maxDistance": max_distance, "groups": result,
        }

    def list_semantic_duplicates(
        self, limit: int = 50, offset: int = 0, *, min_similarity: str | float = 0.94, space: str = "sfw",
    ) -> dict[str, Any]:
        try:
            threshold = float(min_similarity)
        except (TypeError, ValueError):
            raise ValueError("相似度必须是数字") from None
        if not math.isfinite(threshold):
            raise ValueError("相似度必须是数字")
        threshold = min(0.995, max(0.85, threshold))
        limit = min(80, max(1, limit))
        offset = max(0, offset)
        with closing(self.connect_readonly()) as connection:
            connection.execute("BEGIN")
            source_id = self.source_id(connection)
            model_id = clipstral_index.MODEL_ID
            allowed_shas = semantic_index.searchable_asset_shas(
                connection, source_id, model_id=model_id, space=space,
                video_extensions=clipstral_index.VIDEO_EXTENSIONS,
            )
            groups = semantic_index.find_semantic_duplicate_groups(
                connection, source_id, model_id, allowed_shas=allowed_shas, min_similarity=threshold,
            )
            page = groups[offset:offset + limit]
            items = self._duplicate_cards(
                connection, source_id, [sha for group in page for sha in group["shas"]], semantic=True,
            )

        def keep_rank(item: dict) -> tuple:
            return (
                -(item["width"] or 0) * (item["height"] or 0), -item["sizeBytes"],
                -(item["sharpnessScore"] or 0), -(item["aestheticScore"] or 0), item["sha256"],
            )

        result = []
        for group in page:
            cards = [items[sha] for sha in group["shas"]]
            recommended = min(cards, key=keep_rank)["sha256"]
            result.append({
                "groupId": group["groupId"], "count": len(cards),
                "maxSimilarity": round(group["maxSimilarity"], 4),
                "minSimilarity": round(group["minSimilarity"], 4),
                "recommendedSha": recommended,
                "items": [{**card, "isRecommended": card["sha256"] == recommended} for card in cards],
            })
        return {
            "mode": "semantic", "minSimilarity": threshold, "indexedAssets": len(allowed_shas),
            "totalGroups": len(groups), "totalItems": sum(len(group["shas"]) for group in groups),
            "groups": result,
        }

    def list_events(self, space: str = "all", *, visual_rating: bool = False) -> dict[str, Any]:
        connection = self.connect_readonly()
        try:
            connection.execute("BEGIN")
            source_id = self.source_id(connection)
            return {
                "events": events_and_value.detect_trips_and_events(
                    connection, source_id, space=space, visual_rating=visual_rating,
                ),
                "personalValue": events_and_value.personal_value_summary(connection, source_id, space=space),
            }
        finally:
            connection.close()

    def list_people(self, space: str = "all", *, active_only: bool = False, include_illustrated: bool = False) -> dict[str, Any]:
        space = multimodel_insights.validate_space(space)
        connection = self.connect_readonly()
        try:
            source_id = self.find_source_id(connection)
            exists = connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='face_clusters'"
            ).fetchone()
            if source_id is None or not exists:
                return {"clusters": [], "totalFaces": 0}
            trash_history = connection.execute("""
                SELECT 1 FROM sqlite_master WHERE name='trash_items'
            """).fetchone() and connection.execute("""
                SELECT 1 FROM trash_items WHERE source_id=? AND state IN ('trashed','emptying','emptied')
                LIMIT 1
            """, (source_id,)).fetchone()
            if active_only or self.sub_scope or space != "all" or trash_history:
                rows, total_faces = self._people_in_space(connection, source_id, space)
            else:
                rows, total_faces = self._people_all(connection, source_id)
            illustrated = sum(bool(row["is_illustrated"]) for row in rows) if active_only else 0
            return {
                "totalFaces": total_faces,
                **({"illustratedClusterCount": illustrated} if active_only else {}),
                "clusters": [
                    {
                        "id": int(r["id"]),
                        "name": str(r["name"]),
                        "isNamed": bool(r["is_named"]),
                        "faceCount": int(r["face_count"]),
                        "photoCount": int(r["photo_count"]),
                        "isPinned": bool(r["is_pinned"]),
                        "isHidden": bool(r["is_hidden"]),
                        "coverUrl": f"/faces/{r['crop_relpath']}" if r["crop_relpath"] else "",
                        "coverSha256": str(r["cover_sha256"] or ""),
                        **({"isIllustrated": bool(r["is_illustrated"])} if active_only else {}),
                    }
                    for r in rows if r["id"] is not None
                    and (not active_only or include_illustrated or not r["is_illustrated"])
                ],
            }
        finally:
            connection.close()

    @staticmethod
    def _people_all(connection: sqlite3.Connection, source_id: int) -> tuple[list[sqlite3.Row], int]:
        rows = connection.execute(
            """
            SELECT fc.id, fc.name, fc.is_named, fc.face_count, fc.cover_face_id,
                   fc.is_pinned, fc.is_hidden, fd.crop_relpath, fd.sha256 AS cover_sha256,
                   COALESCE(photos.photo_count, 0) AS photo_count
            FROM face_clusters fc
            LEFT JOIN face_detections fd ON fd.id = fc.cover_face_id
            LEFT JOIN (
                SELECT cluster_id, COUNT(DISTINCT sha256) AS photo_count
                FROM face_detections WHERE source_id = :source_id AND cluster_id IS NOT NULL
                GROUP BY cluster_id
            ) photos ON photos.cluster_id = fc.id
            WHERE fc.source_id = :source_id
            ORDER BY fc.is_pinned DESC, photo_count DESC, fc.id ASC
            """,
            {"source_id": source_id},
        ).fetchall()
        total_faces = int(connection.execute(
            "SELECT COUNT(*) FROM face_detections WHERE source_id = ?", (source_id,)
        ).fetchone()[0])
        return rows, total_faces

    @staticmethod
    def _people_in_space(
        connection: sqlite3.Connection, source_id: int, space: str,
    ) -> tuple[list[sqlite3.Row], int]:
        predicate = multimodel_insights.space_filter_sql(space, "a")
        rows = connection.execute(
            f"""
            WITH detected_content AS (
                SELECT DISTINCT source_id, sha256 FROM face_detections WHERE source_id = :source_id
            ), photos AS MATERIALIZED (
                SELECT a.sha256 FROM detected_content a WHERE {predicate} AND EXISTS (
                    SELECT 1 FROM assets active WHERE active.source_id = a.source_id
                      AND active.sha256 = a.sha256 AND active.state = 'active'
                )
            ), photo_signals AS MATERIALIZED (
                SELECT p.sha256, CASE
                    WHEN o.category IN ('artwork','game','anime') THEN 1
                    WHEN o.category = 'photo' THEN 0
                    WHEN EXISTS (SELECT 1 FROM assets a WHERE a.source_id=:source_id AND a.sha256=p.sha256
                              AND a.state='active' AND a.classification_status='classified'
                              AND a.content_type IN ('artwork','game','anime')) THEN 1
                    WHEN EXISTS (SELECT 1 FROM assets a WHERE a.source_id=:source_id AND a.sha256=p.sha256
                              AND a.state='active' AND (a.content_type='photo' OR a.real_person='present')) THEN 0
                    WHEN EXISTS (
                        SELECT 1 FROM specialized_analysis sa
                        JOIN json_each(CASE WHEN json_valid(sa.general_tags_json) THEN sa.general_tags_json END) tag
                        WHERE sa.source_id=:source_id AND sa.sha256=p.sha256
                          AND sa.analysis_kind='wd_tagger' AND sa.status='succeeded'
                          AND CASE WHEN tag.type='object' THEN json_extract(tag.value, '$.name') END IN (
                            'anime','anime_style','manga','comic','monochrome_comic','illustration',
                            'traditional_media','watercolor_(medium)','sketch','2d'
                          )
                          AND CASE WHEN tag.type='object' THEN CAST(json_extract(tag.value, '$.score') AS REAL) END>=0.65
                    ) THEN 1 ELSE 0 END AS is_illustrated
                FROM photos p LEFT JOIN organization_state o ON o.source_id=:source_id AND o.sha256=p.sha256
            ), faces AS MATERIALIZED (
                SELECT fd.id, fd.cluster_id, fd.sha256, fd.crop_relpath, p.is_illustrated
                FROM photo_signals p JOIN face_detections fd ON fd.source_id = :source_id AND fd.sha256 = p.sha256
            ), clusters AS (
                SELECT fd.cluster_id, COUNT(*) AS face_count, COUNT(DISTINCT fd.sha256) AS photo_count,
                       MIN(fd.is_illustrated) AS is_illustrated,
                       COALESCE(MAX(CASE WHEN fd.id = fc.cover_face_id THEN fd.id END),
                                MIN(CASE WHEN fd.crop_relpath <> '' THEN fd.id END), MIN(fd.id)) AS cover_id
                FROM faces fd JOIN face_clusters fc ON fc.id = fd.cluster_id AND fc.source_id = :source_id
                GROUP BY fd.cluster_id
            )
            SELECT fc.id, fc.name, fc.is_named, fc.is_pinned, fc.is_hidden, c.photo_count, c.face_count,
                   fd.crop_relpath, fd.sha256 AS cover_sha256, totals.total_faces, c.is_illustrated
            FROM (SELECT COUNT(*) AS total_faces FROM faces) totals
            LEFT JOIN clusters c ON 1 = 1
            LEFT JOIN face_clusters fc ON fc.id = c.cluster_id
            LEFT JOIN face_detections fd ON fd.id = c.cover_id
            ORDER BY fc.is_pinned DESC, c.photo_count DESC, fc.id ASC
            """,
            {"source_id": source_id},
        ).fetchall()
        return rows, int(rows[0]["total_faces"])

    def set_person_preference(self, cluster_id: int, action: str, body: dict[str, Any]) -> dict[str, Any]:
        column, field, response_key = {
            "pin": ("is_pinned", "pinned", "isPinned"),
            "hide": ("is_hidden", "hidden", "isHidden"),
        }[action]
        value = body.get(field)
        if type(value) is not bool:
            raise ValueError("请选择开启或关闭")
        with closing(self.connect()) as connection, connection:
            if not connection.execute("PRAGMA table_info(face_clusters)").fetchone():
                raise FileNotFoundError("人物分组不存在")
            result = connection.execute(
                f"UPDATE face_clusters SET {column} = ?, updated_at = ? WHERE id = ? AND source_id = ?",
                (int(value), utc_now(), cluster_id, self.find_source_id(connection)),
            )
            if result.rowcount == 0:
                raise FileNotFoundError("人物分组不存在")
        return {"id": cluster_id, response_key: value}

    def rename_person(self, cluster_id: int, name: str) -> dict[str, Any]:
        clean = str(name or "").strip()
        if not clean or len(clean) > 48:
            raise ValueError("人物名称需为 1–48 个字符")
        connection = self.connect()
        try:
            source_id = self.source_id(connection)
            cur = connection.execute(
                "UPDATE face_clusters SET name = ?, is_named = 1, updated_at = ? WHERE id = ? AND source_id = ?",
                (clean, catalog.utc_now(), int(cluster_id), source_id),
            )
            if cur.rowcount == 0:
                raise FileNotFoundError("人物分组不存在")
            connection.commit()
            return {"id": int(cluster_id), "name": clean, "isNamed": True}
        finally:
            connection.close()

    def safe_storage(self):
        """Logical sizes in the current scope. Do not infer physical savings from path counts."""
        with closing(self.connect_readonly()) as db:
            source = self.find_source_id(db)
            groups = db.execute(f"""
                WITH contents AS MATERIALIZED (
                    SELECT source_id, sha256, min(size_bytes) AS size, count(*) AS copies,
                           json_group_array(lower(extension)) AS extensions, sum(size_bytes) AS bytes
                    FROM assets WHERE source_id=? AND state='active' AND media_kind='image'
                    GROUP BY source_id, sha256 HAVING min(size_bytes)=max(size_bytes)
                )
                SELECT sha256, size, copies, extensions, bytes FROM contents a
                WHERE ({multimodel_insights.visual_risk_sql('a', require_rating=True)})=0
                  AND NOT ({multimodel_insights.ocr_privacy_sql('a')})
                ORDER BY bytes-size DESC, sha256
            """, (source,)).fetchall()
            formats = {}
            repeated = []
            for sha, size, copies, extensions, total in groups:
                for ext in json.loads(extensions):
                    fmt = formats.setdefault(ext, dict(extension=ext, files=0, sizeBytes=0))
                    fmt["files"] += 1
                    fmt["sizeBytes"] += size
                if copies > 1:
                    repeated.append(dict(sha256=sha, count=copies, sizeBytes=total-size))
            return dict(contents=len(groups), files=sum(f["files"] for f in formats.values()),
                        sizeBytes=sum(f["sizeBytes"] for f in formats.values()),
                        formats=sorted(formats.values(), key=lambda f: -f["sizeBytes"]),
                        duplicateGroups=len(repeated), duplicateBytes=sum(g["sizeBytes"] for g in repeated),
                        groups=repeated[:50])

    def insights(self, space: str = "all") -> dict[str, Any]:
        """Summarize live content once per SHA using the catalog organization rules."""
        scope = catalog.organization_scope_condition("all")
        library = f"""WITH library AS (
            SELECT q.source_id, q.sha256, q.has_active, q.content_status, q.category, q.status,
                   q.relative_path
            FROM ({catalog.ORGANIZATION_PROJECTION_SQL}) q
            WHERE {scope} AND {multimodel_insights.space_filter_sql(space, "q")}
        )"""
        video_extensions = (
            ".mov", ".mp4", ".m4v", ".avi", ".mkv", ".webm", ".wmv", ".flv",
            ".3gp", ".3g2", ".mts", ".m2ts", ".mpg", ".mpeg", ".ogv", ".ts",
        )
        video_placeholders = ",".join("?" for _ in video_extensions)
        connection = self.connect_readonly()
        try:
            source_id = self.source_id(connection)
            source_params = (source_id, source_id)
            categories = connection.execute(
                f"""{library}
                SELECT q.category, COUNT(*) AS totalAssets, SUM(q.has_active) AS activeAssets,
                       COUNT(*) - SUM(q.has_active) AS archivedAssets,
                       SUM(q.content_status = 'classified' OR EXISTS (
                           SELECT 1 FROM specialized_analysis s WHERE s.source_id = q.source_id
                             AND s.sha256 = q.sha256 AND s.status = 'succeeded'
                       )) AS analyzedAssets,
                       SUM(q.status = 'done') AS categorizedAssets,
                       SUM(q.status <> 'done') AS uncategorizedAssets,
                       COUNT(n.sha256) AS notedAssets, COUNT(p.sha256) AS hashedAssets,
                       SUM(LOWER(a.extension) IN ({video_placeholders})) AS videoAssets,
                       SUM(a.size_bytes) AS totalSizeBytes,
                       SUM(gm.gps_lat IS NOT NULL AND gm.gps_lon IS NOT NULL) AS gpsAssets
                FROM library q
                JOIN assets a ON a.source_id = q.source_id AND a.relative_path = q.relative_path
                LEFT JOIN memory_notes n ON n.source_id = q.source_id AND n.sha256 = q.sha256 AND TRIM(COALESCE(n.note, '')) <> ''
                LEFT JOIN perceptual_hashes p ON p.source_id = q.source_id AND p.sha256 = q.sha256
                                             AND p.algorithm = ?
                LEFT JOIN asset_metadata gm ON gm.source_id = q.source_id AND gm.sha256 = q.sha256
                GROUP BY q.category ORDER BY q.category""",
                (*source_params, *video_extensions, perceptual_hash.ALGORITHM),
            ).fetchall()
            years = connection.execute(
                f"""{library}
                SELECT CASE WHEN {self._valid_taken_at("m")} THEN substr(m.taken_at, 1, 4) END AS year,
                       COUNT(*) AS count
                FROM library q LEFT JOIN asset_metadata m
                  ON m.source_id = q.source_id AND m.sha256 = q.sha256
                GROUP BY year ORDER BY year""",
                source_params,
            ).fetchall()
            formats = connection.execute(
                f"""{library}, ranked_formats AS (
                    SELECT LOWER(a.extension) AS extension, COUNT(*) AS count,
                           SUM(a.size_bytes) AS sizeBytes,
                           ROW_NUMBER() OVER (ORDER BY COUNT(*) DESC, LOWER(a.extension)) AS rank
                    FROM library q
                    JOIN assets a ON a.source_id = q.source_id AND a.relative_path = q.relative_path
                    GROUP BY LOWER(a.extension)
                )
                SELECT CASE WHEN rank > 8 THEN '其他' ELSE extension END AS extension,
                       SUM(count) AS count, SUM(sizeBytes) AS sizeBytes
                FROM ranked_formats GROUP BY MIN(rank, 9) ORDER BY MIN(rank)""",
                source_params,
            ).fetchall()
            location_rows = connection.execute(
                f"""{library}, place_rows AS (
                SELECT CASE
                           WHEN TRIM(COALESCE(m.country_name, '')) <> ''
                            AND TRIM(COALESCE(m.admin1, '')) <> ''
                            AND m.admin1 <> m.country_name
                           THEN m.country_name || ' · ' || m.admin1
                           ELSE m.location_label
                       END AS primaryLabel,
                       COALESCE(m.country_name, '') AS secondaryLabel,
                       COUNT(*) AS count
                FROM library q
                JOIN asset_metadata m ON m.source_id = q.source_id AND m.sha256 = q.sha256
                WHERE TRIM(COALESCE(m.location_label, '')) <> ''
                GROUP BY primaryLabel
                ORDER BY count DESC, primaryLabel ASC LIMIT 12
                ), camera_rows AS (
                SELECT m.camera_model AS primaryLabel,
                       COALESCE(m.camera_make, '') AS secondaryLabel,
                       COUNT(*) AS count
                FROM library q
                JOIN asset_metadata m ON m.source_id = q.source_id AND m.sha256 = q.sha256
                WHERE TRIM(COALESCE(m.camera_model, '')) <> ''
                GROUP BY m.camera_model
                ORDER BY count DESC, primaryLabel ASC LIMIT 10
                )
                SELECT 'place' AS kind, primaryLabel, secondaryLabel, count FROM place_rows
                UNION ALL
                SELECT 'camera' AS kind, primaryLabel, secondaryLabel, count FROM camera_rows""",
                source_params,
            ).fetchall()
            top_places = [
                {"locationLabel": row["primaryLabel"], "countryName": row["secondaryLabel"], "count": row["count"]}
                for row in location_rows if row["kind"] == "place"
            ]
            top_cameras = [
                {"cameraModel": row["primaryLabel"], "cameraMake": row["secondaryLabel"], "count": row["count"]}
                for row in location_rows if row["kind"] == "camera"
            ]
            nsfw_rows = connection.execute(
                f"""{library}, marqo AS (
                    SELECT q.sha256, q.category,
                           CAST(json_extract(sa.result_json, '$.nsfwScore') AS REAL) AS nsfw_score
                    FROM library q
                    LEFT JOIN specialized_analysis sa
                      ON sa.source_id = q.source_id AND sa.sha256 = q.sha256
                     AND sa.analysis_kind = 'nsfw_image_classifier' AND sa.status = 'succeeded'
                )
                SELECT category, COUNT(nsfw_score) AS scored,
                       SUM(CASE WHEN nsfw_score IS NULL THEN 1 ELSE 0 END) AS unscored,
                       SUM(CASE WHEN nsfw_score < 0.20 THEN 1 ELSE 0 END) AS tier_safe,
                       SUM(CASE WHEN nsfw_score >= 0.20 AND nsfw_score < 0.50 THEN 1 ELSE 0 END) AS tier_low,
                       SUM(CASE WHEN nsfw_score >= 0.50 AND nsfw_score < 0.75 THEN 1 ELSE 0 END) AS tier_suggestive,
                       SUM(CASE WHEN nsfw_score >= 0.75 AND nsfw_score < 0.90 THEN 1 ELSE 0 END) AS tier_moderate,
                       SUM(CASE WHEN nsfw_score >= 0.90 THEN 1 ELSE 0 END) AS tier_explicit,
                       SUM(CASE WHEN nsfw_score >= 0.50 THEN 1 ELSE 0 END) AS nsfw_count
                FROM marqo GROUP BY category ORDER BY nsfw_count DESC, category""",
                source_params,
            ).fetchall()
            nsfw_row = {
                key: sum(int(row[key] or 0) for row in nsfw_rows)
                for key in ("scored", "unscored", "tier_safe", "tier_low", "tier_suggestive", "tier_moderate", "tier_explicit")
            }
            nsfw_by_cat = [
                {"category": row["category"], "count": int(row["nsfw_count"] or 0)}
                for row in nsfw_rows if int(row["nsfw_count"] or 0) > 0
            ]
            personal_value = events_and_value.personal_value_summary(connection, source_id, space=space)
            multimodel = multimodel_insights.build_multimodel_insights(connection, source_id, space=space)
        finally:
            connection.close()

        totals = {
            key: sum(row[key] for row in categories)
            for key in (
                "totalAssets", "activeAssets", "archivedAssets", "analyzedAssets", "categorizedAssets",
                "uncategorizedAssets", "notedAssets", "hashedAssets", "videoAssets", "totalSizeBytes",
            )
        }
        gps_count = sum(int(row["gpsAssets"] or 0) for row in categories)
        scored = int(nsfw_row["scored"] or 0) if nsfw_row else 0
        unscored = int(nsfw_row["unscored"] or 0) if nsfw_row else 0
        t_safe = int(nsfw_row["tier_safe"] or 0) if nsfw_row else 0
        t_low = int(nsfw_row["tier_low"] or 0) if nsfw_row else 0
        t_sug = int(nsfw_row["tier_suggestive"] or 0) if nsfw_row else 0
        t_mod = int(nsfw_row["tier_moderate"] or 0) if nsfw_row else 0
        t_exp = int(nsfw_row["tier_explicit"] or 0) if nsfw_row else 0
        sfw_count = t_safe + t_low
        nsfw_count = t_sug + t_mod + t_exp
        denom = max(scored, 1)
        nsfw_stats = {
            "scoredCount": scored,
            "unscoredCount": unscored,
            "sfwCount": sfw_count,
            "nsfwCount": nsfw_count,
            "sfwRatioPct": round(sfw_count * 100.0 / denom, 1) if scored else 0.0,
            "nsfwRatioPct": round(nsfw_count * 100.0 / denom, 1) if scored else 0.0,
            "tiers": [
                {"key": "safe", "label": "安全 SFW", "range": "< 0.20", "group": "sfw", "count": t_safe, "percent": round(t_safe * 100.0 / denom, 1) if scored else 0.0},
                {"key": "low", "label": "轻度临界", "range": "0.20–0.50", "group": "sfw", "count": t_low, "percent": round(t_low * 100.0 / denom, 1) if scored else 0.0},
                {"key": "suggestive", "label": "疑似 / 性感", "range": "0.50–0.75", "group": "nsfw", "count": t_sug, "percent": round(t_sug * 100.0 / denom, 1) if scored else 0.0},
                {"key": "moderate", "label": "明确 NSFW", "range": "0.75–0.90", "group": "nsfw", "count": t_mod, "percent": round(t_mod * 100.0 / denom, 1) if scored else 0.0},
                {"key": "explicit", "label": "高置信显性", "range": "≥ 0.90", "group": "nsfw", "count": t_exp, "percent": round(t_exp * 100.0 / denom, 1) if scored else 0.0},
            ],
            "byCategory": [
                {"category": row["category"], "label": catalog.MAIN_CATEGORY_LABELS.get(row["category"], row["category"]), "count": int(row["count"])}
                for row in nsfw_by_cat
            ],
        }
        return {
            **totals,
            "gpsCount": int(gps_count),
            "nsfwStats": nsfw_stats,
            "personalValue": personal_value,
            "multimodel": multimodel,
            "byCategory": [
                {"category": row["category"], "label": catalog.MAIN_CATEGORY_LABELS[row["category"]],
                 "count": row["totalAssets"]}
                for row in categories
            ],
            "byYear": [dict(row) for row in years if row["year"] is not None],
            "unknownDateCount": sum(row["count"] for row in years if row["year"] is None),
            "byFormat": [dict(row) for row in formats],
            "topPlaces": [dict(row) for row in top_places],
            "topCameras": [dict(row) for row in top_cameras],
        }

    def list_places(self, space: str = "all", *, visual_rating: bool = False, filters_only: bool = False) -> dict[str, Any]:
        """Aggregate offline-geocoded shooting locations and camera models with privacy-safe covers."""
        library = """WITH library AS (
            SELECT sha256 FROM assets WHERE source_id = :source AND state = 'active'
            UNION
            SELECT ai.sha256 FROM archive_items ai
            WHERE ai.source_id = :source AND ai.state = 'archived'
              AND EXISTS (
                  SELECT 1 FROM assets a INDEXED BY assets_sha256_idx
                  WHERE a.source_id = ai.source_id AND a.sha256 = ai.sha256
              )
        )"""
        space_condition = multimodel_insights.space_filter_sql(space, "q")
        if visual_rating:
            library = """WITH library AS (
                SELECT DISTINCT sha256 FROM assets WHERE source_id=:source AND state='active'
            )"""
            space_condition = f"({space_condition}) AND {self._standalone_media('q')}"
        library += f""", scoped_library AS (
            SELECT q.sha256 FROM (SELECT :source AS source_id, sha256 FROM library) q
            WHERE {space_condition}
        )"""
        connection = self.connect_readonly()
        try:
            connection.execute("BEGIN")
            source_id = self.source_id(connection)
            source_params = {"source": source_id}
            if filters_only:
                from collections import Counter

                # Only the three option lists are needed. Skip cover ranking and GPS aggregation.
                counts = [Counter(), Counter(), Counter()]
                for row in connection.execute(f"""{library}
                    SELECT m.source_app, m.camera_model, m.location_label
                    FROM scoped_library q CROSS JOIN asset_metadata m
                    ON m.source_id=:source AND m.sha256=q.sha256""", source_params):
                    for counter, value in zip(counts, row):
                        if value and value.strip():
                            counter[value] += 1
                return {
                    key: [{field: value, "count": count} for value, count in counter.most_common()]
                    for key, field, counter in zip(
                        ("sourceApps", "cameras", "places"), ("sourceApp", "cameraModel", "locationLabel"), counts
                    )
                }
            rows = connection.execute(
                f"""{library}
                SELECT m.location_label AS locationLabel,
                       COALESCE(m.country_code, '') AS countryCode,
                       COALESCE(m.country_name, '') AS countryName,
                       COALESCE(m.admin1, '') AS admin1,
                       COALESCE(m.city, '') AS city,
                       COUNT(*) AS count,
                       MIN(CASE WHEN {self._valid_taken_at("m")} THEN substr(m.taken_at, 1, 10) END) AS minDate,
                       MAX(CASE WHEN {self._valid_taken_at("m")} THEN substr(m.taken_at, 1, 10) END) AS maxDate,
                       AVG(m.gps_lat) AS lat,
                       AVG(m.gps_lon) AS lon,
                       GROUP_CONCAT(q.sha256) AS coverCandidates
                FROM scoped_library q
                JOIN asset_metadata m ON m.source_id = :source AND m.sha256 = q.sha256
                WHERE TRIM(COALESCE(m.location_label, '')) <> ''
                GROUP BY m.location_label
                ORDER BY count DESC, m.location_label ASC""",
                source_params,
            ).fetchall()
            ranks = catalog.best_cover_ranks(
                connection, source_id, {
                    row["locationLabel"]: row["coverCandidates"].split(",") for row in rows
                }, visual_rating=visual_rating,
            )
            facets = connection.execute(
                f"""{library}, metadata AS MATERIALIZED (
                    SELECT m.camera_model, m.camera_make, m.source_app, m.gps_lat, m.gps_lon
                    FROM scoped_library q
                    JOIN asset_metadata m ON m.source_id = :source AND m.sha256 = q.sha256
                ), cameras AS (
                    SELECT camera_model AS value, COALESCE(camera_make, '') AS make, COUNT(*) AS count
                    FROM metadata WHERE TRIM(COALESCE(camera_model, '')) <> ''
                    GROUP BY camera_model ORDER BY count DESC, value LIMIT 30
                ), apps AS (
                    SELECT source_app AS value, COUNT(*) AS count
                    FROM metadata WHERE TRIM(COALESCE(source_app, '')) <> ''
                    GROUP BY source_app ORDER BY count DESC, value LIMIT 30
                )
                SELECT 'camera' AS kind, value, make, count FROM cameras
                UNION ALL
                SELECT 'app', value, '', count FROM apps
                UNION ALL
                SELECT 'gps', '', '', COUNT(*) FROM metadata WHERE gps_lat IS NOT NULL AND gps_lon IS NOT NULL
                ORDER BY kind, count DESC, value""",
                source_params,
            ).fetchall()
        finally:
            connection.close()
        country_ranks: dict[str, catalog.CoverRank] = {}
        region_ranks: dict[tuple[str, str], catalog.CoverRank] = {}
        ranked_places = []
        for row in rows:
            rank = ranks[row["locationLabel"]]
            country = (row["countryName"] or row["locationLabel"]).strip()
            admin1 = row["admin1"].strip()
            region = admin1 if admin1 and admin1 != country else (row["city"].strip() or country)
            region_key = (country, region)
            country_ranks[country] = min(country_ranks.get(country, rank), rank)
            region_ranks[region_key] = min(region_ranks.get(region_key, rank), rank)
            ranked_places.append((row, rank, region_key))
        places = [
            {
                "locationLabel": row["locationLabel"],
                "countryCode": row["countryCode"],
                "countryName": row["countryName"],
                "admin1": row["admin1"],
                "city": row["city"],
                "count": int(row["count"]),
                "minDate": row["minDate"] or "",
                "maxDate": row["maxDate"] or "",
                "lat": round(float(row["lat"]), 4) if row["lat"] is not None else None,
                "lon": round(float(row["lon"]), 4) if row["lon"] is not None else None,
                **catalog.cover_fields(rank),
                "countryCover": catalog.cover_fields(country_ranks[region_key[0]]),
                "regionCover": catalog.cover_fields(region_ranks[region_key]),
            }
            for row, rank, region_key in ranked_places[:200]
        ]
        return {
            "gpsCount": next(row["count"] for row in facets if row["kind"] == "gps"),
            "places": places,
            "cameras": [
                {"cameraModel": row["value"], "cameraMake": row["make"], "count": row["count"]}
                for row in facets if row["kind"] == "camera"
            ],
            "sourceApps": [
                {"sourceApp": row["value"], "count": row["count"]} for row in facets if row["kind"] == "app"
            ],
        }
