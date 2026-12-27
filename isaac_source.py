"""Isaac Codex open summaries and a bilingual index into the Rebirth Wiki.

The effect text belongs to the credited wiki contributors and Isaac Codex
(CC BY-SA 4.0; https://isaaccodex.com/zh/open-content). No artwork or
third-party data dump is bundled. The short Chinese reference notes below
are separately available under CC BY-SA 4.0; links identify their sources.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
import unicodedata
from html.parser import HTMLParser
from urllib.parse import quote, urlencode

import aiohttp

_CODEX = "https://isaaccodex.com"
_SITE = "https://bindingofisaacrebirth.wiki.gg"
_WIKI = _SITE + "/wiki/"
_LICENSE = "https://creativecommons.org/licenses/by-sa/4.0/"
_BLOCKED = re.compile(
    r"captcha|人机验证|just a moment|<html|cf-chl-|checking your browser|verify you are human",
    re.I,
)
_lock = asyncio.Lock()
_expires = 0.0
_items: dict[str, list[dict]] = {}


def _key(value: str) -> str:
    """Normalize spacing and typography, preserving significant punctuation."""
    value = unicodedata.normalize("NFKC", value).casefold().replace("’", "'")
    return "".join(value.split())


class _Names(HTMLParser):
    """Read only public catalog names and quality, never page or popup text."""

    def __init__(self):
        super().__init__()
        self.rows = {}
        self.row = None
        self.field = ""

    def handle_starttag(self, tag, attrs):
        fields = dict(attrs)
        if tag == "tr":
            self.row = None
            self.field = ""
            identifier = fields.get("id", "")
            if re.fullmatch(r"(?:collectible|trinket)-[0-9]+", identifier):
                self.row = self.rows[identifier] = {
                    "zh": "",
                    "en": "",
                    "quality": "",
                    "link": "",
                    "alt": fields.get("data-alt-name", ""),
                    "aliases": fields.get("data-aliases", ""),
                }
        elif self.row is not None:
            if tag == "a" and not self.row["zh"]:
                self.row["link"] = fields.get("href", "")
                self.field = "zh"
            elif tag == "small" and fields.get("lang") == "en":
                self.field = "en"
            elif tag == "td" and fields.get("class") == "list-quality":
                self.field = "quality"

    def handle_data(self, data):
        if self.row is not None and self.field:
            self.row[self.field] += data

    def handle_endtag(self, tag):
        if tag in ("a", "small", "td", "tr"):
            self.field = ""
        if tag == "tr":
            self.row = None


def _index(names: bytes, summaries: bytes) -> dict[str, list[dict]]:
    """Join by category and numeric ID, not by row order or display name.

    Args:
        names: Chinese catalog HTML; the open-data file has no name fields.
        summaries: Official open-content JSON with per-record attribution.

    Returns:
        All matches per normalized name or qualified ID.

    Raises:
        ValueError: The catalog is missing, blocked, truncated or unlicensed.
    """
    parser = _Names()
    parser.feed(names.decode("utf-8"))
    parser.close()
    rows = json.loads(summaries)
    if not parser.rows or not isinstance(rows, list) or not rows:
        raise ValueError("Missing Isaac Codex catalog")
    index = {}
    for row in rows:
        kind, number = row["kind"], row["id"]
        if kind not in {"collectible", "trinket"} or type(number) is not int:
            raise ValueError("Invalid Isaac Codex record")
        row_id = f"{kind}-{number}"
        record = parser.rows.pop(row_id, None)
        if not record:
            raise ValueError("Inconsistent Isaac Codex catalogs")
        title = record["zh"].strip()
        en = record["en"].strip()
        effect = row["summary"].strip()
        if (
            not title
            or not effect
            or row["locale"] != "zh-CN"
            or row["license"] != "CC-BY-SA-4.0"
            or row["licenseUrl"] != _LICENSE
            or not row["attribution"]
            or not row["changes"]
            or not re.fullmatch(
                re.escape(_WIKI) + r"(?:Items|Trinkets)\?oldid=\d+", row["source"]
            )
            or _BLOCKED.search(
                title + en + effect + row["changes"] + row["attribution"]
            )
        ):
            raise ValueError("Unexpected Isaac Codex content or license")
        item = kind == "collectible"
        category = "道具" if item else "饰品"
        quality = record["quality"].strip()
        info = f"{category} ID：{number}"
        if en:
            info += f" · {en}"
        if item and quality:
            info += f" · 品质 {quality}"
        link = record["link"]
        section = "items" if item else "trinkets"
        if not re.fullmatch(rf"/zh/{section}/[a-z0-9-]+", link):
            link = f"/zh/tools/item-finder#{row_id}"
        entry = {
            "title": f"{title}（{category} #{number}）",
            "url": _CODEX + link,
            "source": "以撒图鉴 Isaac Codex · Rebirth Wiki",
            "lines": [
                info,
                f"效果：{effect}",
                "署名：" + row["attribution"],
                row["changes"],
                row["source"],
                f"CC BY-SA 4.0 · {_LICENSE}",
            ],
        }
        aliases = {
            title,
            en,
            record["alt"],
            category + title,
            (kind + en if en else ""),
        }
        if en.lower().startswith("the "):
            aliases.add(en[4:])
        # The alias attribute also contains entire former descriptions.
        aliases.update(
            v for v in record["aliases"].split() if len(v) <= 15 and "。" not in v
        )
        if row_id == "collectible-105":
            aliases.update(("骰子", "六面骰", "六面骰子", "六面色子", "D6", "The D6"))
        elif row_id == "collectible-323":
            aliases.update(("以撒的眼泪", "以撒的眼淚"))
        aliases.add(("c" if item else "t") + str(number))
        for alias in {_key(v) for v in aliases if v}:
            index.setdefault(alias, []).append(entry)
    if parser.rows:
        raise ValueError("Incomplete Isaac Codex summaries")
    return index


async def _download(session: aiohttp.ClientSession, url: str) -> bytes:
    """Fetch a bounded public resource without following redirects."""
    async with session.get(
        url,
        allow_redirects=False,
        timeout=aiohttp.ClientTimeout(total=12, connect=6),
    ) as response:
        response.raise_for_status()
        if response.status != 200:
            raise ValueError("Unexpected Isaac source redirect or incomplete response")
        body = bytearray()
        async for block in response.content.iter_chunked(65536):
            body.extend(block)
            if len(body) > 2_000_000:
                raise ValueError("Isaac source response too large")
        return bytes(body)


# Character IDs follow https://wofsauge.github.io/IsaacDocs/rep/enums/PlayerType.html.
# The playable roster excludes intermediate death and transformation states.
_PLAYERS = (
    (
        0,
        "以撒",
        "Isaac",
        "默认角色。初始有三颗红心和一枚炸弹；用小蓝人击败大教堂的以撒后，开局还会携带六面骰。",
        "最多保留八件被动道具。道具底座会在两件道具之间轮换。",
    ),
    (
        1,
        "抹大拉|玛姬|麦琪|Maggy",
        "Magdalene",
        "同时拥有至少七个红心容器即可解锁。开局携带美味的心。",
        "额外的红心会不断流失；贴身攻击和击杀回血是维持生命的关键。",
    ),
    (
        2,
        "该隐|該隱",
        "Cain",
        "同时持有至少 55 枚硬币即可解锁。开局携带幸运脚。",
        "用合成袋收集掉落物，装满八格后组合制造道具。",
    ),
    (
        3,
        "犹大|猶大",
        "Judas",
        "击败撒旦解锁。初始红心少，携带彼列之书。",
        "用暗仪短暂无敌，穿过敌人和弹幕后结算伤害。",
    ),
    (
        4,
        "小蓝人|蓝人|小蓝孩|蓝宝宝|Blue Baby|???",
        "??? (Character)",
        "击败妈妈的心十次解锁。初始有三颗魂心，不能保留红心容器。",
        "以不同类型的便便代替常规炸弹，能预留一份稍后使用。",
    ),
    (
        5,
        "夏娃",
        "Eve",
        "连续两层不拾取心即可解锁。低血量时能触发巴比伦大淫妇。",
        "持续射击会消耗生命生成血团；主动道具可以回收血团。",
    ),
    (
        6,
        "参孙|参逊",
        "Samson",
        "连续两层不受伤即可解锁。受伤后在本层提升攻击力。",
        "通过造成或受到伤害积累怒气，狂暴时改用近战攻击。",
    ),
    (
        7,
        "阿撒泻勒|阿萨谢尔|阿扎赛尔|小恶魔",
        "Azazel",
        "一局内完成三次恶魔交易解锁。可以飞行，使用短程硫磺火。",
        "不能天然飞行；以细长血激光和近距离喷嚏配合攻击。",
    ),
    (
        8,
        "拉撒路|拉萨路",
        "Lazarus",
        "同时拥有四颗魂心解锁。死亡后可复活并改变形态。",
        "清理房间后在生死形态间交替，两套道具需要分别规划。",
    ),
    (
        9,
        "伊甸",
        "Eden",
        "完成第四章解锁。开局属性、道具和资源随机，开始一局需伊甸币。",
        "受伤可能重随已有道具和属性。",
    ),
    (
        10,
        "游魂|迷失|罗子|Lost",
        "The Lost",
        "在献祭房持有寻人启事死亡可解锁。没有常规生命值，能飞行并发射幽灵泪弹。",
        "开局持神圣卡，不能依靠常规生命值承伤，道具池受到筛选。",
    ),
    (
        13,
        "莉莉丝|莉莉斯",
        "Lilith",
        "用阿撒泻勒击败究极贪婪解锁。主要靠跟班射击。",
        "攻击时甩出胎儿，持续按住攻击键可以让它射击。",
    ),
    (
        14,
        "店主|守财奴",
        "Keeper",
        "向贪婪捐款机累计捐入 1000 枚硬币解锁。用硬币补充生命。",
        "敌人死亡会短暂掉落硬币；大部分道具需要购买。",
    ),
    (
        15,
        "亚玻伦|亚玻龙",
        "Apollyon",
        "击败超级撒旦解锁。虚空可以吸收底座道具。",
        "深渊能把道具转化为攻击敌人的蝗虫。",
    ),
    (
        16,
        "遗骸|遗忘者|骨哥|Forgotten",
        "The Forgotten",
        "在暗室用妈妈的铲子挖开墓穴解锁。可切换骨骸的近战与灵魂的远程攻击。",
        "控制飞行的灵魂投掷骨骸，骨骸落地后仍可攻击。",
    ),
    (
        18,
        "伯大尼|贝瑟妮|伯大妮",
        "Bethany",
        "困难模式用拉撒路不死亡击败妈妈的心或它活了。魂心会变为充能。",
        "使用红心作为额外充能，初始主动道具能召唤带道具效果的魂火。",
    ),
    (
        19,
        "雅各和以扫|雅各布和以扫|雅各|以扫|双子|Jacob|Esau|Jacob and Esau",
        "Jacob & Esau",
        "击败母亲解锁。同时控制两人，分别分配生命和道具。",
        "持续受到黑暗以扫追击，可用锁链控制他的冲锋。",
    ),
)

# Normal and reversed cards are distinct, including the trailing question mark.
_TAROT = (
    (
        "0",
        "愚者|愚人",
        "The Fool",
        "传送到当前楼层的初始房间。",
        "把持有的心、饰品和资源丢在地上，只留下维持生存的最低生命。",
    ),
    (
        "I",
        "魔术师|魔法师",
        "The Magician",
        "本房间获得追踪泪弹和射程加成。",
        "暂时产生能推开敌人和弹幕的光环。",
    ),
    (
        "II",
        "女祭司|女教皇",
        "The High Priestess",
        "召唤妈妈的脚踩向血量最高的敌人；没有敌人时小心自己。",
        "妈妈的脚会持续瞄准你踩下。",
    ),
    (
        "III",
        "皇后|女皇",
        "The Empress",
        "本房间提高伤害和移速。",
        "暂时增加红心容器和射速，降低移速。",
    ),
    ("IV", "皇帝", "The Emperor", "传送到本层首领房。", "传送到额外的首领战。"),
    ("V", "教皇", "The Hierophant", "掉落两颗魂心。", "掉落两颗骨心。"),
    (
        "VI",
        "恋人",
        "The Lovers",
        "掉落两颗完整红心。",
        "生成道具，同时付出生命上限的代价。",
    ),
    (
        "VII",
        "战车",
        "The Chariot",
        "短暂无敌，可用接触伤害攻击敌人。",
        "短暂化为无敌雕像，大幅增加射速。",
    ),
    (
        "VIII",
        "正义",
        "Justice",
        "各掉落一份心、钥匙、炸弹和硬币。",
        "生成数个上锁的宝箱。",
    ),
    (
        "IX",
        "隐者|隐士",
        "The Hermit",
        "传送到商店。",
        "把房间中的道具与掉落物出售换钱。",
    ),
    (
        "X",
        "命运之轮",
        "Wheel of Fortune",
        "生成一台机器，通常为老虎机或占卜机。",
        "触发随机骰子房效果。",
    ),
    (
        "XI",
        "力量",
        "Strength",
        "本房间临时提高多项属性并增加生命上限。",
        "削弱房间里的敌人，使其承受更高伤害。",
    ),
    (
        "XII",
        "倒吊人|倒悬者",
        "The Hanged Man",
        "本房间获得飞行。",
        "暂时获得三重射击，击杀敌人可掉钱。",
    ),
    (
        "XIII",
        "死神|死亡",
        "Death",
        "对房间内所有敌人造成伤害。",
        "依据房间内死亡的敌人生成友方骨系单位。",
    ),
    (
        "XIV",
        "节制",
        "Temperance",
        "生成献血机，贪婪模式下改为恶魔乞丐。",
        "连续使用五颗随机药丸。",
    ),
    (
        "XV",
        "恶魔",
        "The Devil",
        "本房间获得彼列之书的攻击加成。",
        "触发圣经效果，暂时获得飞行与天使跟班。",
    ),
    (
        "XVI",
        "高塔|塔",
        "The Tower",
        "随机生成六枚即将爆炸的炸弹。",
        "在房间中生成多组岩石等障碍。",
    ),
    (
        "XVII",
        "星星|星辰",
        "The Stars",
        "传送至宝箱房；存在星象房时会优先进入星象房。",
        "失去最早获得的一件非初始被动道具，生成两个道具底座。",
    ),
    ("XVIII", "月亮", "The Moon", "传送至隐藏房。", "传送至究极隐藏房。"),
    (
        "XIX",
        "太阳",
        "The Sun",
        "补满红心、伤害房间内敌人并显示地图。",
        "本层获得飞行与伤害加成，红心容器暂时变为骨心。",
    ),
    ("XX", "审判", "Judgement", "生成一名乞丐。", "生成一台补货机。"),
    (
        "XXI",
        "世界",
        "The World",
        "显示当前楼层地图，但不显示超级和究极隐藏房。",
        "生成通往地下室夹层的活板门。",
    ),
)

# Card IDs: https://wofsauge.github.io/IsaacDocs/rep/enums/Card.html
_OTHER_CARDS = (
    (23, "梅花2", "2 of Clubs", "炸弹数翻倍。"),
    (24, "方块2|方片2", "2 of Diamonds", "持有的硬币翻倍。"),
    (25, "黑桃2", "2 of Spades", "钥匙数量翻倍。"),
    (26, "红桃2|红心2", "2 of Hearts", "当前红心翻倍，但不能超过已有容器。"),
    (27, "梅花A", "Ace of Clubs", "把房间内适用的敌人和掉落物转为炸弹。"),
    (28, "方块A|方片A", "Ace of Diamonds", "把房间内适用的敌人和掉落物转为硬币。"),
    (29, "黑桃A", "Ace of Spades", "把房间内适用的敌人和掉落物转为钥匙。"),
    (30, "红桃A|红心A", "Ace of Hearts", "把房间内适用的敌人和掉落物转为心。"),
    (31, "小丑牌|小丑", "Joker", "传送到本层的恶魔房或天使房。"),
    (32, "海格拉兹|破坏符文", "Hagalaz", "破坏房间内的岩石等障碍物。"),
    (
        33,
        "杰拉|耶拉|复制符文",
        "Jera",
        "复制房间中的掉落物，不复制道具底座或另一枚杰拉。",
    ),
    (34, "艾瓦兹|通道符文", "Ehwaz", "在脚下生成活板门，某些位置能通往夹层。"),
    (35, "达加兹|净化符文", "Dagaz", "获得一颗魂心并移除大部分楼层诅咒。"),
    (36, "安苏兹|透视符文", "Ansuz", "揭示当前楼层的地图，包括隐藏房。"),
    (37, "佩尔索|重置符文", "Perthro", "重掷房间内的道具底座。"),
    (38, "贝尔卡诺|伙伴符文", "Berkano", "生成一群友方蓝苍蝇和蓝蜘蛛。"),
    (39, "阿尔吉兹|保护符文", "Algiz", "暂时获得无敌护盾。"),
    (
        40,
        "空白符文|白符文",
        "Blank Rune",
        "随机触发一种符文效果，可能再生成一枚空白符文。",
    ),
    (41, "黑符文", "Black Rune", "吸收道具提升属性，吸收掉落物产生友方苍蝇。"),
    (42, "混沌卡|混沌卡牌", "Chaos Card", "向前投掷卡牌，可瞬间击杀大多数敌人和首领。"),
    (43, "信用卡", "Credit Card", "本房间内的商品和交易变为免费。"),
    (44, "规则卡", "Rules Card", "显示一条游戏提示。"),
    (45, "反人类卡|反人类卡牌", "A Card Against Humanity", "用便便填满房间内的空位。"),
    (
        46,
        "自杀之王",
        "Suicide King",
        "角色死亡并掉落多种奖励，使用前应确保有复活手段。",
    ),
    (
        47,
        "脱狱卡|出狱卡",
        "Get out of Jail Free Card",
        "打开当前房间的门，包括某些特殊封印。",
    ),
    (48, "问号卡|问号卡牌", "? Card", "触发当前主动道具的效果，不消耗其充能。"),
    (49, "骰子碎片|骰子碎块", "Dice Shard", "同时重掷房间内的道具和掉落物。"),
    (50, "紧急联系人", "Emergency Contact", "召唤妈妈的手抓走敌人或伤害首领。"),
    (51, "神圣卡|神圣卡牌", "Holy Card", "获得可抵挡一次伤害的护盾。"),
    (
        52,
        "巨大化",
        "Huge Growth",
        "本房间体型增大，获得攻击力、射程和碾压障碍物的能力。",
    ),
    (53, "先祖召唤|上古召唤", "Ancient Recall", "生成三张随机卡牌。"),
    (54, "时空漫步|时代漫步", "Era Walk", "本房间敌人减速，角色移速提高。"),
    (55, "符文碎片", "Rune Shard", "随机触发一种削弱版的符文效果。"),
    (
        78,
        "碎裂的钥匙|破裂的钥匙|红钥匙碎片",
        "Cracked Key",
        "在可用的红门轮廓处开启相邻红房间。",
    ),
    (79, "红桃皇后|红心皇后|红桃Q", "Queen of Hearts", "生成数量随机的心。"),
    (
        80,
        "万用牌|万能牌",
        "Wild Card",
        "再次触发上一次使用的主动道具、卡牌、药丸等效果。",
    ),
)
_SOULS = (
    "重掷房间内的道具，允许在原道具与新道具之间选择。",
    "本房间击杀敌人会掉落短暂存在的红心。",
    "尝试在当前房间的墙壁上开启红房间。",
    "短暂无敌并可穿透敌人，结束时对穿过的敌人造成伤害。",
    "生成一批能爆炸的便便。",
    "召唤一群乌鸦攻击敌人。",
    "临时进入狂暴状态，用近战攻击对付敌人。",
    "发射巨大的血激光。",
    "持有时可在死亡后消耗并复活；主动使用也会触发复活。",
    "重掷房间内的道具和掉落物，结果不限于原道具池。",
    "本房间变成游魂，能飞行并获得一次护盾。",
    "获得一个随机跟班。",
    "生成随机数量的硬币。",
    "生成一群会攻击敌人的蝗虫。",
    "本房间额外控制一名骨骸角色。",
    "召唤一圈具有不同效果的魂火。",
    "本房间召唤以扫并同时控制他。",
)

_TOPICS = (
    (
        "以撒（首领）|以撒|以撒boss|Isaac",
        "Isaac (Boss)",
        "大教堂终点的首领，与可操作角色以撒不同。",
    ),
    (
        "小蓝人（首领）|小蓝人|???|Blue Baby",
        "??? (Boss)",
        "宝箱层终点的首领，与可操作的小蓝人不同。",
    ),
    (
        "射速|眼泪|眼淚|眼泪类|Tears|Tear Delay",
        "Fire rate",
        "射速表示单位时间内的攻击次数。眼泪属性会改变两次攻击之间的延迟，部分武器另有倍率。",
    ),
    (
        "泪弹效果|眼泪|眼淚|眼泪类|泪弹|眼泪效果|Tear",
        "Tear Effects",
        "泪弹是以撒的基本攻击。追踪能改变方向，穿透能击中多个敌人，幽灵泪弹能越过障碍物。",
    ),
    (
        "攻击力|伤害",
        "Damage",
        "影响单次攻击的伤害。角色、道具和武器倍率会改变最终结果。",
    ),
    ("射程", "Range", "影响泪弹能飞行的距离，和弹速、射速是不同的属性。"),
    ("弹速", "Shot Speed", "决定泪弹移动的快慢，不等于每秒射出的泪弹数。"),
    ("移动速度|移速", "Speed", "影响角色在房间中的移动速度。"),
    ("幸运|幸运值", "Luck", "会影响部分泪弹特效的触发概率和清房掉落。"),
    (
        "以撒的结合|重生|The Binding of Isaac: Rebirth",
        "Binding of Isaac: Rebirth Wiki",
        "每次开局探索随机楼层，收集道具，击败首领。可查询人物、道具、饰品和卡牌。",
    ),
    (
        "献祭房",
        "Sacrifice Room",
        "踩中央尖刺消耗生命换取奖励，连续献祭的结果取决于本房间已献祭的次数。",
    ),
    (
        "天使房",
        "Angel Room",
        "可获得天使道具。炸毁天使雕像可能触发天使战，取得钥匙碎片。",
    ),
    ("恶魔房", "Devil Room", "通常要用生命上限或魂心换取道具。"),
    (
        "隐藏房|隐藏房间",
        "Secret Room",
        "隐藏在普通地图之外，通常可用炸弹炸开相邻房间中央的墙壁。",
    ),
    ("骰子房", "Dice Room", "触碰地毯上的骰子会根据点数触发不同的重掷效果。"),
    (
        "卡牌与符文|符文|卡牌|塔罗牌",
        "Cards and Runes",
        "与药丸共用消耗品栏。正位和逆位塔罗牌效果不同，逆位名称末尾通常带问号。",
    ),
    (
        "药丸|胶囊",
        "Pills",
        "每局随机分配药丸颜色与效果；同一局相同颜色通常对应相同效果。",
    ),
    ("妈妈|妈腿", "Mom", "深牢等楼层的首领。注意脚踩和四周门口的攻击。"),
    ("妈妈的心|妈心", "Mom's Heart", "子宫第二层的首领。多次击败后会由它活了取代。"),
    (
        "母亲|真妈妈",
        "Mother",
        "位于尸宫终点，需要通过支线路线进入。与妈妈和妈妈的心不同。",
    ),
    (
        "超级撒旦|超撒",
        "Mega Satan",
        "宝箱层或暗室起点金门后的首领。可用两块钥匙碎片开启大门。",
    ),
    (
        "死寂|静寂|蓝胖",
        "Hush",
        "通常需要在 30 分钟内击败妈妈的心或它活了，进入蓝子宫挑战。",
    ),
    ("精神错乱|百变怪", "Delirium", "虚空中的首领，会反复变成此前遇到的敌人和首领。"),
    (
        "教条（首领）|教条|教条首领",
        "Dogma",
        "在家中接近电视触发的首领战，击败后进入祸兽战。",
    ),
    (
        "嗝屁猫（套装）|嗝屁猫|猫套|嗝屁猫套装",
        "Guppy",
        "收集三件嗝屁猫套装道具后可飞行，命中敌人时有概率生成友方蓝苍蝇。",
    ),
    ("祸兽|巨兽", "The Beast", "在家中击败教条后进入最终战，先面对四名超级骑士。"),
)


def _references() -> dict[str, list[dict]]:
    """Index short Chinese reference notes and their canonical Wiki articles."""
    index = {}

    def add(title, page, text, aliases):
        entry = {
            "title": title,
            "url": _WIKI + quote(page.replace(" ", "_"), safe="()'"),
            "source": "The Binding of Isaac: Rebirth Wiki · wiki.gg",
            "lines": [
                f"英文：{page}",
                text,
                "根据 Rebirth Wiki 贡献者资料整理为中文摘要。",
                f"CC BY-SA 4.0 · {_LICENSE}",
            ],
        }
        for alias in {_key(v) for v in [title, page, *aliases]}:
            index.setdefault(alias, []).append(entry)

    for i, (num, names, en, base, other) in enumerate(_PLAYERS):
        zh, *aliases = names.split("|")
        add(
            f"{zh}（角色 #{num}）",
            en,
            base,
            [zh, "角色" + zh, "人物" + zh, f"p{num}", *aliases],
        )
        en_tainted = {4: "???", 19: "Jacob"}.get(num, en.removeprefix("The "))
        name_tainted = "雅各" if num == 19 else zh
        soul = {
            4: "???",
            10: "the Lost",
            14: "the Keeper",
            16: "the Forgotten",
            19: "Jacob and Esau",
        }.get(num, en)
        add(
            f"{zh}之魂（卡牌 #{81 + i}）",
            "Soul of " + soul,
            _SOULS[i],
            [f"card{81 + i}", zh + "之魂", zh + "的魂石", zh + "魂石"],
        )
        add(
            f"堕化{name_tainted}（角色 #{i + 21}）",
            "Tainted " + en_tainted,
            f"{other} 解锁：用对应普通角色抵达家，用红钥匙或碎裂的钥匙打开隐藏衣柜。",
            [
                f"p{i + 21}",
                *("里" + v for v in [name_tainted, *aliases]),
                *("堕化" + v for v in [name_tainted, *aliases]),
            ],
        )
    for i, (rank, names, en, effect, reverse) in enumerate(_TAROT):
        zh, *aliases = names.split("|")
        for inverted, text in enumerate((effect, reverse)):
            number = i + (56 if inverted else 1)
            suffix = "?" if inverted else ""
            title = ("逆位" if inverted else "") + zh
            variants = [f"card{number}", title, "卡牌" + title, "塔罗牌" + title]
            for alias in [zh, *aliases, en, en.removeprefix("The ")]:
                variants.append(alias + suffix)
                if inverted:
                    variants.extend(("逆位" + alias, "逆" + alias))
            add(f"{title}（卡牌 #{number}）", f"{rank} - {en}{suffix}", text, variants)
    for num, names, en, text in _OTHER_CARDS:
        zh, *aliases = names.split("|")
        add(
            f"{zh}（卡牌 #{num}）",
            en,
            text,
            [f"card{num}", zh, "卡牌" + zh, *aliases],
        )
    for names, en, text in _TOPICS:
        title, *aliases = names.split("|")
        add(title, en, text, aliases)
    return index


_REFERENCES = _references()

# Search the main namespace, not the localized site UI or other games.
_TERMS = {
    "萌死戳": "Monstro",
    "萌死戳二世": "Monstro II",
    "撒旦": "Satan",
    "它活了": "It Lives!",
    "首领": "Bosses",
    "怪物": "Monsters",
    "角色": "Characters",
    "人物": "Characters",
    "道具": "Items",
    "饰品": "Trinkets",
    "道具池": "Item Pool",
    "套装": "Transformations",
    "诅咒": "Curses",
    "成就": "Achievements",
    "贪婪模式": "Greed Mode",
    "挑战": "Challenges",
    "困难模式": "Hard mode",
    "地下室": "Basement",
    "燃烧地下室": "Burning Basement",
    "洞穴": "Caves",
    "深牢": "Depths",
    "子宫": "Womb",
    "大教堂": "Cathedral",
    "阴间": "Sheol",
    "暗室": "Dark Room",
    "宝箱层": "Chest (Floor)",
    "尸宫": "Corpse",
    "房间": "Rooms",
    "宝箱房": "Treasure Room",
    "星象房": "Planetarium",
    "商店": "Shop",
    "首领房": "Boss Room",
    "诅咒房": "Curse Room",
    "图书馆": "Library",
}
_WIKI_TERMS = {**_TERMS, **{_key(page): page for page in _TERMS.values()}}
_CATEGORIES = {
    "Bosses": "首领",
    "Champion bosses": "存在精英形态",
    "Monsters": "怪物",
    "Enemies": "敌人",
    "Characters": "角色",
    "Rooms": "房间",
    "Levels": "楼层",
    "Environments": "楼层",
    "Challenges": "挑战",
    "Transformations": "套装",
    "Collectibles": "道具",
    "Trinkets": "饰品",
    "Pickups": "掉落物",
    "Cards": "卡牌",
    "Runes": "符文",
    "Pills": "药丸",
    "Obstacles": "障碍物",
    "Item Pools": "道具池",
    "Objects": "物体",
    "Game Modes": "游戏模式",
}


async def _wiki(query: str, session: aiohttp.ClientSession) -> list[dict]:
    """Search additional live encyclopedia pages without treating a prefix as an exact hit.

    Args:
        query: Plain title, including its original word boundaries.
        session: HTTP session owned by the caller.

    Returns:
        One exact article, multiple candidate articles, or an empty list.

    Raises:
        ValueError: The API returned an error or a challenge page.
    """
    term = _WIKI_TERMS.get(_key(query), query.strip().replace("_", " "))
    zh = bool(re.search(r"[\u3400-\u9fff]", term))
    base = _SITE + ("/zh" if zh else "")
    params = {
        "action": "query",
        "format": "json",
        "formatversion": 2,
        "redirects": 1,
        "generator": "prefixsearch",
        "gpsnamespace": 0,
        "gpslimit": 5,
        "gpssearch": term,
        "prop": "extracts|categories",
        "cllimit": 100,
        "clshow": "!hidden",
        "explaintext": 1,
        "exlimit": 5,
        "exchars": 600,
        "exintro": 1,
    }
    if zh:
        params["variant"] = "zh-hans"
    data = json.loads(await _download(session, base + "/api.php?" + urlencode(params)))
    if (
        not isinstance(data, dict)
        or "error" in data
        or not ("query" in data or "batchcomplete" in data)
    ):
        raise ValueError("Unexpected Rebirth Wiki query response")
    results = data.get("query", {})
    names = {_key(term)}
    for alias in results.get("redirects", ()):
        if _key(alias["from"]) == _key(term) and not alias.get("tofragment"):
            names.add(_key(alias["to"]))
    exact, candidates = [], []
    for page in sorted(results.get("pages", ()), key=lambda p: p.get("index", 0)):
        title = page["title"]
        summary = " ".join(page.get("extract", "").replace("\u200d", "").split())
        if page.get("ns") != 0 or page.get("missing") or not summary:
            continue
        if _BLOCKED.search(title + summary):
            raise ValueError("Unexpected Rebirth Wiki content")
        if not (_key(title) in names or _key(title).startswith(_key(term))):
            continue
        labels = []
        for category in page.get("categories", ()):
            name = category["title"].partition(":")[2]
            chapter = re.fullmatch(r"Chapter (\d+) (?:bosses|monsters)", name)
            if chapter:
                labels.append(f"第{chapter[1]}章")
            elif name in _CATEGORIES:
                labels.append(_CATEGORIES[name])
        entry = {
            "title": title
            if not (_key(query) in _TERMS and _key(title) in names)
            else f"{query.strip()}（{title}）",
            "url": base + "/wiki/" + quote(title.replace(" ", "_"), safe="()'"),
            "source": "The Binding of Isaac: Rebirth Wiki · wiki.gg",
            "lines": [
                "以撒的结合：" + " · ".join(labels or ["百科条目"]),
                ("摘要：" if zh else "英文摘要：") + summary,
                "摘自 Rebirth Wiki 贡献者资料，已整理排版。",
                f"CC BY-SA 4.0 · {_LICENSE}",
            ],
        }
        (exact if _key(title) in names else candidates).append(entry)
    return exact or (candidates if len(candidates) > 1 else [])


async def lookup(query: str, session: aiohttp.ClientSession) -> list[dict]:
    """Resolve an Isaac name or typed ID without guessing between exact matches.

    Args:
        query: Chinese or English name, alias, or a typed ID such as c118.
        session: HTTP session owned by the caller.

    Returns:
        Matching article dictionaries, or an empty list for an unknown entry.

    Raises:
        ValueError: The source does not return a usable open-content catalog.
        aiohttp.ClientError: The catalog cannot be fetched.
    """
    global _items, _expires
    key = _key(query)
    if not key or len(query) > 100 or "://" in key or _BLOCKED.search(query):
        return []
    # Known non-item topics do not depend on a successful Codex refresh.
    if key in _WIKI_TERMS:
        return await _wiki(query, session)
    match = re.fullmatch(
        r"(5\.100\.|5\.350\.|5\.300\.|道具|饰品|飾品|卡牌|卡片|角色|人物|item|collectible|trinket|card|player|id|[ctp])?[:#]?([0-9]{1,6})",
        key,
    )
    if match:
        prefix, number = match.groups()
        if prefix in {"t", "5.350.", "饰品", "飾品", "trinket"}:
            key = "t" + str(int(number))
        elif prefix in {"5.300.", "卡牌", "卡片", "card"}:
            key = "card" + str(int(number))
        elif prefix in {"p", "player", "角色", "人物"}:
            key = "p" + str(int(number))
        else:
            key = "c" + str(int(number))
    hits = list(_REFERENCES.get(key, ()))
    # These titles are shared by the reference notes and the catalog.
    if not hits or key in {
        "嗝屁猫",
        "教条",
        "dogma",
        "太阳",
        "月亮",
        "精神错乱",
        "白符文",
        "黑桃a",
        "aceofspades",
    }:
        if time.monotonic() >= _expires:
            async with _lock:
                if time.monotonic() >= _expires:
                    names, summaries = await asyncio.gather(
                        _download(session, _CODEX + "/zh/items"),
                        _download(session, _CODEX + "/open-data/zh-CN.json"),
                    )
                    _items = await asyncio.to_thread(_index, names, summaries)
                    _expires = time.monotonic() + 6 * 3600
        hits.extend(_items.get(key, ()))
    if not hits and not match and not key.isdecimal():
        return await _wiki(query, session)
    return [{**hit, "lines": list(hit["lines"])} for hit in hits]
