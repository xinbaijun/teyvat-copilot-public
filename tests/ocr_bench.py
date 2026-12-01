"""背包 OCR 的对比实验（合成图）：随机生成合法的圣遗物和武器，画成详情面板，按不同分辨率、模糊、噪声、JPEG 压缩退化后
跑完整流程，分别统计「整件全对且无 issue」「进待确认」「错了但没被标出」。不是 pytest 用例（文件名不以 test_ 开头）。

    uv sync --extra ocr
    uv run python tests/ocr_bench.py -n 100                       # 改进后，以及只换成二值化预处理的对照
    git archive --output=/tmp/old.tar <旧提交> src && tar -xf /tmp/old.tar -C /tmp/old
    uv run python tests/ocr_bench.py -n 100 --mode legacy --legacy-src /tmp/old/src   # 改进前的代码

「全对」按 correct()：副词条求解器填的 totalRolls 要等于生成时的真实强化次数，initialValue 填了的要等于真实初始档位。
合成图用系统黑体、纯色背景，数字只说明预处理有没有用，不代表真实界面的识别率（见 docs/OCR_RESEARCH.md）。
"""

from __future__ import annotations

import argparse
import random
import sys
import time
from pathlib import Path

# (名字, 分辨率, 高斯模糊半径, 噪声标准差, JPEG 质量)
CONDITIONS = [
    ("1080p 轻度", (1920, 1080), 0.6, 0, 70),
    ("1080p 模糊+噪声", (1920, 1080), 1.2, 8, 60),
    ("2K 模糊+噪声", (2560, 1440), 1.5, 8, 60),
    ("4K 模糊+噪声", (3840, 2160), 2.5, 8, 60),
    ("900p 模糊+噪声", (1600, 900), 1.0, 8, 60),
    ("720p 模糊+噪声", (1280, 720), 0.8, 8, 60),
]
MODES = {"legacy": "改进前（旧代码）", "enhanced": "改进后", "binarize": "改进后但只用二值化重识别"}


def correct(got, want, initial: dict | None = None) -> bool:
    """识别结果和期望一致。副词条求解器填的字段单独核对：totalRolls 必须等于真实的强化次数（求解器没解出来、
    留空也算错）；initialValue 只在填了的时候核对，必须是真实初始档位的某个显示值（求解器只填能唯一确定的，
    没填不算错）。旧代码没有这两个字段（legacy 模式），按没填处理。"""
    from teyvat_copilot.inventory.parse import display

    if got is None or type(got) is not type(want):
        return False
    if not hasattr(want, "substats"):  # 武器
        return got == want
    if len(got.substats) != len(want.substats):
        return False
    for g, w in zip(got.substats, want.substats):
        if (g.key, g.value) != (w.key, w.value):
            return False
        if getattr(g, "initialValue", None) is not None and (
                initial is None or g.key not in initial
                or not any(abs(g.initialValue - d) < 1e-6 for d in display(g.key, initial[g.key]))):
            return False
    if "totalRolls" in type(got).model_fields and got.totalRolls != want.totalRolls:
        return False
    skip = {"substats", "totalRolls"}
    return got.model_dump(exclude=skip) == want.model_dump(exclude=skip)


def run(n: int, mode: str, seed: int = 7) -> list[tuple]:
    from inventory_synth import degrade, item_screenshot, random_artifact, random_weapon
    from test_inventory_ocr import load_catalog

    from teyvat_copilot.inventory import ocr

    if mode == "binarize":
        ocr.VARIANTS = (ocr.binarize,)
    cat = load_catalog()
    engine = ocr.Engine()
    rows = []
    for name, size, blur, noise, jpeg in CONDITIONS:
        rng = random.Random(seed)
        ok = review = wrong = 0
        start = time.perf_counter()
        for i in range(n):
            want, texts = random_weapon(cat, rng) if i % 5 == 4 else random_artifact(cat, rng)
            img = degrade(item_screenshot(texts, locked=want.lock), size, blur, noise, jpeg, rng)
            rec = ocr.recognize(img, engine, cat, f"{i}.png")
            if correct(rec.item, want, texts.get("initial")) and not rec.issues:
                ok += 1
            elif rec.needs_review:
                review += 1
            else:
                wrong += 1
        rows.append((name, n, ok, review, wrong, (time.perf_counter() - start) / n))
    return rows


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("-n", type=int, default=100)
    ap.add_argument("--mode", choices=list(MODES), action="append", help="默认 enhanced 和 binarize")
    ap.add_argument("--legacy-src", help="旧代码的 src 目录（--mode legacy 用）")
    args = ap.parse_args()
    sys.path.insert(0, str(Path(__file__).parent))
    if args.legacy_src:
        sys.path.insert(0, args.legacy_src)
    print("| 条件 | 流程 | 样本 | 整件全对且无 issue | 进待确认 | 错了但没被标出 | 单张耗时 |")
    print("|---|---|---|---|---|---|---|")
    for mode in args.mode or ["enhanced", "binarize"]:
        for name, n, ok, review, wrong, t in run(args.n, mode):
            print(f"| {name} | {MODES[mode]} | {n} | {ok}（{ok / n:.0%}） | {review} | {wrong} | {t:.2f} s |", flush=True)


if __name__ == "__main__":
    main()
