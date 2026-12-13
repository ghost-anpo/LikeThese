#!/usr/bin/env python3
"""Zero-model spatio-temporal Trip/Event clustering & Personal Value modeling.

Runs purely on SQLite metadata (taken_at, GPS, source_app, face_detections,
aesthetic_quality, memory_notes).
"""

from __future__ import annotations

from datetime import datetime, timezone
import math
import sqlite3
from typing import Any

import catalog
from multimodel_insights import space_filter_sql


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2.0 * r * math.asin(min(1.0, math.sqrt(a)))


def _parse_iso(ts: str) -> datetime | None:
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        try:
            return datetime.strptime(ts[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
        except ValueError:
            return None


def detect_trips_and_events(
    connection: sqlite3.Connection,
    source_id: int,
    *,
    max_gap_days: float = 3.5,
    max_jump_km: float = 180.0,
    min_photos: int = 8,
    limit: int = 24,
    space: str = "all",
    include_members: bool = False,
    visual_rating: bool = False,
) -> list[dict[str, Any]]:
    """Cluster GPS-tagged photos into chronological trips / life events."""
    rows = connection.execute(
        f"""
        SELECT DISTINCT m.sha256, m.taken_at, m.gps_lat, m.gps_lon,
               COALESCE(m.country_name, '') AS country_name,
               COALESCE(m.admin1, '') AS admin1,
               COALESCE(m.city, '') AS city,
               COALESCE(m.location_label, '') AS location_label
        FROM asset_metadata m
        JOIN assets a ON a.source_id = m.source_id AND a.sha256 = m.sha256 AND a.state = 'active'
        WHERE m.source_id = ? AND {space_filter_sql(space, "m")}
          AND m.gps_lat IS NOT NULL AND m.gps_lon IS NOT NULL
          AND TRIM(COALESCE(m.taken_at, '')) <> ''
          AND NOT EXISTS (
              SELECT 1 FROM live_photo_pairs lp
              WHERE lp.source_id = m.source_id AND lp.video_sha256 = m.sha256
          )
        ORDER BY m.taken_at ASC, m.sha256 ASC
        """,
        (source_id,),
    ).fetchall()

    clusters: list[list[dict[str, Any]]] = []
    current: list[dict[str, Any]] = []
    prev_dt: datetime | None = None
    prev_lat = 0.0
    prev_lon = 0.0
    prev_country = ""

    for r in rows:
        dt = _parse_iso(str(r["taken_at"]))
        if dt is None:
            continue
        lat, lon = float(r["gps_lat"]), float(r["gps_lon"])
        country = str(r["country_name"])
        item = {
            "sha256": str(r["sha256"]),
            "takenAt": str(r["taken_at"]),
            "dt": dt,
            "lat": lat,
            "lon": lon,
            "country": country,
            "admin1": str(r["admin1"]),
            "city": str(r["city"]),
            "label": str(r["location_label"]),
        }
        if not current:
            current = [item]
        else:
            gap_days = abs((dt - prev_dt).total_seconds()) / 86400.0 if prev_dt else 0.0
            dist_km = _haversine_km(prev_lat, prev_lon, lat, lon)
            same_country = bool(country and country == prev_country)
            if gap_days <= max_gap_days and (dist_km <= max_jump_km or (same_country and gap_days <= 1.5)):
                current.append(item)
            else:
                clusters.append(current)
                current = [item]
        prev_dt, prev_lat, prev_lon, prev_country = dt, lat, lon, country

    if current:
        clusters.append(current)

    clusters = [cluster for cluster in clusters if len(cluster) >= min_photos]
    clusters.sort(key=lambda cluster: cluster[0]["takenAt"][:10], reverse=True)
    clusters = clusters[:limit]
    ranks = catalog.best_cover_ranks(
        connection, source_id, {
            cluster[0]["sha256"]: [item["sha256"] for item in cluster] for cluster in clusters
        }, visual_rating=visual_rating,
    )
    events: list[dict[str, Any]] = []
    for cl in clusters:
        start_d = cl[0]["takenAt"][:10]
        end_d = cl[-1]["takenAt"][:10]
        # Dominant location
        place_counts: dict[str, int] = {}
        country_counts: dict[str, int] = {}
        for it in cl:
            c = it["country"] or "未知"
            country_counts[c] = country_counts.get(c, 0) + 1
            p = it["admin1"] or it["city"] or it["country"] or it["label"]
            if p:
                place_counts[p] = place_counts.get(p, 0) + 1
        top_country = max(country_counts.items(), key=lambda kv: kv[1])[0]
        top_place = max(place_counts.items(), key=lambda kv: kv[1])[0] if place_counts else top_country
        title_place = top_place if top_place == top_country else f"{top_country} · {top_place}"
        month_tag = start_d[:7].replace("-", ".")
        days = max(1, (cl[-1]["dt"].date() - cl[0]["dt"].date()).days + 1)
        events.append({
            "id": f"{start_d}_{top_place}",
            **({"sha256s": [item["sha256"] for item in cl]} if include_members else {}),
            "title": f"{month_tag} {title_place}",
            "country": top_country,
            "place": top_place,
            "startDate": start_d,
            "endDate": end_d,
            "days": days,
            "count": len(cl),
            **catalog.cover_fields(ranks.get(cl[0]["sha256"])),
            "year": start_d[:4],
            "month": start_d[5:7],
        })

    return events


def personal_value_summary(
    connection: sqlite3.Connection, source_id: int, *, space: str = "all",
) -> dict[str, Any]:
    """Compute personal value / irreplaceability tiers using existing signals."""
    has_faces = bool(connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='face_detections'"
    ).fetchone())
    face_exists = (
        "EXISTS (SELECT 1 FROM face_detections fd WHERE fd.source_id = q.source_id AND fd.sha256 = q.sha256)"
        if has_faces else "0"
    )
    row = connection.execute(
        f"""
        WITH unique_assets AS (
            SELECT DISTINCT source_id, sha256 FROM assets a
            WHERE source_id = ? AND state = 'active' AND {space_filter_sql(space)}
              AND NOT EXISTS (
                  SELECT 1 FROM live_photo_pairs lp
                  WHERE lp.source_id = a.source_id AND lp.video_sha256 = a.sha256
              )
        )
        SELECT
            COUNT(*) AS total,
            SUM(CASE WHEN COALESCE(m.source_app, '') = '相机'
                      OR (m.gps_lat IS NOT NULL AND m.gps_lon IS NOT NULL)
                      OR TRIM(COALESCE(n.note, '')) <> ''
                THEN 1 ELSE 0 END) AS irreplaceable,
            SUM(CASE WHEN COALESCE(m.source_app, '') = '相机' AND {face_exists}
                THEN 1 ELSE 0 END) AS personal_portraits,
            SUM(CASE WHEN CAST(json_extract(sa_a.result_json, '$.aestheticScore') AS REAL) >= 6.0
                THEN 1 ELSE 0 END) AS aesthetic_highlights,
            SUM(CASE WHEN json_extract(sa_a.result_json, '$.isBlurry') = 1
                THEN 1 ELSE 0 END) AS blurry_candidates,
            SUM(CASE WHEN COALESCE(m.source_app, '') IN ('X', 'QQ', '微信', 'Pixiv', '哔哩哔哩', '百度贴吧', '截屏')
                THEN 1 ELSE 0 END) AS web_and_screenshots
        FROM unique_assets q
        LEFT JOIN asset_metadata m ON m.source_id = q.source_id AND m.sha256 = q.sha256
        LEFT JOIN memory_notes n ON n.source_id = q.source_id AND n.sha256 = q.sha256
        LEFT JOIN specialized_analysis sa_a
          ON sa_a.source_id = q.source_id AND sa_a.sha256 = q.sha256
         AND sa_a.analysis_kind = 'aesthetic_quality' AND sa_a.status = 'succeeded'
        """,
        (source_id,),
    ).fetchone()
    if row is None:
        return {}
    total = int(row["total"] or 0)
    return {
        "total": total,
        "irreplaceableCount": int(row["irreplaceable"] or 0),
        "personalPortraitsCount": int(row["personal_portraits"] or 0),
        "aestheticHighlightsCount": int(row["aesthetic_highlights"] or 0),
        "blurryCandidatesCount": int(row["blurry_candidates"] or 0),
        "webAndScreenshotsCount": int(row["web_and_screenshots"] or 0),
    }
