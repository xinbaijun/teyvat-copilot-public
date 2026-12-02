"""背包 OCR 的截图处理：版面归一化、裁剪、锁定、批量识别、CLI，以及 RapidOCR 端到端。

没有真实游戏截图（也没找到许可证允许放进仓库的公开截图），这里的截图都是按 ocr.LAYOUT 用 PIL 画的合成图
（tests/inventory_synth.py），只能验证流程和解析，不能代表真实界面的识别率。没装 Pillow 时整个文件跳过；没装 OCR extra 时端到端测试跳过。
"""

import json
from pathlib import Path

import pytest

from teyvat_copilot import cli
from teyvat_copilot.inventory import ocr
from teyvat_copilot.inventory.parse import parse
from teyvat_copilot.models import Artifact, Weapon

pytest.importorskip("PIL", reason="合成截图测试需要 Pillow（dev 依赖或 --extra ocr）")
from PIL import Image  # noqa: E402

from inventory_synth import cjk_font, screenshot  # noqa: E402
from test_inventory_ocr import WITCH_FLOWER, lines, load_catalog  # noqa: E402


@pytest.fixture(scope="module")
def cat():
    return load_catalog()


def test_normalize_and_lock():
    img, full = ocr.normalize(screenshot(size=(2560, 1440), locked=True))
    assert full and img.size == (1920, 1080) and ocr.lock_state(img) is True
    assert ocr.lock_state(ocr.normalize(screenshot(size=(3840, 2160)))[0]) is False
    panel, full = ocr.normalize(Image.new("RGB", (480, 900)))
    assert not full and panel.size == (480, 900) and ocr.lock_state(panel) is None


class FakeEngine:
    """记下传进来的裁剪尺寸和偏移，返回预设的文字。"""

    def __init__(self, texts):
        self.texts, self.calls = texts, []

    def __call__(self, img, offset=(0, 0)):
        self.calls.append((img.size, offset))
        return lines(*self.texts)


def test_recognize_crops_panel(cat):
    eng = FakeEngine(WITCH_FLOWER)
    rec = ocr.recognize(screenshot(size=(2560, 1440), locked=True), eng, cat, "x.png")
    x0, y0, x1, y1 = ocr.LAYOUT["panel"]
    assert eng.calls == [((x1 - x0, y1 - y0), (x0, y0))]
    assert rec.item.lock is True and rec.item.location == "HuTao"
    ocr.recognize(Image.new("RGB", (480, 900)), eng, cat)  # 非 16:9：整张图识别
    assert eng.calls[-1] == ((480, 900), (0, 0))


def test_scan_skips_repeated_frames(cat, tmp_path):
    for i in range(3):
        screenshot().save(tmp_path / f"{i}.png")
    (tmp_path / "notes.txt").write_text("忽略", encoding="utf-8")
    recs = ocr.scan(tmp_path, cat, FakeEngine(WITCH_FLOWER))
    assert len(recs) == 1 and recs[0].image == "0.png"


def test_cli_inventory_ocr(cat, store, tmp_path, monkeypatch, capsys):
    p = store.add_roles("1", [{"game_uid": "100000001"}])[0]
    store.set_current(p)
    shots = tmp_path / "shots"
    shots.mkdir()
    screenshot(["1"]).save(shots / "1.png")  # 两张面板内容不同，否则第二张会被当成重复帧跳过
    screenshot(["2"]).save(shots / "2.png")
    # 名称错两个字（6 个字错 1 个在编辑距离 30% 以内、可信，见 parse.match_name），进待确认
    plume = ["魔女长燃之翌", "死之羽", "攻击力", "311", *WITCH_FLOWER[4:9]]
    results = iter([lines(*WITCH_FLOWER), lines(*plume)])
    monkeypatch.setattr(ocr, "Engine", lambda: lambda img, offset=(0, 0): next(results))
    monkeypatch.setattr(cli, "_ocr_catalog", lambda: cat)
    monkeypatch.setattr("sys.argv", ["tc", "inventory", "ocr", str(shots)])
    cli.main()
    out = capsys.readouterr().out
    assert "识别 2 张" in out and "待确认 1 件" in out
    assert len(json.loads(p.scanned_file.read_text(encoding="utf-8"))["artifacts"]) == 1
    assert json.loads((p.dir / "ocr_review.json").read_text(encoding="utf-8"))[0]["image"] == "2.png"
    assert json.loads((p.dir / "inventory.ocr.good.json").read_text(encoding="utf-8"))["format"] == "GOOD"

    # --append：追加到已有的扫描结果，完全相同的条目不重复
    results = iter([lines(*WITCH_FLOWER), lines("护摩之杖", "Lv.90/90", "精炼1阶")])
    monkeypatch.setattr("sys.argv", ["tc", "inventory", "ocr", str(shots), "--append"])
    cli.main()
    inv = json.loads(p.scanned_file.read_text(encoding="utf-8"))
    assert len(inv["artifacts"]) == 1 and len(inv["weapons"]) == 1


# ---------- RapidOCR 端到端（合成图） ----------

def test_rapidocr_end_to_end(cat):
    pytest.importorskip("rapidocr", reason="没装 OCR extra（uv sync --extra ocr）")
    if cjk_font(26) is None:
        pytest.skip("找不到中文字体，画不出合成截图")
    engine = ocr.Engine()
    header, body = WITCH_FLOWER[:4], WITCH_FLOWER[4:]
    want = parse(lines(*WITCH_FLOWER), cat).item.model_copy(update={"lock": True})
    for size in ((1920, 1080), (2560, 1440)):
        rec = ocr.recognize(screenshot(header, body, size=size, locked=True), engine, cat, "synthetic.png")
        assert rec.issues == [], rec.raw
        assert rec.item == want and isinstance(rec.item, Artifact)
    rec = ocr.recognize(screenshot(["护摩之杖", "长柄武器", "基础攻击力", "608"], ["Lv.90/90", "精炼1阶", "胡桃已装备"]),
                        engine, cat)
    assert rec.issues == [], rec.raw
    assert rec.item == Weapon(key="StaffOfHoma", level=90, ascension=6, refinement=1, location="HuTao")
