"""Look up characters in the three public, Chinese MiHoYo encyclopedias."""

from __future__ import annotations

import asyncio
import html
import json
import re
import time
import unicodedata
from collections import Counter
from dataclasses import dataclass

import aiohttp

_BLACKBOARD = "https://api-static.mihoyo.com/common/blackboard"
_WIKI = "https://act-api-takumi-static.mihoyo.com/hoyowiki"
_SITES = {
    "ys": ("ys_obc", 25, "米游社 · 观测枢", "https://baike.mihoyo.com/ys/obc"),
    "sr": ("sr_wiki", 18, "米游社 · 开拓者笔记", "https://bbs.mihoyo.com/sr/wiki"),
    "zzz": ("zzz_wiki", 43, "米游社 · 绳网情报站", "https://baike.mihoyo.com/zzz/wiki"),
}


def _key(name: str) -> str:
    text = unicodedata.normalize("NFKC", name).casefold()
    return "".join(c for c in text if c.isalnum())


# Game IDs are not wiki content IDs. Keep these optional search terms local;
# only characters actually listed in the official live index are selectable.
# Name and ID cross-checks: Yatta /chs/avatar, Mar-7th/StarRailRes, EnkaNetwork
# API-docs store/zzz. Rows: official name or short name, game ID, other aliases.
def _aliases(rows: str) -> dict[str, tuple[str, ...]]:
    return {
        _key(name): tuple(map(_key, terms))
        for name, *terms in (row.split() for row in rows.strip().splitlines())
    }


_ALIASES = {
    "ys": _aliases("""
神里绫华 10000002 KamisatoAyaka 绫华 白鹭公主 Ayaka
琴 10000003 Jean
丽莎 10000006 Lisa
芭芭拉 10000014 Barbara
凯亚 10000015 Kaeya
迪卢克 10000016 Diluc 姥爷 卢姥爷
雷泽 10000020 Razor
安柏 10000021 Amber
温迪 10000022 Venti 风神 巴巴托斯 Barbatos
香菱 10000023 Xiangling 锅巴
北斗 10000024 Beidou
行秋 10000025 Xingqiu
魈 10000026 Xiao 降魔大圣
凝光 10000027 Ningguang
可莉 10000029 Klee
钟离 10000030 Zhongli 帝君 岩王帝君 岩神 摩拉克斯 岩王爷 Morax
菲谢尔 10000031 Fischl 皇女 小艾咪
班尼特 10000032 Bennett 班神
达达利亚 10000033 Tartaglia 公子 Childe
诺艾尔 10000034 Noelle 女仆
七七 10000035 Qiqi
重云 10000036 Chongyun
甘雨 10000037 Ganyu 椰羊
阿贝多 10000038 Albedo
迪奥娜 10000039 Diona
莫娜 10000041 Mona
刻晴 10000042 Keqing
砂糖 10000043 Sucrose
辛焱 10000044 Xinyan
罗莎莉亚 10000045 Rosaria
胡桃 10000046 HuTao 胡堂主
枫原万叶 10000047 KaedeharaKazuha 万叶 Kazuha
烟绯 10000048 Yanfei
宵宫 10000049 Yoimiya
托马 10000050 Thoma
优菈 10000051 Eula
雷电将军 10000052 RaidenShogun 雷神 雷电影 雷军 影 Raiden
早柚 10000053 Sayu
珊瑚宫心海 10000054 SangonomiyaKokomi 心海 Kokomi
五郎 10000055 Gorou
九条裟罗 10000056 KujouSara
荒泷一斗 10000057 AratakiItto
八重神子 10000058 YaeMiko 神子 Yae Miko
鹿野院平藏 10000059 ShikanoinHeizou
夜兰 10000060 Yelan
绮良良 10000061 Kirara
埃洛伊 10000062 Aloy
申鹤 10000063 Shenhe
云堇 10000064 YunJin
久岐忍 10000065 KukiShinobu
神里绫人 10000066 KamisatoAyato
柯莱 10000067 Collei
多莉 10000068 Dori
提纳里 10000069 Tighnari
妮露 10000070 Nilou
赛诺 10000071 Cyno
坎蒂丝 10000072 Candace
纳西妲 10000073 Nahida 草神 小草神 小吉祥草王
莱依拉 10000074 Layla
流浪者 10000075 Wanderer 散兵 阿帽 Scaramouche
珐露珊 10000076 Faruzan
瑶瑶 10000077 Yaoyao
艾尔海森 10000078 Alhaitham
迪希雅 10000079 Dehya
米卡 10000080 Mika
卡维 10000081 Kaveh
白术 10000082 Baizhu
琳妮特 10000083 Lynette
林尼 10000084 Lyney
菲米尼 10000085 Freminet
莱欧斯利 10000086 Wriothesley
那维莱特 10000087 Neuvillette 水龙 水龙王 龙王 那维
夏洛蒂 10000088 Charlotte
芙宁娜 10000089 Furina 芙芙 水神
夏沃蕾 10000090 Chevreuse
娜维娅 10000091 Navia
嘉明 10000092 Gaming
闲云 10000093 Xianyun 留云 留云借风真君
千织 10000094 Chiori
希格雯 10000095 Sigewinne
阿蕾奇诺 10000096 Arlecchino 仆人 父亲大人
赛索斯 10000097 Sethos
克洛琳德 10000098 Clorinde
艾梅莉埃 10000099 Emilie
卡齐娜 10000100 Kachina
基尼奇 10000101 Kinich
玛拉妮 10000102 Mualani
希诺宁 10000103 Xilonen
恰斯卡 10000104 Chasca
欧洛伦 10000105 Ororon
玛薇卡 10000106 Mavuika 火神
茜特菈莉 10000107 Citlali 奶奶 茜奶奶
蓝砚 10000108 LanYan
梦见月瑞希 10000109 YumemizukiMizuki
伊安珊 10000110 Iansan
瓦雷莎 10000111 Varesa
爱可菲 10000112 Escoffier
伊法 10000113 Ifa
丝柯克 10000114 Skirk
塔利雅 10000115 Dahlia
伊涅芙 10000116 Ineffa
奇偶·男性 10000117 Manekin
奇偶·女性 10000118 Manekina
菈乌玛 10000119 Lauma
菲林斯 10000120 Flins
爱诺 10000121 Aino
奈芙尔 10000122 Nefer
杜林 10000123 Durin
雅珂达 10000124 Jahoda
哥伦比娅 10000125 Columbina 少女 月神
兹白 10000126 Zibai
叶洛亚 10000127 Illuga
法尔伽 10000128 Varka
洛恩 10000129 Lohen
莉奈娅 10000130 Linnea
尼可 10000131 Nicole
布伦妮 10000132 Prune
桑多涅 10000133 Sandrone 木偶
米提亚 10000136 Mitya
瓦列里 10000137 Valeriy
沃雅妮莎 10000140 Vodyanitsa
薇斯纳 10000143 Vesna
达妮卡 10000147 Danica
阿罗夏 10000148 Alyosha
安娜丝塔夏 10000149 Anastasya
奥黛塔 10000150 Odette
"""),
    "sr": _aliases("""
三月七 1001 March7th 三月 小三月 37 March 冰三月七 存护三月七
丹恒 1002 DanHeng
姬子 1003 Himeko
瓦尔特 1004 Welt 杨叔 老杨
卡芙卡 1005 Kafka 卡妈
银狼 1006 SilverWolf
阿兰 1008 Arlan
艾丝妲 1009 Asta
黑塔 1013 Herta
Saber 1014 阿尔托莉雅
Archer 1015 红A
布洛妮娅 1101 Bronya 鸭鸭
希儿 1102 Seele
希露瓦 1103 Serval
杰帕德 1104 Gepard
娜塔莎 1105 Natasha
佩拉 1106 Pela
克拉拉 1107 Clara
桑博 1108 Sampo
虎克 1109 Hook
玲可 1110 Lynx
卢卡 1111 Luka
托帕&账账 1112 TopazNumby 托帕 账账 Topaz
青雀 1201 Qingque
停云 1202 Tingyun
罗刹 1203 Luocha
景元 1204 JingYuan
刃 1205 Blade
素裳 1206 Sushang
驭空 1207 Yukong
符玄 1208 FuXuan 符太卜
彦卿 1209 Yanqing
桂乃芬 1210 Guinaifen 小桂子
白露 1211 Bailu
镜流 1212 Jingliu
丹恒•饮月 1213 DanHengImbibitorLunae 饮月 饮月君 龙丹 DHIL
雪衣 1214 Xueyi
寒鸦 1215 Hanya
藿藿 1217 Huohuo 霍霍
椒丘 1218 Jiaoqiu
飞霄 1220 Feixiao
云璃 1221 Yunli
灵砂 1222 Lingsha
貊泽 1223 Moze
仙舟三月七 1224 巡猎三月七 三月七巡猎 虚数三月七 新三月七 剑三月 HuntMarch7th March7thHunt
忘归人 1225 Fugue
加拉赫 1301 Gallagher
银枝 1302 Argenti
阮•梅 1303 RuanMei 阮梅
砂金 1304 Aventurine 沙金
真理医生 1305 DrRatio 真理 Ratio
花火 1306 Sparkle
黑天鹅 1307 BlackSwan
黄泉 1308 Acheron 雷电忘川守芽
知更鸟 1309 Robin
流萤 1310 Firefly 萨姆 SAM 流莹
米沙 1312 Misha
星期日 1313 Sunday 周日哥
翡翠 1314 Jade
波提欧 1315 Boothill
乱破 1317 Rappa
大丽花 1321 TheDahlia
大黑塔 1401 TheHerta 大黑塔女士
阿格莱雅 1402 Aglaea
缇宝 1403 Tribbie
万敌 1404 Mydei
那刻夏 1405 Anaxa
赛飞儿 1406 Cipher
遐蝶 1407 Castorice
白厄 1408 Phainon
风堇 1409 Hyacine
海瑟音 1410 Hysilens
刻律德菈 1412 Cerydra
长夜月 1413 Evernight
丹恒•腾荒 1414 DanHengPermansorTerrae 腾荒 DHPT
昔涟 1415 Cyrene
火花 1501 Sparxie
爻光 1502 YaoGuang
真珠 1503 Pearl
不死途 1504 Ashveil
绯英 1505 Evanescia
银狼LV.999 1506 SilverWolfLV999 银狼999
千冶•刃 1507 MortenaxBlade
远坂凛 1508 RinTohsaka
吉尔伽美什 1509 Gilgamesh
姬子•启行 1510 HimekoNova
星神★阿哈 1511 AeonAha
知更鸟•晴歌 1512 RobinSummeretto
砂金•戏浪 1513 AventurineWaveflair
艾莲 1514 Ellen EllenJoe
耀嘉音 1515 AstraYao Astra
开拓者毁灭男 8001
开拓者毁灭女 8002
开拓者存护男 8003
开拓者存护女 8004
开拓者同谐男 8005
开拓者同谐女 8006
开拓者记忆男 8007
开拓者记忆女 8008
开拓者欢愉男 8009
开拓者欢愉女 8010
"""),
    "zzz": _aliases("""
安比 1011 Anby AnbyDemara
猫又 1021 Nekomata 猫宫又奈 NekomiyaMana
妮可 1031 Nicole NicoleDemara
「11号」 1041 Soldier11 十一号 11
伊德海莉 1051 Yidhari
可琳 1061 Corin
凯撒 1071 Caesar
比利 1081 Billy
雅 1091 Miyabi 星见雅 HoshimiMiyabi
珂蕾妲 1101 Koleda
安东 1111 Anton
本 1121 Ben
苍角 1131 Soukaku
莱卡恩 1141 Lycaon 狼哥 VonLycaon
露西 1151 Lucy
莱特 1161 Lighter
柏妮思 1171 Burnice
格莉丝 1181 Grace
艾莲 1191 Ellen 鲨鱼妹 鲨鱼 艾莲乔 EllenJoe
悠真 1201 Harumasa 浅羽悠真 AsabaHarumasa
丽娜 1211 Rina
柳 1221 Yanagi 月城柳 TsukishiroYanagi
朱鸢 1241 ZhuYuan
青衣 1251 Qingyi
简 1261 Jane 简杜 鼠鼠 JaneDoe
赛斯 1271 Seth
派派 1281 Piper
雨果 1291 Hugo
奥菲丝&「鬼火」 1301 OrphieMagus 奥菲丝 Orphie
耀嘉音 1311 AstraYao 嘉音 Astra
伊芙琳 1321 Evelyn
薇薇安 1331 Vivian
照 1341 Zhao
波可娜 1351 Pulchra
「扳机」 1361 Trigger
仪玄 1371 Yixuan
零号·安比 1381 Soldier0Anby 零号安比 0号安比 白安比 sAnby
橘福福 1391 JuFufu
爱丽丝 1401 Alice
柚叶 1411 Yuzuha
潘引壶 1421 PanYinhu
叶瞬光 1431 YeShunguang 小光 二师姐
真斗 1441 Manato
卢西娅 1451 Lucia
「席德」 1461 Seed
般岳 1471 Banyue
琉音 1481 Dialyn
千夏 1491 Sunna
爱芮 1501 Aria
南宫羽 1511 NangongYu
希希芙 1521 Cissia
星徽·比利 1531 StarlightBilly
普罗米娅 1541 Promeia
佩洛伊斯 1551 Pyrois
维琳娜 1561 Velina
诺姆 1571 Norma
蕾米埃尔 1581 Remielle
希格莉德 1591 Sigrid
挽昼 1601 Sunbringer
克拉蕾 1611 Claret
洛克茜 1621 Roxy
赛维里安 1631 Severian
菲欧妮 1641 Phoenix
卡芙卡 1651 Kafka
知更鸟 1661 Robin
"""),
}


@dataclass(frozen=True)
class _Role:
    id: str
    name: str
    title: str
    facts: tuple[str, ...]
    terms: tuple[str, ...]


_indexes: dict[str, tuple[float, list[_Role]]] = {}
_locks = {game: asyncio.Lock() for game in _SITES}


async def _fetch(session: aiohttp.ClientSession, url: str, **kwargs) -> dict:
    # The shared session bounds request time. Also cap decompressed responses.
    async with session.get(url, allow_redirects=False, **kwargs) as response:
        response.raise_for_status()
        if response.status != 200:
            raise ValueError("Unexpected wiki response")
        raw = bytearray()
        async for chunk in response.content.iter_chunked(65536):
            raw.extend(chunk)
            if len(raw) > 4 * 1024 * 1024:
                raise ValueError("Oversized wiki response")
    payload = json.loads(raw)
    if payload.get("retcode") != 0 or not isinstance(payload.get("data"), dict):
        raise ValueError("Unavailable wiki data")
    return payload["data"]


def _index(game: str, channel: int, data: dict) -> list[_Role]:
    rows = next((c["list"] for c in data["list"] if c["id"] == channel), None)
    if not rows:
        raise ValueError("Missing character index")
    counts = Counter(_key(row["title"]) for row in rows)
    roles = []
    for row in rows:
        entry_id = str(row["content_id"])
        name = row["title"].strip()
        if not entry_id.isascii() or not entry_id.isdecimal() or not name:
            raise ValueError("Invalid wiki character")
        title = name
        if counts[_key(name)] > 1:
            # Same path, different protagonists. The title must round-trip
            # when a user chooses an entry without requesting every detail.
            gender = re.search(r"（[男女]）$", row.get("summary", ""))
            title += gender[0] if gender else f"（#{entry_id}）"
        short = row.get("alias_name") or name
        terms = [_key(title), _key(name), _key(short)]
        for term in set(terms):
            terms.extend(_ALIASES[game].get(term, ()))
        if name.startswith("开拓者"):
            terms.append("trailblazer")
            if title.endswith("（男）"):
                terms.extend(("穹", "caelus"))
            elif title.endswith("（女）"):
                terms.extend(("星", "stelle"))
        elif name.startswith("旅行者"):
            terms.append("traveler")
        filters = json.loads(row.get("ext") or "{}").get(f"c_{channel}", {})
        tags = json.loads(filters.get("filter", {}).get("text") or "[]")
        facts = tuple(
            tag.replace("/", "：", 1)
            for tag in tags
            if "/" in tag and not tag.endswith("/未知")
        )
        roles.append(_Role(entry_id, name, title, facts, tuple(dict.fromkeys(terms))))
    return roles


async def _roster(game: str, session: aiohttp.ClientSession) -> list[_Role]:
    async with _locks[game]:
        cached = _indexes.get(game)
        if cached and time.monotonic() < cached[0]:
            return cached[1]
        app, channel, _, _ = _SITES[game]
        data = await _fetch(
            session,
            f"{_BLACKBOARD}/{app}/v1/home/content/list",
            params={"app_sn": app, "channel_id": str(channel)},
        )
        roles = _index(game, channel, data)
        _indexes[game] = time.monotonic() + 1800, roles
        return roles


def _match(roles: list[_Role], query: str) -> list[_Role]:
    key = _key(query)
    if query.startswith("#"):
        return [r for r in roles if r.id == key]
    exact = [r for r in roles if key in r.terms]
    if exact:
        return exact
    if key.isdecimal():
        return [r for r in roles if r.id == key]
    return [
        r
        for r in roles
        if key in r.terms[0] or (len(key) >= 3 and any(key in term for term in r.terms))
    ]


def _plain(value: str | None, limit: int = 96) -> str:
    if not value:
        return ""
    value = re.sub(r"<(?:/p|br)\b[^>]*>", " ", value)
    value = html.unescape(re.sub(r"<[^>]*>", "", value))
    value = " ".join(value.replace("\u200b", "").split())
    if len(value) > limit:
        cut = max(value.rfind(c, 0, limit) for c in "。！？；")
        return value[: cut + 1] if cut >= 15 else value[:limit] + "…"
    return value


def _rail_lines(components: dict) -> list[str]:
    lines = []
    for item in components.get("character_info", {}).get("list", []):
        label = item.get("rightKey")
        value = _plain(item.get("rightValue"))
        if label in ("阵营", "实装日期", "定位") and value:
            lines.append(f"{label}：{value}")
    if desc := _plain(components.get("character_story", {}).get("detail"), 72):
        lines.append(f"简介：{desc}")
    for point in components.get("trace_graph", {}).get("points", []):
        if point.get("kind") != "skill":
            continue
        tag, name = _plain(point.get("tag")), _plain(point.get("name"))
        if name in ("普攻", "战技", "终结技", "天赋", "秘技"):
            tag, name = name, tag
        if not name:
            continue
        details = point.get("subList") or []
        effect = _plain(details[0].get("subDesc"), 72) if details else ""
        lines.append(f"{tag or '技能'}：{name}" + (f"。{effect}" if effect else ""))
    return lines


def _wiki_lines(game: str, page: dict, components: dict) -> list[str]:
    base = components.get("role_base_info", {})
    lines = []
    if game == "ys":
        for item in base.get("attr", []):
            label = item["key"]
            if label not in {"生日", "所属", "定位", "命之座", "称号"}:
                continue
            value = _plain("、".join(item["value"]))
            if value and value.strip("—-"):
                lines.append(f"{label}：{value}")
        if desc := _plain(page.get("desc")):
            lines.append(f"简介：{desc}")
    else:
        if name := _plain(base.get("bg_rolling_text")):
            lines.append(f"英文名：{name}")
        for item in base.get("custom_field", []):
            if item.get("key") in ("出生日期", "身高") and item.get("value"):
                label = "生日" if item["key"] == "出生日期" else "身高"
                lines.append(f"{label}：{_plain(item['value'])}")
        text = components.get("rich_row_base_info", {}).get("rich_text")
        if desc := _plain(text, 145):
            lines.extend(
                desc.replace("【角色TAG】", "定位：")
                .replace("【角色详情】", "\n简介：")
                .strip()
                .splitlines()
            )
        elif desc := _plain(components.get("collapse_panel", {}).get("rich_text"), 55):
            # Newly announced agents may have a profile before their skills.
            lines.append(f"角色档案：{desc}")
    for talent in components.get("role_talent", {}).get("list", [])[:6]:
        label = _plain(talent.get("tab_name"))
        if game == "ys":
            label = re.sub(r"^天赋\d+（(.+)）$", r"\1", label)
            if title := _plain(talent.get("title")):
                effect = (
                    _plain(talent.get("desc"), 68)
                    if label in ("元素战技", "元素爆发")
                    else ""
                )
                lines.append(
                    f"{label or '天赋'}：{title}" + (f"。{effect}" if effect else "")
                )
        else:
            names = [
                _plain(child.get("title")) for child in talent.get("children", [])[:3]
            ]
            if names == ["核心技"] or not any(names):
                children = talent.get("children") or []
                text = children[0].get("desc") if children else None
                names = [_plain(text or talent.get("desc"), 65)]
            if summary := "；".join(n for n in names if n):
                lines.append(summary if "：" in summary else f"{label}：{summary}")
    return lines


async def _detail(game: str, role: _Role, session: aiohttp.ClientSession) -> list[str]:
    if game == "sr":
        data = await _fetch(
            session,
            f"{_BLACKBOARD}/sr_wiki/v1/content/info",
            params={"app_sn": "sr_wiki", "content_id": role.id},
        )
        page = data["content"]
        modules = page["rpg_new_tmp_content"]["modules"]
        name = page["title"]
        wanted = {"character_info", "trace_graph", "character_story"}
    else:
        app = "genshin" if game == "ys" else "zzz"
        data = await _fetch(
            session,
            f"{_WIKI}/{app}/wapi/entry_page",
            params={"entry_page_id": role.id},
            headers={"x-rpc-wiki_app": app},
        )
        page = data["page"]
        if not any(str(m["id"]) == str(_SITES[game][1]) for m in page["menus"]):
            raise ValueError("Wrong wiki channel")
        modules = page["modules"]
        name = page["name"]
        wanted = {
            "role_base_info",
            "rich_row_base_info",
            "role_talent",
            "collapse_panel",
        }
    if str(page["id"]) != role.id or _key(name) != _key(role.name):
        raise ValueError("Wrong wiki entry")
    components = {}
    for module in modules:
        for item in module["components"]:
            kind = item.get("component_id") or item.get("componentId")
            if kind not in wanted or kind in components:
                continue
            part = json.loads(item.get("data") or "{}")
            if kind == "role_talent" and not any(
                t.get("tab_name") not in ("默认标题", "总计", None)
                for t in part.get("list", [])
            ):
                continue
            components[kind] = part
    lines = (
        _rail_lines(components) if game == "sr" else _wiki_lines(game, page, components)
    )
    if not lines:
        raise ValueError("Empty character details")
    return lines


async def lookup(
    game: str,
    query: str,
    session: aiohttp.ClientSession,
    *,
    directory_only: bool = False,
) -> list[dict]:
    """Resolve one character, or return selectable index results without fan-out.

    Args:
        game: One of ys, sr or zzz.
        query: Name, alias, game ID, or # followed by a wiki content ID.
        session: Shared HTTP session with a bounded request timeout.
        directory_only: Defer the detail request when a page screenshot is preferred.

    Returns:
        Complete article, partial candidates, or an empty list for no match.

    Raises:
        ValueError: The wiki did not provide valid character data.
    """
    _, _, source, site = _SITES[game]
    if not _key(query):
        return []
    matches = _match(await _roster(game, session), query.strip())
    rows = []
    for role in matches:
        lines = list(role.facts)
        partial = len(matches) > 1 or directory_only
        if not partial:
            lines.extend(await _detail(game, role, session))
        rows.append(
            {
                "title": role.title,
                "url": f"{site}/content/{role.id}/detail",
                "source": source,
                "lines": lines or [f"词条编号：{role.id}"],
                "partial": partial,
            }
        )
    return rows
