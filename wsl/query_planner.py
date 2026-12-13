#!/usr/bin/env python3
"""Unified natural-language query parser and Reciprocal Rank Fusion (RRF) engine.

Separates hard structured constraints (year, location, person, source_app) from
soft multi-model relevance signals (CLIPstral, WD Tagger, PP-OCR, memory notes),
and fuses rankings with scale-invariant RRF instead of ad-hoc raw score addition.
"""

from __future__ import annotations

from datetime import datetime
import re
import sqlite3
from typing import Any


_SOURCE_APP_HINTS: dict[str, tuple[str, ...]] = {
    "相机": ("相机拍", "原拍", "手机拍", "相机", "自拍"),
    "截屏": ("截屏", "截图"),
    "微信": ("微信", "wechat"),
    "QQ": ("qq",),
    "X": ("推特", "twitter"),
    "Pixiv": ("pixiv", "p站"),
    "哔哩哔哩": ("b站", "bilibili", "哔哩哔哩"),
}

_WD_BILINGUAL_ALIASES: dict[str, tuple[str, ...]] = {
    "酒": ("alcohol", "bottle", "glass_bottle", "whiskey", "beer", "wine", "cocktail", "sake", "drinking"),
    "白酒": ("alcohol", "bottle", "glass_bottle", "whiskey", "liquor"),
    "啤酒": ("beer", "beer_bottle", "alcohol"),
    "猫": ("cat", "kitten", "animal"),
    "狗": ("dog", "puppy"),
    "花": ("flower", "rose", "cherry_blossoms", "plant"),
    "樱花": ("cherry_blossoms", "sakura"),
    "海": ("ocean", "beach", "water", "sky"),
    "雪": ("snow", "winter"),
    "美食": ("food", "plate", "bowl", "eating", "dish"),
    "拉面": ("ramen", "noodles", "bowl", "food"),
    "咖啡": ("coffee", "cup", "mug", "cafe"),
    "奶茶": ("drink", "cup", "boba", "tea"),
    "蛋糕": ("cake", "dessert", "food"),
    "车": ("car", "motor_vehicle", "ground_vehicle"),
    "手办": ("figurine", "doll", "toy"),
    "漫画": ("comic", "monochrome", "greyscale", "speech_bubble"),
    "自拍": ("selfie", "portrait"),
    "夜景": ("night", "city_lights", "night_sky"),
    "日落": ("sunset", "sky", "dusk"),
    "夕阳": ("sunset", "sky", "dusk"),
}


def query_vocabulary(connection, source_id):
    people = ()
    has_people = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='face_clusters'"
    ).fetchone()
    if has_people:
        people = connection.execute(
            "SELECT id, name FROM face_clusters WHERE source_id = ? ORDER BY length(name) DESC",
            (source_id,),
        ).fetchall()
    loc_rows = connection.execute(
        """
        SELECT DISTINCT val FROM (
            SELECT country_name AS val FROM asset_metadata WHERE source_id = ? AND TRIM(COALESCE(country_name, '')) <> ''
            UNION
            SELECT admin1 AS val FROM asset_metadata WHERE source_id = ? AND TRIM(COALESCE(admin1, '')) <> ''
            UNION
            SELECT city AS val FROM asset_metadata WHERE source_id = ? AND TRIM(COALESCE(city, '')) <> ''
        ) ORDER BY length(val) DESC
        """,
        (source_id, source_id, source_id),
    ).fetchall()
    return people, loc_rows


def parse_natural_query(
    query: str,
    connection: sqlite3.Connection,
    source_id: int,
    *,
    now_year: int | None = None, vocabulary=None,
) -> dict[str, Any]:
    """Extract hard constraints (year, location, person, source_app) + soft text."""
    raw = str(query or "").strip()
    remaining = raw
    year = ""
    location = ""
    person_id = ""
    person_name = ""
    source_app = ""
    cur_year = now_year or datetime.now().year

    # 1. Explicit or relative year
    m_year = re.search(r"(?<![A-Za-z0-9-])(20[0-3]\d)(?:年)?(?![A-Za-z0-9-])", remaining)
    if m_year:
        year = m_year.group(1)
        remaining = remaining[:m_year.start()] + " " + remaining[m_year.end():]
    elif "今年" in remaining:
        year = str(cur_year)
        remaining = remaining.replace("今年", " ")
    elif "去年" in remaining:
        year = str(cur_year - 1)
        remaining = remaining.replace("去年", " ")
    elif "前年" in remaining:
        year = str(cur_year - 2)
        remaining = remaining.replace("前年", " ")

    people, loc_rows = vocabulary if vocabulary is not None else query_vocabulary(connection, source_id)
    for row in people:
        pname = str(row[1] or "").strip()
        if pname and pname in remaining:
            person_id = str(row[0])
            person_name = pname
            remaining = remaining.replace(pname, " ", 1)
            break

    for row in loc_rows:
        loc = str(row[0] or "").strip()
        if len(loc) >= 2 and loc in remaining:
            location = loc
            remaining = remaining.replace(loc, " ", 1)
            break

    # 4. Source app hints
    rem_lower = remaining.lower()
    for app_val, keywords in _SOURCE_APP_HINTS.items():
        matched = False
        for kw in keywords:
            if kw in rem_lower:
                source_app = app_val
                idx = rem_lower.find(kw)
                remaining = remaining[:idx] + " " + remaining[idx + len(kw):]
                rem_lower = remaining.lower()
                matched = True
                break
        if matched:
            break

    # Strip filler Chinese prepositions left behind after constraint extraction
    soft = re.sub(r"[\s，,。\.]+", " ", remaining).strip()
    soft = re.sub(r"^(在|于|拍的|的|和|与|去|到)+\s*", "", soft).strip()
    soft = re.sub(r"\s*(拍的|的照片|的图片|的)$", "", soft).strip()

    return {
        "rawQuery": raw,
        "softQuery": soft,
        "constraints": {
            "year": year,
            "location": location,
            "personId": person_id,
            "personName": person_name,
            "sourceApp": source_app,
        },
    }


def wd_aliases_for_query(soft_query: str) -> list[str]:
    q_lower = soft_query.strip().lower()
    if not q_lower:
        return []
    keywords: set[str] = set()
    if q_lower.isascii() and len(q_lower) >= 2:
        keywords.add(q_lower)
    for key, aliases in _WD_BILINGUAL_ALIASES.items():
        if key == q_lower or (len(key) >= 2 and key in q_lower):
            keywords.update(aliases)
    return list(keywords)[:8]


def reciprocal_rank_fusion(
    ranked_lists: dict[str, list[str]],
    *,
    weights: dict[str, float] | None = None,
    k: int = 60,
    limit: int = 100,
) -> list[tuple[str, float, list[str]]]:
    """Scale-invariant RRF combining heterogeneous model rankings.

    Returns list of (sha256, normalized_score_0_to_1, matched_sources).
    """
    w = weights or {"clipstral": 1.25, "ocr": 0.90, "wd": 0.80, "note": 0.60}
    scores: dict[str, float] = {}
    reasons: dict[str, list[str]] = {}
    max_possible = sum(w.get(src, 1.0) / (k + 1.0) for src, items in ranked_lists.items() if items)
    if max_possible <= 0:
        return []

    for src, shas in ranked_lists.items():
        weight = w.get(src, 1.0)
        seen: set[str] = set()
        rank = 0
        for sha in shas:
            if sha in seen:
                continue
            seen.add(sha)
            rank += 1
            scores[sha] = scores.get(sha, 0.0) + weight / (k + rank)
            reasons.setdefault(sha, []).append(src)

    ordered = sorted(scores.items(), key=lambda pair: -pair[1])[:limit]
    return [
        (sha, round(min(1.0, sc / max_possible), 4), reasons.get(sha, []))
        for sha, sc in ordered
    ]
