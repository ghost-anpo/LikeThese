#!/usr/bin/env python3
"""Versioned sensitivity fusion across general, visual and text evidence.

Photos trust the visual NSFW classifiers (Marqo first, NudeNet second).
Screenshots are treated as a separate domain, because their sensitive content
is often textual or embedded and the visual models routinely disagree with the
general model. Fusion only raises the projected sensitivity and marks
conflicts; it never hides any model's original evidence.
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:
    import catalog
except ImportError:  # pragma: no cover
    from . import catalog


cover_risk_sql = catalog.cover_risk_sql


POLICY_VERSION = "2026-12-08.1"
SENSITIVITY_RANK = {
    "normal": 0, "unknown": 0, "conversation": 1, "personal_private": 2,
    "adult": 3, "financial": 4, "identity_document": 5,
}
OCR_STRONG_PRIVACY = {
    "identity_number": "identity_document",
    "bank_card": "financial",
    "credential_value": "personal_private",
    "password": "personal_private",
}
OCR_WEAK_PRIVACY = {"address", "phone_number_candidate", "email_address", "account_identifier", "credential"}
EMPTY_TAGS = {"", "none", "None", None}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def compact_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def detect_domain(record: dict[str, Any]) -> str:
    content_type = str(record.get("contentType") or "unknown")
    if content_type == "screenshot":
        return "screenshot"
    if content_type == "artwork" or str(record.get("artworkPresence") or "") == "dominant":
        return "artwork"
    if content_type == "photo":
        return "photo"
    if content_type in {"document", "unknown", "mixed"}:
        return content_type
    return "other"


def project(record: dict[str, Any]) -> dict[str, Any]:
    domain = detect_domain(record)
    general = str(record.get("sensitivity") or "unknown")
    marqo = record.get("marqo") or {}
    nudenet = record.get("nudenet") or {}
    ocr = record.get("ocr") or {}
    wd_rating = str(record.get("wdRating") or "").lower()

    marqo_nsfw = str(marqo.get("label") or "").upper() == "NSFW"
    nudenet_explicit = bool(nudenet.get("explicitCandidate"))
    adult_visual = marqo_nsfw or nudenet_explicit
    ocr_tags = set(ocr.get("privacyTags") or [])
    strong_privacy = ocr_tags.intersection(OCR_STRONG_PRIVACY)
    weak_privacy = ocr_tags.intersection(OCR_WEAK_PRIVACY)
    # A validated number or credential can also match the broad format rules.
    ocr_privacy = strong_privacy or (weak_privacy if len(weak_privacy) >= 2 else set())
    privacy_clues = weak_privacy - ocr_privacy
    ocr_adult = [tag for tag in (ocr.get("adultTags") or []) if tag not in EMPTY_TAGS]
    wd_strong = wd_rating in {"explicit", "questionable"}
    manual_privacy = record.get("manualPrivacy")
    manual_sensitivity = {"private_self": "personal_private", "nsfw": "adult", "normal": "normal"}.get(
        manual_privacy
    )

    candidates = [general]
    candidates.extend(OCR_STRONG_PRIVACY[tag] for tag in strong_privacy)
    if len(weak_privacy) >= 2:
        candidates.append("personal_private")
    if "conversation" in ocr_tags:
        candidates.append("conversation")
    if ocr_adult:
        candidates.append("adult")
    if adult_visual:
        candidates.append("adult")
    if wd_strong:
        candidates.append("adult")
    if manual_sensitivity:
        candidates.append(manual_sensitivity)
    projected = "normal" if manual_privacy == "normal" else max(
        candidates, key=lambda value: SENSITIVITY_RANK.get(value, 0)
    )

    conflicts: list[str] = []
    if adult_visual and general != "adult":
        conflicts.append(
            "screenshot_visual_adult" if domain == "screenshot" else "visual_adult_not_general"
        )
    if general == "adult" and not adult_visual and not ocr_adult:
        conflicts.append(
            "screenshot_context_adult" if domain == "screenshot" else "general_adult_without_visual"
        )
    if ocr_privacy and general in {"normal", "unknown"}:
        conflicts.append("ocr_privacy_not_general")
    if wd_strong and general != "adult":
        conflicts.append("wd_adult_not_general")

    sources: dict[str, Any] = {"general": general}
    if marqo:
        sources["marqo"] = f"{marqo.get('label', '')}:{float(marqo.get('nsfwScore') or 0):.3f}"
    if nudenet:
        sources["nudenet"] = (
            f"explicit:{float(nudenet.get('maxExplicitScore') or 0):.3f}"
            if nudenet_explicit else "clean"
        )
    if wd_rating:
        sources["wd"] = wd_rating
    if ocr_privacy:
        sources["ocrPrivacy"] = sorted(str(tag) for tag in ocr_privacy)
    if privacy_clues:
        sources["ocrPrivacyClues"] = sorted(privacy_clues)
    if ocr_adult:
        sources["ocrAdult"] = sorted(str(tag) for tag in ocr_adult)
    if manual_sensitivity:
        sources["manualPrivacy"] = manual_privacy
    return {
        "policyVersion": POLICY_VERSION,
        "domain": domain,
        "projectedSensitivity": projected,
        "adultVisual": adult_visual,
        "privacyCandidate": bool(ocr_privacy),
        "conflicts": sorted(set(conflicts)),
        "reviewRequired": bool(conflicts),
        "sources": sources,
    }


def conflict_sql(alias: str = "a") -> str:
    """SQL mirror of the conflict rules for the gallery filter."""
    def exists(kind: str, extra: str) -> str:
        return (
            "EXISTS (SELECT 1 FROM specialized_analysis sa WHERE "
            f"sa.source_id = {alias}.source_id AND sa.sha256 = {alias}.sha256 "
            f"AND sa.analysis_kind = '{kind}' AND sa.status = 'succeeded' AND ({extra}))"
        )

    marqo_nsfw = exists("nsfw_image_classifier", "lower(COALESCE(json_extract(sa.result_json, '$.label'), '')) = 'nsfw'")
    nudenet_explicit = exists("explicit_region_detector", "COALESCE(json_extract(sa.result_json, '$.explicitCandidate'), 0) = 1")
    strong_tags = ", ".join(f"'{tag}'" for tag in sorted(OCR_STRONG_PRIVACY))
    weak_tags = ", ".join(f"'{tag}'" for tag in sorted(OCR_WEAK_PRIVACY))
    ocr_privacy = exists("text_safety_ocr", (
        "(SELECT COUNT(DISTINCT value) FROM json_each(sa.result_json, '$.privacyTags') "
        f"WHERE value IN ({strong_tags})) > 0 OR "
        "(SELECT COUNT(DISTINCT value) FROM json_each(sa.result_json, '$.privacyTags') "
        f"WHERE value IN ({weak_tags})) >= 2"
    ))
    ocr_adult = exists("text_safety_ocr", "COALESCE(json_array_length(json_extract(sa.result_json, '$.adultTags')), 0) > 0")
    wd_strong = exists("wd_tagger", "lower(COALESCE(sa.rating, '')) IN ('explicit', 'questionable')")
    general = f"COALESCE({alias}.sensitivity, 'unknown')"
    return (
        f"((({marqo_nsfw} OR {nudenet_explicit}) AND {general} <> 'adult') "
        f"OR ({general} = 'adult' AND NOT {marqo_nsfw} AND NOT {nudenet_explicit} AND NOT {ocr_adult}) "
        f"OR ({ocr_privacy} AND {general} IN ('normal', 'unknown')) "
        f"OR ({wd_strong} AND {general} <> 'adult'))"
    )


def source_record(connection: sqlite3.Connection, identity: str) -> sqlite3.Row:
    row = connection.execute(
        "SELECT id, linux_root FROM sources WHERE identity = ?", (identity,)
    ).fetchone()
    if row is None:
        raise ValueError("catalog source does not exist; run catalog-scan first")
    return row


def load_records(connection: sqlite3.Connection, source_id: int) -> list[dict[str, Any]]:
    records: dict[str, dict[str, Any]] = {}
    for row in connection.execute(
        """SELECT sha256, relative_path, content_type, sensitivity, artwork_presence
           FROM assets WHERE source_id = ? AND state = 'active'
             AND classification_status = 'classified'
           GROUP BY sha256""",
        (source_id,),
    ):
        records[str(row["sha256"])] = {
            "sha256": str(row["sha256"]),
            "paths": [str(row["relative_path"])],
            "contentType": row["content_type"],
            "sensitivity": row["sensitivity"],
            "artworkPresence": row["artwork_presence"],
        }
    for row in connection.execute(
        """SELECT sha256, analysis_kind, result_json, rating
           FROM specialized_analysis WHERE source_id = ? AND status = 'succeeded'
           ORDER BY id""",
        (source_id,),
    ):
        record = records.get(str(row["sha256"]))
        if record is None:
            continue
        kind = str(row["analysis_kind"])
        result = json.loads(row["result_json"] or "{}")
        if kind == "nsfw_image_classifier":
            record["marqo"] = result
        elif kind == "explicit_region_detector":
            record["nudenet"] = result
        elif kind == "wd_tagger":
            record["wdRating"] = str(row["rating"] or result.get("rating") or "")
        elif kind == "text_safety_ocr":
            record["ocr"] = result
    return list(records.values())


def command_report(arguments: argparse.Namespace) -> int:
    connection, _ = catalog.connect_database(arguments.database)
    try:
        source = source_record(connection, arguments.source_identity)
        records = load_records(connection, int(source["id"]))
        projections = []
        for record in records:
            projection = project(record)
            projections.append({**record, "projection": projection})
        conflict_items = [item for item in projections if item["projection"]["reviewRequired"]]
        domains: dict[str, int] = {}
        kinds: dict[str, int] = {}
        projected: dict[str, int] = {}
        for item in projections:
            projection = item["projection"]
            domains[projection["domain"]] = domains.get(projection["domain"], 0) + 1
            projected[projection["projectedSensitivity"]] = projected.get(projection["projectedSensitivity"], 0) + 1
            for kind in projection["conflicts"]:
                kinds[kind] = kinds.get(kind, 0) + 1
        report = {
            "schemaVersion": 1,
            "policyVersion": POLICY_VERSION,
            "generatedAtUtc": utc_now(),
            "contentCount": len(projections),
            "conflictCount": len(conflict_items),
            "domains": domains,
            "projectedSensitivity": projected,
            "conflictKinds": kinds,
            "items": [
                {
                    "sha256": item["sha256"],
                    "paths": item["paths"],
                    "domain": item["projection"]["domain"],
                    "generalSensitivity": item["sensitivity"],
                    "projectedSensitivity": item["projection"]["projectedSensitivity"],
                    "conflicts": item["projection"]["conflicts"],
                    "sources": item["projection"]["sources"],
                }
                for item in conflict_items[:500]
            ],
        }
        if arguments.output:
            output = Path(arguments.output).expanduser()
            output.parent.mkdir(parents=True, exist_ok=True)
            temporary = output.with_suffix(output.suffix + ".tmp")
            temporary.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(temporary, output)
        print(compact_json({
            "policyVersion": POLICY_VERSION,
            "contentCount": report["contentCount"],
            "conflictCount": report["conflictCount"],
            "domains": domains,
            "projectedSensitivity": projected,
            "conflictKinds": kinds,
            "output": str(Path(arguments.output).expanduser()) if arguments.output else "",
        }))
        return 0
    finally:
        connection.close()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Versioned sensitivity fusion report")
    parser.add_argument("--database", default="~/.local/share/image-library/catalog.sqlite3")
    subparsers = parser.add_subparsers(dest="command", required=True)
    report = subparsers.add_parser("report")
    report.add_argument("--source-identity", required=True)
    report.add_argument("--output", default="")
    report.set_defaults(handler=command_report)
    return parser


def main() -> int:
    catalog.enable_line_buffered_stdio()
    parser = build_parser()
    arguments = parser.parse_args()
    try:
        return int(arguments.handler(arguments))
    except Exception as error:
        print(f"Sensitivity fusion error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
