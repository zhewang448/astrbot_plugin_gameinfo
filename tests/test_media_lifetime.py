import asyncio
import os
from contextlib import aclosing
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest

import main


class LegacyEvent:
    plain_result = staticmethod(str)
    image_result = staticmethod(Path)


class TrackedEvent(LegacyEvent):
    def __init__(self):
        self.tracked = []

    def track_temporary_local_file(self, path):
        self.tracked.append(Path(path))

    def finish(self):
        # 模拟框架在事件结束时清理，而不是在处理器返回时清理。
        for path in self.tracked:
            path.unlink()


@pytest.fixture
def plugin(tmp_path, monkeypatch):
    monkeypatch.setattr(main.StarTools, "get_data_dir", lambda _: tmp_path)
    monkeypatch.setattr(
        main, "validate_public_http_url", Mock(return_value="mock:page")
    )
    instance = main.FzInfoPlugin(None, {"enable_getscreenshot": True})
    instance.last_cache_cleanup = main.time.monotonic()
    entry = main.WikiEntry("钟离", "https://wiki.invalid/item", "Wiki", ("岩",))
    instance.wiki.resolve = AsyncMock(return_value=(entry,))

    def card(game, name, item, path):
        assert item["url"] == entry.url
        Path(path).write_bytes(b"mock:wiki")
        return True

    instance.wiki_browser.capture = AsyncMock(return_value=False)
    instance.card = Mock(side_effect=card)
    monkeypatch.setattr("wiki_card.render_card", instance.card)

    async def render(url, output_path, game=None, delay=0):
        assert url in {"mock:page", "mock:wiki"}
        path = Path(output_path)
        assert path.resolve().is_relative_to(tmp_path.resolve())
        await asyncio.sleep(0)
        path.write_bytes(url.encode())
        return True

    instance._take_full_screenshot_locked = AsyncMock(side_effect=render)
    return instance


@pytest.fixture(params=["admin", "game"])
def one_shot(plugin, request):
    if request.param == "admin":
        return lambda event: plugin.getscreenshot_handler(event, "mock:page")
    plugin.keep_temp_time = 0
    return lambda event: plugin.game_info_handler(event, "ys", "钟离")


async def image_from(results):
    (path,) = [value async for value in results if isinstance(value, Path)]
    return path


def test_concurrent_images_survive_until_their_own_event_finishes(plugin, one_shot):
    first, second = TrackedEvent(), TrackedEvent()

    async def run():
        a, b = await asyncio.gather(
            image_from(one_shot(first)), image_from(one_shot(second))
        )
        # 两个处理器均已退出，适配器此时才读取图片。
        assert a != b
        assert first.tracked == [a]
        assert second.tracked == [b]
        # 即使延迟读取跨越了一次完整缓存清扫，所有权仍属于事件。
        os.utime(a, (1, 1))
        plugin._cleanup_expired_cache_sync()
        assert a.read_bytes()
        first.finish()
        assert not a.exists()
        assert b.read_bytes()
        second.finish()
        assert not b.exists()

    asyncio.run(run())


def test_send_failure_still_leaves_image_for_event_cleanup(one_shot):
    event = TrackedEvent()
    send = AsyncMock(side_effect=OSError("mock send failed"))

    async def run():
        with pytest.raises(OSError, match="mock send failed"):
            async with aclosing(one_shot(event)) as results:
                async for value in results:
                    if isinstance(value, Path):
                        assert event.tracked == [value]
                        await send(value)
        (path,) = send.await_args.args
        assert path.is_file()
        event.finish()
        assert not path.exists()

    asyncio.run(run())


def test_legacy_event_uses_delayed_cleanup(plugin, one_shot):
    async def run():
        path = await image_from(one_shot(LegacyEvent()))
        plugin.last_cache_cleanup = -600.0
        await plugin._maybe_cleanup_cache()
        assert path.read_bytes()
        os.utime(path, (1, 1))
        plugin.last_cache_cleanup = -600.0
        await plugin._maybe_cleanup_cache()
        assert not path.exists()

    asyncio.run(run())


def test_shared_cache_is_never_owned_by_an_event(plugin):
    async def query():
        event = TrackedEvent()
        path = await image_from(plugin.game_info_handler(event, "ys", "钟离"))
        assert event.tracked == []
        event.finish()
        assert path.read_bytes() == b"mock:wiki"
        return path

    async def run():
        first = await query()
        assert await query() == first

    asyncio.run(run())
    plugin.card.assert_called_once()
    plugin._take_full_screenshot_locked.assert_not_awaited()
