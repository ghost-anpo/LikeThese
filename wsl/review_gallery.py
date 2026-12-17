from __future__ import annotations

import hashlib
import json
import re
import threading
import catalog
import clipstral_index
import events_and_value
import overview_tiles
import multimodel_insights
import query_planner
import semantic_index
from contextlib import closing
from typing import Any
from library_scope import restrict
from pattern_templates import PatternTemplates
from review_common import SHA256_RE, pattern_conditions


class ReviewGallery:
    def collection_covers(self, ids: list[int], *, cached_only=False) -> dict[int, dict[str, str]]:
        entries = {e["id"]: e for e in self.store.list_smart_collections()["collections"]}
        ids = [cid for cid in dict.fromkeys(ids) if cid in entries]
        if not ids:
            return {}
        # Persist only candidate hashes. Recheck visibility even on a warm hit.
        root = self.store.database_path.parent / "collection-covers"
        with closing(self.store.connect_readonly()) as db:
            source = self.store.find_source_id(db)
            version = self.patterns.versions(db, source)
        changes = {cid: self.store.corrections(cid) for cid in ids}
        keys, candidates = {}, {}
        for cid in ids:
            entry = entries[cid]
            signature = (clipstral_index.MODEL_ID, self.store.source_identity, self.sub_scope, version[0],
                         version[2] if entry["patternMode"] else None, entry,
                         [sorted(group) for group in changes[cid]])
            keys[cid] = hashlib.sha256(json.dumps(signature, sort_keys=True).encode()).hexdigest()
            path = root / f"{cid}.json"
            try:
                cached = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(cached, dict) and cached.get("key") == keys[cid] and isinstance(cached.get("sha"), str):
                    candidates[cid] = cached["sha"]
            except (OSError, ValueError):
                pass
        visible = self.store.safe_cover_hashes(candidates.values()) if candidates else set()
        result = {cid: {"coverSha256": sha} for cid, sha in candidates.items() if sha in visible}
        missing = [cid for cid in ids if cid not in result]
        if cached_only or not missing:
            return result
        computed = self._compute_collection_covers(missing, entries, changes)
        visible = self.store.safe_cover_hashes(computed.values())
        for cid, sha in computed.items():
            result[cid] = {"coverSha256": sha if sha in visible else ""}
            if sha not in visible:
                continue
            try:
                catalog.write_json_atomic(root / f"{cid}.json", {"key": keys[cid], "sha": sha})
            except OSError:
                pass
        return result

    def _compute_collection_covers(self, ids, entries, changes):
        safe = self.store.safe_cover_hashes()
        result = {}
        model = clipstral_index.MODEL_ID
        queries = []
        vocabulary = None
        with closing(self.store.connect_readonly()) as db:
            source = self.store.find_source_id(db)
            for cid in ids:
                entry = entries[cid]
                added, removed = changes[cid]
                result[cid] = min(added & safe, default="")
                if result[cid] or not safe:
                    continue
                if entry["patternMode"]:
                    members = self.browse_gallery({"collectionId": [str(cid)], "classification": ["all"],
                                                   "overview": ["1"]}, space="safe")["sha256s"]
                    result[cid] = next((sha for sha in members if sha in safe), "")
                    continue
                if vocabulary is None:
                    vocabulary = query_planner.query_vocabulary(db, source)
                parsed = query_planner.parse_natural_query(entry["queryText"], db, source, vocabulary=vocabulary)
                if parsed["softQuery"] and not any(parsed["constraints"].values()):
                    queries.append((cid, parsed["softQuery"], entry["minScore"], removed))
            if queries:
                indexed = safe & semantic_index.searchable_asset_shas(db, source,
                    model_id=model, video_extensions=clipstral_index.VIDEO_EXTENSIONS, space="safe")
                if indexed:
                    vectors = []
                    for cid, text, floor, excluded in queries:
                        try:
                            vector = self.collection_vector(cid, text)
                        except (OSError, RuntimeError, ValueError, TimeoutError):
                            break
                        vectors.append((cid, vector, floor, excluded))
                    result.update(semantic_index.cover_matches(db, source, model, vectors, indexed))
        # Preserve structured queries and tag/note-only matches.
        for cid in ids:
            entry = entries[cid]
            if safe and not result[cid] and not entry["patternMode"]:
                matches = self.semantic_search(entry["queryText"], 1, entry["minScore"],
                    collection=True, space="safe", gallery_shas=safe - changes[cid][1])
                result[cid] = next((i["sha256"] for i in matches["items"]), "")
        return result

    def browse_gallery(self, query: dict[str, list[str]], *, space: str, dates: bool = False,
                       overview_patterns: PatternTemplates | None = None) -> dict[str, Any]:
        def value(key: str, default: str = "") -> str:
            return query.get(key, [default])[0].strip()

        filters = {
            name: value(key) for name, key in {
                "content_type": "contentType", "album": "album", "analysis_kind": "analysisKind",
                "evidence_tag": "evidenceTag", "artwork_presence": "artworkPresence",
                "manual_artwork": "manualArtwork", "date_year": "dateYear", "date_month": "dateMonth",
                "date_day": "dateDay", "color": "color", "location": "location", "camera": "camera",
                "judgment": "judgment", "has_gps": "hasGps", "source_app": "sourceApp", "nsfw_level": "nsfwLevel",
                "person_id": "personId", "cross_filter": "crossFilter", "media_kind": "mediaKind", "category": "albumCategory", "album_location": "albumLocation",
            }.items()
        }
        filters.update({
            name: value(key) == "1" for name, key in {
                "hide_unanalyzed": "hideUnanalyzed", "has_note": "hasNote", "conflict": "conflict",
                "date_unknown": "dateUnknown", "ocr_only": "ocrPrivacyOnly", "sort_ranked": "sortRanked", "omit_screenshots": "omitScreenshots",
            }.items()
        })
        if value("sourceApps"):
            apps = json.loads(value("sourceApps"))
            if (not isinstance(apps, list) or not apps or filters["source_app"]
                    or not all(isinstance(app, str) and app.strip() for app in apps)):
                raise ValueError("来源应用列表无效")
            filters["source_app"] = tuple(dict.fromkeys(apps))
        page_size = min(max(int(value("limit") or value("pageSize") or "60"), 1), 200)
        offset = int(value("offset") or "0")
        if not value("offset") and value("page"):
            offset = max(0, int(value("page")) - 1) * page_size
        search = value("search")
        collection = None
        if value("collectionId"):
            collection = self.store.get_smart_collection(value("collectionId"))
            if collection is None:
                raise ValueError("找不到这个主题")
        if collection:
            added, removed = self.store.corrections(collection["id"])
            if value("corrections") in ("include", "exclude"):
                filters["event_shas"] = sorted(added if value("corrections") == "include" else removed)
                collection = None
        saved = collection if collection and collection["patternMode"] else None
        if saved:
            collection = None
        search_semantic = bool(search and value("searchMode") == "semantic")
        semantic = bool(collection or search_semantic)
        if value("eventId"):
            with closing(self.store.connect_readonly()) as connection:
                source_id = self.store.find_source_id(connection)
                events = events_and_value.detect_trips_and_events(
                    connection, source_id, space=space, include_members=True,
                ) if source_id is not None else []
            event_members = next((event["sha256s"] for event in events
                                           if event["id"] == value("eventId")), [])
            filters["event_shas"] = list(set(event_members).intersection(filters.get("event_shas", event_members)))
        if saved:
            event_scope = filters.get("event_shas")
            with closing(self.store.connect_readonly()) as db:
                db.execute("BEGIN")
                terms = db.execute("""SELECT template_id,excluded,threshold FROM collection_terms
                    WHERE collection_id=? ORDER BY position""", (saved["id"],)).fetchall()
                positive = [(i, t) for i, neg, t in terms if not neg]
                if not positive:
                    raise ValueError("组合条件已失效")
                filters["event_shas"] = self.patterns.combined_shas(
                    db, self.store.source_id(db), self.sub_scope, positive, space, filters.get("event_shas"),
                    any_of=saved["patternMode"] == "any", exclude=[i for i, neg, _ in terms if neg])
            kind = saved["patternType"]
            if kind:
                required = {"media_kind": "video" if kind == "video" else "image"}
                if kind == "no-screenshot":
                    filters["omit_screenshots"] = True
                elif kind != "video":
                    required["content_type"] = kind
                if added:
                    # A manual addition overrides the saved type, never the current gallery filters.
                    required.setdefault("content_type", "")
                    auto = self.store.list_gallery(status="all", album="", search="", sort="taken_desc",
                        limit=1, offset=0, matching_shas=True,
                        event_shas=filters["event_shas"], space=space, classification="all",
                        omit_screenshots=kind == "no-screenshot", **required)["sha256s"]
                    filters["event_shas"] = list(auto)
                    filters["omit_screenshots"] = value("omitScreenshots") == "1"
                else:
                    for key, expected in required.items():
                        if filters[key] and filters[key] != expected:
                            filters["event_shas"] = []
                        filters[key] = expected
            if added or removed:
                extra = added if event_scope is None else added.intersection(event_scope)
                filters["event_shas"] = list((set(filters["event_shas"]) | extra) - removed)
        conditions, mode, excluded = pattern_conditions(value)
        if conditions:
            with closing(self.store.connect_readonly()) as db:
                db.execute("BEGIN")
                filters["event_shas"] = self.patterns.combined_shas(
                    db, self.store.source_id(db), self.sub_scope, conditions, space, filters.get("event_shas"),
                    any_of=mode == "any", exclude=excluded,
                )
        filters["focus_sha"] = value("focusSha")
        filters.update(
            status=value("status") or "all", search="" if search_semantic else search,
            analysis_status=value("analysisStatus") or "all",
            manual_privacy=value("privacy", value("manualPrivacy")),
            classification=value("classification") or ("all" if dates else "uncategorized"),
            date_source=value("dateSource") or "metadata", sort=value("sort") or "taken_desc",
            space=space,
        )
        within = value("withinDate")
        if within:
            match = re.fullmatch(r"(mtime|taken):([0-9]{4})(?:-([0-9]{2}))?|unknown", within)
            if not match:
                raise ValueError("日期范围无效")
            basis, year, month = match.groups()
            filters["within_dates"] = (("file-mtime" if basis == "mtime" else "metadata",
                                       year or "", month or "", "", within == "unknown"),)
        semantic_result: dict[str, Any] = {}
        if semantic:
            # Rank the same bounded set in all three views. Date navigation selects
            # from that ranking, so opening a month preserves the count on its cover.
            scope = {**filters, "date_year": "", "date_month": "", "date_day": "",
                     "date_unknown": False, "within_dates": ()}
            def membership():
                return self.store.list_gallery(limit=1, offset=0, matching_shas=True,
                                               overview_patterns=overview_patterns, **scope)

            if collection and not scope.get("event_shas") and overview_patterns:
                # Share the visibility-filtered set across albums only within the
                # same catalog revision, library, subfolder and complete filter set.
                key = ("collection-scope", self.active_library_id, self.sub_scope,
                       multimodel_insights.unrated_visible, json.dumps(scope, sort_keys=True))
                allowed = self.album_cache.get(key, membership)["sha256s"]
            else:
                allowed = membership()["sha256s"]
            if collection:
                semantic_result = self.semantic_search(
                    collection["queryText"], 200, collection["minScore"],
                    collection=True, space=space, gallery_shas=allowed,
                    collection_id=collection["id"], ids_only=bool(overview_patterns),
                )
                if added or removed:
                    overridden = removed | added
                    matches = [i for i in semantic_result["items"] if i["sha256"] not in overridden]
                    manual = sorted(added & allowed)
                    with closing(self.store.connect_readonly()) as db:
                        cards = self.store.semantic_cards(db, self.store.source_id(db),
                            [(sha, 1.0) for sha in manual], dict.fromkeys(manual, "手动收录"))
                    semantic_result = dict(semantic_result, items=cards + matches)
                if search_semantic and semantic_result["items"]:
                    semantic_result = self.semantic_search(
                        search, 200, 0.05, space=space,
                        gallery_shas={item["sha256"] for item in semantic_result["items"]},
                    )
            else:
                semantic_result = self.semantic_search(search, 200, 0.05, space=space, gallery_shas=allowed)
            filters["ranked"] = {item["sha256"]: item for item in semantic_result["items"]}
        if dates:
            filters["category"] = filters["category"] or value("category")
            report = self.store.list_dates(
                value("source") or "taken",
                covers=value("covers", "1") != "0", visual_rating="rating" in query, **filters,
            )
            return dict(report, **{k: semantic_result[k] for k in ("ready", "parsedQuery") if k in semantic_result})
        if overview_patterns:
            filters["overview_patterns"] = overview_patterns
        if semantic:
            result = self.store.list_gallery(
                limit=page_size, offset=offset, sha_only=value("shaOnly") == "1",
                ordered_all=value("overview") == "1", **filters,
            )
            return {**semantic_result, **result}
        return self.store.list_gallery(
            limit=page_size, offset=offset, sha_only=value("shaOnly") == "1",
            ordered_all=value("overview") == "1",
            skip_total=value("skipTotal") == "1",
            cursor=value("cursor") if "cursor" in query else None, **filters,
        )

    def gallery_overview(self, query: dict[str, list[str]], *, space: str) -> dict[str, Any]:
        """Everything the 全景 view needs for the whole filtered list in one response."""
        if self.active_library_id is None:
            return {"count": 0, "shas": [], "months": [], "tiles": [], "colors": "", "protected": "", "ratingVersion": ""}
        ordered = self.browse_gallery({**query, "overview": ["1"]}, space=space, overview_patterns=self.patterns)
        shas = ordered["sha256s"]
        with closing(self._pattern_root_connection()) as db:
            db.execute("BEGIN")
            source_id = self.store.source_id(db)
            # A smart collection typically contains only 200 matches. Use both
            # indexed lookups without decoding palettes for the entire library.
            subset = len(shas) <= 1000
            restrict = " AND sha256 IN (SELECT value FROM json_each(?))" if subset else ""
            params = (source_id, json.dumps(shas)) if subset else (source_id,)
            tiles = dict(db.execute(
                "SELECT sha256, min(id) FROM assets WHERE source_id=? AND state='active'"
                + restrict + " GROUP BY sha256", params,
            )) if subset else overview_tiles.tile_numbers(db, source_id)
            colors = dict(db.execute(
                "SELECT sha256, json_extract(palette_json, '$[0]') FROM asset_colors WHERE source_id=?"
                + restrict + " AND json_valid(palette_json)", params,
            ))
            visibility = self.patterns.visibility_for(db, source_id)
        with self.patterns.visibility_lock:
            rows = dict(visibility.rows)
            rating_version = visibility.stamp
        key = (source_id, space)
        if key not in self.overview_warmed:
            self.overview_warmed.add(key)
            allowed = None if space == "all" else {sha for sha, row in rows.items() if row.active and row.fits(space)}
            warmer = threading.Timer(3, overview_tiles.prewarm, args=(
                self._pattern_root_connection, source_id, space, allowed, self.thumbnail_root,
                self.preview_root / "overview", self.overview_store))
            warmer.daemon = True
            warmer.start()
        def hidden(sha):
            row = rows.get(sha)
            return row is not None and (row.risk > 0 or row.ocr)
        return {
            "count": len(shas), "shas": shas,
            "months": ordered.get("months", []),
            "ratingVersion": json.dumps(rating_version),
            "tiles": [tiles.get(sha, -1) for sha in shas],
            "colors": "".join((colors.get(sha) or "#202024")[1:7] for sha in shas),
            "protected": "".join("1" if hidden(sha) else "0" for sha in shas),
        }

    def overview_pack(self, body: dict[str, Any], *, space: str) -> bytes:
        shape, size, shas = body.get("shape"), body.get("size"), body.get("sha256s")
        if shape not in overview_tiles.TIERS or size not in ("m", "l"):
            raise ValueError("全景小图的形状或尺寸无效")
        if not isinstance(shas, list) or len(shas) > 160 or not all(
                isinstance(sha, str) and SHA256_RE.fullmatch(sha) for sha in shas):
            raise ValueError("每次最多取 160 张")
        allowed = None
        if space != "all":
            with closing(self._pattern_root_connection()) as db:
                db.execute("BEGIN")
                source_id = self.store.source_id(db)
                visibility = self.patterns.visibility_for(db, source_id)
            with self.patterns.visibility_lock:
                allowed = visibility.allowed(space).intersection(shas)
        wanted = [sha for sha in shas if allowed is None or sha in allowed]
        return overview_tiles.pack(self.overview_store.fetch(wanted, shape, size, self.thumbnail_root), shas)

    def overview_sheet(self, shape: str, size: str, sheet: int, *, space: str) -> bytes:
        with closing(self._pattern_root_connection()) as db:
            db.execute("BEGIN")
            source_id = self.store.source_id(db)
            allowed = None
            if space != "all":
                visibility = self.patterns.visibility_for(db, source_id)
                with self.patterns.visibility_lock:
                    allowed = set(visibility.allowed(space))
            payload, _ = overview_tiles.build_sheet(db, source_id, space, shape, size, sheet, allowed,
                                                   self.thumbnail_root, self.preview_root / "overview",
                                                   read_bytes=True, store=self.overview_store)
        return payload

    def visual_similar(self, sha256: str, limit: int, *, space: str = "all") -> dict[str, Any]:
        multimodel_insights.validate_space(space)
        with closing(self.store.connect_readonly()) as connection:
            connection.execute("BEGIN")
            source_id = self.store.find_source_id(connection)
            row = connection.execute(
                """SELECT vector_f16, dim FROM asset_embeddings
                   WHERE source_id = ? AND sha256 = ? AND model_id = ?""",
                (source_id, sha256, clipstral_index.MODEL_ID),
            ).fetchone()
            if row is None:
                return {"ready": False, "items": []}
            vector = semantic_index.unpack_vector_f16(row["vector_f16"], row["dim"])
            model_id = clipstral_index.MODEL_ID
            allowed_shas = semantic_index.searchable_asset_shas(
                connection, source_id, model_id=model_id, space=space,
                video_extensions=clipstral_index.VIDEO_EXTENSIONS,
            )
            matches = semantic_index.rank_cached_embeddings(
                connection, source_id, model_id, vector, allowed_shas=allowed_shas,
                exclude_sha=sha256, limit=min(max(limit, 1), 200),
            )
            items = self.store.semantic_cards(connection, source_id, matches)
        return {"ready": True, "sha256": sha256, "modelId": model_id, "items": items}
