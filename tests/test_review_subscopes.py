"""Isolated catalog, library and template tests using local synthetic media."""

from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
import json
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "wsl"))

import catalog
import clipstral_index
import color_spectrum
import face_scanner
from pattern_templates import extract_anchors, ocr_terms, ridge_scores
from review_server import ReviewApplication
import semantic_index


class ReviewSubScopes(unittest.TestCase):
    def setUp(self):
        sandbox = tempfile.TemporaryDirectory()
        self.addCleanup(sandbox.cleanup)
        self.root = Path(sandbox.name)
        self.source = self.root / "Main"
        self.source.mkdir()
        self.paths = {}
        self.shas = {}
        for index, key in enumerate(["iPad/old.png", "iPad/new.png", "iPad/neighbor.png",
                                     "Cap_%/desktop.png", "CapXX/other.png", "root.png"]):
            path = self.source / key
            path.parent.mkdir(exist_ok=True)
            Image.new("RGB", (30, 20), (100 + index, 100, 100)).save(path)
            self.paths[key] = path
            self.shas[key] = catalog.hash_file(path)
        (self.source / ".hidden").mkdir()
        (self.source / "OPPO").mkdir()
        self.database = self.root / "catalog.sqlite3"
        self.scan()
        self.token = "disposable-review-token" * 2
        self.app = ReviewApplication({
            "port": 0, "token": self.token, "database": str(self.database), "sourceIdentity": "main",
            "taxonomyPath": str(ROOT / "config/taxonomy.json"), "runtimeRoot": str(self.root / "runtime"),
            "previewRoot": str(self.root / "preview"), "trashRoot": str(self.root / "trash"),
            "ocrIndexPath": str(self.root / "ocr.sqlite3"), "windowsEntry": "unused.ps1",
        })
        thread = threading.Thread(target=self.app.run, daemon=True)
        thread.start()
        for _ in range(150):
            if self.app.server:
                break
            time.sleep(.01)
        self.assertIsNotNone(self.app.server)
        self.addCleanup(thread.join, 3)
        self.addCleanup(self.app.server.shutdown)
        self.origin = f"http://127.0.0.1:{self.app.server.server_port}"

    def scan(self, scope=""):
        return catalog.command_scan(SimpleNamespace(database=str(self.database), source=str(self.source),
                                                    source_identity="main", sub_scope=scope))

    def request(self, path, *, sub_scope="", method="GET", body=None, status=200, source_id=1, **params):
        query = urlencode(dict(sourceId=source_id, rating="all", **params,
                               **({"subScope": sub_scope} if sub_scope is not None else {})))
        request = Request(self.origin + path + "?" + query, method=method, headers={
            "X-Review-Token": self.token, "Content-Type": "application/json",
        }, data=None if body is None else json.dumps(body).encode())
        try:
            response = urlopen(request, timeout=15)
        except HTTPError as error:
            response = error
        with response:
            raw = response.read()
            self.assertEqual(response.status, status, (path, raw[:1200]))
            return json.loads(raw) if response.headers.get_content_type() == "application/json" else raw

    def test_scope_search_reads_and_writes_with_literal_path(self):
        own = self.shas["Cap_%/desktop.png"]
        other = self.shas["CapXX/other.png"]
        data = self.request("/api/libraries")
        self.assertEqual({entry["name"]: entry["fileCount"] for entry in data["libraries"][0]["subScopes"]},
                         {"Cap_%": 1, "CapXX": 1, "iPad": 3, "OPPO": 0})
        for path in ("/api/gallery", "/api/organization"):
            report = self.request(path, sub_scope="Cap_%", classification="all")
            self.assertEqual({item["sha256"] for item in report["items"]}, {own}, path)
        for path in ("/api/albums", "/api/overview", "/api/duplicates", "/api/spectrum",
                     "/api/people", "/api/items", "/api/review/batch-suggestions", "/api/evidence-facets", "/api/failures"):
            report = self.request(path, sub_scope="Cap_%")
            self.assertNotIn(other, json.dumps(report), path)
        self.request(f"/api/items/{other}", sub_scope="Cap_%", status=404)
        self.request(f"/original/{other}", sub_scope="Cap_%", status=400)
        self.request(f"/thumb/{other}.jpg", sub_scope="Cap_%", status=400)
        self.request("/api/gallery", sub_scope="../iPad", status=400)
        self.request("/api/privacy-decisions", sub_scope="Cap_%", method="POST",
                     body={"sha256s": [own], "tag": "normal"})
        self.request("/api/privacy-decisions", sub_scope="Cap_%", method="POST",
                     body={"sha256s": [other], "tag": "normal"}, status=400)
        plan = self.request("/api/output/plan", sub_scope="Cap_%", method="POST", body={
            "target": str(self.root / "out"), "sha256s": [own, other],
        })
        self.assertEqual([item["sha256"] for item in plan["sample"]], [own])
        self.request("/api/output/execute", sub_scope="CapXX", method="POST",
                     body={"planId": plan["planId"]}, status=400)

    def test_discovery_includes_unscanned_and_excludes_sidecars(self):
        for folder in ("OPPO-metadata", "iPad-apple-METADATA", "iPhone.OCR", ".trash", "@eaDir", "Gone"):
            path = self.source / folder / "photo.png"
            path.parent.mkdir()
            Image.new("RGB", (1, 1)).save(path)
        for relative_path in ("Reports/entry.json", "Reports/readme.txt", "Video/Camera/clip.mp4"):
            path = self.source / relative_path
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"test")
        self.scan()
        (self.source / "Gone/photo.png").unlink()
        self.scan()

        data = self.request("/api/libraries")
        scopes = {item["name"]: item for item in data["libraries"][0]["subScopes"]}
        self.assertEqual(set(scopes), {"CapXX", "Cap_%", "Gone", "OPPO", "Reports", "Video", "iPad"})
        self.assertEqual(scopes["Video"]["activeVideoCount"], 1)
        self.assertEqual(scopes["Gone"]["state"], "unscanned")
        self.assertEqual(scopes["OPPO"]["state"], "unscanned")
        children = self.request("/api/libraries/children", sub_scope="Video")["children"]
        self.assertEqual([(child["scope"], child["state"]) for child in children], [("Video/Camera", "indexed")])

    def test_switcher_resolves_legacy_library_alias_and_preserves_original(self):
        other = self.root / "second/Main"
        child = other / "仓库 100%_/未扫描"
        child.mkdir(parents=True)
        with closing(self.app.store.connect()) as db, db:
            old_id = catalog.ensure_source(db, "old", child)
        registered = self.request("/api/libraries", method="POST", body={
            "path": str(other), "name": "Main", "activate": False,
        }, status=201)
        canonical = registered["id"]
        repeated = self.request("/api/libraries", method="POST", body={
            "path": str(other) + "/仓库 100%_/../", "name": "Main", "activate": False,
        }, status=201)
        self.assertEqual(repeated["id"], canonical)
        exact = self.request("/api/libraries", method="POST", body={
            "path": str(child), "name": "ignored", "activate": False,
        }, status=201)
        self.assertEqual((exact["id"], exact["subScope"]), (canonical, "仓库 100%_/未扫描"))
        aliased = self.request("/api/libraries", source_id=old_id)
        self.assertEqual((aliased["activeId"], aliased["activeSubScope"]), (canonical, "仓库 100%_/未扫描"))
        self.assertEqual([entry["name"] for entry in aliased["libraries"]], ["Main", "Main"])
        self.assertEqual({entry["linuxPath"] for entry in aliased["libraries"]}, {str(self.source), str(other)})
        self.assertEqual(self.app.libraries.get(old_id)["linux_root"], str(child))
        self.assertEqual(self.request("/api/config", source_id=old_id)["library"], "Main / 仓库 100%_/未扫描")
        self.request("/api/gallery", source_id=canonical, sub_scope="仓库 100%_/未扫描")
        self.request("/api/gallery", source_id=canonical, sub_scope="仓库 100%_/未扫描", sub="iPad", status=400)
        self.request("/api/gallery", source_id=canonical, library=1, status=400)
        child.rmdir()
        self.request("/api/gallery", source_id=old_id, status=400)
        other.rename(self.root / "offline")
        state = self.request("/api/libraries", source_id=canonical)["activeNode"]["state"]
        self.assertEqual(state, "offline")
        self.request("/api/jobs", source_id=canonical, method="POST", body={"name": "scan"}, status=400)

    def test_people_spectrum_body_scope_and_shared_content(self):
        own = self.shas["Cap_%/desktop.png"]
        other = self.shas["CapXX/other.png"]
        with closing(self.app.store.connect()) as db, db:
            face_scanner.ensure_face_tables(db)
            now = catalog.utc_now()
            for cluster_id, sha in [(1, own), (2, other)]:
                db.execute("INSERT INTO face_clusters(id,source_id,name,updated_at) VALUES (?,1,?,?)",
                           (cluster_id, str(cluster_id), now))
                db.execute("""INSERT INTO face_detections(source_id,sha256,face_index,bbox_json,det_score,
                            embedding,cluster_id,updated_at) VALUES (1,?,0,'[]',1.0,X'00',?,?)""",
                           (sha, cluster_id, now))
        color_spectrum.index_colors(self.database, "main", self.source, self.root / "preview")
        people = self.request("/api/people", sub_scope="Cap_%")
        self.assertEqual([row["id"] for row in people["clusters"]], [1])
        self.request("/api/people/2/rename", sub_scope="Cap_%", method="POST", body={"name": "越界"}, status=400)
        spectrum = self.request("/api/spectrum", sub_scope="Cap_%")
        self.assertEqual([item["sha256"] for item in spectrum["items"]], [own])
        self.request("/api/privacy-decisions", sub_scope=None, method="POST",
                     body={"subScope": "Cap_%", "sha256s": [other], "tag": "normal"}, status=400)
        duplicate = self.source / "iPad/duplicate.png"
        duplicate.write_bytes(self.paths["Cap_%/desktop.png"].read_bytes())
        self.scan("iPad")
        self.request("/api/privacy-decisions", sub_scope="Cap_%", method="POST",
                     body={"sha256s": [own], "tag": "normal"}, status=400)
        self.request("/api/privacy-decisions", method="POST", body={"sha256s": [own], "tag": "normal"})

    def test_unscanned_nested_directory_is_selectable_and_scannable(self):
        scope = "iPad/手机 20%_/下一层"
        path = self.source / scope / "photo.png"
        path.parent.mkdir(parents=True)
        Image.new("RGB", (3, 5), "blue").save(path)
        before = self.request("/api/libraries", sub_scope=scope, tree=0)
        self.assertEqual(before["activeNode"]["state"], "unscanned")
        self.assertEqual(self.request("/api/gallery", sub_scope=scope, classification="all")["items"], [])
        self.request("/api/jobs", sub_scope=scope, method="POST", body={
            "name": "scan", "parameters": {"limit": 0},
        }, status=202)
        for _ in range(200):
            job = self.request("/api/jobs/current", sub_scope=scope)
            if job["status"] != "running":
                break
            time.sleep(.02)
        self.assertEqual(job["status"], "succeeded", job)
        after = self.request("/api/libraries", sub_scope=scope, tree=0)
        self.assertEqual(after["activeNode"]["state"], "indexed")
        images = self.request("/api/gallery", sub_scope=scope, classification="all")["items"]
        self.assertEqual([item["sha256"] for item in images], [catalog.hash_file(path)])

    def test_scoped_scan_and_job_history(self):
        new = self.source / "iPad/new.txt"
        new.write_text("new file")
        self.request("/api/jobs", sub_scope="iPad", method="POST", body={
            "name": "scan", "parameters": {"limit": 0},
        }, status=202)
        for _ in range(200):
            job = self.request("/api/jobs/current", sub_scope="iPad")
            if job.get("status") != "running":
                break
            time.sleep(.02)
        self.assertEqual(job.get("status"), "succeeded", job)
        self.assertEqual(len(self.request("/api/jobs/history", sub_scope="iPad")["entries"]), 1)
        self.assertEqual(self.request("/api/jobs/history", sub_scope="Cap_%")["entries"], [])
        self.assertEqual(self.request("/api/jobs/history")["entries"], [])
        with closing(self.app.store.connect_readonly()) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM assets WHERE state='active'").fetchone()[0], 7)

    def test_queue_runs_other_node_and_rejects_removed_target(self):
        from unittest.mock import patch

        a = self.app.for_library(1, "iPad").tasks
        b = self.app.for_library(1, "Cap_%").tasks
        removed = self.app.for_library(1, "OPPO").tasks
        def start(scope, enqueue=False):
            return self.request("/api/jobs", sub_scope=scope, method="POST",
                                body={"name": "scan", "parameters": {"limit": 0}, "enqueue": enqueue}, status=202)
        def settle(scope, job_id):
            for _ in range(240):
                state = self.request("/api/jobs/current", sub_scope=scope)
                if state.get("id") == job_id and state["status"] != "running":
                    return state
                time.sleep(.02)
            self.fail(f"Job did not terminate: {scope}, {job_id}")
        with patch.object(a, "_command", return_value=[sys.executable, "-c", "import time; time.sleep(30)"]):
            active = start("iPad")
            queued = start("Cap_%", True)
            offline = start("OPPO", True)
            b_state = self.request("/api/jobs", sub_scope="Cap_%")
            self.assertEqual(b_state["occupiedBy"]["id"], active["id"])
            self.assertEqual([job["id"] for job in b_state["queue"]], [queued["id"]])
            self.assertEqual(self.request("/api/jobs/queue", sub_scope="iPad")["queue"], [])
            self.request("/api/jobs/queue/" + queued["id"], sub_scope="iPad", method="DELETE", status=400)
            (self.source / "OPPO").rmdir()
            self.request("/api/jobs/current/cancel", sub_scope="iPad", method="POST", body={}, status=202)
            self.assertEqual(settle("iPad", active["id"])["status"], "stopped")
            self.assertEqual(settle("Cap_%", queued["id"])["status"], "succeeded")
            self.assertEqual(removed.history.snapshot()["entries"][0]["id"], offline["id"])
            self.assertIn("目录", removed.history.snapshot()["entries"][0]["error"])
            unavailable = self.request("/api/jobs", sub_scope="OPPO")
            self.assertIn("目录", unavailable["nodeError"])
            self.assertEqual(unavailable["history"][0]["id"], offline["id"])
            self.assertEqual(b.history.snapshot()["entries"][0]["target"]["subScope"], "Cap_%")
        replay = self.request("/api/jobs/history/" + queued["id"] + "/replay", sub_scope="Cap_%",
                              method="POST", body={}, status=202)
        self.assertEqual(settle("Cap_%", replay["id"])["status"], "succeeded")

    def test_library_rebind_and_delete_index_only(self):
        renamed = self.root / "Main-new"
        self.source.rename(renamed)
        payload = self.request("/api/libraries/1", method="POST", body={"path": str(renamed)})
        self.assertEqual(payload["linuxPath"], str(renamed))
        self.assertEqual(len(self.request("/api/gallery", classification="all")["items"]), 6)
        self.request("/api/libraries/1", method="DELETE", body={"confirm": False}, status=400)
        self.request("/api/libraries/1", method="DELETE", body={"confirm": True})
        self.assertEqual(self.request("/api/libraries", source_id="")["libraries"], [])
        for key, sha in self.shas.items():
            self.assertEqual(catalog.hash_file(renamed / key), sha)
        with closing(sqlite3.connect(self.database)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM assets").fetchone()[0], 0)
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_template_tree_samples_and_scope(self):
        shas = list(self.shas.values())
        vectors = [[1, 0], [.8, .6], [.99, .08], [0, 1], [0, 1], [0, 1]]
        with closing(self.app.store.connect()) as db, db:
            semantic_index.upsert_embeddings(db, 1, clipstral_index.MODEL_ID,
                                             list(zip(shas, vectors)), catalog.utc_now())
        def save(body, template_id=None, *, status=201):
            endpoint = "/api/patterns" + (f"/{template_id}" if template_id else "")
            return self.request(endpoint, sub_scope="iPad", method="POST", body=body, status=status)
        def matches(template):
            return self.request(f"/api/patterns/{template['id']}/matches", sub_scope="iPad", shaOnly=1)["sha256s"]
        root = self.request("/api/patterns", method="POST", body={"name": "音游"}, status=201)
        self.assertEqual(self.request("/api/patterns", sub_scope="iPad")["templates"], [root])
        parent = save({"name": "Phigros", "parentId": root["id"]})
        old = save({"name": "旧版结算", "parentId": parent["id"], "positiveShas": [shas[0]], "threshold": .25})
        self.assertIn(shas[1], matches(old))
        new = save({"name": "新版结算", "parentId": parent["id"], "positiveShas": [shas[1]], "threshold": .25})
        self.assertNotIn(shas[1], matches(old))
        self.assertEqual(set(matches(root)), set(matches(old)) | set(matches(new)))
        self.assertEqual([item["id"] for item in self.request("/api/patterns", sub_scope="Cap_%")["templates"]],
                         [root["id"], parent["id"], old["id"], new["id"]])
        self.assertEqual(self.request(f"/api/patterns/{root['id']}/matches", sub_scope="Cap_%", shaOnly=1)["sha256s"],
                         [shas[3]])
        edited = self.request(f"/api/patterns/{old['id']}", sub_scope="Cap_%", method="POST",
                              body={"positiveShas": [shas[0]], "threshold": .3})
        self.assertEqual(edited["positiveShas"], [shas[0]])
        save({"positiveShas": [shas[3]]}, old["id"], status=400)
        save({"sample": {"sha256": shas[2], "label": "negative"}}, old["id"], status=200)
        self.assertNotIn(shas[2], matches(old))
        output = self.request("/api/output/plan", sub_scope="iPad", method="POST", body={
            "target": str(self.root / "pattern-output"), "patternId": old["id"], "rating": "all",
        })
        self.assertEqual({item["sha256"] for item in output["sample"]}, set(matches(old)))

    def test_moved_pattern_sample_keeps_preview_and_guides_matches(self):
        sample = self.shas["iPad/old.png"]
        candidate = self.shas["iPad/new.png"]
        with closing(self.app.store.connect()) as db, db:
            semantic_index.upsert_embeddings(db, 1, clipstral_index.MODEL_ID,
                                             [(sample, [1, 0]), (candidate, [1, 0])], catalog.utc_now())
        template = self.request("/api/patterns", sub_scope="iPad", method="POST", status=201,
                                body={"name": "样例", "positiveShas": [sample], "threshold": .25})
        endpoint = f"/api/patterns/{template['id']}"
        preview = self.app.thumbnail_root / f"{sample}.jpg"
        Image.new("RGB", (30, 20)).save(preview)
        self.paths["iPad/old.png"].rename(self.root / "moved.png")
        self.scan("iPad")

        items = self.request(endpoint + "/samples", sub_scope="iPad")["items"]
        self.assertEqual([item["sha256"] for item in items], [sample])
        self.assertTrue(items[0]["previewOnly"])
        self.assertTrue(items[0]["hasPreview"])
        self.assertEqual(self.request(f"/thumb/{sample}.jpg", sub_scope="iPad"), preview.read_bytes())
        shared = self.request(endpoint + "/samples", sub_scope="CapXX")["items"]
        self.assertEqual([item["sha256"] for item in shared], [sample])
        self.assertEqual(self.request(endpoint + f"/samples/{sample}.jpg", sub_scope="CapXX"), preview.read_bytes())
        self.request(f"/thumb/{sample}.jpg", sub_scope="CapXX", status=400)
        matches = self.request(endpoint + "/matches", sub_scope="iPad", shaOnly=1)["sha256s"]
        self.assertEqual(matches, [candidate])
        updated = self.request(endpoint, sub_scope="iPad", method="POST",
                               body={"sample": {"sha256": candidate, "label": "positive"}})
        self.assertEqual(updated["positiveShas"], [sample, candidate])

    def test_template_pin_lifecycle_and_stale_model(self):
        sample = self.shas["iPad/old.png"]
        other = self.shas["iPad/new.png"]
        with closing(self.app.store.connect()) as db, db:
            semantic_index.upsert_embeddings(db, 1, clipstral_index.MODEL_ID,
                                             [(sample, [1, 0]), (other, [1, 0])], catalog.utc_now())
        template = self.request("/api/patterns", method="POST", status=201, body={"name": "样例"})
        endpoint = f"/api/patterns/{template['id']}"
        def change(sha, label):
            return self.request(endpoint, sub_scope="iPad", method="POST", body={
                "sample": {"sha256": sha, "label": label},
            })
        def pins():
            with closing(self.app.store.connect_readonly()) as db:
                return dict(db.execute("SELECT sha256,label FROM pattern_template_samples"))
        change(sample, "positive")
        change(other, "negative")
        self.assertEqual(pins(), {sample: "positive", other: "negative"})
        change(other, "clear")
        self.assertEqual(pins(), {sample: "positive"})
        with closing(self.app.store.connect()) as db, db:
            db.execute("UPDATE pattern_template_samples SET model_id='previous' WHERE sha256=?", (sample,))
        template = self.request("/api/patterns")["templates"][0]
        self.assertEqual(template["staleSamples"], 1)
        self.assertEqual(template["missingSamples"], [])
        self.assertEqual(self.request(endpoint + "/matches", shaOnly=1)["sha256s"], [])
        self.assertEqual(self.request(endpoint, sub_scope="iPad", method="DELETE"), {"deleted": True})
        self.assertEqual(pins(), {})

    def test_anchors_and_cpu_linear_match(self):
        docs = {str(index): ocr_terms("common") for index in range(100)}
        for key in ("0", "1", "2"):
            docs[key] |= ocr_terms("RESULT 成绩结算")
        for key in ("0", "1"):
            docs[key] |= ocr_terms("twice")
        for key in ("0", "1", "2", "3", "4"):
            docs[key] |= ocr_terms("exactlimit")
        anchors = extract_anchors(docs, ["0", "1", "2", "3", "4"])
        self.assertIn("result", anchors)
        self.assertIn("成绩结算", anchors)
        self.assertNotIn("twice", anchors)
        self.assertNotIn("exactlimit", anchors)
        self.assertNotIn("common", anchors)
        matrix = np.array([[1, 0], [.8, .6], [.99, .08], [.85, .53]], dtype=np.float32)
        base = ridge_scores(matrix, [0], [])
        hard = ridge_scores(matrix, [0], [1])
        self.assertGreater(hard[2], hard[3])
        self.assertGreater(base[3], hard[3])


if __name__ == "__main__":
    unittest.main()
