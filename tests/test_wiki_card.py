"""Offline rendering, layout and atomic-publication tests for Wiki cards."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

import wiki_card as card


@pytest.fixture
def entry():
    return {
        "title": "档案 00123",
        "source": "离线排版样例",
        "url": "https://example.invalid/never-fetch",
        "lines": [
            "属性：冰",
            "【技能】攻击时提高 12.5% 的伤害。",
            "角色介绍\n初次登场。\n\n这段文字包含中文与 English words。",
        ],
    }


@pytest.fixture(scope="module")
def cjk():
    if card.Image is None:
        pytest.skip("Pillow is unavailable")
    try:
        regular, _ = card._find_fonts("中文")
    except ValueError:
        pytest.skip("Install a local CJK font for raster tests")
    return card._load(*regular, 37)


def test_all_game_themes_produce_distinct_offline_pngs(tmp_path, entry, cjk):
    colors = set()
    for game, name in {
        "sr": "崩坏：星穹铁道",
        "ys": "原神",
        "zzz": "绝区零",
        "ww": "鸣潮",
        "fz": "明日方舟",
        "endfield": "明日方舟：终末地",
        "issac": "以撒的结合：重生",
    }.items():
        path = tmp_path / "nested" / f"{game}.png"
        assert card.render_card(game, name, entry, str(path))
        with card.Image.open(path) as image:
            assert image.format == "PNG" and image.mode == "RGB"
            assert image.width == 1080 and 640 < image.height <= 8192
            colors.add(image.getpixel((0, 0)))
            assert len(image.crop((60, 370, 1020, 650)).getcolors(100000)) > 10
    assert len(colors) == 7


def test_measured_wrap_preserves_words_digits_and_punctuation(cjk):
    text = "前导零 00123。第一段，下一段（中文）！ " + "A" * 160
    rows = list(card._wrap(text, cjk, 300))
    assert len(rows) > 3
    assert "".join(rows).replace(" ", "") == text.replace(" ", "")
    assert any("00123" in row for row in rows)
    for row in rows:
        left, _, right, _ = cjk.getbbox(row)
        assert right - left <= 300
        assert row[0] not in card._CLOSING
        assert row[-1] not in card._OPENING


@pytest.fixture
def drawn_text(monkeypatch, cjk):
    texts = []
    original = card.ImageDraw.ImageDraw.text

    def capture(draw, xy, text, **kwargs):
        box = draw.textbbox(
            xy,
            text,
            font=kwargs["font"],
            anchor=kwargs["anchor"],
            stroke_width=kwargs.get("stroke_width", 0),
        )
        texts.append((text, box, kwargs["fill"]))
        return original(draw, xy, text, **kwargs)

    monkeypatch.setattr(card.ImageDraw.ImageDraw, "text", capture)
    return texts


@pytest.mark.parametrize(
    ("title", "rows"),
    [
        ("硫磺火（道具 #118）", 1),
        ("这是一条超长道具名称（道具 #00118）", 2),
    ],
)
def test_title_keeps_number_and_delimiters_together(
    title, rows, tmp_path, entry, drawn_text
):
    entry["title"] = title
    path = tmp_path / "card.png"
    assert card.render_card("issac", "以撒的结合：重生", entry, str(path))
    rendered = [(text, box) for text, box, color in drawn_text if color == "white"]
    assert len(rendered) == rows
    assert "".join(row for row, _ in rendered) == title
    assert rendered[-1][0].endswith(title[title.index("（") :])
    if rows == 2:
        assert rendered[-1][0].startswith("（")
    assert all(0 <= box[0] < box[2] <= 690 for _, box in rendered)


def test_long_article_reserves_license_and_all_text_fits_canvas(
    tmp_path, entry, drawn_text
):
    license_url = "https://creativecommons.org/licenses/by-sa/4.0/"
    entry.update(
        title="超长标题 The Fool 00123 的测试资料",
        lines=(
            "效果：" + "示例段落，正常换行。" * 3900,
            "署名：wiki.gg / Isaac Codex",
            "许可：CC BY-SA 4.0 " + license_url,
        ),
    )
    path = tmp_path / "card.png"
    assert card.render_card("issac", "以撒的结合：重生", entry, str(path))
    with card.Image.open(path) as image:
        assert 7000 < image.height <= 8192
        for _, (left, top, right, bottom), _ in drawn_text:
            assert 0 <= left < right <= image.width
            assert 0 <= top < bottom <= image.height
    content = "".join(text for text, _, _ in drawn_text)
    assert content.count("示例段落") > 200
    assert "更多内容" in content
    assert "wiki.gg / Isaac Codex" in content
    assert "CC BY-SA 4.0" in content and license_url in content
    assert entry["source"] in content and "原文链接见消息" in content
    assert entry["url"] not in content


@pytest.mark.parametrize(
    "fault", ["font", "pillow", "title", "body", "unknown", "invalid"]
)
def test_unrenderable_input_preserves_existing_file(
    tmp_path, entry, monkeypatch, fault
):
    path = tmp_path / "shared.png"
    path.write_bytes(b"previous")
    if fault == "font":
        monkeypatch.setattr(card, "_families", lambda: iter(()))
    elif fault == "pillow":
        monkeypatch.setattr(card, "Image", None)
    elif fault == "title":
        entry["title"] = "  "
    elif fault == "body":
        entry["lines"] = ["\n", " "]
    elif fault == "invalid":
        entry["lines"] = ["乱码\ufffd"]
    game = "unknown" if fault == "unknown" else "sr"
    assert not card.render_card(game, "测试", entry, str(path))
    assert path.read_bytes() == b"previous"
    assert list(tmp_path.iterdir()) == [path]


def test_missing_glyph_does_not_silently_become_tofu(cjk, tmp_path, entry):
    entry["title"] = "缺字\U0010ffff"
    assert not card.render_card("ys", "原神", entry, str(tmp_path / "bad.png"))
    assert not list(tmp_path.iterdir())


def test_atomic_failure_removes_only_owned_temp_file(tmp_path, entry, monkeypatch):
    image = pytest.importorskip("PIL.Image")
    path = tmp_path / "card.png"
    path.write_bytes(b"known-good")
    other = tmp_path / ".wiki-other.tmp"
    other.write_bytes(b"busy")
    monkeypatch.setattr(card, "_card", lambda *_: image.new("RGB", (2, 2)))
    attempted = []

    def deny(src, dst):
        attempted.append((Path(src), Path(dst)))
        raise PermissionError("in use")

    monkeypatch.setattr(card.os, "replace", deny)
    assert not card.render_card("sr", "测试", entry, str(path))
    assert len(attempted) == 1
    temp, target = attempted[0]
    assert target == path and temp.parent == path.parent and not temp.exists()
    assert path.read_bytes() == b"known-good"
    assert other.read_bytes() == b"busy"


def test_concurrent_publication_leaves_one_valid_png(tmp_path, entry, cjk):
    path = tmp_path / "shared.png"
    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(
            pool.map(
                lambda g: card.render_card(g, "并发测试", entry, str(path)),
                ["ys", "sr", "ww"],
            )
        )
    assert all(results)
    with card.Image.open(path) as image:
        image.verify()
    assert list(tmp_path.iterdir()) == [path]
