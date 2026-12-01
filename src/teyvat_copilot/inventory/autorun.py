"""`tc inventory autoscan` 的一整趟：从大世界开始，背包圣遗物页 → 武器页 → 关背包 → 角色界面 → 回大世界，
结果合并成一份。导航见 navigate.py，逐格点击见 autoscan.py，角色见 character.py，OCR 在后台线程（pipeline.py）。

主线程只做点击、截图和几个像素判断（星级够不够、角色是不是转回来了），画面交给 OCR 线程就继续点下一格；
扫完一类马上导航去下一类，OCR 在后台接着识别，最后等识别全部做完再合并。
导航时认角色名用主线程自己的一个 Engine，不和 OCR 线程抢（GGScanner 也给不同用途分开的 OCR 池，避免互相等）。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import autoscan, character, navigate, ocr
from .autoscan import PAGES, ScanError, Stopped, Timing
from .parse import Recognized
from .pipeline import DEFAULT_WORKERS, OcrPool

KINDS = ("artifact", "weapon", "character")
MIN_RARITY = {"artifact": 4, "weapon": 3}


@dataclass
class AutoOptions:
    nav: bool = True  # 自己打开背包 / 角色界面；False = 用户已经停在要扫的界面上（以前的做法）
    workers: int = DEFAULT_WORKERS  # OCR 线程数
    min_rarity: int | None = None  # None = 按类别默认：圣遗物 4 星、武器 3 星（GGScanner 的默认值，和抓包导入一致）
    max_items: int = 0
    scan: autoscan.Options | None = None
    chars: character.Options | None = None
    dump: Path | None = None


@dataclass
class Outcome:
    recs: list[Recognized]
    reasons: list[str]
    stopped: bool = False
    failed: bool = False  # 导航失败或者画面对不上，提前结束
    complete: set[str] = field(default_factory=set)  # 完整扫完的类别（没有被停止、没有中断、没有 --max-items 截断）


def panel_stars(frame) -> int | None:
    """画面上详情面板的星级（数星星，像素判断，几毫秒）：只把面板那一块缩放到 1920×1080 基准，不缩整张图。"""
    from PIL import Image

    s = frame.size[0] / ocr.BASE[0]
    x0, y0, x1, y1 = autoscan.FRAME
    part = frame.resize((x1 - x0, y1 - y0), Image.Resampling.BILINEAR, box=(x0 * s, y0 * s, x1 * s, y1 * s))
    base = Image.new("RGB", ocr.BASE)
    base.paste(part, (x0, y0))
    return ocr.rarity(base)


def _title(rec: Recognized) -> str:
    it = rec.item
    if it is None:
        return "没认出来"
    if rec.kind == "artifact":
        return f"{it.setKey} {it.slotKey} +{it.level}"
    if rec.kind == "character":
        return f"{it.key} Lv.{it.level} {it.constellation} 命 天赋 {it.talent.auto}/{it.talent.skill}/{it.talent.burst}"
    return f"{it.key} Lv.{it.level}"


def run(backend, kinds: list[str], make_engine: Callable[[], Any], cat=None, ccat=None,
        opts: AutoOptions | None = None, log: Callable[[str], None] = print) -> Outcome:
    """按 kinds 的顺序扫，返回全部识别结果（按扫描顺序）。cat：背包 OCR 的 Catalog；ccat：角色的 CharacterCatalog。"""
    opts = opts or AutoOptions()
    dump = opts.dump
    if dump:
        dump.mkdir(parents=True, exist_ok=True)

    def work(engine, job):
        kind, i, payload = job
        name = f"{kind}_{i + 1:04d}"
        try:
            if kind == "character":
                if dump:
                    for tab, img in payload.items():
                        img.save(dump / f"{name}_{tab}.png")
                return character.recognize(payload, engine, ccat, name)
            if dump:
                payload.save(dump / f"{name}.png")
            return ocr.recognize(payload, engine, cat, name, kind=kind)
        except Exception as e:  # noqa: BLE001 —— 一件认不出来不该让整趟扫描丢掉
            return Recognized(name, kind, issues=[f"识别出错：{type(e).__name__}: {e}"])

    jobs: list[tuple[str, int]] = []  # 每个提交的 (类别, 序号)，和 pool 的结果一一对应

    def progress(n: int, rec: Recognized) -> None:
        kind, i = jobs[n]
        # 锁要等这一页的网格投票，最后才盖上去（apply_grid_marks），这里先不算面板上没认出锁的那条
        review = rec.item is None or any(not x.startswith(ocr.LOCK_ISSUE) for x in rec.issues)
        log(f"  {PAGES[kind]} {i + 1}. {_title(rec)}{'（待确认）' if review else ''}")

    pool = OcrPool(work, make_engine, opts.workers, on_done=progress)
    out = Outcome([], [])
    nav_engine = None
    marks: dict[tuple[str, int], dict] = {}  # (类别, 序号) → 网格小图标投票出来的锁 / 星辉 / 祝圣
    fixed: dict[int, Recognized] = {}  # 第二轮重读过的角色：jobs 里的序号 → 新的识别结果

    def char_name(img) -> str:
        return character.read_name(img, nav_engine, ccat)

    def attributes(img) -> bool:
        return character.is_attributes(img, nav_engine)

    try:
        pool.warm_up()
        # 导航认角色名、读背包件数用主线程自己的 Engine
        nav_engine = make_engine()
        navigator = navigate.Navigator(backend, char_screen=char_name, attributes=attributes, log=log)
        timing = Timing()
        for kind in kinds:
            try:
                if kind == "character":
                    if opts.nav:
                        log("打开角色界面……")
                        navigator.open_characters()
                    res = _scan_characters(backend, pool, jobs, navigator, opts, nav_engine, ccat)
                    if opts.nav and not res.stopped:
                        fixed.update(_rescan_characters(backend, pool, jobs, navigator, opts, nav_engine, ccat, log))
                else:
                    if opts.nav:
                        log(f"打开背包「{PAGES[kind]}」页……")
                        navigator.open_backpack(kind)
                    scanner = autoscan.Scanner(backend, kind, opts.scan)
                    scanner.timing, scanner.mouse, scanner.log = timing, navigator.mouse, log
                    if opts.nav:
                        navigator.scroll_to_top(scanner)
                    total = read_count(scanner, nav_engine, backend)
                    log(f"{PAGES[kind]}共 {total} 件")
                    skipped: list[int] = []
                    res = scanner.run(_on_item(kind, pool, jobs, opts, nav_engine, skipped), total)
                    if skipped:
                        log(f"{PAGES[kind]}：跳过 {len(skipped)} 件低星（--min-rarity）")
                    navigator.mouse = scanner.mouse
                    marks.update({(kind, i): m for i, m in scanner.marks.items()})
                out.reasons.append(f"{PAGES[kind]}：{res.reason}")
                log(f"{PAGES[kind]}：{res.reason}")
                if not res.stopped and not res.reason.startswith("达到上限"):
                    out.complete.add(kind)
                if res.stopped:
                    out.stopped = True
                    break
            except navigate.NavError as e:
                out.failed = True
                out.reasons.append(f"{PAGES[kind]}：导航失败：{e}")
                log(f"导航失败（{PAGES[kind]}）：{e}")
                break
            except ScanError as e:
                out.failed = True
                out.reasons.append(f"{PAGES[kind]}：扫描中断：{e}")
                log(f"扫描中断（{PAGES[kind]}）：{e}")
                break
        if opts.nav and not out.stopped and not out.failed:
            navigator.close()
        if timing.items:
            log(timing.summary())
    except Stopped as e:
        out.stopped = True
        out.reasons.append(f"已停止：{e}")
        log(f"已停止：{e}")
    except navigate.NavError as e:
        out.failed = True
        out.reasons.append(f"导航失败：{e}")
        log(f"导航失败：{e}")
    finally:
        if pool.futures:
            log(f"等 OCR 识别完剩下的 {len(pool.futures) - len(pool.done())} 件……")
        results = pool.results()
        pool.close()
        for n, rec in fixed.items():
            results[n] = rec
        if pool.futures:
            log(pool.summary())
    for (kind, i), rec in zip(jobs, results):
        if (kind, i) in marks:
            ocr.apply_grid_marks(rec, marks[(kind, i)])
    out.recs = _merge(jobs, results)
    return out


def read_count(scanner, engine, backend) -> int:
    """背包右上角的件数（GGScanner 也是先读件数、扫满为止）。读不出来隔 0.4 秒再读一次，还不行就停下。"""
    def rec(img) -> str:
        return engine.rec(img)[0]

    for attempt in range(3):
        n = scanner.read_count(rec)
        if n:
            return n
        backend.sleep(0.4)
    raise ScanError("右上角的件数（如「圣遗物 416/2700」）读不出来，不知道要扫多少件")


def _on_item(kind: str, pool: OcrPool, jobs: list, opts: AutoOptions, engine, skipped: list):
    """低于 --min-rarity 的（数星星，像素判断）不交给 OCR。按 GGScanner 识别线程的规则：低星且等级是最低级
    （圣遗物 +0、武器 Lv.1）才停——背包不管按品质还是按等级排序，后面都只剩低星的最低级；低星但升过级的只跳过、接着扫
    （这个账号的圣遗物页是按等级排序的，第一次遇到 3 星 +8 就停会漏掉后面的 4、5 星）。"""
    lowest = 0 if kind == "artifact" else 1

    def on_item(frame, i: int) -> str | None:
        stars = panel_stars(frame)
        floor = opts.min_rarity or MIN_RARITY.get(kind, 1)
        if stars and stars < floor:
            level = ocr.quick_level(frame, kind, engine)
            if level is not None and level <= lowest:
                return f"第 {i + 1} 件是 {stars} 星、{'+0' if kind == 'artifact' else 'Lv.1'}，后面都是低于 {floor} 星的（--min-rarity）"
            skipped.append(i)
            return None
        jobs.append((kind, i))
        pool.submit((kind, i, frame))
        return None

    return on_item


def _scan_characters(backend, pool: OcrPool, jobs: list, navigator, opts: AutoOptions, engine, ccat):
    start = len(jobs)

    def identify(frames: dict, i: int) -> str | None:
        jobs.append(("character", i))
        pool.submit(("character", i, frames))
        return f"#{i}"  # 不等 OCR：转回第一个角色靠名字区域的画面判断（character.Scanner）

    def repeated() -> str | None:
        """后台认出了第一个角色又出现了，说明已经转了一圈（名字区域画面比对漏掉时的保险）。同 GGScanner 只认第一个角色：
        别的角色重复是截错了（游戏卡顿时截到上一个角色），不能当成转完一圈提前停。"""
        first = None
        for rec in pool.done()[start:]:
            if rec.item is not None:
                if first is None:
                    first = rec.item.key
                elif rec.item.key == first:
                    return f"后台识别又认出了第一个角色 {first}，已经转了一圈"
        return None

    cops = opts.chars or character.Options()
    if opts.max_items:
        cops.max_chars = opts.max_items
    scanner = character.Scanner(backend, cops)
    scanner.mouse = navigator.mouse
    res = scanner.run(identify, repeated, name_ok=lambda img: bool(character.read_name(img, engine, ccat)))
    navigator.mouse = scanner.mouse
    return res


def _rescan_characters(backend, pool: OcrPool, jobs: list, navigator, opts: AutoOptions, engine, ccat,
                       log: Callable[[str], None]) -> dict[int, Recognized]:
    """GGScanner 的第二轮：第一轮扫完后等这些角色识别完，可疑的（character.RESCAN_ISSUES：天赋页上偶尔有一行「Lv.1」被背景里
    飘的光点干扰读成「Lv.T」；游戏卡顿时页签没切过去、截到的还是上一个角色等），按 Esc、再按 C 重新打开角色界面，
    点「下一个」走到它重截三张图；天赋概览还读不出的行点开天赋详情读左上角的等级。
    返回 {jobs 里的序号: 新的识别结果}；重读后认出的角色对不上就不替换。"""
    todo = []  # (角色序号 i, jobs 里的序号, 旧结果)
    seen: set[str] = set()
    for n, (kind, i) in enumerate(jobs):
        if kind != "character":
            continue
        rec = pool.futures[n].result()
        if rec.item is None or rec.item.key in seen:
            continue
        seen.add(rec.item.key)
        if character.needs_rescan(rec):
            todo.append((i, n, rec))
    if not todo:
        return {}
    log(f"第二轮：重读 {len(todo)} 个可疑的角色（{'、'.join(r.item.key for _, _, r in todo)}）")
    navigator.close()
    navigator.open_characters()
    scanner = character.Scanner(backend, opts.chars or character.Options())
    out, at, tab = {}, 0, "attributes"
    for i, n, old in sorted(todo, key=lambda t: t[0]):
        key = old.item.key

        def missing(img, key=key) -> list[str]:
            img = ocr.normalize(img)[0]
            return [slot for slot, (v, _) in character.read_talents(img, engine, key).items() if v is None]

        frames, details, tab = scanner.rescan(i, at, missing, character.talent_rows(key), tab)
        at = i
        if opts.dump:
            for t, img in {**frames, **{f"detail_{k}": v for k, v in details.items()}}.items():
                img.save(opts.dump / f"{old.image}_pass2_{t}.png")
        rec = character.recognize(frames, engine, ccat, old.image, details)
        if rec.item is None or rec.item.key != key:
            log(f"  第二轮 {key}：重读认出的是 {rec.item.key if rec.item else '（没认出来）'}，对不上，保留第一轮的结果")
            continue
        out[n] = rec
        log(f"  第二轮 {_title(rec)}{'（待确认）' if rec.issues else ''}"
            f"{'，点开了天赋详情：' + '、'.join(details) if details else ''}")
    navigator.mouse = scanner.mouse
    return out


def _merge(jobs: list, results: list[Recognized]) -> list[Recognized]:
    """按扫描顺序合并：角色按 key 去重（转回第一个以后多截的几个）。背包每一格都是不同的一件（按件数逐格点的），
    一件不去重——同名同级同精炼的武器、一模一样的低级圣遗物都是真实存在的好几件（ocr.add 的相邻去重是给截图、录屏用的）。"""
    out: list[Recognized] = []
    chars: set[str] = set()
    for (kind, _), rec in zip(jobs, results):
        if kind == "character":
            if rec.item is not None:
                if rec.item.key in chars:
                    continue
                chars.add(rec.item.key)
            out.append(rec)
        else:
            out.append(rec)
    return out
