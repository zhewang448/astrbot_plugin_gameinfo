"""Bounded lookup and validation for public game encyclopedias."""

import asyncio
import re
import time
from collections import OrderedDict
from dataclasses import dataclass, replace
from urllib.parse import urlsplit

import aiohttp


@dataclass(frozen=True)
class WikiEntry:
    title: str
    url: str
    source: str
    lines: tuple[str, ...]
    partial: bool = False


_REJECT = re.compile(
    r"人机(?:验证|校验)|安全验证|访问验证|验证您是人类|验证码|访问过于频繁|访问被拒绝|"
    r"verify (?:that )?you are human|checking your browser|just a moment|"
    r"captcha|cf-chl-|challenge-platform|access denied|cloudflare ray id|"
    r"<(?:html|script|!doctype|iframe)\b",
    re.I,
)


def parse_entry(row: dict) -> WikiEntry:
    """Validate a data source result before it can enter either cache.

    Args:
        row: Structured article returned by an internal source adapter.

    Returns:
        An immutable article for display or selection.

    Raises:
        ValueError: An article is incomplete or resembles a blocked page.
    """
    if not isinstance(row, dict):
        raise ValueError("Invalid article")
    title, url, source = (row.get(k) for k in ("title", "url", "source"))
    raw = row.get("lines")
    if not all(
        isinstance(v, str) and v.strip() for v in (title, url, source)
    ) or not isinstance(raw, (list, tuple)):
        raise ValueError("Missing article fields")
    target = urlsplit(url)
    if (
        target.scheme != "https"
        or not target.hostname
        or target.username is not None
        or any(c.isspace() for c in url)
        or len(url) > 2048
    ):
        raise ValueError("Invalid article URL")
    lines = tuple(" ".join(v.split()) for v in raw if isinstance(v, str) and v.strip())
    text = "\n".join(lines)
    if (
        not lines
        or len(title) > 160
        or len(text) > 48000
        or _REJECT.search("\n".join((title, source, text)))
    ):
        raise ValueError("Invalid wiki content")
    return WikiEntry(
        " ".join(title.split()),
        url,
        " ".join(source.split()),
        lines,
        bool(row.get("partial")),
    )


class WikiLookup:
    """Coalesce identical requests while keeping the seven games independent."""

    def __init__(self, ttl: int):
        self.ttl = ttl
        self._cache = OrderedDict()
        self._jobs: dict[tuple[str, str, bool], asyncio.Task] = {}
        self._session: aiohttp.ClientSession | None = None
        self._closed = False
        self._slots = asyncio.Semaphore(6)

    async def resolve(
        self, game: str, query: str, *, directory_only: bool = False
    ) -> tuple[WikiEntry, ...]:
        """Get a validated answer without caching errors or negative responses.

        Args:
            game: Registered game key.
            query: Trimmed user query, including any significant leading zeros.
            directory_only: Resolve a capture target without fetching a duplicate detail page.

        Returns:
            Exact result, numbered candidates or an empty tuple for a miss.
        """
        if self._closed:
            raise RuntimeError("Lookup closed")
        key = game, query, directory_only
        cached = self._cache.get(key)
        if cached and time.monotonic() - cached[0] < min(self.ttl, 900):
            self._cache.move_to_end(key)
            return cached[1]
        job = self._jobs.get(key)
        if job is None:
            if len(self._jobs) >= 32:
                raise RuntimeError("Lookup busy")
            job = asyncio.create_task(self._fetch(game, query, directory_only))
            self._jobs[key] = job

            def finish(done):
                if self._jobs.get(key) is done:
                    self._jobs.pop(key, None)
                if not done.cancelled():
                    done.exception()

            job.add_done_callback(finish)
        try:
            return await asyncio.shield(job)
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError, OSError):
            # Never change the original timestamp when serving a stale response.
            if (
                cached
                and time.monotonic() - cached[0] < min(self.ttl, 3600)
                and len(cached[1]) == 1
                and not cached[1][0].partial
            ):
                item = cached[1][0]
                return (
                    replace(item, source=f"{item.source}（上游暂不可用，最近缓存）"),
                )
            raise

    async def _fetch(self, game, query, directory_only):
        async def request():
            async with self._slots:
                if self._session is None:
                    self._session = aiohttp.ClientSession(
                        timeout=aiohttp.ClientTimeout(total=12, connect=6),
                        connector=aiohttp.TCPConnector(limit=12, limit_per_host=4),
                        cookie_jar=aiohttp.DummyCookieJar(),
                        headers={
                            "User-Agent": "AstrBot-GameInfo/1.3.0 (+https://github.com/zhewang448/astrbot_plugin_gameinfo)"
                        },
                    )
                if game == "issac":
                    if __package__:
                        from . import isaac_source
                    else:
                        import isaac_source
                    return await isaac_source.lookup(query, self._session)
                if game in {"sr", "ys", "zzz"}:
                    if __package__:
                        from . import hoyo_source as provider
                    else:
                        import hoyo_source as provider
                elif game in {"ww", "endfield", "fz"}:
                    if __package__:
                        from . import terra_source as provider
                    else:
                        import terra_source as provider
                else:
                    raise ValueError("Unknown game")
                return await provider.lookup(
                    game, query, self._session, directory_only=directory_only
                )

        rows = await asyncio.wait_for(request(), timeout=28)
        if not isinstance(rows, (list, tuple)):
            raise ValueError("Malformed result")
        entries = tuple(parse_entry(row) for row in rows[:12])
        key = game, query, directory_only
        if not entries:
            self._cache.pop(key, None)
        if entries and self.ttl > 0:
            self._cache[key] = time.monotonic(), entries
            self._cache.move_to_end(key)
            if len(self._cache) > 128:
                self._cache.popitem(last=False)
        return entries

    async def close(self):
        self._closed = True
        jobs = list(self._jobs.values())
        for job in jobs:
            job.cancel()
        if jobs:
            await asyncio.gather(*jobs, return_exceptions=True)
        if self._session is not None:
            await self._session.close()
        self._cache.clear()
