import asyncio
import inspect
import runpy
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

import main


GAMES = {
    "sr": {"崩铁wiki查询", "星穹铁道wiki查询", "星铁wiki查询", "崩坏星穹铁道wiki查询"},
    "fz": {"方舟wiki查询", "明日方舟wiki查询"},
    "ys": {"原神wiki查询"},
    "zzz": {"绝区零wiki查询"},
    "ww": {"鸣潮wiki查询"},
    "issac": {"以撒wiki查询", "isaacinfo"},
    "endfield": {"终末地wiki查询"},
}


async def collect(stream):
    return [item async for item in stream]


def load_commands(monkeypatch):
    # Record the actual decorator targets without reloading the shared main module.
    def record(attribute, value):
        def decorate(handler):
            setattr(handler, attribute, value)
            return handler

        return decorate

    def command(name, alias=()):
        return record("registration", (name, set(alias)))

    monkeypatch.setattr(main.filter, "command", command)
    monkeypatch.setattr(
        main.filter, "permission_type", lambda role: record("permission", role)
    )
    cls = runpy.run_path(main.__file__)["FzInfoPlugin"]
    handlers = {}
    for handler in vars(cls).values():
        if hasattr(handler, "registration"):
            name, _ = handler.registration
            assert name not in handlers
            handlers[name] = handler
    return handlers


@pytest.fixture
def commands(monkeypatch):
    return load_commands(monkeypatch)


@pytest.fixture
def plugin(tmp_path, monkeypatch):
    monkeypatch.setattr(main.StarTools, "get_data_dir", lambda _: tmp_path)
    instance = main.FzInfoPlugin(None, {})
    instance._ensure_driver_locked = AsyncMock(side_effect=AssertionError("browser"))
    instance._maybe_cleanup_cache = AsyncMock()
    instance.wiki_browser.capture = AsyncMock(return_value=False)
    instance.take_full_screenshot = AsyncMock(return_value=True)
    return instance


@pytest.fixture
def event():
    return SimpleNamespace(plain_result=str, image_result=Path)


@pytest.mark.parametrize("game", GAMES)
def test_registered_wiki_command(commands, plugin, event, game):
    handler = commands[game + "info"]
    assert handler.registration[1] == GAMES[game]
    assert not hasattr(handler, "permission")
    url = "https://wiki.invalid/entry"
    item = main.WikiEntry("A B", url, "Test Wiki", ("wiki data",))
    plugin.wiki.resolve = AsyncMock(return_value=(item,))
    plugin._article_image = AsyncMock(return_value="entry.png")
    source, image = asyncio.run(collect(handler(plugin, event, "  A B  ")))
    assert plugin.gamelist[game]["name"] in source
    assert "A B" in source and url in source
    plugin.wiki.resolve.assert_awaited_once_with(game, "A B", directory_only=True)
    assert image == Path("entry.png")
    plugin._article_image.assert_awaited_once_with(event, game, item, None)
    plugin._ensure_driver_locked.assert_not_awaited()


@pytest.mark.parametrize("native", [True, False], ids=["greedy", "legacy"])
@pytest.mark.parametrize("name", ["", "0", "00123", "A B"])
def test_framework_argument_binding(monkeypatch, plugin, event, native, name):
    class GreedyStr(str):
        pass

    command_module = ModuleType("astrbot.core.star.filter.command")
    if native:
        command_module.GreedyStr = GreedyStr
    monkeypatch.setitem(sys.modules, command_module.__name__, command_module)
    handlers = load_commands(monkeypatch)
    plugin.wiki.resolve = AsyncMock(return_value=())

    async def run():
        for game, aliases in GAMES.items():
            handler = handlers[game + "info"]
            param = inspect.signature(handler).parameters["character"]
            # AstrBot uses the default instead of the annotation if present.
            if native:
                assert param.default is inspect.Parameter.empty
                assert param.annotation is GreedyStr
                parsed = " ".join(name.split())
            else:
                assert param.default == ""
                parsed = name.split()[0] if name else ""
            for command in [game + "info", *aliases]:
                event.message_str = f"{command} {name}".strip()
                plugin.wiki.resolve.reset_mock()
                results = await collect(handler(plugin, event, character=parsed))
                if name:
                    plugin.wiki.resolve.assert_awaited_once_with(
                        game, name, directory_only=True
                    )
                else:
                    assert results == ["角色名不能为空"]
                    plugin.wiki.resolve.assert_not_awaited()

    asyncio.run(run())


@pytest.mark.parametrize("character", [None, "", "  \t "])
def test_empty_query_stops_before_lookup(plugin, event, character):
    plugin.wiki.resolve = AsyncMock()
    assert asyncio.run(collect(plugin.sr_handler(event, character))) == [
        "角色名不能为空"
    ]
    plugin.wiki.resolve.assert_not_awaited()
    plugin._maybe_cleanup_cache.assert_not_awaited()


def test_unknown_game_stops_before_lookup(plugin, event):
    plugin.wiki.resolve = AsyncMock()
    stream = plugin.game_info_handler(event, "unknown", "A")
    assert asyncio.run(collect(stream)) == ["还不支持该游戏喵"]
    plugin.wiki.resolve.assert_not_awaited()
    plugin._maybe_cleanup_cache.assert_not_awaited()


def test_screenshot_is_admin_only_and_disabled_before_validation(
    commands, plugin, event, monkeypatch
):
    handler = commands["getscreenshot"]
    assert handler.permission == main.filter.PermissionType.ADMIN
    validate = Mock(side_effect=AssertionError("unexpected URL validation"))
    monkeypatch.setitem(handler.__globals__, "validate_public_http_url", validate)
    result = asyncio.run(collect(handler(plugin, event, "https://wiki.invalid")))
    assert "已关闭" in result[0]
    validate.assert_not_called()
    plugin.take_full_screenshot.assert_not_awaited()


@pytest.mark.parametrize("url", [None, "http://[::1]/", "https://10.0.0.1/"])
def test_enabled_screenshot_rejects_invalid_targets(plugin, event, url):
    plugin.enable_getscreenshot = True
    result = asyncio.run(collect(plugin.getscreenshot_handler(event, url)))
    assert result[0].startswith("URL 不安全" if url else "URL 不能为空")
    plugin._maybe_cleanup_cache.assert_not_awaited()
    plugin.take_full_screenshot.assert_not_awaited()


def test_enabled_screenshot_renders_only_normalized_url(plugin, event):
    plugin.enable_getscreenshot = True
    stream = plugin.getscreenshot_handler(event, " HTTPS://1.1.1.1?q=1#omit ")
    (image,) = asyncio.run(collect(stream))
    assert image.parent == plugin.cache_dir / "screenshots"
    plugin.take_full_screenshot.assert_awaited_once_with(
        url="https://1.1.1.1/?q=1", output_path=str(image)
    )
