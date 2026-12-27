import asyncio
import os
import time
from pathlib import Path

from unittest.mock import AsyncMock, Mock
import pytest

from main import FzInfoPlugin, WikiEntry


class FakeEvent:
    def plain_result(self, text):
        return ("plain", text)

    def image_result(self, path):
        return ("image", path)


async def collect_async_generator(generator):
    return [item async for item in generator]


def test_default_configuration_is_safe_and_lazy(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "main.StarTools.get_data_dir", lambda _plugin_name: Path(tmp_path)
    )
    plugin = FzInfoPlugin(object(), {})

    assert plugin.enable_getscreenshot is False
    assert plugin.disable_browser_sandbox is False
    assert plugin.keep_temp_time == 60 * 60
    assert plugin.driver is None
    assert plugin.cache_dir == tmp_path / "cache"


def test_getscreenshot_is_disabled_by_default():
    plugin = FzInfoPlugin.__new__(FzInfoPlugin)
    plugin.enable_getscreenshot = False

    results = asyncio.run(
        collect_async_generator(
            plugin.getscreenshot_handler(FakeEvent(), "https://example.com")
        )
    )

    assert results == [
        (
            "plain",
            "网页截图功能已关闭，请联系管理员启用 enable_getscreenshot",
        )
    ]


def test_getscreenshot_rejects_non_http_url():
    plugin = FzInfoPlugin.__new__(FzInfoPlugin)
    plugin.enable_getscreenshot = True

    results = asyncio.run(
        collect_async_generator(
            plugin.getscreenshot_handler(FakeEvent(), "file:///etc/passwd")
        )
    )

    assert results == [("plain", "URL 不安全：仅允许 http 或 https URL")]


def test_getscreenshot_rejects_private_ip():
    plugin = FzInfoPlugin.__new__(FzInfoPlugin)
    plugin.enable_getscreenshot = True

    results = asyncio.run(
        collect_async_generator(
            plugin.getscreenshot_handler(FakeEvent(), "http://127.0.0.1/admin")
        )
    )

    assert results == [("plain", "URL 不安全：不允许访问本机、内网或保留地址")]


@pytest.fixture
def wiki(tmp_path, monkeypatch):
    monkeypatch.setattr("main.StarTools.get_data_dir", lambda _: tmp_path)
    obj = FzInfoPlugin(None, {})
    obj.wiki_browser.capture = AsyncMock(return_value=False)
    obj._ensure_driver_locked = AsyncMock(side_effect=AssertionError("browser"))
    return obj


def test_no_retry_using_old_site_for_miss(wiki):
    wiki.wiki.resolve = AsyncMock(return_value=())
    response = asyncio.run(
        collect_async_generator(wiki.ys_handler(FakeEvent(), "不是角色"))
    )
    assert "未找到" in response[0][1]
    wiki.wiki.resolve.assert_awaited_once()
    wiki._ensure_driver_locked.assert_not_awaited()


def test_source_outage_is_not_a_miss(wiki):
    wiki.wiki.resolve = AsyncMock(side_effect=TimeoutError())
    response = asyncio.run(
        collect_async_generator(wiki.sr_handler(FakeEvent(), "测试"))
    )
    assert "暂时不可用" in response[0][1]
    assert all(kind == "plain" for kind, _ in response)
    wiki._ensure_driver_locked.assert_not_awaited()


@pytest.mark.parametrize("failure", [False, OSError("no font")])
def test_failed_card_keeps_source_and_body(wiki, monkeypatch, failure):
    article = WikiEntry("能天使", "https://prts.wiki/w/Exusiai", "PRTS", ("狙击",))
    wiki.wiki.resolve = AsyncMock(return_value=(article,))
    renderer = Mock(side_effect=failure if failure else None, return_value=False)
    monkeypatch.setattr("wiki_card.render_card", renderer)
    result = asyncio.run(
        collect_async_generator(wiki.fz_handler(FakeEvent(), "能天使"))
    )
    assert len(result) == 1 and result[0][0] == "plain"
    assert article.url in result[0][1] and "狙击" in result[0][1]
    renderer.assert_called_once()
    wiki._ensure_driver_locked.assert_not_awaited()


def test_disambiguation_wait_does_not_hold_browser_lock(wiki):
    opts = tuple(
        WikiEntry(k, "https://wiki.invalid/" + k, "Wiki", ("entry",))
        for k in ("A", "B")
    )
    wiki.wiki.resolve = AsyncMock(return_value=opts)

    async def wait(ev, candidates):
        assert not wiki.query_lock.locked()
        assert candidates == opts
        return None

    wiki._wait_for_choice = wait
    ev = FakeEvent()
    ev.stop_event = Mock()
    assert not asyncio.run(collect_async_generator(wiki.issac_handler(ev, "条目")))
    ev.stop_event.assert_called_once()


def test_public_screenshot_calls_are_serialized():
    plugin = FzInfoPlugin.__new__(FzInfoPlugin)
    plugin.query_lock = asyncio.Lock()
    active = 0
    max_active = 0

    async def screenshot(*_args, **_kwargs):
        nonlocal active, max_active
        active += 1
        max_active = max(max_active, active)
        await asyncio.sleep(0.01)
        active -= 1
        return True

    plugin._take_full_screenshot_locked = screenshot

    async def run_screenshots():
        await asyncio.gather(
            plugin.take_full_screenshot("https://a.example", "a.png"),
            plugin.take_full_screenshot("https://b.example", "b.png"),
        )

    asyncio.run(run_screenshots())

    assert max_active == 1


def test_expired_cache_cleanup(tmp_path):
    plugin = FzInfoPlugin.__new__(FzInfoPlugin)
    plugin.cache_dir = tmp_path
    plugin.keep_temp_time = 60

    expired = tmp_path / "expired.png"
    fresh = tmp_path / "fresh.png"
    expired.write_bytes(b"old")
    fresh.write_bytes(b"new")
    old_time = time.time() - 120
    os.utime(expired, (old_time, old_time))

    plugin._cleanup_expired_cache_sync()

    assert not expired.exists()
    assert fresh.exists()


def test_terminate_without_driver():
    plugin = FzInfoPlugin.__new__(FzInfoPlugin)
    plugin._choices = {}
    plugin.wiki = AsyncMock()
    plugin.wiki_browser = AsyncMock()
    plugin.driver = None
    plugin.query_lock = asyncio.Lock()

    asyncio.run(plugin.terminate())


def test_cache_path_does_not_use_character_as_filename(tmp_path):
    plugin = FzInfoPlugin.__new__(FzInfoPlugin)

    result = Path(
        plugin._cache_path(str(tmp_path), r"C:\\Windows\\system32\\drivers\\etc")
    )

    assert result.parent == tmp_path.resolve()
    assert result.suffix == ".png"
