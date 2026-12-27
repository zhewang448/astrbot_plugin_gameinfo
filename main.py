import asyncio
import json
import os
import stat
import time
import uuid
from pathlib import Path

from astrbot.api.event import filter, AstrMessageEvent
from astrbot.api.star import Context, Star, register, StarTools
from astrbot.core.config.astrbot_config import AstrBotConfig
from astrbot.api import logger
from selenium import webdriver
from selenium.common.exceptions import WebDriverException
from selenium.webdriver.chrome.options import (
    Options as ChromeOptions,
)
from selenium.webdriver.edge.options import Options as EdgeOptions
from selenium.webdriver.firefox.options import Options as FirefoxOptions
from webdriver_manager.chrome import ChromeDriverManager
from webdriver_manager.microsoft import (
    EdgeChromiumDriverManager,
)
from webdriver_manager.firefox import GeckoDriverManager
from selenium.webdriver.support.ui import WebDriverWait

try:
    from astrbot.api.util import SessionController, SessionFilter, session_waiter
except ImportError:  # AstrBot < 4.30
    from astrbot.core.utils.session_waiter import (
        SessionController,
        SessionFilter,
        session_waiter,
    )

try:
    from astrbot.core.star.filter.command import GreedyStr
except ImportError:  # 旧版 AstrBot 没有 GreedyStr
    GreedyStr = str

if __package__:
    from .wiki_screenshot import WikiBrowser
    from .wiki_lookup import WikiLookup, WikiEntry
    from .gameinfo_utils import (
        UnsafeUrlError,
        build_cache_path,
        validate_public_http_url,
    )
else:
    from wiki_screenshot import WikiBrowser
    from wiki_lookup import WikiLookup, WikiEntry
    from gameinfo_utils import (
        UnsafeUrlError,
        build_cache_path,
        validate_public_http_url,
    )


def _wiki_arguments(handler):
    """新框架直接使用无默认值的 GreedyStr；旧框架保留可选字符串参数。"""
    if GreedyStr is not str:
        return handler

    async def legacy(self, event: AstrMessageEvent, character: str = ""):
        # 旧版仅传首个词，从已通过指令过滤的消息中取回完整名称。
        parts = getattr(event, "message_str", "").split(maxsplit=1)
        if len(parts) == 2:
            character = parts[1]
        async for result in handler(self, event, character):
            yield result

    # 不使用 wraps：框架通过 inspect.signature 读取兼容入口的空串默认值。
    legacy.__name__ = handler.__name__
    legacy.__qualname__ = handler.__qualname__
    legacy.__doc__ = handler.__doc__
    return legacy


class _ChoiceFilter(SessionFilter):
    def filter(self, event: AstrMessageEvent) -> str:
        # 群聊关闭隔离时 UMO 可能被多人共享，部分平台隔离后又不包含群号。
        return json.dumps(
            [
                "gameinfo:article",
                event.unified_msg_origin,
                event.get_group_id(),
                event.get_sender_id(),
            ]
        )


@register(
    "astrbot_plugin_gameinfo",
    "bushikq",
    "查询七款游戏的 Wiki 原网页长图与资料摘要",
    "1.2.6",
)
class FzInfoPlugin(Star):
    def __init__(self, context: Context, config: AstrBotConfig):
        super().__init__(context)
        self.data_dir = StarTools.get_data_dir("astrbot_plugin_gameinfo")
        self.plugin_dir = os.path.dirname(__file__)
        self.assets_dir = os.path.join(self.plugin_dir, "assets")
        self.cache_dir = self.data_dir / "cache"
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.config = config
        self.browser_type = str(self.config.get("browser_type", "chrome")).lower()
        self.driver_path = str(self.config.get("driver_path", "")).strip().strip('"')
        try:
            keep_temp_minutes = max(0, int(self.config.get("keep_temp_time", 60)))
        except (TypeError, ValueError):
            logger.warning("keep_temp_time 配置无效，已使用默认值 60 分钟")
            keep_temp_minutes = 60
        self.keep_temp_time = keep_temp_minutes * 60
        self.enable_getscreenshot = bool(self.config.get("enable_getscreenshot", False))
        self.disable_browser_sandbox = bool(
            self.config.get("disable_browser_sandbox", False)
        )
        self.driver = None
        self._closing = False
        self._choices: dict[str, asyncio.Task] = {}
        self.query_lock = asyncio.Lock()
        self.cache_cleanup_lock = asyncio.Lock()
        self.last_cache_cleanup = 0.0
        self.wiki = WikiLookup(self.keep_temp_time)
        self.wiki_browser = WikiBrowser()

        if self.browser_type not in {"chrome", "edge", "firefox"}:
            logger.warning(f"不支持的浏览器类型: {self.browser_type}，已回退到 chrome")
            self.browser_type = "chrome"
        if self.driver_path and not os.path.exists(self.driver_path):
            logger.warning(f"驱动路径不存在: {self.driver_path}，将尝试自动安装")
            self.driver_path = ""

        self.gamelist = {
            key: {"name": name, "output_dir": str(self.cache_dir / f"{key}assets")}
            for key, name in {
                "fz": "明日方舟",
                "ys": "原神",
                "sr": "崩坏：星穹铁道",
                "zzz": "绝区零",
                "ww": "鸣潮",
                "issac": "以撒的结合：重生",
                "endfield": "终末地",
            }.items()
        }

    def _handle_driver_manager(self) -> bool:
        """同步创建浏览器；只允许通过异步线程包装调用。"""
        if self._closing:
            return False
        if self.driver:
            return True

        def add_chromium_arguments(options):
            options.add_argument("--headless=new")
            options.add_argument("--disable-gpu")
            options.add_argument("--window-size=1920,1080")
            options.add_argument("--disable-logging")
            options.add_argument("--disable-dev-shm-usage")
            if self.disable_browser_sandbox:
                options.add_argument("--no-sandbox")
            if hasattr(options, "add_experimental_option"):
                options.add_experimental_option("excludeSwitches", ["enable-logging"])

        driver = None
        try:
            if self.browser_type == "edge":
                options = EdgeOptions()
                add_chromium_arguments(options)
                service = webdriver.edge.service.Service(
                    self.driver_path or EdgeChromiumDriverManager().install()
                )
                driver = webdriver.Edge(service=service, options=options)
            elif self.browser_type == "firefox":
                options = FirefoxOptions()
                options.add_argument("-headless")
                options.add_argument("--width=1920")
                options.add_argument("--height=1080")
                service = webdriver.firefox.service.Service(
                    self.driver_path or GeckoDriverManager().install()
                )
                driver = webdriver.Firefox(service=service, options=options)
            else:
                options = ChromeOptions()
                add_chromium_arguments(options)
                service = webdriver.chrome.service.Service(
                    self.driver_path or ChromeDriverManager().install()
                )
                driver = webdriver.Chrome(service=service, options=options)
            driver.set_page_load_timeout(30)
            if self._closing:
                self._quit_driver(driver)
                return False
            self.driver = driver
            logger.info(f"浏览器驱动初始化成功: {self.browser_type}")
            return True
        except Exception as e:
            self._quit_driver(driver)
            self.driver = None
            logger.error(
                f"浏览器驱动初始化失败: {e}，请检查浏览器安装或配置 driver_path",
                exc_info=True,
            )
            return False

    @staticmethod
    async def _run_locked(function, *args):
        """取消协程时也要等工作线程退出，避免提前释放共享资源的锁。"""
        worker = asyncio.create_task(asyncio.to_thread(function, *args))
        try:
            return await asyncio.shield(worker)
        except asyncio.CancelledError:
            while not worker.done():
                try:
                    await asyncio.shield(worker)
                except asyncio.CancelledError:
                    continue
                except Exception:
                    break
            if not worker.cancelled():
                worker.exception()
            raise

    async def _ensure_driver_locked(self) -> bool:
        if self._closing:
            return False
        if self.driver:
            return True
        return await self._run_locked(self._handle_driver_manager) and not self._closing

    def _close_driver_sync(self) -> None:
        driver, self.driver = self.driver, None
        self._quit_driver(driver)

    @staticmethod
    def _quit_driver(driver) -> None:
        if driver is None:
            return
        try:
            driver.quit()
        except Exception as e:
            logger.warning(f"关闭浏览器驱动失败: {e}")

    @staticmethod
    def _cache_path(output_dir: str, key: str) -> str:
        os.makedirs(output_dir, exist_ok=True)
        return os.fspath(build_cache_path(Path(output_dir), key))

    def _temporary_path(self, event: AstrMessageEvent, output_dir: str) -> str:
        # 事件托管文件不能被并发查询的缓存扫描提前删除。先登记再启动线程，
        # 这样即使截图期间取消，也由原事件在发送/清理结束后回收。
        track = getattr(event, "track_temporary_local_file", None)
        if callable(track):
            directory = self.data_dir / "event_media"
            directory.mkdir(exist_ok=True)
            path = str(directory / f"{uuid.uuid4().hex}.png")
            try:
                track(path)
                return path
            except (NotImplementedError, TypeError):
                logger.warning("当前适配器不支持事件临时文件，改用延迟回收")
        os.makedirs(output_dir, exist_ok=True)
        return os.path.join(output_dir, f"once-{uuid.uuid4().hex}.png")

    def _detail_path(self, event: AstrMessageEvent, game: str, key: str) -> str:
        directory = self.gamelist[game]["output_dir"]
        if not self.keep_temp_time:
            return self._temporary_path(event, directory)
        return self._cache_path(directory, key)

    def _cache_is_fresh(self, path: str) -> bool:
        if self.keep_temp_time <= 0:
            return False
        try:
            info = os.stat(path)
        except OSError:
            return False
        return (
            stat.S_ISREG(info.st_mode)
            and info.st_size > 0
            and time.time() - info.st_mtime < self.keep_temp_time
        )

    async def _maybe_cleanup_cache(self) -> None:
        if time.monotonic() - self.last_cache_cleanup < 600:
            return
        async with self.cache_cleanup_lock:
            if time.monotonic() - self.last_cache_cleanup < 600:
                return
            async with self.query_lock:
                # 只在取得浏览器锁、即将启动清理线程时占用本轮间隔。
                self.last_cache_cleanup = time.monotonic()
                await self._run_locked(self._cleanup_expired_cache_sync)

    def _cleanup_expired_cache_sync(self) -> None:
        now = time.time()
        for root, _, files in os.walk(self.cache_dir):
            for filename in files:
                if not filename.endswith(".png"):
                    continue
                path = os.path.join(root, filename)
                try:
                    ttl = self.keep_temp_time
                    if filename.startswith("once-"):
                        ttl = max(600, ttl)
                    if now - os.path.getmtime(path) >= ttl:
                        os.remove(path)
                except FileNotFoundError:
                    continue
                except OSError as e:
                    logger.warning(f"清理缓存失败 {path}: {e}")

    async def game_info_handler(
        self,
        event: AstrMessageEvent,
        game: str | None = None,
        character: str | None = None,
    ):
        """Capture the original article before requesting data for any fallback.

        Args:
            event: Current command event.
            game: A registered game identifier.
            character: Full article title, alias or supported numeric ID.

        Yields:
            The original screenshot, or a labelled fallback with its source link.
        """
        character = " ".join((character or "").split())
        if not character:
            yield event.plain_result("角色名不能为空")
            return
        if game not in self.gamelist:
            yield event.plain_result("还不支持该游戏喵")
            return
        if len(character) > 100:
            yield event.plain_result("词条名太长，请使用 100 个字符以内的名称。")
            return
        if self._closing:
            return
        name = self.gamelist[game]["name"]
        try:
            options = await self.wiki.resolve(game, character, directory_only=True)
        except asyncio.CancelledError:
            if self._closing:
                return
            raise
        except Exception as exc:
            logger.warning(
                "Wiki lookup unavailable for %s: %s", game, type(exc).__name__
            )
            yield event.plain_result(
                f"《{name}》资料源暂时不可用，未取得有效词条，请稍后再试。"
            )
            return
        if self._closing:
            return
        if not options:
            yield event.plain_result(
                f"《{name}》未找到「{character}」，请核对名称或使用完整词条名。"
            )
            return
        if len(options) > 1:
            try:
                index = await self._wait_for_choice(event, options)
            finally:
                event.stop_event()
            if index is None or self._closing:
                return
            entry = options[index]
        else:
            entry = options[0]
        if self._closing:
            return
        shot = None
        ready = False
        try:
            await self._maybe_cleanup_cache()
            # Page images and fallback cards never share keys with each other or legacy files.
            shot = self._detail_path(event, game, "webpage-v3:" + entry.url)
            ready = self._cache_is_fresh(shot) or await self.wiki_browser.capture(
                game, entry, shot
            )
        except asyncio.CancelledError:
            if self._closing:
                return
            raise
        except Exception as exc:
            logger.warning(
                "Screenshot unavailable for %s: %s", game, type(exc).__name__
            )
        if self._closing:
            return
        if ready and shot:
            yield event.image_result(shot)
            return
        if entry.partial:
            try:
                resolved = await self.wiki.resolve(game, entry.title)
                entry = next(
                    v for v in resolved if v.url == entry.url and not v.partial
                )
            except asyncio.CancelledError:
                if self._closing:
                    return
                raise
            except Exception as exc:
                logger.warning(
                    "Wiki detail unavailable for %s: %s", game, type(exc).__name__
                )
                yield event.plain_result(
                    f"「{entry.title}」详情暂时不可用，请查看原文：{entry.url}"
                )
                return
        caption = f"原网页截图暂不可用，以下为资料摘要。\n{name} · {entry.title}\n来源：{entry.source}  {entry.url}"
        if game == "issac":
            adapted = " / Isaac Codex" if "Isaac Codex" in entry.source else ""
            caption += f"\n资料改编自 wiki.gg 贡献者{adapted} · CC BY-SA 4.0\nhttps://creativecommons.org/licenses/by-sa/4.0/"
        try:
            path = await self._article_image(
                event, game, entry, shot if not self.keep_temp_time else None
            )
        except Exception as exc:
            logger.warning("Wiki rendering failed for %s: %s", game, type(exc).__name__)
            path = None
        if self._closing:
            return
        if path:
            yield event.plain_result(caption)
            yield event.image_result(path)
        else:
            body = "\n".join(entry.lines)
            if len(body) > 1800:
                body = body[:1770] + "…（完整内容见原文）"
            yield event.plain_result(f"{caption}\n\n{body}")

    async def _article_image(
        self,
        event: AstrMessageEvent,
        game: str,
        entry: WikiEntry,
        temporary: str | None = None,
    ) -> str | None:
        """Render only trusted structured content; never read a legacy screenshot.

        Args:
            event: Owner of a temporary image if caching is disabled.
            game: Game key used for the output directory and palette.
            entry: Validated, immutable article snapshot.
            temporary: Reuse the same event-owned path after a failed screenshot.

        Returns:
            A completed image path or None to send the article as text.
        """
        if __package__:
            from .wiki_card import render_card
        else:
            from wiki_card import render_card
        content = {
            "title": entry.title,
            "source": entry.source,
            "url": entry.url,
            "lines": list(entry.lines),
        }
        key = "article-v1:" + json.dumps(content, sort_keys=True, ensure_ascii=False)
        async with self.query_lock:
            if self._closing:
                return None
            path = temporary or self._detail_path(event, game, key)
            if self._cache_is_fresh(path):
                return path
            if await self._run_locked(
                render_card, game, self.gamelist[game]["name"], content, path
            ):
                return path
        return None

    @filter.command(
        "srinfo",
        alias={
            "崩铁wiki查询",
            "星穹铁道wiki查询",
            "星铁wiki查询",
            "崩坏星穹铁道wiki查询",
        },
    )
    @_wiki_arguments
    async def sr_handler(self, event: AstrMessageEvent, character: GreedyStr):
        """输入 srinfo [角色名]    优先返回原始 Wiki 网页长图"""
        async for ret in self.game_info_handler(
            event=event, game="sr", character=character
        ):
            yield ret

    @filter.command("fzinfo", alias={"方舟wiki查询", "明日方舟wiki查询"})
    @_wiki_arguments
    async def fz_handler(self, event: AstrMessageEvent, character: GreedyStr):
        """输入 fzinfo [角色名]    优先返回原始 Wiki 网页长图"""
        async for ret in self.game_info_handler(
            event=event, game="fz", character=character
        ):
            yield ret

    @filter.command("ysinfo", alias={"原神wiki查询"})
    @_wiki_arguments
    async def ys_handler(self, event: AstrMessageEvent, character: GreedyStr):
        """输入 ysinfo [角色名]    优先返回原始 Wiki 网页长图"""
        async for ret in self.game_info_handler(
            event=event, game="ys", character=character
        ):
            yield ret

    @filter.command("zzzinfo", alias={"绝区零wiki查询"})
    @_wiki_arguments
    async def zzz_handler(self, event: AstrMessageEvent, character: GreedyStr):
        """输入 zzzinfo [角色名]    优先返回原始 Wiki 网页长图"""
        async for ret in self.game_info_handler(
            event=event, game="zzz", character=character
        ):
            yield ret

    @filter.command("wwinfo", alias={"鸣潮wiki查询"})
    @_wiki_arguments
    async def ww_handler(self, event: AstrMessageEvent, character: GreedyStr):
        """输入 wwinfo [角色名]    优先返回原始 Wiki 网页长图"""
        async for ret in self.game_info_handler(
            event=event, game="ww", character=character
        ):
            yield ret

    @filter.command("issacinfo", alias={"以撒wiki查询", "isaacinfo"})
    @_wiki_arguments
    async def issac_handler(self, event: AstrMessageEvent, character: GreedyStr):
        """输入 issacinfo [词条名]    优先返回原始 Wiki 网页长图"""
        async for ret in self.game_info_handler(
            event=event, game="issac", character=character
        ):
            yield ret

    @filter.command("endfieldinfo", alias={"终末地wiki查询"})
    @_wiki_arguments
    async def endfield_handler(self, event: AstrMessageEvent, character: GreedyStr):
        """输入 endfieldinfo [角色名]    优先返回原始 Wiki 网页长图"""
        async for ret in self.game_info_handler(
            event=event, game="endfield", character=character
        ):
            yield ret

    async def _wait_for_choice(
        self, event: AstrMessageEvent, options: tuple[WikiEntry, ...]
    ) -> int | None:
        """只等待输入；图卡渲染不受输入超时限制。"""
        scope = _ChoiceFilter()
        key = scope.filter(event)
        if key in self._choices:
            await event.send(event.plain_result("请先完成上一次选择，或回复“取消”。"))
            return None

        selected = None

        @session_waiter(timeout=60, record_history_chains=False)
        async def receive(controller: SessionController, reply: AstrMessageEvent):
            nonlocal selected
            choice = reply.message_str.strip()
            if choice == "取消":
                controller.stop()
                return
            try:
                index = int(choice) - 1
            except ValueError:
                message = "无效输入。请输入一个阿拉伯数字作为选项序号。"
            else:
                if 0 <= index < len(options):
                    selected = index
                    controller.stop()
                    return
                message = f"选项超出范围。请输入1到{len(options)}之间的数字。"
            controller.keep(timeout=60, reset_timeout=True)
            await reply.send(reply.plain_result(message))

        # 编号和目标使用同一份快照，不再加载并截图第二份列表页。
        lines = [
            f"{n}. {' '.join(item.title.split())}" for n, item in enumerate(options, 1)
        ]
        lines.append("请输入你要查看的选项序号数字，输入“取消”可退出")
        wait = asyncio.create_task(receive(event, session_filter=scope))
        self._choices[key] = wait
        try:
            await asyncio.sleep(0)  # 先注册等待，再展示选项，避免漏掉即时回复。
            if self._closing:
                return None
            await event.send(event.plain_result("\n".join(lines)))
            try:
                await wait
            except TimeoutError:
                await event.send(event.plain_result("已退出wiki查询，操作超时"))
                return None
            if selected is None and not self._closing:
                await event.send(event.plain_result("已退出wiki查询~"))
            return selected
        except asyncio.CancelledError:
            if not self._closing:
                raise
            return None
        finally:
            self._choices.pop(key, None)
            if not wait.done():
                wait.cancel()
            await asyncio.gather(wait, return_exceptions=True)

    async def take_full_screenshot(
        self, url: str, output_path: str, game: str | None = None, delay: int = 10
    ) -> bool:
        """线程化并串行执行完整页面截图。"""
        async with self.query_lock:
            return await self._take_full_screenshot_locked(
                url, output_path, game, delay
            )

    async def _take_full_screenshot_locked(
        self, url: str, output_path: str, game: str | None = None, delay: int = 10
    ) -> bool:
        if not await self._ensure_driver_locked():
            return False
        return await self._run_locked(
            self._take_full_screenshot_sync, url, output_path, game, delay
        )

    def _take_full_screenshot_sync(
        self, url: str, output_path: str, game: str | None, delay: int
    ) -> bool:
        """
        截取指定网站的完整页面截图并保存到本地

        Args:
            url: 要截图的网站URL
            output_path: 截图保存路径
            delay: 页面加载等待时间(秒)

        Returns:
            bool: 截图是否成功
        """
        temp_path = f"{output_path}.{uuid.uuid4().hex}.tmp.png"
        try:
            logger.info(f"开始截图: {url}")
            driver = self.driver

            def validate_current_url() -> None:
                validate_public_http_url(driver.current_url)

            driver.get(url)
            validate_current_url()
            WebDriverWait(driver, 15).until(
                lambda current: (
                    current.execute_script("return document.readyState") == "complete"
                )
            )
            time.sleep(max(0, float(delay)))
            validate_current_url()

            def document_height() -> int:
                return int(
                    driver.execute_script(
                        "return Math.max(document.body.scrollHeight, "
                        "document.documentElement.scrollHeight);"
                    )
                )

            scroll_pause_time = 0.75
            previous_height = 0
            stable_rounds = 0
            for _ in range(20):
                driver.execute_script(
                    "window.scrollTo(0, document.documentElement.scrollHeight);"
                )
                time.sleep(scroll_pause_time)
                new_height = document_height()
                if new_height == previous_height:
                    stable_rounds += 1
                else:
                    previous_height = new_height
                    stable_rounds = 0
                if stable_rounds >= 2:
                    break
            last_height = document_height()
            capture_height = max(1080, min(int(last_height), 30000))
            if last_height > capture_height:
                logger.warning(
                    f"页面高度 {last_height}px 超过安全上限，截图截断为 "
                    f"{capture_height}px"
                )
            logger.info(f"页面截图高度: {capture_height}px")
            driver.set_window_size(1920, capture_height)
            driver.execute_script("window.scrollTo(0, 0);")
            validate_current_url()
            if not driver.save_screenshot(temp_path):
                raise RuntimeError("浏览器未能保存截图")
            if not os.path.isfile(temp_path) or os.path.getsize(temp_path) == 0:
                raise RuntimeError("浏览器生成了空截图")
            os.replace(temp_path, output_path)
            logger.info(f"截图成功保存到: {output_path}")
            return True
        except WebDriverException as e:
            logger.error(f"浏览器截图失败: {e}", exc_info=True)
            self._close_driver_sync()
            return False
        except Exception as e:
            logger.error(f"截图失败: {e}", exc_info=True)
            return False
        finally:
            try:
                if os.path.exists(temp_path):
                    os.remove(temp_path)
            except OSError:
                pass

    @filter.permission_type(filter.PermissionType.ADMIN)
    @filter.command("getscreenshot")
    async def getscreenshot_handler(
        self, event: AstrMessageEvent, url: str | None = None
    ):
        """输入 getscreenshot [URL] 获取网页截图，仅管理员可用。"""
        if not self.enable_getscreenshot:
            yield event.plain_result(
                "网页截图功能已关闭，请联系管理员启用 enable_getscreenshot"
            )
            return
        if not url:
            yield event.plain_result("URL 不能为空")
            return
        try:
            safe_url = await asyncio.to_thread(validate_public_http_url, url)
        except UnsafeUrlError as exc:
            yield event.plain_result(f"URL 不安全：{exc}")
            return

        await self._maybe_cleanup_cache()
        output_dir = os.path.join(self.cache_dir, "screenshots")
        output_path = self._temporary_path(event, output_dir)
        success = await self.take_full_screenshot(url=safe_url, output_path=output_path)
        if success:
            yield event.image_result(output_path)
        else:
            yield event.plain_result("截图失败，请检查URL是否可公开访问")

    async def terminate(self):
        """可选择实现异步的插件销毁方法，当插件被卸载/停用时会调用。"""
        self._closing = True
        waits = list(self._choices.values())
        self._choices.clear()
        for wait in waits:
            wait.cancel()
        if waits:
            await asyncio.gather(*waits, return_exceptions=True)
        await self.wiki.close()
        await self.wiki_browser.close()
        async with self.query_lock:
            await self._run_locked(self._close_driver_sync)

    @filter.command("infohelp", alias={"gameinfo帮助"})
    async def help_handler(self, event: AstrMessageEvent):
        """获取帮助"""
        help_path = os.path.join(self.assets_dir, "help.png")
        yield event.image_result(help_path)
        yield event.plain_result(
            "优先发送 Wiki 原网页长图；截图不可用时提供资料摘要和链接。示例：/srinfo 三月七、/isaacinfo 硫磺火。以撒旧拼写 /issacinfo 仍可用。"
        )
