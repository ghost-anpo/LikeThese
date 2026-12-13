"""Measure the template workbench with a disposable backup of the requested catalog.

Pass --before to measure a checkout that still uses the original 24-card endpoint.
Browser media requests are fulfilled with a small fixture. Metadata and scores use
the real server against its private copy of both databases.
"""

import argparse
import base64
from collections import deque
from functools import wraps
from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3
import sys
from tempfile import TemporaryDirectory
import threading
from time import perf_counter, sleep
from urllib.request import Request, urlopen

from playwright.sync_api import sync_playwright, expect

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)


def backup(source, destination):
    with closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as left, closing(
        sqlite3.connect(destination)
    ) as right:
        left.backup(right)


GRID = ".pattern-match-bar ~ .pattern-grid"
MEASURE_DOM = """({action, selector}) => new Promise((resolve, reject) => {
    const initial = document.querySelector(selector);
    const first = initial?.firstElementChild;
    const count = initial?.childElementCount;
    const started = performance.now();
    const observer = new MutationObserver(() => {
        const current = document.querySelector(selector);
        if (current?.firstElementChild && (action.kind === 'scroll' ?
            current.childElementCount > count : current.firstElementChild !== first)) {
            clearTimeout(timer);
            observer.disconnect();
            resolve(performance.now() - started);
        }
    });
    const timer = setTimeout(() => {
        observer.disconnect();
        reject(Error('No card update: ' + JSON.stringify(action)));
    }, 10000);
    observer.observe(document.getElementById('patterns-workbench'), {childList:true, subtree:true});
    if (action.kind === 'switch') {
        [...document.querySelectorAll('.pattern-tree button')].find(button => button.textContent === action.name).click();
    } else if (action.kind === 'scroll') {
        const scroller = document.getElementById('canvas-wrap');
        scroller.scrollTop = scroller.scrollHeight;
        scroller.dispatchEvent(new WheelEvent('wheel', {deltaY:100}));
    } else if (action.kind === 'examples') {
        document.querySelector('.pattern-main details > summary').click();
    } else if (action.kind === 'threshold') {
        const slider = document.querySelector('.pattern-threshold input');
        slider.value = action.value;
        slider.dispatchEvent(new Event('input', {bubbles:true}));
    } else {
        [...document.querySelectorAll('.pattern-match-bar button')].find(button => !button.hidden).click();
    }
})"""


def measure(page, kind, selector=GRID, **params):
    return round(page.evaluate(MEASURE_DOM, {"action": {"kind": kind, **params}, "selector": selector}), 2)


def exercise(args, app, source_id, templates, url):
    from pattern_templates import PatternTemplates
    import catalog
    import clipstral_index

    calls = []

    def request(path, *, body=None):
        started = perf_counter()
        headers = {"X-Review-Token": app.token}
        if body is not None:
            headers["Content-Type"] = "application/json"
        req = Request(url + path, data=json.dumps(body).encode() if body is not None else None, headers=headers)
        with urlopen(req, timeout=12) as response:
            raw = response.read()
        return json.loads(raw), round(1000 * (perf_counter() - started), 2), len(raw)

    def address(scope=""):
        return f"{url}/?view=patterns&library={source_id}&rating=mild" + (f"&sub={scope}" if scope else "")

    results = {}
    trace = deque(maxlen=100)
    if not args.before:
        for name in ("_build_corpus", "_corpus", "_visibility_rows", "visibility_for", "ranked"):
            original = getattr(app.patterns, name)

            def timed(original):
                @wraps(original)
                def call(*args, **kwargs):
                    started = perf_counter()
                    try:
                        return original(*args, **kwargs)
                    finally:
                        trace.append((original.__name__, round((perf_counter() - started) * 1000, 2)))
                return call

            setattr(app.patterns, name, timed(original))

    def examples(page, selector):
        # Measure opening the examples from a settled workbench, separately from the template switch.
        page.evaluate("() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))")
        elapsed = measure(page, "examples", selector)
        resource = page.evaluate(r"""() => performance.getEntriesByType('resource')
          .findLast(entry => /\/api\/patterns\/\d+\/samples\?/.test(entry.name))?.duration""")
        return elapsed, round(resource, 2) if resource is not None else None

    if args.visibility_recheck:
        endpoint = f"/api/patterns/{templates['Phigros']['id']}"
        query = f"sourceId={source_id}&rating=mild"
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(viewport={"width": 1440, "height": 990})
            page.add_init_script("performance.setResourceTimingBufferSize(20000)")
            page.route(re.compile(r"/(thumb|original|hq)/"), lambda route:
                       route.fulfill(body=PNG, content_type="image/png"))
            page.goto(address())
            page.locator(GRID + " .pattern-card").first.wait_for()
            measure(page, "switch", name="Phigros")
            evidence = ".pattern-main details:first-of-type .pattern-grid"
            results["samples_121_ms"], results["samples_121_http_ms"] = examples(page, evidence)

            # Add an indexed item while matching is hot. The very first request must use both old snapshots.
            with closing(app.store.connect()) as db, db:
                sha, now = "ca" * 32, catalog.utc_now()
                run_id = catalog.latest_asset_run(db, source_id, now)
                catalog.insert_asset(db, source_id, "iPad/template-benchmark.jpg", sha, 1, 1, now, run_id)
                db.execute("""
                    INSERT INTO asset_embeddings(source_id,sha256,model_id,dim,vector_f16,indexed_at)
                    SELECT source_id,?,model_id,dim,vector_f16,? FROM asset_embeddings
                    WHERE source_id=? AND model_id=? LIMIT 1
                """, (sha, now, source_id, clipstral_index.MODEL_ID))
            trace.clear()
            path = f"{endpoint}/scores?{query}&floor=0"
            results["background_requests_ms"] = [request(path)[1] for _ in range(6)]
            results["background_ms"] = max(results["background_requests_ms"])
            results["background_breakdown_ms"] = list(trace)
            expect(page.get_by_role("button", name="有新图片进来，点此更新", exact=True)).to_be_visible(timeout=15000)
            deadline = perf_counter() + 12
            while True:
                if sha in dict(request(path)[0]["scores"]):
                    break
                if perf_counter() > deadline:
                    raise AssertionError("The new picture did not join the ranking")
                sleep(.03)

            template = templates["Phigros"]
            positives, negatives = template["positiveShas"], template["negativeShas"]
            used = set(positives) | set(negatives)
            with closing(app.store.connect_readonly()) as db:
                candidates = [row[0] for row in db.execute("""
                    SELECT DISTINCT e.sha256 FROM asset_embeddings e JOIN assets a
                        ON a.source_id=e.source_id AND a.sha256=e.sha256 AND a.state='active'
                    WHERE e.source_id=? AND e.model_id=? ORDER BY e.sha256
                """, (source_id, clipstral_index.MODEL_ID)) if row[0] not in used]
            request(f"{endpoint}?{query}", body={"positiveShas": (positives + candidates)[:500 - len(negatives)]})
            page.goto(address())
            page.locator(GRID + " .pattern-card").first.wait_for()
            measure(page, "switch", name="Phigros")
            results["samples_500_ms"], results["samples_500_http_ms"] = examples(page, evidence)
            browser.close()
        return results

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 990})
        page.set_default_timeout(12000)
        page.add_init_script("performance.setResourceTimingBufferSize(20000)")
        page.route(re.compile(r"/(thumb|original|hq)/"), lambda route:
                   route.fulfill(body=PNG, content_type="image/png"))
        page.on("request", lambda event: calls.append(event.url) if "/api/" in event.url else None)
        page.goto(address())
        grid = page.locator(GRID)
        grid.locator(".pattern-card").first.wait_for()
        for name in ("Phigros", "音游"):
            template = templates[name]
            endpoint = f"/api/patterns/{template['id']}"
            query = f"sourceId={source_id}&rating=mild"
            # Prime the ranking and page before measuring a second visit.
            for alternative in (name, "黑板", name):
                if page.locator(".pattern-main h2").inner_text() != alternative:
                    measure(page, "switch", name=alternative)
            measure(page, "switch", name="黑板")
            switch = measure(page, "switch", name=name)
            status = page.locator(".pattern-match-bar [role=status]")
            expect(status).to_contain_text("找到")
            count = int(re.search(r"[0-9,]+", status.inner_text())[0].replace(",", ""))
            scroll = measure(page, "scroll") if count > (24 if args.before else 120) else None
            if args.before:
                _, http_ms, size = request(f"{endpoint}/matches?{query}&offset=24&limit=24")
            else:
                data, _, _ = request(f"{endpoint}/scores?{query}&floor=0")
                _, http_ms, size = request(f"/api/patterns/cards?{query}",
                                           body={"sha256s": [sha for sha, _ in data["scores"][120:240]]})
            results[name] = {"matches": count, "switch_ms": switch, "scroll_ms": scroll,
                             "card_request_ms": http_ms, "card_bytes": size}

        measure(page, "switch", name="Phigros")
        endpoint = f"/api/patterns/{templates['Phigros']['id']}"
        status = page.locator(".pattern-match-bar [role=status]")
        before = len(calls)
        if args.before:
            results["threshold_ms"] = measure(page, "threshold", value=39)
        else:
            threshold = page.evaluate("""() => {
                const slider = document.querySelector('.pattern-threshold input');
                const grid = document.querySelector('.pattern-match-bar ~ .pattern-grid');
                const card = grid.firstElementChild;
                grid.getBoundingClientRect();
                const now = performance.now();
                slider.value = 39;
                slider.dispatchEvent(new Event('input', {bubbles:true}));
                const dom = performance.now() - now;
                grid.getBoundingClientRect();
                const elapsed = performance.now() - now;
                if (card !== grid.firstElementChild) throw Error('Threshold replaced the cards');
                return {dom, elapsed};
            }""")
            results["threshold_ms"] = round(threshold["elapsed"], 2)
            results["threshold_dom_ms"] = round(threshold["dom"], 2)
            expect(status).to_contain_text("找到")
            page.wait_for_timeout(200)
        results["threshold_requests"] = len(calls) - before

        evidence = ".pattern-main details:first-of-type .pattern-grid"
        results["samples_121_ms"], results["samples_121_http_ms"] = examples(page, evidence)
        page.locator(".pattern-main details > summary").first.click()
        if args.before:
            # Make room under the baseline's 100-example limit after measuring its full examples grid.
            request(f"{endpoint}?{query}", body={
                "sample": {"sha256": templates["Phigros"]["positiveShas"][0], "label": "clear"},
            })
            page.goto(address())
            grid.locator(".pattern-card").first.wait_for()
            measure(page, "switch", name="Phigros")
        else:
            page.locator(".pattern-threshold input").evaluate("""slider => {
                slider.value = 65;
                slider.dispatchEvent(new Event('input', {bubbles:true}));
            }""")
        results["mark_ms"] = round(page.evaluate("""selector => new Promise((resolve, reject) => {
            const candidates = [...document.querySelectorAll(selector + ' .pattern-card:not([hidden]) button')];
            const button = candidates.find(button => (button.getAttribute('aria-label') || '').includes('设为正例'));
            if (!button) return reject(Error('No visible candidate to mark'));
            const now = performance.now();
            const observer = new MutationObserver(() => {
                if (button.getAttribute('aria-label') === '取消正例') {
                    clearTimeout(timer);
                    observer.disconnect();
                    resolve(performance.now() - now);
                }
            });
            const timer = setTimeout(() => {
                observer.disconnect();
                reject(Error('Example was not saved: ' + document.getElementById('toast').textContent));
            }, 10000);
            observer.observe(button, {childList:true});
            button.click();
        })""", GRID), 2)
        results["rematch_ms"] = measure(page, "rematch")

        if not args.before:
            # Walk the real scrolling path until the last matching card has appeared.
            limit = 100
            for _ in range(limit):
                if page.get_by_role("button", name="加载更多", exact=True).is_hidden():
                    break
                measure(page, "scroll")
            else:
                raise AssertionError("No end of template results")
            with page.expect_response(lambda response: "/api/items/" in response.url and "?detail=1" in response.url) as response:
                page.locator(GRID + " .pattern-image").first.click()
            detail = response.value
            assert detail.ok and "analyses" in detail.json()
            page.keyboard.press("Escape")

        cached = getattr(app.patterns, "cache")[source_id][0] if not args.before else None
        started = perf_counter()
        page.goto(address("iPad"))
        grid.locator(".pattern-card").first.wait_for()
        results["subscope_ms"] = round((perf_counter() - started) * 1000, 2)
        results["subscope_rebuilt"] = (app.patterns.cache[source_id][0] is not cached) if cached else True

        # Make a real indexed row visible to the catalog, without creating any album file.
        with closing(app.store.connect()) as db, db:
            sha = "ca" * 32
            now = catalog.utc_now()
            run_id = catalog.latest_asset_run(db, source_id, now) if not args.before else db.execute(
                "SELECT max(id) FROM scan_runs WHERE source_id=?", (source_id,)
            ).fetchone()[0]
            db.execute("""
                INSERT INTO assets(source_id,relative_path,sha256,size_bytes,mtime_ns,extension,media_kind,
                    classifier_supported,state,first_seen_at,last_seen_at,last_seen_run_id,classification_status)
                VALUES (?,'iPad/template-benchmark.jpg',?,1,1,'.jpg','image',1,'active',?,?,?,'pending')
            """, (source_id, sha, now, now, run_id))
            db.execute("""
                INSERT INTO asset_embeddings(source_id,sha256,model_id,dim,vector_f16,indexed_at)
                SELECT source_id,?,model_id,dim,vector_f16,? FROM asset_embeddings
                WHERE source_id=? AND model_id=? LIMIT 1
            """, (sha, now, source_id, clipstral_index.MODEL_ID))
        path = f"{endpoint}/" + ("matches" if args.before else "scores") + f"?{query}&subScope=iPad"
        trace.clear()
        results["background_requests_ms"] = [request(path)[1] for _ in range(6)]
        results["background_ms"] = max(results["background_requests_ms"])
        if not args.before:
            results["background_breakdown_ms"] = list(trace)
        if not args.before:
            expect(page.get_by_role("button", name="有新图片进来，点此更新", exact=True)).to_be_visible(timeout=15000)

            template = templates["Phigros"]
            positives, negatives = template["positiveShas"], template["negativeShas"]
            used = set(positives) | set(negatives)
            with closing(app.store.connect_readonly()) as db:
                candidates = [row[0] for row in db.execute("""
                    SELECT DISTINCT e.sha256 FROM asset_embeddings e JOIN assets a
                        ON a.source_id=e.source_id AND a.sha256=e.sha256 AND a.state='active'
                    WHERE e.source_id=? AND e.model_id=? ORDER BY e.sha256
                """, (source_id, clipstral_index.MODEL_ID)) if row[0] not in used]
            positive_500 = (positives + candidates)[:500]
            positive_set = set(positive_500)
            extra_negatives = [sha for sha in candidates if sha not in positive_set]
            negative_500 = (negatives + extra_negatives)[:500]
            request(f"{endpoint}?{query}", body={"positiveShas": positive_500[:500 - len(negatives)]})
            page.goto(address())
            grid.locator(".pattern-card").first.wait_for()
            measure(page, "switch", name="Phigros")
            results["samples_500_ms"], results["samples_500_http_ms"] = examples(page, evidence)
            request(f"{endpoint}?{query}", body={"positiveShas": positive_500, "negativeShas": negative_500})
            cold = PatternTemplates(app.patterns.ocr_index_path)
            with closing(app.store.connect_readonly()) as db:
                started = perf_counter()
                matches, _ = cold.match(db, source_id, "", template["id"], 0.4, "mild")
                results["cold_500_each_ms"] = round((perf_counter() - started) * 1000, 2)
            results["cold_500_each_matches"] = len(matches)
        browser.close()
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", required=True, type=Path)
    parser.add_argument("--ocr-index", required=True, type=Path)
    parser.add_argument("--app-root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--before", action="store_true")
    parser.add_argument("--visibility-recheck", action="store_true", help="Remeasure example opening and background refresh only")
    args = parser.parse_args()
    sys.path.insert(0, str(args.app_root.resolve() / "wsl"))
    from review_server import ReviewApplication

    with TemporaryDirectory(prefix="template-benchmark-") as directory:
        root = Path(directory)
        catalog_path, ocr_path = root / "catalog.sqlite3", root / "ocr.sqlite3"
        backup(args.catalog, catalog_path)
        backup(args.ocr_index, ocr_path)
        with closing(sqlite3.connect(catalog_path)) as db:
            source_id, identity = db.execute("SELECT id,identity FROM sources WHERE linux_root LIKE '%/Main'").fetchone()
        app = ReviewApplication({
            "port": 0, "token": "template-benchmark-disposable-token" * 2, "database": str(catalog_path),
            "sourceIdentity": identity, "taxonomyPath": str(args.app_root / "config/taxonomy.json"),
            "runtimeRoot": str(root / "runtime"), "previewRoot": str(root / "preview"),
            "trashRoot": str(root / "trash"), "ocrIndexPath": str(ocr_path), "windowsEntry": "unused.ps1",
        })
        with closing(app.store.connect_readonly()) as db:
            templates = {item["name"]: item for item in app.patterns.list(db, source_id)}
        worker = threading.Thread(target=app.run, daemon=True)
        worker.start()
        for _ in range(200):
            if app.server:
                break
            sleep(.01)
        try:
            print(json.dumps(exercise(args, app, source_id, templates,
                                      f"http://127.0.0.1:{app.server.server_port}"), ensure_ascii=False, indent=2))
        finally:
            app.server.shutdown()
            worker.join(3)


if __name__ == "__main__":
    main()
