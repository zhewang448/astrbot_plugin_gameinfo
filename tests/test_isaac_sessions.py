import asyncio
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

import main


def event(user, group="room", isolated=False):
    # 共享 UMO 或只有发送者 ID 的 UMO 都不能单独作为选择的会话键。
    return SimpleNamespace(
        unified_msg_origin="test:group:" + (user if isolated else group),
        get_sender_id=lambda: user,
        get_group_id=lambda: group,
        plain_result=str,
        image_result=Path,
        stop_event=Mock(),
        send=AsyncMock(),
    )


@pytest.fixture
def sessions(tmp_path, monkeypatch):
    monkeypatch.setattr(main.StarTools, "get_data_dir", lambda _: tmp_path)
    plugin = main.FzInfoPlugin(None, {})
    plugin.last_cache_cleanup = main.time.monotonic()
    active = {}

    def waiter(timeout, record_history_chains):
        assert timeout == 60 and not record_history_chains

        def decorate(handler):
            async def wait(owner, session_filter):
                key = session_filter.filter(owner)
                assert key not in active
                done = asyncio.get_running_loop().create_future()
                controller = SimpleNamespace(
                    stop=lambda: done.set_result(None), keep=Mock()
                )
                active[key] = (handler, controller, done)
                try:
                    await done
                finally:
                    active.pop(key)

            return wait

        return decorate

    monkeypatch.setattr(main, "session_waiter", waiter)
    options = tuple(
        main.WikiEntry(k, "https://wiki.invalid/" + k, "Wiki", ("item",))
        for k in ("A", "B")
    )
    plugin.wiki.resolve = AsyncMock(return_value=options)
    plugin.wiki_browser.capture = AsyncMock(return_value=False)
    plugin.card = Mock(return_value=True)
    monkeypatch.setattr("wiki_card.render_card", plugin.card)
    plugin._ensure_driver_locked = AsyncMock(
        side_effect=AssertionError("wiki opened browser")
    )

    async def query(owner):
        return [v async for v in plugin.issac_handler(owner, "item")]

    async def start(owner):
        task = asyncio.create_task(query(owner))
        for _ in range(10):
            await asyncio.sleep(0)
            if owner.send.await_count:
                break
        assert owner.send.await_count == 1
        return task

    async def reply(sender, text):
        key = main._ChoiceFilter().filter(sender)
        if key not in active:
            return False
        handler, controller, _ = active[key]
        sender.message_str = text
        await handler(controller, sender)
        return True

    return plugin, start, active, reply


@pytest.mark.parametrize("isolated", [False, True])
def test_choice_is_scoped_to_origin_group_and_sender(sessions, isolated):
    plugin, start, active, reply = sessions

    async def run():
        alice = event("alice", isolated=isolated)
        bob = event("bob", isolated=isolated)
        first = await start(alice)
        assert not await reply(bob, "1")
        assert not await reply(event("alice", "other", isolated), "取消")
        second = await start(bob)
        assert len(active) == 2 and not plugin.query_lock.locked()
        await reply(bob, "取消")
        await second
        assert not first.done()
        await reply(alice, "9")
        await reply(alice, "oops")
        controller = next(iter(active.values()))[1]
        assert controller.keep.call_count == 2
        controller.keep.assert_called_with(timeout=60, reset_timeout=True)
        await reply(alice, "2")
        await first
        assert not active and not plugin._choices
        assert plugin.card.call_args.args[2]["url"] == "https://wiki.invalid/B"
        plugin.card.assert_called_once()
        plugin._ensure_driver_locked.assert_not_awaited()

    asyncio.run(asyncio.wait_for(run(), 3))


def test_numbered_snapshot_skips_list_render_and_stops_timer_before_lock(sessions):
    plugin, start, active, reply = sessions

    async def run():
        for title in ("A", "B"):
            owner = event("alice")
            task = await start(owner)
            assert owner.send.await_args.args[0].startswith(f"1. {title}\n")
            assert plugin.card.call_count == int(title == "B")
            plugin.wiki.resolve.return_value = plugin.wiki.resolve.return_value[::-1]
            async with plugin.query_lock:
                timer = next(iter(active.values()))[2]
                await reply(owner, "1")
                assert timer.done()
                for _ in range(10):
                    await asyncio.sleep(0)
                assert not task.done() and not active
            results = await task
            assert isinstance(results[-1], Path)
            assert all("超时" not in str(c) for c in owner.send.await_args_list)
        assert [c.args[2]["title"] for c in plugin.card.call_args_list] == ["A", "B"]

    asyncio.run(asyncio.wait_for(run(), 3))


def test_timeout_or_unload_releases_pending_choice(sessions):
    plugin, start, active, reply = sessions

    async def run():
        owner = event("alice")
        first = await start(owner)
        next(iter(active.values()))[2].set_exception(TimeoutError())
        await first
        assert "超时" in owner.send.await_args.args[0]
        assert not plugin._choices and not active
        second = await start(event("alice"))
        await plugin.terminate()
        await second
        assert not active and not plugin._choices
        assert not await reply(owner, "1")
        plugin.card.assert_not_called()

    asyncio.run(asyncio.wait_for(run(), 3))
