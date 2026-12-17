from __future__ import annotations

import json
import hmac
import mimetypes
import os
import re
import sys
import threading
import catalog
import multimodel_insights
import hq_cache
from contextlib import closing
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from rendered_pixels import visible_pixels
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse
from ai_tool_registry import TOOLS
from task_commands import RESUME_PENDING_TASKS, SUB_SCOPE_TASKS
from storage_usage import storage_usage
from pattern_templates import DEFAULT_SCORE_FLOOR, threshold_value
from project_trash import selected_hashes
from review_common import SHA256_RE, _linux_to_windows_path, SHIELDED_EXIF


class ReviewHttp:
    def serve(self, server_factory, *, start_background_warmup: bool = False) -> None:
        application = self
        startup_stop = threading.Event()
        lifecycle = threading.Condition()
        pending_writes = 0

        def drain():
            startup_stop.set()
            with application.library_lock:
                managers = application._task_managers()
                application.organizer.plans.clear()
                application.organizer.running = None
                for manager in managers:
                    manager.shutdown()
            # Collectors need library_lock to merge results and finalize history.
            for manager in managers:
                if manager.collector is not None:
                    manager.collector.join()
            with lifecycle:
                lifecycle.wait_for(lambda: pending_writes == 0)
            application.background.stop(wait=None)
            application.server.shutdown()

        def tracked_write(handler):
            def dispatch(request):
                nonlocal pending_writes
                with lifecycle:
                    stopping = application.stopping.is_set()
                    if not stopping:
                        pending_writes += 1
                if stopping:
                    request._error(HTTPStatus.SERVICE_UNAVAILABLE, "服务正在收尾，请稍后再试")
                    return
                try:
                    handler(request)
                finally:
                    with lifecycle:
                        pending_writes -= 1
                        lifecycle.notify_all()
            return dispatch

        class Handler(BaseHTTPRequestHandler):
            server_version = "image-library-review/1"
            timeout = 30  # Bound socket I/O only, never interrupt a database write.

            def log_message(self, format_string: str, *args: Any) -> None:
                return

            def _host_is_local(self) -> bool:
                host = self.headers.get("Host", "")
                return bool(re.fullmatch(r"(?:127\.0\.0\.1|localhost|\[::1\])(?::[0-9]+)?", host, re.I))

            def _client_is_allowed(self) -> bool:
                return self.client_address[0] in application.allowed_clients

            def _token(self, query: dict[str, list[str]]) -> str:
                return self.headers.get("X-Review-Token", "") or (query.get("token") or [""])[0]

            def _authorized(self, query: dict[str, list[str]]) -> bool:
                return self._client_is_allowed() and self._host_is_local() and hmac.compare_digest(self._token(query), application.token)

            def _headers(
                self, status: int, content_type: str, length: int, *,
                cache_control: str = "no-store", **extra_headers: str,
            ) -> None:
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(length))
                self.send_header("Cache-Control", cache_control)
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("X-Frame-Options", "DENY")
                self.send_header("Content-Security-Policy", "default-src 'self'; img-src 'self' blob:; style-src 'self'; script-src 'self'; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'")
                for name, value in extra_headers.items():
                    self.send_header(name, value)
                self.end_headers()

            def _bytes(
                self, status: int, payload: bytes, content_type: str, **headers: str,
            ) -> None:
                self._headers(status, content_type, len(payload), **headers)
                self.wfile.write(payload)

            def _original_file(self, path: Path, content_type: str) -> None:
                with path.open("rb") as stream:
                    size = os.fstat(stream.fileno()).st_size
                    start, end = 0, size - 1
                    status = HTTPStatus.OK
                    headers = {"Accept-Ranges": "bytes"}
                    ranges = self.headers.get_all("Range")
                    if ranges is not None:
                        match = re.fullmatch(r"bytes=([0-9]*)-([0-9]*)", ",".join(ranges).strip(), re.IGNORECASE)
                        try:
                            if not match or not any(match.groups()):
                                raise ValueError("Invalid byte range")
                            first, last = match.groups()
                            if first:
                                start = int(first)
                                if last:
                                    end = min(end, int(last))
                            else:
                                start = max(0, size - int(last))
                            if start > end:
                                raise ValueError("Unsatisfiable byte range")
                        except ValueError:
                            headers["Content-Range"] = f"bytes */{size}"
                            self._headers(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE, content_type, 0, **headers)
                            return
                        status = HTTPStatus.PARTIAL_CONTENT
                        headers["Content-Range"] = f"bytes {start}-{end}/{size}"
                    remaining = end - start + 1
                    stream.seek(start)
                    self._headers(status, content_type, remaining, **headers)
                    while remaining:
                        chunk = stream.read(min(remaining, 1024 * 1024))
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        remaining -= len(chunk)

            def _json(self, status: int, payload: Any) -> None:
                self._bytes(status, json.dumps(payload, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

            def _error(self, status: int, message: str) -> None:
                self._json(status, {"error": message})

            def _body(self) -> dict[str, Any]:
                if self._parsed_body is not None:
                    return self._parsed_body
                length = int(self.headers.get("Content-Length", "0"))
                if length < 0 or length > 1_000_000:
                    raise ValueError("请求内容过大")
                value = json.loads(self.rfile.read(length) or b"{}")
                if not isinstance(value, dict):
                    raise ValueError("请求内容必须是对象")
                self._parsed_body = value
                return value

            @staticmethod
            def _library_id(query):
                values = query.get("sourceId", []) + query.get("library", [])
                if any(len(query.get(key, [])) > 1 for key in ("sourceId", "library")) or len(set(values)) > 1:
                    raise ValueError("只能选择一个图库")
                if values and values[0] and not re.fullmatch(r"[1-9][0-9]{0,17}", values[0]):
                    raise ValueError("图库编号无效")
                return values[0] if values and values[0] else None

            @staticmethod
            def _scope(query, body=None):
                values = query.get("subScope", []) + query.get("sub", [])
                if any(len(query.get(key, [])) > 1 for key in ("subScope", "sub")) or len(set(values)) > 1:
                    raise ValueError("只能选择一个图库子作用域")
                body_scope = (body or {}).get("subScope")
                if body_scope is not None and (
                    not isinstance(body_scope, str) or (values and body_scope != values[0])
                ):
                    raise ValueError("图库子作用域无效")
                return values[0] if values else body_scope or ""

            def _save_privacy(self, sha256: str | None = None) -> None:
                body = self._body()
                if "tag" in body:
                    tag = body["tag"]
                    if tag is not None and tag not in ("", *catalog.MANUAL_PRIVACY_TAGS):
                        raise ValueError("未知人工隐私标记")
                    action = tag or "clear"
                elif "privateSelf" in body:
                    if not isinstance(body["privateSelf"], bool):
                        raise ValueError("无效的人工隐私标记请求")
                    action = "private_self" if body["privateSelf"] else "clear"
                else:
                    action = body.get("action", "")
                shas = [sha256] if sha256 else body.get("sha256s")
                if shas is None and "sha256" in body:
                    shas = [body["sha256"]]
                self._json(HTTPStatus.OK, self.app.store.save_privacy_decisions(shas, action))

            def do_GET(self) -> None:
                parsed = urlparse(self.path)
                raw_query = parse_qs(parsed.query, keep_blank_values=True)
                space = raw_query.get("space", ["all"])[0]
                query = {key: [value for value in values if value] for key, values in raw_query.items()}
                if not self._client_is_allowed() or not self._host_is_local():
                    self._error(HTTPStatus.FORBIDDEN, "只允许本机复核连接")
                    return
                path, page = application.static_asset(parsed.path)
                if path is not None:
                    if not path.is_file():
                        self._error(HTTPStatus.NOT_FOUND, "界面资源不存在")
                        return
                    content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
                    body = path.read_bytes()
                    if page:
                        meta_tag = f'<meta name="review-token" content="{application.token}">\n</head>'.encode("utf-8")
                        body = body.replace(b"</head>", meta_tag, 1)
                    self._bytes(HTTPStatus.OK, body, content_type)
                    return
                if not self._authorized(query):
                    self._error(HTTPStatus.FORBIDDEN, "本地复核令牌无效")
                    return
                try:
                    if parsed.path == "/api/health":
                        self._json(HTTPStatus.OK, {"status": "stopping" if application.stopping.is_set() else "ok"})
                        return
                    if application.stopping.is_set():
                        self._error(HTTPStatus.SERVICE_UNAVAILABLE, "服务正在收尾，请稍后再试")
                        return
                    if parsed.path.startswith(("/api/gallery", "/thumb/", "/api/preview/", "/original/",
                                               "/api/albums", "/api/smart-collections", "/api/overview/")):
                        application.background.yield_to_browsing()
                    if parsed.path == "/api/plugins":
                        self._json(HTTPStatus.OK, application.list_plugins())
                        return
                    selected = self._library_id(query)
                    scope = self._scope(raw_query)
                    selected_id = int(selected) if selected else application.active_library_id
                    if parsed.path == "/api/libraries":
                        if query.get("picker") == ["1"]:
                            # Recovery lists registered roots only. Never change the scope of media requests.
                            switcher = application.libraries.switcher(None, "", tree=False)
                        else:
                            switcher = application.libraries.switcher(selected_id, scope, tree=query.get("tree") != ["0"])
                        for legacy in switcher["legacyLibraries"]:
                            legacy["historyAvailable"] = (application.runtime_root / "libraries" / str(legacy["id"])
                                                          / "task-history.json").is_file()
                        self._json(HTTPStatus.OK, switcher)
                        return
                    if parsed.path == "/api/libraries/children":
                        if selected_id is None:
                            raise ValueError("图库未注册")
                        self._json(HTTPStatus.OK, {"children": application.libraries.children(selected_id, scope)})
                        return
                    records_only = (parsed.path in {"/api/jobs", "/api/jobs/current", "/api/jobs/history", "/api/jobs/queue"}
                                    or bool(re.fullmatch(r"/api/jobs/history/[0-9a-f]{32}/log", parsed.path)))
                    self.app = application.for_library(selected, scope, records_only=records_only)
                    scope = self.app.sub_scope
                    v2_rating = "rating" in raw_query
                    if v2_rating:
                        space = multimodel_insights.rating_space(raw_query["rating"][0])
                    def cached_album(load):
                        key = (self.app.active_library_id, scope, space, multimodel_insights.unrated_visible,
                               parsed.path, parsed.query)
                        return self.app.album_cache.get(key, load)

                    if parsed.path == "/api/trash":
                        with closing(self.app.store.connect_readonly()) as db:
                            source_id = self.app.store.source_id(db)
                        self._json(HTTPStatus.OK, self.app.trash.list(source_id))
                    elif parsed.path == "/api/settings/trash":
                        self._json(HTTPStatus.OK, {"path": str(application.trash.root())})
                    elif parsed.path == "/api/organize":
                        status = application.organizer.snapshot(selected_id)
                        with application.library_lock:
                            job = self.app.tasks.job
                            if job:
                                status["job"] = {"status": job["status"], "progress": job.get("progress"),
                                                 "failed": (job.get("outcome") or {}).get("failed", 0)}
                        if selected_id and query.get("watch") == ["1"]:
                            with closing(self.app.store.connect_readonly()) as db:
                                status["privacyVersion"] = self.app.patterns.versions(db, selected_id)[1]
                        self._json(HTTPStatus.OK, status)
                    elif parsed.path == "/api/background":
                        self._json(HTTPStatus.OK, application.background.snapshot())
                    elif parsed.path == "/api/settings/unrated":
                        self._json(HTTPStatus.OK, {
                            "unrated": "visible" if multimodel_insights.unrated_visible else "private"})
                    elif parsed.path == "/api/transfers/targets":
                        self._json(HTTPStatus.OK, self.app.transfer_targets())
                    elif parsed.path in ("/api/transfers/history", "/api/transfers/pending"):
                        with closing(self.app.store.connect_readonly()) as db:
                            source_id = self.app.store.source_id(db)
                        if parsed.path.endswith("/history"):
                            self._json(HTTPStatus.OK, {"items": self.app.transfers.history(source_id)})
                        else:
                            template_id = query.get("templateId", [None])[0]
                            self._json(HTTPStatus.OK, {"batch": self.app.transfer_pending(
                                source_id, int(template_id) if template_id is not None else None,
                            )})
                    elif transfer_match := re.fullmatch(r"/api/transfers/([a-f0-9]{32})", parsed.path):
                        with closing(self.app.store.connect_readonly()) as db:
                            source_id = self.app.store.source_id(db)
                        self._json(HTTPStatus.OK, self.app.transfer_status(source_id, transfer_match[1]))
                    elif parsed.path == "/api/history/recent":
                        self._json(HTTPStatus.OK, self.app.store.recent_operation_history(
                            raw_query.get("kind", ["all"])[0], int(raw_query.get("limit", ["50"])[0]),
                        ))
                    elif parsed.path == "/api/config":
                        self._json(HTTPStatus.OK, {
                            "taxonomy": self.app.store.taxonomy,
                            "library": self.app.library_name,
                            "scopeCapabilities": {
                                "libraryMaintenance": not scope,
                                "personClustering": not scope, "subScope": scope,
                            },
                            "albums": self.app.current_albums(),
                            "tasks": (self.app.tasks.task_catalog() if v2_rating else
                                      [task for task in self.app.tasks.specs() if task["name"] not in TOOLS]),
                            "organization": {
                                "categories": [
                                    {"key": key, "label": catalog.MAIN_CATEGORY_LABELS[key]}
                                    for key in catalog.MAIN_CATEGORIES
                                ],
                                "statuses": [
                                    {"key": key, "label": catalog.ORGANIZATION_STATUS_LABELS[key]}
                                    for key in catalog.ORGANIZATION_STATUSES
                                ],
                                "classifications": [
                                    {"key": key, "label": catalog.CLASSIFICATION_SCOPE_LABELS[key]}
                                    for key in catalog.CLASSIFICATION_SCOPES
                                ],
                            },
                            "specializedModels": [
                                {key: model[key] for key in ("key", "id", "revision", "label", "installed")}
                                for model in application.tasks.specialized_models.values()
                            ],
                        })
                    elif parsed.path == "/api/patterns":
                        with closing(self.app.store.connect_readonly()) as db:
                            templates = self.app.patterns.list(db, self.app.store.source_id(db))
                        self._json(HTTPStatus.OK, {"templates": templates})
                    elif parsed.path == "/api/patterns/version":
                        self._json(HTTPStatus.OK, {"version": self.app.pattern_version()})
                    elif diagnosis := re.fullmatch(r"/api/patterns/([0-9]+)/diagnosis", parsed.path):
                        if space != "safe":
                            raise ValueError("请在安全分级中检查例图")
                        with closing(self.app.store.connect_readonly()) as db:
                            source_id = self.app.store.find_source_id(db)
                            self._json(HTTPStatus.OK, self.app.patterns.diagnose(db, source_id, int(diagnosis[1])))
                    elif score_match := re.fullmatch(r"/api/patterns/([0-9]+)/scores", parsed.path):
                        floor = threshold_value(query.get("floor", [DEFAULT_SCORE_FLOOR])[0])
                        self._json(HTTPStatus.OK, self.app.pattern_scores(int(score_match[1]), space, floor,
                                                                         query.get("defaults") == ["1"]))
                    elif parsed.path == "/api/patterns/candidates":
                        limit = min(120, max(1, int(query.get("limit", ["24"])[0])))
                        offset = max(0, int(query.get("offset", ["0"])[0]))
                        with closing(self.app.store.connect_readonly()) as db:
                            shas = self.app.patterns.candidates(db, self.app.store.source_id(db), space, query.get("search", [""])[0][:512], offset, limit + 1)
                        self._json(HTTPStatus.OK, {"items": self.app.pattern_cards([(sha, 1) for sha in shas[:limit]], space),
                                                  "more": len(shas) > limit})
                    elif group_view := re.fullmatch(r"/api/patterns/([0-9]+)/(unclaimed|suggestions)", parsed.path):
                        limit = min(120, max(1, int(query.get("limit", ["120"])[0])))
                        offset = max(0, int(query.get("offset", ["0"])[0]))
                        self._json(HTTPStatus.OK, self.app.pattern_group(
                            int(group_view[1]), group_view[2], space, offset, limit))
                    elif sample_thumb := re.fullmatch(r"/api/patterns/([0-9]+)/samples/([a-f0-9]{64})[.]jpg", parsed.path):
                        thumbnail = self.app.pattern_sample_thumbnail(int(sample_thumb[1]), sample_thumb[2], space)
                        self._bytes(HTTPStatus.OK, thumbnail.read_bytes(), "image/jpeg",
                                    cache_control="no-store", Vary="X-Review-Token")
                    elif sample_match := re.fullmatch(r"/api/patterns/([0-9]+)/samples", parsed.path):
                        self._json(HTTPStatus.OK, {"items": self.app.pattern_samples(int(sample_match[1]), space)})
                    elif pattern_match := re.fullmatch(r"/api/patterns/([0-9]+)/matches", parsed.path):
                        matches, anchors = self.app.pattern_matches(int(pattern_match[1]),
                            query.get("threshold", [None])[0], space)
                        if query.get("shaOnly") == ["1"]:
                            self._json(HTTPStatus.OK, {"sha256s": [sha for sha, _ in matches]})
                        else:
                            limit = min(120, max(1, int(query.get("limit", ["48"])[0])))
                            offset = max(0, int(query.get("offset", ["0"])[0]))
                            self._json(HTTPStatus.OK, {"total": len(matches), "anchors": anchors,
                                "items": self.app.pattern_cards(matches[offset:offset + limit], space)})
                    elif parsed.path == "/api/stats":
                        self._json(HTTPStatus.OK, self.app.store.stats(space))
                    elif parsed.path == "/api/overview":
                        self._json(HTTPStatus.OK, self.app.store.overview(space))
                    elif parsed.path == "/api/queues":
                        self._json(HTTPStatus.OK, self.app.store.queue_overview(space))
                    elif parsed.path == "/api/review/batch-suggestions":
                        filters = parse_qs(parsed.query, keep_blank_values=True)
                        self._json(HTTPStatus.OK, self.app.store.batch_suggestions(
                            filters.get("queue", ["open"])[0],
                            filters.get("category", [None])[0],
                            int(filters.get("limit", ["60"])[0]),
                            int(filters.get("offset", ["0"])[0]),
                            space=space, extended_queues=v2_rating,
                        ))
                    elif parsed.path == "/api/gallery/facets":
                        self._json(HTTPStatus.OK, self.app.store.list_places(space, visual_rating=True, filters_only=True))
                    elif parsed.path in {"/api/albums", "/api/organization/counts", "/api/events", "/api/places"}:
                        def load_section():
                            store = self.app.store
                            if parsed.path == "/api/events":
                                data = store.list_events(space, visual_rating=v2_rating)
                            elif parsed.path == "/api/places":
                                data = store.list_places(space, visual_rating=v2_rating)
                            else:
                                data = store.organization_counts(
                                    (query.get("scope") or ["all"])[0],
                                    (query.get("classification") or [""])[0].strip(),
                                    space=space, visual_rating=v2_rating, patterns=self.app.patterns,
                                )
                            return store.protect_v2_covers(data) if v2_rating else data

                        self._json(HTTPStatus.OK, cached_album(load_section) if v2_rating else load_section())
                    elif parsed.path == "/api/organization":
                        self._json(HTTPStatus.OK, self.app.store.list_organization(
                            (query.get("scope") or ["all"])[0],
                            (query.get("status") or [""])[0].strip(),
                            (query.get("category") or [""])[0].strip(),
                            (query.get("search") or [""])[0].strip(),
                            (query.get("sort") or ["recent"])[0],
                            int((query.get("limit") or ["60"])[0]),
                            int((query.get("offset") or ["0"])[0]),
                            (query.get("classification") or [""])[0].strip(),
                            (query.get("hideUnanalyzed") or ["0"])[0] == "1",
                            (query.get("dateSource") or ["metadata"])[0].strip(),
                            (query.get("dateYear") or [""])[0].strip(),
                            (query.get("dateMonth") or [""])[0].strip(),
                            (query.get("dateDay") or [""])[0].strip(),
                            (query.get("dateUnknown") or ["0"])[0] == "1",
                            space=space,
                        ))
                    elif parsed.path == "/api/timings":
                        self._json(HTTPStatus.OK, self.app.tasks.timings.snapshot())
                    elif parsed.path == "/api/failures":
                        self._json(HTTPStatus.OK, self.app.store.failure_report(
                            (query.get("checkFiles") or ["0"])[0] == "1",
                        ))
                    elif parsed.path == "/api/evidence-facets":
                        self._json(HTTPStatus.OK, self.app.store.evidence_facets())
                    elif parsed.path == "/api/semantic-status":
                        self._json(HTTPStatus.OK, self.app.semantic_status())
                    elif parsed.path == "/api/semantic-search":
                        if raw_query.get("searchMode") == ["semantic"]:
                            self._json(HTTPStatus.OK, self.app.browse_gallery(raw_query, space=space))
                        else:
                            self._json(HTTPStatus.OK, self.app.semantic_search(
                                (query.get("q") or [""])[0].strip(),
                                int((query.get("limit") or ["60"])[0]),
                                float((query.get("minScore") or ["0.05"])[0]),
                                category=(query.get("category") or query.get("contentType") or [""])[0].strip(),
                                year=(query.get("year") or [""])[0].strip(),
                                has_note=(query.get("hasNote") or [""])[0].strip().lower() in {"1", "true"},
                                privacy=(query.get("privacy") or [""])[0].strip(),
                                person_id=(query.get("personId") or [""])[0].strip(),
                                space=space,
                            ))
                    elif parsed.path == "/api/smart-collections":
                        self._json(HTTPStatus.OK, self.app.store.list_smart_collections())
                    elif parsed.path == "/api/smart-collections/covers":
                        ids = [int(i) for i in query.get("ids", [""])[0].split(",") if i]
                        self._json(HTTPStatus.OK, self.app.collection_covers(ids, cached_only=query.get("cached") == ["1"]))
                    elif re.fullmatch(r"/api/smart-collections/[0-9]+/cover", parsed.path):
                        cid = int(parsed.path.split("/")[3])
                        cover = self.app.collection_covers([cid]).get(cid)
                        if cover is None:
                            self._error(HTTPStatus.NOT_FOUND, "找不到这个主题")
                        else:
                            self._json(HTTPStatus.OK, cover)
                    elif re.fullmatch(r"/api/smart-collections/[0-9]+/items", parsed.path):
                        multimodel_insights.validate_space(space)
                        collection = self.app.store.get_smart_collection(parsed.path.split("/")[3])
                        if collection is None:
                            self._error(HTTPStatus.NOT_FOUND, "找不到这个主题")
                        else:
                            result = self.app.browse_gallery({
                                "collectionId": [str(collection["id"])], "classification": ["all"],
                                "limit": query.get("limit", ["60"])
                            }, space=space)
                            self._json(HTTPStatus.OK, dict(result, collection=collection))
                    elif parsed.path == "/api/spectrum":
                        self._json(HTTPStatus.OK, self.app.store.list_spectrum(raw_query))
                    elif parsed.path == "/api/gallery":
                        self._json(HTTPStatus.OK, self.app.browse_gallery(raw_query, space=space))
                    elif parsed.path == "/api/people":
                        result = self.app.store.list_people(
                            space, active_only=v2_rating,
                            include_illustrated=raw_query.get("includeIllustrated", [""])[0] == "1",
                        )
                        self._json(HTTPStatus.OK, self.app.store.protect_v2_covers(result) if v2_rating else result)
                    elif parsed.path == "/api/gallery/overview":
                        def overview():
                            return self.app.gallery_overview(raw_query, space=space)
                        if raw_query.get("collectionId") and not raw_query.get("search"):
                            result = cached_album(overview)
                        else:
                            result = overview()
                        self._json(HTTPStatus.OK, result)
                    elif sheet_match := re.fullmatch(r"/api/overview/(square|wide)/(s)/([0-9]{1,5})[.]jpg", parsed.path):
                        sheet = self.app.overview_sheet(sheet_match[1], sheet_match[2], int(sheet_match[3]), space=space)
                        self._bytes(HTTPStatus.OK, sheet, "image/jpeg",
                                    cache_control="private, no-store", Vary="X-Review-Token")
                    elif parsed.path in {"/api/dates", "/api/gallery/dates"}:
                        result = self.app.browse_gallery(raw_query, space=space, dates=True)
                        self._json(HTTPStatus.OK, self.app.store.protect_v2_covers(result) if v2_rating else result)
                    elif parsed.path == "/api/duplicates":
                        mode = (query.get("mode") or ["phash"])[0]
                        limit = int((query.get("limit") or ["50"])[0])
                        offset = int((query.get("offset") or ["0"])[0])
                        if mode == "semantic":
                            duplicates = self.app.store.list_semantic_duplicates(
                                limit, offset, min_similarity=(query.get("minSimilarity") or ["0.94"])[0],
                                space=space if v2_rating else raw_query.get("space", ["sfw"])[0] or "sfw",
                            )
                        elif mode == "phash":
                            duplicates = self.app.store.list_duplicates(
                                int((query.get("maxDistance") or ["6"])[0]), limit, offset, space=space,
                            )
                        else:
                            raise ValueError("未知比对方式")
                        self._json(HTTPStatus.OK, self.app.store.protect_v2_duplicates(duplicates) if v2_rating else duplicates)
                    elif parsed.path == "/api/storage":
                        if space != "safe":
                            raise ValueError("请在安全分级中查看空间统计")
                        self._json(HTTPStatus.OK, self.app.store.safe_storage())
                    elif parsed.path == "/api/insights":
                        self._json(HTTPStatus.OK, self.app.store.insights(space))
                    elif parsed.path == "/api/similar":
                        similar = self.app.store.list_similar(
                            (query.get("sha256") or [""])[0].strip(),
                            (query.get("album") or [""])[0].strip(),
                            (query.get("classification") or ["all"])[0].strip(),
                            (query.get("hideUnanalyzed") or ["0"])[0] == "1",
                            int((query.get("maxDistance") or ["6"])[0]),
                            int((query.get("limit") or ["12"])[0]),
                            int((query.get("offset") or ["0"])[0]),
                            space=space,
                        )
                        if v2_rating:
                            self.app.store.protect_v2_duplicates({"groups": [{"items": similar.get("candidates", [])}]})
                        self._json(HTTPStatus.OK, similar)
                    elif parsed.path == "/api/memory-notes":
                        sha256 = (query.get("sha256") or [""])[0]
                        self._json(HTTPStatus.OK, {
                            "note": self.app.store.get_memory_note(sha256),
                        })
                    elif hq_match := re.fullmatch(r"/api/preview/([0-9a-f]{64})", parsed.path):
                        sha256 = hq_match.group(1)
                        if query.get("tier", ["hq"]) != ["hq"]:
                            raise ValueError("未知预览档位")
                        if not self.app.store.preview_in_scope(sha256, space):
                            self._error(HTTPStatus.NOT_FOUND, "当前空间中找不到这张图片")
                        else:
                            cached = hq_cache.hq_cache_path(sha256, self.app.hq_cache_root)
                            hit = self.app._valid_jpeg(cached)
                            preview = cached if hit else self.app.thumbnail_root / f"{sha256}.jpg"
                            if not hit and not self.app._valid_jpeg(preview):
                                self._error(HTTPStatus.NOT_FOUND, "暂无已缓存的预览")
                            else:
                                self._bytes(
                                    HTTPStatus.OK, preview.read_bytes(), "image/jpeg",
                                    cache_control="private, no-store",
                                    Vary="X-Review-Token", **{"X-Preview-Source": "hq-cache" if hit else "thumbnail"},
                                )
                    elif preview_match := re.fullmatch(r"/api/items/([0-9a-f]{64})/review-preview", parsed.path):
                        from io import BytesIO
                        from PIL import Image

                        original, _mime = self.app.original_image(preview_match.group(1))
                        with Image.open(original) as source:
                            preview = visible_pixels(source)
                            preview.thumbnail((1600, 1600))
                            data = BytesIO()
                            preview.save(data, format="JPEG", quality=88)
                        self._bytes(HTTPStatus.OK, data.getvalue(), "image/jpeg", cache_control="private, no-store")
                    elif evidence_match := re.fullmatch(r"/api/items/([0-9a-f]{64})/(ocr-snippets|exif)", parsed.path):
                        sha256, evidence = evidence_match.groups()
                        try:
                            self.app.store.get_gallery_item(sha256, space)
                        except FileNotFoundError:
                            self._error(HTTPStatus.NOT_FOUND, "当前空间中找不到这张图片")
                        else:
                            if evidence == "ocr-snippets":
                                payload = {"lines": self.app.store.ocr_snippets(sha256)}
                            else:
                                shield = query.get("shield") == ["1"]
                                include_gps = not shield and query.get("includeGps") == ["1"]
                                capture = query.get("capture") == ["1"]
                                tags = self.app.store.original_exif(sha256, include_gps=include_gps, capture=capture)
                                if shield:
                                    # ICC profile descriptions can contain arbitrary text.
                                    profile = tags.get("ColorProfile", "").lower()
                                    tags = {k: v for k, v in tags.items() if k in SHIELDED_EXIF}
                                    for name in ("Display P3", "DCI-P3", "Adobe RGB", "sRGB"):
                                        if name.lower() in profile:
                                            tags["ColorProfile"] = name
                                            break
                                payload = {"tags": tags}
                            self._json(HTTPStatus.OK, payload)
                    elif visual_match := re.fullmatch(r"/api/items/([0-9a-f]{64})/visual-similar", parsed.path):
                        self._json(HTTPStatus.OK, self.app.visual_similar(
                            visual_match.group(1), int((query.get("limit") or ["24"])[0]),
                            space=space,
                        ))
                    elif parsed.path.startswith("/api/items/") and parsed.path.count("/") == 3:
                        sha256 = unquote(parsed.path[len("/api/items/"):])
                        try:
                            item = self.app.store.get_gallery_item(
                                sha256, space, v2_detail=query.get("detail") == ["1"],
                            )
                        except FileNotFoundError:
                            self._error(HTTPStatus.NOT_FOUND, "当前空间中找不到这张图片")
                        else:
                            self._json(HTTPStatus.OK, item)
                    elif parsed.path == "/api/rating-compare":
                        self._json(HTTPStatus.OK, self.app.store.rating_compare(
                            query["models"][0].split(","), query.get("rule", ["any"])[0],
                        ))
                    elif parsed.path == "/api/items":
                        votes = query["votes"][0].split(",") if "votes" in query else None
                        self._json(HTTPStatus.OK, self.app.store.list_items(
                            (query.get("queue") or ["catalog" if votes else "open"])[0],
                            int((query.get("limit") or ["50"])[0]),
                            int((query.get("offset") or ["0"])[0]),
                            (query.get("search") or [""])[0].strip(),
                            (query.get("crossFilter") or [""])[0].strip(),
                            space=space, privacy=(query.get("privacy") or [""])[0].strip(),
                            votes=votes, pattern=query.get("pattern", [""])[0],
                        ))
                    elif parsed.path.startswith("/faces/") and parsed.path.endswith(".jpg"):
                        rel = unquote(parsed.path[len("/faces/"):])
                        if not re.fullmatch(r"[0-9a-f]{2}/[0-9a-f]{64}_\d+\.jpg", rel):
                            self._json(HTTPStatus.BAD_REQUEST, {"error": "无效的人脸缩略图路径"})
                            return
                        if not self.app.store.preview_in_scope(rel.split("/")[1][:64], space):
                            raise FileNotFoundError("当前图库中找不到这张图片")
                        face_file = (application.face_root / rel).resolve()
                        face_root = application.face_root.resolve()
                        if not face_file.is_relative_to(face_root) or not face_file.is_file():
                            self._json(HTTPStatus.NOT_FOUND, {"error": "人脸缩略图不存在"})
                            return
                        self._bytes(
                            HTTPStatus.OK, face_file.read_bytes(), "image/jpeg",
                            cache_control="private, no-store",
                            Vary="X-Review-Token",
                        )
                    elif parsed.path.startswith("/thumb/") and parsed.path.endswith(".jpg"):
                        sha256 = unquote(parsed.path[len("/thumb/"):-4])
                        if not SHA256_RE.fullmatch(sha256):
                            raise ValueError("无效的缩略图标识")
                        if not self.app.store.preview_in_scope(sha256, space):
                            raise FileNotFoundError("当前图库中找不到这张图片")
                        refresh = (query.get("refresh") or ["0"])[0] == "1"
                        thumbnail = self.app.ensure_thumbnail(sha256, refresh)
                        self._bytes(
                            HTTPStatus.OK, thumbnail.read_bytes(), "image/jpeg",
                            cache_control="private, no-store",
                            Vary="X-Review-Token",
                        )
                    elif parsed.path.startswith("/sanitized/"):
                        sha256 = unquote(parsed.path[len("/sanitized/"):])
                        if not SHA256_RE.fullmatch(sha256):
                            raise ValueError("无效的图片标识")
                        if v2_rating and not self.app.store.preview_in_scope(sha256, space):
                            return self._error(HTTPStatus.NOT_FOUND, "当前范围中找不到这张图片")
                        fmt = (query.get("format") or ["png"])[0].strip().lower()
                        download = (query.get("download") or ["0"])[0] == "1"
                        payload, mime, filename = self.app.sanitized_image(
                            sha256, fmt, clipboard=query.get("clipboard") == ["1"],
                        )
                        extra_headers: dict[str, str] = {"Vary": "X-Review-Token"}
                        if download:
                            extra_headers["Content-Disposition"] = f'attachment; filename="{filename}"'
                        self._bytes(
                            HTTPStatus.OK, payload, mime,
                            cache_control="no-store",
                            **extra_headers,
                        )
                    elif parsed.path.startswith("/original/"):
                        sha256 = unquote(parsed.path[len("/original/"):])
                        if not SHA256_RE.fullmatch(sha256):
                            raise ValueError("无效的原图标识")
                        if v2_rating and not self.app.store.preview_in_scope(sha256, space):
                            return self._error(HTTPStatus.NOT_FOUND, "当前范围中找不到这张图片")
                        original, content_type = self.app.original_image(
                            sha256, (query.get("refresh") or ["0"])[0] == "1"
                        )
                        self._original_file(original, content_type)
                    elif parsed.path == "/api/detail-cache":
                        self._json(HTTPStatus.OK, application.detail_cache.summary())
                    elif parsed.path == "/api/storage-usage":
                        self._json(HTTPStatus.OK, storage_usage(self.app))
                    elif parsed.path == "/api/jobs":
                        self._json(HTTPStatus.OK, self.app.jobs_view(include_raw=query.get("raw") == ["1"]))
                    elif parsed.path == "/api/jobs/queue":
                        self._json(HTTPStatus.OK, {"queue": self.app.tasks.jobs_snapshot()["queue"]})
                    elif parsed.path == "/api/jobs/current":
                        self._json(HTTPStatus.OK, self.app._task_results([self.app.tasks.snapshot()])[0])
                    elif parsed.path == "/api/jobs/history":
                        self._json(HTTPStatus.OK, {"version": 1, "entries": self.app.jobs_view()["history"]})
                    elif job_log := re.fullmatch(r"/api/jobs/history/([0-9a-f]{32})/log", parsed.path):
                        self._json(HTTPStatus.OK, {"log": self.app.job_log(job_log[1], (query.get("legacySourceId") or [None])[0])})
                    elif parsed.path == "/api/preflight":
                        include_plan = (query.get("plan") or [""])[0] == "1"
                        fields = (
                            "modelKey", "gpuLimit", "limit", "album", "scope", "classification", "extension",
                            "orientationMode", "ocrSelection", "inputQuality", "mediaMode", "disputeMode",
                            "sourceTier", "processedWidth", "manifestPaths", "verifyContent",
                        ) if include_plan else ("modelKey", "gpuLimit")
                        self._json(HTTPStatus.OK, self.app.preflight.check(
                            (query.get("task") or [""])[0],
                            {key: query[key][0] for key in fields if key in query},
                            include_plan=include_plan,
                            refresh=include_plan and (query.get("refresh") or [""])[0] == "1",
                        ))
                    else:
                        self._error(HTTPStatus.NOT_FOUND, "接口不存在")
                except (ValueError, FileNotFoundError) as error:
                    self._error(HTTPStatus.BAD_REQUEST, str(error))
                except ConnectionError:
                    return
                except Exception:
                    self._error(HTTPStatus.INTERNAL_SERVER_ERROR, "本地复核操作失败")

            def do_POST(self) -> None:
                parsed = urlparse(self.path)
                if parsed.path != "/api/shutdown":
                    self._post()
                    return
                if not self._authorized(parse_qs(parsed.query, keep_blank_values=True)):
                    self._error(HTTPStatus.FORBIDDEN, "本地复核令牌无效")
                    return
                with lifecycle:
                    if not application.stopping.is_set():
                        application.stopping.set()
                        threading.Thread(target=drain, name="shutdown-drain", daemon=True).start()
                self._json(HTTPStatus.OK, {"status": "stopping"})

            @tracked_write
            def _post(self) -> None:
                parsed = urlparse(self.path)
                query = parse_qs(parsed.query, keep_blank_values=True)
                self._parsed_body = None
                if not self._authorized(query):
                    self._error(HTTPStatus.FORBIDDEN, "本地复核令牌无效")
                    return
                try:
                    if parsed.path == "/api/detail-cache":
                        body = self._body()
                        cache = application.detail_cache
                        if body.get("action") == "cold":
                            freed = cache.sweep(cold=True)
                        elif body.get("action") == "limit" and "limitMiB" in body:
                            freed = cache.sweep(limit=body["limitMiB"])
                        else:
                            raise ValueError("请选择缓存操作")
                        self._json(HTTPStatus.OK, dict(cache.summary(), freedBytes=freed))
                        return
                    if parsed.path == "/api/plugins/active":
                        body = self._body()
                        self._json(HTTPStatus.OK, application.set_plugin_selection(body.get("capability"), body.get("ids")))
                        return
                    selected = self._library_id(query)
                    scope = self._scope(query, self._body())
                    self.app = application.for_library(selected, scope, records_only=parsed.path in {
                        "/api/jobs/current/cancel", "/api/jobs/cancel",
                    })
                    scope = self.app.sub_scope
                    if parsed.path in {"/api/inspect/image", "/api/inspect/sheet"}:
                        try:
                            pixels = self.app.inspect_images(self._body(), sheet=parsed.path.endswith("/sheet"))
                        except OSError:
                            self._error(HTTPStatus.NOT_FOUND, "当前安全范围内无法读取所选图片")
                            return
                        self._bytes(HTTPStatus.OK, pixels, "image/jpeg", cache_control="private, no-store")
                        return
                    if parsed.path == "/api/overview/pack":
                        space = multimodel_insights.rating_space(query.get("rating", ["safe"])[0])
                        self._bytes(HTTPStatus.OK, self.app.overview_pack(self._body(), space=space),
                                    "application/octet-stream", cache_control="no-store")
                        return
                    if parsed.path == "/api/patterns/cards":
                        body = self._body()
                        shas = selected_hashes(body)
                        if len(shas) > 120:
                            raise ValueError("每次最多加载 120 张图片")
                        space = multimodel_insights.rating_space(query.get("rating", ["safe"])[0])
                        self._json(HTTPStatus.OK, {"items": self.app.pattern_cards([(sha, None) for sha in shas], space)})
                        return
                    if parsed.path == "/api/transfers/preview":
                        space = multimodel_insights.rating_space(query.get("rating", ["safe"])[0])
                        self._json(HTTPStatus.CREATED, self.app.transfer_preview(self._body(), space))
                        return
                    if transfer_match := re.fullmatch(r"/api/transfers/([a-f0-9]{32})/(run|stop|revert)", parsed.path):
                        with closing(self.app.store.connect_readonly()) as db:
                            source_id = self.app.store.source_id(db)
                        self._json(HTTPStatus.ACCEPTED, self.app.transfer_control(
                            source_id, transfer_match[1], transfer_match[2], self._body(),
                        ))
                        return
                    if parsed.path == "/api/libraries":
                        if scope:
                            raise ValueError("请在图库总览维护图库")
                        body = self._body()
                        activate = body.get("activate", True)
                        if type(activate) is not bool:
                            raise ValueError("切换选项必须为布尔值")
                        with application.library_lock:
                            source_id, registered_scope = application.libraries.register(
                                body.get("path"), body.get("name"), application.trash.root(),
                                independent=body.get("independent") is True,
                            )
                            if activate:
                                application.select_library(source_id)
                        self._json(HTTPStatus.CREATED, {"id": source_id, "subScope": registered_scope, "active": activate})
                        return
                    if library_match := re.fullmatch(r"/api/libraries/([0-9]+)", parsed.path):
                        if scope:
                            raise ValueError("请在图库总览维护图库")
                        self._json(HTTPStatus.OK, application.maintain_library(int(library_match[1]), self._body()))
                        return
                    if parsed.path == "/api/patterns/from-selection":
                        body = self._body()
                        space = multimodel_insights.rating_space(query.get("rating", ["safe"])[0])
                        with closing(self.app.store.connect()) as db:
                            template = self.app.patterns.from_selection(
                                db, self.app.store.source_id(db), body.get("name", ""), selected_hashes(body),
                                scope, space, body.get("shield") is not False, parent=body.get("parentId"))
                        self._json(HTTPStatus.OK, template)
                        return
                    if batch := re.fullmatch(r"/api/patterns/([0-9]+)/sample-batch", parsed.path):
                        body = self._body()
                        space = multimodel_insights.rating_space(query.get("rating", ["safe"])[0])
                        with closing(self.app.store.connect()) as db:
                            template = self.app.patterns.label_batch(
                                db, self.app.store.source_id(db), int(batch[1]), selected_hashes(body),
                                body.get("label"), scope, space, body.get("shield") is not False, body.get("undoVersion"))
                        self._json(HTTPStatus.OK, template)
                        return
                    if pattern_action := re.fullmatch(
                        r"/api/patterns/([0-9]+)/(move|prune-plan|prune|prune-restore)", parsed.path,
                    ):
                        self._json(HTTPStatus.OK, self.app.pattern_action(
                            int(pattern_action[1]), pattern_action[2], self._body()))
                        return
                    if pattern_match := re.fullmatch(r"/api/patterns(?:/([0-9]+))?", parsed.path):
                        template_id = int(pattern_match[1]) if pattern_match[1] is not None else None
                        with closing(self.app.store.connect()) as db:
                            template = self.app.patterns.save(db, self.app.store.source_id(db),
                                                              template_id, self._body())
                        self._json(HTTPStatus.CREATED if template_id is None else HTTPStatus.OK, template)
                        return
                    if parsed.path == "/api/libraries/active":
                        body_id = self._body().get("sourceId")
                        requested_scope = self._scope(query, self._body())
                        self._json(HTTPStatus.OK, application.select_library(body_id, requested_scope))
                        return
                    if parsed.path == "/api/settings/unrated":
                        self._json(HTTPStatus.OK, application.set_unrated(self._body().get("unrated")))
                        return
                    if parsed.path == "/api/organize":
                        body = self._body()
                        self._json(HTTPStatus.OK, application.organizer.configure(body.get("key"), body.get("enabled")))
                        return
                    if parsed.path == "/api/background":
                        enabled = self._body().get("enabled")
                        if not isinstance(enabled, bool):
                            raise ValueError("请说明开或关")
                        self._json(HTTPStatus.OK, application.background.set_enabled(enabled))
                        return
                    if parsed.path == "/api/settings/trash":
                        if scope:
                            raise ValueError("请在图库总览设置项目回收站")
                        with application.library_lock:
                            path = application.trash.configure(self._body().get("path"))
                        self._json(HTTPStatus.OK, {"path": path})
                        return
                    if parsed.path in {"/api/trash/move", "/api/trash/move-single", "/api/trash/restore", "/api/trash/empty",
                                       "/api/trash/retry", "/api/assets/purge-db"}:
                        self._json(HTTPStatus.OK, self.app.asset_maintenance(parsed.path, self._body()))
                        return
                    reveal = re.fullmatch(r"/api/items/([0-9a-f]{64})/reveal-in-explorer", parsed.path)
                    if reveal:
                        try:
                            path = self.app.store.source_path(reveal.group(1))
                        except FileNotFoundError:
                            self._error(HTTPStatus.NOT_FOUND, "图片文件不存在")
                            return
                        result = {"opened": True}
                        if sys.platform == "darwin":
                            command = ["open", "-R", str(path)]
                        else:
                            windows_path = _linux_to_windows_path(path)
                            command = ["explorer.exe", f"/select,{windows_path}"]
                            result["windowsPath"] = windows_path
                        try:
                            self.app.explorer_launcher(command)
                        except OSError:
                            self._error(HTTPStatus.SERVICE_UNAVAILABLE, "无法显示图片所在位置")
                            return
                        self._json(HTTPStatus.OK, result)
                        return
                    match = re.fullmatch(r"/api/items/([0-9a-f]{64})/decision", parsed.path)
                    if match:
                        body = self._body()
                        result = self.app.store.save_decision(
                            match.group(1), str(body.get("action", "")), body.get("standard"), body.get("note")
                        )
                        self._json(HTTPStatus.OK, result)
                    elif parsed.path == "/api/review/fast-confirm":
                        self._json(HTTPStatus.OK, self.app.store.fast_confirm(self._body()))
                    elif re.fullmatch(r"/api/smart-collections/[0-9]+/corrections", parsed.path):
                        self._json(HTTPStatus.OK, self.app.store.correct_collection(int(parsed.path.split("/")[3]), self._body()))
                    elif parsed.path == "/api/smart-collections":
                        self._json(HTTPStatus.OK, self.app.store.save_smart_collection(self._body()))
                    elif parsed.path == "/api/memory-notes/clear":
                        body = self._body()
                        self._json(HTTPStatus.OK, self.app.store.clear_memory_note(
                            str(body.get("sha256", "")), body.get("revision"),
                        ))
                    elif parsed.path == "/api/memory-notes":
                        body = self._body()
                        self._json(HTTPStatus.OK, self.app.store.save_memory_note(
                            str(body.get("sha256", "")), body.get("note"),
                            body.get("revision"),
                        ))
                    elif parsed.path == "/api/artwork-decisions":
                        body = self._body()
                        self._json(HTTPStatus.OK, self.app.store.save_artwork_decisions(
                            body.get("sha256s"), str(body.get("action", ""))
                        ))
                    elif parsed.path == "/api/organization/decisions":
                        body = self._body()
                        self._json(HTTPStatus.OK, self.app.store.save_organization_decisions(
                            body.get("sha256s"), str(body.get("action", "")), body.get("category"),
                        ))
                    elif parsed.path == "/api/privacy-decisions":
                        self._save_privacy()
                    elif privacy_match := re.fullmatch(r"/api/items/([0-9a-f]{64})/privacy", parsed.path):
                        self._save_privacy(privacy_match.group(1))
                    elif parsed.path == "/api/review/undo":
                        self._json(HTTPStatus.OK, self.app.store.undo_review_operation(self._body()))
                    elif parsed.path == "/api/history/undo":
                        body = self._body()
                        scope = body.get("scope")
                        if scope not in ("privacy", "organization", "review"):
                            raise ValueError("未知操作类型")
                        self._json(HTTPStatus.OK, self.app.store.undo_last([body], scope, recent=True))
                    elif parsed.path == "/api/undo":
                        body = self._body()
                        self._json(HTTPStatus.OK, self.app.store.undo_last(
                            body.get("entries"), str(body.get("scope", ""))
                        ))
                    elif parsed.path in {"/api/folder-move/preview", "/api/folder-move/execute"}:
                        self._json(HTTPStatus.OK, self.app.folder_move(
                            self._body(), execute=parsed.path.endswith("/execute")))
                    elif parsed.path == "/api/output/plan":
                        body = self._body()
                        self._json(HTTPStatus.OK, self.app.plan_output(
                            str(body.get("target", "")), str(body.get("category", "")),
                            body.get("sha256s"), str(body.get("scope", "all")),
                            str(body.get("classification", "categorized")),
                            str(body.get("nsfwLevel", "")),
                            pattern_id=body.get("patternId"),
                            pattern_threshold=body.get("patternThreshold"), rating=body.get("rating", "all"),
                        ))
                    elif people_match := re.fullmatch(r"/api/people/([0-9]{1,18})/(pin|hide)", parsed.path):
                        try:
                            person = self.app.store.set_person_preference(
                                int(people_match.group(1)), people_match.group(2), self._body(),
                            )
                        except FileNotFoundError as error:
                            self._error(HTTPStatus.NOT_FOUND, str(error))
                        else:
                            self._json(HTTPStatus.OK, person)
                    elif people_match := re.fullmatch(r"/api/people/(\d+)/rename", parsed.path):
                        body = self._body()
                        self._json(HTTPStatus.OK, self.app.store.rename_person(
                            int(people_match.group(1)), str(body.get("name", "")),
                        ))
                    elif parsed.path == "/api/output/execute":
                        body = self._body()
                        self._json(HTTPStatus.OK, self.app.execute_output(
                            str(body.get("planId", "")),
                        ))
                    elif parsed.path in {"/api/jobs", "/api/jobs/queue"} or re.fullmatch(
                        r"/api/jobs/history/[0-9a-f]{32}/(?:replay|resume)", parsed.path
                    ):
                        body = self._body()
                        if parsed.path.startswith("/api/jobs/history/"):
                            task_name, task_parameters = self.app.tasks.history.replay(
                                parsed.path.split("/")[-2], target=self.app.tasks.resolve_target(), require_target=True,
                            )
                            if parsed.path.endswith("/resume"):
                                if task_name not in RESUME_PENDING_TASKS:
                                    raise ValueError("此任务没有按剩余缺项续跑的入口")
                                task_parameters["force"] = False
                            enqueue = True
                        else:
                            task_name = str(body.get("name", ""))
                            task_parameters = body.get("parameters", {})
                            enqueue = parsed.path == "/api/jobs/queue" or body.get("enqueue") is True
                        if not isinstance(task_parameters, dict):
                            raise ValueError("任务参数必须是对象")
                        preflight = self.app.preflight.check(task_name, task_parameters)
                        if scope and task_name not in SUB_SCOPE_TASKS:
                            raise ValueError("该任务须在图库总览运行")
                        if preflight["blocking"]:
                            fixes = "；".join(
                                item["fix"] for item in preflight["checks"]
                                if item.get("blocking") and item.get("fix")
                            )
                            raise ValueError(f"启动前预检未通过：{fixes or '缺少模型或运行环境'}")
                        self._json(HTTPStatus.ACCEPTED, self.app.tasks.start(
                            task_name, task_parameters, enqueue=enqueue,
                        ))
                    elif parsed.path == "/api/jobs/retry/preview":
                        body = self._body()
                        self._json(HTTPStatus.OK, self.app.retry_preview(
                            str(body.get("task", "")), body.get("parameters", {}),
                        ))
                    elif parsed.path == "/api/jobs/retry":
                        body = self._body()
                        self._json(HTTPStatus.ACCEPTED, self.app.start_retry(
                            str(body.get("task", "")), body.get("parameters", {}),
                            str(body.get("fingerprint", "")), bool(body.get("includeRisky", False)),
                        ))
                    elif parsed.path == "/api/jobs/current/cancel":
                        self._json(HTTPStatus.ACCEPTED, self.app.tasks.cancel())
                    else:
                        self._error(HTTPStatus.NOT_FOUND, "接口不存在")
                except (ValueError, FileNotFoundError) as error:
                    self._error(HTTPStatus.BAD_REQUEST, str(error))
                except Exception:
                    self._error(HTTPStatus.INTERNAL_SERVER_ERROR, "本地复核操作失败")

            @tracked_write
            def do_DELETE(self) -> None:
                parsed = urlparse(self.path)
                query = parse_qs(parsed.query, keep_blank_values=True)
                self._parsed_body = None
                if not self._authorized(query):
                    self._error(HTTPStatus.FORBIDDEN, "本地复核令牌无效")
                    return
                decision_match = re.fullmatch(r"/api/items/([0-9a-f]{64})/decision", parsed.path)
                collection_match = re.fullmatch(r"/api/smart-collections/([0-9]+)", parsed.path)
                queue_match = re.fullmatch(r"/api/jobs/queue(?:/([0-9a-f]{32}))?", parsed.path)
                try:
                    selected = self._library_id(query)
                    scope = self._scope(query, self._body())
                    self.app = application.for_library(selected, scope, records_only=bool(queue_match))
                    scope = self.app.sub_scope
                    if library_match := re.fullmatch(r"/api/libraries/([0-9]+)", parsed.path):
                        if scope:
                            raise ValueError("请在图库总览维护图库")
                        self._json(HTTPStatus.OK, application.maintain_library(int(library_match[1]),
                                                                             self._body(), delete=True))
                    elif pattern_match := re.fullmatch(r"/api/patterns/([0-9]+)", parsed.path):
                        with closing(self.app.store.connect()) as db, db:
                            db.execute("BEGIN IMMEDIATE")
                            used = db.execute("""WITH RECURSIVE branch(id) AS (
                                SELECT id FROM pattern_templates WHERE id=? AND source_id=?
                                UNION SELECT t.id FROM pattern_templates t JOIN branch ON t.parent_id=branch.id)
                                SELECT c.name FROM collection_terms r JOIN smart_collections c ON c.id=r.collection_id
                                WHERE r.template_id IN branch LIMIT 1""",
                                (int(pattern_match[1]), self.app.store.source_id(db))).fetchone()
                            if used:
                                raise ValueError("智能相册「" + used[0] + "」仍在使用这个条件，请先删除该智能相册")
                            deleted = db.execute("DELETE FROM pattern_templates WHERE id=? AND source_id=?",
                                                 (int(pattern_match[1]), self.app.store.source_id(db))).rowcount
                        self._json(HTTPStatus.OK, {"deleted": bool(deleted)})
                    elif queue_match:
                        self._json(HTTPStatus.OK, self.app.tasks.remove_queued(queue_match.group(1)))
                    elif decision_match:
                        self._json(HTTPStatus.OK, self.app.store.reopen(decision_match.group(1)))
                    elif collection_match:
                        self._json(HTTPStatus.OK, self.app.store.delete_smart_collection(collection_match.group(1)))
                    else:
                        self._error(HTTPStatus.NOT_FOUND, "接口不存在")
                except (ValueError, FileNotFoundError) as error:
                    self._error(HTTPStatus.BAD_REQUEST, str(error))
                except Exception:
                    self._error(HTTPStatus.INTERNAL_SERVER_ERROR, "本地复核操作失败")

        self.server = server_factory((self.host, self.port), Handler)
        try:
            if start_background_warmup:
                threading.Thread(target=self._warm_patterns, args=(startup_stop,), daemon=True).start()
            self.server.serve_forever(poll_interval=0.25)
        finally:
            startup_stop.set()
            with self.library_lock:
                self.organizer.plans.clear()
                self.organizer.running = None
            self.server.server_close()
            self.ocr_encoder.close()
            self.clipstral_encoder.close()
            self.album_cache.close()
