"""Offline, bounded, mobile-first Wiki cards. No browser or network required."""

from __future__ import annotations

import math
import os
import re
import tempfile
import unicodedata
from itertools import islice
from pathlib import Path

try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError:
    Image = None


_WIDTH, _MAX_HEIGHT = 1080, 8192
_MARGIN = 60
_INNER = _WIDTH - 2 * _MARGIN
_INK, _MUTED, _PAPER = "#192434", "#556579", "#FCFDFE"
# Header base, halo, luminous emblem, accessible on-paper accent.
_THEMES = {
    "sr": ("#101C39", "#405385", "#FFDA92", "#79501D"),
    "ys": ("#153A44", "#327B78", "#FFE2A5", "#17695F"),
    "zzz": ("#191B22", "#424451", "#E5FC42", "#525C09"),
    "ww": ("#0B2A43", "#246B86", "#8BF1F2", "#086883"),
    "fz": ("#122332", "#39566C", "#83DDFF", "#125C86"),
    "endfield": ("#232823", "#515C45", "#FFD844", "#655020"),
    "issac": ("#391C2A", "#844059", "#FFB8B0", "#893548"),
}
_HEADINGS = re.compile(
    r"^(?:【([^】]{1,26})】|\[([^\]]{1,26})\]|([^:：\n]{1,14})[：:](?!//))\s*(.*)$"
)
_SECTION = re.compile(
    r"^(?:#{1,4} +.+|.{0,8}(?:介绍|简介|故事|技能|天赋|效果|描述|属性|资料|档案|机制|建议))$"
)
_CREDIT = re.compile(
    r"wiki\.gg|isaac\s*codex|creativecommons\.org|CC[\s-]*BY|"
    r"^(?:许可|署名|版权|资料来源|根据 Rebirth Wiki 贡献者)",
    re.IGNORECASE,
)
_FACT = re.compile(
    r"^(?:稀有度|星级|属性|阵营|职业|位置|定位|武器|武器类型|命途|元素|元素类型|"
    r"所属|种族|生日|身高|类型|品质|派系|地区|特性|编号|解锁条件|道具池|攻击力|防御力|生命值|"
    r"角色类型|道具类型|专长|性别|等级|英文名|攻击类型|实装时间|标签|代号|势力|来源|ID)$"
)
_CLOSING = "，。、；：！？）》】」』”’…,.!?:;%％)]}"
_OPENING = "（《【「『“‘([{"
_TOKEN = re.compile(
    r"（[^（）]{1,20}）|\([^()]{1,20}\)|#?[A-Za-z0-9]+(?:[.-][A-Za-z0-9]+)*"
)


def _families():
    """Yield local regular/bold font paths and collection face indices."""
    win = Path(os.getenv("WINDIR", "C:/Windows")) / "Fonts"
    yield win / "msyh.ttc", win / "msyhbd.ttc", 0, 0
    yield win / "Deng.ttf", win / "Dengb.ttf", 0, 0
    yield win / "simsun.ttc", None, 0, 0
    mac = Path("/System/Library/Fonts")
    for folder in (mac, mac / "Supplemental", Path("/Library/Fonts")):
        yield folder / "PingFang.ttc", None, 2, 0
        yield folder / "STHeiti Medium.ttc", None, 1, 0
        yield folder / "Songti.ttc", None, 0, 0
    for root in (
        Path("/usr/share/fonts"),
        Path("/usr/local/share/fonts"),
        Path.home() / ".local/share/fonts",
        Path.home() / "Library/Fonts",
    ):
        for folder in (root / "opentype/noto", root / "truetype/noto", root):
            for family, ext, index in (
                ("NotoSansCJK", "ttc", 2),
                ("NotoSansCJKsc", "otf", 0),
                ("NotoSansSC", "ttf", 0),
                ("SourceHanSansSC", "otf", 0),
            ):
                yield (
                    folder / f"{family}-Regular.{ext}",
                    folder / f"{family}-Bold.{ext}",
                    index,
                    index,
                )
        for filename in ("wqy-microhei.ttc", "wqy-zenhei.ttc"):
            yield root / "truetype/wqy" / filename, None, 0, 0
        yield root / "truetype/droid/DroidSansFallbackFull.ttf", None, 0, 0


def _load(path, index, size):
    """Use consistent advances regardless of optional system layout engines."""
    return ImageFont.truetype(
        str(path), size, index=index, layout_engine=ImageFont.Layout.BASIC
    )


def _covers(font, chars):
    """Reject missing glyphs, including fonts that render .notdef as blank."""
    missing = font.getmask("\U0010ffff")
    for char in chars:
        if char.isspace():
            continue
        mask = font.getmask(char)
        if not mask.getbbox() or (
            mask.size == missing.size and bytes(mask) == bytes(missing)
        ):
            return False
    return True


def _find_fonts(text):
    """Select a CJK face by actual glyph coverage, not filename alone."""
    chars = set(text + "游戏百科资料来源原文链接见消息篇幅较长更多内容请查看…")
    for normal, bold, i, j in _families():
        if not normal.is_file():
            continue
        try:
            if not _covers(_load(normal, i, 24), chars):
                continue
            if bold and bold.is_file() and _covers(_load(bold, j, 24), chars):
                return (normal, i), (bold, j)
            return (normal, i), (normal, i)
        except (OSError, ValueError):
            continue
    raise ValueError("No usable local CJK font")


def _clean(value):
    """Normalize display text without rewriting names or numerical values."""
    if not isinstance(value, str) or "\ufffd" in value:
        raise ValueError("Invalid Wiki text")
    value = unicodedata.normalize("NFC", value)
    return " ".join(value.translate({0xFE0F: None, 0xFE0E: None, 0x200B: None}).split())


def _wrap(text, font, width):
    """Wrap measured glyphs without splitting short words or hanging punctuation."""
    advances = {}
    start = 0
    while start < len(text):
        end, used = start, 0
        while end < len(text):
            char = text[end]
            if char not in advances:
                advances[char] = font.getlength(char)
            if used + advances[char] > width - 4:
                break
            used += advances[char]
            end += 1
        if end == start:
            raise ValueError("Glyph too wide")
        while end > start:
            line = text[start:end].rstrip()
            left, _, right, _ = font.getbbox(line)
            if right - left <= width - 2:
                break
            end -= 1
        if end == start:
            raise ValueError("Cannot fit line")
        if end < len(text):
            # Backtrack punctuation and tokens together: moving a lone closing
            # parenthesis must not strand the last digit of an item number.
            protected = {
                i
                for token in _TOKEN.finditer(text, start, end + 22)
                if start < token.start() < end
                for i in range(token.start() + 1, token.end())
            }
            while end > start + 1 and (
                end in protected or text[end] in _CLOSING or text[end - 1] in _OPENING
            ):
                end -= 1
        yield text[start:end].rstrip()
        start = end
        while start < len(text) and text[start].isspace():
            start += 1


def _title_layout(title, bold):
    """Fit the largest readable heading with the fewest complete rows."""
    width = 630
    largest = _load(*bold, 89)
    if (
        largest.getlength(title) <= width - 4
        and len(list(_wrap(title, largest, width))) == 1
    ):
        return largest, [title]
    font = _load(*bold, 54)
    rows = list(_wrap(title, font, width))
    if len(rows) > 4:
        raise ValueError("Title too tall")
    parts = [title]
    if len(rows) == 2:
        suffix = re.search(r"（[^（）]{1,20}）$|\([^()]{1,20}\)$", title)
        if suffix and suffix.start():
            pair = [title[: suffix.start()].rstrip(), suffix.group()]
            if all(len(list(_wrap(part, font, width))) == 1 for part in pair):
                parts = rows = pair
    low, high = 55, 88 if len(rows) == 1 else 70
    while low <= high:
        size = (low + high) // 2
        candidate = _load(*bold, size)
        lines = [row for part in parts for row in _wrap(part, candidate, width)]
        if len(lines) <= len(rows):
            font, rows = candidate, lines
            low = size + 1
        else:
            high = size - 1
    if len(rows) > 1 and title[-1] not in _CLOSING:
        # Give a short final row more context without adding another row.
        target = math.ceil(font.getlength(title) / len(rows)) + font.size
        balanced = list(_wrap(title, font, min(target, width)))
        if len(balanced) == len(rows):
            rows = balanced
    return font, rows


def _mix(a, b, amount):
    """Interpolate two hex colors in sRGB."""
    return tuple(
        round(int(a[i : i + 2], 16) * (1 - amount) + int(b[i : i + 2], 16) * amount)
        for i in (1, 3, 5)
    )


def _seal(game, base, light):
    """Draw a different original geometric insignia for each game."""
    scale = 3
    layer = Image.new("RGBA", (360 * scale, 360 * scale))
    draw = ImageDraw.Draw(layer)
    dim = _mix(base, light, 0.38)

    def xy(x, y):
        return (round((180 + x) * scale), round((180 + y) * scale))

    def polar(degrees, radius):
        angle = math.radians(degrees)
        return math.cos(angle) * radius, math.sin(angle) * radius

    def line(points, color=light, size=5):
        draw.line(
            [xy(*p) for p in points], fill=color, width=size * scale, joint="curve"
        )

    def shape(points):
        draw.polygon([xy(*p) for p in points], light)

    def arc(r, a, b, color=dim, size=1):
        draw.arc([xy(-r, -r), xy(r, r)], a, b, fill=color, width=size * scale)

    arc(127, 0, 360)
    for a in range(0, 360, 6):
        major = a % 90 == 0
        line(
            [polar(a, 135), polar(a, 148 if major else 139)], light if major else dim, 2
        )
    for a in (12, 192):
        arc(119, a, a + 54, light, 2)
    if game == "sr":
        shape([polar(i * 45, 90 if i % 2 == 0 else 21) for i in range(8)])
        line([(-82, 52), (-39, 37), (45, -17), (84, -58)], size=4)
    elif game == "ys":
        for a in range(0, 360, 45):
            line(
                [
                    polar(a, 25),
                    polar(a - 15, 53),
                    polar(a, 91),
                    polar(a + 15, 53),
                    polar(a, 25),
                ]
            )
        arc(14, 0, 360, light, 6)
    elif game == "zzz":
        shape(
            [
                (-65, -68),
                (66, -68),
                (-7, 9),
                (24, 9),
                (-76, 78),
                (-30, 18),
                (-72, 18),
                (3, -44),
                (-84, -44),
            ]
        )
        shape([(54, -10), (86, -10), (38, 55), (6, 55)])
    elif game == "ww":
        for y in (-29, 0, 29):
            line([(x, y + 25 * math.sin(x / 26)) for x in range(-86, 87)], size=8)
    elif game == "fz":
        shape([(-84, 62), (0, -88), (84, 62), (57, 62), (0, -42), (-57, 62)])
        shape([(-36, 62), (0, -3), (36, 62)])
    elif game == "endfield":
        corners = [polar(a, 88) for a in range(30, 390, 60)]
        line(corners + corners[:1], size=7)
        for point in corners[1::2]:
            line([(0, 0), point], size=7)
        line([(-47, -27), (0, -54), (47, -27)], size=6)
    else:
        arc(60, -30, 210, light, 9)
        line([(-50, -31), (0, -95), (50, -31)], size=9)
        arc(36, 84, 169, light, 7)
    return layer.resize((360, 360), Image.Resampling.LANCZOS)


def _header(image, game, name, title, header_h, fonts):
    """Paint the game banner and title on the pre-sized canvas."""
    base, halo, light, _ = _THEMES[game]
    draw = ImageDraw.Draw(image)
    for x in range(_WIDTH):
        draw.line((x, 0, x, header_h - 1), _mix(base, halo, (x / _WIDTH) ** 1.7))
    for y in range(20, header_h, 24):
        for x in range(622, _WIDTH, 24):
            draw.rectangle((x, y, x + 1, y + 1), _mix(base, light, 0.26))
    for x in (62, 80, 98):
        draw.polygon([(x, 81), (x + 11, 53), (x + 21, 53), (x + 10, 81)], light)
    draw.text((140, 66), name, font=fonts["game"], fill=light, anchor="lm")
    center = header_h // 2
    seal = _seal(game, halo, light)
    image.paste(seal, (873 - 180, center - 180), seal)
    for i, line in enumerate(title):
        draw.text(
            (56, 169 + i * 106),
            line,
            font=fonts["title"],
            fill="white",
            anchor="lm",
            stroke_width=1,
        )
    draw.line((62, header_h - 48, 140, header_h - 48), light, width=5)
    draw.line(
        (153, header_h - 48, 580, header_h - 48), _mix(base, light, 0.36), width=1
    )


def _paragraphs(lines):
    """Reserve trailing attribution and licenses before limiting body length."""
    paragraphs, credits = [], []
    total = 0
    for raw in lines:
        if not isinstance(raw, str):
            raise ValueError("Invalid paragraph")
        total += len(raw)
        if total > 65536:
            raise ValueError("Oversized article")
        for item in raw.splitlines():
            text = _clean(item)
            if text:
                paragraphs.append(text)
    while paragraphs and _CREDIT.search(paragraphs[-1]):
        credits.append(paragraphs.pop())
    credits.reverse()
    if sum(map(len, credits)) > 1200:
        raise ValueError("Oversized credits")
    if not paragraphs:
        raise ValueError("Empty text")
    return paragraphs, credits


def _card(game, game_name, entry):
    """Measure all visible rows before allocating the final raster."""
    title, source = _clean(entry["title"]), _clean(entry["source"])
    name = _clean(game_name)
    lines = entry["lines"]
    if not (title and name and source and isinstance(lines, (list, tuple)) and lines):
        raise ValueError("Missing attribution or content")
    if len(title) > 160 or len(source) > 200 or len(name) > 40 or len(lines) > 8192:
        raise ValueError("Oversized metadata")
    paragraphs, credits = _paragraphs(lines)
    regular, bold = _find_fonts(
        name + title + source + "".join(credits) + "".join(paragraphs)[:12000]
    )
    fonts = {
        key: _load(*face, size)
        for key, face, size in (
            ("game", bold, 36),
            ("body", regular, 37),
            ("label", bold, 40),
            ("fact", bold, 33),
            ("source", regular, 29),
            ("hint", bold, 29),
        )
    }
    if fonts["game"].getlength(name) > 550:
        raise ValueError("Game name too wide")
    fonts["title"], title_lines = _title_layout(title, bold)
    header_h = 332 + 106 * (len(title_lines) - 1)
    _, _, _, accent = _THEMES[game]
    footer = list(_wrap("资料来源  " + source, fonts["source"], _INNER - 280))
    for credit in credits:
        footer.extend(_wrap(credit, fonts["source"], _INNER))
    footer_h = max(112, len(footer) * 46 + 60)
    limit = _MAX_HEIGHT - footer_h - 128
    blocks = []
    y = header_h + 46
    for para in paragraphs:
        match = _HEADINGS.match(para)
        if match:
            label = next(s for s in match.groups()[:3] if s)
            content = match[4]
        elif _SECTION.fullmatch(para):
            label, content = para.lstrip("# "), ""
        else:
            label, content = "", para
        wrapped = []
        if (
            content
            and _FACT.fullmatch(label)
            and fonts["body"].getlength(content) < _INNER - 262
        ):
            if y + 78 > limit:
                break
            blocks.append(("fact", (label, content), y + 36))
            y += 78
            continue
        if label:
            for row in _wrap(label, fonts["label"], _INNER - 34):
                wrapped.append(("label", row, 64))
        if content:
            # One overflow row is enough to decide that more text remains.
            room = max(2, (limit - y) // 59 + 1)
            for row in islice(_wrap(content, fonts["body"], _INNER), room):
                wrapped.append(("body", row, 59))
        if not wrapped:
            continue
        gap = (20 if label else 10) if blocks else 0
        if y + gap + sum(r[2] for r in wrapped[:2]) > limit:
            break
        y += gap
        for kind, row, step in wrapped:
            if y + step > limit:
                break
            blocks.append((kind, row, y + step // 2))
            y += step
        else:
            continue
        break
    else:
        limit = None
    if limit is not None:
        blocks.append(("hint", "篇幅较长，更多内容请查看原文…", y + 32))
        y += 58
    if not blocks or y + footer_h + 32 > _MAX_HEIGHT:
        raise ValueError("Unusable layout")
    foot_y = y + 32
    image = Image.new("RGB", (_WIDTH, foot_y + footer_h), _PAPER)
    _header(image, game, name, title_lines, header_h, fonts)
    draw = ImageDraw.Draw(image)
    for kind, row, center in blocks:
        x = _MARGIN
        if kind == "fact":
            label, value = row
            draw.rounded_rectangle(
                (x, center - 31, x + 208, center + 31),
                10,
                fill=_mix("#FFFFFF", accent, 0.1),
            )
            draw.text(
                (x + 104, center), label, anchor="mm", font=fonts["fact"], fill=accent
            )
            draw.text(
                (x + 240, center), value, anchor="lm", font=fonts["body"], fill=_INK
            )
            continue
        if kind == "label":
            draw.rounded_rectangle((x, center - 17, x + 9, center + 19), 4, fill=accent)
            x += 29
        draw.text(
            (x, center),
            row,
            anchor="lm",
            font=fonts[kind],
            fill=_INK if kind == "body" else accent,
        )
    draw.rectangle((0, foot_y, _WIDTH, image.height), _mix("#FFFFFF", accent, 0.075))
    draw.line(
        (_MARGIN, foot_y, _WIDTH - _MARGIN, foot_y),
        _mix("#FFFFFF", accent, 0.25),
        width=2,
    )
    for i, row in enumerate(footer):
        draw.text(
            (_MARGIN, foot_y + footer_h // 2 + (2 * i - len(footer) + 1) * 23),
            row,
            font=fonts["source"],
            fill=_MUTED,
            anchor="lm",
        )
    draw.text(
        (_WIDTH - _MARGIN, foot_y + footer_h // 2 - (len(footer) - 1) * 23),
        "原文链接见消息",
        font=fonts["hint"],
        fill=accent,
        anchor="rm",
    )
    return image


def render_card(game: str, game_name: str, entry: dict, path: str) -> bool:
    """Render a Wiki entry to a local PNG without contacting its source.

    Args:
        game: One of sr, ys, zzz, ww, fz, endfield or issac.
        game_name: Localized game name.
        entry: Title, source, URL (sent separately) and a list of text lines.
        path: Destination PNG. A previous file remains intact on failure.

    Returns:
        True after atomic publication, or False to request a text fallback.
    """
    pending = None
    try:
        if Image is None or game not in _THEMES or not path:
            return False
        target = Path(path)
        with _card(game, game_name, entry) as image:
            target.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                dir=target.parent, prefix=".wiki-", suffix=".tmp", delete=False
            ) as f:
                pending = Path(f.name)
                image.save(f, format="PNG", compress_level=3)
            os.replace(pending, target)
            pending = None
        return True
    except Exception:
        return False
    finally:
        if pending is not None:
            try:
                pending.unlink(missing_ok=True)
            except OSError:
                pass
