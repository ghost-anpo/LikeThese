#!/usr/bin/env python3
"""100% offline EXIF GPS parsing and reverse geocoding.

Never makes any network request. Uses the local `reverse_geocode` GeoNames
database when available, and falls back cleanly if the optional package is absent.
"""

from __future__ import annotations

import math
from typing import Any, Mapping


COUNTRY_ZH: dict[str, str] = {
    "CN": "中国", "JP": "日本", "US": "美国", "KR": "韩国",
    "HK": "中国香港", "TW": "中国台湾", "MO": "中国澳门",
    "SG": "新加坡", "GB": "英国", "FR": "法国", "DE": "德国",
    "IT": "意大利", "ES": "西班牙", "CH": "瑞士", "NL": "荷兰",
    "AU": "澳大利亚", "NZ": "新西兰", "CA": "加拿大", "TH": "泰国",
    "MY": "马来西亚", "VN": "越南", "ID": "印度尼西亚", "PH": "菲律宾",
    "RU": "俄罗斯", "IN": "印度", "AE": "阿联酋", "TR": "土耳其",
}

REGION_ZH: dict[str, str] = {
    "Tokyo": "东京", "Osaka": "大阪", "Kyoto": "京都", "Kanagawa": "神奈川",
    "Chiba": "千叶", "Saitama": "埼玉", "Hokkaido": "北海道", "Aichi": "爱知",
    "Fukuoka": "福冈", "Hyogo": "兵库", "Okinawa": "冲绳", "Nara": "奈良",
    "Shizuoka": "静冈", "Nagano": "长野", "Hiroshima": "广岛", "Miyagi": "宫城",
    "Shiga": "滋贺", "Yokohama": "横滨", "Nagoya": "名古屋", "Sapporo": "札幌", "Kobe": "神户",
    "Hakodate": "函馆", "Naha": "那霸", "Ōtsu": "大津", "Otsu": "大津",
    "Akihabara": "秋叶原", "Ikebukuro": "池袋", "Kabukicho": "歌舞伎町", "Nakano": "中野",
    "Kagurazaka": "神乐坂", "Sugamo": "巢鸭", "Iidabashi": "饭田桥", "Oshiage": "押上",
    "Hachiōji": "八王子", "Ōtsuka": "大冢", "Zōshigaya": "杂司谷",
    "Waseda-tsurumakichō": "早稻田", "Nagasaki": "长崎",
    "Shanghai": "上海", "Beijing": "北京", "Guangdong": "广东", "Zhejiang": "浙江",
    "Jiangsu": "江苏", "Sichuan": "四川", "Chongqing": "重庆", "Tianjin": "天津",
    "Fujian": "福建", "Shandong": "山东", "Hubei": "湖北", "Hunan": "湖南",
    "Shaanxi": "陕西", "Henan": "河南", "Hebei": "河北", "Liaoning": "辽宁",
    "Yunnan": "云南", "Hainan": "海南", "Anhui": "安徽", "Jiangxi": "江西",
    "Shenzhen": "深圳", "Guangzhou": "广州", "Hangzhou": "杭州", "Chengdu": "成都",
    "Nanjing": "南京", "Wuhan": "武汉", "Xi'an": "西安", "Suzhou": "苏州",
    "Qingdao": "青岛", "Xiamen": "厦门", "Dalian": "大连", "Changsha": "长沙",
    "Kunshan": "昆山", "Jingjiang": "靖江", "Fuyang": "阜阳",
    "Yangpu": "杨浦区", "Luwan": "黄浦区", "Pudong": "浦东新区",
    "Seoul": "首尔", "Busan": "釜山", "Jeju": "济州",
    "Taipei": "台北", "Hong Kong": "香港", "Macau": "澳门", "Singapore": "新加坡",
    "New York": "纽约", "California": "加利福尼亚", "Los Angeles": "洛杉矶",
    "San Francisco": "旧金山", "London": "伦敦", "Paris": "巴黎", "Sydney": "悉尼",
}


def _to_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        if isinstance(value, tuple) and len(value) == 2:
            num, den = float(value[0]), float(value[1])
            return None if den == 0 else num / den
        result = float(value)
        return result if math.isfinite(result) else None
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def _dms_to_decimal(dms: Any, ref: Any) -> float | None:
    if not isinstance(dms, (tuple, list)) or len(dms) != 3:
        return None
    deg = _to_float(dms[0])
    minutes = _to_float(dms[1])
    seconds = _to_float(dms[2])
    if deg is None or minutes is None or seconds is None:
        return None
    decimal = deg + minutes / 60.0 + seconds / 3600.0
    ref_text = str(ref or "").strip().upper()
    if ref_text in {"S", "W"}:
        decimal = -abs(decimal)
    elif ref_text in {"N", "E"}:
        decimal = abs(decimal)
    return decimal if math.isfinite(decimal) else None


def parse_exif_gps(gps_ifd: Mapping[int, Any] | None) -> dict[str, float | None]:
    """Parse EXIF GPS IFD (0x8825) into decimal lat/lon/alt."""
    if not gps_ifd:
        return {}
    lat = _dms_to_decimal(gps_ifd.get(2), gps_ifd.get(1))
    lon = _dms_to_decimal(gps_ifd.get(4), gps_ifd.get(3))
    if lat is None or lon is None:
        return {}
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
        return {}
    # Reject null-island (0, 0) placeholders written by some broken encoders.
    if abs(lat) < 1e-6 and abs(lon) < 1e-6:
        return {}
    alt = _to_float(gps_ifd.get(6))
    if alt is not None:
        alt_ref = gps_ifd.get(5)
        below = alt_ref in (1, b"\x01", "1")
        alt = round(-abs(alt) if below else abs(alt), 1)
    return {
        "gps_lat": round(lat, 6),
        "gps_lon": round(lon, 6),
        "gps_alt": alt,
    }


def parse_iso6709(value: Any) -> dict[str, float | None]:
    """Parse QuickTime ISO 6709 location strings like '+35.7073+139.7267+021.118/'."""
    import re

    text = str(value or "").strip().rstrip("/")
    if not text:
        return {}
    match = re.fullmatch(r"([+-]\d+(?:\.\d+)?)([+-]\d+(?:\.\d+)?)([+-]\d+(?:\.\d+)?)?", text)
    if not match:
        return {}
    lat = _to_float(match.group(1))
    lon = _to_float(match.group(2))
    alt = _to_float(match.group(3)) if match.group(3) else None
    if lat is None or lon is None:
        return {}
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
        return {}
    if abs(lat) < 1e-6 and abs(lon) < 1e-6:
        return {}
    return {
        "gps_lat": round(lat, 6),
        "gps_lon": round(lon, 6),
        "gps_alt": round(alt, 1) if alt is not None else None,
    }


def _localize(name: str | None) -> str | None:
    text = str(name or "").strip()
    if not text:
        return None
    return REGION_ZH.get(text, text)


def _huangpu_river_lon(lat: float) -> float:
    """Piecewise linear approximation of the Huangpu River longitude in central/north Shanghai."""
    anchors = (
        (31.05, 121.460),
        (31.14, 121.472),
        (31.20, 121.490),
        (31.24, 121.500),
        (31.265, 121.535),
        (31.32, 121.555),
        (31.39, 121.515),
    )
    if lat <= anchors[0][0]:
        return anchors[0][1]
    if lat >= anchors[-1][0]:
        return anchors[-1][1]
    for (la1, lo1), (la2, lo2) in zip(anchors, anchors[1:]):
        if la1 <= lat <= la2:
            t = (lat - la1) / (la2 - la1)
            return lo1 + t * (lo2 - lo1)
    return 121.50


def _refine_shanghai_district(lat: float, lon: float, city: str | None) -> str | None:
    """Fix GeoNames missing Pudong centroid (which otherwise misattributes east-of-river points to Yangpu)."""
    if 30.85 <= lat <= 31.42 and 121.46 <= lon <= 122.00:
        if lon > _huangpu_river_lon(lat):
            return "浦东新区"
    return city


def reverse_geocode_point(lat: float, lon: float) -> dict[str, str | None]:
    """Resolve (lat, lon) to offline country/admin1/city/location_label."""
    try:
        import reverse_geocode  # type: ignore
    except ImportError:
        return {}
    try:
        hit = reverse_geocode.get((float(lat), float(lon)))
    except Exception:
        return {}
    if not isinstance(hit, dict):
        return {}
    country_code = str(hit.get("country_code") or "").strip().upper() or None
    raw_country = str(hit.get("country") or "").strip() or None
    country_name = COUNTRY_ZH.get(country_code or "", raw_country) if (country_code or raw_country) else None
    admin1 = _localize(hit.get("state"))
    city = _localize(hit.get("city"))
    if country_code == "CN" and admin1 == "上海":
        city = _refine_shanghai_district(float(lat), float(lon), city)
    parts: list[str] = []
    for part in (country_name, admin1, city):
        if part and part not in parts:
            parts.append(part)
    location_label = " · ".join(parts) if parts else None
    return {
        "country_code": country_code,
        "country_name": country_name,
        "admin1": admin1,
        "city": city,
        "location_label": location_label,
    }
