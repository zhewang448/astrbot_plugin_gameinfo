"""Offline parsing and selection contracts for the public MiHoYo wikis."""

import asyncio
import json
from unittest.mock import AsyncMock

import pytest

import hoyo_source as source


@pytest.fixture
def pages(monkeypatch):
    fetch = AsyncMock()
    monkeypatch.setattr(source, "_indexes", {})
    monkeypatch.setattr(source, "_fetch", fetch)
    return fetch


def lookup(game, query):
    return asyncio.run(source.lookup(game, query, None))


def index(channel, *rows):
    return {"list": [{"id": channel, "list": list(rows)}]}


def component(kind, data):
    return {"component_id": kind, "data": json.dumps(data)}


def page(channel, entry_id, name, *parts):
    return {
        "page": {
            "id": str(entry_id),
            "name": name,
            "menus": [{"id": str(channel)}],
            "modules": [{"components": list(parts)}],
        }
    }


def test_sr_multiple_protagonists_round_trip_without_fanout(pages):
    roster = index(
        18,
        *[
            {
                "content_id": ident,
                "title": "开拓者·毁灭",
                "summary": f"角色-开拓者•毁灭（{gender}）",
            }
            for ident, gender in ((3124, "男"), (3128, "女"))
        ],
    )
    skill = {
        "kind": "skill",
        "tag": "再见安打",
        "name": "普攻",
        "subList": [{"subDesc": "<p>造成<span>物理</span>伤害。</p>"}],
    }
    traces = {"componentId": "trace_graph", "data": json.dumps({"points": [skill]})}
    detail = {
        "content": {
            "id": 3128,
            "title": "开拓者•毁灭",
            "rpg_new_tmp_content": {"modules": [{"components": [traces]}]},
        }
    }
    pages.side_effect = [roster, detail, detail]
    choices = lookup("sr", "开拓者毁灭")
    assert len(choices) == 2 and all(r["partial"] for r in choices)
    assert pages.await_count == 1
    (selected,) = lookup("sr", choices[1]["title"])
    assert not selected["partial"] and selected["url"] == choices[1]["url"]
    assert "普攻：再见安打。造成物理伤害。" in selected["lines"]
    assert lookup("sr", "8002") == [selected]


def test_ys_live_roster_only_and_skip_default_talents(pages):
    tags = json.dumps(
        {"c_25": {"filter": {"text": json.dumps(["元素/雷", "星级/五星"])}}}
    )
    roster = index(25, {"content_id": 2404, "title": "雷电将军", "ext": tags})
    detail = page(
        25,
        2404,
        "雷电将军",
        component("role_talent", {"list": [{"tab_name": "默认标题"}]}),
        component(
            "role_talent",
            {"list": [{"tab_name": "天赋3（元素爆发）", "title": "奥义·梦想真说"}]},
        ),
    )
    pages.side_effect = [roster, detail, detail]
    (card,) = lookup("ys", "雷神")
    assert card["url"] == "https://baike.mihoyo.com/ys/obc/content/2404/detail"
    assert card["lines"] == ["元素：雷", "星级：五星", "元素爆发：奥义·梦想真说"]
    assert lookup("ys", "Raiden SHOGUN") == [card]
    assert lookup("ys", "钟离") == []
    assert pages.await_count == 3


def test_zzz_game_id_collision_and_profile_before_skills(pages):
    roster = index(
        43,
        {"content_id": 317, "title": "艾莲·乔", "alias_name": "艾莲"},
        {"content_id": 1191, "title": "波可娜·费雷尼", "alias_name": "波可娜"},
    )
    agent = page(
        43,
        317,
        "艾莲·乔",
        component(
            "role_talent",
            {
                "list": [
                    {
                        "tab_name": "普攻",
                        "children": [{"title": "普通攻击：利齿修剪法"}],
                    }
                ]
            },
        ),
    )
    profile = page(
        43,
        1191,
        "波可娜·费雷尼",
        component("collapse_panel", {"rich_text": "<p>档案示例</p>"}),
    )
    pages.side_effect = [roster, agent, agent, profile]
    (card,) = lookup("zzz", "1191")
    assert card["title"] == "艾莲·乔" and "普通攻击：利齿修剪法" in card["lines"]
    assert pages.await_args.kwargs["headers"]["x-rpc-wiki_app"] == "zzz"
    assert lookup("zzz", "鲨鱼妹") == [card]
    (by_id,) = lookup("zzz", "#1191")
    assert by_id["title"] == "波可娜·费雷尼" and by_id["lines"] == [
        "角色档案：档案示例"
    ]


@pytest.mark.parametrize(
    "channel,ident,name",
    [
        (25, 317, "艾莲·乔"),
        (43, 315, "艾莲·乔"),
        (43, 317, "其他角色"),
    ],
)
def test_wrong_game_or_stale_page_is_rejected(pages, channel, ident, name):
    pages.side_effect = [
        index(43, {"content_id": 317, "title": "艾莲·乔"}),
        page(
            channel,
            ident,
            name,
            component("role_base_info", {"bg_rolling_text": "ELLEN"}),
        ),
    ]
    with pytest.raises(ValueError, match="Wrong wiki"):
        lookup("zzz", "艾莲乔")
