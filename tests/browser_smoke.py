"""Synthetic browser smoke check for the refined review-ui shell.

This is a standalone script (not a unittest) that serves archive/review-ui-v1/ from a
temporary local HTTP server and drives headless Chromium with Playwright while
every /api/, /thumb/ and /original/ request is fulfilled from in-process
synthetic data. It never contacts the real image library, database or models.

Run explicitly:
    python tests/browser_smoke.py
Set IMAGE_LIBRARY_BROWSER_TIMEOUT (seconds) to override the per-step timeout.
"""

import asyncio
import base64
import functools
import http.server
import json
import os
import sys
import threading
import urllib.parse

from playwright.async_api import async_playwright

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UI_DIR = os.path.join(ROOT, "archive", "review-ui-v1")

TOKEN = "synthetic-token"
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)

# Deterministic synthetic shas (no real content).
PHOTO = "a" * 64
SCREENSHOT = "b" * 64
FALLBACK = "c" * 64
VIDEO = "d" * 64
TEXTFILE = "e" * 64
ERROR = "f" * 64
PRIVATE = "1" * 64
SLOW = "2" * 64
FAIL = "3" * 64
OCR_EMPTY = "4" * 64
PARTIAL = "5" * 64
ALLDONE = "6" * 64

SLOW_SHAS = {SLOW}
FAIL_SHAS = {FAIL}

CATEGORIES = [
    {"key": "photo", "label": "照片"},
    {"key": "artwork", "label": "绘画"},
    {"key": "screenshot", "label": "截图"},
    {"key": "document", "label": "文档"},
    {"key": "figure", "label": "人体参考"},
    {"key": "other", "label": "其他"},
]
STATUSES = [
    {"key": "pending", "label": "待整理"},
    {"key": "done", "label": "已处理"},
    {"key": "deferred", "label": "暂缓"},
]

TAXONOMY_FIELDS = [
    "contentType", "captureType", "visualMedium", "artworkPresence", "sensitivity", "realPerson",
    "purposeTags", "subjectTags", "sceneTags", "documentTags", "uiTags", "privacySignals",
    "qualityTags", "artworkTags",
]

CONFIG = {
    "library": "合成测试图库",
    "albums": [],
    "tasks": [{"name": "classify", "label": "通用分类"}],
    "specializedModels": [],
    "taxonomy": {field: [] for field in TAXONOMY_FIELDS},
    "organization": {"categories": CATEGORIES, "statuses": STATUSES, "classifications": []},
}


def gallery_item(sha, path, status, *, extension=".jpg", organization=None,
                 standard=None, model=None, manual_privacy=None, conflicts=0,
                 review_required=False, analyzed=True, analyses=None, analysis_states=None):
    item = {
        "sha256": sha,
        "paths": [path],
        "status": status,
        "classificationError": "" if status != "error" else "合成分析错误",
        "model": model,
        "standard": standard,
        "reviewStatus": "open",
        "reviewRequired": review_required,
        "contentConfidence": 0.9,
        "sensitivityConfidence": 0.1,
        "classifiedAt": "2024-05-02",
        "extension": extension,
        "analyses": analyses or [],
        "analysisStates": analysis_states or {},
        "specialized": None,
        "projection": {"conflicts": ["visual_adult_not_general"] * conflicts} if conflicts else None,
        "manualPrivacy": manual_privacy,
        "organization": organization,
        "effectiveArtwork": False,
        "manualArtwork": None,
        "summary": "合成摘要",
        "analyzed": analyzed,
    }
    return item


def ocr_succeeded_analysis():
    return {
        "status": "succeeded", "analysisKind": "text_safety_ocr",
        "modelId": "image-library/pp-ocrv6-medium-text-safety", "modelRevision": "synthetic",
        "provider": "CUDAExecutionProvider", "analyzedAt": "2024-05-02",
        "rating": "unknown", "ratingScores": [], "generalTags": [], "characterTags": [],
        "thresholds": {}, "resultSchemaVersion": 1,
        "result": {
            "privacyTags": [], "adultTags": [], "contentTags": [],
            "ocrStats": {"acceptedRegionCount": 0}, "recognizedTextPersisted": False,
        },
    }


def org(category, label, source, status="pending", has_suggestion=True):
    return {
        "category": category,
        "categoryLabel": label,
        "categorySource": source,
        "status": status,
        "statusLabel": {"pending": "待整理", "done": "已处理", "deferred": "暂缓"}.get(status, status),
        "hasSuggestion": has_suggestion,
        "isArchived": False,
        "manualCategory": category if source == "manual" else None,
        "suggestedCategory": category,
        "basis": None,
    }


PHOTO_STANDARD = {
    "contentType": "photo", "captureType": "camera", "visualMedium": "photograph",
    "artworkPresence": "absent", "sensitivity": "normal", "realPerson": "present",
    "purposeTags": [], "subjectTags": [], "sceneTags": [], "documentTags": [],
    "uiTags": [], "privacySignals": [], "qualityTags": [], "artworkTags": [],
    "summary": "合成人工标准",
}
SCREENSHOT_MODEL = {
    "contentType": "screenshot", "captureType": "screenshot", "visualMedium": "screen",
    "artworkPresence": "absent", "sensitivity": "normal", "realPerson": "absent",
    "purposeTags": [], "subjectTags": [], "sceneTags": [], "documentTags": [],
    "uiTags": [], "privacySignals": [], "qualityTags": [], "artworkTags": [],
    "summary": "合成模型摘要",
}

ALL_ITEMS = [
    gallery_item(PHOTO, "photos/one.jpg", "classified", analyzed=True,
                 standard=PHOTO_STANDARD,
                 organization=org("photo", "照片", "manual", "done")),
    gallery_item(SCREENSHOT, "shots/chat.png", "classified", extension=".png", analyzed=True,
                 model=SCREENSHOT_MODEL,
                 organization=org("screenshot", "截图", "model", "pending")),
    gallery_item(FALLBACK, "misc/unknown.bin", "pending", extension=".bin", analyzed=False,
                 organization=org("other", "其他", "fallback", "pending", has_suggestion=False)),
    gallery_item(VIDEO, "clips/holiday.mov", "unsupported", extension=".MOV", analyzed=True,
                 organization=org("other", "其他", "fallback", "pending", has_suggestion=False)),
    gallery_item(TEXTFILE, "notes/readme.txt", "unsupported", extension=".txt", analyzed=True,
                 organization=org("other", "其他", "fallback", "pending", has_suggestion=False)),
    gallery_item(ERROR, "photos/broken.jpg", "error", analyzed=False),
    gallery_item(PRIVATE, "photos/secret.jpg", "classified", analyzed=True,
                 standard=PHOTO_STANDARD, manual_privacy="private_self", conflicts=2,
                 organization=org("photo", "照片", "manual", "done")),
    gallery_item(SLOW, "photos/slow.jpg", "classified", analyzed=True,
                 standard=PHOTO_STANDARD,
                 organization=org("photo", "照片", "manual", "done")),
    gallery_item(FAIL, "photos/fail.jpg", "classified", analyzed=True,
                 standard=PHOTO_STANDARD,
                 organization=org("photo", "照片", "manual", "done")),
    gallery_item(OCR_EMPTY, "notes/empty-ocr.png", "pending", extension=".png", analyzed=True,
                 analyses=[ocr_succeeded_analysis()],
                 analysis_states={"text_safety_ocr": "current"},
                 organization=org("other", "其他", "fallback", "pending", has_suggestion=False)),
    gallery_item(PARTIAL, "mixed/partial.jpg", "pending", analyzed=True,
                 analysis_states={
                     "general_dense_tagger": "current", "wd_tagger": "failed",
                     "text_safety_ocr": "needs_rerun",
                 },
                 organization=org("other", "其他", "fallback", "pending", has_suggestion=False)),
    gallery_item(ALLDONE, "photos/all-done.jpg", "pending", analyzed=True,
                 analysis_states={"general_dense_tagger": "current", "wd_tagger": "current"},
                 organization=org("other", "其他", "fallback", "pending", has_suggestion=False)),
]

# classification scope: uncategorized has no manual/model main category yet.
SCOPES = {
    "uncategorized": [FALLBACK, VIDEO, TEXTFILE, ERROR, OCR_EMPTY, PARTIAL, ALLDONE],
    "categorized": [PHOTO, SCREENSHOT, PRIVATE, SLOW, FAIL],
    "all": [item["sha256"] for item in ALL_ITEMS],
}
BY_SHA = {item["sha256"]: item for item in ALL_ITEMS}
ANALYZED_SCOPES = {
    scope: [sha for sha in shas if BY_SHA[sha]["analyzed"]]
    for scope, shas in SCOPES.items()
}


def detail_item(sha):
    item = dict(BY_SHA[sha])
    item["fileSize"] = 123456
    item["metadata"] = {
        "status": "ok", "taken_at": "2024-05-01T10:20:30", "width": 1024, "height": 768,
        "extracted_at": "2024-05-02",
    }
    item["archive"] = None
    item["reviewNote"] = ""
    item["reviewReasons"] = []
    item["memoryNote"] = (
        {"sha256": sha, "note": "合成记忆", "revision": 1, "updatedAt": "2024-05-02"}
        if sha == PHOTO else None
    )
    return item


def organization_item(sha):
    item = BY_SHA[sha]
    o = item.get("organization") or {}
    return {
        "sha256": sha,
        "paths": item["paths"],
        "relativePath": item["paths"][0],
        "contentType": (item.get("standard") or item.get("model") or {}).get("contentType", "unknown"),
        "contentStatus": item["status"],
        "isArchived": o.get("isArchived", False),
        "status": o.get("status", "pending"),
        "statusLabel": o.get("statusLabel", "待整理"),
        "statusSource": "default",
        "category": o.get("category", "other"),
        "categoryLabel": o.get("categoryLabel", "其他"),
        "categorySource": o.get("categorySource", "fallback"),
        "suggestedCategory": o.get("suggestedCategory", "other"),
        "hasSuggestion": o.get("hasSuggestion", False),
        "manualCategory": o.get("manualCategory"),
        "basis": None,
        "note": "",
        "updatedAt": "2024-05-02",
        "classifiedAt": "2024-05-02",
        "lastSeenAt": "2024-05-02",
        "summary": item.get("summary", ""),
    }


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):  # silence the server
        pass


def start_server():
    handler = functools.partial(QuietHandler, directory=UI_DIR)
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, server.server_address[1]


class Recorder:
    def __init__(self):
        self.gallery_limits = []
        self.gallery_scopes = []
        self.gallery_hide = []
        self.organization_hide = []
        self.sha_only = 0
        self.gallery_dates = []
        self.gallery_notes = []
        self.date_scopes = []
        self.organization_dates = []
        self.memory_saved = None
        self.memory_cleared = None
        self.similar_requests = 0
        self.similar_scopes = []


async def api_handler(route, recorder):
    request = route.request
    url = urllib.parse.urlparse(request.url)
    path = url.path
    query = urllib.parse.parse_qs(url.query)

    def body(payload, status=200):
        return route.fulfill(status=status, content_type="application/json",
                             body=json.dumps(payload))

    if path == "/api/config":
        return await body(CONFIG)
    if path == "/api/overview":
        return await body({
            "uniqueContent": 12, "activePaths": 12,
            "classificationScope": {"uncategorized": 7, "categorized": 5},
            "classification": {"pending": 4, "error": 1},
            "review": {"open": 1, "deferred": 0, "approved": 0, "corrected": 0},
        })
    if path == "/api/evidence-facets":
        return await body({"models": [], "tags": []})
    if path == "/api/gallery":
        scope = (query.get("classification") or ["uncategorized"])[0]
        limit = int((query.get("limit") or ["60"])[0])
        offset = int((query.get("offset") or ["0"])[0])
        hide = (query.get("hideUnanalyzed") or ["0"])[0] == "1"
        search = (query.get("search") or [""])[0].strip().lower()
        recorder.gallery_limits.append(limit)
        recorder.gallery_scopes.append(scope)
        recorder.gallery_hide.append(hide)
        recorder.gallery_dates.append((query.get("dateYear") or [""])[0])
        recorder.gallery_notes.append((query.get("hasNote") or ["0"])[0])
        shas = list(ANALYZED_SCOPES.get(scope, ANALYZED_SCOPES["uncategorized"])) if hide \
            else list(SCOPES.get(scope, SCOPES["uncategorized"]))
        if search:
            shas = [s for s in shas if search in BY_SHA[s]["paths"][0].lower()]
        if query.get("shaOnly"):
            recorder.sha_only += 1
            return await body({"sha256s": shas[:200]})
        page = shas[offset:offset + limit]
        return await body({"total": len(shas), "items": [BY_SHA[s] for s in page]})
    if path == "/api/albums":
        return await body({
            "categories": [dict(category, count=sum(
                1 for item in ALL_ITEMS if (item.get("organization") or {}).get("category") == category["key"]
            )) for category in CATEGORIES],
            "allCover": None,
        })
    if path == "/api/organization/counts":
        return await body({
            "total": 9,
            "classificationTotals": {"uncategorized": 4, "categorized": 5, "all": 9},
            "categories": [{"key": c["key"], "label": c["label"], "count": 2} for c in CATEGORIES],
            "manualCategories": [],
            "statuses": [{"key": s["key"], "label": s["label"], "count": 3} for s in STATUSES],
            "categorySources": {"manual": 2, "archive": 0, "model": 1, "fallback": 2},
        })
    if path == "/api/organization":
        limit = int((query.get("limit") or ["60"])[0])
        offset = int((query.get("offset") or ["0"])[0])
        hide = (query.get("hideUnanalyzed") or ["0"])[0] == "1"
        category = (query.get("category") or [""])[0]
        recorder.organization_hide.append(hide)
        recorder.organization_dates.append({
            "category": category,
            "year": (query.get("dateYear") or [""])[0],
            "month": (query.get("dateMonth") or [""])[0],
            "unknown": (query.get("dateUnknown") or ["0"])[0] == "1",
        })
        shas = list(ANALYZED_SCOPES["all"]) if hide else list(SCOPES["all"])
        if category:
            shas = [s for s in shas if (BY_SHA[s].get("organization") or {}).get("category") == category]
        page = shas[offset:offset + limit]
        return await body({"total": len(shas), "items": [organization_item(s) for s in page]})
    if path == "/api/items":
        return await body({"total": 0, "items": []})
    if path.startswith("/api/items/"):
        sha = path.rsplit("/", 1)[-1]
        if sha in BY_SHA:
            return await body(detail_item(sha))
        return await body({"error": "not found"}, 404)
    if path == "/api/stats":
        return await body({"open": 0, "deferred": 0, "approved": 0, "corrected": 0})
    if path == "/api/queues":
        return await body({"classification": {"classified": 5, "unsupported": 2, "pending": 4, "error": 1}, "models": []})
    if path == "/api/timings":
        return await body({})
    if path == "/api/failures":
        return await body({
            "sourceIdentity": "synthetic", "found": True, "readOnly": True,
            "categoryLabels": {
                "missing_file": "文件缺失", "decode": "解码失败",
                "environment_config": "环境/配置", "inference": "推理失败", "unknown": "未知失败",
            },
            "current": {
                "profiles": [{
                    "profileKey": "wd:current", "analysisKind": "wd_tagger",
                    "modelId": "wd-model", "modelRevision": "rev", "failures": 2, "succeeded": 3,
                    "sample": [{
                        "sha256": "b" * 64, "shaPrefix": "bbbbbbbbbbbb",
                        "category": "decode", "errorCode": "ImageDecodeError",
                    }],
                }],
                "failures": 2, "succeeded": 3,
            },
            "historical": {
                "profiles": [{
                    "profileKey": "wd:old", "failures": 1,
                    "categories": {"environment_config": 1}, "sample": [],
                }],
                "failures": 1,
            },
            "categories": {"decode": 1, "environment_config": 1},
            "recommendations": ["解码失败：核对文件是否损坏或 HEIC/HEIF 转码兼容。"],
            "notes": [],
        })
    if path == "/api/preflight":
        return await body({
            "task": (query.get("task") or [""])[0], "supported": True, "status": "unknown",
            "blocking": False, "canStart": True,
            "checks": [{
                "key": "general", "label": "通用分类运行环境（Ollama）", "state": "unknown",
                "detail": "预检不联网，实际启动时校验本地模型服务", "fix": "", "blocking": False,
            }],
            "gpu": {"state": "unknown", "freeMiB": None, "totalMiB": None,
                    "detail": "未找到 nvidia-smi，显存未知"},
            "job": {"running": False, "label": ""}, "checkedAt": "2026-01-01T00:00:00Z",
        })
    if path == "/api/jobs/history":
        return await body({
            "version": 1,
            "entries": [{
                "id": "job-1", "name": "classify", "label": "通用分类", "status": "succeeded",
                "startedAt": "2026-01-01T00:00:00Z", "finishedAt": "2026-01-01T00:01:00Z",
                "countsKnown": True, "successCount": 20, "failureCount": 2, "skippedCount": 0,
                "classification": "uncategorized", "scope": "active", "album": "",
                "summary": "部分完成：成功 20 项，失败 2 项", "partial": True,
            }],
        })
    if path == "/api/jobs/current":
        return await body({"status": "idle"})
    if path == "/api/jobs":
        return await body({"jobs": []})
    if path == "/api/archive/batches":
        return await body({"batches": [], "ignoredCount": 0, "categoryCounts": {}, "categories": [], "defaultArchiveRoot": ""})
    if path == "/api/archive/items":
        return await body({"total": 0, "items": []})
    if path == "/api/dates":
        recorder.date_scopes.append({
            "source": (query.get("source") or ["metadata"])[0],
            "classification": (query.get("classification") or [""])[0],
            "album": (query.get("album") or [""])[0],
            "hide": (query.get("hideUnanalyzed") or ["0"])[0] == "1",
            "category": (query.get("category") or [""])[0],
        })
        return await body({
            "source": "metadata",
            "years": [{"year": "2024", "count": 3}],
            "months": [{"year": "2024", "month": "05", "count": 3}],
            "unknown": 1,
            "scope": {
                "album": (query.get("album") or [""])[0],
                "classification": (query.get("classification") or ["all"])[0],
                "hideUnanalyzed": (query.get("hideUnanalyzed") or ["0"])[0] == "1",
                "category": (query.get("category") or [""])[0],
            },
            "notes": ["日期来源：EXIF 拍摄时间（原样字符串，跨时区不转换）。"],
        })
    if path == "/api/memory-notes":
        if request.method == "POST":
            data = json.loads(request.post_data or "{}")
            if str(data.get("note", "")) == "conflict":
                return await body({"error": "备注已在其他地方被修改"}, 400)
            recorder.memory_saved = data
            return await body({
                "sha256": data.get("sha256"), "note": data.get("note"),
                "revision": int(data.get("revision") or 0) + 1, "updatedAt": "2026-01-01",
            })
        sha = (query.get("sha256") or [""])[0]
        note = {"sha256": sha, "note": "合成记忆", "revision": 1, "updatedAt": "2026-01-01"} \
            if sha == PHOTO else None
        return await body({"note": note})
    if path == "/api/memory-notes/clear":
        data = json.loads(request.post_data or "{}") if request.method == "POST" else {}
        recorder.memory_cleared = data
        return await body({
            "sha256": data.get("sha256") or (query.get("sha256") or [""])[0],
            "cleared": True, "revision": int(data.get("revision") or 0) + 1,
        })
    if path == "/api/similar":
        recorder.similar_requests += 1
        recorder.similar_scopes.append({
            "classification": (query.get("classification") or [""])[0],
            "album": (query.get("album") or [""])[0],
            "hide": (query.get("hideUnanalyzed") or ["0"])[0] == "1",
            "maxDistance": (query.get("maxDistance") or [""])[0],
        })
        return await body({
            "ready": True, "algorithm": "dhash64", "sha256": PHOTO, "hash": "0000000000000000",
            "paths": ["photos/one.jpg"], "maxDistance": 6,
            "target": {"sha256": PHOTO, "paths": ["photos/one.jpg"], "sizeBytes": 123456,
                       "takenAt": "2024-05-01T10:20:30", "extension": ".jpg", "hash": "0" * 16},
            "identical": [], "candidateTotal": 2, "missingHash": 1,
            "scanned": 2, "scanBudget": 5000, "scanTruncated": False,
            "scope": {
                "classification": (query.get("classification") or ["all"])[0],
                "album": (query.get("album") or [""])[0],
                "hideUnanalyzed": (query.get("hideUnanalyzed") or ["0"])[0] == "1",
            },
            "candidates": [
                {"sha256": SCREENSHOT, "distance": 2, "hash": "0000000000000003",
                 "paths": ["shots/chat.png"], "takenAt": "2024-04-01T00:00:00", "sizeBytes": 2048},
                {"sha256": VIDEO, "distance": 5, "hash": "000000000000001f",
                 "paths": ["clips/holiday.mov"], "takenAt": None, "sizeBytes": None},
            ],
            "scoreNote": "分数为感知哈希距离，仅用于候选排序，不代表正确率。",
            "performanceNote": "只读取已存储的感知哈希。",
        })
    return await body({})


async def media_handler(route):
    request = route.request
    url = urllib.parse.urlparse(request.url)
    path = url.path
    if path.startswith("/original/"):
        sha = path.rsplit("/", 1)[-1]
        if sha in FAIL_SHAS:
            return await route.fulfill(status=500, content_type="text/plain", body="synthetic failure")
        if sha in SLOW_SHAS:
            await asyncio.sleep(1.5)
    return await route.fulfill(status=200, content_type="image/png", body=PNG)


FAILURES = []
CHECKS = [0]


def check(condition, message):
    CHECKS[0] += 1
    if not condition:
        FAILURES.append(message)


async def main():
    server, port = start_server()
    base = f"http://127.0.0.1:{port}/?token={TOKEN}"
    recorder = Recorder()
    timeout = float(os.getenv("IMAGE_LIBRARY_BROWSER_TIMEOUT", "15"))

    async with async_playwright() as p:
        browser = await p.chromium.launch()

        async def new_page(width, height):
            context = await browser.new_context(viewport={"width": width, "height": height})
            page = await context.new_page()
            await page.route("**/api/**", lambda route: api_handler(route, recorder))
            await page.route("**/thumb/**", media_handler)
            await page.route("**/original/**", media_handler)
            return context, page

        # ---------- 1440x900: scope, pagination, cards, selection, menu ----------
        context, page = await new_page(1440, 900)
        await page.goto(base)
        await page.wait_for_selector("#gallery-grid .gallery-card", timeout=timeout * 1000)
        await page.wait_for_timeout(150)

        title = await page.get_attribute("#gallery-title", "class")
        check(title is not None, "gallery title element should exist")
        check(await page.inner_text("#gallery-title") == "全部内容", "default gallery title should be 全部内容")
        count_text = await page.inner_text("#gallery-browse-count")
        check("12 / 12 项" in count_text, f"grid should show loaded and total counts: {count_text}")
        page_size = await page.eval_on_selector("#gallery-page-size", "el => el.value")
        check(page_size == "60", f"page size DOM must match default state 60, got {page_size}")
        check(recorder.gallery_limits[0] == 72, f"first grid request should load 72 thumbnails, saw {recorder.gallery_limits[:3]}")

        check(await page.locator(".card-more").count() == 0, "no per-card summary wall")
        check("更多信息与操作" not in await page.inner_text("body"), "summary wall label removed")
        check(await page.locator("#gallery-grid .gallery-card .gallery-details").count() == 0,
              "browsing grid keeps technical metadata out of the cards")

        def card_text(sha):
            return f'#gallery-grid .gallery-card[data-sha="{sha}"]'

        video_text = await page.inner_text(card_text(VIDEO) + " .media-badge")
        check("视频" in video_text, f"video item must show a media badge, got {video_text!r}")

        # scope switch
        await page.click('button[data-gallery-scope="categorized"]')
        await page.wait_for_timeout(200)
        check(await page.inner_text("#gallery-title") == "已分类", "scope switch should drive the title")
        check("5 / 5 项" in await page.inner_text("#gallery-browse-count"), "count should follow the scope")
        check("categorized" in recorder.gallery_scopes, f"scope switch must request the categorised range, saw {recorder.gallery_scopes}")
        check(await page.locator(card_text(PRIVATE) + " .privacy-shield").is_visible(),
              "private card needs a visible privacy placeholder")
        await page.click('button[data-gallery-scope="all"]')
        await page.wait_for_timeout(200)
        check(await page.inner_text("#gallery-title") == "全部内容", "all scope should show the whole-library title")

        # density switch preserves no-reload state
        await page.click('button[data-thumb-density="small"]')
        thumb_small = await page.evaluate("getComputedStyle(document.body).getPropertyValue('--thumb-width').trim()")
        check(thumb_small == "180px", f"small density variable should be 180px, got {thumb_small}")
        check(await page.locator("body.density-small").count() == 1, "small density class applied")
        await page.click('button[data-thumb-density="large"]')
        thumb_large = await page.evaluate("getComputedStyle(document.body).getPropertyValue('--thumb-width').trim()")
        check(thumb_large == "320px", f"large density variable should be 320px, got {thumb_large}")
        await page.click('button[data-thumb-density="medium"]')

        # Fitting the picture leaves thumbnail density alone.
        await page.click('button[data-grid-fit="contain"]')
        check(await page.eval_on_selector(card_text(PHOTO) + " img", "el => getComputedStyle(el).objectFit") == "contain",
              "完整 must show the full thumbnail")
        check(await page.evaluate("getComputedStyle(document.body).getPropertyValue('--thumb-width').trim()") == "240px",
              "picture fit must not change thumbnail size")
        await page.click('button[data-grid-fit="cover"]')

        # List page size options stay in sync with the request limit.
        await page.click('[data-browse="list"]')
        await page.locator(".gallery-list-row").first.wait_for()
        for size in (120, 200, 60):
            async with page.expect_request(lambda request: "/api/gallery?" in request.url and
                                           urllib.parse.parse_qs(urllib.parse.urlparse(request.url).query).get("limit") == [str(size)]):
                await page.select_option("#gallery-page-size", str(size))
            check(await page.input_value("#gallery-page-size") == str(size), f"list page size should stay on {size}")
        await page.click('[data-browse="grid"]')
        await page.locator(".gallery-batch .gallery-card").first.wait_for()

        # selection: pick controls reachable with zero selected, category gates the action
        await page.click("#gallery-select-toggle")
        check(await page.locator("#gallery-bulk-toolbar:not([hidden])").count() == 1,
              "bulk bar must appear as soon as select mode starts")
        check(await page.locator("#gallery-select-all-filter:visible").count() == 1,
              "选择当前筛选全部 must be reachable before selecting an item")
        check(await page.eval_on_selector("#gallery-org-categorize", "el => el.disabled") is True,
              "分类并完成 must stay disabled without a chosen category")
        await page.select_option("#gallery-org-category", "photo")
        check(await page.eval_on_selector("#gallery-org-categorize", "el => el.disabled") is True,
              "分类并完成 must stay disabled until something is selected")
        await page.click("#gallery-select-page")
        await page.wait_for_timeout(100)
        card_count = await page.locator("#gallery-grid .gallery-card").count()
        check(f"已选择 {card_count} 张" in await page.inner_text("#gallery-selection-count"),
              f"选择本页 should select the page, got {await page.inner_text('#gallery-selection-count')!r}")
        check(await page.eval_on_selector("#gallery-org-categorize", "el => el.disabled") is False,
              "分类并完成 must enable with a selection and a category")
        await page.click("#gallery-select-clear")
        await page.click("#gallery-select-all-filter")
        await page.wait_for_timeout(200)
        check(recorder.sha_only >= 1, "选择当前筛选全部 must query the whole filtered range")
        check("已选择 12 张" in await page.inner_text("#gallery-selection-count"),
              f"选择当前筛选全部 should select the full range, got {await page.inner_text('#gallery-selection-count')!r}")
        await page.click("#gallery-select-clear")
        await page.click("#gallery-select-toggle")

        # hide-unanalyzed: whole-set filtering, offset reset, hint and selection safety
        before_hide_count = await page.inner_text("#gallery-browse-count")
        check("12 / 12 项" in before_hide_count, f"unfiltered all-scope total, got {before_hide_count!r}")
        if not await page.locator("#gallery-hide-unanalyzed").is_visible():
            await page.click("#gallery-more-toggle")
        await page.click("#gallery-hide-unanalyzed")
        await page.wait_for_timeout(250)
        check(True in recorder.gallery_hide, "hide-unanalyzed must reach the gallery request")
        check(await page.locator("#gallery-hide-hint:not([hidden])").count() == 1, "hide hint must appear")
        check("已隐藏未分析内容" in await page.inner_text("#gallery-hide-hint-text"), "hide hint wording")
        hidden_count = await page.inner_text("#gallery-browse-count")
        check("10 / 10 项" in hidden_count, f"hide must filter the whole result set, got {hidden_count!r}")
        check(await page.locator(card_text(FALLBACK)).count() == 0, "unanalyzed fallback must be hidden")
        check(await page.locator(card_text(ERROR)).count() == 0, "failed-only content must be hidden")
        check(await page.locator(card_text(VIDEO)).count() == 1, "unsupported video must stay visible")
        check(await page.locator(card_text(OCR_EMPTY)).count() == 1, "successful empty OCR must stay visible")
        check(await page.locator(card_text(PHOTO)).count() == 1, "base-classified content must stay visible")

        # selection survives the hide toggle and stays explicit
        await page.click("#gallery-select-toggle")
        await page.wait_for_timeout(100)
        await page.locator(card_text(PHOTO) + " .card-selector input").check()
        await page.wait_for_timeout(100)
        check("已选择 1 张" in await page.inner_text("#gallery-selection-count"), "one explicit selection")
        await page.click("#gallery-hide-restore")
        await page.wait_for_timeout(200)
        check(await page.locator(card_text(FALLBACK)).count() == 1, "restore shows the full set again")
        if not await page.locator("#gallery-hide-unanalyzed").is_visible():
            await page.click("#gallery-more-toggle")
        await page.click("#gallery-hide-unanalyzed")
        await page.wait_for_timeout(200)
        check("已选择 1 张" in await page.inner_text("#gallery-selection-count"),
              "hide must not silently drop selected content")
        check(await page.locator("#gallery-hide-clear-selection:visible").count() == 1,
              "a hidden selection can be cleared from the hint")
        await page.click("#gallery-select-clear")
        await page.click("#gallery-select-all-filter")
        await page.wait_for_timeout(250)
        check("已选择 10 张" in await page.inner_text("#gallery-selection-count"),
              f"select-all under hide must stay scoped, got {await page.inner_text('#gallery-selection-count')!r}")
        await page.click("#gallery-select-clear")
        await page.click("#gallery-select-toggle")

        # a search that only matches an unanalyzed item can be empty, then relived
        await page.fill("#gallery-search", "misc/unknown")
        await page.wait_for_timeout(400)
        check(await page.locator("#gallery-empty:not([hidden])").count() == 1,
              "hiding can legitimately show a recoverable empty state")
        await page.click("#gallery-hide-restore")
        await page.wait_for_timeout(300)
        check(await page.locator(card_text(FALLBACK)).count() == 1, "turning hide off recovers the item")
        await page.fill("#gallery-search", "")
        await page.wait_for_timeout(400)

        # card overflow menu: opens, Escape closes and returns focus
        menu_button = page.locator(card_text(PHOTO) + " .card-menu-button")
        check(await menu_button.count() == 1, "gallery card should expose an overflow menu button")
        await menu_button.click()
        check(await page.locator(".card-menu:not([hidden])").count() == 1, "card menu should open")
        check(await page.locator(".card-menu .card-menu-item").count() >= 1, "card menu should list actions")
        await page.keyboard.press("Escape")
        check(await page.locator(".card-menu:not([hidden])").count() == 0, "Escape should close the card menu")
        focused_class = await page.evaluate("document.activeElement && document.activeElement.className")
        check("card-menu-button" in (focused_class or ""), f"focus should return to the trigger, got {focused_class!r}")

        # detail: hierarchy, quick meta, image loading
        await page.click(card_text(PHOTO))
        await page.wait_for_selector("#detail-view:not([hidden])", timeout=timeout * 1000)
        await page.wait_for_selector("#detail-image:not([hidden])", timeout=timeout * 1000)
        sidebar_text = await page.inner_text("#detail-sidebar")
        check("照片" in sidebar_text and "改分类" in sidebar_text, "detail should lead with main category")
        order = await page.evaluate(
            "() => document.querySelector('#detail-organization-source')"
            ".compareDocumentPosition(document.querySelector('#detail-sha'))"
            " & Node.DOCUMENT_POSITION_FOLLOWING ? 'after' : 'before'"
        )
        check(order == "after", "SHA must be ordered after the primary category action")
        check("诊断与模型详情" in sidebar_text, "detail keeps advanced tools behind a disclosure")
        await page.click('[aria-controls="detail-category-panel"]')
        check(await page.locator("#detail-review").is_visible(), "category tools keep the review entry")
        quick_dt = await page.eval_on_selector_all("#detail-quickmeta dt", "els => els.map(e => e.textContent)")
        check("像素尺寸" in quick_dt and "拍摄日期" in quick_dt, f"quick meta should show date and size: {quick_dt}")

        # video detail explains unsupported analysis without claiming no preview
        await page.go_back()
        await page.wait_for_selector("#gallery-view:not([hidden])")
        await page.click(card_text(VIDEO))
        await page.wait_for_selector("#detail-view:not([hidden])")
        note_visible = page.locator("#detail-media-note:not([hidden])")
        check(await note_visible.count() == 1, "video detail should show a media note")
        check("视频" in await note_visible.inner_text(), "video note should explain the type")
        check(await page.locator("#detail-image-loading:not([hidden])").count() == 0,
              "video detail should not keep a loading spinner forever")

        # failed original keeps the thumbnail preview and offers retry
        await page.go_back()
        await page.wait_for_selector("#gallery-view:not([hidden])")
        await page.click(card_text(FAIL))
        await page.wait_for_selector("#detail-image-error:not([hidden])", timeout=timeout * 1000)
        check(await page.locator("#detail-viewer.has-preview").count() == 1,
              "failed original must keep the thumbnail preview")
        check(await page.locator("#detail-retry-image:visible").count() == 1, "failed original must offer retry")

        # slow original shows a loading state over the preview then resolves
        await page.go_back()
        await page.wait_for_selector("#gallery-view:not([hidden])")
        scope_before = await page.inner_text("#gallery-title")
        await page.click(card_text(SLOW))
        await page.wait_for_selector("#detail-view:not([hidden])")
        await page.wait_for_timeout(200)
        check(await page.locator("#detail-image-loading:not([hidden])").count() == 1,
              "slow original should show a loading state")
        check(await page.locator("#detail-viewer.has-preview").count() == 1,
              "slow original should preview the thumbnail while loading")
        await page.wait_for_selector("#detail-image:not([hidden])", timeout=timeout * 1000)

        await page.go_back()
        await page.wait_for_selector("#gallery-view:not([hidden])")
        check(await page.inner_text("#gallery-title") == scope_before,
              f"returning should restore the gallery scope ({scope_before})")
        check(await page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1"),
              "gallery should not overflow horizontally at 1440x900")

        # album view renders the shared cards and its compact category switch
        await page.click('.nav-button[data-view="albums"]')
        await page.wait_for_selector("#albums-view:not([hidden])")
        await page.wait_for_selector("#album-grid .gallery-card", timeout=timeout * 1000)
        check(await page.locator("#album-grid .gallery-card").count() > 0,
              "album view should render shared cards")
        # hide-unanalyzed also applies to the album view
        check("12 项" in await page.inner_text("#album-summary"), "album unfiltered total")
        await page.click("#album-hide-unanalyzed")
        await page.wait_for_timeout(250)
        check(True in recorder.organization_hide, "album hide must reach the organization request")
        check(await page.locator("#album-hide-hint:not([hidden])").count() == 1, "album hide hint must appear")
        check("10 项" in await page.inner_text("#album-summary"),
              f"album hide should filter the set, got {await page.inner_text('#album-summary')!r}")
        check(await page.locator(f'#album-grid .gallery-card[data-sha="{FALLBACK}"]').count() == 0,
              "album hide must drop unanalyzed content")
        await page.click("#album-hide-restore")
        await page.wait_for_timeout(250)
        check("12 项" in await page.inner_text("#album-summary"), "album restore brings the full set back")
        check(await page.inner_text("#album-title") == "分类相册", "album title should default without a category")
        await page.select_option("#album-category-select", "photo")
        await page.wait_for_timeout(200)
        check("照片" in await page.inner_text("#album-title"),
              f"album title should name the chosen category, got {await page.inner_text('#album-title')!r}")
        await context.close()

        # ---------- 1280x800 ----------
        context, page = await new_page(1280, 800)
        await page.goto(base)
        await page.wait_for_selector("#gallery-grid .gallery-card", timeout=timeout * 1000)
        check(await page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1"),
              "gallery should not overflow horizontally at 1280x800")
        await context.close()

        # ---------- 760x900: compact top bar + expandable nav ----------
        context, page = await new_page(760, 900)
        await page.goto(base)
        await page.wait_for_selector("#gallery-grid .gallery-card", timeout=timeout * 1000)
        nav_display = await page.eval_on_selector("#sidebar-nav", "el => getComputedStyle(el).display")
        toggle_display = await page.eval_on_selector("#sidebar-menu-toggle", "el => getComputedStyle(el).display")
        check(nav_display == "none", f"narrow sidebar nav should be collapsed, got {nav_display}")
        check(toggle_display != "none", "narrow layout must expose a nav toggle")
        first_card = await page.locator("#gallery-grid .gallery-card").first.bounding_box()
        check(first_card is not None and first_card["y"] < 900, "photos should appear on the first screen")
        await page.click("#sidebar-menu-toggle")
        nav_display_open = await page.eval_on_selector("#sidebar-nav", "el => getComputedStyle(el).display")
        check(nav_display_open != "none", "nav toggle should expand the sidebar")
        nav_height = await page.eval_on_selector(".nav-button", "el => el.getBoundingClientRect().height")
        check(nav_height >= 36, f"narrow touch targets should be at least 36px, got {nav_height}")
        check(await page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1"),
              "narrow layout should not overflow horizontally")
        await context.close()

        # ---------- per-library preference ----------
        context, page = await new_page(1440, 900)
        await page.goto(base)
        await page.wait_for_selector("#gallery-grid .gallery-card", timeout=timeout * 1000)
        if not await page.locator("#gallery-hide-unanalyzed").is_visible():
            await page.click("#gallery-more-toggle")
        await page.click("#gallery-hide-unanalyzed")
        await page.wait_for_timeout(200)
        stored = await page.evaluate(
            "() => Object.entries(localStorage).filter(([k]) => k.indexOf('hide-unanalyzed') >= 0)"
        )
        check(any(k.endswith(":" + CONFIG["library"]) and v == "1" for k, v in stored),
              f"preference must be stored per library, got {stored!r}")
        CONFIG["library"] = "另一个合成图库"
        await page.goto(base)
        await page.wait_for_selector("#gallery-grid .gallery-card", timeout=timeout * 1000)
        check(await page.eval_on_selector("#gallery-hide-unanalyzed", "el => el.getAttribute('aria-pressed')") == "false",
              "a different library must start with hide-unanalyzed off")
        CONFIG["library"] = "合成测试图库"
        await page.goto(base)
        await page.wait_for_selector("#gallery-grid .gallery-card", timeout=timeout * 1000)
        check(await page.eval_on_selector("#gallery-hide-unanalyzed", "el => el.getAttribute('aria-pressed')") == "true",
              "the original library must remember hide-unanalyzed on")
        await page.click('button[data-grid-fit="contain"]')
        await page.reload()
        await page.wait_for_selector("#gallery-grid .gallery-card", timeout=timeout * 1000)
        check(await page.locator('[data-grid-fit="contain"][aria-pressed="true"]').count() == 1,
              "picture fit preference must survive a reload")
        await context.close()

        # ---------- tasks view: failure diagnosis, bounded history, preflight ----------
        context, page = await new_page(1440, 900)
        await page.goto(base)
        await page.wait_for_selector("#gallery-grid .gallery-card", timeout=timeout * 1000)
        await page.click('.sidebar-tools > summary')
        await page.click('.nav-button[data-view="tasks"]')
        await page.wait_for_timeout(400)
        failures_text = await page.inner_text("#failures-summary")
        check(await page.locator("#failures-groups .failure-group").count() >= 1,
              "failure panel must group current/current-profile failures")
        check("解码失败" in failures_text and "当前失败 2 项" in failures_text,
              f"failure summary must count current failures with Chinese reasons: {failures_text!r}")
        check(await page.locator("#failures-groups .failure-item").count() >= 1,
              "failure items must be listed for detail entry")
        history_text = await page.inner_text("#job-history-list")
        check("部分完成" in history_text, f"task history must show the partial summary: {history_text!r}")
        check("已保存" not in history_text and "写回" not in history_text,
              "task history must not claim content was saved/written back")
        preflight_text = await page.inner_text("#task-preflight")
        check("信息不全" in preflight_text, f"preflight must show an honest status: {preflight_text!r}")
        check(await page.locator("#retry-preview:visible").count() == 1,
              "retry panel must offer an explicit preview button")
        await context.close()

        # ---------- date browse, memory note, similar compare ----------
        context, page = await new_page(1440, 900)
        await page.goto(base)
        await page.wait_for_selector("#gallery-grid .gallery-card", timeout=timeout * 1000)
        await page.click('button[data-gallery-scope="all"]')
        await page.wait_for_timeout(200)
        await page.wait_for_timeout(300)
        await page.click("#gallery-more-toggle")
        await page.locator('#gallery-date option[value="2024-05"]').wait_for(state="attached")
        date_options = await page.eval_on_selector(
            "#gallery-date", "el => Array.from(el.options).map(o => o.value)"
        )
        check("2024-05" in date_options, f"date select must offer year/month options: {date_options}")
        check("unknown" in date_options, "date select must offer 日期未知")
        await page.select_option("#gallery-date", "2024-05")
        await page.wait_for_timeout(300)
        check("2024" in recorder.gallery_dates,
              f"choosing a date must reach the gallery request, saw {recorder.gallery_dates[-3:]}")
        await page.click("#gallery-has-note")
        await page.wait_for_timeout(300)
        check("1" in recorder.gallery_notes, "有备注 must reach the gallery request")
        check(await page.get_attribute("#gallery-has-note", "aria-pressed") == "true",
              "有备注 toggle must reflect pressed state")
        check(any(scope.get("classification") == "all" for scope in recorder.date_scopes),
              f"date counts must be requested with the active scope, saw {recorder.date_scopes[-3:]}")

        # Category album view offers its own scoped date entry.
        await page.click('[data-view="albums"]')
        await page.wait_for_selector("#albums-view:not([hidden])", timeout=timeout * 1000)
        await page.wait_for_timeout(300)
        album_dates = await page.eval_on_selector(
            "#album-date", "el => Array.from(el.options).map(o => o.value)"
        )
        check("2024-05" in album_dates, f"album view must offer a date entry: {album_dates}")
        await page.select_option("#album-date", "2024-05")
        await page.wait_for_timeout(300)
        check(any(entry.get("year") == "2024" and entry.get("month") == "05"
                  for entry in recorder.organization_dates),
              f"album date must filter the organization request, saw {recorder.organization_dates[-3:]}")
        check(any((scope.get("category") or "") == "" for scope in recorder.date_scopes)
              and any("category" in scope for scope in recorder.date_scopes),
              "album date counts must come from the scoped dates API")

        await page.click('[data-view="gallery"]')
        await page.wait_for_selector("#gallery-view:not([hidden])")
        await page.wait_for_timeout(200)
        await page.click(card_text(PHOTO))
        await page.wait_for_selector("#detail-view:not([hidden])", timeout=timeout * 1000)
        await page.click('[aria-controls="detail-note-panel"]')
        await page.wait_for_selector("#detail-memory-note", timeout=timeout * 1000)
        check(await page.input_value("#detail-memory-note") == "合成记忆",
              "detail must load the stored memory note")
        await page.fill("#detail-memory-note", "conflict")
        await page.click("#detail-memory-save")
        await page.wait_for_timeout(300)
        check("失败" in await page.inner_text("#detail-memory-status"),
              f"optimistic conflict must be surfaced: {await page.inner_text('#detail-memory-status')!r}")
        check(await page.input_value("#detail-memory-note") == "conflict",
              "failed save must keep the typed input")
        await page.fill("#detail-memory-note", "外婆家的夏天")
        await page.click("#detail-memory-save")
        await page.wait_for_timeout(300)
        check(recorder.memory_saved is not None and recorder.memory_saved.get("note") == "外婆家的夏天",
              f"memory note save must post the text, saw {recorder.memory_saved!r}")
        check("已保存" in await page.inner_text("#detail-memory-status"),
              "successful save must show a saved state")
        check(recorder.memory_saved.get("revision") == 1,
              f"save must send the optimistic revision, saw {recorder.memory_saved!r}")
        await page.click("#detail-memory-clear")
        await page.wait_for_timeout(300)
        check(recorder.memory_cleared is not None and recorder.memory_cleared.get("revision") == 2,
              f"clear must send the current revision, saw {recorder.memory_cleared!r}")

        # Unsaved note must be protected when leaving the detail page.
        dialogs = []

        def on_dialog(dialog):
            dialogs.append(dialog.message)
            asyncio.ensure_future(dialog.accept())

        page.on("dialog", on_dialog)
        await page.fill("#detail-memory-note", "还没保存的记忆")
        await page.click("#detail-back")
        await page.wait_for_timeout(400)
        check(dialogs and "未保存" in dialogs[-1],
              f"leaving with an unsaved note must prompt, saw {dialogs!r}")
        check(await page.locator("#gallery-view:visible").count() == 1,
              "accepting the prompt must return to the gallery")

        # Similar compare: re-open the detail, query the current scope, render
        # full-size contain thumbnails with a target and never bleed the old
        # gallery selection into the brought-back group.
        await page.click(card_text(PHOTO))
        await page.wait_for_selector("#detail-view:not([hidden])", timeout=timeout * 1000)
        await page.click('[aria-controls="detail-similar-actions"]')
        await page.click("#detail-similar")
        await page.wait_for_selector("#similar-list .similar-card", timeout=timeout * 1000)
        check(await page.locator("#similar-list .similar-card").count() == 2,
              "similar panel must render the candidates")
        check(await page.locator("#similar-list .similar-target").count() == 1,
              "similar panel must show the target image for comparison")
        contain = await page.eval_on_selector(
            "#similar-list .similar-card img",
            "el => getComputedStyle(el).objectFit")
        check(contain == "contain", f"similar thumbnails must use object-fit contain, got {contain}")
        similar_status = await page.inner_text("#similar-status")
        check("当前显示 2 项" in similar_status and "完全相同的其他路径 0 条" in similar_status,
              f"similar status must distinguish candidates from identical file paths: {similar_status!r}")
        check(recorder.similar_requests >= 1, "similar button must query the read-only candidate API")
        check(any(scope.get("classification") == "all" and scope.get("maxDistance") == "6"
                  for scope in recorder.similar_scopes),
              f"similar request must carry the current scope, saw {recorder.similar_scopes[-3:]}")
        # Seed an unrelated old gallery selection before bringing the group back.
        await page.evaluate("state.gallery.selected = new Set(['" + "a" * 64 + "'])")
        await page.locator("#similar-list .similar-card input").first.check()
        await page.click("#similar-select")
        await page.wait_for_selector("#gallery-view:not([hidden])")
        selection_text = await page.eval_on_selector(
            "#gallery-selection-count", "el => el.textContent"
        )
        check("1 张" in (selection_text or ""),
              f"similar selection must be handed back to the gallery selection, got {selection_text!r}")
        selection = await page.evaluate("Array.from(state.gallery.selected)")
        check(len(selection) == 1 and selection[0] != "a" * 64,
              f"brought-back group must replace the old selection, saw {selection!r}")
        await context.close()

        await browser.close()

    server.shutdown()

    print(f"browser smoke checks: {CHECKS[0]} run, {len(FAILURES)} failed")
    for failure in FAILURES:
        print(f"  FAIL: {failure}")
    if FAILURES:
        sys.exit(1)
    print("browser smoke checks passed")


if __name__ == "__main__":
    asyncio.run(main())
