"""Drive the v2 transfer controls and real task queue against disposable libraries."""

import argparse
import asyncio
from contextlib import closing
from io import BytesIO
from pathlib import Path
import re
import tempfile
import threading
import time

from PIL import Image
from playwright.async_api import async_playwright, expect

from test_library_transfers import Sandbox
import catalog
import clipstral_index
import semantic_index


TOTAL = 90


async def exercise(page, box, folder):
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    await page.goto(f"http://127.0.0.1:{box.app.server.server_port}/?library={box.from_id}")
    move = page.locator("#bulk-transfer")
    await expect(move).to_be_disabled()
    card = page.locator(".photo-card").first
    await card.click()
    await page.locator("#viewer-edit").click()
    editor = page.locator(".copy-editor")
    await editor.get_by_role("button", name="右转").click()
    async with page.expect_download() as download:
        await editor.get_by_role("button", name="下载 PNG").click()
    with Image.open(await (await download.value).path()) as edited:
        assert edited.size == (64, 96)
        assert not edited.getexif()
    await editor.get_by_role("button", name="重置", exact=True).click()
    await editor.get_by_role("button", name="关闭").click()
    await page.keyboard.press("Escape")
    assert len(list(box.source.rglob("*.png"))) == TOTAL

    await card.click(modifiers=["Control"])
    await expect(move).to_be_enabled()
    await card.click()
    await page.locator("#viewer-pick").click()
    await page.keyboard.press("Escape")
    await expect(move).to_be_disabled()
    await page.keyboard.press("Escape")

    await page.locator('button[data-workspace="organize"]').click()
    # Picks outside the new filter must never be passed to the privacy write.
    await page.locator("#select-results").click()
    await page.locator("#source-app").click()
    await page.get_by_role("checkbox", name="QQ", exact=True).check()
    await page.get_by_role("checkbox", name="X", exact=True).check()
    await expect(page.locator("#active-query-label")).to_contain_text("2 张")
    await page.locator("#source-close").click()
    await expect(page.locator("#bulk-count")).to_contain_text(f"已选 {TOTAL} 张")
    await expect(page.locator("#bulk-scope")).to_contain_text("本次处理 2 张")
    await page.locator("#bulk-review").click()
    await expect(page.locator("#bulk-scope")).to_contain_text(f"本次处理 {TOTAL} 张")
    await page.locator("#bulk-review").click()
    await expect(page.locator("#bulk-scope")).to_contain_text("本次处理 2 张")
    if folder:
        await page.screenshot(path=folder / "00-organize.png")
    # A comparison opened while these files were visible must not show their
    # old pixels or names after another window changes their rating.
    peer = await page.context.new_page()
    peer.set_default_timeout(12000)
    await peer.goto(page.url)
    await peer.locator("#select-results").click()
    await peer.locator(".photo-card").first.click()
    await peer.locator("#viewer-picks").click()
    await peer.locator("#viewer-compare").click()
    await expect(peer.locator(".compare-picture")).to_have_count(2)
    async with peer.expect_response(re.compile(r"/original/.*rating=safe")) as original:
        await peer.locator(".compare-toolbar").get_by_role("button", name="原大").click()
    checked = peer.locator('.compare-stage[aria-busy="false"]')
    await expect(checked).to_have_count(2)
    await expect(peer.locator(".compare-picture")).to_have_count(2)
    # Keep an unsaved edit of the same selection open across a privacy change.
    draft = await page.context.new_page()
    draft.set_default_timeout(12000)
    await draft.goto(page.url)
    await draft.locator(".photo-card").first.click()
    async with draft.expect_response(re.compile(r"/sanitized/.*rating=safe")) as clean:
        await draft.locator("#viewer-edit").click()
    editing = draft.locator(".copy-editor")
    await editing.get_by_role("button", name="右转").click()
    await expect(editing.locator("canvas")).to_have_attribute("width", "64")
    await expect(editing.get_by_role("button", name="复制图片")).to_be_visible()
    await page.bring_to_front()
    await page.locator('button[data-workspace="browse"]').click()
    await page.locator("#bulk-private").click()
    await expect(page.locator("#toast")).to_contain_text("设为私密 · 2 张")
    assert box.rows("SELECT count(*) FROM manual_privacy_state WHERE tag='nsfw'")[0][0] == 2
    await peer.bring_to_front()
    assert (await peer.request.get((await original.value).url)).status == 404
    await expect(peer.locator(".compare-picture")).to_have_count(0)
    await expect(checked).to_have_count(2)
    await expect(peer.locator(".compare-name")).to_have_text(["", ""])
    await peer.close()
    await draft.bring_to_front()
    assert (await draft.request.get((await clean.value).url)).status == 404
    await expect(editing.get_by_text("当前分级或展示保护下无法编辑这张照片")).to_be_visible()
    await expect(editing.locator("canvas")).to_be_hidden()
    await expect(editing.get_by_role("button", name="复制图片")).to_be_hidden()
    await expect(editing.get_by_role("button", name="下载 PNG")).to_be_hidden()
    await page.bring_to_front()
    await page.locator('button[data-rating="all"]').click()
    await expect(page.locator("#active-query-label")).to_contain_text("2 张")
    await card.click()
    await expect(page.locator("#viewer-reveal")).to_be_enabled()
    await expect(page.locator("#viewer-edit")).to_be_hidden()
    await page.keyboard.press("Escape")
    await page.locator("#shield-toggle").click()
    await card.click()
    await page.locator("#viewer-edit").click()
    await expect(editor.get_by_role("button", name="右转")).to_be_visible()
    await expect(editor.get_by_role("button", name="复制图片")).to_be_hidden()
    await editor.get_by_role("button", name="关闭").click()
    await page.keyboard.press("Escape")
    await page.locator("#shield-toggle").click()
    await page.locator('button[data-rating="safe"]').click()
    await page.keyboard.press("Control+z")
    await expect(page.locator("#toast")).to_contain_text("已撤回「设为私密」2 张")
    assert box.rows("SELECT count(*) FROM manual_privacy_state WHERE tag='nsfw'")[0][0] == 0
    await draft.bring_to_front()
    await expect(editing.locator("canvas")).to_be_visible()
    async with draft.expect_download() as restored:
        await editing.get_by_role("button", name="下载 PNG").click()
    with Image.open(await (await restored.value).path()) as rotated:
        assert rotated.size == (64, 96)
    await draft.close()
    await page.bring_to_front()

    await page.locator("#explore-nav > summary").click()
    await page.locator("#explore-nav").get_by_role("button", name="找同类", exact=True).click()
    entry = page.locator("#patterns-workbench").get_by_role("button", name="移到其他图库…", exact=True)
    await expect(entry).to_be_enabled()
    await page.locator(".pattern-transfer-select input").first.check()
    await entry.click()
    dialog = page.locator("#transfer-dialog")
    await expect(dialog.get_by_role("radio", name="已选的 1 张")).to_be_checked()
    await dialog.get_by_role("radio", name=re.compile("此相册全部匹配")).check()
    await dialog.get_by_label("图库", exact=True).select_option(str(box.to_id))
    await dialog.get_by_label("子文件夹", exact=True).select_option("Arcaea")
    await dialog.get_by_role("radio", name="展平").check()
    await dialog.get_by_role("checkbox", name=re.compile("记住为")).check()
    await dialog.get_by_role("button", name="预览移动").click()
    await expect(dialog.get_by_role("heading", name=re.compile(f"将 {TOTAL} [项张]移到 Rhythm . Arcaea"))).to_be_visible()
    await dialog.get_by_text("匹配分最低的 12 张").click()
    await page.wait_for_function("""() => {
        const images = [...document.querySelectorAll('.transfer-strip img')];
        return images.length === 12 && images.every((image) => image.naturalWidth > 0);
    }""")
    if folder:
        await page.screenshot(path=folder / "01-preview.png")

    await dialog.get_by_role("button", name=re.compile(f"^移动 {TOTAL} [项张]$")).click()
    await expect(dialog.get_by_text(re.compile(r"已处理 [1-9][0-9]* / 90"))).to_be_visible()
    if folder:
        await page.screenshot(path=folder / "02-moving.png")
    await dialog.get_by_role("button", name="停止", exact=True).click()
    await expect(dialog.get_by_role("button", name="继续移动")).to_be_visible()
    stopped = box.rows("SELECT count(*) FROM library_transfer_items WHERE status='done'")[0][0]
    assert 0 < stopped < TOTAL, stopped
    if folder:
        await page.screenshot(path=folder / "03-stopped.png")
    await dialog.get_by_role("button", name="关闭", exact=True).click()
    await entry.click()
    await expect(dialog.get_by_text(re.compile(f"Rhythm / Arcaea .*待处理 {TOTAL - stopped} "))).to_be_visible()
    await dialog.get_by_role("button", name="继续移动").click()
    toast = page.locator("#toast")
    await expect(toast).to_contain_text(re.compile(f"已移动 {TOTAL} [项张]到 Rhythm / Arcaea"), timeout=25000)
    await expect(toast.get_by_role("button", name="撤回", exact=True)).to_be_visible()
    await expect(page.get_by_role("button", name="移到 Rhythm / Arcaea", exact=True)).to_be_disabled()
    if folder:
        await page.screenshot(path=folder / "04-complete.png")
    assert not list(box.source.rglob("*.png"))
    assert len(list(box.target.rglob("*.png"))) == TOTAL

    await page.locator("#open-history").click()
    history = page.locator("#history-panel")
    await history.get_by_role("button", name="图库移动", exact=True).click()
    await history.get_by_text(re.compile(f"^已移动 {TOTAL} [项张] · Rhythm / Arcaea$")).click()
    await history.get_by_role("button", name="撤回这项").first.click()
    await expect(toast).to_contain_text("这项移动已撤回")
    assert len(list(box.source.rglob("*.png"))) == 1
    await history.get_by_role("button", name="撤回整批").click()
    await expect(history.get_by_text("已撤回 · Rhythm / Arcaea", exact=True)).to_be_visible(timeout=25000)
    if folder:
        await page.screenshot(path=folder / "05-reverted.png")
    assert len(list(box.source.rglob("*.png"))) == TOTAL
    assert len(list(box.target.rglob("*.png"))) == 1
    assert box.rows("SELECT * FROM transferred_contents") == []
    assert box.rows("SELECT status FROM library_transfers") == [("reverted",)]
    assert not errors, errors
    print(f"浏览器通过：已选按钮、预览、移动、停止（剩 {TOTAL - stopped} 项）、继续、完成、单项撤回、整批撤回")


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--screenshots", type=Path)
    args = parser.parse_args()
    if args.screenshots:
        args.screenshots.mkdir(parents=True, exist_ok=True)
    blob = BytesIO()
    Image.new("RGB", (96, 64), (68, 92, 154)).save(blob, format="PNG")
    image = blob.getvalue() + b"0" * 1_048_576
    files = [(f"iPad/picture-{i:03}.png", image + str(i).encode()) for i in range(TOTAL)]
    with tempfile.TemporaryDirectory(prefix="browser-transfer-gate-") as directory:
        box = Sandbox(Path(directory), files, [("Arcaea/picture-000.png", files[0][1])])
        shas = [box.sha(path) for path, _ in files]
        thumbnail = Image.new("RGB", (96, 64), (68, 92, 154))
        for sha in shas:
            thumbnail.save(box.app.thumbnail_root / f"{sha}.jpg")
        with closing(box.store.connect()) as db, db:
            db.executemany("""INSERT OR REPLACE INTO asset_metadata
                (source_id,sha256,status,extractor_version,source_app,extracted_at)
                VALUES (?,?,'ok',1,?,'now')""", [(box.from_id, shas[0], "QQ"), (box.from_id, shas[1], "X")])
            semantic_index.upsert_embeddings(db, box.from_id, clipstral_index.MODEL_ID,
                                             [(sha, [1, 0]) for sha in shas], catalog.utc_now())
        with closing(box.store.connect()) as db:
            box.app.patterns.save(db, box.from_id, None, {"name": "Arcaea", "positiveShas": [shas[0]]})
        thread = threading.Thread(target=box.app.run, daemon=True)
        thread.start()
        for _ in range(200):
            if box.app.server:
                break
            time.sleep(.01)
        assert box.app.server
        try:
            async with async_playwright() as playwright:
                browser = await playwright.chromium.launch()
                context = await browser.new_context(viewport={"width": 1440, "height": 1000})
                page = await context.new_page()
                page.set_default_timeout(12000)
                await exercise(page, box, args.screenshots)
                await browser.close()
        finally:
            box.app.server.shutdown()
            thread.join(3)


if __name__ == "__main__":
    asyncio.run(main())
