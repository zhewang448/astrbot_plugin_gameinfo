"""Offline contract tests for Isaac sources; no live pages or accounts needed."""

import asyncio
import json
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlsplit

import pytest

import isaac_source as source


@pytest.fixture(autouse=True)
def isolated_cache(monkeypatch):
    monkeypatch.setattr(source, "_items", {})
    monkeypatch.setattr(source, "_expires", 0.0)
    monkeypatch.setattr(source, "_lock", asyncio.Lock())


_NAMES = """
<table>
<tr id="collectible-1" data-alt-name="悲傷洋蔥">
<td><a href="/zh/tools/item-finder#collectible-1">悲伤洋葱</a><small lang="en">The Sad Onion</small></td>
<td class="list-quality">3</td></tr>
<tr id="collectible-105"><td><a href="/zh/items/the-d6">六面骰</a><small lang="en">The D6</small></td>
<td class="list-quality">4</td><td><a href="/zh/guides/unlock-d6">解锁 D6</a></td></tr>
<tr id="collectible-118"><td><a href="/zh/items/brimstone">硫磺火</a><small lang="en">Brimstone</small></td></tr>
<tr id="collectible-301"><td><a href="https://example.org/unsafe">巨蟹座</a><small lang="en">Cancer</small></td></tr>
<tr id="trinket-39" data-aliases="巨蟹"><td><a>巨蟹座</a><small lang="en">Cancer</small></td></tr>
<tr id="trinket-23"><td><a href="/zh/trinkets/missing-poster">寻人启事</a><small lang="en">Missing Poster</small></td></tr>
</table>
""".encode()


def rows():
    return [
        {
            "kind": kind,
            "id": number,
            "locale": "zh-CN",
            "summary": f"测试效果 {number}",
            "source": source._WIKI
            + ("Items" if kind == "collectible" else "Trinkets")
            + "?oldid=1",
            "attribution": "Rebirth Wiki contributors",
            "changes": "Translated and adapted by Isaac Codex",
            "license": "CC-BY-SA-4.0",
            "licenseUrl": source._LICENSE,
        }
        for kind, number in (
            ("trinket", 23),
            ("collectible", 118),
            ("collectible", 301),
            ("collectible", 1),
            ("collectible", 105),
            ("trinket", 39),
        )
    ]


@pytest.fixture
def fetch(monkeypatch):
    fetch = AsyncMock(side_effect=[_NAMES, json.dumps(rows()).encode()])
    monkeypatch.setattr(source, "_download", fetch)
    return fetch


def resolve(query):
    return asyncio.run(source.lookup(query, None))


def test_catalog_join_and_detail_links(fetch):
    (onion,) = resolve("001")
    assert onion["url"] == "https://isaaccodex.com/zh/tools/item-finder#collectible-1"
    assert onion["title"] == "悲伤洋葱（道具 #1）"
    assert "品质 3" in onion["lines"][0]
    assert "效果：测试效果 1" in onion["lines"]
    assert any(source._LICENSE in line for line in onion["lines"])
    assert "Rebirth Wiki contributors" in " ".join(onion["lines"])
    for key in ["c1", "id:1", "5.100.1", "悲傷洋蔥", "The Sad Onion"]:
        assert resolve(key) == [onion]
    onion["lines"].clear()
    assert resolve("1")[0]["lines"]
    assert resolve("硫磺火") == resolve("Brimstone") == resolve("5.100.118")
    assert resolve("硫磺火")[0]["url"] == "https://isaaccodex.com/zh/items/brimstone"
    assert (
        resolve("t23")[0]["url"] == "https://isaaccodex.com/zh/trinkets/missing-poster"
    )
    assert resolve("999999") == []
    assert fetch.await_count == 2


def test_concurrent_aliases_download_once(fetch):
    async def query_all():
        return await asyncio.gather(
            *(
                source.lookup(alias, None)
                for alias in ["骰子", "D6", "The D6", "六面骰", "六面骰子", "道具105"]
            )
        )

    results = asyncio.run(query_all())
    assert all(row == results[0] for row in results)
    assert results[0][0]["url"] == "https://isaaccodex.com/zh/items/the-d6"
    assert fetch.await_count == 2


def test_same_name_never_picks_an_arbitrary_category(fetch):
    matches = resolve("巨蟹座")
    assert matches == resolve("Cancer")
    assert len(matches) == 2
    assert resolve("巨蟹") == resolve("5.350.39") == resolve("饰品39")
    assert {e["title"] for e in matches} == {
        "巨蟹座（道具 #301）",
        "巨蟹座（饰品 #39）",
    }
    assert (
        resolve("c301")[0]["url"]
        == "https://isaaccodex.com/zh/tools/item-finder#collectible-301"
    )
    assert (
        resolve("t39")[0]["url"]
        == "https://isaaccodex.com/zh/tools/item-finder#trinket-39"
    )


def test_characters_tears_and_all_card_ids(fetch):
    assert {r["title"] for r in resolve("以撒")} == {"以撒（角色 #0）", "以撒（首领）"}
    assert resolve("P0")[0]["url"] == source._WIKI + "Isaac"
    assert resolve("里以撒") == resolve("角色21")
    assert {r["title"] for r in resolve("眼泪")} == {"射速", "泪弹效果"}
    assert resolve("The Fool") == resolve("愚者") == resolve("5.300.1")
    assert resolve("愚者")[0]["url"] == source._WIKI + "0_-_The_Fool"
    assert resolve("愚者？") == resolve("逆位愚者") == resolve("card56")
    assert resolve("愚者？")[0]["url"].endswith("0_-_The_Fool%3F")
    assert resolve("Jera") == resolve("卡牌33")
    assert len({resolve(f"card{i}")[0]["url"] for i in range(1, 98)}) == 97
    fetch.assert_not_called()


@pytest.mark.parametrize(
    "defect", ["truncated", "duplicate", "license", "challenge", "redirect"]
)
def test_bad_or_incomplete_catalog_is_not_cached(fetch, defect):
    entries = rows()
    if defect == "truncated":
        entries.pop()
    elif defect == "duplicate":
        entries.append(entries[0])
    elif defect == "license":
        entries[0]["license"] = "unknown"
    elif defect == "challenge":
        entries[0]["summary"] = "Just a moment..."
    else:
        entries[0]["source"] = "https://example.org/redirect"
    fetch.side_effect = [_NAMES, json.dumps(entries).encode()]
    with pytest.raises(ValueError):
        resolve("001")
    assert source._items == {} and source._expires == 0


def test_public_api_exact_match_and_language(monkeypatch):
    data = {
        "query": {
            "pages": [
                {"title": "Monstro II", "ns": 0, "extract": "Different boss."},
                {
                    "title": "Monstro",
                    "ns": 0,
                    "extract": "First chapter boss.",
                    "categories": [
                        {"title": "Category:Bosses"},
                        {"title": "Category:Chapter 1 bosses"},
                    ],
                },
            ]
        }
    }
    api = AsyncMock(side_effect=[json.dumps(data).encode(), b'{"batchcomplete":true}'])
    monkeypatch.setattr(source, "_download", api)
    monkeypatch.setattr(source, "_expires", float("inf"))
    (result,) = resolve("萌死戳")
    assert result["url"] == source._WIKI + "Monstro"
    assert "首领" in result["lines"][0] and "第1章" in result["lines"][0]
    url = urlsplit(api.await_args.args[1])
    assert url.hostname == "bindingofisaacrebirth.wiki.gg" and url.path == "/api.php"
    assert parse_qs(url.query)["gpssearch"] == ["Monstro"]
    assert resolve("不存在的条目") == []
    assert urlsplit(api.await_args.args[1]).path == "/zh/api.php"


def test_prefix_candidates_and_redirects(monkeypatch):
    first = {"title": "Picker", "ns": 0, "extract": "Test one"}
    second = {"title": "Picking", "ns": 0, "extract": "Test two"}
    api = AsyncMock(
        side_effect=[
            json.dumps({"query": {"pages": [first]}}),
            json.dumps({"query": {"pages": [first, second]}}),
            json.dumps(
                {
                    "query": {
                        "pages": [first],
                        "redirects": [{"from": "Alt", "to": "Picker"}],
                    }
                }
            ),
        ]
    )
    monkeypatch.setattr(source, "_download", api)
    monkeypatch.setattr(source, "_expires", float("inf"))
    assert resolve("Pick") == []
    assert [r["title"] for r in resolve("Pick")] == ["Picker", "Picking"]
    assert resolve("Alt")[0]["title"] == "Picker"


@pytest.mark.parametrize(
    "raw",
    [
        b"<html>Just a moment...</html>",
        b'{"error":{"code":"ratelimited"}}',
        b'{"query":{"pages":[{"ns":0,"title":"Test","extract":"CAPTCHA"}]}}',
    ],
)
def test_block_pages_and_api_errors_never_become_articles(monkeypatch, raw):
    monkeypatch.setattr(source, "_download", AsyncMock(return_value=raw))
    monkeypatch.setattr(source, "_expires", float("inf"))
    with pytest.raises(ValueError):
        resolve("Test")


@pytest.mark.parametrize("status", [302, 200])
def test_refuse_redirects_and_oversized_responses(status):
    async def chunks(size):
        assert size == 65536
        for _ in range(31):
            yield b"x" * 65536

    @asynccontextmanager
    async def get(url, *, allow_redirects, timeout):
        assert not allow_redirects
        assert timeout.total <= 12 and timeout.connect <= 6
        yield SimpleNamespace(
            status=status,
            raise_for_status=lambda: None,
            content=SimpleNamespace(iter_chunked=chunks),
        )

    with pytest.raises(ValueError, match="redirect" if status == 302 else "too large"):
        asyncio.run(source._download(SimpleNamespace(get=get), source._CODEX))
