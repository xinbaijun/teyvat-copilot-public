"""背包自动扫描：网格坐标换算、逐格点击、翻页和到底检测、停止条件、录屏去重、CLI。

不碰真的游戏和鼠标：截图和输入走 FakeBackend，背后是合成的假背包（inventory_synth.FakeGame），
时间也是假的（sleep 只是把时钟往前拨）。Windows 专属的 window.py 只测「在别的系统上给出明确提示」。
"""

import json
import sys

import pytest

from teyvat_copilot import cli
from teyvat_copilot.inventory import autorun, autoscan, grid, ocr, window

pytest.importorskip("PIL", reason="合成画面需要 Pillow（dev 依赖或 --extra ocr）")
from PIL import Image  # noqa: E402

from inventory_synth import FakeGame, item_screenshot  # noqa: E402
from test_inventory_ocr import WITCH_FLOWER, lines, load_catalog  # noqa: E402


class FakeBackend:
    """把点击和滚轮交给 FakeGame；stop_after / move_after：点了这么多次以后「按停止键」/「用户动了鼠标」。"""

    def __init__(self, game: FakeGame, stop_after: int | None = None, move_after: int | None = None):
        self.game, self.size = game, game.size
        self.t, self.pos = 0.0, None
        self.clicks, self.scrolls, self.click_times, self.keys = [], [], [], []
        self.stop_after, self.move_after = stop_after, move_after

    def capture(self):
        self.t += 0.005  # 截图本身要花时间（等面板的循环靠真实时钟往前走，假时钟不拨就会原地打转）
        return self.game.render()

    def move(self, x, y):
        self.pos = (x, y)

    def click(self, x, y):
        self.pos = (x, y)
        self.clicks.append((x, y))
        self.click_times.append(self.t)
        self.game.click(x, y)

    def scroll(self, x, y, ticks):
        self.pos = (x, y)
        self.scrolls.append(ticks)
        self.game.scroll(ticks)

    def key(self, name):
        self.keys.append(name)
        self.game.key(name)

    def cursor(self):
        if self.move_after is not None and len(self.clicks) >= self.move_after and self.pos:
            return self.pos[0] + 100, self.pos[1]
        return self.pos

    def stop_reason(self):
        if self.stop_after is not None and len(self.clicks) >= self.stop_after:
            return "按了停止键"
        return None

    def sleep(self, seconds):
        self.t += seconds

    def now(self):
        return self.t


def fake_count(scanner, engine, backend) -> int:
    """代替 autorun.read_count：假 OCR 引擎读不了右上角的件数，直接给当前背包页的件数（FakeGame 或 FakeWorld 的当前页签）。"""
    game = backend.game
    bag = game.bags[game.tab] if hasattr(game, "bags") else game
    return len(bag.items)


def run(game: FakeGame, total: int | None = None, **kw):
    """扫一遍（total：右上角件数，默认就是背包里的件数），返回 (结果, 每件回调时面板上显示的物品下标, 回调时间, 后端)。"""
    backend = FakeBackend(game, kw.pop("stop_after", None), kw.pop("move_after", None))
    seen, times = [], []

    def on_item(frame, i):
        assert frame.size == game.size
        seen.append(game.shown)
        times.append(backend.t)

    result = autoscan.scan(backend, game.kind, on_item, len(game.items) if total is None else total,
                           autoscan.Options(**kw))
    return result, seen, times, backend


# ---------- 网格版式 ----------

def test_grid_scaling():
    g = grid.Grid((1920, 1080), "weapon")
    assert (g.rows, g.cols) == (5, 8)
    assert g.click_point(0, 0) == (180, 182)  # (118.8 + 122.4 / 2, 121.2 + 151.2 × 0.4)
    assert grid.Grid((2560, 1440), "weapon").click_point(0, 0) == (240, 242)
    assert grid.Grid((3840, 2160), "weapon").click_point(2, 7) == (2410, 1064)  # 1920×1080 下 (1204.8, 532.08) × 2
    a = grid.Grid((1920, 1080), "artifact")
    assert a.rows == 4 and a.click_point(0, 0)[1] > g.click_point(0, 0)[1]  # 圣遗物页上面多一排筛选栏
    assert grid.Grid((3840, 2160)).rect("panel") == tuple(v * 2 for v in ocr.LAYOUT["panel"])
    assert grid.Grid((1280, 720)).scale == pytest.approx(2 / 3)  # 其他 16:9 按比例
    assert all(g.visible(r) for r in range(g.rows)) and not g.visible(g.rows) and not g.visible(-0.5)


@pytest.mark.parametrize("size", [(1920, 1200), (2560, 1080), (1024, 768), (0, 0)])
def test_grid_rejects_other_ratios(size):
    with pytest.raises(grid.UnsupportedResolution, match="16:9|最小化"):
        grid.Grid(size)


def test_grid_draw_for_calibration():
    img = grid.Grid((2560, 1440), "weapon").draw(Image.new("RGB", (2560, 1440)))
    x, y = grid.Grid((2560, 1440), "weapon").click_point(0, 0)
    assert img.getpixel((x, y)) == (255, 0, 0)


# ---------- 逐格点击、翻页、扫满件数 ----------

def test_scan_all_pages_by_count():
    # 45 件 → 6 行；一页点 4 行，再按 GGScanner 的标定一次滚 2 行（146 / 15 × 2 ≈ 19 格），扫满 45 件就停
    game = FakeGame(list(range(45)), "artifact")
    result, seen, _, backend = run(game)
    assert seen == list(range(45)) and result.count == 45 and not result.stopped
    assert "共 45 件" in result.reason
    assert backend.scrolls == [autoscan.scroll_ticks(2, 0)] == [19]


def test_scan_bottom_short_scroll_is_aligned():
    # 武器 48 件 = 6 整行：滚到底时游戏只滚到最后一行停在 y≈803，比要滚的 2 行少了小半行，
    # 要按画面找出网格的实际位置再点（autoscan._align），不然最后两行会点错
    game = FakeGame(list(range(48)), "weapon")
    result, seen, _, _ = run(game)
    assert seen == list(range(48)) and result.count == 48


def test_scan_many_pages_2k():
    # 2K、圣遗物 70 件（9 行，翻两次）：滚轮格数按累计行数折算
    game = FakeGame(list(range(70)), "artifact", size=(2560, 1440))
    result, seen, _, backend = run(game, interval=0)
    assert seen == list(range(70)) and result.count == 70
    assert backend.scrolls == [autoscan.scroll_ticks(4, 0), autoscan.scroll_ticks(1, 4)]


def test_scan_identical_items_and_first_selected():
    # 相邻两件一模一样（面板不变，只有选中框移动）也要算；第一格打开背包时就是选中的
    # 和前一格一模一样的武器不等面板（面板也一模一样），所以只比对面板上的物品，不比对下标
    game = FakeGame([7, 7, 7, 3, 3, 9], "weapon")
    result, seen, _, _ = run(game)
    assert [game.items[i] for i in seen] == [7, 7, 7, 3, 3, 9] and result.count == 6


def test_scan_waits_for_panel_refresh_and_interval():
    game = FakeGame(list(range(10)), "artifact", latency=6)  # 面板要过 6 次截图才刷新
    result, seen, _, backend = run(game, interval=0.5)
    assert seen == list(range(10))  # 每次回调时面板已经是刚点的那件
    times = backend.click_times[1:11]  # 第一次点击是先点第一格拿焦点
    assert all(b - a >= 0.5 - 1e-9 for a, b in zip(times, times[1:]))


def test_scan_stops_on_hotkey_mouse_and_limit():
    # 先点一次第一格拿焦点，之后每格点一次：第 6 次点击是第 5 件，等它刷新时发现按了停止键
    result, seen, _, _ = run(FakeGame(list(range(30))), stop_after=6)
    assert result.stopped and "停止键" in result.reason and seen == [0, 1, 2, 3]
    result, seen, _, _ = run(FakeGame(list(range(30))), move_after=4)
    assert result.stopped and "鼠标" in result.reason and seen == [0, 1]
    result, seen, _, _ = run(FakeGame(list(range(30))), max_items=12)
    assert result.count == 12 and not result.stopped and "上限" in result.reason


def test_scan_count_and_empty_bag():
    game = FakeGame(list(range(5)), "artifact")
    assert autoscan.parse_count("圣遗物 416/2700") == 416 and autoscan.parse_count("圣遗物") is None
    crops = []
    scanner = autoscan.Scanner(FakeBackend(game), "artifact")
    assert scanner.read_count(lambda img: crops.append(img.size) or game.count_text) == 5
    assert crops == [(263, 38)]  # 只截右上角 COUNT 那一块
    result, seen, _, _ = run(game, total=0)
    assert result.count == 0 and seen == [] and "没有东西" in result.reason


# ---------- 录屏 / 连续截图去重 ----------

def frame(i):
    return item_screenshot({"name": f"#{i}", "subs": [f"暴击率+{i}.1%"]})


def test_unique_frames():
    # 两件的星级也不同：没装中文字体的机器（如 CI 的 Linux）上合成图的字是默认的小号字体，只差文字时两帧差别太小，
    # 切换中间的混合帧会被当成噪声
    a, b = frame(1), item_screenshot({"name": "#2", "subs": ["暴击率+2.1%"]}, rarity=4)
    blend = Image.blend(a, b, 0.5)  # 切换动画中间的一帧
    noisy = b.copy()
    noisy.putpixel((1500, 700), (0, 0, 0))  # 一两个像素的噪声不算变化
    seq = [("a1", a), ("a2", a), ("mix", blend), ("b1", b), ("b2", noisy), ("b3", b), ("a3", a), ("a4", a)]
    assert [n for n, _ in ocr.unique(seq, stable=2)] == ["a1", "b1", "a3"]
    # 截图（stable=1）：只去掉相邻重复
    assert [n for n, _ in ocr.unique(seq)] == ["a1", "mix", "b1", "a3"]


def test_scan_video_like_directory_dedups(tmp_path):
    cat = load_catalog()
    for i, img in enumerate([frame(1), frame(1), frame(2)]):
        img.save(tmp_path / f"{i}.png")

    calls = []

    def engine(img, offset=(0, 0)):
        calls.append(1)
        return lines(*WITCH_FLOWER)

    recs = ocr.scan(tmp_path, cat, engine)
    assert len(calls) == 2  # 第二张和第一张一样，不再 OCR
    assert len(recs) == 1  # 识别结果也一样，只留一条


# ---------- 识别质量：星级颜色、逐行重识别 ----------

def test_rarity_by_color():
    for r in (5, 4, 3):
        img = item_screenshot({"name": "x"}, rarity=r)
        assert ocr.rarity_by_color(img) == r
    assert ocr.rarity_by_color(Image.new("RGB", ocr.BASE, (255, 255, 255))) is None


def test_reread_picks_plausible_variant():
    cat = load_catalog()

    class Engine:
        def __init__(self):
            self.recs = 0

        def __call__(self, img, offset=(0, 0)):
            return lines("魔女的炎之花", "生之花", "生命值", "4,780", "·暴击率+7.0%", "·慕击伤害+21.8%",
                         "·攻击力+10.5%", "·元素精通+23")

        def rec(self, img):
            if img.size[0] < 150:  # 等级标签那一小块（其他行都很宽）：原样识别读丢了「+」，预处理后才认对
                self.recs += 1
                return ("20", 0.6) if self.recs == 1 else ("+20", 0.9)
            return "·暴击伤害+21.8%", 0.95

    eng = Engine()
    rec = ocr.recognize(item_screenshot({"name": "x"}), eng, cat)
    assert rec.issues == [] and rec.item.level == 20 and rec.item.substats[1].key == "critDMG_"
    # 假引擎没有 rec 方法时不做重识别；等级没认出来就按主词条值反推（4780 只对得上 5★+20）
    rec = ocr.recognize(item_screenshot({"name": "x"}), lambda img, offset=(0, 0): lines(*WITCH_FLOWER[:4],
                        *WITCH_FLOWER[5:]), cat)
    assert rec.item.level == 20 and rec.issues == []


def test_rarity_hint_cross_check():
    from teyvat_copilot.inventory.parse import parse

    cat = load_catalog()
    assert parse(lines(*WITCH_FLOWER), cat, rarity=4).issues == ["标题底色是 4★，和主词条值反推的 5★ 不一致"]
    texts = list(WITCH_FLOWER)
    texts[3] = "4,123"
    assert "星级按 4★ 处理" in parse(lines(*texts), cat, rarity=4).issues[0]


# ---------- Windows 专属部分 ----------

@pytest.mark.skipif(sys.platform == "win32", reason="只测非 Windows 下的提示")
def test_window_backend_explains_platform():
    with pytest.raises(window.WindowUnavailable, match="只能在 Windows 上"):
        window.WindowsBackend()
    with pytest.raises(window.WindowUnavailable):
        window.find_window()


# ---------- CLI ----------

@pytest.fixture
def profile(store):
    p = store.add_roles("1", [{"game_uid": "100000001"}])[0]
    store.set_current(p)
    return p


def test_cli_autoscan(profile, monkeypatch, capsys, tmp_path):
    cat = load_catalog()
    game = FakeGame(list(range(3)), "artifact")
    monkeypatch.setattr(window, "WindowsBackend", lambda stop_key="esc": FakeBackend(game))
    monkeypatch.setattr(cli, "_ocr_catalog", lambda: cat)
    monkeypatch.setattr(autorun, "read_count", fake_count)
    texts = iter([WITCH_FLOWER, ["魔女长燃之翌", "死之羽", "攻击力", "311", *WITCH_FLOWER[4:9]], ["护摩之杖", "Lv.90/90", "精炼1阶"]])
    monkeypatch.setattr(ocr, "Engine", lambda: lambda img, offset=(0, 0): lines(*next(texts)))

    # 不加 --yes：先打印风险说明，输入 n 取消
    monkeypatch.setattr("builtins.input", lambda prompt="": "n")
    monkeypatch.setattr("sys.argv", ["tc", "inventory", "autoscan", "--kind", "artifact", "--no-nav"])
    with pytest.raises(SystemExit, match="取消"):
        cli.main()
    out = capsys.readouterr().out
    assert "OCR_RESEARCH.md 第 3 节" in out and "Esc" in out and "圣遗物" in out

    dump = tmp_path / "dump"
    monkeypatch.setattr("sys.argv", ["tc", "inventory", "autoscan", "--kind", "artifact", "--no-nav", "--yes",
                                     "--ocr-workers", "1", "--dump", str(dump)])
    cli.main()
    out = capsys.readouterr().out
    assert "扫完了：共 3 件" in out and "圣遗物 1，武器 1，待确认 1 件" in out
    assert len(list(dump.glob("artifact_*.png"))) == 3
    # 只扫了一类：结果另存成 partial，不导入、不动账号背包
    assert "没有导入" in out and not profile.scanned_file.exists()
    inv = json.loads((profile.scanned_file.parent / "inventory.ocr.partial.good.json").read_text(encoding="utf-8"))
    assert len(inv["artifacts"]) == 1 and len(inv["weapons"]) == 1


def test_cli_autoscan_calibrate(profile, monkeypatch, capsys, tmp_path):
    game = FakeGame(list(range(3)), "weapon", size=(2560, 1440))
    monkeypatch.setattr(window, "WindowsBackend", lambda stop_key="esc": FakeBackend(game))
    monkeypatch.setattr("sys.argv", ["tc", "inventory", "autoscan", "--kind", "weapon", "--calibrate",
                                     "--dump", str(tmp_path)])
    cli.main()
    assert "2560×1440" in capsys.readouterr().out
    assert (tmp_path / "calibrate_raw.png").exists() and (tmp_path / "calibrate_weapon_grid.png").exists()
    assert game.selected == 0  # 校准只截图，不点击
