import asyncio
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from types import ModuleType
import sys
import wiki_lookup

import main


@pytest.fixture
def plugin(tmp_path, monkeypatch):
    monkeypatch.setattr(main.StarTools, "get_data_dir", lambda _: tmp_path)
    instance = main.FzInfoPlugin(None, {})
    instance.last_cache_cleanup = main.time.monotonic()
    instance.driver = Mock()
    instance.wiki_browser.capture = AsyncMock(return_value=False)
    return instance


async def query(plugin, game="ys", character="钟离"):
    event = SimpleNamespace(plain_result=str, image_result=Path)
    return [v async for v in plugin.game_info_handler(event, game, character)]


def sample(title="钟离"):
    return dict(
        title=title,
        url="https://baike.mihoyo.com/" + title,
        source="资料",
        lines=["角色介绍：岩元素"],
    )


@pytest.fixture
def source(monkeypatch):
    module = ModuleType("hoyo_source")
    module.lookup = AsyncMock(return_value=[sample()])
    monkeypatch.setitem(sys.modules, "hoyo_source", module)
    return module.lookup


@pytest.mark.parametrize("ttl,expected", [(60, 1), (0, 8)])
def test_concurrent_cache(plugin, source, monkeypatch, ttl, expected):
    plugin.keep_temp_time = ttl
    plugin.wiki.ttl = ttl

    def card(game, name, entry, path):
        Path(path).write_bytes(b"png")
        return True

    render = Mock(side_effect=card)
    monkeypatch.setattr("wiki_card.render_card", render)

    async def run():
        try:
            return await asyncio.gather(*(query(plugin) for _ in range(8)))
        finally:
            await plugin.terminate()

    results = asyncio.run(run())
    assert all(r[-1].read_bytes() == b"png" for r in results)
    source.assert_awaited_once()
    assert render.call_count == expected
    assert plugin.wiki._session.closed


@pytest.mark.parametrize(
    "content",
    [
        "请完成人机验证",
        "Verify you are human",
        "Just a moment...",
        "<html>not the item</html>",
        "验证码",
        "Cloudflare Ray ID: 123",
    ],
)
def test_never_cache_a_block_page(plugin, source, monkeypatch, content):
    row = sample()
    row["lines"] = [content]
    source.return_value = [row]
    spy = Mock(side_effect=AssertionError("should never render"))
    monkeypatch.setattr("wiki_card.render_card", spy)

    async def run():
        try:
            for _ in range(2):
                reply = await query(plugin)
                assert len(reply) == 1 and "暂时不可用" in reply[0]
        finally:
            await plugin.terminate()

    asyncio.run(run())
    spy.assert_not_called()
    assert source.await_count == 2
    assert not list(plugin.cache_dir.rglob("*.png"))


def test_empty_index_retries(plugin, source):
    source.side_effect = [[], [sample()]]

    async def run():
        try:
            assert not await plugin.wiki.resolve("ys", "钟离")
            first = await plugin.wiki.resolve("ys", "钟离")
            assert first == await plugin.wiki.resolve("ys", "钟离")
            assert first[0].title == "钟离"
        finally:
            await plugin.terminate()

    asyncio.run(run())
    assert source.await_count == 2


def test_legacy_isaac_challenge_screenshot_is_ignored(plugin, monkeypatch):
    bad = Path(plugin._cache_path(plugin.gamelist["issac"]["output_dir"], "测试"))
    bad.write_bytes(b"captcha")
    plugin.wiki.resolve = AsyncMock(side_effect=TimeoutError())
    reply = asyncio.run(query(plugin, "issac", "测试"))
    assert len(reply) == 1 and "暂时不可用" in reply[0]
    assert bad.read_bytes() == b"captcha"


def test_isaac_option_cache_tracks_url(plugin, monkeypatch):
    event = SimpleNamespace(plain_result=str, image_result=Path, stop_event=Mock())
    plugin._wait_for_choice = AsyncMock(return_value=0)

    def card(game, name, item, path):
        Path(path).write_text(item["url"], encoding="utf-8")
        return True

    render = Mock(side_effect=card)
    monkeypatch.setattr("wiki_card.render_card", render)

    async def choose(url):
        entry = main.WikiEntry("A", url, "Wiki", ("first",))
        second = main.WikiEntry("B", "https://wiki.invalid/other", "Wiki", ("second",))
        plugin.wiki.resolve = AsyncMock(return_value=(entry, second))
        return [v async for v in plugin.issac_handler(event, "../query")][-1]

    async def run():
        first = "https://wiki.invalid/one"
        second = "https://wiki.invalid/two"
        old = await choose(first)
        new = await choose(second)
        assert new != old
        assert await choose(second) == new
        assert await choose(first) == old
        for path, url in [(old, first), (new, second)]:
            assert path.parent == (plugin.cache_dir / "issacassets").resolve()
            assert path.suffix == ".png" and ".." not in path.name
            assert path.read_text(encoding="utf-8") == url

    asyncio.run(run())
    assert render.call_count == 2


def test_unload_cancels_lookup_and_closes_connection(plugin, source):
    async def run():
        started = asyncio.Event()

        async def slow(*args, **kwargs):
            started.set()
            await asyncio.Future()

        source.side_effect = slow
        job = asyncio.create_task(query(plugin))
        await asyncio.wait_for(started.wait(), timeout=3)
        await plugin.terminate()
        assert await job == []
        assert not plugin.wiki._jobs
        assert plugin.wiki._session.closed

    asyncio.run(run())


def test_cancel_pending_cleanup_allows_one_immediate_retry(plugin):
    plugin.last_cache_cleanup = -600.0
    plugin._cleanup_expired_cache_sync = Mock()

    async def run():
        async with plugin.query_lock:
            pending = asyncio.create_task(plugin._maybe_cleanup_cache())
            await asyncio.sleep(0)
            assert plugin.cache_cleanup_lock.locked()
            pending.cancel()
            with pytest.raises(asyncio.CancelledError):
                await pending
            plugin._cleanup_expired_cache_sync.assert_not_called()
        await asyncio.gather(*(plugin._maybe_cleanup_cache() for _ in range(8)))
        plugin._cleanup_expired_cache_sync.assert_called_once_with()

    asyncio.run(run())


def test_cancel_active_cleanup_drains_worker_without_duplicate(plugin):
    plugin.last_cache_cleanup = -600.0
    started = threading.Event()
    release = threading.Event()

    def clean():
        started.set()
        release.wait(5)

    plugin._cleanup_expired_cache_sync = Mock(side_effect=clean)

    async def run():
        task = asyncio.create_task(plugin._maybe_cleanup_cache())
        try:
            assert await asyncio.to_thread(started.wait, 2)
            task.cancel()
            await asyncio.sleep(0)
            assert plugin.query_lock.locked() and plugin.cache_cleanup_lock.locked()
            assert not task.done()
        finally:
            release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        await plugin._maybe_cleanup_cache()
        plugin._cleanup_expired_cache_sync.assert_called_once_with()

    asyncio.run(run())


def test_cancel_does_not_release_browser_while_worker_runs(plugin):
    started = threading.Event()
    release = threading.Event()
    driver = plugin.driver

    def render(*_):
        started.set()
        return release.wait(5)

    plugin._take_full_screenshot_sync = render

    async def run():
        task = asyncio.create_task(plugin.take_full_screenshot("wiki", "out"))
        try:
            assert await asyncio.to_thread(started.wait, 2)
            task.cancel()
            await asyncio.sleep(0)
            task.cancel()
            closing = asyncio.create_task(plugin.terminate())
            await asyncio.sleep(0)
            assert plugin.query_lock.locked()
            assert not task.done()
            driver.quit.assert_not_called()
        finally:
            release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        await closing
        driver.quit.assert_called_once()
        assert plugin.driver is None

    asyncio.run(run())


def test_fallback_bounded_by_original_age_and_not_used_after_miss(plugin, source):
    async def run():
        try:
            lookup = plugin.wiki
            key = ("ys", "钟离")
            hit = await lookup.resolve(*key)
            lookup._cache[(*key, False)] = (wiki_lookup.time.monotonic() - 901, hit)
            source.side_effect = TimeoutError()
            cached = await lookup.resolve(*key)
            assert "最近缓存" in cached[0].source
            assert cached[0].lines == hit[0].lines
            lookup._cache[(*key, False)] = (wiki_lookup.time.monotonic() - 3601, hit)
            with pytest.raises(TimeoutError):
                await lookup.resolve(*key)
            lookup._cache[(*key, False)] = (wiki_lookup.time.monotonic() - 901, hit)
            source.side_effect = None
            source.return_value = []
            assert await lookup.resolve(*key) == ()
            assert (*key, False) not in lookup._cache
        finally:
            await plugin.terminate()

    asyncio.run(run())


@pytest.mark.parametrize("changed", [True, False])
def test_candidates_load_only_selected_detail_and_check_its_url(plugin, changed):
    items = tuple(
        main.WikiEntry(k, "https://wiki.invalid/" + k, "Index", ("summary",), True)
        for k in ["A", "B"]
    )
    detail = main.WikiEntry(
        "B",
        "https://wiki.invalid/" + ("C" if changed else "B"),
        "Wiki",
        ("full details",),
    )
    plugin.wiki.resolve = AsyncMock(side_effect=[items, (detail,)])
    plugin._wait_for_choice = AsyncMock(return_value=1)
    plugin._article_image = AsyncMock(return_value="correct.png")
    ev = SimpleNamespace(plain_result=str, image_result=Path, stop_event=Mock())

    async def run():
        return [v async for v in plugin.ww_handler(ev, "漂泊者")]

    answer = asyncio.run(run())
    assert [c.args for c in plugin.wiki.resolve.await_args_list] == [
        ("ww", "漂泊者"),
        ("ww", "B"),
    ]
    if changed:
        plugin._article_image.assert_not_awaited()
        assert items[1].url in answer[0] and detail.url not in answer[0]
    else:
        plugin._article_image.assert_awaited_once_with(ev, "ww", detail, None)
        assert answer[-1] == Path("correct.png")


def test_original_page_only_on_success(plugin):
    entry = main.WikiEntry(
        "钟离",
        "https://baike.mihoyo.com/ys/obc/content/1/detail",
        "目录",
        ("索引",),
        True,
    )
    plugin.wiki.resolve = AsyncMock(return_value=(entry,))
    plugin._article_image = AsyncMock()

    async def save(game, item, path):
        assert game == "ys" and item is entry
        Path(path).write_bytes(b"verified original")
        return True

    plugin.wiki_browser.capture.side_effect = save

    async def run():
        first = await query(plugin)
        assert len(first) == 1 and first[0].read_bytes() == b"verified original"
        assert await query(plugin) == first
        plugin.wiki_browser.capture.assert_awaited_once()
        assert all(
            c.kwargs == {"directory_only": True}
            for c in plugin.wiki.resolve.await_args_list
        )
        plugin._article_image.assert_not_awaited()
        await plugin.terminate()

    asyncio.run(run())


def test_card_never_shadows_recovered_article(plugin, source):
    plugin._article_image = AsyncMock(return_value="fallback.png")
    plugin.wiki_browser.capture.side_effect = [False, True]

    async def run():
        fallback = await query(plugin)
        assert "资料摘要" in fallback[0] and sample()["url"] in fallback[0]
        assert fallback[-1] == Path("fallback.png")
        recovered = await query(plugin)
        assert len(recovered) == 1 and recovered[0] != fallback[-1]
        plugin._article_image.assert_awaited_once()
        await plugin.terminate()

    asyncio.run(run())
