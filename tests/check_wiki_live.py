"""Opt-in checks against public sources. Does not start AstrBot or use a bot key."""

import asyncio
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageChops

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from wiki_card import render_card  # noqa: E402
from wiki_lookup import WikiLookup  # noqa: E402
from wiki_screenshot import WikiBrowser  # noqa: E402

# Fixed cases catch "HTTP 200 but wrong page" regressions.
CASES = (
    ("sr", "崩坏：星穹铁道", "卡芙卡", "卡芙卡", "mihoyo.com"),
    ("ys", "原神", "钟离", "钟离", "mihoyo.com"),
    ("zzz", "绝区零", "安比", "安比", "mihoyo.com"),
    ("ww", "鸣潮", "今汐", "今汐", "yuanaruru.com"),
    ("fz", "明日方舟", "阿米娅", "阿米娅", "prts.wiki"),
    ("endfield", "终末地", "陈千语", "陈千语", "warfarin.wiki"),
    ("issac", "以撒的结合：重生", "硫磺火", "硫磺火", "isaaccodex.com"),
    ("issac", "以撒的结合：重生", "001", "悲伤洋葱", "isaaccodex.com"),
    ("issac", "以撒的结合：重生", "The Fool", "愚者", "wiki.gg"),
)


async def check():
    """Verify the real screenshot path separately from the structured fallback."""
    wiki = WikiLookup(60)
    browser = WikiBrowser()
    failed = []
    try:
        with tempfile.TemporaryDirectory(prefix="gameinfo-check-") as root:
            for i, (game, label, query, expected, host) in enumerate(CASES):
                try:
                    rows = await wiki.resolve(game, query, directory_only=True)
                    assert len(rows) == 1, f"expected one entry, received {len(rows)}"
                    entry = rows[0]
                    assert expected in entry.title, entry.title
                    assert (
                        entry.url.split("/")[2].endswith("." + host)
                        or entry.url.split("/")[2] == host
                    )
                    page = Path(root) / f"{i}.web.png"
                    captured = await browser.capture(game, entry, str(page))
                    if captured:
                        with Image.open(page) as image:
                            assert (
                                image.format == "PNG"
                                and image.width >= 400
                                and image.height > 250
                            )
                            if game != "issac":
                                assert image.height > 1500, "only a viewport screenshot"
                            status = f"web {image.width}x{image.height}"
                            image.verify()
                        with Image.open(page) as actual:
                            if actual.height > 16384:
                                first = actual.crop(
                                    (0, 0, actual.width, actual.height - 16384)
                                )
                                tail = actual.crop((0, 16384, *actual.size))
                                assert ImageChops.difference(
                                    first.convert("RGB"), tail.convert("RGB")
                                ).getbbox(), "repeated first rows"
                            if game == "ww":
                                # The first off-screen stats table must not be transparent.
                                region = actual.crop(
                                    (0, 1120, actual.width, 1480)
                                ).convert("L")
                                assert region.getextrema()[0] < 160, "blank stats table"
                    else:
                        assert host == "wiki.gg", (
                            "original article screenshot unavailable"
                        )
                        status = "fallback only"
                        assert not page.exists()
                    if entry.partial:
                        details = await wiki.resolve(game, entry.title)
                        entry = next(
                            row
                            for row in details
                            if row.url == entry.url and not row.partial
                        )
                    assert len(entry.lines) >= 2
                    path = Path(root) / f"{i}.card.png"
                    assert render_card(
                        game,
                        label,
                        dict(
                            title=entry.title,
                            source=entry.source,
                            url=entry.url,
                            lines=list(entry.lines),
                        ),
                        str(path),
                    )
                    with Image.open(path) as image:
                        assert (
                            image.format == "PNG"
                            and image.width >= 640
                            and image.height > 250
                        )
                        image.verify()
                    print(
                        f"PASS {status} + card /{game}info {query}: {entry.title} | {entry.url}"
                    )
                except Exception as exc:
                    failed.append((game, query))
                    print(f"FAIL /{game}info {query}: {type(exc).__name__} {exc}")
    finally:
        await asyncio.gather(browser.close(), wiki.close())
    if failed:
        raise SystemExit(f"Failed: {failed}")


if __name__ == "__main__":
    asyncio.run(check())
