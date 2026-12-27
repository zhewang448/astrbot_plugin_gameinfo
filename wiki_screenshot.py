"""Capture article elements from the original public wiki pages with Playwright."""

from __future__ import annotations

import asyncio
import logging
import math
from io import BytesIO
import os
import re
import time
import uuid
from pathlib import Path
from urllib.parse import urlsplit, unquote

log = logging.getLogger(__name__)
_SITES = {
    "sr": ("bbs.mihoyo.com", r"/sr/wiki/content/\d+/detail", ".detail"),
    "ys": ("baike.mihoyo.com", r"/ys/obc/content/\d+/detail", ".detail"),
    "zzz": ("baike.mihoyo.com", r"/zzz/wiki/content/\d+/detail", ".detail"),
    "fz": ("prts.wiki", r"/w/[^?#]+", "#content"),
    "ww": ("yuanaruru.com", r"/wuwa-wiki/zh-cn/resonators/[\w-]+/?", "main"),
    "endfield": ("warfarin.wiki", r"/cn/operators/[\w-]+/?", "main"),
}
_BLOCKED = re.compile(
    r"人机(?:验证|校验)|安全(?:验证|检查进行中)|请稍候[.…]|检测您的浏览器|验证您是人类|访问过于频繁|"
    r"verify (?:that )?you are human|checking your browser|just a moment|captcha|"
    r"access denied|cloudflare ray id|页面不存在|此页面目前没有内容|page not found",
    re.I,
)
_HOYO = {"sr", "ys", "zzz"}


def selector_for(game: str, url: str) -> str | None:
    """Limit browser navigation to canonical public article URLs.

    Args:
        game: The requested game.
        url: An article URL produced by the corresponding directory adapter.

    Returns:
        A site-specific article container or None for unsupported destinations.
    """
    parsed = urlsplit(url)
    if (
        parsed.scheme != "https"
        or parsed.query
        or any(x in unquote(parsed.path).split("/") for x in (".", ".."))
    ):
        return None
    if game == "issac":
        if parsed.netloc == "isaaccodex.com":
            if parsed.path == "/zh/tools/item-finder" and re.fullmatch(
                r"(?:collectible|trinket)-\d+", parsed.fragment
            ):
                return "aside.finder-detail[data-detail]"
            if re.fullmatch(r"/zh/(?:items|trinkets)/[a-z0-9-]+", parsed.path):
                return "main.entity-page"
        if parsed.netloc == "bindingofisaacrebirth.wiki.gg" and parsed.path.startswith(
            "/wiki/"
        ):
            return "#content"
    elif game in _SITES:
        host, pattern, selector = _SITES[game]
        if parsed.netloc == host and re.fullmatch(pattern, parsed.path):
            return selector
    return None


class WikiBrowser:
    """Reuse a browser process, but never an authenticated profile or page."""

    def __init__(self):
        self._browser = None
        self._pw = None
        self._cooldown: dict[str, float] = {}
        self._start_after = 0.0
        self._start_lock = asyncio.Lock()
        self._slots = asyncio.Semaphore(2)
        self._jobs: dict[str, asyncio.Task] = {}
        self._closed = False

    async def close(self):
        """Stop this instance's browser and driver only."""
        self._closed = True
        jobs = list(self._jobs.values())
        for task in jobs:
            task.cancel()
        if jobs:
            await asyncio.gather(*jobs, return_exceptions=True)
        browser, pw = self._browser, self._pw
        self._browser = self._pw = None
        try:
            if browser:
                await browser.close()
        finally:
            if pw:
                await pw.stop()

    async def _open(self):
        if self._browser and self._browser.is_connected():
            return self._browser
        if time.monotonic() < self._start_after:
            return None
        self._start_after = time.monotonic() + 90
        from playwright.async_api import async_playwright, Error

        if self._pw is None:
            self._pw = await async_playwright().start()
        for channel in (
            (None, "msedge", "chrome") if os.name == "nt" else (None, "chrome")
        ):
            try:
                self._browser = await self._pw.chromium.launch(
                    headless=True, channel=channel, timeout=7000
                )
                self._start_after = 0
                return self._browser
            except Error:
                continue
        log.warning("No local Chromium browser available for article capture")
        return None

    async def capture(self, game, entry, path: str) -> bool:
        """Save a checked screenshot; never publish a partial or blocked page.

        Args:
            game: Game key.
            entry: The resolved article, never a raw user URL.
            path: Final file in the plugin cache.

        Returns:
            True only after an atomic write of the original webpage screenshot.
        """
        selector = selector_for(game, entry.url)
        host = urlsplit(entry.url).netloc
        if (
            self._closed
            or not selector
            or time.monotonic() < self._cooldown.get(host, 0)
        ):
            return False
        try:
            task = self._jobs.get(entry.url)
            if not task:
                if len(self._jobs) >= 12:
                    return False

                async def run():
                    async with self._slots:
                        if time.monotonic() < self._cooldown.get(host, 0):
                            return None
                        return await self._page(game, entry, selector)

                task = asyncio.create_task(asyncio.wait_for(run(), timeout=34))
                self._jobs[entry.url] = task

                def release(done):
                    if self._jobs.get(entry.url) is done:
                        self._jobs.pop(entry.url, None)
                    if not done.cancelled():
                        done.exception()

                task.add_done_callback(release)
            image = await asyncio.shield(task)
            if not image:
                return False
            target = Path(path)
            tmp = target.with_name(f".{target.name}.{uuid.uuid4().hex}.tmp")
            try:
                tmp.write_bytes(image)
                os.replace(tmp, target)
            finally:
                tmp.unlink(missing_ok=True)
            return True
        except Exception as exc:
            log.warning("Wiki capture unavailable for %s: %s", game, type(exc).__name__)
            return False

    async def _page(self, game, entry, selector):
        async with self._start_lock:
            browser = await self._open()
        if not browser:
            return None
        host = urlsplit(entry.url).netloc
        scale = (
            2 if selector.startswith("aside") or selector == "main.entity-page" else 1
        )
        page = await browser.new_page(
            viewport={"width": 1366, "height": 1000},
            locale="zh-CN",
            device_scale_factor=scale,
        )
        page.set_default_timeout(7500)

        def same_article():
            original = urlsplit(entry.url)
            landed = urlsplit(page.url)
            return (
                landed.scheme == "https"
                and landed.netloc == original.netloc
                and unquote(landed.path).rstrip("/")
                == unquote(original.path).rstrip("/")
                and (not original.fragment or landed.fragment == original.fragment)
            )

        try:
            response = await page.goto(
                entry.url, wait_until="domcontentloaded", timeout=14000
            )
            if response and response.status in (403, 429):
                self._cooldown[host] = time.monotonic() + 600
                return None
            if not response or response.status != 200 or not same_article():
                return None
            if _BLOCKED.search(await page.title()):
                self._cooldown[host] = time.monotonic() + 600
                return None
            area = page.locator(selector).first
            await area.wait_for(state="visible")
            if game in _HOYO:
                # The official pages scroll inside a fixed-height application shell.
                await page.locator(".wiki-consumer-content__pc").first.wait_for()
                await page.add_style_tag(
                    content="""
                    .mhy-comment,.hyl-comment,.detail__feedback-pc,.action-icons-panel,
                    .detail__catalog,.detail__sidebar--pc {display:none!important}
                """
                )
                await page.locator(".root__scroll-body").first.evaluate("""async e=>{
                    const pause=ms=>new Promise(r=>setTimeout(r,ms));
                    for(let i=0;i<32 && i*800<e.scrollHeight;i++){
                        e.scrollTop=i*800; await pause(85);
                    }
                    e.scrollTop=0;
                }""")
                await page.add_style_tag(
                    content="""
                  html,body,#__nuxt,#__layout,.root,.root__content,.root__scroll-body {
                    height:auto!important;max-height:none!important;overflow:visible!important;
                  }
                """
                )
            elif selector.startswith("aside"):
                fragment = urlsplit(entry.url).fragment
                await page.locator(
                    f'details#{fragment}[aria-current="true"]'
                ).wait_for()
                await area.locator("[data-summary]").wait_for()
                for row in await area.locator(
                    ":scope > details:visible > summary"
                ).all():
                    if await row.is_visible() and not await row.evaluate(
                        "el=>el.parentElement.open"
                    ):
                        await row.click(timeout=1200)
                await page.add_style_tag(
                    content="aside.finder-detail .app-offer{display:none!important} aside.finder-detail{position:static!important;max-height:none!important;overflow:visible!important}"
                )
            elif selector == "main.entity-page":
                await page.add_style_tag(
                    content="""
                    .entity-rail,aside.promo,.entity-dock {display:none!important}
                    .entity-layout {display:block!important}
                    main.entity-page{max-width:740px!important}
                    .entity-column {width:auto!important;max-width:100%!important}
                """
                )
            else:
                await area.evaluate("""async el=>{
                    for(const img of el.querySelectorAll('img[loading=lazy]')) img.loading='eager';
                    const end=el.getBoundingClientRect().bottom;
                    for(let y=0;y<Math.min(25000,end);y+=900){
                        window.scrollTo(0,y);
                        await new Promise(done=>setTimeout(done,55));
                    }
                    window.scrollTo(0,0);
                }""")
            if game == "ww":
                # Off-screen tables otherwise remain transparent until a scroll animation runs.
                await page.add_style_tag(
                    content="""
                    main .sl-markdown-content > :is(table,.sl-heading-wrapper,blockquote,.answer) {
                        animation:none!important;transition:none!important;
                        opacity:1!important;transform:none!important;clip-path:none!important
                    }
                """
                )
            await area.evaluate("""async el=>{
                const imgs=Array.from(el.querySelectorAll("img")).filter(i=>i.src);
                await Promise.race([Promise.allSettled([document.fonts.ready,...imgs.map(i=>i.decode())]),new Promise(r=>setTimeout(r,2600))]);
            }""")
            await page.wait_for_timeout(380)
            title = await page.title()
            text = await area.inner_text()
            if _BLOCKED.search(title + " " + text[:600]):
                self._cooldown[host] = time.monotonic() + 600
                return None
            if selector.startswith("aside"):
                if not (await area.locator("[data-summary]").inner_text()).strip():
                    return None
                if not re.search(
                    r"(?<!\d)" + re.escape(fragment.split("-")[1]) + r"(?!\d)",
                    await area.locator("[data-meta]").inner_text(),
                ):
                    return None
            if not self._matches(game, entry, title, text):
                return None
            box = await area.bounding_box()
            if (
                not box
                or box["height"] < (92 if selector.startswith("aside") else 170)
                or box["width"] < 220
                or box["height"] > 30000
                or box["height"] * box["width"] * scale**2 > 36000000
            ):
                return None
            if box["height"] * scale <= 16000:
                png = await area.screenshot(
                    type="png", animations="disabled", timeout=10000
                )
            else:
                # Some Chromium backends repeat row zero after 16,384 physical pixels.
                # Use document-relative clips, not multiple scrolling viewports.
                dx, dy = await page.evaluate("() => [window.scrollX,window.scrollY]")
                x, y = math.floor(box["x"] + dx), math.floor(box["y"] + dy)
                width, height = math.ceil(box["width"]), math.ceil(box["height"])
                strip = 8192 // scale
                tiles = []
                for offset in range(0, height, strip):
                    if not same_article():
                        return None
                    rows = min(strip, height - offset)
                    tile = await page.screenshot(
                        full_page=True,
                        clip={"x": x, "y": y + offset, "width": width, "height": rows},
                        type="png",
                        animations="disabled",
                        timeout=10000,
                    )
                    tiles.append((offset * scale, rows * scale, tile))
                png = await asyncio.to_thread(
                    self._stitch, tiles, width * scale, height * scale
                )
            if not same_article() or _BLOCKED.search(await page.title()):
                return None
            if len(png) < 6000 or not png.startswith(b"\x89PNG\r\n\x1a\n"):
                return None
            return png
        finally:
            await page.close()

    @staticmethod
    def _stitch(tiles, width, height):
        """Join original browser strips at their exact offsets without rescaling.

        Args:
            tiles: Vertical pixel offsets, expected row counts and encoded PNGs.
            width: Article width in physical pixels.
            height: Article height in physical pixels.

        Returns:
            A lossless PNG containing each row of the original article once.

        Raises:
            ValueError: A clip did not cover its expected area.
        """
        from PIL import Image

        with Image.new("RGB", (width, height), "white") as result, BytesIO() as buffer:
            for offset, rows, raw in tiles:
                with Image.open(BytesIO(raw)) as tile:
                    if tile.size != (width, rows):
                        raise ValueError("Unexpected screenshot clip dimensions")
                    result.paste(tile, (0, offset))
            result.save(buffer, format="PNG", compress_level=2)
            return buffer.getvalue()

    @staticmethod
    def _matches(game, entry, title, text):
        """Require the requested article identity and substantial visible text."""
        if len(text.strip()) < (8 if "/zh/tools/item-finder#" in entry.url else 45):
            return False

        def norm(s):
            return re.sub(r"[\s·•・（）()：:._-]+", "", s).casefold()

        expected = entry.title
        if game == "issac":
            if "wiki.gg" in entry.url:
                expected = unquote(urlsplit(entry.url).path.removeprefix("/wiki/"))
            else:
                expected = re.split(r"[（(]", expected)[0]
        return norm(expected) in norm(title + " " + text[:1300])
