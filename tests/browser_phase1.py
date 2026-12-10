"""Read-only Chromium acceptance for Phase 1. All images and API data are synthetic.

Run after restarting review, against the installed review UI:
    python tests/browser_phase1.py
Use --baseline to measure the committed Phase 1 starting point too.
"""

import argparse
import asyncio
import copy
import json
import re
import subprocess
from urllib.parse import urlparse

from playwright.async_api import async_playwright, expect

from browser_smoke import CONFIG, PHOTO_STANDARD, PNG, Recorder, ROOT, api_handler, gallery_item, ocr_succeeded_analysis, org


SIZE_CASES = [(1440, 900), (390, 844), (320, 800)]
THEMES = ["graphite", "midnight", "paper"]
FIRST = "1".zfill(64)
SECOND = "2".zfill(64)
LONG_NAME = "长文件名" * 160 + ".png"


def test_items():
    items = [
        gallery_item(str(index).zfill(64), f"fixture/{LONG_NAME if index == 1 else index}.png",
                     "classified", standard=PHOTO_STANDARD, organization=org("photo", "照片", "manual", "done"))
        for index in range(1, 73)
    ]
    for item in items:
        item.update(width=1200, height=3200, mtimeNs=1714560000000000000,
                    metadata={"status": "ok", "taken_at": "2024-05-01", "width": 1200, "height": 3200})
    for item in items[:2]:
        item.update(manualPrivacy="normal", projection={
            "projectedSensitivity": "normal", "sources": {"ocrPrivacyClues": ["phone_number_candidate"]}
        })
        analysis = ocr_succeeded_analysis()
        analysis["result"].update(recognizedTextPersisted=True, ocrStats={"meanConfidence": 0.91})
        item["analyses"] = [analysis]
    return items


async def read_metrics(page, width):
    return await page.evaluate("""(width) => {
      const select = id => document.querySelector(id);
      const bound = id => {
        const rect = select(id).getBoundingClientRect();
        return { x: Math.round(rect.x), width: Math.round(rect.width), inView:
          rect.left >= 0 && rect.right <= width && rect.top >= 0 && rect.bottom <= innerHeight };
      };
      return {
        documentWidth: document.documentElement.scrollWidth,
        lightboxWidth: select('#lightbox .lightbox-top').scrollWidth,
        sidebarHeight: select('.sidebar').scrollHeight,
        sidebarContent: Math.ceil(Math.max(...Array.from(select('.sidebar').children).filter(node => node.getClientRects().length)
          .map(node => node.getBoundingClientRect().bottom)) - select('.sidebar').getBoundingClientRect().top
          + parseFloat(getComputedStyle(select('.sidebar')).paddingBottom)),
        privacyY: Math.round(select('#privacy-blur-toggle').getBoundingClientRect().top),
        stripCount: select('#lightbox-filmstrip').childElementCount,
        stripWidth: select('#lightbox-filmstrip').clientWidth,
        stripScrollWidth: select('#lightbox-filmstrip').scrollWidth,
        controls: ['#lightbox-close', '#lightbox-detail', '#lightbox-prev', '#lightbox-next'].map(bound)
      };
    }""", width)


async def contrast_metrics(page):
    return await page.evaluate("""() => {
      const tokens = getComputedStyle(document.body);
      const luminance = rgb => {
        const srgb = rgb.startsWith('#')
          ? rgb.slice(1).match(/../g).map(value => parseInt(value, 16))
          : rgb.match(/\\d+/g).slice(0, 3).map(Number);
        const linear = srgb.map(value => {
          const channel = value / 255;
          return channel <= 0.04045 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4;
        });
        return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2];
      };
      const ratio = (first, second) => {
        const [dark, light] = [luminance(first), luminance(second)].sort((a, b) => a - b);
        return Math.round((light + .05) / (dark + .05) * 100) / 100;
      };
      const token = name => tokens.getPropertyValue('--' + name).trim();
      const input = getComputedStyle(document.querySelector('#gallery-search'));
      const selected = getComputedStyle(document.querySelector('#space-switch button[aria-pressed="true"]'));
      return {
        successContrast: ratio(token('ok'), token('surface')),
        inputContrast: ratio(input.borderTopColor, input.backgroundColor),
        focusContrast: ratio(token('accent'), token('surface')),
        selectedContrast: ratio(selected.borderTopColor, token('bg'))
      };
    }""")


async def sidebar_content_height(page):
    return await page.locator("#detail-sidebar").evaluate("""el => Math.ceil(
      Math.max(...Array.from(el.children).filter(node => !node.hidden).map(node => node.getBoundingClientRect().bottom))
        - el.getBoundingClientRect().top + parseFloat(getComputedStyle(el).paddingBottom))""")


async def check_page(browser, origin, width, height, theme, baseline_assets):
    context = await browser.new_context(viewport={"width": width, "height": height})
    page = await context.new_page()
    page.set_default_timeout(6000)
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    await page.add_init_script(f"localStorage.setItem('image-library-console-theme', '{theme}')")
    items = test_items()
    lookup = {item["sha256"]: item for item in items}
    recorder = Recorder()
    ocr_reads = []
    original_reads = []
    undo_calls = []
    requested_spaces = []

    async def route_request(route):
        url = urlparse(route.request.url)
        path = url.path
        method = route.request.method
        if method != "GET":
            if path == "/api/undo" and method == "POST":
                undo_calls.append(route.request.post_data_json)
                return await route.fulfill(json={"reverted": 1})
            return await route.abort()
        if url.netloc != urlparse(origin).netloc:
            return await route.abort()
        if path in {"/", "/app.js", "/styles.css"}:
            if baseline_assets:
                content, content_type = baseline_assets[path]
                return await route.fulfill(body=content, content_type=content_type)
            return await route.continue_()
        if path.startswith(("/thumb/", "/original/")):
            if path.startswith("/original/"):
                original_reads.append(path.rsplit("/", 1)[-1])
            return await route.fulfill(body=PNG, content_type="image/png")
        if path == "/api/config":
            config = copy.deepcopy(CONFIG)
            config["organization"]["categories"] += [{"key": "game", "label": "游戏"}, {"key": "meme", "label": "表情包"}]
            return await route.fulfill(json=config)
        if path == "/api/gallery":
            requested_spaces.append(url.query)
            return await route.fulfill(json={"total": len(items), "items": items})
        if path.startswith("/api/items/"):
            parts = path.split("/")
            sha = parts[3]
            if len(parts) == 5 and parts[4] == "ocr-snippets":
                ocr_reads.append(sha)
                return await route.fulfill(json={"lines": ["合成文字片段"]})
            if len(parts) == 5 and parts[4] == "exif":
                return await route.fulfill(json={"tags": {"Make": "Fixture"}})
            return await route.fulfill(json=lookup[sha])
        if path == "/api/albums":
            return await route.fulfill(json={"categories": [
                dict(cat, count=9) for cat in CONFIG["organization"]["categories"]], "allCover": None})
        if path.startswith("/api/"):
            return await api_handler(route, recorder)
        return await route.abort()

    await page.route("**/*", route_request)
    await page.goto(origin + "/?token=synthetic-token")
    card = page.locator(f'#gallery-grid .gallery-card[data-sha="{FIRST}"]')
    second = page.locator(f'#gallery-grid .gallery-card[data-sha="{SECOND}"]')
    await card.wait_for()
    await card.focus()
    await page.keyboard.press("Space")
    await page.locator("#lightbox").wait_for()
    assert await page.locator("#lightbox-counter").inner_text() == "1 / 72"
    metrics = await read_metrics(page, width)
    metrics.update(await contrast_metrics(page))
    metrics.update(viewport=f"{width}×{height}", theme=theme)
    if baseline_assets:
        await page.keyboard.press("Escape")
        await card.click()
        await page.locator("#detail-view").wait_for()
        metrics["detailInfoHeight"] = await sidebar_content_height(page)
        await context.close()
        return metrics

    assert metrics["documentWidth"] == width and metrics["lightboxWidth"] <= width, metrics
    assert all(control["inView"] for control in metrics["controls"]), metrics
    assert 1 < metrics["stripCount"] <= 11
    assert metrics["successContrast"] >= 4.5, metrics
    for key in ["inputContrast", "focusContrast", "selectedContrast"]:
        assert metrics[key] >= 3, metrics
    assert await page.locator("#lightbox-title").inner_text() == "文字隐私线索"
    assert not await page.locator("#lightbox-summary").inner_text()
    assert FIRST not in original_reads
    assert await page.evaluate("document.activeElement.id") == "lightbox-close"
    await page.locator("#lightbox-zoom-out").focus()
    await page.keyboard.press("Shift+Tab")
    assert await page.evaluate("document.activeElement.matches('.lightbox-film-item')")
    await page.keyboard.press("Tab")
    assert await page.evaluate("document.activeElement.id") == "lightbox-zoom-out"
    await page.locator("#lightbox-reveal").click()
    assert LONG_NAME in await page.locator("#lightbox-title").inner_text()
    assert (await read_metrics(page, width))["lightboxWidth"] <= width
    await page.keyboard.press("ArrowRight")
    assert await page.locator("#lightbox-shield").is_visible()
    await page.evaluate("selectLightboxIndex(35)")
    middle = await read_metrics(page, width)
    assert middle["stripCount"] == 11
    if width < 500:
        assert middle["stripScrollWidth"] > middle["stripWidth"] and middle["documentWidth"] == width
    await page.evaluate("selectLightboxIndex(1)")
    assert not await card.evaluate("el => el.classList.contains('is-revealed')")
    await page.keyboard.press("ArrowLeft")
    assert await page.locator("#lightbox-shield").is_visible()
    await page.locator("#lightbox-reveal").click()
    await page.locator("#lightbox-note-btn").click()
    note = page.locator("#lightbox-note-input")
    await note.press("u")
    assert not undo_calls
    await note.press("j")
    assert await page.locator("#lightbox-counter").inner_text() == "1 / 72"
    await page.locator("#lightbox-close").focus()
    await page.evaluate("""() => {
      pushUndo([{sha256: state.lightbox.items[0].sha256, historyId: 1}], 'organization', '合成撤销');
      document.activeElement.dispatchEvent(new KeyboardEvent('keydown', {key: 'u', isComposing: true, bubbles: true}));
    }""")
    assert not undo_calls
    async with page.expect_response(lambda response: response.url.endswith("/api/undo")):
        await page.keyboard.press("u")
    assert len(undo_calls) == 1
    await page.keyboard.press("Escape")
    assert await card.evaluate("el => document.activeElement === el && !el.classList.contains('is-revealed')")

    privacy = page.locator("#privacy-blur-toggle")
    assert (await privacy.bounding_box())["y"] < 120
    await privacy.click()
    assert await privacy.get_attribute("aria-pressed") == "false"
    await page.keyboard.press("p")
    assert await privacy.get_attribute("aria-pressed") == "true"
    await page.locator('[data-grid-fit="contain"]').click()
    assert await second.locator("img").evaluate("el => getComputedStyle(el).objectFit") == "contain"
    await page.reload()
    await second.wait_for()
    assert await second.locator("img").evaluate("el => getComputedStyle(el).objectFit") == "contain"
    await page.locator('[data-grid-fit="cover"]').click()
    assert await second.locator("img").evaluate("el => getComputedStyle(el).objectFit") == "cover"
    await card.focus()
    await page.keyboard.press("Space")
    await page.locator("#lightbox-detail").click()
    await page.locator("#detail-path").wait_for()
    assert await page.locator("#detail-path").inner_text() == "文字隐私线索"
    assert not await page.locator("#analysis-tools").is_visible()
    assert not ocr_reads
    await page.locator("#detail-privacy-reveal").click()
    await page.locator("#detail-text-privacy > summary").click()
    await expect(page.locator("#detail-ocr-snippets")).to_have_text("合成文字片段")
    assert ocr_reads == [FIRST]
    await page.locator("#detail-text-privacy > summary").click()
    await page.locator("#analysis-tools > summary").click()
    await page.locator("#detail-exif > summary").click()
    await expect(page.locator("#detail-exif-values")).to_have_text("Make: Fixture")
    await page.locator("#analysis-tools > summary").click()
    metrics["detailInfoHeight"] = await sidebar_content_height(page)
    await page.locator("#detail-back").click()
    await card.wait_for()
    assert not await card.evaluate("el => el.classList.contains('is-revealed')")
    await card.locator(".privacy-shield-btn").click()
    await page.locator('[data-browse="list"]').click()
    await page.locator(".gallery-list-row").first.wait_for()
    assert await page.locator(".gallery-list-placeholder").first.is_visible()
    await page.locator('[data-browse="timeline"]').click()
    await expect(page.locator("#gallery-view")).to_have_attribute("data-browse", "timeline")
    await page.go_back()
    await page.locator(".gallery-list-row").first.wait_for()
    await page.go_forward()
    await expect(page.locator("#gallery-view")).to_have_attribute("data-browse", "timeline")
    await page.reload()
    await expect(page.locator("#gallery-view")).to_have_attribute("data-browse", "timeline")
    await page.locator('[data-browse="grid"]').click()
    await card.wait_for()
    await card.locator(".privacy-shield-btn").click()
    await page.locator('[data-space="all"]').click()
    await card.locator(".privacy-shield-btn").wait_for()
    assert any("space=all" in request for request in requested_spaces)
    if width <= 760:
        await page.locator("#sidebar-menu-toggle").click()
    maintenance = page.locator(".sidebar-tools")
    assert not await maintenance.evaluate("el => el.open")
    await maintenance.locator("summary").click()
    assert await maintenance.locator('[data-view="archive"]').is_visible()
    for index, view in enumerate(["archive", "insights", "output", "tasks"]):
        await maintenance.locator(f'[data-view="{view}"]').click()
        await page.locator(f"#{view}-view").wait_for()
        await expect(page).to_have_url(re.compile(r"[?&]view=" + view + r"(?:&|$)"))
        await page.reload()
        await page.locator(f"#{view}-view").wait_for()
        if index != 3:
            if width <= 760:
                await page.locator("#sidebar-menu-toggle").click()
            await maintenance.locator("summary").click()

    assert not errors, errors
    await context.close()
    return metrics


def committed_assets():
    paths = {"/": ("index.html", "text/html; charset=utf-8"),
             "/app.js": ("app.js", "application/javascript"),
             "/styles.css": ("styles.css", "text/css")}
    return {
        path: (subprocess.check_output(["git", "show", "72c8197:review-ui/" + name], cwd=ROOT), media)
        for path, (name, media) in paths.items()
    }


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--origin", default="http://127.0.0.1:8910")
    parser.add_argument("--baseline", action="store_true")
    args = parser.parse_args()
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch()
        if args.baseline:
            assets = committed_assets()
            for width, height in SIZE_CASES:
                data = await check_page(browser, args.origin, width, height, "graphite", assets)
                print(json.dumps({"baseline": data}, ensure_ascii=False), flush=True)
        for width, height in SIZE_CASES:
            for theme in THEMES:
                data = await check_page(browser, args.origin, width, height, theme, None)
                print(json.dumps({"passed": data}, ensure_ascii=False), flush=True)
        await browser.close()


if __name__ == "__main__":
    asyncio.run(main())
