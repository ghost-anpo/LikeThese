"""Find perceptually close groups, requiring evidence against every member."""
from functools import lru_cache
import sqlite3

import numpy as np

import semantic_index


def text_bigram_jaccard(a: str, b: str) -> float:
    left, right = ("".join(text.lower().split()) for text in (a, b))
    left_bigrams = set(zip(left, left[1:]))
    right_bigrams = set(zip(right, right[1:]))
    union = left_bigrams | right_bigrams
    return len(left_bigrams & right_bigrams) / len(union) if union else float(left == right)


def verified_duplicate_groups(
    hashes: dict[str, int], evidence: dict[str, sqlite3.Row], max_distance: int,
) -> list[list[str]]:
    @lru_cache(maxsize=2048)
    def vector(sha: str) -> list[float]:
        row = evidence[sha]
        try:
            return semantic_index.normalize_vector(
                semantic_index.unpack_vector_f16(row["vector_f16"], row["dim"])
            )
        except ValueError:
            return []

    def verified(left: str, right: str) -> bool:
        if (hashes[left] ^ hashes[right]).bit_count() > max_distance:
            return False
        a, b = evidence[left], evidence[right]
        if all((row[key] or 0) > 0 for row in (a, b) for key in ("width", "height")):
            ratio = (a["width"] * b["height"]) / (b["width"] * a["height"])
            if max(ratio, 1 / ratio) > 1.35:
                return False
        has_ocr = (a["text_len"] or 0) >= 12 and (b["text_len"] or 0) >= 12
        if has_ocr and text_bigram_jaccard(a["full_text"], b["full_text"]) < 0.72:
            return False
        if a["vector_f16"] is not None and b["vector_f16"] is not None:
            text_types = {"document", "screenshot"}
            text_image = any(row[key] in text_types for row in (a, b) for key in ("category", "content_type"))
            threshold = 0.93 if text_image and not has_ocr else 0.80
            x, y = vector(left), vector(right)
            return bool(x) and len(x) == len(y) and sum(u * v for u, v in zip(x, y)) >= threshold
        return True

    # Every valid group must match its first member. Insertion order here is
    # SHA order, preserving the original first-match rule even on ties.
    anchors = np.empty(len(hashes), dtype=np.uint64)
    groups = []
    popcount = getattr(np, "bitwise_count", None)
    for sha in sorted(hashes):
        value = hashes[sha]
        count = len(groups)
        if popcount is None:
            candidates = range(count)
        else:
            distances = popcount(anchors[:count] ^ np.uint64(value))
            candidates = np.flatnonzero(distances <= max_distance)
        for pos in candidates:
            members = groups[pos]
            if all(verified(member, sha) for member in members):
                members.append(sha)
                break
        else:
            anchors[count] = value
            groups.append([sha])
    return sorted(
        (members for members in groups if len(members) > 1),
        key=lambda members: (-len(members), members[0]),
    )
