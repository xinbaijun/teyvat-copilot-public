"""自动扫描的速度实验（不是 pytest 用例）：用合成背包按真实时间跑一遍逐格点击，截图走真的 mss（截桌面同样大小的一块，
耗时和截游戏窗口一样），OCR 用真实的 2K 游戏截图（data/live_test/artifact/*.png，没有就用合成面板）跑真的 RapidOCR。
分别统计每件的点击、等刷新、截图、OCR 和总耗时。只能在 Windows 上跑（要 mss）。

    uv run python tests/autoscan_bench.py -n 64                                   # 改进后（后台 OCR 线程池）
    git show <旧提交>:src/teyvat_copilot/inventory/autoscan.py > /tmp/autoscan_old.py
    uv run python tests/autoscan_bench.py -n 64 --old /tmp/autoscan_old.py       # 改进前（每件串行 OCR）

假背包的面板刷新延迟按时间模拟（--latency，默认 60 ms，约 3~4 帧），每次截图前检查停止键的开销不计。
"""

from __future__ import annotations

import argparse
import glob
import importlib.util
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class RealtimeGame:
    """FakeGame 的面板按真实时间刷新：点击后 latency 秒面板才换。"""

    def __init__(self, n: int, size, latency: float):
        from inventory_synth import FakeGame
        from PIL import Image

        self.g = FakeGame(list(range(n)), "artifact", size, latency=1)
        self.latency, self.switch_at, self.size = latency, None, size
        self.render_time = 0.0
        orig = Image.Image.resize

        def fast(img, sz, resample=None, *a, **k):  # 合成画面放大到 2K 用最近邻，免得假游戏自己的绘制时间算进去
            return orig(img, sz, Image.Resampling.NEAREST, *a, **k)

        self.fast = fast

    def click(self, x, y):
        before = self.g.selected
        self.g.click(x, y)
        self.g.pending = 0  # 不按截图次数刷新，按时间
        if self.g.selected != before:  # 选中框立刻移过去，面板晚 latency 秒才换
            self.pending_shown, self.switch_at = self.g.selected, time.monotonic() + self.latency

    def scroll(self, ticks):
        self.g.scroll(ticks)

    def render(self):
        from PIL import Image

        if self.switch_at is not None and time.monotonic() >= self.switch_at:
            self.g.shown, self.switch_at = self.pending_shown, None
        t = time.perf_counter()
        old = Image.Image.resize
        Image.Image.resize = self.fast
        try:
            img = self.g.render()
        finally:
            Image.Image.resize = old
        self.render_time += time.perf_counter() - t
        return img


class Backend:
    """真实时间、真实 mss 截图（截桌面左上角同样大小的一块）的后端；画面内容来自 RealtimeGame。"""

    def __init__(self, game: RealtimeGame, region: bool):
        import mss

        self.game, self.size = game, game.size
        self.sct = mss.mss()
        self.pos = None
        if region:
            self.grab = self._grab

    def _shot(self, box):
        from PIL import Image

        x0, y0, x1, y1 = box
        s = self.sct.grab({"left": x0, "top": y0, "width": x1 - x0, "height": y1 - y0})
        Image.frombytes("RGB", s.size, s.bgra, "raw", "BGRX")

    def capture(self):
        self._shot((0, 0, *self.size))
        return self.game.render()

    def _grab(self, box):
        self._shot(box)
        return self.game.render().crop(box)

    def move(self, x, y):
        self.pos = (x, y)

    def click(self, x, y):
        self.pos = (x, y)
        time.sleep(0.03)  # window.WindowsBackend.click：移过去等 10 ms、按下等 20 ms
        self.game.click(x, y)

    def scroll(self, x, y, ticks):
        self.pos = (x, y)
        time.sleep(0.01 * abs(ticks))
        self.game.scroll(ticks)

    def cursor(self):
        return self.pos

    def stop_reason(self):
        return None

    def sleep(self, s):
        time.sleep(s)

    def now(self):
        return time.monotonic()


def load_old(path: str):
    spec = importlib.util.spec_from_file_location("teyvat_copilot.inventory.autoscan_old", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("-n", type=int, default=64, help="扫多少件（圣遗物页一页 32 件）")
    ap.add_argument("--size", default="2560x1440")
    ap.add_argument("--latency", type=float, default=0.06, help="面板刷新延迟（秒）")
    ap.add_argument("--old", help="旧的 autoscan.py（改进前：每件串行 OCR，整屏截图）")
    ap.add_argument("--no-ocr", action="store_true", help="只测点击和截图，不跑 OCR")
    ap.add_argument("--shots", default=str(ROOT / "data" / "live_test" / "artifact"),
                    help="真实游戏截图目录（OCR 用；没有就用合成面板）")
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--threads", type=int, default=2)
    args = ap.parse_args()
    sys.path.insert(0, str(ROOT / "tests"))
    sys.path.insert(0, str(ROOT / "src"))
    from PIL import Image
    from test_inventory_ocr import load_catalog

    from teyvat_copilot.inventory import autoscan, ocr
    from teyvat_copilot.inventory.pipeline import OcrPool

    size = tuple(int(v) for v in args.size.split("x"))
    shots = [Image.open(f).convert("RGB") for f in sorted(glob.glob(str(Path(args.shots) / "*.png")))]
    if not shots and not args.no_ocr:
        import random

        from inventory_synth import item_screenshot, random_artifact

        rng = random.Random(1)
        shots = [item_screenshot(random_artifact(load_catalog(), rng)[1]).resize(size) for _ in range(8)]
    cat = load_catalog()
    game = RealtimeGame(args.n + 8, size, args.latency)
    ocr_times: list[float] = []

    if args.old:
        old = load_old(args.old)
        engine = None if args.no_ocr else ocr.Engine()
        if engine:
            ocr.recognize(shots[0], engine, cat)

        def on_item(frame, i):
            if engine:
                t = time.perf_counter()
                ocr.recognize(shots[i % len(shots)], engine, cat)
                ocr_times.append(time.perf_counter() - t)

        backend = Backend(game, region=False)
        start = time.perf_counter()
        res = old.scan(backend, "artifact", on_item, old.Options(max_items=args.n))
        wall = time.perf_counter() - start
        label = "改进前（每件串行：整屏截图轮询 + OCR 在点击线程里）"
        detail = ""
    else:
        pool = None
        if not args.no_ocr:
            pool = OcrPool(lambda eng, img: ocr.recognize(img, eng, cat), lambda: ocr.Engine(threads=args.threads),
                           args.workers)
            pool.warm_up()

        def on_item(frame, i):
            if pool:
                pool.submit(shots[i % len(shots)])

        backend = Backend(game, region=True)
        timing = autoscan.Timing()
        start = time.perf_counter()
        res = autoscan.scan(backend, "artifact", on_item, autoscan.Options(max_items=args.n), timing)
        scan_wall = time.perf_counter() - start
        if pool:
            pool.results()
            pool.close()
        wall = time.perf_counter() - start
        label = f"改进后（只截面板一条轮询 + {args.workers} 个 OCR 线程 × {args.threads} 线程）"
        detail = f"\n  点击线程：{timing.summary()}；点完用了 {scan_wall:.1f} s" + (f"\n  {pool.summary()}" if pool else "")
    n = res.count
    print(f"{label}：{n} 件，{res.reason}")
    print(f"  总耗时 {wall:.1f} s，每件 {wall / n * 1000:.0f} ms（假游戏自己绘制 {game.render_time / n * 1000:.0f} ms/件，"
          f"已含在内）" + (f"；串行 OCR 平均 {sum(ocr_times) / len(ocr_times) * 1000:.0f} ms/件" if ocr_times else "") + detail)
    print(f"  按这个速度 1500 件圣遗物约 {wall / n * 1500 / 60:.1f} 分钟")


if __name__ == "__main__":
    main()
