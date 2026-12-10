#!/usr/bin/env python3
"""Deterministic reduction of dense image tags into a compact summary."""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Iterable


POLICY_VERSION = "2026-08-07.2"
MAX_SUMMARY_TAGS = 16

_PLACEHOLDERS = {
    "none", "other", "unknown", "ordinary", "image", "photo", "photograph",
    "picture", "object", "thing", "stuff", "view", "scene",
}
_SENSITIVE = {
    "adult", "explicit", "nudity", "nude", "pornography", "sex", "weapon",
    "blood", "gore", "identity card", "passport", "credit card", "bank card",
}
_SUBJECT = {
    "person", "people", "man", "woman", "boy", "girl", "child", "baby",
    "cat", "dog", "bird", "animal", "food", "car", "vehicle", "building",
    "document", "screen", "phone", "computer",
}
_ACTION_WORDS = {
    "sit", "stand", "walk", "run", "ride", "eat", "drink", "sleep", "lay",
    "hold", "play", "read", "write", "cook", "drive", "swim", "talk",
}
_SCENE_WORDS = {
    "indoor", "outdoor", "home", "room", "bedroom", "kitchen", "office",
    "street", "city", "park", "beach", "forest", "mountain", "sky", "night",
    "day", "restaurant", "school", "store", "garden",
}


def policy_fingerprint() -> str:
    payload = json.dumps({
        "version": POLICY_VERSION,
        "maximum": MAX_SUMMARY_TAGS,
        "placeholders": sorted(_PLACEHOLDERS),
        "sensitive": sorted(_SENSITIVE),
        "subject": sorted(_SUBJECT),
        "actions": sorted(_ACTION_WORDS),
        "scenes": sorted(_SCENE_WORDS),
    }, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def normalize_tag(value: str) -> str:
    normalized = re.sub(r"[_\s]+", " ", str(value or "").strip().lower())
    return re.sub(r"\s+", " ", normalized)


def tag_facet(value: str) -> str:
    words = set(normalize_tag(value).split())
    normalized = normalize_tag(value)
    if normalized in _SENSITIVE or words.intersection(_SENSITIVE):
        return "safety"
    if normalized in _SUBJECT or words.intersection(_SUBJECT):
        return "subject"
    if words.intersection(_ACTION_WORDS):
        return "action"
    if words.intersection(_SCENE_WORDS):
        return "scene"
    return "attribute"


def summarize_tag_scores(
    tags: Iterable[dict[str, Any]], maximum: int = MAX_SUMMARY_TAGS,
) -> list[dict[str, Any]]:
    """Select stable, readable tags while preserving several semantic facets."""
    maximum = max(1, min(int(maximum), MAX_SUMMARY_TAGS))
    best_by_name: dict[str, dict[str, Any]] = {}
    for raw in tags:
        name = str(raw.get("name", "")).strip()
        normalized = normalize_tag(name)
        if not normalized or normalized in _PLACEHOLDERS:
            continue
        candidate = {
            "name": name,
            "nameZh": str(raw.get("nameZh", "")).strip(),
            "score": round(float(raw.get("score", 0.0)), 7),
            "facet": tag_facet(name),
        }
        previous = best_by_name.get(normalized)
        if previous is None or (
            candidate["score"], candidate["name"].casefold(), candidate["name"]
        ) > (
            previous["score"], previous["name"].casefold(), previous["name"]
        ):
            best_by_name[normalized] = candidate
    candidates = list(best_by_name.values())
    candidates.sort(key=lambda item: (-item["score"], normalize_tag(item["name"])))

    selected: list[dict[str, Any]] = []
    selected_names: set[str] = set()
    facet_limits = {"safety": 4, "subject": 4, "action": 3, "scene": 3, "attribute": 8}
    for facet in ("safety", "subject", "action", "scene", "attribute"):
        for item in (candidate for candidate in candidates if candidate["facet"] == facet):
            if sum(value["facet"] == facet for value in selected) >= facet_limits[facet]:
                break
            normalized = normalize_tag(item["name"])
            if normalized not in selected_names:
                selected.append(item)
                selected_names.add(normalized)
            if len(selected) >= maximum:
                return selected
    for item in candidates:
        normalized = normalize_tag(item["name"])
        if normalized not in selected_names:
            selected.append(item)
            selected_names.add(normalized)
        if len(selected) >= maximum:
            break
    return selected
