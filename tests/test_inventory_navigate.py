"""自动导航（大世界 → 背包页签 → 拉到顶 → 关背包 → 角色界面）、OCR 流水线和一条龙扫描。

取色阈值先在真实截图上核对（tests/fixtures/nav：2560×1440 的背包顶栏和大世界派蒙图标，从用户的实测截图裁出来，
不含 UID）；流程用合成的 FakeWorld（inventory_synth.py）+ 假时钟测，不碰真的游戏。
"""

import json
import threading
import time
from pathlib import Path

import pytest

from teyvat_copilot import cli
from teyvat_copilot.inventory import autorun, autoscan, navigate, ocr, window
from teyvat_copilot.inventory.pipeline import OcrPool

pytest.importorskip("PIL", reason="合成画面需要 Pillow（dev 依赖或 --extra ocr）")
from PIL import Image  # noqa: E402

from inventory_synth import FakeWorld, _color  # noqa: E402
from test_inventory_autoscan import FakeBackend, fake_count  # noqa: E402
from test_inventory_character import CAT, CHARS, ColorEngine, FakeCharacterScreen  # noqa: E402
from test_inventory_ocr import WITCH_FLOWER, lines, load_catalog  # noqa: E402


@pytest.fixture(autouse=True)
def _count(monkeypatch):
    """假 OCR 引擎读不了背包右上角的件数，直接给当前页签的件数。"""
    monkeypatch.setattr(autorun, "read_count", fake_count)

FIX = Path(__file__).parent / "fixtures" / "nav"


def real(name: str):
    """把裁下来的真实截图贴回 2560×1440 的画布（其余部分涂成中灰）。"""
    img = Image.new("RGB", (2560, 1440), (120, 120, 120))
    part = Image.open(FIX / name).convert("RGB")
    if name.startswith("paimon"):
        img.paste(part, (40, 27))  # 裁的是 1920×1080 下 (30, 20) 起的一块，×4/3
    else:
        img.paste(part, (0, 0))
    return img


# ---------- 取色：真实截图 ----------

@pytest.mark.skipif(not (FIX / "paimon_2560.png").exists(),
                    reason="本机没有真实截图（tests/fixtures/nav/ 是个人截图，不进仓库）")
def test_probe_on_real_screenshots():
    p = navigate.probe(real("topbar_artifact_2560.jpg"))
    assert p.backpack and not p.world and p.tab == "artifact" and p.five_star < navigate.FIVE_STAR_ON
    p = navigate.probe(real("topbar_weapon_2560.jpg"))
    assert p.backpack and p.tab == "weapon"
    p = navigate.probe(real("paimon_2560.png"))
    assert p.world and not p.backpack and p.tab is None


# ---------- 取色：合成画面 ----------

@pytest.mark.parametrize("size", [(1920, 1080), (2560, 1440), (1280, 720)])
def test_probe_on_fake_world(size):
    w = FakeWorld(list(range(5)), list(range(5)), size=size, start="backpack", tab="artifact", five_star=True)
    p = navigate.probe(w.render())
    assert p.tab == "artifact" and p.five_star > navigate.FIVE_STAR_ON
    w.tab = "weapon"
    w._sync()
    assert navigate.probe(w.render()).tab == "weapon"
    w.state = "world"
    assert navigate.probe(w.render()).world
    img = navigate.draw(w.render())
    assert img.size == size


# ---------- 导航 ----------

def test_open_backpack_switch_tab_filter_and_top():
    w = FakeWorld(list(range(70)), list(range(20)), size=(2560, 1440), five_star=True)
    w.bags["artifact"].offset = 4.5  # 上次停在中间
    b = FakeBackend(w)
    nav = navigate.Navigator(b, log=lambda s: None)
    nav.open_backpack("artifact")
    assert w.state == "backpack" and w.tab == "artifact" and not w.five_star and b.keys == ["b"]
    scanner = autoscan.Scanner(b, "artifact")
    nav.scroll_to_top(scanner)
    assert w.bags["artifact"].offset == 0
    nav.open_backpack("weapon")  # 已经在背包里：只切页签
    assert w.tab == "weapon" and b.keys == ["b"]
    nav.close()
    assert w.state == "world" and b.keys == ["b", "esc"]


def test_navigation_failures_are_explained():
    class NoBag(FakeWorld):
        def key(self, name):  # B 键没反应（比如改了键位）
            self.keys.append(name)

    with pytest.raises(navigate.NavError, match="按 B 后"):
        navigate.Navigator(FakeBackend(NoBag([1], [1]))).open_backpack("artifact")

    class StuckTab(FakeWorld):
        def click(self, x, y):  # 页签点不动
            pass

    with pytest.raises(navigate.NavError, match="页签"):
        navigate.Navigator(FakeBackend(StuckTab([1], [1], start="backpack"))).open_backpack("artifact")

    class Menu(FakeWorld):  # 停在别的菜单里，Esc 也回不去
        def render(self):
            return Image.new("RGB", self.size, (30, 30, 30))

    with pytest.raises(navigate.NavError, match="Esc"):
        navigate.Navigator(FakeBackend(Menu([1], [1]))).open_backpack("weapon")


def test_navigation_respects_stop_conditions():
    w = FakeWorld([1], [1])
    with pytest.raises(autoscan.Stopped, match="停止键"):
        navigate.Navigator(FakeBackend(w, stop_after=0)).open_backpack("weapon")
    # 点了页签以后用户动了鼠标
    w = FakeWorld([1], [1], start="backpack", tab="weapon")
    with pytest.raises(autoscan.Stopped, match="鼠标"):
        navigate.Navigator(FakeBackend(w, move_after=1)).open_backpack("artifact")


def test_game_moving_cursor_on_ui_switch_is_not_a_stop():
    """实测：在背包里点过页签后按 Esc 回大世界，游戏把光标锁到画面中央，不能当成用户动了鼠标。"""

    class Recenter(FakeBackend):
        def key(self, name):
            super().key(name)
            self.pos = (self.size[0] // 2, self.size[1] // 2)

    w = FakeWorld([1], [1], tab="artifact")
    b = Recenter(w)
    nav = navigate.Navigator(b)
    nav.open_backpack("weapon")  # 从圣遗物页点到武器页：记下了光标位置
    assert b.clicks
    nav.close()  # Esc：游戏把光标挪走
    assert w.state == "world" and b.keys == ["b", "esc"]


def test_open_characters():
    screen = FakeCharacterScreen(CHARS)
    screen.tab = "talents"  # 上次停在天赋页
    w = FakeWorld([1], [1], chars=screen)
    b = FakeBackend(w)
    from teyvat_copilot.inventory import character

    nav = navigate.Navigator(b, char_screen=lambda f: character.read_name(f, screen.engine, CAT),
                             attributes=lambda f: character.is_attributes(f, screen.engine))
    nav.open_characters()
    assert w.state == "character" and screen.tab == "attributes" and b.keys == ["c"]
    nav.close()
    assert w.state == "world"


# ---------- OCR 流水线 ----------

def test_ocr_pool_keeps_order_and_bounds_queue():
    done, active, peak = [], [0], [0]
    lock = threading.Lock()

    def work(engine, x):
        with lock:
            active[0] += 1
            peak[0] = max(peak[0], active[0])
        time.sleep(0.02 * (x % 3))  # 后交的可能先做完
        with lock:
            active[0] -= 1
        return x * 10, engine

    pool = OcrPool(work, lambda: object(), workers=3, max_pending=4, on_done=lambda i, r: done.append(i))
    pool.warm_up()
    for x in range(20):
        pool.submit(x)
    res = pool.results()
    pool.close()
    assert [r[0] for r in res] == [x * 10 for x in range(20)] and done == list(range(20))
    assert len({id(r[1]) for r in res}) == 3  # 每个线程一个引擎
    assert peak[0] <= 3


# ---------- 一条龙 ----------

class PanelEngine:
    """背包面板：按标题区颜色认出是哪一件（FakeGame 每件一种颜色），圣遗物按编号换装备者（每件都不一样），
    武器给一把护摩之杖；rec 交给 ColorEngine（角色界面）。"""

    def __init__(self, colors: ColorEngine, items: dict):
        self.colors, self.items = colors, items

    def __call__(self, img, offset=(0, 0)):
        if offset == (0, 0):
            return []
        px = img.convert("RGB").getpixel((400, 30))
        i = min(self.items, key=lambda c: sum(abs(a - b) for a, b in zip(c, px)))
        kind, n = self.items[i]
        if kind == "weapon":
            return lines("护摩之杖", f"Lv.{81 + n}/90", "精炼1阶")
        return lines(*WITCH_FLOWER[:-1], ["胡桃已装备", "行秋已装备", ""][n % 3])

    def rec(self, img):
        return self.colors.rec(img)


def world_for_run(artifacts=6, weapons=4, size=(1920, 1080)):
    screen = FakeCharacterScreen(CHARS, size=size)
    w = FakeWorld(list(range(artifacts)), list(range(100, 100 + weapons)), chars=screen, size=size, five_star=True)
    items = {_color(i): ("artifact", i) for i in range(artifacts)}
    items |= {_color(i): ("weapon", i - 100) for i in range(100, 100 + weapons)}
    return w, screen, PanelEngine(screen.engine, items)


def test_autorun_all_kinds_from_world(monkeypatch):
    # 假面板的标题色是按编号随机取的，数星星会把个别几件数成低星；这里只测导航和合并，星级都当 5 星
    monkeypatch.setattr(autorun, "panel_stars", lambda frame: 5)
    w, screen, eng = world_for_run()
    b = FakeBackend(w)
    logs = []
    out = autorun.run(b, list(autorun.KINDS), lambda: eng, load_catalog(), CAT,
                      autorun.AutoOptions(workers=2), log=logs.append)
    assert not out.stopped and not out.failed, logs
    kinds = [r.kind for r in out.recs]
    assert kinds == ["artifact"] * 6 + ["weapon"] * 4 + ["character"] * 3
    assert [r.item.level for r in out.recs if r.kind == "weapon"] == [81, 82, 83, 84]
    assert [r.item.key for r in out.recs if r.kind == "character"] == ["HuTao", "Xingqiu", "Xiao"]
    assert b.keys == ["b", "esc", "c", "esc"] and w.state == "world"
    assert any("每件平均" in s for s in logs) and any("OCR" in s for s in logs)


def test_autorun_stops_and_keeps_results():
    w, screen, eng = world_for_run(artifacts=30)
    b = FakeBackend(w, stop_after=12)  # 点到第 12 下（2 下导航 + 10 件）按了停止键
    out = autorun.run(b, list(autorun.KINDS), lambda: eng, load_catalog(), CAT, autorun.AutoOptions(workers=1),
                      log=lambda s: None)
    assert out.stopped and 0 < len(out.recs) < 30 and all(r.kind == "artifact" for r in out.recs)
    assert "c" not in b.keys  # 停了就不再往下导航


@pytest.mark.parametrize("size", [(1920, 1080), (2560, 1440)])
def test_panel_stars(size):
    from inventory_synth import item_screenshot

    for r in range(1, 6):
        img = item_screenshot({"name": "x"}, rarity=r)
        assert autorun.panel_stars(img.resize(size)) == r


def test_autorun_min_rarity_by_pixels(monkeypatch):
    # GGScanner 识别线程的规则：低星但升过级的只跳过、接着扫；低星而且是最低级（武器 Lv.1）才停
    monkeypatch.setattr(autorun, "panel_stars", lambda frame: 3)  # 每件都数出 3 星
    w, screen, eng = world_for_run()
    logs = []
    out = autorun.run(FakeBackend(w), ["weapon"], lambda: eng, load_catalog(), CAT,
                      autorun.AutoOptions(min_rarity=4), log=logs.append)
    assert out.recs == [] and "共 4 件" in out.reasons[0] and any("跳过 4 件低星" in s for s in logs)
    monkeypatch.setattr(ocr, "quick_level", lambda frame, kind, engine: 1)
    w, screen, eng = world_for_run()
    out = autorun.run(FakeBackend(w), ["weapon"], lambda: eng, load_catalog(), CAT,
                      autorun.AutoOptions(min_rarity=4), log=lambda s: None)
    assert out.recs == [] and "低于 4 星" in out.reasons[0] and "第 1 件" in out.reasons[0]


@pytest.fixture
def profile(store):
    p = store.add_roles("1", [{"game_uid": "100000001"}])[0]
    store.set_current(p)
    return p


def test_cli_autoscan_all(profile, monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(autorun, "panel_stars", lambda frame: 5)  # 同 test_autorun_all_kinds_from_world
    w, screen, eng = world_for_run(size=(2560, 1440))
    monkeypatch.setattr(window, "WindowsBackend", lambda stop_key="esc": FakeBackend(w))
    monkeypatch.setattr(ocr, "Engine", lambda: eng)
    monkeypatch.setattr(cli, "_ocr_catalog", load_catalog)
    monkeypatch.setattr(cli, "_character_catalog", lambda: CAT)
    monkeypatch.setattr("sys.argv", ["tc", "inventory", "autoscan", "--yes", "--dump", str(tmp_path)])
    cli.main()
    out = capsys.readouterr().out
    assert "停在大世界" in out and "角色 3，" in out and "武器 4" in out
    inv = json.loads(profile.scanned_file.read_text(encoding="utf-8"))
    assert len(inv["characters"]) == 3 and len(inv["weapons"]) == 4 and len(inv["artifacts"]) >= 1
    assert len(list(tmp_path.glob("artifact_*.png"))) == 6 and len(list(tmp_path.glob("character_0001_*.png"))) == 3


def test_cli_check_nav_and_calibrate(profile, monkeypatch, capsys, tmp_path):
    w, screen, eng = world_for_run()
    monkeypatch.setattr(window, "WindowsBackend", lambda stop_key="esc": FakeBackend(w))
    monkeypatch.setattr(ocr, "Engine", lambda: eng)
    monkeypatch.setattr(cli, "_character_catalog", lambda: CAT)
    monkeypatch.setattr("sys.argv", ["tc", "inventory", "autoscan", "--check-nav", "--yes", "--dump", str(tmp_path)])
    cli.main()
    out = capsys.readouterr().out
    assert "导航检查通过" in out and w.state == "world"
    assert len(list(tmp_path.glob("*.png"))) == 7  # 大世界、两个页签各两张、角色、回大世界
    assert all(not bag.pending for bag in w.bags.values())  # 没点任何物品
    assert w.bags["artifact"].selected == 0 and w.bags["weapon"].selected == 0

    w.state, w.tab = "backpack", "artifact"
    w._sync()
    monkeypatch.setattr("sys.argv", ["tc", "inventory", "autoscan", "--calibrate", "--dump", str(tmp_path)])
    cli.main()
    out = capsys.readouterr().out
    assert "背包「圣遗物」页" in out and (tmp_path / "calibrate_nav.png").exists()


def test_cli_check_nav_failure(profile, monkeypatch, capsys, tmp_path):
    w = FakeWorld([1], [1], start="world")
    w.key = lambda name: None  # 按键发不进去（比如不是管理员终端）
    monkeypatch.setattr(window, "WindowsBackend", lambda stop_key="esc": FakeBackend(w))
    monkeypatch.setattr("sys.argv", ["tc", "inventory", "autoscan", "--kind", "weapon", "--check-nav", "--yes",
                                     "--dump", str(tmp_path)])
    with pytest.raises(SystemExit, match="卡住时的截图"):
        cli.main()
    assert "按 B 后" in capsys.readouterr().out


def test_character_screen_is_not_world():
    """实测：角色界面左上角的元素图标让派蒙亮点数到 4/5，但右上角有关闭按钮，不能算大世界。"""
    char_screen = navigate.Probe(paimon=4, close=181, close_center=66, tabs={"weapon": 60, "artifact": 96}, five_star=40)
    assert not char_screen.world
    world = navigate.Probe(paimon=5, close=129, close_center=205, tabs={"weapon": 81, "artifact": 38}, five_star=108)
    assert world.world and not world.backpack
