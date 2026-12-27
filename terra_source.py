"""Public Chinese character directories and server-rendered character pages."""

import asyncio
import re
import time
import unicodedata
from urllib.parse import quote

import aiohttp
from lxml import html


_SOURCES = {
    "ww": ("鸣潮 Wiki", "https://yuanaruru.com/wuwa-wiki/zh-cn/resonators/"),
    "fz": ("PRTS", "https://prts.wiki/w/干员一览"),
    "endfield": ("终末地华法琳 Wiki", "https://warfarin.wiki/cn/operators"),
}
_ALIASES = {
    "ww": {
        "今令尹": "今汐",
        "今夕": "今汐",
        "卡提": "卡提希娅",
        "光主": "漂泊者·衍射",
        "暗主": "漂泊者·湮灭",
        "风主": "漂泊者·气动",
        "雷主": "漂泊者·导电",
    },
    "fz": {
        "阿能": "能天使",
        "小羊": "艾雅法拉",
        "42": "史尔特尔",
        "42姐": "史尔特尔",
        "银老板": "银灰",
        "水陈": "假日威龙陈",
        "兔兔": "阿米娅",
        "维神": "维什戴尔",
    },
    "endfield": {
        "佩利卡": "佩丽卡",
        "莱万廷": "莱万汀",
        "陈千羽": "陈千语",
        "女管": "管理员",
        "男管": "管理员",
    },
}
# Store only plain values, never a live session, event loop or HTML tree.
_Index = dict[str, tuple[str, str, list[str]]]
_INDEX_CACHE: dict[str, tuple[float, _Index]] = {}


async def _fetch(
    session: aiohttp.ClientSession, url: str, *, article: bool = False
) -> bytes:
    async with session.get(
        url,
        allow_redirects=False,
        timeout=aiohttp.ClientTimeout(total=5 if article else 10),
    ) as response:
        if article and response.status in {404, 410}:
            return b""
        if response.status != 200:
            raise ValueError(f"Wiki request failed (HTTP {response.status})")
        data = bytearray()
        async for chunk in response.content.iter_chunked(65536):
            data.extend(chunk)
            if len(data) > 3 * 1024 * 1024:
                raise ValueError("Wiki page too large")
        return bytes(data)


def _text(node, limit: int = 80) -> str:
    value = " ".join(node.text_content().split())
    if len(value) > limit:
        stop = max(value.rfind(mark, 0, limit) for mark in "。；！")
        if stop >= 16:
            return value[: stop + 1]
    return value if len(value) <= limit else value[:limit] + "…"


def _parse_index(game: str, data: bytes) -> _Index:
    """Extract names and verified on-site article paths from an index.

    Args:
        game: Game code selecting the site's directory format.
        data: Bounded UTF-8 HTML.

    Returns:
        Character titles mapped to a URL, alternate name and basic profile.

    Raises:
        ValueError: No recognizable characters were found.
    """
    doc = html.fromstring(data.decode("utf-8"))
    index = {}
    if game == "fz":
        for node in doc.xpath("//div[@data-zh and @data-profession and @data-rarity]"):
            d = node.attrib
            title = d["data-zh"].strip()
            if not title or "/" in title or title in {".", ".."}:
                continue
            # PRTS stores rarity as a zero-based index, including one-star robots.
            stars = int(d["data-rarity"]) + 1
            lines = [
                f"{stars}★ · {d['data-profession']} · {d['data-subprofession']} · {d['data-position']}",
                f"定位：{d['data-tag']}　阵营：{d['data-ingame-faction']}",
                f"部署费用 {d['data-cost']}　阻挡 {d['data-block']}　再部署 {d['data-re-deploy']}　攻击间隔 {d['data-interval']}",
                f"满级基础：生命 {d['data-hp']}　攻击 {d['data-atk']}　防御 {d['data-def']}　法抗 {d['data-res']}",
                f"获取：{d['data-obtain-method']}",
            ]
            index[title] = (
                "https://prts.wiki/w/" + quote(title),
                d.get("data-en", ""),
                lines,
            )
    elif game == "ww":
        for row in doc.xpath("//main//table//tr[td/a]"):
            link = row.xpath("./td/a")[0]
            match = re.fullmatch(
                r"/wuwa-wiki/zh-cn/resonators/([a-z0-9-]+)/", link.get("href", "")
            )
            if match and _text(link):
                summary = " · ".join(_text(c) for c in row.xpath("./td")[1:4])
                index[_text(link)] = (
                    "https://yuanaruru.com" + link.get("href"),
                    match[1],
                    [summary],
                )
    else:
        for link in doc.xpath("//main//a[@href]"):
            match = re.fullmatch(r"/cn/operators/([a-z0-9-]+)", link.get("href"))
            title, star, stars = _text(link).partition("★")
            if match and title.strip():
                rating = stars.count("★") + len(star)
                index[title.strip()] = (
                    "https://warfarin.wiki" + link.get("href"),
                    match[1],
                    [f"{rating}★ 干员" if rating else "终末地干员"],
                )
    if not index:
        raise ValueError("Wiki directory format changed")
    return index


def _details(game: str, data: bytes) -> list[str]:
    """Read the visible stats and skills, excluding hidden duplicate formulas.

    Args:
        game: Game code selecting the article layout.
        data: Bounded UTF-8 HTML.

    Returns:
        Extra lines to append to a character's index profile.
    """
    doc = html.fromstring(data.decode("utf-8"))
    for br in doc.xpath("//br"):
        br.tail = " " + (br.tail or "")
    lines = []
    if game == "fz":
        for table in doc.xpath("//table[contains(@class,'nomobile')]"):
            names = table.xpath(".//tr[1]/*[2]")
            desc = table.xpath(".//tr[normalize-space(*[1])='7']/*[2]")
            if names and desc:
                for hidden in desc[0].xpath(
                    ".//*[contains(translate(@style,' ',''),'display:none')]"
                ):
                    hidden.drop_tree()
                lines.append(f"{_text(names[0])}（7级）：{_text(desc[0], 62)}")
        # Low-rarity operators have no active skills.
        if not lines:
            for row in doc.xpath(
                "//table[contains(@class,'logistics-skill-table')]//tr[td]"
            )[:2]:
                cells = row.xpath("./td")
                if len(cells) >= 3:
                    lines.append(f"基建 · {_text(cells[-3])}：{_text(cells[-1])}")
        return lines

    rows = doc.xpath("(//main//table)[1]//tr")
    fields = {}
    for row in rows:
        cells = [_text(c) for c in row.xpath("./td|./th")]
        fields.update(zip(cells[::2], cells[1::2]))
    if game == "ww":
        if "战斗定位" in fields:
            lines.append("定位：" + fields["战斗定位"])
        stats = doc.xpath("(//main//table)[2]//tr[last()]/td")
        if len(stats) >= 5:
            lines.append(
                f"{_text(stats[0])}级：生命 {_text(stats[2])}　攻击 {_text(stats[3])}　防御 {_text(stats[4])}"
            )
        seen = set()
        for h in doc.xpath("//main//h3"):
            title = _text(h)
            if title not in seen and title.startswith(
                ("共鸣技能：", "共鸣解放：", "共鸣回路：", "延奏技能：", "变奏技能：")
            ):
                seen.add(title)
                desc = h.xpath("../following-sibling::*[1][self::blockquote]/p[1]")
                lines.append(title + (" · " + _text(desc[0], 55) if desc else ""))
        for key in ("势力", "获取方式", "中文配音"):
            if key in fields:
                lines.append(f"{key}：{fields[key]}")
    else:
        lines.append(
            f"{fields['元素']} · {fields['职业']} · {fields['武器']}　主副属性：{fields['主属性']} / {fields['副属性']}"
        )
        if fields.get("特点"):
            lines.append("特点：" + fields["特点"])
        for h in doc.xpath("//*[@id='skills']//h3"):
            category = h.xpath("following-sibling::*[1]")
            desc = h.xpath("ancestor::table[1]/tbody/tr[1]/td[1]")
            if category and desc:
                kind = _text(category[0])
                effect = _text(desc[0], 65).removeprefix(kind + "：").strip()
                lines.append(f"{kind} · {_text(h)}：{effect}")
        if fields.get("简介"):
            lines.append(fields["简介"])
    if not lines:
        raise ValueError("Wiki detail format changed")
    return lines


def _key(value: str) -> str:
    return re.sub(r"[\s·()\-]", "", unicodedata.normalize("NFKC", value).casefold())


def _prts_article(data: bytes) -> list[dict]:
    """Read an item, operation, or prose article from a standard PRTS page.

    Args:
        data: HTML for the exact title, including any MediaWiki title resolution.

    Returns:
        One article or no result if the response has no usable article body.
    """
    if not data.strip():
        return []
    doc = html.fromstring(data.decode("utf-8"))
    title = doc.xpath("string(//meta[@property='og:title']/@content)").strip()
    bodies = doc.xpath(
        "//*[@id='mw-content-text']/div[contains(@class,'mw-parser-output')]"
    )
    if not bodies or not re.fullmatch(r"[\w·（）()“” -]{1,80}", title):
        return []
    body = bodies[0]
    html.etree.strip_elements(
        body, "style", "script", "noscript", "template", with_tail=False
    )
    for br in body.xpath(".//br"):
        br.tail = " " + (br.tail or "")
    if body.xpath(
        ".//*[contains(@class,'noarticletext') or contains(@class,'errorbox')]"
    ):
        return []
    lines = []
    items = body.xpath("./table[contains(@class,'itemInfo')]//tr/th")
    stages = body.xpath("./table[.//th[normalize-space()='作战消耗']]")
    if items:
        for heading in items:
            label = _text(heading)
            if label not in {
                "用途",
                "描述",
                "获得方式",
                "固定掉落",
                "概率掉落",
                "小概率掉落",
                "可以合成的道具",
            }:
                continue
            cells = heading.xpath("../following-sibling::tr[1]/td")
            if cells:
                value = _text(cells[0], 125) or "、".join(
                    dict.fromkeys(cells[0].xpath(".//a/@title")[:6])
                )
                if value:
                    lines.append(f"{label}：{value}")
    elif stages:
        for row in stages[0].xpath("./tr | ./tbody/tr"):
            headers = row.xpath("./th")
            cells = row.xpath("./td")
            if not headers and not lines and len(cells) == 1:
                lines.append(_text(cells[0], 145))
            for i, heading in enumerate(headers):
                label = _text(heading)
                if label in {"解锁条件", "推荐等级", "作战消耗", "演习"} and i < len(
                    cells
                ):
                    lines.append(f"{label}：{_text(cells[i])}")
                elif label in {"首次掉落", "常规掉落"}:
                    titles = row.xpath(
                        f"following-sibling::tr[1]/td[{i + 1}]//a/@title"
                    )
                    if titles:
                        lines.append(
                            f"{label}：" + "、".join(dict.fromkeys(titles[:8]))
                        )
    else:
        for p in body.xpath("./p[not(@class)]")[:8]:
            value = _text(p, 130)
            if len(value) >= 18 and not value.startswith(("※", "注：", "如需了解")):
                lines.append(value)
    if not lines or re.search(
        r"尚无内容|没有内容|此页面目前|不存在此页面|错误页面|没有该页面|无法找到|权限不足|人机验证|安全验证|验证码|访问被拒绝|captcha|just a moment|verify you are human",
        "\n".join(lines),
        re.I,
    ):
        return []
    link = "https://prts.wiki/w/" + quote(title.replace(" ", "_"), safe="")
    return [{"title": title, "url": link, "source": "PRTS", "lines": lines[:8]}]


async def lookup(
    game: str,
    query: str,
    session: aiohttp.ClientSession,
    *,
    directory_only: bool = False,
) -> list[dict]:
    """Return a full exact match or bounded choices from a trusted directory.

    Args:
        game: One of ww, fz, or endfield.
        query: Character name, alias, partial Chinese name, or exact PRTS article title.
        session: Caller-owned HTTP session.
        directory_only: Defer the detail request when a page screenshot is preferred.

    Returns:
        Character cards with source links, or an empty list for a missing name.
    """
    if game not in _SOURCES or not (key := _key(query)) or len(key) > 64:
        return []
    source, url = _SOURCES[game]
    expires, index = _INDEX_CACHE.get(game, (0, {}))
    if expires <= time.monotonic():
        index = await asyncio.to_thread(_parse_index, game, await _fetch(session, url))
        _INDEX_CACHE[game] = time.monotonic() + 3600, index
    title = query.strip()
    key = _key(_ALIASES[game].get(key, key))
    names = [title] if title in index else [name for name in index if _key(name) == key]
    if not names:
        names = [name for name, (_, alt, _) in index.items() if _key(alt) == key]
    if not names and len(key) >= 2:
        names = [name for name in index if key in _key(name)]
    if not names and game == "fz" and re.fullmatch(r"[\w·（）()“” -]{1,64}", title):
        article_url = "https://prts.wiki/w/" + quote(title.replace(" ", "_"), safe="")
        data = await _fetch(session, article_url, article=True)
        return await asyncio.to_thread(_prts_article, data)
    cards = []
    for name in names[:8]:
        link, _, summary = index[name]
        lines = summary.copy()
        if len(names) == 1 and not directory_only:
            lines += await asyncio.to_thread(
                _details, game, await _fetch(session, link)
            )
        card = {"title": name, "url": link, "source": source, "lines": lines}
        if len(names) > 1 or directory_only:
            card["partial"] = True
        cards.append(card)
    return cards
