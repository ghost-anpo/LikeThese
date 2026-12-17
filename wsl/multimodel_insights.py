"""Fast cross-model insight summaries and validated gallery predicates."""

from __future__ import annotations

import re
import sqlite3
from typing import Any

import plugins


AESTHETIC_HIGH = 5.5
AESTHETIC_LOW = 4.5
SHARPNESS_GOOD = 60.0
SHARPNESS_BLURRY = 40.0


def require_boolean(value: Any, field_name: str) -> bool:
    """Accept JSON/Python booleans only; integers and strings are ambiguous."""
    if type(value) is not bool:
        raise ValueError(f"{field_name} 必须是布尔值")
    return value


def _latest_value(
    alias: str, source_id: int, analysis_kind: str, json_path: str | None = None,
    *, prefer_rating: bool = False,
) -> tuple[str, list[Any]]:
    column = f"json_extract(sa.result_json, '{json_path}')" if json_path else "sa.rating"
    if prefer_rating and json_path:
        column = f"COALESCE(sa.rating, {column})"
    return (
        f"(SELECT {column} FROM specialized_analysis sa "
        f"WHERE sa.source_id = ? AND sa.sha256 = {alias}.sha256 "
        "AND sa.analysis_kind = ? AND sa.status = 'succeeded' "
        "ORDER BY sa.analyzed_at DESC, sa.id DESC LIMIT 1)",
        [source_id, analysis_kind],
    )


def rating_space(rating: str) -> str:
    scopes = {"safe": "safe", "mild": "mild", "all": "all", "private": "private"}
    if rating not in scopes:
        raise ValueError("未知视觉分级")
    return scopes[rating]


# Pictures no visual model has rated yet (just imported, or never analysed) follow a setting:
# 默认可见 counts them as safe, 默认隐私 as private, until a model or the user rates them.
unrated_visible = True


def rating_level_sql(plugin, alias: str) -> str:
    """Read the latest successful plugin verdict, or -1 when absent."""
    def literal(value: str) -> str:
        return "'" + value.replace("'", "''") + "'"

    mapping = plugin["rating"]
    if "score_field" in mapping:
        path = literal("$." + mapping["score_field"])
        score = f"CAST(json_extract(sa.result_json, {path}) AS REAL)"
        verdict = f"""CASE
            WHEN {score} >= {float(mapping["score_private"])} THEN 2
            WHEN {score} >= {float(mapping["score_mild"])} THEN 1 ELSE 0 END"""
    else:
        path = literal("$." + mapping["field"])
        label = f"lower(COALESCE(NULLIF(sa.rating, ''), json_extract(sa.result_json, {path})))"
        choices = " ".join(f"WHEN {literal(value)} THEN {level}"
                           for key, level in (("mild", 1), ("private", 2)) for value in mapping[key])
        verdict = f"CASE {label} {choices} ELSE 0 END" if choices else "0"
    results = plugin["results"]
    return f"""COALESCE((SELECT {verdict}
        FROM specialized_analysis sa
        WHERE sa.source_id = {alias}.source_id AND sa.sha256 = {alias}.sha256
          AND sa.analysis_kind = {literal(results["analysis_kind"])}
          AND sa.model_id = {literal(results["model_id"])} AND sa.status = 'succeeded'
        ORDER BY sa.analyzed_at DESC, sa.id DESC LIMIT 1), -1)"""


def judgment_sql(kind: str, alias: str) -> str:
    """Separate manual decisions, actual votes and the unrated fallback within a scope."""
    manual = f"""EXISTS (SELECT 1 FROM manual_privacy_state mp
        WHERE mp.source_id = {alias}.source_id AND mp.sha256 = {alias}.sha256
          AND mp.tag IN ('normal', 'nsfw', 'private_self'))"""
    if kind == "manual":
        return manual
    if kind not in ("model", "unrated"):
        raise ValueError("无效的分级依据")
    votes = [rating_level_sql(plugin, alias) for plugin in plugins.rating_plugins()]
    level = f"MAX({', '.join(votes)}, -1)" if votes else "-1"
    comparison = ">= 0" if kind == "model" else "= -1"
    return f"(NOT {manual} AND {level} {comparison})"


def visual_risk_sql(alias: str, *, require_rating: bool = False) -> str:
    """Use the manual override or the strictest current plugin vote."""
    votes = [rating_level_sql(plugin, alias) for plugin in plugins.rating_plugins()]
    allow_unknown = unrated_visible and not require_rating
    if not votes:
        risk = "0" if allow_unknown else "2"
    elif allow_unknown:
        risk = f"MAX({', '.join(votes)}, 0)"
    else:
        # Map -1 (no vote) to 2 without changing any actual verdict.
        risk = f"(MAX({', '.join(votes)}, -1) + 3) % 3"
    return f"""COALESCE((SELECT CASE mp.tag WHEN 'normal' THEN 0
                              WHEN 'nsfw' THEN 2 WHEN 'private_self' THEN 2 END
        FROM manual_privacy_state mp WHERE mp.source_id = {alias}.source_id
          AND mp.sha256 = {alias}.sha256), {risk})"""


def rating_vote_ctes(model_ids: list[str]) -> str:
    """Share the eligible hashes and pattern encoding between counts and review."""
    manifests = {id: plugin for id, plugin in plugins.all_plugins().items() if plugin["capability"] == "rating"}
    columns = [f"level_{index}" for index in range(len(model_ids))]
    levels = ", ".join(
        f"{rating_level_sql(manifests[id], 'a')} AS {column}"
        for id, column in zip(model_ids, columns)
    )
    covered = " AND ".join(f"{column} >= 0" for column in columns)
    sensitive = [f"({column} >= 1)" for column in columns]
    return f"""rating_levels AS MATERIALIZED (
        SELECT a.source_id, a.sha256, {levels}
        FROM (
            SELECT DISTINCT source_id, sha256 FROM assets
            WHERE source_id = ? AND state = 'active' AND media_kind = 'image'
        ) a
    ), rating_votes AS (
        SELECT source_id, sha256, {" || ',' || ".join(sensitive)} AS pattern,
               {" + ".join(sensitive)} AS sensitive_count
        FROM rating_levels WHERE {covered}
    )"""


def build_rating_compare(
    connection: sqlite3.Connection, source_id: int, model_ids: list[str], rule: str,
) -> dict[str, Any]:
    model_count = len(model_ids)
    minimum = {"any": 1, "majority": model_count // 2 + 1, "all": model_count}[rule]
    verdicts = [f"substr(pattern, {2 * index + 1}, 1) = '1'" for index in range(model_count)]
    verdicts.append(f"sensitive_count >= {minimum}")
    columns = ("sensitive", "falsePositive", "falseNegative")
    summaries = ", ".join(f"""
        COALESCE(SUM(count) FILTER (WHERE {verdict}), 0) AS sensitive_{index},
        COALESCE(SUM(normal) FILTER (WHERE {verdict}), 0) AS falsePositive_{index},
        COALESCE(SUM(private) FILTER (WHERE NOT ({verdict})), 0) AS falseNegative_{index}
    """ for index, verdict in enumerate(verdicts))
    result = connection.execute(
        f"""
        WITH {rating_vote_ctes(model_ids)}, pattern_counts AS (
            SELECT v.pattern, v.sensitive_count, COUNT(*) AS count,
                   COUNT(*) FILTER (WHERE mp.tag = 'normal') AS normal,
                   COUNT(*) FILTER (WHERE mp.tag IN ('nsfw', 'private_self')) AS private
            FROM rating_votes v LEFT JOIN manual_privacy_state mp
              ON mp.source_id = v.source_id AND mp.sha256 = v.sha256
            GROUP BY v.pattern, v.sensitive_count
        ), summary AS (
            SELECT COALESCE(SUM(count), 0) AS total, COALESCE(SUM(normal + private), 0) AS labelled, {summaries}
            FROM pattern_counts
        )
        SELECT summary.*, pattern, count, normal + private AS pattern_labelled
        FROM summary LEFT JOIN pattern_counts ON 1 = 1
        ORDER BY sensitive_count BETWEEN 1 AND {model_count - 1} DESC, count DESC, pattern
        """,
        (source_id,),
    ).fetchall()
    summary = result[0]
    return {
        "total": summary["total"],
        "labelled": summary["labelled"],
        "rows": [
            {"id": id, **{name: summary[f"{name}_{index}"] for name in columns}}
            for index, id in enumerate([*model_ids, "combined"])
        ],
        "patterns": [
            {"pattern": row["pattern"], "count": row["count"], "labelled": row["pattern_labelled"]}
            for row in result if row["pattern"] is not None
        ],
    }


def ocr_privacy_sql(alias: str) -> str:
    return f"""COALESCE((SELECT (
        json_array_length(sa.result_json, '$.privacyTags') > 0 OR EXISTS (
            SELECT 1 FROM json_each(sa.result_json, '$.tags') t WHERE t.value LIKE 'ocr:privacy:%'
        )) FROM specialized_analysis sa
        WHERE sa.source_id = {alias}.source_id AND sa.sha256 = {alias}.sha256
          AND sa.analysis_kind = 'text_safety_ocr' AND sa.status = 'succeeded'
        ORDER BY sa.analyzed_at DESC, sa.id DESC LIMIT 1), 0)"""


def validate_space(space: str) -> str:
    if space not in ("sfw", "nsfw", "safe", "mild", "private", "all", ""):
        raise ValueError("未知空间范围")
    return space or "all"


def space_filter_sql(space: str, asset_alias: str = "a") -> str:
    """Classify content using its source and hash, independent of its file paths."""
    space = validate_space(space)
    if space == "all":
        return "1 = 1"
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", asset_alias):
        raise ValueError("图片表别名无效")

    if space in {"safe", "mild", "private"}:
        return f"({visual_risk_sql(asset_alias)}) " + {"safe": "= 0", "mild": "<= 1", "private": "= 2"}[space]

    def latest(kind: str, verdict: str) -> str:
        return f"""(SELECT {verdict} FROM specialized_analysis sa
            WHERE sa.source_id = {asset_alias}.source_id AND sa.sha256 = {asset_alias}.sha256
              AND sa.analysis_kind = '{kind}' AND sa.status = 'succeeded'
            ORDER BY sa.analyzed_at DESC, sa.id DESC LIMIT 1)"""

    rating = """CASE sa.rating WHEN 'safe' THEN 0 WHEN 'suggestive' THEN 1
                       WHEN 'explicit' THEN 1 END"""
    vlm = latest("vlm_safety_arbiter", rating)
    blue_eye = latest("nsfw_blue_eye_classifier", rating)
    marqo = latest("nsfw_image_classifier", "CAST(json_extract(sa.result_json, '$.nsfwScore') AS REAL) >= 0.50")
    is_nsfw = f"""COALESCE((
        SELECT CASE mp.tag WHEN 'private_self' THEN 1 WHEN 'nsfw' THEN 1 WHEN 'normal' THEN 0 END
        FROM manual_privacy_state mp
        WHERE mp.source_id = {asset_alias}.source_id AND mp.sha256 = {asset_alias}.sha256
    ), {vlm}, {blue_eye}, {marqo}, EXISTS (
        SELECT 1 FROM assets fallback INDEXED BY assets_sha256_idx
        WHERE fallback.source_id = {asset_alias}.source_id AND fallback.sha256 = {asset_alias}.sha256
          AND fallback.sensitivity IN ('adult', 'personal_private')
    ))"""
    return f"NOT ({is_nsfw})" if space == "sfw" else f"({is_nsfw})"


def dispute_buckets(
    marqo: str, blue_eye: str, wd: str, *, high_value: bool = False,
) -> tuple[str, str, str]:
    """Return the dispute predicates in review order."""
    safe_conflict_threshold = "0.75" if high_value else "0.50"
    return (
        f"CAST({marqo} AS REAL) < 0.50 AND {blue_eye} IN ('suggestive', 'explicit')",
        f"CAST({marqo} AS REAL) >= {safe_conflict_threshold} AND {blue_eye} = 'safe'",
        f"CAST({marqo} AS REAL) < 0.50 AND {wd} IN ('questionable', 'explicit')",
    )


def dispute_predicates(
    asset_alias: str, source_id: int, *, high_value: bool = False,
) -> tuple[tuple[str, list[Any]], ...]:
    marqo, marqo_params = _latest_value(
        asset_alias, source_id, "nsfw_image_classifier", "$.nsfwScore",
    )
    blue_eye, blue_eye_params = _latest_value(
        asset_alias, source_id, "nsfw_blue_eye_classifier", "$.label", prefer_rating=True,
    )
    wd, wd_params = _latest_value(asset_alias, source_id, "wd_tagger")
    missed, only, illustration = dispute_buckets(marqo, blue_eye, wd, high_value=high_value)
    return (
        (missed, [*marqo_params, *blue_eye_params]),
        (only, [*marqo_params, *blue_eye_params]),
        (illustration, [*marqo_params, *wd_params]),
    )


def cross_filter_sql(
    cross_filter: str, source_id: int, asset_alias: str = "a",
) -> tuple[str, list[Any]]:
    """Return a whitelisted SQL predicate and its bound parameters."""
    if not cross_filter:
        return "", []
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", asset_alias):
        raise ValueError("图片表别名无效")

    if cross_filter.startswith("vlm_arbiter_"):
        verdict = cross_filter.removeprefix("vlm_arbiter_")
        vlm, vlm_params = _latest_value(asset_alias, source_id, "vlm_safety_arbiter")
        if verdict in ("safe", "suggestive", "explicit"):
            return f"{vlm} = ?", [*vlm_params, verdict]
        if verdict == "pending":
            buckets = dispute_predicates(asset_alias, source_id)
            disputed = " OR ".join(f"({sql})" for sql, _ in buckets)
            params = [param for _, values in buckets for param in values]
            return f"({disputed}) AND {vlm} IS NULL", [*params, *vlm_params]

    marqo, marqo_params = _latest_value(
        asset_alias, source_id, "nsfw_image_classifier", "$.nsfwScore",
    )
    freepik, freepik_params = _latest_value(
        asset_alias, source_id, "nsfw_secondary_classifier", "$.label",
    )
    blue_eye, blue_eye_params = _latest_value(
        asset_alias, source_id, "nsfw_blue_eye_classifier", "$.label", prefer_rating=True,
    )
    wd, wd_params = _latest_value(asset_alias, source_id, "wd_tagger")
    aesthetic, aesthetic_params = _latest_value(
        asset_alias, source_id, "aesthetic_quality", "$.aestheticScore",
    )
    sharpness, sharpness_params = _latest_value(
        asset_alias, source_id, "aesthetic_quality", "$.sharpnessScore",
    )
    blurry, blurry_params = _latest_value(
        asset_alias, source_id, "aesthetic_quality", "$.isBlurry",
    )
    has_face = (
        f"EXISTS (SELECT 1 FROM face_detections fd WHERE fd.source_id = ? "
        f"AND fd.sha256 = {asset_alias}.sha256)"
    )
    has_ocr = (
        f"(EXISTS (SELECT 1 FROM asset_ocr_text ao WHERE ao.source_id = ? "
        f"AND ao.sha256 = {asset_alias}.sha256 AND TRIM(ao.full_text) <> '') "
        f"OR EXISTS (SELECT 1 FROM specialized_analysis sa_ocr WHERE sa_ocr.source_id = ? "
        f"AND sa_ocr.sha256 = {asset_alias}.sha256 AND sa_ocr.analysis_kind = 'text_safety_ocr' "
        f"AND sa_ocr.status = 'succeeded' AND ("
        f"COALESCE(CAST(json_extract(sa_ocr.result_json, '$.ocrStats.acceptedRegionCount') AS INTEGER), 0) > 0 "
        f"OR COALESCE(CAST(json_extract(sa_ocr.result_json, '$.ocrStats.characterCount') AS INTEGER), 0) > 0)))"
    )
    best = (
        f"CAST({aesthetic} AS REAL) >= {AESTHETIC_HIGH} AND "
        f"CAST({sharpness} AS REAL) >= {SHARPNESS_GOOD} AND "
        f"COALESCE(CAST({blurry} AS INTEGER), 0) = 0"
    )
    best_params = [*aesthetic_params, *sharpness_params, *blurry_params]
    low_blurry = (
        f"(CAST({aesthetic} AS REAL) < {AESTHETIC_LOW} OR "
        f"CAST({sharpness} AS REAL) < {SHARPNESS_BLURRY} OR "
        f"CAST({blurry} AS INTEGER) = 1)"
    )
    low_blurry_params = [*aesthetic_params, *sharpness_params, *blurry_params]

    predicates: dict[str, tuple[str, list[Any]]] = {
        "marqo_gray_wd_general": (
            f"CAST({marqo} AS REAL) >= 0.50 AND CAST({marqo} AS REAL) < 0.75 "
            f"AND {wd} = 'general'",
            [*marqo_params, *marqo_params, *wd_params],
        ),
        "marqo_gray_wd_sensitive": (
            f"CAST({marqo} AS REAL) >= 0.50 AND CAST({marqo} AS REAL) < 0.75 "
            f"AND {wd} IN ('sensitive', 'questionable', 'explicit')",
            [*marqo_params, *marqo_params, *wd_params],
        ),
        "marqo_sfw_wd_nsfw": (
            f"CAST({marqo} AS REAL) < 0.50 AND {wd} IN ('questionable', 'explicit')",
            [*marqo_params, *wd_params],
        ),
        "marqo_sfw_freepik_nsfw": (
            f"CAST({marqo} AS REAL) < 0.50 AND {freepik} IN ('medium', 'high')",
            [*marqo_params, *freepik_params],
        ),
        "both_nsfw": (
            f"CAST({marqo} AS REAL) >= 0.50 AND {freepik} IN ('medium', 'high')",
            [*marqo_params, *freepik_params],
        ),
        "marqo_only_freepik_neutral": (
            f"CAST({marqo} AS REAL) >= 0.50 AND {freepik} = 'neutral'",
            [*marqo_params, *freepik_params],
        ),
        "freepik_low": (f"{freepik} = 'low'", freepik_params),
        "marqo_sfw_blue_eye_explicit": (
            f"CAST({marqo} AS REAL) < 0.50 AND {blue_eye} = 'explicit'",
            [*marqo_params, *blue_eye_params],
        ),
        "marqo_sfw_blue_eye_suggestive": (
            f"CAST({marqo} AS REAL) < 0.50 AND {blue_eye} = 'suggestive'",
            [*marqo_params, *blue_eye_params],
        ),
        "marqo_sfw_blue_eye_nsfw": (
            f"CAST({marqo} AS REAL) < 0.50 AND {blue_eye} IN ('suggestive', 'explicit')",
            [*marqo_params, *blue_eye_params],
        ),
        "both_marqo_blue_eye_nsfw": (
            f"CAST({marqo} AS REAL) >= 0.50 AND {blue_eye} IN ('suggestive', 'explicit')",
            [*marqo_params, *blue_eye_params],
        ),
        "marqo_only_blue_eye_safe": (
            f"CAST({marqo} AS REAL) >= 0.50 AND {blue_eye} = 'safe'",
            [*marqo_params, *blue_eye_params],
        ),
        "aesthetic_best_sharp": (best, best_params),
        "aesthetic_low_blurry": (low_blurry, low_blurry_params),
        "has_face": (has_face, [source_id]),
        "portrait_best": (f"{has_face} AND {best}", [source_id, *best_params]),
        "portrait_blurry": (
            f"{has_face} AND (CAST({sharpness} AS REAL) < {SHARPNESS_BLURRY} "
            f"OR CAST({blurry} AS INTEGER) = 1)",
            [source_id, *sharpness_params, *blurry_params],
        ),
        "has_ocr_text": (has_ocr, [source_id, source_id]),
        "ocr_with_nsfw": (
            f"{has_ocr} AND CAST({marqo} AS REAL) >= 0.50",
            [source_id, source_id, *marqo_params],
        ),
    }
    try:
        return predicates[cross_filter]
    except KeyError as error:
        raise ValueError("未知的联合分析筛选") from error


def build_multimodel_insights(
    connection: sqlite3.Connection, source_id: int, *, space: str = "all",
) -> dict[str, Any]:
    """Aggregate all dashboard values in one scan over each relevant table."""
    disputed = " OR ".join(
        f"({sql})" for sql in dispute_buckets("nsfw_score", "blue_eye_label", "wd_rating")
    )
    face_table = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'face_detections'"
    ).fetchone()
    faces = (
        "SELECT DISTINCT fd.sha256 FROM face_detections fd JOIN active a ON a.sha256 = fd.sha256 "
        "WHERE fd.source_id = ?" if face_table else "SELECT NULL AS sha256 WHERE ? IS NULL"
    )
    try:
        row = connection.execute(
            f"""
        WITH active AS (
          SELECT sha256,
                 COALESCE(MAX(CASE WHEN classification_status = 'classified'
                                   THEN content_type END), MAX(content_type), 'unknown') AS content_type
          FROM assets a
          WHERE source_id = ? AND state = 'active' AND sha256 IS NOT NULL
            AND {space_filter_sql(space)}
          GROUP BY sha256
        ), ranked_analysis AS (
          SELECT sa.sha256, sa.analysis_kind, sa.rating, sa.result_json,
                 ROW_NUMBER() OVER (
                   PARTITION BY sa.sha256, sa.analysis_kind
                   ORDER BY sa.analyzed_at DESC, sa.id DESC
                 ) AS rank
          FROM specialized_analysis sa
          JOIN active a ON a.sha256 = sa.sha256
          WHERE sa.source_id = ? AND sa.status = 'succeeded'
            AND sa.analysis_kind IN ('nsfw_image_classifier', 'nsfw_secondary_classifier',
                                     'nsfw_blue_eye_classifier', 'vlm_safety_arbiter',
                                     'wd_tagger', 'aesthetic_quality', 'text_safety_ocr')
        ), models AS (
          SELECT sha256,
                 MAX(CASE WHEN analysis_kind = 'nsfw_image_classifier'
                          THEN CAST(json_extract(result_json, '$.nsfwScore') AS REAL) END) AS nsfw_score,
                 MAX(CASE WHEN analysis_kind = 'nsfw_secondary_classifier'
                          THEN json_extract(result_json, '$.label') END) AS freepik_label,
                 MAX(CASE WHEN analysis_kind = 'nsfw_blue_eye_classifier'
                          THEN COALESCE(rating, json_extract(result_json, '$.label')) END) AS blue_eye_label,
                 MAX(CASE WHEN analysis_kind = 'vlm_safety_arbiter' THEN rating END) AS vlm_verdict,
                 MAX(CASE WHEN analysis_kind = 'wd_tagger' THEN rating END) AS wd_rating,
                 MAX(CASE WHEN analysis_kind = 'aesthetic_quality'
                          THEN CAST(json_extract(result_json, '$.aestheticScore') AS REAL) END) AS aesthetic_score,
                 MAX(CASE WHEN analysis_kind = 'aesthetic_quality'
                          THEN CAST(json_extract(result_json, '$.sharpnessScore') AS REAL) END) AS sharpness_score,
                 MAX(CASE WHEN analysis_kind = 'aesthetic_quality'
                          THEN CAST(json_extract(result_json, '$.isBlurry') AS INTEGER) END) AS is_blurry,
                 MAX(CASE WHEN analysis_kind = 'text_safety_ocr'
                          AND (COALESCE(CAST(json_extract(result_json, '$.ocrStats.acceptedRegionCount') AS INTEGER), 0) > 0
                               OR COALESCE(CAST(json_extract(result_json, '$.ocrStats.characterCount') AS INTEGER), 0) > 0)
                          THEN 1 ELSE 0 END) AS has_ocr_stats
          FROM ranked_analysis WHERE rank = 1 GROUP BY sha256
        ), faces AS (
          {faces}
        ), ocr AS (
          SELECT ao.sha256 FROM asset_ocr_text ao JOIN active a ON a.sha256 = ao.sha256
          WHERE ao.source_id = ? AND TRIM(ao.full_text) <> ''
        ), combined AS (
          SELECT a.sha256, a.content_type, m.nsfw_score, m.freepik_label, m.blue_eye_label, m.wd_rating, m.vlm_verdict,
                 m.aesthetic_score, m.sharpness_score, COALESCE(m.is_blurry, 0) AS is_blurry,
                 faces.sha256 IS NOT NULL AS has_face, (ocr.sha256 IS NOT NULL OR COALESCE(m.has_ocr_stats, 0) = 1) AS has_ocr
          FROM active a LEFT JOIN models m ON m.sha256 = a.sha256
          LEFT JOIN faces ON faces.sha256 = a.sha256
          LEFT JOIN ocr ON ocr.sha256 = a.sha256
        )
        SELECT COUNT(*) AS active_total,
          SUM(nsfw_score >= 0.50 AND nsfw_score < 0.75 AND wd_rating = 'general') AS gray_general,
          SUM(nsfw_score >= 0.50 AND nsfw_score < 0.75
              AND wd_rating IN ('sensitive','questionable','explicit')) AS gray_sensitive,
          SUM(nsfw_score >= 0.50 AND nsfw_score < 0.75 AND wd_rating IS NULL) AS gray_no_wd,
          SUM(nsfw_score < 0.50 AND wd_rating IN ('questionable','explicit')) AS sfw_wd_nsfw,
          SUM(nsfw_score >= 0.75) AS high_nsfw,
          SUM(freepik_label IS NOT NULL) AS freepik_covered,
          SUM(nsfw_score < 0.50 AND freepik_label IN ('medium','high')) AS marqo_sfw_freepik_nsfw,
          SUM(nsfw_score >= 0.50 AND freepik_label IN ('medium','high')) AS both_nsfw,
          SUM(nsfw_score >= 0.50 AND freepik_label = 'neutral') AS marqo_only_freepik_neutral,
          SUM(freepik_label = 'low') AS freepik_low,
          SUM(blue_eye_label IS NOT NULL) AS blue_eye_covered,
          SUM(nsfw_score < 0.50 AND blue_eye_label = 'explicit') AS marqo_sfw_blue_eye_explicit,
          SUM(nsfw_score < 0.50 AND blue_eye_label = 'suggestive') AS marqo_sfw_blue_eye_suggestive,
          SUM(nsfw_score < 0.50 AND blue_eye_label IN ('suggestive','explicit')) AS marqo_sfw_blue_eye_nsfw,
          SUM(nsfw_score >= 0.50 AND blue_eye_label IN ('suggestive','explicit')) AS both_marqo_blue_eye_nsfw,
          SUM(nsfw_score >= 0.50 AND blue_eye_label = 'safe') AS marqo_only_blue_eye_safe,
          SUM(vlm_verdict IS NOT NULL) AS vlm_covered,
          SUM(vlm_verdict = 'safe') AS vlm_safe,
          SUM(vlm_verdict = 'suggestive') AS vlm_suggestive,
          SUM(vlm_verdict = 'explicit') AS vlm_explicit,
          SUM({disputed}) AS vlm_disputed,
          SUM(({disputed}) AND vlm_verdict IS NULL) AS vlm_pending,
          SUM(aesthetic_score IS NOT NULL AND sharpness_score IS NOT NULL) AS quality_covered,
          SUM(aesthetic_score >= {AESTHETIC_HIGH} AND sharpness_score >= {SHARPNESS_GOOD}
              AND is_blurry = 0) AS best_sharp,
          SUM(aesthetic_score IS NOT NULL AND sharpness_score IS NOT NULL
              AND NOT (aesthetic_score >= {AESTHETIC_HIGH} AND sharpness_score >= {SHARPNESS_GOOD}
                       AND is_blurry = 0)
              AND NOT (aesthetic_score < {AESTHETIC_LOW} OR sharpness_score < {SHARPNESS_BLURRY}
                       OR is_blurry = 1)) AS quality_normal,
          SUM(aesthetic_score IS NOT NULL AND sharpness_score IS NOT NULL
              AND (aesthetic_score < {AESTHETIC_LOW} OR sharpness_score < {SHARPNESS_BLURRY}
                   OR is_blurry = 1)) AS low_blurry,
          SUM(has_face) AS face_total,
          SUM(has_face AND aesthetic_score >= {AESTHETIC_HIGH}
              AND sharpness_score >= {SHARPNESS_GOOD} AND is_blurry = 0) AS portrait_best,
          SUM(has_face AND (sharpness_score < {SHARPNESS_BLURRY} OR is_blurry = 1)) AS portrait_blurry,
          SUM(has_ocr) AS ocr_total,
          SUM(has_ocr AND content_type = 'screenshot') AS ocr_screenshot,
          SUM(has_ocr AND content_type = 'document') AS ocr_document,
          SUM(has_ocr AND content_type = 'meme') AS ocr_meme,
          SUM(has_ocr AND content_type = 'photo') AS ocr_photo,
          SUM(has_ocr AND content_type NOT IN ('screenshot','document','meme','photo')) AS ocr_other,
          SUM(has_ocr AND nsfw_score >= 0.50) AS ocr_nsfw
        FROM combined
            """,
            (source_id, source_id, source_id, source_id),
        ).fetchone()
    except sqlite3.OperationalError as error:
        if "no such table" not in str(error):
            raise
        # Scanner-owned tables may not exist yet in a brand-new catalog.
        row = {name: 0 for name in (
            "active_total", "gray_general", "gray_sensitive", "gray_no_wd",
            "sfw_wd_nsfw", "high_nsfw", "quality_covered", "best_sharp",
            "freepik_covered", "marqo_sfw_freepik_nsfw", "both_nsfw",
            "marqo_only_freepik_neutral", "freepik_low",
            "blue_eye_covered", "marqo_sfw_blue_eye_explicit",
            "marqo_sfw_blue_eye_suggestive", "marqo_sfw_blue_eye_nsfw",
            "both_marqo_blue_eye_nsfw", "marqo_only_blue_eye_safe",
            "vlm_covered", "vlm_safe", "vlm_suggestive", "vlm_explicit", "vlm_disputed", "vlm_pending",
            "quality_normal", "low_blurry", "face_total", "portrait_best",
            "portrait_blurry", "ocr_total", "ocr_screenshot", "ocr_document",
            "ocr_meme", "ocr_photo", "ocr_other", "ocr_nsfw",
        )}

    def count(name: str) -> int:
        return int(row[name] or 0)

    return {
        "activeAssetCount": count("active_total"),
        "sensitiveAudit": {
            "graySuspectedFalsePositive": count("gray_general"),
            "grayConfirmedSensitive": count("gray_sensitive"),
            "grayNoWd": count("gray_no_wd"),
            "sfwButWdExplicit": count("sfw_wd_nsfw"),
            "highConfidenceNsfw": count("high_nsfw"),
            "grayRange": {"minimum": 0.50, "maximumExclusive": 0.75},
        },
        "secondarySafety": {
            "covered": count("freepik_covered"),
            "marqoSfwFreepikNsfw": count("marqo_sfw_freepik_nsfw"),
            "bothNsfw": count("both_nsfw"),
            "marqoOnlyFreepikNeutral": count("marqo_only_freepik_neutral"),
            "freepikLow": count("freepik_low"),
        },
        "blueEyeSafety": {
            "covered": count("blue_eye_covered"),
            "marqoSfwBlueEyeExplicit": count("marqo_sfw_blue_eye_explicit"),
            "marqoSfwBlueEyeSuggestive": count("marqo_sfw_blue_eye_suggestive"),
            "marqoSfwBlueEyeNsfw": count("marqo_sfw_blue_eye_nsfw"),
            "bothNsfw": count("both_marqo_blue_eye_nsfw"),
            "marqoOnlyBlueEyeSafe": count("marqo_only_blue_eye_safe"),
        },
        "vlmArbiter": {
            "covered": count("vlm_covered"),
            "safe": count("vlm_safe"),
            "suggestive": count("vlm_suggestive"),
            "explicit": count("vlm_explicit"),
            "disputedTotal": count("vlm_disputed"),
            "disputedPending": count("vlm_pending"),
        },
        "quality": {
            "covered": count("quality_covered"),
            "bestSharp": count("best_sharp"),
            "normal": count("quality_normal"),
            "lowOrBlurry": count("low_blurry"),
            "thresholds": {
                "highAestheticMinimum": AESTHETIC_HIGH,
                "lowAestheticBelow": AESTHETIC_LOW,
                "sharpMinimum": SHARPNESS_GOOD,
                "blurryBelow": SHARPNESS_BLURRY,
            },
        },
        "portraits": {
            "withFaces": count("face_total"),
            "best": count("portrait_best"),
            "blurry": count("portrait_blurry"),
        },
        "textImages": {
            "total": count("ocr_total"),
            "byContentType": {
                "screenshot": count("ocr_screenshot"),
                "document": count("ocr_document"),
                "meme": count("ocr_meme"),
                "photo": count("ocr_photo"),
                "other": count("ocr_other"),
            },
            "withSensitiveSignal": count("ocr_nsfw"),
        },
    }
