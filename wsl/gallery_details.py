from __future__ import annotations

import json
import sqlite3
import catalog
import apple_metadata_importer
import multimodel_insights
import text_scanner
import perceptual_hash
from contextlib import closing
from pathlib import Path
from typing import Any
from ai_tool_registry import ToolSpec, TOOLS
from task_commands import normalize_relative_path
from catalog import utc_now
from review_common import SHA256_RE, REGULAR_LIVE_VIDEO_SQL, MEMORY_NOTE_MAX, SIMILAR_SCAN_BUDGET


class GalleryDetails:
    def _similar_details(
        self, connection: sqlite3.Connection, source_id: int, shas: list[str],
    ) -> dict[str, dict[str, Any]]:
        """Batch-load paths/date/size/hash for a bounded set of SHAs.

        Called only for the target and the already-selected candidate page, so
        the common case never runs a per-row path subquery over the whole
        library.
        """
        unique: list[str] = []
        for sha in shas:
            if sha and sha not in unique:
                unique.append(sha)
        if not unique:
            return {}
        placeholders = ",".join("?" for _ in unique)
        rows = connection.execute(
            f"""SELECT a.sha256 AS sha256, a.relative_path AS relative_path,
                       a.size_bytes AS size_bytes, a.mtime_ns AS mtime_ns,
                       a.extension AS extension, am.taken_at AS taken_at,
                       p.hash_hex AS hash_hex
                  FROM assets a
                  LEFT JOIN asset_metadata am
                    ON am.source_id = a.source_id AND am.sha256 = a.sha256
                  LEFT JOIN perceptual_hashes p
                    ON p.source_id = a.source_id AND p.sha256 = a.sha256 AND p.algorithm = ?
                 WHERE a.source_id = ? AND a.sha256 IN ({placeholders}) AND a.state = 'active'
                 ORDER BY a.sha256, a.relative_path""",
            [perceptual_hash.ALGORITHM, source_id, *unique],
        ).fetchall()
        details: dict[str, dict[str, Any]] = {}
        sensitivity = catalog.cover_candidate_ranks(connection, source_id, unique)
        for row in rows:
            sha = str(row["sha256"])
            entry = details.setdefault(sha, {
                "sha256": sha, "paths": [], "isSensitive": sensitivity[sha][0], "sizeBytes": int(row["size_bytes"]),
                "mtimeNs": int(row["mtime_ns"]), "extension": str(row["extension"] or ""),
                "takenAt": None, "hash": str(row["hash_hex"] or ""),
            })
            entry["paths"].append(str(row["relative_path"]))
            taken = str(row["taken_at"] or "").strip()
            if len(taken) >= 4 and taken[:4].isdigit():
                entry["takenAt"] = taken
        return details

    def list_similar(
        self, sha256: str, album: str = "", classification: str = "all",
        hide_unanalyzed: bool = False, max_distance: int = 6, limit: int = 12,
        offset: int = 0, scan_budget: int = SIMILAR_SCAN_BUDGET, *, space: str = "all",
    ) -> dict[str, Any]:
        """Read-only perceptual-hash candidates for one content SHA.

        Uses only already-stored hashes: it never starts a model or hashes
        originals.  SHA-identical paths are reported separately from
        perceptually similar (different SHA) candidates, and the distance is a
        candidate ranking, never a "correctness" score.

        The comparison is a *bounded* scan: at most ``scan_budget`` scoped
        hashes are compared in one query, and only the returned page loads its
        paths, capture date and size (one batch query).  When the scoped set is
        larger than the budget the response sets ``scanTruncated`` so a huge
        library never turns into an unbounded O(N) request.
        """
        if not SHA256_RE.fullmatch(sha256):
            raise ValueError("无效的 SHA-256")
        if max_distance < 0 or max_distance > 16:
            raise ValueError("相似阈值无效")
        limit = min(max(int(limit), 1), 50)
        offset = max(int(offset), 0)
        scan_budget = min(max(int(scan_budget), 1), 50000)
        album = normalize_relative_path(album)
        if classification and classification not in catalog.CLASSIFICATION_SCOPES:
            raise ValueError("未知分类范围")
        scope = {"album": album, "classification": classification,
                 "hideUnanalyzed": hide_unanalyzed}
        score_note = (
            "分数为感知哈希距离，仅用于候选排序，不代表正确率；SHA 完全相同与感知相似分开显示。"
        )
        connection = self.connect()
        try:
            source_id = self.source_id(connection)
            target = connection.execute(
                "SELECT hash_hex FROM perceptual_hashes WHERE source_id = ? AND sha256 = ? "
                "AND algorithm = ?",
                (source_id, sha256, perceptual_hash.ALGORITHM),
            ).fetchone()
            target_paths = [
                str(row["relative_path"]) for row in connection.execute(
                    "SELECT relative_path FROM assets WHERE source_id = ? AND sha256 = ? "
                    "AND state = 'active' ORDER BY relative_path",
                    (source_id, sha256),
                ).fetchall()
            ]
            identical = [{"sha256": sha256, "path": path} for path in target_paths[1:]]
            target_detail = self._similar_details(connection, source_id, [sha256]).get(
                sha256, {
                    "sha256": sha256, "paths": target_paths, "sizeBytes": None,
                    "mtimeNs": None, "extension": "", "takenAt": None, "hash": "",
                },
            )
            if target is None:
                return {
                    "ready": False, "algorithm": perceptual_hash.ALGORITHM,
                    "sha256": sha256, "paths": target_paths, "target": target_detail,
                    "reason": "该内容尚未生成感知哈希；请先运行 hash-scan（不自动启动模型）。",
                    "identical": identical, "candidates": [], "missingHash": 0,
                    "candidateTotal": 0, "offset": offset, "limit": limit,
                    "scanned": 0, "scanBudget": scan_budget, "scanTruncated": False,
                    "scoreNote": score_note, "scope": scope,
                    "performanceNote": "只读取已存储的感知哈希；目标缺哈希时仅返回相同内容的路径，不启动模型、不重新哈希原图。",
                }
            content = (
                "SELECT sha256, COALESCE("
                "MIN(CASE WHEN classification_status = 'classified' THEN id END), "
                "MIN(CASE WHEN classification_status = 'error' THEN id END), "
                "MIN(CASE WHEN classifier_supported = 1 THEN id END), MIN(id)) AS asset_id, "
                "CASE WHEN SUM(classification_status = 'classified') > 0 THEN 'classified' "
                "WHEN SUM(classification_status = 'error') > 0 THEN 'error' "
                "WHEN SUM(classifier_supported = 1) > 0 THEN 'pending' ELSE 'unsupported' END "
                "AS content_status "
                "FROM assets WHERE source_id = ? AND state = 'active' GROUP BY sha256"
            )
            scope_conditions = ["a.media_kind = 'image'", multimodel_insights.space_filter_sql(space)]
            scope_parameters: list[Any] = []
            if classification and classification != "all":
                scope_conditions.append(catalog.classification_scope_condition(classification, "a"))
            if hide_unanalyzed:
                scope_conditions.append(catalog.analyzed_or_unsupported_condition("c", "a"))
            if album:
                escaped = album.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                scope_conditions.append(
                    "EXISTS (SELECT 1 FROM assets ap WHERE ap.source_id = a.source_id "
                    "AND ap.sha256 = a.sha256 AND ap.state = 'active' "
                    "AND (ap.relative_path = ? OR ap.relative_path LIKE ? ESCAPE '\\'))"
                )
                scope_parameters.extend([album, escaped + "/%"])
            scope_sql = (" AND " + " AND ".join(scope_conditions)) if scope_conditions else ""
            scan_rows = connection.execute(
                f"""WITH content AS ({content})
                    SELECT p.sha256 AS sha256, p.hash_hex AS hash_hex
                      FROM perceptual_hashes p
                      JOIN content c ON c.sha256 = p.sha256
                      JOIN assets a ON a.id = c.asset_id
                     WHERE p.source_id = ? AND p.algorithm = ? AND p.sha256 <> ?
                       {scope_sql}
                     ORDER BY p.sha256 LIMIT ?""",
                [source_id, source_id, perceptual_hash.ALGORITHM, sha256,
                 *scope_parameters, scan_budget + 1],
            ).fetchall()
            scan_truncated = len(scan_rows) > scan_budget
            scan_rows = scan_rows[:scan_budget]
            missing = int(connection.execute(
                f"""WITH content AS ({content})
                    SELECT COUNT(*) FROM content c JOIN assets a ON a.id = c.asset_id
                    LEFT JOIN perceptual_hashes p
                      ON p.source_id = a.source_id AND p.sha256 = a.sha256 AND p.algorithm = ?
                    WHERE p.sha256 IS NULL{scope_sql}""",
                [source_id, perceptual_hash.ALGORITHM, *scope_parameters],
            ).fetchone()[0])
            target_value = int(str(target["hash_hex"]), 16)
            matched: list[dict[str, Any]] = []
            for row in scan_rows:
                value = int(str(row["hash_hex"]), 16)
                distance = (value ^ target_value).bit_count()
                if distance <= max_distance:
                    matched.append({"sha256": str(row["sha256"]), "distance": distance})
            matched.sort(key=lambda item: (item["distance"], item["sha256"]))
            candidate_total = len(matched)
            page = matched[offset:offset + limit]
            details = self._similar_details(
                connection, source_id, [item["sha256"] for item in page],
            )
            candidates: list[dict[str, Any]] = []
            for item in page:
                detail = details.get(item["sha256"], {})
                candidates.append({
                    "sha256": item["sha256"], "distance": item["distance"],
                    "hash": detail.get("hash", ""),
                    "paths": detail.get("paths", []),
                    "takenAt": detail.get("takenAt"),
                    "sizeBytes": detail.get("sizeBytes"),
                    "extension": detail.get("extension", ""),
                })
            performance_note = (
                "只读取已存储的感知哈希：单次有界扫描至多 {budget} 个范围内哈希，"
                "仅对返回候选批量读取路径/日期/尺寸；不启动模型、不重新哈希原图。"
            ).format(budget=scan_budget)
            if scan_truncated:
                performance_note += " 当前范围哈希数超过扫描预算，结果是最佳近似而非全量精确最近邻。"
            return {
                "ready": True,
                "algorithm": perceptual_hash.ALGORITHM,
                "sha256": sha256,
                "hash": str(target["hash_hex"]),
                "paths": target_paths,
                "target": target_detail,
                "maxDistance": max_distance,
                "identical": identical,
                "candidates": candidates,
                "candidateTotal": candidate_total,
                "missingHash": missing,
                "offset": offset,
                "limit": limit,
                "scanned": len(scan_rows),
                "scanBudget": scan_budget,
                "scanTruncated": scan_truncated,
                "scoreNote": score_note,
                "performanceNote": performance_note,
                "scope": scope,
            }
        finally:
            connection.close()

    def _detail_people(self, connection: sqlite3.Connection, source_id: int, sha: str) -> list[dict[str, Any]]:
        if connection.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE type = 'table' AND name IN ('face_detections', 'face_clusters')"
        ).fetchone()[0] != 2:
            return []
        return [{
            "id": row["id"], "name": row["name"],
            "coverUrl": f"/faces/{row['crop']}" if row["crop"] else "",
        } for row in connection.execute(
            """SELECT c.id, c.name, MIN(NULLIF(f.crop_relpath, '')) AS crop
                 FROM face_detections f JOIN face_clusters c
                   ON c.id = f.cluster_id AND c.source_id = f.source_id
                WHERE f.source_id = ? AND f.sha256 = ? AND COALESCE(c.is_hidden, 0) = 0
                GROUP BY c.id, c.name ORDER BY c.is_named DESC, c.id""",
            (source_id, sha),
        )]

    def require_inspectable(self, hashes: list[str]) -> None:
        """Use live scoped rows even when the UI allows unrated or unshielded items."""
        with closing(self.connect_readonly()) as db:
            source_id = self.find_source_id(db)
            count = db.execute(f"""
                SELECT count(DISTINCT a.sha256) FROM json_each(?) x CROSS JOIN assets a
                WHERE a.source_id=? AND a.sha256=x.value AND a.state='active' AND a.media_kind='image'
                  AND ({multimodel_insights.visual_risk_sql("a", require_rating=True)})=0
                  AND NOT ({multimodel_insights.ocr_privacy_sql("a")})
            """, (json.dumps(hashes), source_id)).fetchone()[0]
        if count != len(set(hashes)):
            raise FileNotFoundError

    def preview_in_scope(self, sha256: str, space: str) -> bool:
        """Check the catalog scope before serving a file from the shared cache."""
        predicate = multimodel_insights.space_filter_sql(space, "a")
        with closing(self.connect_readonly()) as connection:
            source_id = self.find_source_id(connection)
            return connection.execute(
                f"SELECT 1 FROM assets a WHERE a.source_id = ? AND a.sha256 = ? "
                f"AND a.state <> 'trashed' AND {predicate} LIMIT 1",
                (source_id, sha256),
            ).fetchone() is not None

    def get_gallery_item(self, sha256: str, space: str = "all", *, v2_detail: bool = False) -> dict[str, Any]:
        """Return one content record with every current model result."""
        if not SHA256_RE.fullmatch(sha256):
            raise ValueError("无效的 SHA-256")
        space_condition = multimodel_insights.space_filter_sql(space)
        connection = self.connect()
        try:
            source_id = self.source_id(connection)
            row = connection.execute(
                f"""
                WITH content AS (
                  SELECT COALESCE(
                    MIN(CASE WHEN classification_status = 'classified' THEN id END),
                    MIN(CASE WHEN classification_status = 'error' THEN id END),
                    MIN(CASE WHEN classifier_supported = 1 THEN id END), MIN(id)
                  ) AS asset_id,
                  CASE
                    WHEN SUM(classification_status = 'classified') > 0 THEN 'classified'
                    WHEN SUM(classification_status = 'error') > 0 THEN 'error'
                    WHEN SUM(classifier_supported = 1) > 0 THEN 'pending'
                    ELSE 'unsupported'
                  END AS content_status
                  FROM assets WHERE source_id = ? AND sha256 = ? AND state <> 'trashed'
                )
                SELECT a.*, c.content_status, r.status AS human_status,
                  {multimodel_insights.visual_risk_sql("a")} AS gallery_visual_risk,
                  {multimodel_insights.ocr_privacy_sql("a")} AS gallery_ocr_privacy,
                  r.standard_json AS human_standard_json, r.note AS human_note,
                  r.updated_at AS human_updated_at,
                  ma.decision AS manual_artwork_decision,
                  ma.basis AS manual_artwork_basis,
                  ma.definition_version AS manual_artwork_definition_version,
                  ma.source_model AS manual_artwork_source_model,
                  ma.source_model_version AS manual_artwork_source_model_version,
                  ma.updated_at AS manual_artwork_updated_at,
                  mp.tag AS manual_privacy_tag,
                  (SELECT GROUP_CONCAT(p.relative_path, char(31)) FROM assets p
                   WHERE p.source_id = a.source_id AND p.sha256 = a.sha256 AND p.state = 'active') AS paths
                FROM content c JOIN assets a ON a.id = c.asset_id
                LEFT JOIN review_state r ON r.source_id = a.source_id AND r.sha256 = a.sha256
                LEFT JOIN manual_artwork_state ma
                  ON ma.source_id = a.source_id AND ma.sha256 = a.sha256
                LEFT JOIN manual_privacy_state mp
                  ON mp.source_id = a.source_id AND mp.sha256 = a.sha256
                WHERE {space_condition}
                """,
                (source_id, sha256),
            ).fetchone()
            if row is None:
                raise FileNotFoundError(sha256)
            analyses = self.specialized_results(connection, source_id, [sha256]).get(sha256, [])
            active_profiles = self.active_model_profiles(connection)
            metadata_row = connection.execute(
                "SELECT * FROM asset_metadata WHERE source_id = ? AND sha256 = ?",
                (source_id, sha256),
            ).fetchone()
            live_row = connection.execute(
                f"SELECT video_sha256 FROM live_photo_pairs lp WHERE source_id = ? AND photo_sha256 = ? "
                f"AND {REGULAR_LIVE_VIDEO_SQL}",
                (source_id, sha256),
            ).fetchone()
            model = self.standard_from_row(row) if row["content_status"] == "classified" else None
            standard = self.human_standard(row["human_standard_json"], model)
            result = {
                "sha256": sha256,
                "visualRating": ("safe", "mild", "private")[row["gallery_visual_risk"]],
                "ocrPrivacy": bool(row["gallery_ocr_privacy"]),
                "paths": str(row["paths"] or row["relative_path"]).split(chr(31)),
                "status": row["content_status"],
                "classificationError": row["classification_error"] or "",
                "model": model,
                "standard": standard,
                "reviewStatus": row["human_status"] or "open",
                "reviewNote": row["human_note"] or "",
                "reviewRequired": bool(row["review_required"]),
                "reviewReasons": self.review_reasons(row) if model else [],
                "contentConfidence": row["content_confidence"],
                "sensitivityConfidence": row["sensitivity_confidence"],
                "classifiedAt": row["classified_at"],
                "lastSeenAt": row["last_seen_at"],
                "extension": row["extension"],
                "fileSize": row["size_bytes"],
                "mtimeNs": row["mtime_ns"],
                "liveVideoSha256": str(live_row["video_sha256"]) if live_row else "",
                "metadata": dict(metadata_row) if metadata_row else None,
                "analyses": analyses,
                "analysisStates": self.analysis_states(analyses, active_profiles),
                "specialized": self.wd_result(analyses),
                "projection": self.build_projection(row, analyses),
                "manualPrivacy": str(row["manual_privacy_tag"] or ""),
                "memoryNote": self.get_memory_note(sha256),
            }
            if v2_detail:
                apple = apple_metadata_importer.detail_fields(connection, source_id, sha256)
                if apple:
                    result["metadata"] = {**(result["metadata"] or {}), **apple}
                result["toolDetails"] = [
                    {"id": spec.id, "label": spec.label, **details}
                    for spec in TOOLS.values() if isinstance(spec, ToolSpec)
                    and (details := spec.detail(connection, source_id, sha256))
                ]
                color = connection.execute(
                    "SELECT primary_color FROM asset_colors WHERE source_id = ? AND sha256 = ?",
                    (source_id, sha256),
                ).fetchone()
                result["primaryColor"] = (color[0] or "") if color else ""
                result["people"] = self._detail_people(connection, source_id, sha256)
                if live_row:
                    live_signal = connection.execute(
                        f"""SELECT ({multimodel_insights.visual_risk_sql("a")}) > 0
                                   OR ({multimodel_insights.ocr_privacy_sql("a")})
                            FROM (SELECT ? AS source_id, ? AS sha256) a""",
                        (source_id, result["liveVideoSha256"]),
                    ).fetchone()
                    result["liveVideoProtected"] = bool(live_signal[0])
            result.update(self.artwork_decision_from_row(row))
            result["organization"] = self._organization_map(
                connection, source_id, [sha256]
            ).get(sha256)
            return result
        finally:
            connection.close()

    def ocr_snippets(self, sha256: str) -> list[str]:
        """Read bounded text from the current catalog source's OCR sidecar."""
        with closing(self.connect_readonly()) as connection:
            source = connection.execute(
                "SELECT id, linux_root FROM sources WHERE identity = ?", (self.source_identity,),
            ).fetchone()
            if source is None:
                return []
            root = Path(f"{source['linux_root']}.ocr").resolve()
            try:
                sidecar = text_scanner.load_sidecar(connection, source["id"], {"sha256": sha256}, root)["sidecar"]
            except (OSError, ValueError):
                return []
        lines = []
        remaining = 4000
        for line in sidecar["lines"]:
            if not isinstance(line, dict) or not isinstance(line.get("text"), str):
                continue
            text = line["text"].strip()[:remaining]
            if text:
                lines.append(text)
                remaining -= len(text) + 1
            if remaining <= 0 or len(lines) >= 40:
                break
        return lines

    def original_exif(self, sha256: str, *, include_gps: bool = False, capture: bool = False) -> dict[str, str]:
        """Read EXIF via Pillow without decoding pixels or creating media caches."""
        if capture:
            from photo_exif import capture_tags
            return capture_tags(self.source_path(sha256), include_gps)

        from PIL import ExifTags, Image

        try:
            with Image.open(self.source_path(sha256)) as image:
                exif = image.getexif()
                if not exif:
                    return {}
                tags = {**exif, **exif.get_ifd(0x8769)}
                tags.pop(0x8769, None)
                tags.pop(0x8825, None)
                readable = {
                    ExifTags.TAGS.get(tag, str(tag)): str(value)[:500]
                    for tag, value in list(tags.items())[:128] if not isinstance(value, bytes)
                }
                if include_gps:
                    readable.update({
                        ExifTags.GPSTAGS.get(tag, f"GPS {tag}"): str(value)[:500]
                        for tag, value in exif.get_ifd(0x8825).items() if not isinstance(value, bytes)
                    })
                return readable
        except (OSError, ValueError, SyntaxError):
            return {}

    def get_memory_note(self, sha256: str) -> dict[str, Any] | None:
        """Return the personal memory note for one content SHA, if any.

        A cleared note keeps a *tombstone* row with ``note = ''`` and a
        monotonically increasing revision, so a stale editor holding the
        pre-clear revision can never satisfy the version check (no ABA reset).
        Callers display ``note == ''`` as "no note" while still using the
        revision for the next optimistic write.
        """
        if not SHA256_RE.fullmatch(sha256):
            raise ValueError("无效的 SHA-256")
        connection = self.connect()
        try:
            source_id = self.source_id(connection)
            row = connection.execute(
                "SELECT note, revision, updated_at FROM memory_notes "
                "WHERE source_id = ? AND sha256 = ?",
                (source_id, sha256),
            ).fetchone()
            if row is None:
                return None
            return {
                "sha256": sha256, "note": str(row["note"]),
                "revision": int(row["revision"]), "updatedAt": str(row["updated_at"]),
                "cleared": str(row["note"]) == "",
            }
        finally:
            connection.close()

    def save_memory_note(
        self, sha256: str, note: Any, expected_revision: Any = None,
    ) -> dict[str, Any]:
        """Save a short personal memory note with atomic optimistic control.

        The revision check and the upsert run inside one ``BEGIN IMMEDIATE``
        write transaction, so two requests that present the same
        ``expected_revision`` cannot both succeed and cannot silently overwrite
        each other.  The note is independent from the review and organization
        notes: saving it never marks the content as classified and never touches
        model evidence or the original image.
        """
        if not SHA256_RE.fullmatch(sha256):
            raise ValueError("无效的 SHA-256")
        if not isinstance(note, str):
            raise ValueError("备注必须是文本")
        text = note.strip()
        if not text:
            raise ValueError("备注为空；如需移除请使用清除")
        if len(text) > MEMORY_NOTE_MAX:
            raise ValueError(f"备注最多 {MEMORY_NOTE_MAX} 字")
        expected = self._required_revision(expected_revision)
        now = utc_now()
        connection = self.connect()
        try:
            source_id = self.source_id(connection)
            connection.execute("BEGIN IMMEDIATE")
            try:
                self._require_source_content(connection, source_id, sha256)
                existing = connection.execute(
                    "SELECT revision FROM memory_notes WHERE source_id = ? AND sha256 = ?",
                    (source_id, sha256),
                ).fetchone()
                current = int(existing["revision"]) if existing else 0
                if expected != current:
                    raise ValueError("备注已在其他地方被修改，请刷新后重试（乐观版本冲突）")
                revision = current + 1
                connection.execute(
                    """INSERT INTO memory_notes(source_id, sha256, note, revision, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?)
                       ON CONFLICT(source_id, sha256) DO UPDATE SET
                         note = excluded.note, revision = excluded.revision, updated_at = excluded.updated_at""",
                    (source_id, sha256, text, revision, now, now),
                )
                connection.commit()
            except Exception:
                connection.rollback()
                raise
            return {"sha256": sha256, "note": text, "revision": revision, "updatedAt": now}
        finally:
            connection.close()

    @staticmethod
    def _required_revision(value: Any) -> int:
        """The optimistic version is mandatory so no write can bypass the check."""
        if value is None:
            raise ValueError("缺少乐观版本 revision")
        try:
            revision = int(value)
        except (TypeError, ValueError):
            raise ValueError("无效的 revision")
        if revision < 0:
            raise ValueError("无效的 revision")
        return revision

    @staticmethod
    def _require_source_content(
        connection: sqlite3.Connection, source_id: int, sha256: str,
    ) -> None:
        """Fail closed when a SHA does not belong to active content of this library."""
        owner = connection.execute(
            "SELECT 1 FROM assets WHERE source_id = ? AND sha256 = ? AND state = 'active' LIMIT 1",
            (source_id, sha256),
        ).fetchone()
        if owner is None:
            raise ValueError("该内容不属于当前图片库或已不可用")

    def clear_memory_note(self, sha256: str, expected_revision: Any = None) -> dict[str, Any]:
        """Clear a note using a tombstone so the revision never rewinds (no ABA)."""
        if not SHA256_RE.fullmatch(sha256):
            raise ValueError("无效的 SHA-256")
        expected = self._required_revision(expected_revision)
        now = utc_now()
        connection = self.connect()
        try:
            source_id = self.source_id(connection)
            connection.execute("BEGIN IMMEDIATE")
            try:
                self._require_source_content(connection, source_id, sha256)
                existing = connection.execute(
                    "SELECT revision FROM memory_notes WHERE source_id = ? AND sha256 = ?",
                    (source_id, sha256),
                ).fetchone()
                current = int(existing["revision"]) if existing else 0
                if expected != current:
                    raise ValueError("备注已在其他地方被修改，请刷新后重试（乐观版本冲突）")
                if existing is None:
                    connection.commit()
                    return {"sha256": sha256, "cleared": False, "revision": 0}
                revision = current + 1
                connection.execute(
                    "UPDATE memory_notes SET note = '', revision = ?, updated_at = ? "
                    "WHERE source_id = ? AND sha256 = ?",
                    (revision, now, source_id, sha256),
                )
                connection.commit()
            except Exception:
                connection.rollback()
                raise
            return {"sha256": sha256, "cleared": True, "revision": revision}
        finally:
            connection.close()
