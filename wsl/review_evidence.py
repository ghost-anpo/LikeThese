from __future__ import annotations

import json
from typing import Any
from review_common import ANALYSIS_MODEL_LABELS


class ReviewEvidence:
    @staticmethod
    def evidence_tag_condition(tag: str) -> tuple[str, list[Any]]:
        """Build an exact, namespaced model-tag predicate."""
        parts = tag.split(":", 2)
        if len(parts) < 2:
            raise ValueError("模型标签必须带来源前缀")
        source = parts[0].lower()
        if source == "vision" and len(parts) == 3:
            scalar_fields = {
                "content": "contentType", "capture": "captureType",
                "medium": "visualMedium", "sensitivity": "sensitivity",
                "person": "realPerson", "metadata": "metadataStatus",
            }
            array_fields = {
                "purpose": "purposeTags", "subject": "subjectTags",
                "scene": "sceneTags", "document": "documentTags",
                "ui": "uiTags", "privacy": "privacySignals",
                "quality": "qualityTags", "artwork": "artworkTags",
            }
            if parts[1] in scalar_fields:
                return (
                    "EXISTS (SELECT 1 FROM specialized_analysis st WHERE "
                    "st.source_id = a.source_id AND st.sha256 = a.sha256 "
                    "AND st.analysis_kind = 'general_vision_classifier' "
                    "AND st.status = 'succeeded' "
                    f"AND json_extract(st.result_json, '$.{scalar_fields[parts[1]]}') = ?)",
                    [parts[2]],
                )
            if parts[1] in array_fields:
                return (
                    "EXISTS (SELECT 1 FROM specialized_analysis st, "
                    f"json_each(json_extract(st.result_json, '$.{array_fields[parts[1]]}')) jt "
                    "WHERE st.source_id = a.source_id AND st.sha256 = a.sha256 "
                    "AND st.analysis_kind = 'general_vision_classifier' "
                    "AND st.status = 'succeeded' AND jt.value = ?)", [parts[2]],
                )
        if source == "wd" and len(parts) == 3 and parts[1] in {"general", "character"}:
            column = "general_tags_json" if parts[1] == "general" else "character_tags_json"
            return (
                "EXISTS (SELECT 1 FROM specialized_analysis st, json_each(st.%s) jt "
                "WHERE st.source_id = a.source_id AND st.sha256 = a.sha256 "
                "AND st.analysis_kind = 'wd_tagger' AND st.status = 'succeeded' "
                "AND json_extract(jt.value, '$.name') = ?)" % column,
                [parts[2]],
            )
        if source == "wd" and len(parts) == 3 and parts[1] == "rating":
            return (
                "EXISTS (SELECT 1 FROM specialized_analysis st WHERE st.source_id = a.source_id "
                "AND st.sha256 = a.sha256 AND st.analysis_kind = 'wd_tagger' "
                "AND st.status = 'succeeded' AND st.rating = ?)", [parts[2]],
            )
        if source == "ram" and len(parts) == 3 and parts[1] in {"selected", "candidate"}:
            field = "selectedTags" if parts[1] == "selected" else "candidateTags"
            return (
                "EXISTS (SELECT 1 FROM specialized_analysis st, "
                f"json_each(json_extract(st.result_json, '$.{field}')) jt "
                "WHERE st.source_id = a.source_id AND st.sha256 = a.sha256 "
                "AND st.analysis_kind = 'general_dense_tagger' AND st.status = 'succeeded' "
                "AND json_extract(jt.value, '$.name') = ?)", [parts[2]],
            )
        if source == "summary" and len(parts) == 3 and parts[1] == "tag":
            return (
                "EXISTS (SELECT 1 FROM specialized_analysis st, "
                "json_each(json_extract(st.result_json, '$.summaryTags')) jt "
                "WHERE st.source_id = a.source_id AND st.sha256 = a.sha256 "
                "AND st.analysis_kind = 'important_tag_summary' AND st.status = 'succeeded' "
                "AND json_extract(jt.value, '$.name') = ?)", [parts[2]],
            )
        if source == "ocr" and len(parts) == 3 and parts[1] in {"privacy", "adult", "content"}:
            field = {"privacy": "privacyTags", "adult": "adultTags", "content": "contentTags"}[parts[1]]
            return (
                "EXISTS (SELECT 1 FROM specialized_analysis st, "
                f"json_each(json_extract(st.result_json, '$.{field}')) jt "
                "WHERE st.source_id = a.source_id AND st.sha256 = a.sha256 "
                "AND st.analysis_kind = 'text_safety_ocr' AND st.status = 'succeeded' "
                "AND jt.value = ?)", [parts[2]],
            )
        if source == "textsafe" and len(parts) == 3 and parts[1] in {"severity", "category"}:
            if parts[1] == "severity":
                return (
                    "EXISTS (SELECT 1 FROM specialized_analysis st WHERE st.source_id = a.source_id "
                    "AND st.sha256 = a.sha256 AND st.analysis_kind = 'text_safety_semantics' "
                    "AND st.status = 'succeeded' AND json_extract(st.result_json, '$.severity') = ?)",
                [parts[2]],
            )
        if source == "joy" and len(parts) == 3 and parts[1] == "tag":
            return (
                "EXISTS (SELECT 1 FROM specialized_analysis st, "
                "json_each(json_extract(st.result_json, '$.detailedTags')) jt "
                "WHERE st.source_id = a.source_id AND st.sha256 = a.sha256 "
                "AND st.analysis_kind = 'adult_semantic_captioner' AND st.status = 'succeeded' "
                "AND json_extract(jt.value, '$.name') = ?)", [parts[2]],
            )
            return (
                "EXISTS (SELECT 1 FROM specialized_analysis st, "
                "json_each(json_extract(st.result_json, '$.categories')) jt "
                "WHERE st.source_id = a.source_id AND st.sha256 = a.sha256 "
                "AND st.analysis_kind = 'text_safety_semantics' AND st.status = 'succeeded' "
                "AND jt.value = ?)", [parts[2]],
            )
        if source == "textprivacy" and len(parts) == 3 and parts[1] in {"level", "category"}:
            if parts[1] == "level":
                return (
                    "EXISTS (SELECT 1 FROM specialized_analysis st WHERE st.source_id = a.source_id "
                    "AND st.sha256 = a.sha256 AND st.analysis_kind = 'text_privacy_semantics' "
                    "AND st.status = 'succeeded' AND json_extract(st.result_json, '$.privacyLevel') = ?)",
                    [parts[2]],
                )
            return (
                "EXISTS (SELECT 1 FROM specialized_analysis st, "
                "json_each(json_extract(st.result_json, '$.categories')) jt "
                "WHERE st.source_id = a.source_id AND st.sha256 = a.sha256 "
                "AND st.analysis_kind = 'text_privacy_semantics' AND st.status = 'succeeded' "
                "AND jt.value = ?)", [parts[2]],
            )
        if source == "nudenet" and len(parts) == 2 and parts[1] == "explicit":
            return (
                "EXISTS (SELECT 1 FROM specialized_analysis st WHERE st.source_id = a.source_id "
                "AND st.sha256 = a.sha256 AND st.analysis_kind = 'explicit_region_detector' "
                "AND st.status = 'succeeded' AND json_extract(st.result_json, '$.explicitCandidate') = 1)", [],
            )
        if source == "nudenet" and len(parts) == 2:
            return (
                "EXISTS (SELECT 1 FROM specialized_analysis st, "
                "json_each(json_extract(st.result_json, '$.detections')) jt "
                "WHERE st.source_id = a.source_id AND st.sha256 = a.sha256 "
                "AND st.analysis_kind = 'explicit_region_detector' AND st.status = 'succeeded' "
                "AND json_extract(jt.value, '$.type') = ?)", [parts[1]],
            )
        if source == "marqo" and len(parts) == 2 and parts[1] in {"nsfw", "sfw"}:
            return (
                "EXISTS (SELECT 1 FROM specialized_analysis st WHERE st.source_id = a.source_id "
                "AND st.sha256 = a.sha256 AND st.analysis_kind = 'nsfw_image_classifier' "
                "AND st.status = 'succeeded' AND json_extract(st.result_json, '$.label') = ?)", [parts[1]],
            )
        raise ValueError("未知的模型标签筛选")

    def evidence_facets(self) -> dict[str, Any]:
        connection = self.connect()
        try:
            source_id = self.source_id(connection)
            active_profiles = self.active_model_profiles(connection)
            rows = connection.execute(
                """
                SELECT * FROM (
                  SELECT sa.*, ROW_NUMBER() OVER (
                    PARTITION BY sa.sha256, sa.analysis_kind, sa.model_id
                    ORDER BY sa.analyzed_at DESC, sa.id DESC
                  ) AS result_order
                  FROM specialized_analysis sa
                  WHERE sa.source_id = ? AND sa.status = 'succeeded'
                    AND EXISTS (
                      SELECT 1 FROM assets active_asset
                      WHERE active_asset.source_id = sa.source_id
                        AND active_asset.sha256 = sa.sha256
                        AND active_asset.state = 'active'
                    )
                ) WHERE result_order = 1
                """, (source_id,),
            ).fetchall()
            model_counts: dict[tuple[str, str], int] = {}
            tag_counts: dict[tuple[str, str], int] = {}
            for row in rows:
                kind = str(row["analysis_kind"])
                model_id = str(row["model_id"])
                profile = active_profiles.get(kind)
                if profile and (
                    model_id != profile["modelId"]
                    or str(row["model_revision"]) != profile["modelRevision"]
                    or int(row["preprocessing_version"]) != profile["preprocessingVersion"]
                    or int(row["result_schema_version"]) != profile["resultSchemaVersion"]
                ):
                    continue
                model_counts[(kind, model_id)] = model_counts.get((kind, model_id), 0) + 1
                result = json.loads(row["result_json"] or "{}")
                tags: set[str] = set()
                if kind == "general_vision_classifier":
                    scalar_fields = {
                        "content": "contentType", "capture": "captureType",
                        "medium": "visualMedium", "sensitivity": "sensitivity",
                        "person": "realPerson", "metadata": "metadataStatus",
                    }
                    array_fields = {
                        "purpose": "purposeTags", "subject": "subjectTags",
                        "scene": "sceneTags", "document": "documentTags",
                        "ui": "uiTags", "privacy": "privacySignals",
                        "quality": "qualityTags", "artwork": "artworkTags",
                    }
                    for prefix, field in scalar_fields.items():
                        if result.get(field):
                            tags.add(f"vision:{prefix}:{result[field]}")
                    for prefix, field in array_fields.items():
                        tags.update(f"vision:{prefix}:{value}" for value in result.get(field, []))
                elif kind == "wd_tagger":
                    if row["rating"]:
                        tags.add(f"wd:rating:{row['rating']}")
                    for item in json.loads(row["general_tags_json"] or "[]"):
                        tags.add(f"wd:general:{item['name']}")
                    for item in json.loads(row["character_tags_json"] or "[]"):
                        tags.add(f"wd:character:{item['name']}")
                elif kind == "general_dense_tagger":
                    tags.update(
                        f"ram:selected:{item['name']}"
                        for item in result.get("selectedTags", []) if item.get("name")
                    )
                    tags.update(
                        f"ram:candidate:{item['name']}"
                        for item in result.get("candidateTags", []) if item.get("name")
                    )
                elif kind == "important_tag_summary":
                    tags.update(
                        f"summary:tag:{item['name']}"
                        for item in result.get("summaryTags", []) if item.get("name")
                    )
                elif kind == "adult_semantic_captioner":
                    tags.update(
                        f"joy:tag:{item['name']}"
                        for item in result.get("detailedTags", []) if item.get("name")
                    )
                elif kind == "text_safety_ocr":
                    for group, field in (("privacy", "privacyTags"), ("adult", "adultTags"), ("content", "contentTags")):
                        tags.update(f"ocr:{group}:{value}" for value in result.get(field, []))
                elif kind == "text_safety_semantics":
                    if result.get("severity"):
                        tags.add(f"textsafe:severity:{result['severity']}")
                    tags.update(f"textsafe:category:{value}" for value in result.get("categories", []))
                elif kind == "text_privacy_semantics":
                    if result.get("privacyLevel"):
                        tags.add(f"textprivacy:level:{result['privacyLevel']}")
                    tags.update(f"textprivacy:category:{value}" for value in result.get("categories", []))
                elif kind == "explicit_region_detector":
                    if result.get("explicitCandidate"):
                        tags.add("nudenet:explicit")
                    tags.update(f"nudenet:{item['type']}" for item in result.get("detections", []))
                elif kind == "nsfw_image_classifier" and result.get("label"):
                    tags.add(f"marqo:{result['label']}")
                for value in tags:
                    key = (kind, value)
                    tag_counts[key] = tag_counts.get(key, 0) + 1
            labels = ANALYSIS_MODEL_LABELS
            represented_kinds = {kind for kind, _model_id in model_counts}
            models = []
            for (kind, model_id), count in sorted(model_counts.items()):
                profile = active_profiles.get(kind)
                models.append({
                    "value": kind, "label": labels.get(kind, kind),
                    "modelId": model_id, "count": count,
                    "profileKey": profile["profileKey"] if profile else "",
                    "modelRevision": profile["modelRevision"] if profile else "",
                })
            models.extend(
                {
                    "value": kind, "label": label,
                    "modelId": active_profiles.get(kind, {}).get("modelId", ""),
                    "modelRevision": active_profiles.get(kind, {}).get("modelRevision", ""),
                    "profileKey": active_profiles.get(kind, {}).get("profileKey", ""),
                    "count": 0,
                }
                for kind, label in labels.items() if kind not in represented_kinds
            )
            tags = [
                {"analysisKind": kind, "value": value, "count": count}
                for (kind, value), count in sorted(
                    tag_counts.items(), key=lambda item: (-item[1], item[0][1])
                )
            ]
            return {"models": models, "tags": tags}
        finally:
            connection.close()
