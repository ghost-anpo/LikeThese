from __future__ import annotations

import base64
import hashlib
import json
import math
import re
import sqlite3
import catalog
import clipstral_index
import color_spectrum
import multimodel_insights
import sensitivity_fusion
from contextlib import closing
from pathlib import Path
from typing import Any
from task_commands import normalize_relative_path
from pattern_templates import PatternTemplates
from review_common import SHA256_RE, REGULAR_LIVE_VIDEO_SQL, _split_search_tokens


class GalleryQueries:
    def _gallery_cards(
        self, connection: sqlite3.Connection, source_id: int, rows: list[sqlite3.Row],
        active_profiles: dict[str, dict[str, Any]],
    ) -> list[dict[str, Any]]:
        shas = [row["card_sha256"] for row in rows]
        specialized = self.specialized_results(connection, source_id, shas)
        organization_map = self._organization_map(connection, source_id, shas)
        live_map: dict[str, str] = {}
        if shas:
            placeholders = ",".join("?" for _ in shas)
            for lp in connection.execute(
                f"SELECT photo_sha256, video_sha256 FROM live_photo_pairs lp "
                f"WHERE source_id = ? AND photo_sha256 IN ({placeholders}) AND {REGULAR_LIVE_VIDEO_SQL}",
                (source_id, *shas),
            ).fetchall():
                live_map[str(lp["photo_sha256"])] = str(lp["video_sha256"])
        items = []
        for row in rows:
            sha = row["card_sha256"]
            analyses = specialized.get(sha, [])
            model = self.standard_from_row(row) if row["content_status"] == "classified" else None
            paths = str(row["paths"] or row["relative_path"]).split(chr(31))
            item = {
                "sha256": sha,
                "paths": paths,
                "status": row["content_status"],
                "classificationError": row["classification_error"] or "",
                "model": model,
                "standard": self.human_standard(row["human_standard_json"], model),
                "reviewStatus": row["human_status"] or "open",
                "reviewRequired": bool(row["review_required"]),
                "contentConfidence": row["content_confidence"],
                "sensitivityConfidence": row["sensitivity_confidence"],
                "classifiedAt": row["classified_at"],
                "lastSeenAt": row["last_seen_at"],
                "takenAt": row["gallery_taken_at"] or "",
                "mtimeNs": row["mtime_ns"],
                "sizeBytes": row["size_bytes"],
                "durationSeconds": row["gallery_duration"],
                "visualRating": ("safe", "mild", "private")[row["gallery_visual_risk"]],
                "ocrPrivacy": bool(row["gallery_ocr_privacy"]),
                "width": row["gallery_width"],
                "height": row["gallery_height"],
                "cameraModel": row["gallery_camera"] or "",
                "sourceApp": row["gallery_app"] or "",
                "hasNote": bool(row["gallery_has_note"]),
                "extension": row["extension"] if row["extension"] is not None else Path(paths[0]).suffix.lower(),
                "liveVideoSha256": live_map.get(sha, ""),
                "analyses": analyses,
                "analysisStates": self.analysis_states(analyses, active_profiles),
                "specialized": self.wd_result(analyses),
                "projection": self.build_projection(row, analyses),
                "manualPrivacy": str(row["manual_privacy_tag"] or ""),
                "organization": organization_map.get(sha),
            }
            item.update(self.artwork_decision_from_row(row))
            items.append(item)
        return items

    def _cards_for_shas(
        self, connection: sqlite3.Connection, source_id: int, shas: list[str], *, active_images: bool = False,
    ) -> dict[str, dict[str, Any]]:
        if not shas:
            return {}
        placeholders = ", ".join("(?)" for _ in shas)
        active_only = "AND a.state = 'active' AND a.media_kind = 'image'"
        include_archived = """AND (a.state = 'active' OR (a.state = 'missing' AND NOT EXISTS (
            SELECT 1 FROM assets active
            WHERE active.source_id = a.source_id AND active.sha256 = a.sha256
              AND active.state = 'active'
        )))"""
        rows = connection.execute(
            f"""
            WITH selected(sha256) AS (VALUES {placeholders}), content AS (
                SELECT ? AS source_id, s.sha256, {self._GALLERY_CONTENT_COLUMNS}
                FROM selected s LEFT JOIN assets a
                  ON a.source_id = ? AND a.sha256 = s.sha256
                  {active_only if active_images else include_archived}
                GROUP BY s.sha256
            )
            {self._gallery_card_rows()}
            """,
            [*shas, source_id, source_id],
        ).fetchall()
        cards = self._gallery_cards(connection, source_id, rows, self.active_model_profiles(connection))
        return {item["sha256"]: item for item in cards}

    def semantic_cards(
        self, connection: sqlite3.Connection, source_id: int, matches: list[tuple[str, float]],
        match_sources: dict[str, str] | None = None,
    ) -> list[dict[str, Any]]:
        if not matches:
            return []
        by_sha = self._cards_for_shas(connection, source_id, [sha for sha, _ in matches])
        results = []
        for sha, score in matches:
            card = dict(by_sha[sha], semanticScore=round(score, 4))
            if match_sources and sha in match_sources:
                card["matchSource"] = match_sources[sha]
                if card["matchSource"] == "高清画面" and card["extension"].lower() in clipstral_index.VIDEO_EXTENSIONS:
                    card["matchSource"] = "视频语义"
            results.append(card)
        return results

    def list_spectrum(self, query: dict[str, list[str]]) -> dict[str, Any]:
        def value(key: str, default: str) -> str:
            return query.get(key, [default])[0]

        def choice(key: str, default: str, choices: set[str]) -> str:
            result = value(key, default)
            if result not in choices:
                raise ValueError(f"无效的色谱参数：{key}")
            return result

        def number(key: str, default: str, low: float, high: float) -> float:
            result = float(value(key, default))
            if not low <= result <= high:
                raise ValueError(f"无效的色谱参数：{key}")
            return result

        space = multimodel_insights.rating_space(value("rating", "safe"))
        mode = choice("mode", "rainbow", {"hue", "achromatic", "rainbow"})
        hue = number("hue", "0", 0, 360) % 360
        tolerance = number("tolerance", "20", 5, 60)
        purity = number("minPurity", "0", 0, 1)
        content_type = choice("type", "all", {"all", "photo", "artwork", "screenshot", "no-screenshot"})
        sort = choice("sort", "match", {"match", "purity", "hue"})
        limit = min(max(int(value("limit", "60")), 1), 200)
        scope_key = hashlib.sha256(json.dumps(
            [space, mode, hue, tolerance, purity, content_type, sort],
        ).encode()).hexdigest()
        after = value("cursor", "")
        position: tuple[float, str] | None = None
        if after:
            try:
                if len(after) > 512:
                    raise ValueError()
                signature, key, sha = json.loads(base64.urlsafe_b64decode(after))
                if (signature != scope_key or type(key) not in (int, float)
                        or not math.isfinite(key) or not SHA256_RE.fullmatch(sha)):
                    raise ValueError()
                position = (key, sha)
            except (TypeError, ValueError, OverflowError) as error:
                raise ValueError("此加载位置已失效，请刷新色谱") from error

        result = {"items": [], "total": 0, "indexedCount": 0, "libraryTotal": 0,
                  "limit": limit, "nextCursor": None}
        with closing(self.connect_readonly()) as connection:
            connection.execute("BEGIN")
            source_id = self.find_source_id(connection)
            if source_id is None:
                return result
            active = "source_id = ? AND state = 'active' AND media_kind = 'image'"
            result["libraryTotal"] = connection.execute(
                f"SELECT count(DISTINCT sha256) FROM assets WHERE {active}", (source_id,),
            ).fetchone()[0]
            if not connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'asset_color_spectrum'",
            ).fetchone():
                return result
            result["indexedCount"] = connection.execute(f"""
                SELECT count(*) FROM asset_color_spectrum s WHERE s.source_id = ?
                  AND EXISTS (SELECT 1 FROM assets WHERE {active} AND sha256 = s.sha256)
            """, (source_id, source_id)).fetchone()[0]
            if not result["indexedCount"]:
                return result

            conditions = [multimodel_insights.space_filter_sql(space, "c"), "s.purity_score >= :purity"]
            artwork = "(CASE WHEN ma.decision IS NOT NULL THEN ma.decision = 'artwork' ELSE a.content_type = 'artwork' END)"
            if content_type == "artwork":
                conditions.append(artwork)
            elif content_type in {"photo", "screenshot"}:
                conditions.append(f"a.content_type = :type AND NOT {artwork}")
            elif content_type == "no-screenshot":
                conditions.append(f"(COALESCE(a.content_type, '') <> 'screenshot' OR {artwork})")
            if mode != "rainbow":
                conditions.append("s.is_achromatic = " + ("1" if mode == "achromatic" else "0"))

            distance = "0"
            if mode == "hue":
                connection.create_function("spectrum_distance", 2, color_spectrum.matching_distance, deterministic=True)
                connection.create_function("hue_distance", 2, color_spectrum.hue_distance, deterministic=True)
                distance = ("min(hue_distance(s.dominant_hue_deg, :hue), "
                            "spectrum_distance(s.palette_json, :hue))")
                conditions.append("s.dominant_hue_deg IS NOT NULL")
            rank = {
                "match": "distance" if mode == "hue" else "coalesce(dominant_hue_deg, 361)",
                "purity": "-purity_score",
                "hue": "coalesce(dominant_hue_deg, 361)",
            }[sort]
            rows_where = "WHERE distance <= :tolerance" if mode == "hue" else ""
            ordered_where = "WHERE (sort_key > :key OR (sort_key = :key AND sha256 > :sha))" if position else ""
            # Narrow the gallery to indexed active stills before evaluating rating and type.
            # Use the standard card projection only for the page being returned.
            sql = f"""
                WITH content AS (
                    SELECT a.source_id, a.sha256, {self._GALLERY_CONTENT_COLUMNS}
                    FROM asset_color_spectrum s JOIN assets a
                      ON a.source_id = s.source_id AND a.sha256 = s.sha256
                    WHERE s.source_id = :source AND a.state = 'active' AND a.media_kind = 'image'
                    GROUP BY a.sha256
                ), colors AS MATERIALIZED (
                    SELECT c.sha256, s.palette_json, s.dominant_hue_deg, s.dominant_hex,
                        s.purity_score, s.sample_width, s.sample_height, {distance} AS distance
                    {self._GALLERY_JOINS}
                    JOIN asset_color_spectrum s ON s.source_id = c.source_id AND s.sha256 = c.sha256
                    WHERE {" AND ".join(conditions)}
                ), matched AS MATERIALIZED (
                    SELECT *, {rank} AS sort_key FROM colors {rows_where}
                ), page AS (
                    SELECT * FROM matched {ordered_where} ORDER BY sort_key, sha256 LIMIT :window
                )
                SELECT (SELECT count(*) FROM matched) AS total, page.* FROM (SELECT 1)
                LEFT JOIN page ON 1 = 1 ORDER BY sort_key, sha256
            """
            rows = connection.execute(sql, {
                "source": source_id, "purity": purity, "type": content_type, "hue": hue,
                "tolerance": tolerance, "window": limit + 1,
                "key": position[0] if position else None, "sha": position[-1] if position else None,
            }).fetchall()
            result["total"] = rows[0]["total"]
            if rows[0]["sha256"] is None:
                return result
            page = rows[:limit]
            by_sha = self._cards_for_shas(connection, source_id, [row["sha256"] for row in page], active_images=True)
            cards = []
            for row in page:
                card = by_sha[row["sha256"]]
                if not card["width"] or not card["height"]:
                    card.update(width=row["sample_width"], height=row["sample_height"])
                card.update(dominantHex=row["dominant_hex"], palette=json.loads(row["palette_json"]),
                            purityScore=row["purity_score"], dominantHueDeg=row["dominant_hue_deg"])
                cards.append(card)
            result["items"] = cards
            if len(rows) > limit:
                last = page[-1]
                result["nextCursor"] = base64.urlsafe_b64encode(json.dumps(
                    [scope_key, last["sort_key"], last["sha256"]],
                ).encode()).decode()
        return result

    @staticmethod
    def _standalone_media(alias):
        # The paired video is normally shown inside the photo. Keep a separately
        # sensitive clip discoverable under its own privacy classification.
        return (f"(NOT EXISTS (SELECT 1 FROM live_photo_pairs lp WHERE lp.source_id = {alias}.source_id "
                f"AND lp.video_sha256 = {alias}.sha256) OR {multimodel_insights.space_filter_sql('nsfw', alias)})")

    def list_gallery(
        self, status: str, content_type: str, album: str, search: str,
        sort: str, limit: int, offset: int, analysis_kind: str = "", evidence_tag: str = "",
        analysis_status: str = "all", artwork_presence: str = "", manual_artwork: str = "",
        sha_only: bool = False, conflict: bool = False, manual_privacy: str = "",
        classification: str = "all", hide_unanalyzed: bool = False, has_note: bool = False,
        date_source: str = "metadata", date_year: str = "", date_month: str = "",
        date_day: str = "", date_unknown: bool = False, color: str = "",
        location: str = "", camera: str = "", has_gps: str = "", source_app: str | tuple[str, ...] = "",
        judgment: str = "", nsfw_level: str = "", person_id: str = "", cross_filter: str = "",
        space: str = "all", cursor: str | None = None, *,
        dates: str = "", category: str = "", covers: bool = True, visual_rating: bool = False,
        matching_shas: bool = False, ranked: dict[str, dict[str, Any]] | None = None,
        ordered_all: bool = False,
        skip_total: bool = False,
        within_dates: tuple[tuple[str, str, str, str, bool], ...] = (),
        ocr_only: bool = False, media_kind: str = "", focus_sha: str = "", album_location: str = "",
        event_shas: list[str] | None = None, sort_ranked: bool = False, omit_screenshots: bool = False,
        overview_patterns: PatternTemplates | None = None,
    ) -> dict[str, Any]:
        if status not in {"all", "classified", "pending", "error", "unsupported"}:
            raise ValueError("未知分类状态")
        if classification and classification not in catalog.CLASSIFICATION_SCOPES:
            raise ValueError("未知分类范围")
        if content_type not in {"", "photo", "artwork", "screenshot", "game", "meme", "document", "figure", "mixed", "unknown"}:
            raise ValueError("未知内容类型")
        if media_kind not in {"", "image", "video"}:
            raise ValueError("未知媒体类型")
        if color and color not in catalog.PRIMARY_COLOR_BUCKETS:
            raise ValueError("未知颜色")
        if artwork_presence not in {"", "dominant", "embedded", "absent", "unknown"}:
            raise ValueError("未知绘画存在状态")
        if manual_artwork not in {"", "unset", "artwork", "not_artwork"}:
            raise ValueError("未知人工 artwork 状态")
        if sort not in {"recent", "oldest", "path-asc", "path-desc", "content-desc", "sensitivity-desc", "aesthetic-desc", "sharpness-asc",
                        "taken_desc", "taken_asc", "mtime_desc", "mtime_asc", "aesthetic_desc", "aesthetic_asc", "size_desc", "size_asc"}:
            raise ValueError("未知排序方式")
        if analysis_kind and not re.fullmatch(r"[a-z0-9_]{1,64}", analysis_kind):
            raise ValueError("模型证据筛选无效")
        if analysis_status not in {"all", "current", "not_run", "needs_rerun", "failed"}:
            raise ValueError("模型识别状态筛选无效")
        if analysis_status != "all" and not analysis_kind:
            raise ValueError("请先选择识别模型")
        if evidence_tag and (len(evidence_tag) > 180 or any(ord(character) < 32 for character in evidence_tag)):
            raise ValueError("模型标签筛选无效")
        album = normalize_relative_path(album)
        limit = min(max(limit, 1), 200)
        offset = max(offset, 0)
        if category and category not in catalog.MAIN_CATEGORIES:
            raise ValueError("未知大类")
        if dates not in {"", "taken", "unknown", "mtime"}:
            raise ValueError("未知日期来源")
        connection = self.connect_readonly()
        try:
            connection.execute("BEGIN")
            source_id = self.source_id(connection)
            active_profiles = self.active_model_profiles(connection) if analysis_kind or not (dates or matching_shas) else {}
            conditions = [self._standalone_media("a")]
            parameters: list[Any] = [source_id]
            cross_condition, cross_parameters = multimodel_insights.cross_filter_sql(
                cross_filter, source_id, "a",
            )
            if cross_condition:
                conditions.append(cross_condition)
                parameters.extend(cross_parameters)
            # The overview needs these same verdicts for shielding and sheet access.
            # Only use an exact snapshot, never the stale-while-refreshing pattern view.
            visible = None
            if (ordered_all or matching_shas) and overview_patterns and not self.sub_scope and space in ("safe", "mild", "private"):
                overview_patterns.visibility_for(connection, source_id)
                visible = overview_patterns.current_members(connection, source_id, space)
            if visible is None:
                conditions.append(multimodel_insights.space_filter_sql(space))
            if focus_sha:
                if not SHA256_RE.fullmatch(focus_sha):
                    raise ValueError("无效的图片定位")
                conditions.append("a.sha256 = ?")
                parameters.append(focus_sha)
            if event_shas is not None:
                conditions.append("a.sha256 IN (SELECT value FROM json_each(?))")
                parameters.append(json.dumps(event_shas))
            if media_kind:
                conditions.append("a.media_kind = ?")
                parameters.append(media_kind)
            if judgment:
                conditions.append(multimodel_insights.judgment_sql(judgment, "a"))
            if ocr_only:
                conditions.append(multimodel_insights.ocr_privacy_sql("a"))
            if category:
                conditions.append(
                    "EXISTS (SELECT 1 FROM (" + catalog.ORGANIZATION_PROJECTION_SQL + ") q "
                    "WHERE q.source_id = a.source_id AND q.sha256 = a.sha256 AND q.category = ?)"
                )
                parameters.extend([source_id, source_id, category])
            if classification and classification != "all":
                conditions.append(catalog.classification_scope_condition(classification, "a"))
            if hide_unanalyzed:
                conditions.append(catalog.analyzed_or_unsupported_condition("c", "a"))
            if has_note:
                conditions.append(
                    "EXISTS (SELECT 1 FROM memory_notes mn WHERE mn.source_id = a.source_id "
                    "AND mn.sha256 = a.sha256 AND mn.note <> '')"
                )
            if color:
                conditions.append(
                    "EXISTS (SELECT 1 FROM asset_colors ac WHERE ac.source_id = a.source_id "
                    "AND ac.sha256 = a.sha256 AND ac.primary_color = ?)"
                )
                parameters.append(color)
            if album_location:
                conditions.append(
                    "EXISTS (SELECT 1 FROM asset_metadata am WHERE am.source_id = a.source_id "
                    "AND am.sha256 = a.sha256 AND am.location_label = ?)"
                )
                parameters.append(album_location)
            if location:
                selected_location = location
                escaped_loc = selected_location.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                loc_prefix = f"{escaped_loc} · %"
                conditions.append(
                    "EXISTS (SELECT 1 FROM asset_metadata am WHERE am.source_id = a.source_id "
                    "AND am.sha256 = a.sha256 AND ("
                    "am.location_label = ? OR COALESCE(am.location_label, '') LIKE ? ESCAPE '\\' "
                    "OR am.country_name = ? OR am.admin1 = ? OR am.city = ?))"
                )
                parameters.extend([selected_location, loc_prefix, selected_location, selected_location, selected_location])
            if camera:
                conditions.append(
                    "EXISTS (SELECT 1 FROM asset_metadata am WHERE am.source_id = a.source_id "
                    "AND am.sha256 = a.sha256 AND am.camera_model = ?)"
                )
                parameters.append(camera)
            if source_app:
                conditions.append(
                    "EXISTS (SELECT 1 FROM asset_metadata am WHERE am.source_id = a.source_id "
                    "AND am.sha256 = a.sha256 AND am.source_app IN (SELECT value FROM json_each(?)))"
                )
                parameters.append(json.dumps([source_app] if isinstance(source_app, str) else source_app))
            if has_gps == "1":
                conditions.append(
                    "EXISTS (SELECT 1 FROM asset_metadata am WHERE am.source_id = a.source_id "
                    "AND am.sha256 = a.sha256 AND am.gps_lat IS NOT NULL AND am.gps_lon IS NOT NULL)"
                )
            elif has_gps == "0":
                conditions.append(
                    "NOT EXISTS (SELECT 1 FROM asset_metadata am WHERE am.source_id = a.source_id "
                    "AND am.sha256 = a.sha256 AND am.gps_lat IS NOT NULL AND am.gps_lon IS NOT NULL)"
                )
            if nsfw_level:
                nsfw_sql = catalog.nsfw_level_condition(nsfw_level, "a")
                if nsfw_sql:
                    conditions.append(nsfw_sql)
            person_assets = ""
            if person_id:
                if not re.fullmatch(r"[0-9]{1,18}", person_id):
                    raise ValueError("人物编号无效")
                # Restrict the input to the gallery aggregates using the cluster index.
                person_assets = """AND sha256 IN (
                    SELECT sha256 FROM face_detections WHERE source_id = ? AND cluster_id = ?
                )"""
                parameters[1:1] = [source_id, int(person_id)]
            for basis, year, month, day, unknown in (
                (date_source, date_year, date_month, date_day, date_unknown), *within_dates,
            ):
                if basis not in {"metadata", "file-mtime"}:
                    raise ValueError("未知日期来源")
                if year and not re.fullmatch(r"[0-9]{4}", year):
                    raise ValueError("日期年份无效")
                if month and not re.fullmatch(r"(0[1-9]|1[0-2])", month):
                    raise ValueError("日期月份无效")
                if day and not re.fullmatch(r"(0[1-9]|[12][0-9]|3[01])", day):
                    raise ValueError("日期日无效")
                valid = self._valid_taken_at("am_sort")
                if unknown:
                    conditions.append("0 = 1" if basis == "file-mtime" else f"NOT ({valid})")
                elif year:
                    if basis == "file-mtime":
                        stamp = "strftime('%Y-%m-%d', a.mtime_ns / 1000000000, 'unixepoch')"
                    else:
                        stamp = "am_sort.taken_at"
                        conditions.append(valid)
                    for start, length, value in ((1, 4, year), (6, 2, month), (9, 2, day)):
                        if value:
                            conditions.append(f"substr({stamp}, {start}, {length}) = ?")
                            parameters.append(value)
            if status != "all":
                conditions.append("c.content_status = ?")
                parameters.append(status)
            if content_type or omit_screenshots:
                effective_artwork = (
                    "CASE WHEN ma.decision IS NOT NULL THEN ma.decision = 'artwork' "
                    "ELSE a.content_type = 'artwork' END"
                )
                if omit_screenshots:
                    conditions.append(f"(({effective_artwork}) OR a.content_type NOT IN ('screenshot', 'unknown', 'mixed', ''))")
            if content_type:
                if content_type == "artwork":
                    conditions.append(f"({effective_artwork})")
                else:
                    conditions.append(f"a.content_type = ? AND NOT ({effective_artwork})")
                    parameters.append(content_type)
            if artwork_presence:
                conditions.append("a.artwork_presence = ?")
                parameters.append(artwork_presence)
            if manual_artwork == "unset":
                conditions.append("ma.decision IS NULL")
            elif manual_artwork:
                conditions.append("ma.decision = ?")
                parameters.append(manual_artwork)
            if manual_privacy == "unset":
                conditions.append("mp.tag IS NULL")
            elif manual_privacy:
                if manual_privacy not in catalog.MANUAL_PRIVACY_TAGS:
                    raise ValueError("未知人工隐私标记")
                conditions.append("mp.tag = ?")
                parameters.append(manual_privacy)
            if album:
                escaped_album = album.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                conditions.append(
                    "EXISTS (SELECT 1 FROM assets ap WHERE ap.source_id = a.source_id AND ap.sha256 = a.sha256 "
                    "AND ap.state = 'active' AND (ap.relative_path = ? OR ap.relative_path LIKE ? ESCAPE '\\'))"
                )
                parameters.extend([album, escaped_album + "/%"])
            for token in _split_search_tokens(search):
                escaped_search = token.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                pattern = f"%{escaped_search}%"
                conditions.append(
                    "(COALESCE(a.summary, '') LIKE ? ESCAPE '\\' "
                    "OR COALESCE(a.content_type, '') LIKE ? ESCAPE '\\' "
                    "OR COALESCE(a.capture_type, '') LIKE ? ESCAPE '\\' "
                    "OR COALESCE(a.visual_medium, '') LIKE ? ESCAPE '\\' "
                    "OR COALESCE(a.artwork_presence, '') LIKE ? ESCAPE '\\' "
                    "OR COALESCE(a.purpose_tags_json, '') LIKE ? ESCAPE '\\' "
                    "OR COALESCE(a.subject_tags_json, '') LIKE ? ESCAPE '\\' "
                    "OR COALESCE(a.scene_tags_json, '') LIKE ? ESCAPE '\\' "
                    "OR EXISTS (SELECT 1 FROM assets sp WHERE sp.source_id = a.source_id "
                    "AND sp.sha256 = a.sha256 AND sp.state = 'active' "
                    "AND sp.relative_path LIKE ? ESCAPE '\\') "
                    "OR EXISTS (SELECT 1 FROM specialized_analysis ss "
                    "WHERE ss.source_id = a.source_id AND ss.sha256 = a.sha256 "
                    "AND (ss.analysis_kind LIKE ? ESCAPE '\\' OR ss.model_id LIKE ? ESCAPE '\\' "
                    "OR COALESCE(ss.rating, '') LIKE ? ESCAPE '\\' "
                    "OR COALESCE(ss.general_tags_json, '') LIKE ? ESCAPE '\\' "
                    "OR COALESCE(ss.character_tags_json, '') LIKE ? ESCAPE '\\' "
                    "OR COALESCE(CASE WHEN ss.analysis_kind = 'vlm_safety_arbiter' THEN json_remove(ss.result_json, '$.reason') ELSE ss.result_json END, '') LIKE ? ESCAPE '\\')) "
                    "OR EXISTS (SELECT 1 FROM memory_notes mn "
                    "WHERE mn.source_id = a.source_id AND mn.sha256 = a.sha256 "
                    "AND mn.note <> '' AND mn.note LIKE ? ESCAPE '\\') "
                    "OR EXISTS (SELECT 1 FROM asset_metadata am "
                    "WHERE am.source_id = a.source_id AND am.sha256 = a.sha256 "
                    "AND (COALESCE(am.taken_at, '') LIKE ? ESCAPE '\\' "
                    "OR COALESCE(am.location_label, '') LIKE ? ESCAPE '\\' "
                    "OR COALESCE(am.country_name, '') LIKE ? ESCAPE '\\' "
                    "OR COALESCE(am.admin1, '') LIKE ? ESCAPE '\\' "
                    "OR COALESCE(am.city, '') LIKE ? ESCAPE '\\' "
                    "OR COALESCE(am.camera_model, '') LIKE ? ESCAPE '\\' "
                    "OR COALESCE(am.lens_model, '') LIKE ? ESCAPE '\\' "
                    "OR COALESCE(am.source_app, '') LIKE ? ESCAPE '\\')) "
                    "OR EXISTS (SELECT 1 FROM asset_ocr_text ao "
                    "WHERE ao.source_id = a.source_id AND ao.sha256 = a.sha256 "
                    "AND ao.full_text LIKE ? ESCAPE '\\'))"
                )
                parameters.extend([pattern] * 25)
            if analysis_kind and analysis_status != "all":
                profile = active_profiles.get(analysis_kind)
                if profile:
                    exact = (
                        "SELECT 1 FROM specialized_analysis sk WHERE sk.source_id = a.source_id "
                        "AND sk.sha256 = a.sha256 AND sk.analysis_kind = ? "
                        "AND sk.model_id = ? AND sk.model_revision = ? "
                        "AND sk.preprocessing_version = ? AND sk.result_schema_version = ?"
                    )
                    exact_parameters = [
                        analysis_kind, profile["modelId"], profile["modelRevision"],
                        profile["preprocessingVersion"], profile["resultSchemaVersion"],
                    ]
                    if analysis_status == "current":
                        conditions.append(f"EXISTS ({exact} AND sk.status = 'succeeded')")
                        parameters.extend(exact_parameters)
                    elif analysis_status == "failed":
                        conditions.append(f"EXISTS ({exact} AND sk.status = 'error')")
                        parameters.extend(exact_parameters)
                    elif analysis_status == "not_run":
                        conditions.append(
                            "NOT EXISTS (SELECT 1 FROM specialized_analysis sk WHERE "
                            "sk.source_id = a.source_id AND sk.sha256 = a.sha256 "
                            "AND sk.analysis_kind = ?)"
                        )
                        parameters.append(analysis_kind)
                    else:
                        conditions.append(
                            f"NOT EXISTS ({exact}) AND EXISTS (SELECT 1 FROM specialized_analysis old "
                            "WHERE old.source_id = a.source_id AND old.sha256 = a.sha256 "
                            "AND old.analysis_kind = ?)"
                        )
                        parameters.extend([*exact_parameters, analysis_kind])
                elif analysis_status in {"current", "not_run", "failed"}:
                    status_value = "succeeded" if analysis_status == "current" else "error"
                    predicate = "NOT EXISTS" if analysis_status == "not_run" else "EXISTS"
                    conditions.append(
                        f"{predicate} (SELECT 1 FROM specialized_analysis sk WHERE sk.source_id = a.source_id "
                        "AND sk.sha256 = a.sha256 AND sk.analysis_kind = ?"
                        + ("" if analysis_status == "not_run" else " AND sk.status = ?") + ")"
                    )
                    parameters.append(analysis_kind)
                    if analysis_status != "not_run":
                        parameters.append(status_value)
                else:
                    conditions.append("0 = 1")
            if evidence_tag:
                tag_condition, tag_parameters = self.evidence_tag_condition(evidence_tag)
                conditions.append(tag_condition)
                parameters.extend(tag_parameters)
            if conflict:
                conditions.append(sensitivity_fusion.conflict_sql("a"))
            where_sql = " AND ".join(conditions)
            # Share the representative asset and all filters across cards, counts and dates.
            # Membership is independent of which path represents a hash.
            # Restrict before grouping so a 200-item album does not aggregate every path.
            ranked_assets = ""
            if ranked is not None:
                ranked_assets = "AND sha256 IN (SELECT value FROM json_each(?))"
                parameters.insert(1, json.dumps(list(ranked)))
            if matching_shas and visible is not None and len(conditions) == 1 and not person_assets and ranked is None:
                # The only remaining condition is standalone media, keyed by source and hash.
                rows = connection.execute(
                    "SELECT DISTINCT a.sha256 FROM assets a WHERE a.source_id=? AND a.state='active' AND "
                    + where_sql, parameters,
                )
                return {"sha256s": visible.intersection(row[0] for row in rows)}
            scope_sql = f"""
                WITH content AS (
                    SELECT source_id, sha256, {self._GALLERY_CONTENT_COLUMNS}
                    FROM assets WHERE source_id = ? AND state = 'active' {ranked_assets} {person_assets} GROUP BY sha256
                )
            """
            matched_sql = self._GALLERY_JOINS + " WHERE " + where_sql
            if dates:
                return self._gallery_dates(connection, source_id, dates, covers, scope_sql, matched_sql, parameters,
                                           visual_rating=visual_rating)
            taken = f"CASE WHEN {self._valid_taken_at('am_sort')} THEN am_sort.taken_at END"
            aesthetic = (
                "COALESCE((SELECT CAST(json_extract(sa_q.result_json, '$.aestheticScore') AS REAL) "
                "FROM specialized_analysis sa_q WHERE sa_q.source_id = a.source_id AND sa_q.sha256 = a.sha256 "
                "AND sa_q.analysis_kind = 'aesthetic_quality' AND sa_q.status = 'succeeded' "
                "ORDER BY sa_q.analyzed_at DESC, sa_q.id DESC LIMIT 1), -1)"
            )
            legacy_date = (
                "COALESCE(NULLIF(am_sort.taken_at, ''), "
                "strftime('%Y-%m-%dT%H:%M:%S', a.mtime_ns / 1000000000, 'unixepoch'), '')"
            )
            sort_key, direction = {
                "recent": (legacy_date, "DESC"),
                "oldest": (legacy_date, "ASC"),
                "taken_desc": (f"COALESCE({taken}, '')", "DESC"),
                "taken_asc": (f"COALESCE({taken}, '~')", "ASC"),
                "mtime_desc": ("a.mtime_ns", "DESC"),
                "mtime_asc": ("a.mtime_ns", "ASC"),
                "size_desc": ("a.size_bytes", "DESC"),
                "size_asc": ("a.size_bytes", "ASC"),
                "path-asc": ("lower(a.relative_path)", "ASC"),
                "path-desc": ("lower(a.relative_path)", "DESC"),
                "content-desc": ("COALESCE(a.content_confidence, -1)", "DESC"),
                "sensitivity-desc": ("COALESCE(a.sensitivity_confidence, -1)", "DESC"),
                "aesthetic_desc": (aesthetic, "DESC"),
                "aesthetic_asc": (aesthetic, "ASC"),
                "aesthetic-desc": (aesthetic, "DESC"),
                "sharpness-asc": (
                    "COALESCE((SELECT CAST(json_extract(sa_q.result_json, '$.sharpnessScore') AS REAL) "
                    "FROM specialized_analysis sa_q WHERE sa_q.source_id = a.source_id AND sa_q.sha256 = a.sha256 "
                    "AND sa_q.analysis_kind = 'aesthetic_quality' AND sa_q.status = 'succeeded' "
                    "ORDER BY sa_q.analyzed_at DESC, sa_q.id DESC LIMIT 1), 999)", "ASC"
                ),
            }[sort]
            order_by = f"{sort_key} {direction}, a.sha256 ASC"
            if ordered_all and not matching_shas:
                month = ("strftime('%Y-%m', a.mtime_ns / 1000000000, 'unixepoch')"
                         if sort.startswith("mtime") else f"substr({legacy_date}, 1, 7)")
                statement = scope_sql + f"SELECT a.sha256, {month} " + matched_sql
                if ranked is not None and not sort_ranked:
                    by_sha = dict(connection.execute(statement, parameters))
                    rows = ((sha, by_sha[sha]) for sha in ranked if sha in by_sha)
                else:
                    rows = connection.execute(statement + f" ORDER BY {order_by}", parameters)
                shas, months = [], []
                for sha, stamp in rows:
                    if visible is not None and sha not in visible:
                        continue
                    shas.append(sha)
                    months.append(stamp or "")
                return {"sha256s": shas, "months": months}
            if matching_shas or ranked is not None:
                ordered_matches = [row[0] for row in connection.execute(
                    scope_sql + "SELECT a.sha256 " + matched_sql + (f" ORDER BY {order_by}" if sort_ranked and not matching_shas else ""), parameters,
                )]
                if matching_shas:
                    matches = set(ordered_matches)
                    return {"sha256s": matches if visible is None else matches & visible}
                if sort_ranked:
                    ordered = [ranked[sha] for sha in ordered_matches]
                else:
                    matched = set(ordered_matches)
                    ordered = [item for sha, item in ranked.items() if sha in matched]
                if sha_only:
                    return {"sha256s": [item["sha256"] for item in ordered], "cappedAt": 200}
                return {"total": len(ordered), "offset": offset, "limit": limit,
                        "items": ordered[offset:offset + limit],
                        "nextOffset": offset + limit if offset + limit < len(ordered) else None}

            page_where = where_sql
            page_parameters = list(parameters)
            scope_key = hashlib.sha256(json.dumps([sort, where_sql, parameters]).encode()).hexdigest()
            if cursor is not None:
                offset = 0
                if cursor:
                    try:
                        if len(cursor) > 4096:
                            raise ValueError()
                        signature, key, sha = json.loads(base64.urlsafe_b64decode(cursor))
                        if signature != scope_key or type(key) not in (int, float, str) or not re.fullmatch(r"[0-9a-f]{64}", sha):
                            raise ValueError()
                    except (TypeError, ValueError) as error:
                        raise ValueError("此加载位置已失效，请刷新图库") from error
                    comparison = "<" if direction == "DESC" else ">"
                    page_where += f" AND ({sort_key} {comparison} ? OR ({sort_key} = ? AND a.sha256 > ?))"
                    page_parameters.extend([key, key, sha])
            if sha_only:
                rows = connection.execute(
                    scope_sql + "SELECT a.sha256 " + matched_sql + f" ORDER BY {order_by} LIMIT 200",
                    parameters,
                )
                return {"sha256s": [str(row["sha256"]) for row in rows], "cappedAt": 200}
            # Sort compact rows first. Only hydrate the current page with model results,
            # privacy projections and paths. Infinite scrolling already has the total.
            need_total = not (skip_total and cursor)
            count_sql = ", COUNT(*) OVER () AS matches" if need_total and not cursor else ""
            page_sql = scope_sql + f""", page AS MATERIALIZED (
                SELECT c.*, {sort_key} AS gallery_sort_key {count_sql}
                {self._GALLERY_JOINS} WHERE {page_where} ORDER BY {order_by} LIMIT ? OFFSET ?
            ) """
            card_sql = self._gallery_card_rows().replace("FROM content c", "FROM page c").replace(
                "SELECT a.*", "SELECT c.gallery_sort_key" + (", c.matches" if count_sql else "") + ", a.*", 1)
            rows = connection.execute(
                page_sql + card_sql + f" ORDER BY c.gallery_sort_key {direction}, c.sha256 ASC",
                [*page_parameters, limit + 1, offset],
            ).fetchall()
            total = None
            if need_total:
                if cursor or (offset and not rows):
                    total = connection.execute(scope_sql + "SELECT COUNT(*) " + matched_sql, parameters).fetchone()[0]
                else:
                    total = rows[0]["matches"] if rows else 0
            next_cursor = None
            if len(rows) > limit:
                rows = rows[:limit]
                last = rows[-1]
                next_cursor = base64.urlsafe_b64encode(json.dumps(
                    [scope_key, last["gallery_sort_key"], last["card_sha256"]]
                ).encode()).decode()
            items = self._gallery_cards(connection, source_id, rows, active_profiles)
            return {"total": total, "offset": offset, "limit": limit,
                    "items": items, "nextCursor": next_cursor}
        finally:
            connection.close()

    def _gallery_dates(
        self, connection: sqlite3.Connection, source_id: int, dates: str, covers: bool,
        scope_sql: str, matched_sql: str, parameters: list[Any],
        *, visual_rating: bool,
    ) -> dict[str, Any]:
        valid = self._valid_taken_at("am_sort")
        taken = f"CASE WHEN {valid} THEN substr(am_sort.taken_at, 1, 7) END"
        month = (
            "strftime('%Y-%m', a.mtime_ns / 1000000000, 'unixepoch')" if dates == "mtime"
            else "NULL" if dates == "unknown" else taken
        )
        # Do not select a cover from the private space, including when browsing 全部.
        cover_space = "safe" if visual_rating else "sfw"
        safe = f"CASE WHEN {multimodel_insights.space_filter_sql(cover_space)} THEN a.sha256 END" if covers else "NULL"
        grouped = connection.execute(
            scope_sql + f"""SELECT {month} AS month, COUNT(*) AS count,
                SUM(CASE WHEN {valid} THEN 0 ELSE 1 END) AS unknown_count,
                GROUP_CONCAT({safe}) AS candidates """ + matched_sql
            + (f" AND NOT ({valid})" if dates == "unknown" else "")
            + " GROUP BY month ORDER BY month DESC",
            parameters,
        ).fetchall()
        candidates = {row["month"] or "unknown": row["candidates"].split(",")
                      for row in grouped if row["candidates"]}
        ranks = catalog.best_cover_ranks(connection, source_id, candidates, visual_rating=visual_rating)
        months, years = [], {}
        unknown = sum(row["unknown_count"] for row in grouped)
        for row in grouped:
            if not row["month"]:
                continue
            year, month_number = row["month"].split("-")
            entry = {"year": year, "month": month_number, "count": row["count"]}
            if covers:
                cover = ranks.get(row["month"])
                entry.update(yearMonth=row["month"], coverSha256=cover[-1] if cover and not cover[0] else "")
            months.append(entry)
            years[year] = years.get(year, 0) + row["count"]
        unknown_cover = ranks.get("unknown") if dates != "mtime" else None
        return {
            "source": "file-mtime" if dates == "mtime" else "metadata",
            "timeBasis": dates,
            "years": [{"year": year, "count": count} for year, count in years.items()],
            "months": months,
            "unknown": unknown,
            "unknownCoverSha256": unknown_cover[-1] if unknown_cover and not unknown_cover[0] else "",
            "resultCount": sum(row["count"] for row in grouped),
            "notes": ["按文件修改时间统计。" if dates == "mtime" else "按拍摄日期统计，缺少有效日期的内容单列。"],
        }

    def list_dates(
        self, source: str = "metadata", album: str = "", classification: str = "all",
        hide_unanalyzed: bool = False, category: str = "", space: str = "all",
        **filters: Any,
    ) -> dict[str, Any]:
        """Date overview through the gallery scope, including legacy album callers."""
        bases = {"metadata": "taken", "file-mtime": "mtime", "taken": "taken", "mtime": "mtime", "unknown": "unknown"}
        if source not in bases:
            raise ValueError("未知日期来源")
        report = self.list_gallery(
            filters.pop("status", "all"), filters.pop("content_type", ""), album,
            filters.pop("search", ""), filters.pop("sort", "taken_desc"), 1, 0,
            classification=classification, hide_unanalyzed=hide_unanalyzed, category=category,
            space=space, dates=bases[source], covers=filters.pop("covers", source not in {"metadata", "file-mtime"}),
            **filters,
        )
        return dict(report, scope={"album": album, "classification": classification,
                                   "hideUnanalyzed": hide_unanalyzed, "category": category})
