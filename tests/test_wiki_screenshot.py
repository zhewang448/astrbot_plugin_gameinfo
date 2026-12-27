"""Offline validation of screenshot destinations, page identity, and ownership."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from wiki_lookup import WikiEntry
from wiki_screenshot import WikiBrowser, selector_for


ENTRY = WikiEntry("阿米娅", "https://prts.wiki/w/阿米娅", "PRTS", ("术师",))
ARTICLE = "阿米娅 " + "干员技能和战斗属性。" * 10
PNG = b"\x89PNG\r\n\x1a\n" + bytes(6200)


@pytest.mark.parametrize(
    "game,url,expected",
    [
        ("fz", ENTRY.url, "#content"),
        ("ww", "https://yuanaruru.com/wuwa-wiki/zh-cn/resonators/jinhsi/", "main"),
        ("endfield", "https://warfarin.wiki/cn/operators/chen-qianyu", "main"),
        ("ys", "https://baike.mihoyo.com/ys/obc/content/123/detail", ".detail"),
        ("sr", "https://bbs.mihoyo.com/sr/wiki/content/23/detail", ".detail"),
        ("zzz", "https://baike.mihoyo.com/zzz/wiki/content/456/detail", ".detail"),
        ("issac", "https://bindingofisaacrebirth.wiki.gg/wiki/Isaac", "#content"),
        ("issac", "https://isaaccodex.com/zh/items/brimstone", "main.entity-page"),
        (
            "issac",
            "https://isaaccodex.com/zh/tools/item-finder#collectible-330",
            "aside.finder-detail[data-detail]",
        ),
    ],
)
def test_allow_only_known_article_containers(game, url, expected):
    assert selector_for(game, url) == expected


@pytest.mark.parametrize(
    "game,url",
    [
        ("unknown", ENTRY.url),
        ("sr", ENTRY.url),
        ("fz", "http://prts.wiki/w/Amiya"),
        ("fz", "https://prts.wiki.example/w/Amiya"),
        ("fz", "https://prts.wiki@other.example/w/Amiya"),
        ("fz", "https://prts.wiki/w/%2e%2e/admin"),
        ("fz", "https://prts.wiki/w/Amiya?url=/"),
        ("ys", "https://baike.mihoyo.com/ys/obc/content/abc/detail"),
        ("issac", "https://isaaccodex.com/zh/tools/item-finder#collectible-any"),
        ("issac", "https://isaaccodex.com/zh/items"),
    ],
)
def test_reject_non_article_destinations(game, url):
    assert selector_for(game, url) is None


@pytest.fixture
def capture():
    browser = WikiBrowser()
    page = Mock(url=ENTRY.url)
    page.goto = AsyncMock(return_value=SimpleNamespace(status=200))
    page.title = AsyncMock(return_value="阿米娅 - PRTS")
    page.wait_for_timeout = AsyncMock()
    page.close = AsyncMock()
    area = AsyncMock()
    area.inner_text.return_value = ARTICLE
    area.bounding_box.return_value = {"width": 900, "height": 1800}
    area.screenshot.return_value = PNG
    page.locator.return_value.first = area
    browser._open = AsyncMock(
        return_value=SimpleNamespace(new_page=AsyncMock(return_value=page))
    )
    return browser, page, area


@pytest.mark.parametrize(
    "status,title,text",
    [
        (403, "阿米娅 - PRTS", ARTICLE),
        (200, "Just a moment...", ARTICLE),
        (200, "阿米娅 - PRTS", "请完成人机验证" + ARTICLE),
        (200, "银灰 - PRTS", "银灰的基础属性和技能。" * 10),
        (200, "阿米娅 - PRTS", "阿米娅"),
    ],
)
def test_bad_response_or_wrong_article_never_published(
    capture, tmp_path, status, title, text
):
    browser, page, area = capture
    page.goto.return_value.status = status
    page.title.return_value = title
    area.inner_text.return_value = text
    target = tmp_path / "screen.png"
    assert not asyncio.run(browser.capture("fz", ENTRY, str(target)))
    area.screenshot.assert_not_awaited()
    page.close.assert_awaited_once()
    assert not list(tmp_path.iterdir())


def test_post_capture_challenge_preserves_previous_file(capture, tmp_path):
    browser, page, area = capture
    page.title.side_effect = ["阿米娅", "阿米娅", "Checking your browser"]
    target = tmp_path / "screen.png"
    target.write_bytes(b"previous")
    assert not asyncio.run(browser.capture("fz", ENTRY, str(target)))
    area.screenshot.assert_awaited_once()
    assert target.read_bytes() == b"previous"
    assert list(tmp_path.iterdir()) == [target]
    page.close.assert_awaited_once()


def test_coalesced_capture_survives_one_cancelled_reader(capture, tmp_path):
    browser, page, area = capture

    async def run():
        started = asyncio.Event()
        finish = asyncio.Event()

        async def screenshot(**kwargs):
            started.set()
            await finish.wait()
            return PNG

        area.screenshot.side_effect = screenshot
        jobs = [
            asyncio.create_task(
                browser.capture("fz", ENTRY, str(tmp_path / f"{i}.png"))
            )
            for i in range(3)
        ]
        await asyncio.wait_for(started.wait(), 2)
        jobs[0].cancel()
        with pytest.raises(asyncio.CancelledError):
            await jobs[0]
        finish.set()
        assert await asyncio.gather(*jobs[1:]) == [True, True]
        await browser.close()

    asyncio.run(run())
    assert not (tmp_path / "0.png").exists()
    assert all((tmp_path / f"{i}.png").read_bytes() == PNG for i in (1, 2))
    area.screenshot.assert_awaited_once()
    page.close.assert_awaited_once()
    assert not browser._jobs


def test_close_cancels_capture_and_releases_owned_resources_once(capture, tmp_path):
    browser, page, area = capture
    chrome = browser._browser = AsyncMock()
    driver = browser._pw = AsyncMock()

    async def run():
        started = asyncio.Event()

        async def wait_for_close(**kwargs):
            started.set()
            await asyncio.Event().wait()

        area.screenshot.side_effect = wait_for_close
        target = str(tmp_path / "cancelled.png")
        job = asyncio.create_task(browser.capture("fz", ENTRY, target))
        await asyncio.wait_for(started.wait(), 2)
        await browser.close()
        with pytest.raises(asyncio.CancelledError):
            await job
        await browser.close()
        assert not await browser.capture("fz", ENTRY, target)

    asyncio.run(run())
    chrome.close.assert_awaited_once()
    driver.stop.assert_awaited_once()
    page.close.assert_awaited_once()
    assert not browser._jobs
    assert not list(tmp_path.iterdir())


def test_original_tall_page_clips_use_document_offsets(capture, tmp_path):
    from io import BytesIO
    from PIL import Image

    browser, page, area = capture
    page.evaluate = AsyncMock(return_value=[0, 100])
    area.bounding_box.return_value = {
        "x": 12.25,
        "y": -36,
        "width": 239.8,
        "height": 16672.75,
    }
    clips = []

    async def clipped(**kwargs):
        assert kwargs["full_page"] and kwargs["type"] == "png"
        clip = kwargs["clip"]
        assert clip["x"] == 12 and clip["width"] == 240
        clips.append((clip["y"], clip["height"]))
        data = BytesIO()
        with Image.new(
            "RGB", (240, clip["height"]), ("red", "green", "blue")[len(clips) - 1]
        ) as tile:
            tile.save(data, format="PNG")
        return data.getvalue()

    page.screenshot = AsyncMock(side_effect=clipped)
    path = tmp_path / "article.png"
    assert asyncio.run(browser.capture("fz", ENTRY, str(path)))
    assert clips == [(64, 8192), (8256, 8192), (16448, 289)]
    area.screenshot.assert_not_awaited()
    with Image.open(path) as im:
        assert im.size == (240, 16673)
        assert im.getpixel((0, 8191)) == (255, 0, 0)
        assert im.getpixel((0, 8192)) == (0, 128, 0)
        assert im.getpixel((0, 16383)) == (0, 128, 0)
        assert im.getpixel((0, 16384)) == im.getpixel((0, 16672)) == (0, 0, 255)


def test_truncated_strip_is_rejected():
    from io import BytesIO
    from PIL import Image

    data = BytesIO()
    with Image.new("RGB", (2, 2)) as tile:
        tile.save(data, format="PNG")
    with pytest.raises(ValueError, match="clip dimensions"):
        WikiBrowser._stitch([(0, 3, data.getvalue())], 2, 3)
