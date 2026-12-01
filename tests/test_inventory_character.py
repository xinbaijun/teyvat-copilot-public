"""角色页扫描和面板像素判断：用合成截图测定位（名字、等级、天赋、命座）、逐个角色翻页、结束条件，
以及星级（数星星）、祝圣、星辉、武器锁的位置。

假 OCR 引擎不认字：合成截图里每个要识别的区域涂成一种纯色，引擎按裁出来那块的颜色查表给文字。
这样测的是「裁的位置对不对、读出来以后怎么解析」，OCR 本身的识别率见 test_inventory_ocr_images.py。
"""

import json

import pytest

from teyvat_copilot import cli
from teyvat_copilot.inventory import autoscan, character, ocr, window
from teyvat_copilot.inventory.character import CharacterCatalog, base_talents, parse_name, parse_talent
from teyvat_copilot.inventory.parse import CHARACTER_CAPS, level_cap

pytest.importorskip("PIL", reason="合成画面需要 Pillow（dev 依赖或 --extra ocr）")
from PIL import Image, ImageDraw  # noqa: E402

from inventory_synth import FakeGame, item_screenshot  # noqa: E402
from test_inventory_autoscan import FakeBackend  # noqa: E402
from test_inventory_ocr import WITCH_FLOWER, lines, load_catalog  # noqa: E402

CAT = CharacterCatalog({"胡桃": "HuTao", "达达利亚": "Tartaglia", "神里绫华": "KamisatoAyaka", "魈": "Xiao",
                        "行秋": "Xingqiu"},
                       {"HuTao": {3: "skill", 5: "burst"}, "Tartaglia": {3: "skill", 5: "burst"},
                        "KamisatoAyaka": {3: "burst", 5: "skill"}, "Xiao": {3: "skill", 5: "burst"},
                        "Xingqiu": {3: "burst", 5: "skill"}})


# ---------- 文字解析 ----------

def test_parse_name_and_element():
    assert parse_name("火/胡桃", CAT)[:2] == ("HuTao", "Pyro")
    assert parse_name("岩/荧", CAT)[:2] == ("TravelerGeo", "Geo")
    assert parse_name("岩荧", CAT)[0] == "TravelerGeo"  # 分隔符没读出来
    assert parse_name("风｜魈", CAT)[0] == "Xiao"
    assert parse_name("岩/奇偶·男性", CAT)[0] == "ManekinGeo"
    assert parse_name("火/不认识的人", CAT)[0] == ""


def test_parse_level_and_talent():
    assert level_cap("Lv.80/90", CHARACTER_CAPS) == (80, 90)
    assert level_cap("95/100", CHARACTER_CAPS) == (95, 100)
    assert level_cap("80/8O", CHARACTER_CAPS) == (80, 80)
    assert [parse_talent(t) for t in ("Lv.10", "LV 13", "Ly.9", "9", "Lv.20", "")] == [10, 13, 9, 9, None, None]


def test_base_talents_subtracts_constellation_bonus():
    t, issues = base_talents("HuTao", {"auto": 10, "skill": 13, "burst": 12}, 5, CAT)
    assert (t.auto, t.skill, t.burst) == (10, 10, 9) and not issues
    t, _ = base_talents("HuTao", {"auto": 10, "skill": 13, "burst": 9}, 3, CAT)
    assert (t.skill, t.burst) == (10, 9)
    t, _ = base_talents("Tartaglia", {"auto": 11, "skill": 9, "burst": 9}, 0, CAT)
    assert t.auto == 10  # 天生普攻 +1
    t, issues = base_talents("TravelerGeo", {"auto": 1, "skill": 4, "burst": 4}, 6, CAT)
    assert (t.skill, t.burst) == (1, 1) and not issues
    _, issues = base_talents("HuTao", {"auto": 1, "skill": 2, "burst": 1}, 3, CAT)
    assert issues  # 3 命却显示 2 级：读错了


# ---------- 合成截图 ----------

class ColorEngine:
    """按裁出来那块的平均颜色查表给文字的假引擎（只有 rec，和 RapidOCR 的「只识别」一样）。"""

    def __init__(self):
        self.table: dict[tuple, str] = {}
        self.grays: dict[str, int] = {}

    def paint(self, d: ImageDraw.ImageDraw, box, text: str) -> None:
        """左半块涂查表用的颜色（6×6×6 种，相邻颜色每个通道差 35）；右半块按文字涂一种灰度，
        名字区域每个名字一种灰度（相邻两个差 85）：灰度差太小时 ocr.same 会把两个角色的名字区域当成一样
        （真实画面里名字差别很大）。"""
        i = len(self.table)
        color = (40 + i % 6 * 35, 40 + i // 6 % 6 * 35, 40 + i // 36 % 6 * 35)
        self.table[color] = text
        gray = self.grays.setdefault(text, len(self.grays) % 4 * 85) if box == character.LAYOUT["name"] else 128
        mid = (box[0] + box[2]) // 2
        d.rectangle((box[0], box[1], mid - 1, box[3] - 1), fill=color)
        d.rectangle((mid, box[1], box[2] - 1, box[3] - 1), fill=(gray, gray, gray))

    def rec(self, img):
        img = img.convert("RGB")
        a = img.crop((0, 0, img.size[0] // 2 - 1, img.size[1])).resize((1, 1), Image.Resampling.BOX).getpixel((0, 0))
        best = min(self.table, key=lambda c: sum(abs(x - y) for x, y in zip(c, a)), default=None)
        if best is None or sum(abs(x - y) for x, y in zip(best, a)) > 6:
            return "", 0.0
        return self.table[best], 0.99

    def __call__(self, img, offset=(0, 0)):
        return []


def draw_constellation(d: ImageDraw.ImageDraw, n: int, broken: int | None = None) -> None:
    for i, (x, y) in enumerate(character.CONSTELLATION_NODES):
        on = i < n or i == broken
        r0, r1 = character.RING
        d.ellipse((x - r1 - 2, y - r1 - 2, x + r1 + 2, y + r1 + 2), fill=(230, 220, 190) if on else (50, 52, 60))
        d.ellipse((x - r0 + 4, y - r0 + 4, x + r0 - 4, y + r0 - 4), fill=(120, 120, 130))  # 中心：技能图 / 锁


def character_frames(engine: ColorEngine, title: str, level: str, talents: tuple[str, str, str], cons: int,
                     size=(1920, 1080), four=False, broken=None) -> dict:
    frames = {}
    for tab in ("attributes", "constellation", "talents"):
        img = Image.new("RGB", ocr.BASE, (30, 32, 40))
        d = ImageDraw.Draw(img)
        engine.paint(d, character.LAYOUT["name"], title)
        if tab == "attributes":
            engine.paint(d, character.LAYOUT["level"], level)
        elif tab == "constellation":
            draw_constellation(d, cons, broken)
        else:
            rows = ("auto", "skill", "burst_row4" if four else "burst")
            for box, text in zip(rows, talents):
                engine.paint(d, character.LAYOUT[box], text)
        frames[tab] = img.resize(size, Image.Resampling.NEAREST) if size != ocr.BASE else img
    return frames


def test_constellation_from_pixels():
    for n in range(7):
        img = Image.new("RGB", ocr.BASE, (30, 32, 40))
        draw_constellation(ImageDraw.Draw(img), n)
        assert character.constellation(img) == (n, True)
    img = Image.new("RGB", ocr.BASE, (30, 32, 40))
    draw_constellation(ImageDraw.Draw(img), 2, broken=4)
    assert character.constellation(img) == (2, False)


@pytest.mark.parametrize("size", [(1920, 1080), (2560, 1440), (1280, 720)])
def test_recognize_character(size):
    eng = ColorEngine()
    frames = character_frames(eng, "火/胡桃", "90/90", ("Lv.10", "Lv.13", "Lv.12"), 5, size)
    rec = character.recognize(frames, eng, CAT, "c1")
    c = rec.item
    assert rec.issues == [] and rec.kind == "character"
    assert (c.key, c.level, c.ascension, c.constellation) == ("HuTao", 90, 6, 5)
    assert (c.talent.auto, c.talent.skill, c.talent.burst) == (10, 10, 9) and c.element is None


def test_recognize_traveler_ayaka_and_issues():
    eng = ColorEngine()
    rec = character.recognize(character_frames(eng, "岩/荧", "50/50", ("Lv.1", "Lv.1", "Lv.1"), 6), eng, CAT)
    assert (rec.item.key, rec.item.element, rec.item.ascension, rec.item.constellation) == ("TravelerGeo", "Geo", 2, 6)
    # 绫华：元素爆发在第 4 行；1 命
    rec = character.recognize(character_frames(eng, "冰/神里绫华", "80/90", ("Lv.9", "Lv.9", "Lv.8"), 1, four=True),
                              eng, CAT)
    assert rec.item.talent.burst == 8 and rec.item.ascension == 6 and not rec.issues
    # 命座亮暗断开、天赋超过突破上限：进待确认
    rec = character.recognize(character_frames(eng, "风/魈", "40/40", ("Lv.6", "Lv.1", "Lv.1"), 1, broken=3), eng, CAT)
    assert rec.needs_review and len(rec.issues) == 2


class FakeCharacterScreen:
    """角色界面：chars 依次排开，点「下一个」过 latency 次截图名字才换；点页签切页签。"""

    def __init__(self, chars: list[tuple], size=(1920, 1080), latency=2, details: dict | None = None):
        """details：{(第几个角色, 天赋第几行): 详情左上角的文字}，天赋页上点那一行打开详情，Esc 关掉。"""
        self.engine = ColorEngine()
        self.frames = [character_frames(self.engine, *c) for c in chars]
        self.details = {}
        for k, text in (details or {}).items():
            img = Image.new("RGB", ocr.BASE, (30, 32, 40))
            self.engine.paint(ImageDraw.Draw(img), character.DETAIL_LEVEL, text)
            self.details[k] = img
        self.size, self.latency = size, latency
        self.idx, self.shown, self.pending, self.tab = 0, 0, 0, "attributes"
        self.tab_clicks, self.detail = 0, None

    def key(self, name):
        if name == "esc":
            self.detail = None

    def click(self, x, y):
        bx, by = x * ocr.BASE[0] / self.size[0], y * ocr.BASE[0] / self.size[0]
        tx, ty0, dy = character.TALENT_CLICK
        if self.tab == "talents" and abs(bx - tx) < 10 and (by - ty0) % dy < 10:
            self.detail = (self.shown, round((by - ty0) / dy))
            return
        for tab, (tx, ty) in character.TABS.items():
            if abs(bx - tx) < 10 and abs(by - ty) < 10:
                self.tab, self.tab_clicks = tab, self.tab_clicks + 1
        nx, ny = character.NEXT
        if abs(bx - nx) < 10 and abs(by - ny) < 10:
            self.idx, self.pending = (self.idx + 1) % len(self.frames), self.latency

    def scroll(self, ticks):
        pass

    def render(self):
        if self.pending:
            self.pending -= 1
            if not self.pending:
                self.shown = self.idx
        img = self.details.get(self.detail) or self.frames[self.shown][self.tab]
        return img.resize(self.size, Image.Resampling.NEAREST) if self.size != img.size else img


CHARS = [("火/胡桃", "90/90", ("Lv.10", "Lv.13", "Lv.12"), 5), ("水/行秋", "80/90", ("Lv.6", "Lv.9", "Lv.12"), 6),
         ("风/魈", "90/90", ("Lv.10", "Lv.8", "Lv.8"), 0)]


@pytest.mark.parametrize("size", [(1920, 1080), (2560, 1440)])
def test_scan_characters_until_back_to_first(size):
    screen = FakeCharacterScreen(CHARS, size)
    backend = FakeBackend(screen)
    seen = []

    def identify(frames, i):
        assert set(frames) == {"attributes", "constellation", "talents"}
        rec = character.recognize(frames, screen.engine, CAT, f"c{i}")
        seen.append(rec.item)
        return rec.item.key

    res = character.scan(backend, identify, character.Options(tab_delay=0.01))
    assert res.count == 3 and "转回了第一个" in res.reason
    assert [(c.key, c.constellation, c.talent.burst) for c in seen[:3]] == [("HuTao", 5, 9), ("Xingqiu", 6, 9),
                                                                          ("Xiao", 0, 8)]
    # 页签一正一反交替：每个角色只点两次页签（第 4 次截到胡桃时就停了）
    assert screen.tab_clicks == 2 * 4


def test_rescan_reads_talent_detail():
    # GGScanner 的第二轮：重新打开角色界面后点「下一个」走到第 2 个角色，重截三张；天赋概览上战技那行读不出来
    # （真机上是背景光点把「Lv.1」读成「Lv.T」），点开战技详情读左上角的等级，再按 Esc 退回
    chars = [CHARS[0], ("水/行秋", "80/90", ("Lv.6", "Lv.T", "Lv.12"), 6), CHARS[2]]
    screen = FakeCharacterScreen(chars, details={(1, 1): "Lv.9"})
    scanner = character.Scanner(FakeBackend(screen), character.Options(tab_delay=0.01))
    rec = character.recognize(character_frames(screen.engine, *chars[1]), screen.engine, CAT)
    assert any(character.TALENT_MISSING in x for x in rec.issues)

    def missing(img):
        img = ocr.normalize(img)[0]
        return [k for k, (v, _) in character.read_talents(img, screen.engine, "Xingqiu").items() if v is None]

    frames, details, tab = scanner.rescan(1, 0, missing, character.talent_rows("Xingqiu"))
    assert set(frames) == {"attributes", "talents", "constellation"} and set(details) == {"skill"}
    assert tab == "constellation" and screen.detail is None and screen.shown == 1
    rec = character.recognize(frames, screen.engine, CAT, "c2", details)
    assert rec.issues == [] and (rec.item.key, rec.item.talent.skill) == ("Xingqiu", 6)  # 9 − 5 命的 +3


def test_scan_characters_stops():
    screen = FakeCharacterScreen(CHARS)
    res = character.scan(FakeBackend(screen), lambda frames, i: None, character.Options(tab_delay=0.01, max_misses=2))
    assert res.count == 0 and "连续 2 个" in res.reason
    res = character.scan(FakeBackend(FakeCharacterScreen(CHARS[:1])), lambda frames, i: "HuTao")
    assert res.count == 1 and "角色没变" in res.reason
    res = character.scan(FakeBackend(FakeCharacterScreen(CHARS), stop_after=3), lambda frames, i: f"x{i}")
    assert res.stopped
    with pytest.raises(ValueError):
        character.Scanner(FakeBackend(FakeCharacterScreen(CHARS, size=(1920, 1200))))


@pytest.fixture
def profile(store):
    p = store.add_roles("1", [{"game_uid": "100000001"}])[0]
    store.set_current(p)
    return p


def test_cli_autoscan_characters(profile, monkeypatch, capsys, tmp_path):
    screen = FakeCharacterScreen(CHARS)
    monkeypatch.setattr(window, "WindowsBackend", lambda stop_key="esc": FakeBackend(screen))
    monkeypatch.setattr(ocr, "Engine", lambda: screen.engine)
    monkeypatch.setattr(cli, "_character_catalog", lambda: CAT)
    monkeypatch.setattr("sys.argv", ["tc", "inventory", "autoscan", "--kind", "character", "--no-nav", "--yes",
                                     "--dump", str(tmp_path)])
    cli.main()
    out = capsys.readouterr().out
    assert "按 C 打开角色界面" in out and "转回了第一个" in out and "角色 3，" in out
    # 只扫了角色：结果另存成 partial，不导入、不动账号背包
    assert "没有导入" in out and not profile.scanned_file.exists()
    inv = json.loads((profile.scanned_file.parent / "inventory.ocr.partial.good.json").read_text(encoding="utf-8"))
    assert [c["key"] for c in inv["characters"]] == ["HuTao", "Xingqiu", "Xiao"]
    assert len(list(tmp_path.glob("character_0001_*.png"))) == 3


def test_cli_autoscan_character_calibrate(profile, monkeypatch, capsys, tmp_path):
    screen = FakeCharacterScreen(CHARS, size=(2560, 1440))
    monkeypatch.setattr(window, "WindowsBackend", lambda stop_key="esc": FakeBackend(screen))
    monkeypatch.setattr("sys.argv", ["tc", "inventory", "autoscan", "--kind", "character", "--calibrate",
                                     "--dump", str(tmp_path)])
    cli.main()
    assert "2560×1440" in capsys.readouterr().out
    assert (tmp_path / "calibrate_character_grid.png").exists() and screen.tab_clicks == 0


# ---------- 详情面板的像素：星级、祝圣、星辉、锁 ----------

def test_rarity_by_stars():
    for r in range(1, 6):
        img = item_screenshot({"name": "x"}, rarity=r)
        assert ocr.rarity_by_stars(img) == r
        assert ocr.rarity(img) == r
    assert ocr.rarity_by_stars(Image.new("RGB", ocr.BASE, (40, 44, 56))) is None


def test_artifact_marks_and_weapon_lock():
    eng = lambda img, offset=(0, 0): lines(*WITCH_FLOWER)  # noqa: E731
    cat = load_catalog()
    # 星辉标记：一定也是锁着的
    rec = ocr.recognize(item_screenshot({"name": "x", "astral": True}), eng, cat)
    assert rec.item.astralMark and rec.item.lock and not rec.item.elixirCrafted and rec.stars == 5
    # 祝圣：横幅把锁往下推 40 像素
    img = item_screenshot({"name": "x"})
    d = ImageDraw.Draw(img)
    d.rectangle((1330, 413, 1780, 436), fill=(220, 192, 255))
    x0, y0, x1, y1 = ocr.LAYOUT["lock"]
    d.rectangle((x0, y0 + 40, x1, y1 + 40), fill=(70, 80, 100))
    rec = ocr.recognize(img, eng, cat)
    assert rec.item.elixirCrafted and rec.item.lock and not rec.item.astralMark
    # 武器的锁在星辉的位置；圣遗物锁的位置暗了不算
    weng = lambda img, offset=(0, 0): lines("护摩之杖", "Lv.90/90", "精炼1阶")  # noqa: E731
    rec = ocr.recognize(item_screenshot({"name": "x", "weapon_lines": ["Lv.90/90"]}, locked=True), weng, cat)
    assert rec.kind == "weapon" and rec.item.lock
    rec = ocr.recognize(item_screenshot({"name": "x"}, locked=True), weng, cat)
    assert rec.item.lock is False


def test_autoscan_on_item_can_stop():
    game = FakeGame(list(range(20)), "weapon")
    res = autoscan.scan(FakeBackend(game), "weapon", lambda frame, i: "低星" if i == 4 else None, len(game.items))
    assert res.count == 5 and res.reason == "扫完了：低星"
