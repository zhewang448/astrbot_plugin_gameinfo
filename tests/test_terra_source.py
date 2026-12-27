"""Offline tests for the three Chinese character sources."""

import asyncio
from unittest.mock import AsyncMock

import pytest

import terra_source as source


@pytest.fixture(autouse=True)
def isolated_cache(monkeypatch):
    monkeypatch.setattr(source, "_INDEX_CACHE", {})


@pytest.fixture
def pages(monkeypatch):
    fetch = AsyncMock()
    monkeypatch.setattr(source, "_fetch", fetch)
    return fetch


def resolve(game, name):
    return asyncio.run(source.lookup(game, name, None))


def test_prts_data_and_hidden_skill_formulas(pages):
    index = """
    <div data-zh="能天使" data-en="Exusiai" data-rarity="5"
      data-profession="狙击" data-subprofession="速射手" data-position="远程位"
      data-tag="输出" data-ingame-faction="企鹅物流" data-re-deploy="70s"
      data-cost="12→14" data-block="1" data-interval="1s" data-hp="1673"
      data-atk="540" data-def="161" data-res="0" data-obtain-method="公开招募"></div>
    """.encode()
    detail = """
    <table class="wikitable nomobile logo">
      <tr><td></td><th>冲锋模式</th><td>自动触发</td></tr>
      <tr><td>7</td><td>攻击力<span style="display: none;">翻倍</span>+20%</td></tr>
    </table>
    """.encode()
    pages.side_effect = [index, detail, detail, b""]
    (card,) = resolve("fz", " 阿能 ")
    assert card["title"] == "能天使"
    assert card["url"] == "https://prts.wiki/w/%E8%83%BD%E5%A4%A9%E4%BD%BF"
    assert card["lines"][0].startswith("6★ · 狙击")
    assert card["lines"][-1] == "冲锋模式（7级）：攻击力+20%"
    assert resolve("fz", "exusiai") == [card]
    assert pages.await_count == 3
    assert resolve("fz", "没有这名干员") == []
    assert pages.await_count == 4


def test_wuwa_selection_and_alias(pages):
    pages.side_effect = [
        """
        <main><table>
          <tr><td><a href="/wuwa-wiki/zh-cn/resonators/rover-spectro/">漂泊者·衍射</a></td>
          <td>5★</td><td>衍射</td><td>迅刀</td></tr>
          <tr><td><a href="/wuwa-wiki/zh-cn/resonators/rover-aero/">漂泊者·气动</a></td>
          <td>5★</td><td>气动</td><td>迅刀</td></tr>
          <tr><td><a href="//wrong.example/rover">漂泊者·无效</a></td></tr>
        </table></main>
        """.encode(),
        *[
            b"""
        <main><table><tr><td>key</td><td>value</td></tr></table>
        <table><tr><td>90</td><td>6</td><td>10000</td><td>400</td><td>900</td></tr></table>
        </main>
        """
        ]
        * 2,
    ]
    cards = resolve("ww", "漂泊者")
    assert [item["title"] for item in cards] == ["漂泊者·衍射", "漂泊者·气动"]
    assert all(item["partial"] for item in cards)
    assert pages.await_count == 1
    (answer,) = resolve("ww", cards[0]["title"])
    assert "partial" not in answer
    assert answer["url"] == cards[0]["url"]
    assert "90级" in answer["lines"][1]
    assert resolve("ww", "光主") == [answer]


def test_wuwa_visible_skill_sections():
    data = """
    <main><table><tr><td>战斗定位</td><td>输出</td></tr></table>
    <div><h3>共鸣技能：逐月</h3></div><blockquote><p>对敌人造成伤害。</p></blockquote>
    <div><h3>共鸣技能：逐月</h3></div><blockquote><p>重复技能。</p></blockquote>
    <h3>无关章节</h3></main>
    """.encode()
    assert source._details("ww", data) == [
        "定位：输出",
        "共鸣技能：逐月 · 对敌人造成伤害。",
    ]


def test_endfield_name_stars_and_skills(pages):
    pages.side_effect = [
        """
        <main><a href="/cn/operators/chen-qianyu"><span>陈千语</span>★★★★★ NEW</a>
        <a href="/cn/operators/../admin">无效</a></main>
        """.encode(),
        """
        <main><table>
        <tr><th>元素</th><td>物理</td><th>职业</th><td>近卫</td></tr>
        <tr><th>主属性</th><td>敏捷</td><th>副属性</th><td>力量</td></tr>
        <tr><th>武器</th><td>单手剑</td></tr>
        <tr><th>特点</th><td>击飞</td></tr></table>
        <section id="skills"><table><thead><tr><td>
        <h3>归穹宇</h3><div>战技</div></td></tr></thead>
        <tbody><tr><td>造成物理伤害。</td></tr></tbody></table></section></main>
        """.encode(),
    ]
    (card,) = resolve("endfield", "Chen Qianyu")
    assert card["title"] == "陈千语"
    assert card["url"] == "https://warfarin.wiki/cn/operators/chen-qianyu"
    assert card["lines"][0] == "5★ 干员"
    assert "战技 · 归穹宇：造成物理伤害。" in card["lines"]
    assert resolve("endfield", "无效") == []
    assert pages.await_count == 2


@pytest.mark.parametrize("game", ["fz", "ww", "endfield"])
def test_no_empty_requests_or_challenge_as_miss(game, pages):
    assert resolve(game, "　 ") == []
    assert resolve(game, "x" * 65) == []
    pages.assert_not_awaited()
    pages.return_value = b"<html><title>Just a moment</title></html>"
    with pytest.raises(ValueError, match="directory"):
        resolve(game, "abc")
    assert not source._INDEX_CACHE


@pytest.mark.parametrize("status", [302, 403, 567])
def test_no_redirect_or_failed_response(status):
    session = AsyncMock()
    response = AsyncMock()
    response.__aenter__.return_value.status = status
    session.get = (
        lambda url, **kwargs: response if not kwargs["allow_redirects"] else None
    )
    with pytest.raises(ValueError, match=str(status)):
        asyncio.run(source.lookup("ww", "今汐", session))


def test_prts_item_fallback_uses_fixed_origin_and_canonical_title(pages):
    source._INDEX_CACHE["fz"] = (float("inf"), {})
    pages.return_value = """
    <meta property="og:title" content="至纯源石">
    <link rel="canonical" href="https://wrong.example/">
    <div id="mw-content-text"><div class="mw-parser-output">
    <table class="wikitable itemInfo"><tr><th>用途</th></tr>
    <tr><td>可用来交换物资。</td></tr>
    <tr><th>获得方式</th></tr><tr><td>首次通关</td></tr></table>
    </div></div>""".encode()
    (card,) = resolve("fz", "源石")
    assert card["title"] == "至纯源石"
    assert card["lines"] == ["用途：可用来交换物资。", "获得方式：首次通关"]
    assert card["url"] == "https://prts.wiki/w/%E8%87%B3%E7%BA%AF%E6%BA%90%E7%9F%B3"
    pages.assert_awaited_once_with(
        None, "https://prts.wiki/w/%E6%BA%90%E7%9F%B3", article=True
    )


def test_prts_stage_ignores_css_and_deduplicates_drops(pages):
    source._INDEX_CACHE["fz"] = (float("inf"), {})
    pages.return_value = """
    <meta property="og:title" content="1-7 暴君">
    <div id="mw-content-text"><div class="mw-parser-output">
    <table><tbody><tr><td>关卡描述</td></tr>
    <tr><th>作战消耗</th><td><style>css{}</style>6</td></tr>
    <tr><th>常规掉落</th></tr>
    <tr><td><a title="固源岩"></a><a title="固源岩"></a></td></tr></tbody></table>
    </div></div>""".encode()
    (card,) = resolve("fz", "1-7")
    assert card["lines"] == ["关卡描述", "作战消耗：6", "常规掉落：固源岩"]
    assert card["url"].endswith("/1-7_%E6%9A%B4%E5%90%9B")


@pytest.mark.parametrize(
    "title",
    [
        "../词条",
        "//example.com",
        "https://example.com",
        "特殊:登录",
        "词条?x=1",
        "%2f",
        "源石#用途",
    ],
)
def test_prts_never_treats_queries_as_paths(pages, title):
    source._INDEX_CACHE["fz"] = (float("inf"), {})
    assert resolve("fz", title) == []
    pages.assert_not_awaited()


@pytest.mark.parametrize(
    "body",
    [
        "",
        "<p>请进行人机验证并刷新后重试，您当前的请求已被限制。</p>",
        '<div class="noarticletext">此页面目前没有内容。</div>',
        "<p>模板</p>",
    ],
)
def test_prts_skips_challenges_empty_or_error_pages(body):
    assert not source._prts_article(
        f'<meta property="og:title" content="测试"><div id="mw-content-text"><div class="mw-parser-output">{body}</div></div>'.encode()
    )
