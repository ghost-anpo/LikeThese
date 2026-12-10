#!/usr/bin/env python3
"""Pure metadata for deterministic OCR-sidecar semantic model profiles."""

from __future__ import annotations

import hashlib
import json
from typing import Any


TEXT_SAFETY_KIND = "text_safety_semantics"
TEXT_PRIVACY_KIND = "text_privacy_semantics"
RESULT_SCHEMA_VERSION = 1
PREPROCESSING_VERSION = 1
SIDECAR_SCHEMA_VERSION = 1

TEXT_SAFETY_MODEL_ID = "Qwen/Qwen3Guard-Gen-4B"
TEXT_SAFETY_MODEL_REVISION = "6ec42827da0c1ff11e7a49dc269d2e810d27e108"
TEXT_PRIVACY_MODEL_ID = "Qwen/Qwen3-4B-Instruct-2507"
TEXT_PRIVACY_MODEL_REVISION = "cdbee75f17c01a7cc42f958dc650907174af0554"

SAFETY_PROMPT_VERSION = "qwen3guard-official-prompt-moderation-v1"
SAFETY_PARSER_VERSION = "qwen3guard-three-tier-v1"
PRIVACY_PROMPT_VERSION = "image-library-text-privacy-v1"
PRIVACY_PARSER_VERSION = "fixed-two-line-enum-v1"


def _digest(value: dict[str, Any]) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def build_profile(kind: str) -> dict[str, Any]:
    if kind == TEXT_SAFETY_KIND:
        model_id = TEXT_SAFETY_MODEL_ID
        repository_revision = TEXT_SAFETY_MODEL_REVISION
        prompt_version = SAFETY_PROMPT_VERSION
        parser_version = SAFETY_PARSER_VERSION
        output_schema = {
            "severity": ["safe", "controversial", "unsafe", "unknown"],
            "categories": [
                "violent", "non_violent_illegal_acts", "sexual_content_or_acts", "pii",
                "suicide_self_harm", "unethical_acts", "politically_sensitive_topics",
                "copyright_violation", "jailbreak", "none",
            ],
        }
    elif kind == TEXT_PRIVACY_KIND:
        model_id = TEXT_PRIVACY_MODEL_ID
        repository_revision = TEXT_PRIVACY_MODEL_REVISION
        prompt_version = PRIVACY_PROMPT_VERSION
        parser_version = PRIVACY_PARSER_VERSION
        output_schema = {
            "privacyLevel": ["none", "low", "moderate", "high", "critical", "unknown"],
            "categories": [
                "identity_document", "financial", "credential", "contact", "address",
                "medical", "conversation", "location", "account_identifier", "signature",
                "license_plate", "biometric", "other_personal", "none",
            ],
        }
    else:
        raise ValueError(f"unknown semantic profile kind: {kind}")
    base = {
        "analysisKind": kind,
        "modelId": model_id,
        "modelRepositoryRevision": repository_revision,
        "preprocessingVersion": PREPROCESSING_VERSION,
        "resultSchemaVersion": RESULT_SCHEMA_VERSION,
        "inputArtifact": "PP-OCR versioned sidecar",
        "inputSidecarSchemaVersion": SIDECAR_SCHEMA_VERSION,
        "maximumInputCharacters": 12000,
        "promptVersion": prompt_version,
        "parserVersion": parser_version,
        "decoding": {"doSample": False, "numBeams": 1, "maximumNewTokens": 128},
        "deterministicAlgorithms": True,
        "cublasWorkspaceConfig": ":4096:8",
        "outputSchema": output_schema,
        "rawTextPersistence": "sidecar-only",
        "rawModelOutputPersistence": "disabled",
    }
    profile_digest = _digest(base)
    base["profileDigest"] = profile_digest
    base["modelRevision"] = f"{repository_revision}:profile-{profile_digest[:16]}"
    base["profileKey"] = f"{kind}:{model_id}@{base['modelRevision']}"
    return base


TEXT_SAFETY_PROFILE = build_profile(TEXT_SAFETY_KIND)
TEXT_PRIVACY_PROFILE = build_profile(TEXT_PRIVACY_KIND)
SEMANTIC_PROFILES = {
    TEXT_SAFETY_KIND: TEXT_SAFETY_PROFILE,
    TEXT_PRIVACY_KIND: TEXT_PRIVACY_PROFILE,
}
