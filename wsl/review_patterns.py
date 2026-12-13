from __future__ import annotations

import json
import multimodel_insights
from contextlib import closing
from pathlib import Path
from library_registry import paths_below
from pattern_templates import PRUNE_LIMITS


class ReviewPatterns:
    def pattern_matches(self, template_id, threshold, space):
        with closing(self.store.connect_readonly()) as db:
            db.execute("BEGIN")
            source_id = self.store.source_id(db)
            return self.patterns.match(db, source_id, self.sub_scope, template_id, threshold, space)

    def _pattern_root_connection(self):
        return self.store.connect_readonly(scoped=False)

    def pattern_scores(self, template_id, space, floor, defaults=False):
        with closing(self._pattern_root_connection()) as db:
            db.execute("BEGIN")
            source_id = self.store.source_id(db)
            visibility = self.patterns.visibility_for(db, source_id, self._pattern_root_connection)
            ranked, stamp = self.patterns.ranked(db, source_id, self.sub_scope, template_id, space,
                                                defaults=defaults, connect=self._pattern_root_connection,
                                                visibility=visibility)
            return {"scores": ranked.above(floor), "version": (stamp, visibility.stamp), "anchors": ranked.anchors}

    def pattern_version(self):
        with closing(self._pattern_root_connection()) as db:
            db.execute("BEGIN")
            source_id = self.store.source_id(db)
            stamp = self.patterns.warm(db, source_id, self._pattern_root_connection)
            visibility = self.patterns.visibility_for(db, source_id, self._pattern_root_connection)
            return stamp, visibility.stamp

    def pattern_group(self, template_id, kind, space, offset, limit):
        with closing(self._pattern_root_connection()) as db:
            db.execute("BEGIN")
            source_id = self.store.source_id(db)
            allowed = None
            if space != "all":
                visibility = self.patterns.visibility_for(db, source_id)
                with self.patterns.visibility_lock:
                    allowed = set(visibility.allowed(space))
            find = self.patterns.unclaimed if kind == "unclaimed" else self.patterns.suggestions
            found = find(db, source_id, self.sub_scope, template_id, allowed)
        if kind == "unclaimed":
            return {"total": len(found), "items": self.pattern_cards(found[offset:offset + limit], space)}
        covers = {card["sha256"]: card for card in self.pattern_cards([(heap["shas"][0], None) for heap in found], space)}
        return {"heaps": [dict(heap, cover=covers.get(heap["shas"][0])) for heap in found]}

    def _prune_visible(self, template_id, body):
        space = multimodel_insights.rating_space(body.get("rating", "safe"))
        shield = body.get("shield") is not False
        return {row["sha256"] for row, risk, ocr in self._pattern_sample_rows(template_id, space)
                if row["label"] == "positive" and (not shield or not (risk or ocr))}

    def pattern_action(self, template_id, action, body):
        if action == "prune-plan":
            limit = body.get("maxChange", 0.03)
            if limit not in PRUNE_LIMITS:
                raise ValueError("精简幅度只能是稳妥、适中或大胆")
            with closing(self._pattern_root_connection()) as db:
                db.execute("BEGIN")
                plan = self.patterns.prune_plan(db, self.store.source_id(db), template_id, limit)
            visible = self._prune_visible(template_id, body)
            plan["removable"] = [
                {key: pair[key] for key in ("sha256", "keep", "similarity")}
                for pair in plan["removable"] if pair["sha256"] in visible and pair["keep"] in visible
            ]
            return plan
        if action == "prune":
            hashes = body.get("sha256s")
            if not isinstance(hashes, list) or not set(hashes) <= self._prune_visible(template_id, body):
                raise ValueError("例图可见范围已变化，请重新精简")
        with closing(self.store.connect()) as db:
            source_id = self.store.source_id(db)
            if action == "prune":
                template, removal = self.patterns.prune(db, source_id, template_id, body.get("sha256s"))
                return {"template": template, "removalId": removal}
            if action == "prune-restore":
                removal = body.get("removalId")
                if type(removal) is not int:
                    raise ValueError("恢复记录无效")
                return {"template": self.patterns.restore_pruned(db, source_id, template_id, removal)}
            template, previous = self.patterns.move(db, source_id, template_id, body.get("parentId"))
        with closing(self._pattern_root_connection()) as db:
            db.execute("BEGIN")
            return {"template": template, "previousParentId": previous,
                    "overlaps": self.patterns.overlaps(db, source_id, template_id)}

    def _pattern_path_sql(self):
        if self.sub_scope:
            return "AND a.relative_path COLLATE BINARY>=? AND a.relative_path COLLATE BINARY<?", paths_below(self.sub_scope)
        return "", ()

    def _pattern_sample_rows(self, template_id, space, sha=None):
        # “仅私密”限制匹配结果，仍可对照其他分级的例图。
        if space == "private":
            space = "all"
        scope_filter, bounds = self._pattern_path_sql()
        with closing(self._pattern_root_connection()) as db:
            db.execute("BEGIN")
            source_id = self.store.source_id(db)
            if not db.execute("SELECT 1 FROM pattern_templates WHERE id=? AND source_id=?",
                              (template_id, source_id)).fetchone():
                raise ValueError("当前图库里没有这个相册")
            rows = db.execute(f"""
                SELECT p.sha256, p.origin_relative_path, p.label,
                       (SELECT min(a.relative_path) FROM main.assets a INDEXED BY assets_sha256_idx
                        WHERE a.source_id=? AND a.sha256=p.sha256
                        AND a.state='active' {scope_filter}) AS active_path,
                       coalesce(
                           (SELECT a.source_id FROM main.assets a INDEXED BY assets_sha256_idx WHERE a.sha256=p.sha256 AND a.state='active'
                            AND a.source_id=coalesce(t.to_source_id, p.origin_source_id) LIMIT 1),
                           (SELECT a.source_id FROM main.assets a INDEXED BY assets_sha256_idx WHERE a.sha256=p.sha256 AND a.state='active'
                            AND NOT EXISTS (SELECT 1 FROM library_scope_aliases l WHERE l.source_id=a.source_id)
                            ORDER BY a.source_id LIMIT 1),
                           p.origin_source_id
                       ) AS item_source
                FROM pattern_template_samples p
                LEFT JOIN transferred_contents m ON m.from_source_id=p.origin_source_id AND m.sha256=p.sha256
                LEFT JOIN library_transfers t ON t.id=m.transfer_id
                WHERE p.template_id=? AND (? IS NULL OR p.sha256=?)
                ORDER BY p.label DESC, p.pinned_at, p.sha256
            """, (source_id, *bounds, template_id, sha, sha)).fetchall()
            by_source = {}
            for row in rows:
                by_source.setdefault(row["item_source"], []).append(row["sha256"])
            visibility = {item_source: self.patterns.visibility_for(
                db, item_source, self._pattern_root_connection, samples=hashes,
            ) for item_source, hashes in by_source.items()}
            output = []
            for row in rows:
                item_source = row["item_source"]
                cached = visibility[item_source]
                flags = cached.rows.get(row["sha256"])
                if space != "all" and (flags is None or not flags.fits(space)):
                    continue
                risk = flags.risk if flags is not None else 2
                output.append((row, risk, bool(flags and flags.ocr)))
            return output

    def pattern_samples(self, template_id, space):
        results = []
        for row, risk, ocr in self._pattern_sample_rows(template_id, space):
            sha = row["sha256"]
            active = row["active_path"]
            results.append(dict(sha256=sha, name=Path(active or row["origin_relative_path"] or "").name,
                                previewOnly=active is None, label=row["label"],
                                hasPreview=bool(active or self._valid_jpeg(self.thumbnail_root / f"{sha}.jpg")),
                                visualRating=("safe", "mild", "private")[risk], ocrPrivacy=ocr))
        return results

    def pattern_sample_thumbnail(self, template_id, sha, space):
        thumbnail = self.thumbnail_root / f"{sha}.jpg"
        if not self._pattern_sample_rows(template_id, space, sha) or not self._valid_jpeg(thumbnail):
            raise FileNotFoundError("找不到这张例图的缩略图")
        return thumbnail

    def _warm_patterns(self, startup_stop=None):
        active = self.for_library()
        with closing(active._pattern_root_connection()) as db:
            db.execute("BEGIN")
            source_id = active.store.find_source_id(db)
            if source_id is None:
                return
            self.patterns.visibility_for(db, source_id)
        # Let the gallery read its first sheets before loading the embedding
        # corpus. Opening patterns explicitly still loads it immediately.
        if startup_stop is not None and startup_stop.wait(6):
            return
        with closing(active._pattern_root_connection()) as db:
            db.execute("BEGIN")
            self.patterns.warm(db, source_id, active._pattern_root_connection)

    def pattern_cards(self, matches, space="all"):
        if not matches:
            return []
        scores = dict(matches)
        scope_filter, bounds = self._pattern_path_sql()
        predicate = multimodel_insights.space_filter_sql(space, "a")
        with closing(self._pattern_root_connection()) as db:
            source_id = self.store.source_id(db)
            rows = db.execute(f"""
                WITH visible AS MATERIALIZED (
                    SELECT a.source_id,a.sha256,min(a.relative_path) AS path
                    FROM json_each(?) wanted CROSS JOIN main.assets a
                    WHERE a.source_id=? AND a.sha256=wanted.value AND a.state='active' {scope_filter}
                      AND {predicate}
                    GROUP BY a.sha256
                )
                SELECT a.sha256,a.path,{multimodel_insights.visual_risk_sql("a")} AS risk,
                       {multimodel_insights.ocr_privacy_sql("a")} AS ocr
                FROM visible a
            """, (json.dumps(list(scores)), source_id, *bounds))
            cards = {sha: dict(sha256=sha, name=Path(path).name, score=scores[sha], hasPreview=True,
                               visualRating=("safe", "mild", "private")[risk], ocrPrivacy=bool(ocr))
                     for sha, path, risk, ocr in rows}
        return [cards[sha] for sha in scores if sha in cards]
