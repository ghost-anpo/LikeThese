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
    await card.click(modifiers=["Control"])
    await expect(move).to_be_enabled()
    await card.click()
    await expect(move).to_be_disabled()
    await page.keyboard.press("Escape")

    await page.locator("#explore-nav > summary").click()
    await page.get_by_role("button", name="找同类", exact=True).click()
    entry = page.locator("#patterns-workbench").get_by_role("button", name="移到其他图库…", exact=True)
    await expect(entry).to_be_enabled()
    await page.locator(".pattern-transfer-select input").first.check()
    await entry.click()
    dialog = page.locator("#transfer-dialog")
    await expect(dialog.get_by_role("radio", name="已选的 1 项")).to_be_checked()
    await dialog.get_by_role("radio", name=re.compile("此模板全部匹配")).check()
    await dialog.get_by_label("图库", exact=True).select_option(str(box.to_id))
    await dialog.get_by_label("子文件夹", exact=True).select_option("Arcaea")
    await dialog.get_by_role("radio", name="展平").check()
    await dialog.get_by_role("checkbox", name=re.compile("记住为")).check()
    await dialog.get_by_role("button", name="预览移动").click()
    await expect(dialog.get_by_role("heading", name=f"将 {TOTAL} 项移到 Rhythm / Arcaea")).to_be_visible()
    await expect(dialog.get_by_text("1 项在目标里已有相同文件，直接沿用")).to_be_visible()
    await dialog.get_by_text("匹配分最低的 12 张").click()
    await page.wait_for_function("""() => {
        const images = [...document.querySelectorAll('.transfer-strip img')];
        return images.length === 12 && images.every((image) => image.naturalWidth > 0);
    }""")
    if folder:
        await page.screenshot(path=folder / "01-preview.png")

    await dialog.get_by_role("button", name=f"移动 {TOTAL} 项").click()
    await expect(dialog.get_by_text(re.compile(r"已完成 [1-9][0-9]* / 90"))).to_be_visible()
    if folder:
        await page.screenshot(path=folder / "02-moving.png")
    await dialog.get_by_role("button", name="停止", exact=True).click()
    await expect(dialog.get_by_text(re.compile("上次移动到 Rhythm / Arcaea 还剩"))).to_be_visible()
    stopped = box.rows("SELECT count(*) FROM library_transfer_items WHERE status='done'")[0][0]
    assert 0 < stopped < TOTAL, stopped
    if folder:
        await page.screenshot(path=folder / "03-stopped.png")
    await dialog.get_by_role("button", name="关闭", exact=True).click()
    await entry.click()
    await expect(dialog.get_by_text(f"上次移动到 Rhythm / Arcaea 还剩 {TOTAL - stopped} 项")).to_be_visible()
    await dialog.get_by_role("button", name="继续移动").click()
    toast = page.locator("#toast")
    await expect(toast).to_contain_text(f"已移动 {TOTAL} 项到 Rhythm / Arcaea", timeout=25000)
    await expect(toast.get_by_role("button", name="撤回", exact=True)).to_be_visible()
    await expect(page.get_by_role("button", name="移到 Rhythm / Arcaea", exact=True)).to_be_disabled()
    if folder:
        await page.screenshot(path=folder / "04-complete.png")
    assert not list(box.source.rglob("*.png"))
    assert len(list(box.target.rglob("*.png"))) == TOTAL

    await page.locator("#open-history").click()
    history = page.locator("#history-panel")
    await history.get_by_role("button", name="图库移动", exact=True).click()
    await history.get_by_text(f"已移动 {TOTAL} 项 · Rhythm / Arcaea", exact=True).click()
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
                page = await browser.new_page(viewport={"width": 1440, "height": 1000})
                page.set_default_timeout(12000)
                await exercise(page, box, args.screenshots)
                await browser.close()
        finally:
            box.app.server.shutdown()
            thread.join(3)


if __name__ == "__main__":
    asyncio.run(main())
