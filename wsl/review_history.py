from __future__ import annotations

import json
import sqlite3
import catalog
import multimodel_insights
from contextlib import closing
from pathlib import Path
from typing import Any
from catalog import utc_now
from review_common import SHA256_RE, FAST_CONFIRM_LIMIT, ARTWORK_DEFINITION_VERSION


class ReviewHistory:
    def recent_operation_history(self, kind: str = "all", limit: int = 50) -> dict[str, Any]:
        if kind not in {"all", "privacy", "category"}:
            raise ValueError("未知操作类型")
        with closing(self.connect_readonly()) as connection:
            source_id = self.find_source_id(connection)
            rows = connection.execute(
                f"""
                WITH recent AS (
                    SELECT h.*, 'privacy' AS kind, 'privacy' AS scope,
                           EXISTS (SELECT 1 FROM manual_privacy_undo_entries u
                                   WHERE u.history_id = h.id) AS is_undo,
                           NOT EXISTS (SELECT 1 FROM manual_privacy_history last
                                       WHERE last.source_id = h.source_id AND last.sha256 = h.sha256
                                         AND last.id > h.id) AS latest
                    FROM manual_privacy_history h WHERE h.source_id = ? AND ? IN ('all', 'privacy')
                    UNION ALL
                    SELECT h.*, 'category', 'organization', h.action = 'undo',
                           NOT EXISTS (SELECT 1 FROM organization_history last
                                       WHERE last.source_id = h.source_id AND last.sha256 = h.sha256
                                         AND last.id > h.id)
                    FROM organization_history h WHERE h.source_id = ? AND ? IN ('all', 'category')
                    UNION ALL
                    SELECT h.id, h.source_id, h.sha256, h.action, h.before_json, h.after_json,
                           h.created_at, 'category', 'review', h.action = 'reopened',
                           NOT EXISTS (SELECT 1 FROM review_history last
                                       WHERE last.source_id = h.source_id AND last.sha256 = h.sha256
                                         AND last.id > h.id)
                    FROM review_history h WHERE h.source_id = ? AND ? IN ('all', 'category')
                      AND (h.action IN ('approved', 'corrected', 'deferred') OR (h.action = 'reopened' AND h.note = 'undo'))
                    ORDER BY created_at DESC, id DESC, kind LIMIT ?
                )
                SELECT recent.*, (SELECT a.relative_path FROM assets a
                    WHERE a.source_id = recent.source_id AND a.sha256 = recent.sha256
                    ORDER BY (a.state = 'active') DESC, a.id LIMIT 1) AS path,
                    (SELECT {multimodel_insights.visual_risk_sql('a')} FROM assets a
                    WHERE a.source_id = recent.source_id AND a.sha256 = recent.sha256 LIMIT 1) AS risk,
                    (SELECT {multimodel_insights.ocr_privacy_sql('a')} FROM assets a
                    WHERE a.source_id = recent.source_id AND a.sha256 = recent.sha256 LIMIT 1) AS ocr_privacy
                FROM recent ORDER BY created_at DESC, id DESC, kind
                """,
                (source_id, kind, source_id, kind, source_id, kind, min(max(limit, 1), 200)),
            ).fetchall()
        return {"items": [{
            "historyId": row["id"], "sha256": row["sha256"], "kind": row["kind"],
            "scope": row["scope"], "name": Path(row["path"] or "").name or row["sha256"][:12],
            "before": json.loads(row["before_json"] or "null"),
            "after": json.loads(row["after_json"] or "null"),
            "createdAt": row["created_at"], "undoneAction": bool(row["is_undo"]),
            "thumbnail": f"/thumb/{row['sha256']}.jpg",
            "ocrPrivacy": bool(row["ocr_privacy"]),
            "rating": {0: "safe", 1: "mild", 2: "private"}.get(row["risk"], "all"),
            "canUndo": bool(row["latest"] and not row["is_undo"] and row["before_json"] != row["after_json"]),
        } for row in rows]}

    def undo_last(self, entries: Any, scope: str, *, recent: bool = False) -> dict[str, Any]:
        """Revert exactly the recorded human action per content; stale cursors are ignored."""
        if scope not in {"review", "artwork", "privacy", "organization"} or not isinstance(entries, list):
            raise ValueError("无效的撤回请求")
        limit = FAST_CONFIRM_LIMIT if scope in {"organization", "review"} else 200
        if not entries or len(entries) > limit:
            raise ValueError(f"每次必须撤回 1–{limit} 张图片")
        normalized: list[tuple[str, int]] = []
        for entry in entries:
            if not isinstance(entry, dict) or not SHA256_RE.fullmatch(str(entry.get("sha256", ""))):
                raise ValueError("撤回请求包含无效 SHA-256")
            try:
                history_id = int(entry.get("historyId"))
            except (TypeError, ValueError):
                raise ValueError("撤回请求缺少有效历史游标") from None
            normalized.append((str(entry["sha256"]), history_id))
        connection = self.connect()
        try:
            source_id = self.source_id(connection)
            now = utc_now()
            reverted = 0
            connection.execute("BEGIN IMMEDIATE")
            for sha256, history_id in normalized:
                if recent and scope == "review" and not connection.execute(
                    "SELECT 1 FROM review_history WHERE id = ? AND source_id = ? AND sha256 = ? AND action IN ('approved', 'corrected', 'deferred')",
                    (history_id, source_id, sha256),
                ).fetchone():
                    continue
                if scope == "review":
                    reverted += self._undo_review_one(connection, source_id, sha256, history_id, now)
                elif scope == "artwork":
                    reverted += self._undo_artwork_one(connection, source_id, sha256, history_id, now)
                elif scope == "privacy":
                    reverted += self._undo_privacy_one(connection, source_id, sha256, history_id, now)
                else:
                    reverted += self._undo_organization_one(connection, source_id, sha256, history_id, now)
            connection.commit()
            return {"scope": scope, "reverted": reverted, "updatedAt": now}
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def undo_review_operation(self, body: dict[str, Any]) -> dict[str, int]:
        operations = []
        for key, revert in (("organizationUndo", self._undo_organization_one),
                            ("reviewUndo", self._undo_review_one), ("privacyUndo", self._undo_privacy_one)):
            entries = body.get(key, [])
            if not isinstance(entries, list) or len(entries) > FAST_CONFIRM_LIMIT:
                raise ValueError("撤回记录无效")
            for entry in entries:
                if not isinstance(entry, dict) or not SHA256_RE.fullmatch(str(entry.get("sha256", ""))):
                    raise ValueError("撤回记录缺少有效图片")
                history_id = entry.get("historyId")
                if type(history_id) is not int or history_id <= 0:
                    raise ValueError("撤回记录缺少有效游标")
                operations.append((revert, entry["sha256"], history_id))
        if not operations:
            raise ValueError("没有可撤回的操作")
        with closing(self.connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            source_id = self.source_id(connection)
            now = utc_now()
            for revert, sha, history_id in operations:
                if not revert(connection, source_id, sha, history_id, now):
                    connection.rollback()
                    return {"reverted": 0}
        return {"reverted": len(operations)}

    def _undo_review_one(
        self, connection: sqlite3.Connection, source_id: int, sha256: str,
        history_id: int, now: str,
    ) -> int:
        latest = connection.execute(
            """
            SELECT id, action, before_json FROM review_history
            WHERE source_id = ? AND sha256 = ? ORDER BY id DESC LIMIT 1
            """,
            (source_id, sha256),
        ).fetchone()
        if latest is None or int(latest["id"]) != history_id or str(latest["action"]) == "reopened":
            return 0
        before = json.loads(latest["before_json"]) if latest["before_json"] else None
        current = connection.execute(
            "SELECT status, standard_json, note, updated_at FROM review_state WHERE source_id = ? AND sha256 = ?",
            (source_id, sha256),
        ).fetchone()
        current_payload = dict(current) if current else None
        connection.execute(
            "DELETE FROM review_state WHERE source_id = ? AND sha256 = ?", (source_id, sha256)
        )
        if before:
            connection.execute(
                """
                INSERT INTO review_state(source_id, sha256, status, standard_json, note, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    source_id, sha256, str(before.get("status") or ""),
                    before.get("standard_json"), before.get("note"), now,
                ),
            )
        connection.execute(
            """
            INSERT INTO review_history(source_id, sha256, action, before_json, after_json, note, created_at)
            VALUES (?, ?, 'reopened', ?, ?, 'undo', ?)
            """,
            (
                source_id, sha256,
                json.dumps(current_payload, ensure_ascii=False) if current_payload else None,
                json.dumps(before, ensure_ascii=False) if before else None, now,
            ),
        )
        return 1

    def _undo_artwork_one(
        self, connection: sqlite3.Connection, source_id: int, sha256: str,
        history_id: int, now: str,
    ) -> int:
        latest = connection.execute(
            """
            SELECT id, action, before_json FROM manual_artwork_history
            WHERE source_id = ? AND sha256 = ? ORDER BY id DESC LIMIT 1
            """,
            (source_id, sha256),
        ).fetchone()
        if latest is None or int(latest["id"]) != history_id:
            return 0
        before = json.loads(latest["before_json"]) if latest["before_json"] else None
        if str(latest["action"]) == "cleared" and before is None:
            return 0
        current = connection.execute(
            "SELECT * FROM manual_artwork_state WHERE source_id = ? AND sha256 = ?",
            (source_id, sha256),
        ).fetchone()
        current_payload = dict(current) if current else None
        if before:
            decision = str(before.get("decision") or "")
            basis = str(before.get("basis") or "")
            if decision not in {"artwork", "not_artwork"} or basis not in {"manual", "accepted_general_model"}:
                raise ValueError("历史 artwork 状态无效，无法撤回")
            definition_version = int(before.get("definition_version") or ARTWORK_DEFINITION_VERSION)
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
                (
                    source_id, sha256, decision, basis, definition_version,
                    before.get("source_model"), before.get("source_model_version"), now,
                ),
            )
            history_action = (
                "accept_model" if basis == "accepted_general_model"
                else ("set_artwork" if decision == "artwork" else "set_not_artwork")
            )
        else:
            connection.execute(
                "DELETE FROM manual_artwork_state WHERE source_id = ? AND sha256 = ?",
                (source_id, sha256),
            )
            history_action = "cleared"
        connection.execute(
            """
            INSERT INTO manual_artwork_history(source_id, sha256, action, before_json, after_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                source_id, sha256, history_action,
                json.dumps(current_payload, ensure_ascii=False) if current_payload else None,
                json.dumps(before, ensure_ascii=False) if before else None, now,
            ),
        )
        return 1

    def _undo_privacy_one(
        self, connection: sqlite3.Connection, source_id: int, sha256: str,
        history_id: int, now: str,
    ) -> int:
        latest = connection.execute(
            """
            SELECT id, action, before_json FROM manual_privacy_history
            WHERE source_id = ? AND sha256 = ? ORDER BY id DESC LIMIT 1
            """,
            (source_id, sha256),
        ).fetchone()
        if latest is None or int(latest["id"]) != history_id:
            return 0
        if connection.execute(
            "SELECT 1 FROM manual_privacy_undo_entries WHERE history_id = ?", (history_id,),
        ).fetchone():
            return 0
        before = json.loads(latest["before_json"]) if latest["before_json"] else None
        if str(latest["action"]) == "cleared" and before is None:
            return 0
        current = connection.execute(
            "SELECT * FROM manual_privacy_state WHERE source_id = ? AND sha256 = ?",
            (source_id, sha256),
        ).fetchone()
        current_payload = dict(current) if current else None
        if before:
            tag = before.get("tag") or "private_self"
            connection.execute(
                """
                INSERT INTO manual_privacy_state(source_id, sha256, tag, basis, updated_at)
                VALUES (?, ?, ?, 'manual', ?)
                ON CONFLICT(source_id, sha256) DO UPDATE SET
                  tag = excluded.tag, basis = excluded.basis, updated_at = excluded.updated_at
                """,
                (source_id, sha256, tag, now),
            )
            history_action = f"set_{tag}"
        else:
            connection.execute(
                "DELETE FROM manual_privacy_state WHERE source_id = ? AND sha256 = ?",
                (source_id, sha256),
            )
            history_action = "cleared"
        undo_entry = connection.execute(
            """
            INSERT INTO manual_privacy_history(source_id, sha256, action, before_json, after_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                source_id, sha256, history_action,
                json.dumps(current_payload, ensure_ascii=False) if current_payload else None,
                json.dumps(before, ensure_ascii=False) if before else None, now,
            ),
        )
        connection.execute(
            "INSERT INTO manual_privacy_undo_entries(history_id) VALUES (?)", (undo_entry.lastrowid,),
        )
        return 1

    def _undo_organization_one(
        self, connection: sqlite3.Connection, source_id: int, sha256: str,
        history_id: int, now: str,
    ) -> int:
        latest = connection.execute(
            """
            SELECT id, action, before_json FROM organization_history
            WHERE source_id = ? AND sha256 = ? ORDER BY id DESC LIMIT 1
            """,
            (source_id, sha256),
        ).fetchone()
        if latest is None or int(latest["id"]) != history_id or latest["action"] == "undo":
            return 0
        before = json.loads(latest["before_json"]) if latest["before_json"] else None
        current = connection.execute(
            "SELECT * FROM organization_state WHERE source_id = ? AND sha256 = ?",
            (source_id, sha256),
        ).fetchone()
        current_payload = dict(current) if current else None
        connection.execute(
            "DELETE FROM organization_state WHERE source_id = ? AND sha256 = ?",
            (source_id, sha256),
        )
        if before:
            category = before.get("category")
            if category is not None and str(category) not in catalog.MAIN_CATEGORIES:
                raise ValueError("历史大分类无效，无法撤回")
            connection.execute(
                """
                INSERT INTO organization_state(
                  source_id, sha256, category, status, basis, note, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    source_id, sha256, category, str(before.get("status") or "pending"),
                    before.get("basis"), before.get("note"), now,
                ),
            )
        connection.execute(
            """
            INSERT INTO organization_history(
              source_id, sha256, action, before_json, after_json, created_at
            ) VALUES (?, ?, 'undo', ?, ?, ?)
            """,
            (
                source_id, sha256,
                json.dumps(current_payload, ensure_ascii=False) if current_payload else None,
                json.dumps(before, ensure_ascii=False) if before else None, now,
            ),
        )
        return 1
