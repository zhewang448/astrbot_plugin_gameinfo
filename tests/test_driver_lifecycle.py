import asyncio
from unittest.mock import AsyncMock, Mock

import pytest

import main


@pytest.fixture
def browser(monkeypatch, tmp_path):
    monkeypatch.setattr(main.StarTools, "get_data_dir", lambda _: tmp_path)
    manager = Mock()
    manager.return_value.install.return_value = "mock-driver"
    for name in (
        "ChromeDriverManager",
        "EdgeChromiumDriverManager",
        "GeckoDriverManager",
    ):
        monkeypatch.setattr(main, name, manager)
    webdriver = Mock()
    monkeypatch.setattr(main, "webdriver", webdriver)
    render = Mock(return_value=True)
    monkeypatch.setattr(main.FzInfoPlugin, "_take_full_screenshot_sync", render)
    return webdriver, manager, render


@pytest.mark.parametrize("name", ["Chrome", "Edge", "Firefox"])
def test_timeout_setup_failure_quits_partial_driver_once(browser, name):
    webdriver, _, render = browser
    plugin = main.FzInfoPlugin(None, {"browser_type": name.lower()})
    constructor = getattr(webdriver, name)
    driver = constructor.return_value
    driver.set_page_load_timeout.side_effect = main.WebDriverException("timeout setup")

    async def run():
        assert not await plugin.take_full_screenshot("wiki", "out.png", "fz")
        constructor.assert_called_once()
        driver.set_page_load_timeout.assert_called_once()
        driver.quit.assert_called_once_with()
        assert plugin.driver is None
        await plugin.terminate()
        driver.quit.assert_called_once_with()
        render.assert_not_called()

    asyncio.run(run())


@pytest.mark.parametrize("warm", [False, True])
def test_shutdown_rejects_screenshots_queued_on_both_sides_of_terminate(browser, warm):
    webdriver, manager, render = browser
    plugin = main.FzInfoPlugin(None, {})
    previous = Mock() if warm else None
    plugin.driver = previous

    async def run():
        # 模拟在途任务占锁，确保第一个请求先于 terminate 排队。
        async with plugin.query_lock:
            first = asyncio.create_task(plugin.take_full_screenshot("wiki", "a.png"))
            await asyncio.sleep(0)
            assert not first.done()
            closing = asyncio.create_task(plugin.terminate())
            await asyncio.sleep(0)
            assert not closing.done()
            last = asyncio.create_task(plugin.take_full_screenshot("wiki", "b.png"))
            await asyncio.sleep(0)
        await closing
        assert await first is False
        assert await last is False
        assert plugin.driver is None
        if previous is not None:
            previous.quit.assert_called_once_with()
        manager.assert_not_called()
        webdriver.Chrome.assert_not_called()
        render.assert_not_called()

    asyncio.run(run())


def test_disambiguation_reply_after_terminate_cannot_restart_driver(
    browser, monkeypatch
):
    webdriver, manager, render = browser
    plugin = main.FzInfoPlugin(None, {})
    plugin.driver = previous = Mock()
    event = Mock(
        unified_msg_origin="test:GroupMessage:42",
        get_group_id=Mock(return_value="42"),
        get_sender_id=Mock(return_value="7"),
        message_str="1",
        plain_result=str,
        send=AsyncMock(),
    )
    controller = Mock()
    waiting = asyncio.Event()

    def waiter(**kwargs):
        def decorate(handler):
            async def reply_after_unload(event, *, session_filter):
                key = session_filter.filter(event)
                assert plugin._choices[key] is asyncio.current_task()
                waiting.set()
                try:
                    await asyncio.Future()
                except asyncio.CancelledError:
                    # 模拟卸载发起取消时，已到达的有效回复仍由等待器交付。
                    await handler(controller, event)

            return reply_after_unload

        return decorate

    monkeypatch.setattr(main, "session_waiter", waiter)

    async def run():
        options = tuple(
            main.WikiEntry(k, "https://wiki.invalid/entry", "Wiki", ("test",))
            for k in ("a", "b")
        )
        plugin.wiki.resolve = AsyncMock(return_value=options)

        async def query():
            return [v async for v in plugin.game_info_handler(event, "issac", "item")]

        pending = asyncio.create_task(query())
        await asyncio.wait_for(waiting.wait(), timeout=2)
        await plugin.terminate()
        await asyncio.wait_for(pending, timeout=2)
        assert not plugin._choices

    asyncio.run(run())
    controller.stop.assert_called_once_with()
    event.send.assert_awaited_once()
    event.stop_event.assert_called_once_with()
    previous.quit.assert_called_once_with()
    manager.assert_not_called()
    webdriver.Chrome.assert_not_called()
    render.assert_not_called()
    event.image_result.assert_not_called()
    assert plugin.driver is None


def test_only_new_instance_can_start_driver_after_terminate(browser):
    webdriver, manager, render = browser

    async def run():
        old = main.FzInfoPlugin(None, {})
        await old.terminate()
        assert await old.take_full_screenshot("wiki", "old.png") is False
        async with old.query_lock:
            assert not await old._ensure_driver_locked()
        manager.assert_not_called()
        webdriver.Chrome.assert_not_called()
        render.assert_not_called()

        new = main.FzInfoPlugin(None, {})
        assert await new.take_full_screenshot("wiki", "new.png")
        manager.return_value.install.assert_called_once_with()
        webdriver.Chrome.assert_called_once()
        render.assert_called_once()
        assert new.driver is webdriver.Chrome.return_value
        await new.terminate()
        webdriver.Chrome.return_value.quit.assert_called_once_with()

    asyncio.run(run())
