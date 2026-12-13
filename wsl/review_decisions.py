from __future__ import annotations

import json
import sqlite3
from typing import Any
from catalog import utc_now
from review_common import (
    SHA256_RE,
    ALL_STATUSES,
    ARTWORK_DEFINITION_VERSION,
    ARTWORK_ACTIONS,
    PRIVACY_ACTIONS,
    TAG_FIELDS,
    SCALAR_FIELDS,
    FALLBACK_TAGS,
    PRIVACY_REVIEW_SIGNALS,
    json_array,
)


class ReviewDecisions:
    @staticmethod
    def standard_from_row(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "contentType": str(row["content_type"] or "unknown"),
            "captureType": str(row["capture_type"] or "unknown"),
            "visualMedium": str(row["visual_medium"] or "unknown"),
            "artworkPresence": str(row["artwork_presence"] or "unknown"),
            "purposeTags": json_array(row["purpose_tags_json"]),
            "subjectTags": json_array(row["subject_tags_json"]),
            "sceneTags": json_array(row["scene_tags_json"]),
            "documentTags": json_array(row["document_tags_json"]),
            "uiTags": json_array(row["ui_tags_json"]),
            "privacySignals": json_array(row["privacy_signals_json"]),
            "qualityTags": json_array(row["quality_tags_json"]),
            "artworkTags": json_array(row["artwork_tags_json"]),
            "sensitivity": str(row["sensitivity"] or "unknown"),
            "realPerson": str(row["real_person"] or "uncertain"),
            "customTags": [],
            "summary": str(row["summary"] or ""),
        }

    @staticmethod
    def human_standard(value: str | None, model_standard: dict[str, Any] | None) -> dict[str, Any] | None:
        """Load older human decisions without discarding newly added dimensions."""
        if not value:
            return None
        standard = json.loads(value)
        if model_standard:
            standard.setdefault("artworkPresence", model_standard.get("artworkPresence", "unknown"))
        else:
            standard.setdefault("artworkPresence", "unknown")
        return standard

    @staticmethod
    def artwork_decision_from_row(row: sqlite3.Row) -> dict[str, Any]:
        """Keep the human pure-artwork route separate from every model result."""
        model_artwork = None
        if row["content_status"] == "classified":
            model_artwork = str(row["content_type"] or "unknown") == "artwork"
        manual_decision = row["manual_artwork_decision"]
        if manual_decision:
            effective = str(manual_decision) == "artwork"
            source = str(row["manual_artwork_basis"])
            manual = {
                "decision": str(manual_decision),
                "basis": source,
                "definitionVersion": int(row["manual_artwork_definition_version"]),
                "sourceModel": str(row["manual_artwork_source_model"] or ""),
                "sourceModelVersion": str(row["manual_artwork_source_model_version"] or ""),
                "updatedAt": str(row["manual_artwork_updated_at"]),
            }
        else:
            effective = model_artwork
            source = "general_model" if model_artwork is not None else "unclassified"
            manual = None
        return {
            "manualArtwork": manual,
            "modelArtwork": model_artwork,
            "effectiveArtwork": effective,
            "artworkDecisionSource": source,
        }

    @staticmethod
    def _specialized_value(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "status": str(row["status"]),
            "analysisKind": str(row["analysis_kind"]),
            "modelId": str(row["model_id"]),
            "modelRevision": str(row["model_revision"]),
            "preprocessingVersion": int(row["preprocessing_version"]),
            "resultSchemaVersion": int(row["result_schema_version"]),
            "provider": str(row["provider"]),
            "rating": str(row["rating"] or "unknown"),
            "ratingScores": json.loads(row["rating_scores_json"] or "[]"),
            "generalTags": json.loads(row["general_tags_json"] or "[]"),
            "characterTags": json.loads(row["character_tags_json"] or "[]"),
            "thresholds": json.loads(row["thresholds_json"] or "{}"),
            "labelDataSha256": str(row["label_data_sha256"] or ""),
            "result": json.loads(row["result_json"] or "null"),
            "artifacts": json.loads(row["artifact_versions_json"] or "{}"),
            "analyzedAt": str(row["analyzed_at"]),
            "error": str(row["error"] or ""),
        }

    @staticmethod
    def active_model_profiles(connection: sqlite3.Connection) -> dict[str, dict[str, Any]]:
        rows = connection.execute(
            """SELECT * FROM model_profiles WHERE enabled = 1
               ORDER BY analysis_kind, registered_at DESC"""
        ).fetchall()
        profiles: dict[str, dict[str, Any]] = {}
        for row in rows:
            kind = str(row["analysis_kind"])
            if kind in profiles:
                continue
            profiles[kind] = {
                "profileKey": str(row["profile_key"]),
                "analysisKind": kind,
                "modelId": str(row["model_id"]),
                "modelRevision": str(row["model_revision"]),
                "preprocessingVersion": int(row["preprocessing_version"]),
                "resultSchemaVersion": int(row["result_schema_version"]),
                "profile": json.loads(row["profile_json"] or "{}"),
            }
        return profiles

    @staticmethod
    def analysis_states(
        analyses: list[dict[str, Any]], profiles: dict[str, dict[str, Any]],
    ) -> dict[str, str]:
        states: dict[str, str] = {}
        for kind, profile in profiles.items():
            same_kind = [value for value in analyses if value["analysisKind"] == kind]
            exact = next((value for value in same_kind if
                value["modelId"] == profile["modelId"]
                and value["modelRevision"] == profile["modelRevision"]
                and value["preprocessingVersion"] == profile["preprocessingVersion"]
                and value["resultSchemaVersion"] == profile["resultSchemaVersion"]
            ), None)
            if exact and exact["status"] == "succeeded":
                states[kind] = "current"
            elif exact and exact["status"] == "error":
                states[kind] = "failed"
            elif same_kind:
                states[kind] = "needs_rerun"
            else:
                states[kind] = "not_run"
        return states

    def specialized_results(
        self, connection: sqlite3.Connection, source_id: int, sha256_values: list[str],
    ) -> dict[str, list[dict[str, Any]]]:
        if not sha256_values:
            return {}
        placeholders = ",".join("?" for _ in sha256_values)
        rows = connection.execute(
            f"""
            SELECT * FROM (
              SELECT sa.*, ROW_NUMBER() OVER (
                PARTITION BY sa.sha256, sa.analysis_kind,
                    CASE WHEN sa.analysis_kind != 'vlm_safety_arbiter' THEN sa.model_id END
                ORDER BY (sa.analysis_kind = 'vlm_safety_arbiter' AND sa.status = 'succeeded') DESC,
                    sa.analyzed_at DESC, sa.id DESC
              ) AS result_order
              FROM specialized_analysis sa
              WHERE sa.source_id = ? AND sa.sha256 IN ({placeholders})
            ) WHERE result_order = 1
            """,
            [source_id, *sha256_values],
        ).fetchall()
        results: dict[str, list[dict[str, Any]]] = {}
        for row in rows:
            results.setdefault(str(row["sha256"]), []).append(self._specialized_value(row))
        return results

    @staticmethod
    def wd_result(analyses: list[dict[str, Any]]) -> dict[str, Any] | None:
        return next((item for item in analyses if item["analysisKind"] == "wd_tagger"), None)

    @staticmethod
    def review_reasons(row: sqlite3.Row) -> list[str]:
        reasons: list[str] = []
        if row["content_type"] in ("mixed", "unknown"):
            reasons.append("一级分类不确定")
        if row["capture_type"] in ("mixed", "unknown"):
            reasons.append("获取方式不确定")
        if row["visual_medium"] in ("mixed", "unknown"):
            reasons.append("视觉媒介不确定")
        if "unknown" in json_array(row["purpose_tags_json"]):
            reasons.append("用途不确定")
        if row["sensitivity"] and row["sensitivity"] != "normal":
            reasons.append(f"敏感候选：{row['sensitivity']}")
        if row["real_person"] == "uncertain":
            reasons.append("真人判断不确定")
        visible_privacy = PRIVACY_REVIEW_SIGNALS.intersection(
            json_array(row["privacy_signals_json"])
        )
        if visible_privacy:
            reasons.append("可见隐私线索")
        if row["content_confidence"] is not None and float(row["content_confidence"]) < 0.75:
            reasons.append("内容判断较弱")
        if row["sensitivity_confidence"] is not None and float(row["sensitivity_confidence"]) < 0.75:
            reasons.append("敏感判断较弱")
        return reasons or ["模型请求人工确认"]

    def validate_standard(self, value: Any) -> dict[str, Any]:
        if not isinstance(value, dict):
            raise ValueError("人工标准必须是对象")
        result: dict[str, Any] = {}
        for field in SCALAR_FIELDS:
            raw = str(value.get(field, "unknown" if field == "artworkPresence" else ""))
            if raw not in self.taxonomy[field]:
                raise ValueError(f"{field} 不是允许值")
            result[field] = raw
        for field in TAG_FIELDS:
            raw_tags = value.get(field)
            if not isinstance(raw_tags, list) or not raw_tags:
                raise ValueError(f"{field} 至少选择一项")
            allowed = set(self.taxonomy[field])
            tags = list(dict.fromkeys(str(tag) for tag in raw_tags))
            if any(tag not in allowed for tag in tags):
                raise ValueError(f"{field} 包含未定义标签")
            specific = [tag for tag in tags if tag not in FALLBACK_TAGS.get(field, set())]
            result[field] = specific or tags[:1]
        custom_tags = value.get("customTags", [])
        if not isinstance(custom_tags, list) or len(custom_tags) > 20:
            raise ValueError("自定义标签最多 20 个")
        normalized_custom: list[str] = []
        for tag in custom_tags:
            normalized = " ".join(str(tag).strip().split())
            if not normalized or len(normalized) > 40 or any(ord(char) < 32 for char in normalized):
                raise ValueError("自定义标签必须为 1–40 个可见字符")
            if normalized not in normalized_custom:
                normalized_custom.append(normalized)
        result["customTags"] = normalized_custom
        summary = str(value.get("summary", "")).strip()
        if len(summary) > 160:
            raise ValueError("摘要不能超过 160 个字符")
        result["summary"] = summary
        return result

    def _canonical_row(self, connection: sqlite3.Connection, source_id: int, sha256: str) -> sqlite3.Row:
        row = connection.execute(
            """
            SELECT * FROM assets
            WHERE source_id = ? AND sha256 = ?
              AND classification_status = 'classified'
            ORDER BY relative_path LIMIT 1
            """,
            (source_id, sha256),
        ).fetchone()
        if row is None:
            raise ValueError("图片不存在或尚未成功分类")
        return row

    def save_decision(self, sha256: str, action: str, standard: Any, note: Any) -> dict[str, Any]:
        if not SHA256_RE.fullmatch(sha256) or action not in ALL_STATUSES:
            raise ValueError("无效的人工复核请求")
        note_text = str(note or "").strip()
        if len(note_text) > 500:
            raise ValueError("备注不能超过 500 个字符")
        connection = self.connect()
        try:
            source_id = self.source_id(connection)
            connection.execute("BEGIN IMMEDIATE")
            row = self._canonical_row(connection, source_id, sha256)
            normalized_standard = None
            if action == "approved":
                normalized_standard = self.standard_from_row(row)
            elif action == "corrected":
                normalized_standard = self.validate_standard(standard)
            now = utc_now()
            history_id = self._write_review_decision(
                connection, source_id, sha256, action, normalized_standard, note_text, now,
            )
            connection.commit()
            return {"sha256": sha256, "status": action, "updatedAt": now, "historyId": history_id}
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    @staticmethod
    def _write_review_decision(
        connection: sqlite3.Connection, source_id: int, sha256: str, action: str,
        normalized_standard: dict[str, Any] | None, note_text: str, now: str,
    ) -> int:
        before = connection.execute(
            "SELECT status, standard_json, note, updated_at FROM review_state WHERE source_id = ? AND sha256 = ?",
            (source_id, sha256),
        ).fetchone()
        before_json = json.dumps(dict(before), ensure_ascii=False) if before else None
        after_payload = {
            "status": action,
            "standard": normalized_standard,
            "note": note_text,
        }
        connection.execute(
            """
            INSERT INTO review_state(source_id, sha256, status, standard_json, note, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(source_id, sha256) DO UPDATE SET
                status = excluded.status, standard_json = excluded.standard_json,
                note = excluded.note, updated_at = excluded.updated_at
            """,
            (
                source_id, sha256, action,
                None if normalized_standard is None else json.dumps(normalized_standard, ensure_ascii=False),
                note_text or None, now,
            ),
        )
        history = connection.execute(
            """
            INSERT INTO review_history(source_id, sha256, action, before_json, after_json, note, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (source_id, sha256, action, before_json, json.dumps(after_payload, ensure_ascii=False), note_text or None, now),
        )
        return int(history.lastrowid)

    def reopen(self, sha256: str) -> dict[str, Any]:
        if not SHA256_RE.fullmatch(sha256):
            raise ValueError("无效的 SHA-256")
        connection = self.connect()
        try:
            source_id = self.source_id(connection)
            before = connection.execute(
                "SELECT status, standard_json, note, updated_at FROM review_state WHERE source_id = ? AND sha256 = ?",
                (source_id, sha256),
            ).fetchone()
            if before is None:
                return {"sha256": sha256, "status": "open"}
            now = utc_now()
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                "DELETE FROM review_state WHERE source_id = ? AND sha256 = ?",
                (source_id, sha256),
            )
            connection.execute(
                """INSERT INTO review_history(source_id, sha256, action, before_json, after_json, created_at)
                   VALUES (?, ?, 'reopened', ?, NULL, ?)""",
                (source_id, sha256, json.dumps(dict(before), ensure_ascii=False), now),
            )
            connection.commit()
            return {"sha256": sha256, "status": "open", "updatedAt": now}
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def save_artwork_decisions(self, sha256_values: Any, action: str) -> dict[str, Any]:
        """Atomically apply one lightweight artwork-route decision to selected content."""
        if action not in ARTWORK_ACTIONS or not isinstance(sha256_values, list):
            raise ValueError("无效的 artwork 人工判断请求")
        unique_sha256 = list(dict.fromkeys(str(value) for value in sha256_values))
        if not unique_sha256 or len(unique_sha256) > 200:
            raise ValueError("每次必须选择 1–200 张图片")
        if any(not SHA256_RE.fullmatch(value) for value in unique_sha256):
            raise ValueError("artwork 人工判断包含无效 SHA-256")
        connection = self.connect()
        try:
            source_id = self.source_id(connection)
            placeholders = ",".join("?" for _ in unique_sha256)
            rows = connection.execute(
                f"""
                SELECT sha256, content_type, model, model_version
                FROM assets WHERE source_id = ? AND sha256 IN ({placeholders})
                  AND state = 'active' AND classification_status = 'classified'
                GROUP BY sha256 ORDER BY relative_path
                """,
                [source_id, *unique_sha256],
            ).fetchall()
            rows_by_sha = {str(row["sha256"]): row for row in rows}
            missing = [value for value in unique_sha256 if value not in rows_by_sha]
            if missing:
                raise ValueError("所选图片不存在或尚未成功完成通用分类")
            existing_rows = connection.execute(
                f"""SELECT * FROM manual_artwork_state
                    WHERE source_id = ? AND sha256 IN ({placeholders})""",
                [source_id, *unique_sha256],
            ).fetchall()
            existing = {str(row["sha256"]): dict(row) for row in existing_rows}
            now = utc_now()
            history_ids: dict[str, int] = {}
            connection.execute("BEGIN IMMEDIATE")
            for sha256 in unique_sha256:
                row = rows_by_sha[sha256]
                before = existing.get(sha256)
                before_json = json.dumps(before, ensure_ascii=False) if before else None
                if action == "clear":
                    connection.execute(
                        "DELETE FROM manual_artwork_state WHERE source_id = ? AND sha256 = ?",
                        (source_id, sha256),
                    )
                    after = None
                    history_action = "cleared"
                else:
                    if action == "accept_model":
                        decision = "artwork" if str(row["content_type"] or "") == "artwork" else "not_artwork"
                        basis = "accepted_general_model"
                        source_model = str(row["model"] or "") or None
                        source_model_version = str(row["model_version"] or "") or None
                        history_action = "accept_model"
                    else:
                        decision = action
                        basis = "manual"
                        source_model = None
                        source_model_version = None
                        history_action = "set_artwork" if action == "artwork" else "set_not_artwork"
                    after = {
                        "decision": decision, "basis": basis,
                        "definition_version": ARTWORK_DEFINITION_VERSION,
                        "source_model": source_model,
                        "source_model_version": source_model_version,
                        "updated_at": now,
                    }
                    connection.execute(
                        """
                        INSERT INTO manual_artwork_state(
                          source_id, sha256, decision, basis, definition_version,
                          source_model, source_model_version, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(source_id, sha256) DO UPDATE SET
                          decision = excluded.decision, basis = excluded.basis,
                          definition_version = excluded.definition_version,
                          source_model = excluded.source_model,
                          source_model_version = excluded.source_model_version,
                          updated_at = excluded.updated_at
                        """,
                        (source_id, sha256, decision, basis, ARTWORK_DEFINITION_VERSION,
                         source_model, source_model_version, now),
                    )
                connection.execute(
                    """
                    INSERT INTO manual_artwork_history(
                      source_id, sha256, action, before_json, after_json, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (source_id, sha256, history_action, before_json,
                     json.dumps(after, ensure_ascii=False) if after else None, now),
                )
                history_ids[sha256] = int(connection.execute(
                    "SELECT last_insert_rowid()"
                ).fetchone()[0])
            connection.commit()
            return {
                "action": action, "updated": len(unique_sha256),
                "updatedAt": now, "historyIds": history_ids,
            }
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def save_privacy_decisions(self, sha256_values: Any, action: str) -> dict[str, Any]:
        """Set or clear the manual privacy tag for known content."""
        if action not in PRIVACY_ACTIONS or not isinstance(sha256_values, list):
            raise ValueError("无效的人工隐私标记请求")
        unique_sha256 = list(dict.fromkeys(str(value) for value in sha256_values))
        if not unique_sha256 or len(unique_sha256) > 200:
            raise ValueError("每次必须选择 1–200 张图片")
        if any(not SHA256_RE.fullmatch(value) for value in unique_sha256):
            raise ValueError("所选图片的编号无效")
        connection = self.connect()
        try:
            # Lock before reading state so history reflects the preceding committed action.
            connection.execute("BEGIN IMMEDIATE")
            source_id = self.source_id(connection)
            placeholders = ",".join("?" for _ in unique_sha256)
            rows = connection.execute(
                f"""
                SELECT sha256 FROM assets WHERE source_id = ? AND sha256 IN ({placeholders})
                GROUP BY sha256
                """,
                [source_id, *unique_sha256],
            ).fetchall()
            present = {str(row["sha256"]) for row in rows}
            missing = [value for value in unique_sha256 if value not in present]
            if missing:
                raise ValueError("所选图片不存在")
            existing_rows = connection.execute(
                f"""SELECT * FROM manual_privacy_state
                    WHERE source_id = ? AND sha256 IN ({placeholders})""",
                [source_id, *unique_sha256],
            ).fetchall()
            existing = {str(row["sha256"]): dict(row) for row in existing_rows}
            now = utc_now()
            history_ids: dict[str, int] = {}
            for sha256 in unique_sha256:
                before = existing.get(sha256)
                before_json = json.dumps(before, ensure_ascii=False) if before else None
                if action == "clear":
                    connection.execute(
                        "DELETE FROM manual_privacy_state WHERE source_id = ? AND sha256 = ?",
                        (source_id, sha256),
                    )
                    after = None
                    history_action = "cleared"
                else:
                    after = {"tag": action, "basis": "manual", "updated_at": now}
                    connection.execute(
                        """
                        INSERT INTO manual_privacy_state(source_id, sha256, tag, basis, updated_at)
                        VALUES (?, ?, ?, 'manual', ?)
                        ON CONFLICT(source_id, sha256) DO UPDATE SET
                          tag = excluded.tag, basis = excluded.basis, updated_at = excluded.updated_at
                        """,
                        (source_id, sha256, action, now),
                    )
                    history_action = f"set_{action}"
                connection.execute(
                    """
                    INSERT INTO manual_privacy_history(
                      source_id, sha256, action, before_json, after_json, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        source_id, sha256, history_action, before_json,
                        json.dumps(after, ensure_ascii=False) if after else None, now,
                    ),
                )
                history_ids[sha256] = int(connection.execute(
                    "SELECT last_insert_rowid()"
                ).fetchone()[0])
            connection.commit()
            return {
                "action": action, "updated": len(unique_sha256),
                "updatedAt": now, "historyIds": history_ids,
            }
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()
