"""真实游戏截图的回归测试：锁（面板图标、淡入淡出时看网格）、改名的旅行者。

截图在 tests/fixtures/inventory_real/，取自 GGScanner 的调试输出（2560×1440 的武器缩到 1920×1080、存成 JPEG，
右下角 UID 涂掉）；expected.json 里是 GGScanner 对同一件的识别结果，当作标准答案。
这些是个人账号的截图，不进仓库（.gitignore），本机没有时整个文件跳过。
"""

import json
from pathlib import Path

import pytest

pytest.importorskip("PIL", reason="截图测试需要 Pillow（dev 依赖或 --extra ocr）")

from PIL import Image  # noqa: E402

from teyvat_copilot import config  # noqa: E402
from teyvat_copilot.inventory import ocr  # noqa: E402
from teyvat_copilot.inventory.parse import Catalog  # noqa: E402

DIR = Path(__file__).parent / "fixtures" / "inventory_real"
if not (DIR / "expected.json").exists():
    pytest.skip("本机没有真实截图（tests/fixtures/inventory_real/ 不进仓库）", allow_module_level=True)
EXPECTED = json.loads((DIR / "expected.json").read_text(encoding="utf-8"))


def load(name):
    with Image.open(DIR / name) as img:
        return img.convert("RGB")


def kind(name):
    return name.split("_")[0]


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_lock_matches_ggscanner(name):
    want = EXPECTED[name]["ggscanner"]["lock"]
    img = load(name)
    marks = ocr.panel_marks(img, kind(name))
    assert marks["lock"] is want
    if kind(name) == "artifact":
        assert marks["astralMark"] is EXPECTED[name]["ggscanner"]["astralMark"]
    if img.size == ocr.BASE:  # 整屏：换成别的 16:9 分辨率结果不变
        for size in ((1280, 720), (2560, 1440), (3840, 2160)):
            assert ocr.panel_marks(img.resize(size, Image.Resampling.LANCZOS), kind(name))["lock"] is want, size


def test_fading_icon_falls_back_to_grid():
    """面板上的锁图标截在淡入淡出半途（灰方块）：面板判断不了，改看网格里选中格子的小锁标。"""
    for name in ("weapon_fade_locked.jpg", "weapon_fade_unlocked.jpg"):
        img = load(name)
        assert ocr.icon_state(img, ocr.LAYOUT["mark"]) is None
        assert ocr.grid_lock(img, "weapon") is EXPECTED[name]["ggscanner"]["lock"]
    # 面板清楚的时候两边一致
    for name in ("weapon_locked_traveler.jpg", "weapon_unlocked.jpg", "artifact_locked.jpg", "artifact_unlocked.jpg"):
        img = load(name)
        want = EXPECTED[name]["ggscanner"]["lock"]
        assert ocr.icon_state(img, ocr.LAYOUT["mark" if kind(name) == "weapon" else "lock"]) is want
        assert ocr.grid_lock(img, kind(name)) is want


def test_not_a_panel():
    black = Image.new("RGB", ocr.BASE)
    assert ocr.lock_state(black) is None
    assert ocr.panel_marks(Image.new("RGB", (480, 900)), "artifact")["lock"] is None


# ---------- 改名的旅行者 ----------

def test_custom_names_from_scanner_config(tmp_path):
    assert config.custom_names() == {}
    config.SCANNER_CONFIG.parent.mkdir(parents=True, exist_ok=True)
    config.SCANNER_CONFIG.write_text(json.dumps({"traveler_name": "应急食品", "wanderer_name": "",
                                                 "manekin_name": "小奇偶"}, ensure_ascii=False), encoding="utf-8")
    assert config.custom_names() == {"应急食品": "Traveler", "小奇偶": "Manekin"}
    # 自己的配置优先于扫描器配置
    config.set_value("names.traveler", "小饭团")
    assert config.custom_names() == {"小饭团": "Traveler", "小奇偶": "Manekin"}
    assert dict((k, src) for k, _, src in config.show())["names.traveler"] == "file"


def _catalog():
    from test_inventory_ocr import DATA

    from teyvat_copilot.game.metadata import Metadata

    return Catalog.load(Metadata(loader=lambda n: DATA[n]))


def test_equip_owner_custom_traveler_name(monkeypatch):
    from test_inventory_ocr import lines

    from teyvat_copilot.inventory.parse import parse

    text = lines("西风剑", "单手剑", "元素充能效率", "30.6%", "基础攻击力", "347", "Lv.60/70", "精炼1阶", "应急食品已装备")
    rec = parse(text, _catalog())
    assert rec.item.location == "" and rec.needs_review
    monkeypatch.setenv("TC_NAME_TRAVELER", "应急食品")
    rec = parse(text, _catalog())
    assert rec.item.location == "Traveler" and not rec.issues


def test_real_screenshot_custom_traveler(monkeypatch):
    """真实截图端到端：西风剑，装备者是改名成「应急食品」的旅行者，已锁。"""
    pytest.importorskip("rapidocr", reason="没装 OCR extra（uv sync --extra ocr）")
    monkeypatch.setenv("TC_NAME_TRAVELER", "应急食品")
    rec = ocr.recognize(load("weapon_locked_traveler.jpg"), ocr.Engine(), _catalog(), "traveler.jpg")
    want = EXPECTED["weapon_locked_traveler.jpg"]["ggscanner"]
    assert rec.issues == [], rec.raw
    assert rec.item.model_dump() == want
