"""Check score bands and their timings in Chromium using a temporary catalog copy."""

import argparse
from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3
import sys
from tempfile import TemporaryDirectory
import threading
from time import sleep

from playwright.sync_api import sync_playwright, expect

from benchmark_patterns import backup, GRID
from browser_smoke import PNG

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "wsl"))

from review_server import ReviewApplication


TIME_CHANGE = """({button, selector, min}) => new Promise((resolve, reject) => {
    const started = performance.now();
    const observer = new MutationObserver(() => {
        const target = document.querySelector(selector);
        if (target?.querySelectorAll('.pattern-card').length >= min) {
            observer.disconnect();
            clearTimeout(timer);
            resolve(performance.now() - started);
        }
    });
    const timer = setTimeout(() => {
        observer.disconnect();
        reject(Error("Cards didn't appear in " + selector));
    }, 10000);
    observer.observe(document.querySelector('.pattern-main'), {childList:true, subtree:true});
    const control = [...document.querySelectorAll(button.selector)].find(node => node.textContent === button.name);
    if (!control) {
        clearTimeout(timer);
        observer.disconnect();
        reject(Error('Missing ' + button.name));
        return;
    }
    control.click();
})"""


def settle(page):
    page.evaluate("() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))")


def exercise(args, app, source_id):
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 990})
        page.set_default_timeout(12000)
        page.route(re.compile(r"/(thumb|original|hq)/"), lambda route:
                   route.fulfill(body=PNG, content_type="image/png"))
        requests = []
        bugs = []
        page.on("request", lambda event: requests.append(event.url) if "/api/patterns/" in event.url else None)
        page.on("pageerror", lambda error: bugs.append(str(error)))
        page.goto(f"http://127.0.0.1:{app.server.server_port}/?view=patterns&library={source_id}&rating=mild")
        page.locator(GRID + " .pattern-card").first.wait_for()
        page.locator(".pattern-tree").get_by_role("button", name="Phigros", exact=True).click()
        expect(page.locator(".pattern-main h2")).to_have_text("Phigros")
        page.locator(GRID + " .pattern-card").first.wait_for()
        settle(page)
        scores_before = sum("/scores" in url for url in requests)
        switched = page.evaluate(TIME_CHANGE, {
            "selector": ".pattern-bands", "min": 18,
            "button": {"selector": ".pattern-match-bar button", "name": "分段抽查"},
        })
        sections = page.locator(".pattern-band")
        assert sections.count() == 12
        assert all(count <= 6 for count in sections.evaluate_all(
            "sections => sections.map(section => section.querySelectorAll('.pattern-card').length)"
        ))

        selected = page.locator(".pattern-band .pattern-card")
        sample_ids = selected.evaluate_all("""cards => cards.filter(card =>
            [...card.querySelectorAll('button')].some(button => (button.getAttribute('aria-label') || '').includes('设为正例')))
            .slice(0,3).map(card => card.querySelector('[data-sample-sha]').dataset.sampleSha)""")
        assert len(sample_ids) == 3
        positions = selected.element_handles()
        for sha in sample_ids:
            controls = page.locator(f'.pattern-band [data-sample-sha="{sha}"]')
            controls.get_by_role("button", name=re.compile("设为正例")).click()
            expect(controls.get_by_role("button", name="取消正例")).to_be_visible()
        assert selected.count() == len(positions)
        assert all(card.evaluate("(el, index) => document.querySelectorAll('.pattern-band .pattern-card')[index] === el", i)
                   for i, card in enumerate(positions))
        expect(page.get_by_text("例图已改动 3 张 ·", exact=True)).to_be_visible()
        assert sum("/scores" in url for url in requests) == scores_before
        if args.screenshots:
            page.screenshot(path=args.screenshots / "01-labelled-in-place.png")

        refresh = page.get_by_role("button", name="重新匹配", exact=True)
        refresh.click()
        expect(page.locator(".pattern-match-bar [role=status]")).to_contain_text("找到")
        assert sum("/scores" in url for url in requests) == scores_before + 1
        for sha in sample_ids:
            expect(page.locator(f'.pattern-band [data-sample-sha="{sha}"]')).to_have_count(0)

        available = sections.evaluate_all("""sections => sections
            .filter(section => section.querySelector('.pattern-band-heading button'))
            .map(section => ({
                low: Number(section.dataset.low),
                count: Number(section.querySelector('h3').textContent.split('·')[1].replace(/[^0-9]/g,''))
            }))""")
        assert available, "No band could be expanded"
        chosen = min(available, key=lambda band: abs(band["count"] - 143))
        band = page.locator(f'.pattern-band[data-low="{chosen["low"]}"]')
        band.scroll_into_view_if_needed()
        settle(page)
        expanded = page.evaluate(TIME_CHANGE, {
            "selector": f'.pattern-band[data-low="{chosen["low"]}"]', "min": chosen["count"],
            "button": {"selector": f'.pattern-band[data-low="{chosen["low"]}"] button', "name": "查看全部"},
        })
        expect(band.locator(".pattern-card")).to_have_count(chosen["count"])
        if args.screenshots:
            page.screenshot(path=args.screenshots / "02-expanded-band.png")
        band.get_by_role("button", name="收起", exact=True).click()
        expect(band.locator(".pattern-card")).to_have_count(6)

        divider = page.locator(".pattern-band-divider")
        slider = page.locator(".pattern-threshold input")
        slider.evaluate("""slider => {
            slider.value = 78;
            slider.dispatchEvent(new Event('input', {bubbles:true}));
        }""")
        expect(divider).to_contain_text("78%")
        old_position = divider.evaluate("element => element.closest('.pattern-band')?.dataset.low")
        slider.evaluate("""slider => {
            slider.value = 55;
            slider.dispatchEvent(new Event('input', {bubbles:true}));
        }""")
        expect(divider).to_contain_text("55%")
        assert divider.evaluate("element => element.closest('.pattern-band')?.dataset.low") != old_position
        divider.scroll_into_view_if_needed()
        if args.screenshots:
            page.screenshot(path=args.screenshots / "03-threshold-divider.png")
        page.locator(".pattern-band-floor input").fill("75")
        page.locator(".pattern-band-floor input").press("Tab")
        expect(sections).to_have_count(5)
        assert sum("/scores" in url for url in requests) == scores_before + 1
        assert not bugs, bugs
        browser.close()
        return {"switch_ms": round(switched, 2), "expand_ms": round(expanded, 2), "expanded_band_items": chosen["count"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", required=True, type=Path)
    parser.add_argument("--ocr-index", required=True, type=Path)
    parser.add_argument("--screenshots", type=Path)
    args = parser.parse_args()
    if args.screenshots:
        args.screenshots.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="pattern-bands-browser-") as directory:
        root = Path(directory)
        catalog = root / "catalog.sqlite3"
        ocr = root / "ocr.sqlite3"
        backup(args.catalog, catalog)
        backup(args.ocr_index, ocr)
        with closing(sqlite3.connect(catalog)) as db:
            source_id, identity = db.execute("SELECT id,identity FROM sources WHERE linux_root LIKE '%/Main'").fetchone()
        app = ReviewApplication({
            "port": 0, "token": "pattern-bands-disposable-review-token" * 2,
            "database": str(catalog), "sourceIdentity": identity, "taxonomyPath": str(ROOT / "config/taxonomy.json"),
            "runtimeRoot": str(root / "runtime"), "previewRoot": str(root / "preview"),
            "trashRoot": str(root / "trash"), "ocrIndexPath": str(ocr), "windowsEntry": "unused.ps1",
        })
        worker = threading.Thread(target=app.run, daemon=True)
        worker.start()
        for _ in range(200):
            if app.server:
                break
            sleep(.01)
        try:
            report = exercise(args, app, source_id)
            print(json.dumps(report, ensure_ascii=False, indent=2), flush=True)
            assert report["switch_ms"] < 100 and report["expand_ms"] < 100, report
        finally:
            app.server.shutdown()
            worker.join(3)


if __name__ == "__main__":
    main()
