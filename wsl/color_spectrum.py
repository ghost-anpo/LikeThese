#!/usr/bin/env python3
"""Build the incremental, CPU-only OKLCH spectrum index."""

from __future__ import annotations

import json
import sqlite3

from PIL import Image, ImageOps

import catalog
import input_provenance


TASK = "color-spectrum"
MIN_CHROMA = 0.035
MIN_WEIGHT = 0.08
SAMPLE_SIDE = 96
SCHEMA = """
CREATE TABLE IF NOT EXISTS asset_color_spectrum (
    source_id INTEGER NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
    sha256 TEXT NOT NULL,
    palette_json TEXT NOT NULL,
    dominant_hue_deg REAL,
    dominant_chroma REAL NOT NULL,
    dominant_lightness REAL NOT NULL,
    dominant_hex TEXT NOT NULL,
    is_achromatic INTEGER NOT NULL CHECK (is_achromatic IN (0, 1)),
    purity_score REAL NOT NULL CHECK (purity_score BETWEEN 0 AND 1),
    sample_width INTEGER NOT NULL,
    sample_height INTEGER NOT NULL,
    PRIMARY KEY (source_id, sha256)
) WITHOUT ROWID
"""
ELIGIBLE_IMAGES = "a.source_id = ? AND a.state = 'active' AND a.media_kind = 'image' AND a.sha256 IS NOT NULL"
def pending(db, source_id, classification="all", source_tier=None, processed_width=None):
    filters = catalog.classification_scope_condition(classification)
    tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    indexed = {}
    if "asset_color_spectrum" in tables:
        if "ai_input_provenance" in tables:
            indexed = dict(db.execute("""
                SELECT s.sha256, p.result_json FROM asset_color_spectrum s
                LEFT JOIN ai_input_provenance p ON p.source_id=s.source_id AND p.sha256=s.sha256
                    AND p.tool_id=?
                WHERE s.source_id=?
            """, (TASK, source_id)).fetchall())
        else:
            indexed = {row[0]: None for row in db.execute(
                "SELECT sha256 FROM asset_color_spectrum WHERE source_id=?", (source_id,),
            )}
    return [sha for (sha,) in db.execute(f"""
        SELECT DISTINCT a.sha256 FROM assets a WHERE {ELIGIBLE_IMAGES} AND ({filters})
        ORDER BY a.sha256
    """, (source_id,)) if sha not in indexed or
        input_provenance.needs_upgrade(indexed[sha], source_tier, processed_width)]


def pending_count(connection: sqlite3.Connection, source_id: int) -> int:
    return len(pending(connection, source_id))


def hue_distance(first: float, second: float) -> float:
    return abs((first - second + 180) % 360 - 180)


def matching_distance(palette_json: str, target: float) -> float:
    return min((
        hue_distance(color["h"], target)
        for color in json.loads(palette_json)[:3]
        if color["c"] >= MIN_CHROMA and color["weight"] >= MIN_WEIGHT
        and 0.16 <= color["l"] <= 0.98
    ), default=361.0)


def _oklch(rgb, np):
    srgb = np.asarray(rgb, dtype=np.float64) / 255
    linear = np.where(srgb <= 0.04045, srgb / 12.92, ((srgb + 0.055) / 1.055) ** 2.4)
    lms = np.cbrt(np.einsum("...i,ji->...j", linear, [
        [0.4122214708, 0.5363325363, 0.0514459929],
        [0.2119034982, 0.6806995451, 0.1073969566],
        [0.0883024619, 0.2817188376, 0.6299787005],
    ]))
    lightness, a, b = np.einsum("...i,ji->...j", lms, [
        [0.2104542553, 0.7936177850, -0.0040720468],
        [1.9779984951, -2.4285922050, 0.4505937099],
        [0.0259040371, 0.7827717662, -0.8086757660],
    ]).T
    return lightness, np.hypot(a, b), np.degrees(np.arctan2(b, a)) % 360


def _hex(rgb) -> str:
    return "#{:02x}{:02x}{:02x}".format(*rgb)


def analyze_image(image: Image.Image) -> dict:
    import numpy as np

    image = ImageOps.exif_transpose(image)
    image.thumbnail((SAMPLE_SIDE, SAMPLE_SIDE), Image.Resampling.LANCZOS, reducing_gap=2)
    if image.mode in {"RGBA", "LA", "PA", "RGBa", "La"} or "transparency" in image.info:
        foreground = image.convert("RGBA")
        image = Image.new("RGB", foreground.size, "white")
        image.paste(foreground, mask=foreground.getchannel("A"))
    else:
        image = image.convert("RGB")

    rgb = np.asarray(image).reshape(-1, 3)
    lightness, chroma, hue = _oklch(rgb, np)
    quantized = image.quantize(colors=5)
    swatches = np.asarray(quantized.getpalette(), dtype=np.uint8).reshape(-1, 3)
    ranked = sorted(quantized.getcolors(), key=lambda entry: (-entry[0], entry[1]))
    palette = []
    for count, index in ranked:
        l, c, h = (float(value[0]) for value in _oklch(swatches[index:index + 1], np))
        palette.append(dict(hex=_hex(swatches[index]), l=round(l, 5), c=round(c, 5),
                            h=round(h, 3) % 360 if c >= MIN_CHROMA else 0.0,
                            weight=round(count / len(rgb), 6)))

    colorful = (chroma >= MIN_CHROMA) & (lightness >= 0.16) & (lightness <= 0.98)
    coverage = float(colorful.mean())
    dominant = palette[0]
    is_achromatic = coverage < 0.08
    dominant_hue = None
    purity = 0.0
    if not is_achromatic:
        hues = hue[colorful]
        # A 50° sliding circular window finds the largest coherent tonal cluster.
        bins = np.bincount((hues // 5).astype(int), minlength=72)
        window = np.convolve(np.r_[bins[-5:], bins, bins[:4]], np.ones(10), mode="valid")
        center = int(window.argmax()) * 5
        cluster = np.abs((hues - center + 180) % 360 - 180) <= 25
        directions = np.exp(1j * np.deg2rad(hues))
        dominant_hue = round(float(np.degrees(np.angle(directions[cluster].mean())) % 360), 3) % 360
        dominant_l = float(lightness[colorful][cluster].mean())
        dominant_c = float(chroma[colorful][cluster].mean())
        representative = np.rint(rgb[colorful][cluster].mean(axis=0)).astype(int)
        dominant = dict(l=dominant_l, c=dominant_c, hex=_hex(representative))
        coherence = abs(directions.mean())
        effective_chroma = min(1.0, float(chroma[colorful].mean()) / 0.09)
        purity = 0.97 * coverage ** 0.85 * float(cluster.mean()) ** 0.55
        purity *= (0.30 + 0.70 * coherence) * (0.64 + 0.36 * effective_chroma)
    return {
        "palette_json": json.dumps(palette, separators=(",", ":")),
        "dominant_hue_deg": dominant_hue,
        "dominant_chroma": round(dominant["c"], 5),
        "dominant_lightness": round(dominant["l"], 5),
        "dominant_hex": dominant["hex"],
        "is_achromatic": int(is_achromatic),
        "purity_score": round(purity, 5),
        "sample_width": image.width,
        "sample_height": image.height,
    }


def save(db, source_id, sha, result):
    db.execute("""
        INSERT OR REPLACE INTO asset_color_spectrum (
            source_id, sha256, palette_json, dominant_hue_deg, dominant_chroma, dominant_lightness,
            dominant_hex, is_achromatic, purity_score, sample_width, sample_height
        ) VALUES (
            :source_id, :sha256, :palette_json, :dominant_hue_deg, :dominant_chroma, :dominant_lightness,
            :dominant_hex, :is_achromatic, :purity_score, :sample_width, :sample_height
        )
    """, dict(result, source_id=source_id, sha256=sha))


def detail(db, source_id, sha):
    provenance = input_provenance.get_provenance(db, source_id, sha, TASK)
    return {"input_provenance": provenance} if provenance else None


def tool_spec(spec):
    from ai_tool_runner import dependencies

    return spec(
        id=TASK, group="添加照片与搜索", label="准备按颜色找图",
        note="在 CPU 上分析主色和主题纯度，支持断点续跑。",
        default_classification="all", allow_full=True, module="color_spectrum",
        analyze=analyze_image, setup=lambda db: db.execute(SCHEMA), save=save,
        pending=pending, preflight=lambda: dependencies("PIL", "numpy"), detail=detail,
        max_side=SAMPLE_SIDE,
    )


def index_colors(database, source_identity, source_root, preview_root, limit=0, workers=4, **options):
    from ai_tool_registry import TOOLS
    from ai_tool_runner import run_tool

    return run_tool(TOOLS[TASK], database, source_identity, source_root, preview_root,
                    limit, workers, **options)


def main():
    from ai_tool_runner import main as run_cli

    return run_cli(TASK)


if __name__ == "__main__":
    raise SystemExit(main())
