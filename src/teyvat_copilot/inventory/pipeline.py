"""自动扫描的 OCR 流水线：点格子、截图的主线程只管把画面交出去就点下一格，识别在后台线程里做，结果按提交顺序收回来。

为什么这样做（实测见 docs/OCR_RESEARCH.md 4.6 节）：以前每件都是「点击 → 等面板 → 截整屏 → OCR → 下一件」串行，
2K 真实截图上 OCR 一件约 0.95 s，加上等刷新和截整屏约 0.4 s，每件 1.3~1.4 s；GGScanner 把截图交给 OCR 池以后马上点下一格。
- 后台用线程而不是进程：onnxruntime 推理时释放 GIL；进程池实测没有更快（每个进程都要再加载模型和元数据），
  还要把每张图序列化过去；
- 每个线程一个 Engine（RapidOCR 对象不能多线程共用），每个 Engine 限 2 个 onnxruntime 线程：
  一个 Engine 占满全部核心时线程大多在空转，两个 Engine × 2 线程的吞吐量高约 30%，识别结果逐件一致；
- 排队的画面有上限（max_pending），OCR 跟不上时主线程等一会儿再点，不会把内存吃光（2K 一张整屏 11 MB）；
- 结果按提交顺序返回；on_done 也按顺序回调（打印进度用）。
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Any

DEFAULT_WORKERS = 2


class OcrPool:
    """work(engine, payload) → 结果。make_engine() 每个工作线程调一次。"""

    def __init__(self, work: Callable[[Any, Any], Any], make_engine: Callable[[], Any], workers: int = DEFAULT_WORKERS,
                 max_pending: int | None = None, on_done: Callable[[int, Any], None] | None = None):
        self.work, self.make_engine, self.on_done = work, make_engine, on_done
        self.workers = max(1, workers)
        self.ex = ThreadPoolExecutor(self.workers, thread_name_prefix="ocr")
        self.local = threading.local()
        self.slots = threading.Semaphore(max_pending or self.workers * 4)
        self.futures: list[Future] = []
        self.lock = threading.RLock()
        self.reported = 0
        self.busy = 0.0  # 所有工作线程累计识别了多少秒
        self.waited = 0.0  # 主线程因为排队满了等了多少秒
        self.started = time.monotonic()

    def warm_up(self) -> None:
        """先在每个工作线程里把模型加载好（每个 Engine 一两秒），免得扫描开始后卡一下。"""
        barrier = threading.Barrier(self.workers)

        def load():
            self._engine()
            barrier.wait(timeout=60)

        for f in [self.ex.submit(load) for _ in range(self.workers)]:
            f.result()

    def _engine(self):
        if not hasattr(self.local, "engine"):
            self.local.engine = self.make_engine()
        return self.local.engine

    def _run(self, payload):
        t = time.perf_counter()
        try:
            return self.work(self._engine(), payload)
        finally:
            with self.lock:
                self.busy += time.perf_counter() - t
            self.slots.release()

    def submit(self, payload) -> int:
        """交一张画面，返回它的序号。排队满了先等。"""
        t = time.perf_counter()
        self.slots.acquire()
        self.waited += time.perf_counter() - t
        f = self.ex.submit(self._run, payload)
        with self.lock:
            self.futures.append(f)
        f.add_done_callback(lambda _: self._report())
        return len(self.futures) - 1

    def _report(self) -> None:
        """按提交顺序回调 on_done：前面的还没识别完，后面的先等着。"""
        with self.lock:
            while self.reported < len(self.futures) and self.futures[self.reported].done():
                i = self.reported
                self.reported += 1
                if self.on_done is not None:
                    self.on_done(i, self.futures[i].result())

    def done(self) -> list:
        """已经识别完的、序号连续的那一段结果。"""
        out = []
        with self.lock:
            for f in self.futures:
                if not f.done():
                    break
                out.append(f.result())
        return out

    def results(self) -> list:
        """等全部识别完，按提交顺序返回。"""
        out = [f.result() for f in list(self.futures)]
        self._report()
        return out

    def close(self) -> None:
        self.ex.shutdown(wait=True)

    def summary(self) -> str:
        n = max(1, len(self.futures))
        wall = time.monotonic() - self.started
        return (f"OCR {len(self.futures)} 件，{self.workers} 个线程，单件识别平均 {self.busy / n * 1000:.0f} ms，"
                f"吞吐 {wall / n * 1000:.0f} ms/件（含等待），点击线程因 OCR 排队等了 {self.waited:.1f} s")
