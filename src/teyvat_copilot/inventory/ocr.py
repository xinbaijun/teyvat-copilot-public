"""自研背包 OCR：背包截图、录屏或自动扫描（autoscan.py）截到的画面 → GOOD JSON。识别本身跨平台，不碰游戏进程。

流程：
1. 版面：16:9 截图统一缩放到 1920×1080（2560×1440、3840×2160 都是等比缩放），按固定版式裁出右侧详情面板；
   不是 16:9 的图当作已经裁好的详情面板，整张识别；
2. OCR：RapidOCR（PaddleOCR PP-OCR 模型的 ONNX 版，离线，Apache-2.0），可选依赖 `uv sync --extra ocr`；
   先对整个面板做检测 + 识别；认出的文字对不上任何字段（名字没精确命中、数值格式不对）的行，按检测框从原图单独裁出来，
   依次试「原样 / 放大两倍 / 灰度拉伸对比度并反色 / 二值化」重新识别，取第一个对得上的（副词条就是这样一行一行认的）；
   等级是深色小标签里的白字，检测经常漏，按固定位置单独裁一块识别。预处理参照 yas、椰羊、Inventory Kamera
   （每个字段单独裁、灰度归一化、按背景自动反色、二值化），代码自己写；
3. 星级、锁、星辉、祝圣不靠 OCR（panel_marks）：星级数星星那一行最右边的黄色像素在哪（GGScanner 的做法），
   再和标题区底色（五种星级颜色取自 Inventory Kamera）对照；锁和星辉看图标方块的底色比旁边正文底色暗多少
   （已锁是深蓝灰底、未锁是浅底，用比值不用绝对亮度）。圣遗物的锁在左、星辉标记在右；武器没有星辉，
   锁在圣遗物星辉的位置。祝圣过的圣遗物多一条紫色横幅，下面的图标整体下移 40。
   切换物品时图标有约 100ms 的淡入淡出，截到半途的方块是灰的、分不清：这时改看左边网格里选中那一格
   （白色描边）角上的小锁标；
4. 解析和纠错：inventory/parse.py（名字模糊匹配到元数据、主词条反推星级并和底色对照、副词条档位校验）；
5. 输出：没问题的条目写成 GOOD，有问题的进待确认清单（review），默认不进 GOOD。

录屏和连续截图：相邻两帧面板内容一样就跳过，录屏还要求连续两帧一样才算「停稳了」（翻页动画中间的帧不识别），
做法参照椰羊（BSD-3）的「和上一帧做差，变化的像素数超过阈值才算换了一件」。
版式坐标参考 Inventory Kamera / yas 公开的比例，还需要用真实截图校准；校准只改 LAYOUT（网格见 grid.py）。
"""

from __future__ import annotations

import importlib
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any

import numpy as np

from .. import paths
from ..models import Inventory
from .parse import Catalog, Line, Recognized, is_level, parse, plausible

BASE = (1920, 1080)
# 背包详情面板（1920×1080 坐标，(x0, y0, x1, y1)），圣遗物和武器相同。
# 取自 Inventory Kamera（MIT）按窗口比例给的卡片区域：x 0.6807、y 0.1102、宽 0.2573、高 0.7787，
# 和 yas 1600×900 的 panel_rect 等比放大到 1920×1080 的 (1308, 120, 492×840) 基本一致；
# 锁图标是卡片内 (0.75, 0.353, 0.0955, 0.055)。
# level：等级标签（深色圆角框）里面，yas 1600×900 的 level_rect (1117, 360, 43×18) 按 ×1.2 换算后左右各放宽几像素，
# 只能比标签小不能比它大：带进框外的浅色底会让识别明显变差；
# star：取标题区底色的位置，yas 的 star_pos (1469.4, 123.9) 换算后取 9×9 的一块。都还没用真实截图核对过。
# lock / mark：圣遗物锁、圣遗物星辉标记（= 武器的锁）两个图标方块的内部（方块约 (1678~1714, 420~462) 和
# (1735~1771, 420~462)，往里收几像素，不带方块外的浅色底；中间的锁形图案占不到一半，取中位数就是方块底色）；
# icon_bg：方块正下方的一条正文底色，作亮度比较的基准。这三个用真实截图（2560×1440 的武器、1920×1080 的圣遗物）
# 校准过。stars：数星星的那一行（GGScanner 在 y=372 上下各 2 像素、x 1300~1500 每 2 像素取一点）；
# elixir：祝圣横幅上的三个取色点。stars、elixir 参考 GGScanner 的常量，按 1920×1080 基准
LAYOUT = {
    "panel": (1306, 119, 1800, 960),
    "lock": (1680, 423, 1712, 459),
    "mark": (1737, 423, 1769, 459),
    "icon_bg": (1670, 466, 1780, 474),
    "level": (1337, 431, 1388, 455),
    "star": (1759, 144, 1768, 153),
    "stars": (1300, 370, 1500, 375),
}
ELIXIR_POINTS = ((1510, 423), (1520, 423), (1530, 423))
# 快速路径（recognize_fields）每个字段的固定位置（1920×1080，(x0, y0, x1, y1)）。参照 GGScanner 的字段区域
# （部位 (1327, 184, 155×40)、主词条名 (1327, 266, 155×35)、副词条四行 x=1356 起宽 255、第四行放宽到 355 带上「（待激活）」、
# 装备者 (1386, 905, 315×50)），名称、主词条值、等级和武器的等级 / 精炼按 2560×1440 真实截图量的。
# SHIFTED 里的字段在祝圣过的圣遗物上整体下移 ELIXIR_SHIFT
FIELDS = {
    "artifact": {
        "name": (1330, 124, 1740, 172),
        "slot": (1327, 184, 1482, 224),
        "main_key": (1327, 266, 1560, 301),
        "main_value": (1327, 297, 1560, 346),
        "level": (1334, 427, 1398, 459),
        "sub0": (1356, 478, 1611, 513),
        "sub1": (1356, 513, 1611, 550),
        "sub2": (1356, 550, 1611, 589),
        "sub3": (1356, 589, 1711, 628),
        "equip": (1386, 905, 1701, 955),
    },
    "weapon": {
        "name": (1330, 124, 1740, 172),
        "level": (1334, 427, 1475, 459),
        "refine": (1370, 466, 1490, 503),
        "equip": (1386, 905, 1701, 955),
    },
}
SHIFTED = {"level", "sub0", "sub1", "sub2", "sub3"}
# _base_panel 缩放到基准分辨率的那一块（同 autoscan.FRAME）
PANEL_AREA = (1288, 100, 1818, 980)
ELIXIR_SHIFT = 40  # 祝圣横幅把等级、副词条和锁 / 星辉图标往下推 40 像素
# 星星那一行最右边的黄色像素过了这个 x 就是几星（GGScanner 的阈值；2 星和 1 星的分界是我们自己按星距估的）
STAR_RIGHT_EDGES = ((1470, 5), (1430, 4), (1400, 3), (1365, 2), (0, 1))
# 标题区底色 → 星级。Inventory Kamera（MIT，ArtifactScraper.GetRarity）、yas、椰羊用的是同一组颜色
STAR_COLORS = {5: (188, 105, 50), 4: (161, 86, 224), 3: (81, 127, 203), 2: (42, 143, 114), 1: (114, 119, 138)}
STAR_TOLERANCE = 60  # 和最近的星级颜色距离超过这个就不判断（可能不是详情面板）
IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".bmp", ".webp")
VIDEO_EXTS = (".mp4", ".mov", ".mkv", ".avi", ".webm")
# 图标方块底色亮度 ÷ 正文底色亮度：真实截图上已锁 / 有星辉约 0.39~0.40（深蓝灰 (73, 83, 102)），
# 未锁约 1.0~1.05（浅底），淡入淡出半途的灰方块 0.62~0.84。低于 ICON_PRESENT 算有、高于 ICON_ABSENT 算没有，
# 中间算没定下来（GGScanner 也是两道阈值，夹在中间就重截）
ICON_PRESENT, ICON_ABSENT = 0.5, 0.9
ICON_MIN_BG = 120  # 正文底色比这个还暗：不是详情面板（全黑图、加载画面），不判断
# 左边物品网格（1920×1080）：选中的那一格有一圈近白（三通道都 ≥ GRID_WHITE）的描边，
# 在 GRID_AREA 里找「竖着连续 ≥ 60 像素、顶上横着 ≥ 50 像素」的白边，得到描边左上角。
# 小锁标相对描边左上角的位置：武器在精炼数字下面（第二格）、圣遗物在第一格；锁形图案是和面板一样的鲑红色
GRID_AREA = (60, 60, 1300, 1020)
GRID_WHITE = 240
GRID_LOCK_BADGE = {"weapon": (6, 28, 30, 52), "artifact": (5, 6, 29, 30)}
GRID_LOCK_SALMON = 0.08  # 小锁标那一块里鲑红色像素的比例：真实截图上有锁 0.19~0.26、没锁 0
# GGScanner 调试输出里裁好的详情面板（480×860）在 1920×1080 上的位置，按这个比例的图可以放回整屏坐标判断锁
GG_PANEL = (1310, 110, 1790, 970)
REC_HEIGHT = 48  # 单行重识别前放大到的字高（PP-OCR 识别模型的输入高度）
# 面板指纹：灰度、缩小到 1/2；两张图「一样」= 亮度差超过 SAME_DELTA 的像素不超过 SAME_PIXELS 个。
# 合成图上（720p~2K、JPEG q60 + 噪声）同一件两次截图的差是 0，副词条改一个数字最少差 14 个像素；
# 缩小到 1/4 时改一个数字只差 0~3 个像素，分不开，所以不能再缩
SAME_DELTA, SAME_PIXELS = 32, 4


class OcrUnavailable(RuntimeError):
    pass


def _require(module: str) -> Any:
    try:
        return importlib.import_module(module)
    except ImportError as e:
        if paths.frozen():  # 发行版都带 OCR，缺了说明安装包不完整
            raise OcrUnavailable(f"安装包里的 OCR 组件不完整（{module} 加载不了）：重新下载最新的安装包；"
                                 "也可以先导入 GOOD 文件") from e
        raise OcrUnavailable("没装 OCR 依赖：先运行 `uv sync --extra ocr`（RapidOCR + onnxruntime + Pillow）") from e


def is_16_9(size: tuple[int, int]) -> bool:
    w, h = size
    return abs(w / h - 16 / 9) < 0.01


def normalize(img):
    """16:9 的整屏截图缩放到 1920×1080，返回 (图, 是否整屏)；其他比例原样返回，当作已裁好的面板。"""
    img = img.convert("RGB")
    if not is_16_9(img.size):
        return img, False
    if img.size != BASE:
        img = img.resize(BASE, _require("PIL.Image").Resampling.LANCZOS)
    return img, True


def _luma(img, box, shift: int = 0) -> float:
    """一块区域灰度的中位数（不怕图标图案和噪点）。"""
    x0, y0, x1, y1 = box
    return float(np.median(np.asarray(img.crop((x0, y0 + shift, x1, y1 + shift)).convert("L"))))


def icon_state(img, box, shift: int = 0) -> bool | None:
    """面板上的锁 / 星辉图标方块：底色明显比正文底色暗 = 有（True），和正文底色差不多 = 没有（False），
    介于两者之间（淡入淡出半途）或者根本不像详情面板返回 None。只看比值，不受分辨率、整体亮度影响。"""
    bg = _luma(img, LAYOUT["icon_bg"], shift)
    if bg < ICON_MIN_BG:
        return None
    ratio = _luma(img, box, shift) / bg
    if ratio < ICON_PRESENT:
        return True
    if ratio > ICON_ABSENT:
        return False
    return None


def selected_card(img) -> tuple[int, int] | None:
    """左边网格里选中那一格白色描边的左上角（1920×1080 坐标）；找不到（被遮住、描边动画正好暗下去）返回 None。"""
    gx, gy, _, _ = GRID_AREA
    white = np.asarray(img.crop(GRID_AREA), dtype=np.uint8).min(axis=2) >= GRID_WHITE
    h, w = white.shape
    # 先用列方向的累计找出有长竖线的列，再在这些列里逐段核对
    for x in np.nonzero(white.sum(axis=0) >= 60)[0]:
        if x + 60 > w:
            break
        edges = np.diff(np.concatenate(([0], white[:, x].astype(np.int8), [0])))
        for s, e in zip(np.nonzero(edges == 1)[0], np.nonzero(edges == -1)[0]):
            if e - s < 60:
                continue
            for y in range(max(0, s - 10), min(h, s + 3)):
                if white[y, x + 8:x + 60].mean() >= 0.8:
                    return int(x) + gx, y + gy
    return None


def grid_lock(img, kind: str = "artifact") -> bool | None:
    """网格里选中那一格角上有没有小锁标（鲑红色锁形）。找不到选中的格子返回 None。"""
    corner = selected_card(img)
    if corner is None:
        return None
    x, y = corner
    dx0, dy0, dx1, dy1 = GRID_LOCK_BADGE["weapon" if kind == "weapon" else "artifact"]
    a = np.asarray(img.crop((x + dx0, y + dy0, x + dx1, y + dy1)), dtype=np.int16)
    r, g, b = a[..., 0], a[..., 1], a[..., 2]
    salmon = (r > 200) & (b > 85) & (r - g > 80) & (g > b)  # 锁形 (255, 138, 117)；五星格的橙底 b 只有 40 左右
    return bool(salmon.mean() >= GRID_LOCK_SALMON)


def lock_state(img, kind: str = "artifact", shift: int = 0) -> bool | None:
    """已锁 = 锁图标方块是深色底。圣遗物的锁在 LAYOUT["lock"]，武器的锁在 LAYOUT["mark"]。
    面板上的图标正在淡入淡出（分不清）时看网格里选中那一格的小锁标。
    不是整屏截图、或者两边都判断不了返回 None。"""
    if img.size != BASE:
        return None
    state = icon_state(img, LAYOUT["mark" if kind == "weapon" else "lock"], shift)
    return grid_lock(img, kind) if state is None else state


def _gg_panel(img):
    """GGScanner 调试输出那种裁好的详情面板（宽高比同 GG_PANEL）放回一张 1920×1080 的黑底整屏上，
    只用来按整屏坐标判断锁、星辉；其他比例返回 None。"""
    x0, y0, x1, y1 = GG_PANEL
    w, h = img.size
    if abs(w / h - (x1 - x0) / (y1 - y0)) > 0.01:
        return None
    Image = _require("PIL.Image")
    canvas = Image.new("RGB", BASE)
    canvas.paste(img.convert("RGB").resize((x1 - x0, y1 - y0), Image.Resampling.LANCZOS), (x0, y0))
    return canvas


def panel_marks(img, kind: str) -> dict[str, bool | None]:
    """锁、星辉、祝圣（只看像素）。img 是原图（任意分辨率的 16:9 整屏，或 GGScanner 那种裁好的面板）。
    认不出的项是 None；星辉一定伴随着锁（游戏规则），所以有星辉时锁按已锁。"""
    full_img, full = normalize(img)
    if not full:
        full_img = _gg_panel(full_img)
        if full_img is None:
            return {"lock": None, "astralMark": None, "elixirCrafted": None}
    if kind != "artifact":
        return {"lock": lock_state(full_img, kind), "astralMark": None, "elixirCrafted": None}
    elixir = elixir_crafted(full_img)
    shift = ELIXIR_SHIFT if elixir else 0
    astral = icon_state(full_img, LAYOUT["mark"], shift)
    lock = lock_state(full_img, "artifact", shift)
    if astral:
        lock = True
    return {"lock": lock, "astralMark": astral, "elixirCrafted": elixir}


def elixir_crafted(img) -> bool:
    """祝圣过的圣遗物：面板上多一条淡紫色横幅（约 (220, 192, 255)，普通正文底色约 (236, 229, 216)）。
    三个取色点里至少两个「蓝通道很高、比绿通道高出一截」就算。"""
    if img.size != BASE:
        return False
    purple = 0
    for x, y in ELIXIR_POINTS:
        r, g, b = img.getpixel((x, y))[:3]
        purple += b > 230 and b - g > 40
    return purple >= 2


def rarity_by_stars(img) -> int | None:
    """数星星：星星那一行里「黄色」（R>150、G>100、B<100）像素最右边在哪，按 STAR_RIGHT_EDGES 换成星级。
    一个黄色像素都没有（不是详情面板）返回 None。"""
    if img.size != BASE:
        return None
    x0, y0, x1, y1 = LAYOUT["stars"]
    a = np.asarray(img.crop((x0, y0, x1, y1)), dtype=np.int16)[:, ::2]
    yellow = (a[..., 0] > 150) & (a[..., 1] > 100) & (a[..., 2] < 100)
    cols = np.nonzero(yellow.any(axis=0))[0]
    if not len(cols):
        return None
    right = x0 + int(cols[-1]) * 2
    return next(r for edge, r in STAR_RIGHT_EDGES if right > edge)


def rarity_by_color(img) -> int | None:
    """标题区底色最接近哪个星级的颜色。取一小块的中位数，不怕噪点；离所有颜色都太远（不是详情面板）返回 None。"""
    if img.size != BASE:
        return None
    rgb = np.median(np.asarray(img.crop(LAYOUT["star"])).reshape(-1, 3), axis=0)
    dist = {r: float(np.linalg.norm(rgb - c)) for r, c in STAR_COLORS.items()}
    best = min(dist, key=dist.get)
    return best if dist[best] <= STAR_TOLERANCE else None


def rarity(img) -> int | None:
    """星级：先数星星，数不出来再看标题底色。"""
    return rarity_by_stars(img) or rarity_by_color(img)


def _pad(img, n: int = 8):
    """四周按边缘的中位色留白（不是纯白：浅底和深底都不会多出一圈边框）。"""
    a = np.asarray(img)
    edge = np.concatenate([a[0], a[-1], a[:, 0], a[:, -1]])
    fill = tuple(int(v) for v in np.median(edge, axis=0)) if a.ndim == 3 else int(np.median(edge))
    return _require("PIL.ImageOps").expand(img, n, fill=fill)


def _dark_background(gray) -> bool:
    a = np.asarray(gray)
    return float(np.concatenate([a[0], a[-1], a[:, 0], a[:, -1]]).mean()) < 128


def upscale(crop):
    """放大两倍（小字，720p、900p 下的副词条和等级只有 12~14 像素高）。"""
    Image = _require("PIL.Image")
    return _pad(crop.resize((crop.size[0] * 2, crop.size[1] * 2), Image.Resampling.LANCZOS))


def contrast(crop):
    """灰度 + 拉伸对比度；深底浅字（等级标签、标题区）反成浅底深字。参照 yas 的 normalize（最暗到最亮拉到 0~1、
    按角落像素自动反色）。"""
    ImageOps = _require("PIL.ImageOps")
    g = ImageOps.autocontrast(crop.convert("L"), cutoff=1)
    if _dark_background(g):
        g = ImageOps.invert(g)
    return _pad(g).convert("RGB")


def binarize(crop):
    """缩放到 REC_HEIGHT 高 → Otsu 二值化 → 白底黑字。yas、椰羊和 Inventory Kamera 都这么做（它们的模型或 Tesseract
    是按二值图训练的）；PP-OCR 在合成图上反而变差（见 docs/OCR_RESEARCH.md 的对比实验），所以排在最后。"""
    Image = _require("PIL.Image")
    g = crop.convert("L")
    w, h = g.size
    if h and h != REC_HEIGHT:
        g = g.resize((max(1, round(w * REC_HEIGHT / h)), REC_HEIGHT), Image.Resampling.LANCZOS)
    a = np.asarray(g, dtype=np.uint8)
    b = a > _otsu(a)
    if _dark_background(g):
        b = ~b
    return _pad(Image.fromarray(np.where(b, 255, 0).astype(np.uint8))).convert("RGB")


def _otsu(a) -> int:
    hist = np.bincount(a.ravel(), minlength=256).astype(float)
    total, levels = hist.sum(), np.arange(256)
    w0 = np.cumsum(hist)
    m0 = np.cumsum(hist * levels)
    w1 = total - w0
    with np.errstate(divide="ignore", invalid="ignore"):
        between = (m0[-1] * w0 / total - m0) ** 2 / (w0 * w1)
    return int(np.argmax(np.nan_to_num(between)))  # 纯色图全是 nan，取 0


# 单行重识别依次试的预处理；第一种是原样（只裁出这一行）
VARIANTS = (lambda crop: crop, upscale, contrast, binarize)


class Engine:
    """RapidOCR 的薄包装：图 → [Line]，坐标换回 1920×1080。模型随 rapidocr 的 wheel 一起装，运行时不联网。"""

    def __init__(self, threads: int | None = None):
        """threads：onnxruntime 每个推理用几个线程（默认 None = onnxruntime 自己定，通常是全部核心）。
        自动扫描时开两个 Engine 各用 2 个线程并行识别，比一个 Engine 占满全部核心快约 30%（核心都在空转抢占，还和游戏抢 CPU），
        识别结果完全一样，见 pipeline.py。"""
        rapidocr = _require("rapidocr")
        params: dict[str, Any] = {"Global.log_level": "warning"}
        if threads:
            params.update({"EngineConfig.onnxruntime.intra_op_num_threads": threads,
                           "EngineConfig.onnxruntime.inter_op_num_threads": 1})
        self.ocr = rapidocr.RapidOCR(params=params)

    def __call__(self, img, offset: tuple[int, int] = (0, 0)) -> list[Line]:
        # RapidOCR 会记住上一次调用的 use_det 等开关，每次都显式给全
        r = self.ocr(np.array(img), use_det=True, use_cls=True, use_rec=True)
        if r.txts is None:
            return []
        out = []
        for box, text, score in zip(r.boxes, r.txts, r.scores):
            xs, ys = [p[0] for p in box], [p[1] for p in box]
            out.append(Line(text, (min(xs) + offset[0], min(ys) + offset[1], max(xs) + offset[0], max(ys) + offset[1]),
                            float(score)))
        return out

    def rec(self, img) -> tuple[str, float]:
        """只识别、不检测：输入已经是一行字。"""
        r = self.ocr(np.array(img), use_det=False, use_cls=False, use_rec=True)
        if not r.txts:
            return "", 0.0
        return r.txts[0], float(r.scores[0])

    def rec_batch(self, imgs: list) -> list[tuple[str, float]]:
        """一批单行小图直接交给识别模型（不检测、不做整图预处理），按宽高比排序后成批推理，返回 [(文字, 分数)]。
        详情面板按固定位置裁出的十来个字段一次识别完（GGScanner 也是每个字段单独裁、只做识别）。"""
        if not imgs:
            return []
        from rapidocr.ch_ppocr_rec.typings import TextRecInput

        model = self.ocr._load_rec_model()
        r = model(TextRecInput(img=[np.ascontiguousarray(np.asarray(i)) for i in imgs]))
        txts = r.txts or ("",) * len(imgs)
        return [(t, float(s)) for t, s in zip(txts, r.scores)]


def _crop(src, box, scale: float, pad: int = 4):
    """按 1920×1080 坐标 box 从原图（缩放比 scale）裁一块，四周多留 pad 像素。"""
    x0, y0, x1, y1 = box
    w, h = src.size
    return src.crop((max(0, round((x0 - pad) * scale)), max(0, round((y0 - pad) * scale)),
                     min(w, round((x1 + pad) * scale)), min(h, round((y1 + pad) * scale))))


def _reread_one(line: Line, crop, engine: Engine, ok) -> Line:
    """检测时认出的文字已经能对上某个字段（ok）就不动；否则按 VARIANTS 的顺序逐个预处理后单独识别，取第一个对得上的。
    都对不上就保留原来的（交给 parse 模糊匹配和待确认）。"""
    if ok(line.text):
        return line
    for prep in VARIANTS:
        text, score = engine.rec(prep(crop))
        if text and ok(text):
            return Line(text, line.box, score)
    return line


def reread(lines: list[Line], src, scale: float, engine: Engine, cat: Catalog, full: bool) -> list[Line]:
    """逐行重识别（每一行按检测框从原图裁出来单独识别，副词条就是一行一行认的），
    整屏截图再按固定位置单独识别等级标签（深色小标签里的白字，检测经常漏掉或读错）。"""
    out = [_reread_one(ln, _crop(src, ln.box, scale), engine, lambda t: plausible(t, cat)) for ln in lines]
    if full and not any(is_level(ln.text) for ln in out):
        box = LAYOUT["level"]
        lvl = _reread_one(Line("", box, 0.0), _crop(src, box, scale, pad=0), engine, is_level)
        if lvl.text:
            out.append(lvl)
    return out


def _base_panel(src):
    """16:9 整屏截图里只把详情面板那一块（PANEL_AREA）缩放到 1920×1080 基准、贴回黑底：星级、锁、祝圣这些像素判断够用，
    比把整张 2K / 4K 图缩放一遍快得多。"""
    Image = _require("PIL.Image")
    if src.size == BASE:
        return src
    s = src.size[0] / BASE[0]
    x0, y0, x1, y1 = PANEL_AREA
    part = src.resize((x1 - x0, y1 - y0), Image.Resampling.BILINEAR, box=(x0 * s, y0 * s, x1 * s, y1 * s))
    base = Image.new("RGB", BASE)
    base.paste(part, (x0, y0))
    return base


def _field_lines(src, kind: str, shift: int, engine: Engine, cat: Catalog) -> list[Line]:
    """按 FIELDS 的固定位置从原图（原始分辨率，不缩放）裁出每个字段，一批只做识别（不做检测）。
    认出的文字对不上字段格式的（plausible），再按 VARIANTS 逐个预处理重识别（同 reread）；装备栏是空的（没装备）就丢掉。"""
    s = src.size[0] / BASE[0]
    names, crops, boxes = [], [], []
    for field, (x0, y0, x1, y1) in FIELDS[kind].items():
        dy = shift if field in SHIFTED else 0
        box = (x0, y0 + dy, x1, y1 + dy)
        crop = src.crop(tuple(round(v * s) for v in box))
        if np.asarray(crop.convert("L")).std() < 6:  # 纯色：这一行没有字（三词条的第四行、没装备）
            continue
        names.append(field)
        crops.append(crop)
        boxes.append(box)
    out = []
    for field, crop, box, (text, score) in zip(names, crops, boxes, engine.rec_batch(crops)):
        ok = is_level if field == "level" else (lambda t: plausible(t, cat))
        line = _reread_one(Line(text, box, score), crop, engine, ok)
        if field == "equip" and not ok(line.text) and "装" not in line.text:
            continue  # 没装备时这里是描述文字或空白
        if line.text.strip():
            out.append(line)
    return out


def _apply_marks(rec: Recognized, base, src, full: bool, grid: dict | None) -> None:
    """锁、星辉、祝圣：网格里那一格的小图标（GGScanner 的做法，不受面板淡入动画影响）优先，没有再看面板。"""
    if rec.item is None or rec.kind not in ("artifact", "weapon"):
        return
    marks = panel_marks(base if full else src, rec.kind)
    if full and rec.kind == "artifact":
        rec.item.elixirCrafted = bool(marks["elixirCrafted"])
    if grid:
        for k in ("lock", "astralMark"):
            if grid.get(k) is not None:
                marks[k] = grid[k]
        if rec.kind == "artifact" and marks["astralMark"]:
            marks["lock"] = True
    if marks["astralMark"] is not None and rec.kind == "artifact":
        rec.item.astralMark = marks["astralMark"]
    if marks["lock"] is not None:
        rec.item.lock = marks["lock"]
    elif full:
        rec.item.lock = False
        rec.issues.append("锁的状态没认出来（网格小图标和面板图标都没认出来），按未锁处理")


def quick_level(src, kind: str, engine: Engine) -> int | None:
    """只认等级那一格（圣遗物「+8」、武器「Lv.1/20」），给低星停扫判断用（GGScanner 的 quick level OCR）。
    认不出来返回 None。低星圣遗物不会祝圣，不用管下移。"""
    import re

    s = src.size[0] / BASE[0]
    crop = src.crop(tuple(round(v * s) for v in FIELDS[kind]["level"]))
    text = engine.rec(contrast(crop))[0].replace(" ", "")
    m = re.search(r"(\d{1,2})", text)
    return int(m.group(1)) if m else None


LOCK_ISSUE = "锁的状态没认出来"


def apply_grid_marks(rec: Recognized, marks: dict) -> None:
    """自动扫描从网格小图标投票读到的锁 / 星辉（grid.PageVotes，GGScanner 的做法）盖过面板上的判断：
    网格图标不受面板淡入动画影响。面板上没认出锁的那条待确认也一并去掉。"""
    if rec.item is None or rec.kind not in ("artifact", "weapon"):
        return
    rec.item.lock = marks["lock"]
    if rec.kind == "artifact" and "astralMark" in marks:
        rec.item.astralMark = marks["astralMark"]
    rec.issues = [i for i in rec.issues if not i.startswith(LOCK_ISSUE)]


def recognize_fields(src, engine: Engine, cat: Catalog, kind: str, name: str = "") -> Recognized:
    """快速路径：详情面板按固定位置裁字段、只识别（GGScanner 的做法，每件约十几次单行识别，一批推理完）。
    src 是 16:9 整屏截图（自动扫描时只有面板那一块有画面）。"""
    base = _base_panel(src)
    shift = ELIXIR_SHIFT if kind == "artifact" and elixir_crafted(base) else 0
    lines = _field_lines(src, kind, shift, engine, cat)
    stars = rarity(base)
    rec = parse(lines, cat, name, None, stars)
    rec.stars = stars
    return rec


def _problems(rec: Recognized) -> int:
    return 99 if rec.item is None else len(rec.issues)


def recognize(img, engine: Engine, cat: Catalog, name: str = "", enhanced: bool = True,
              kind: str | None = None) -> Recognized:
    """一张图（PIL Image）→ Recognized。enhanced：逐行重识别（假引擎没有 rec 方法时自动跳过）。
    整屏截图时再按像素补上星级（rec.stars）、锁、星辉标记、祝圣。
    kind（自动扫描时知道是圣遗物还是武器页）：先走固定位置只识别的快速路径（recognize_fields），
    认不出来或者有问题时再走整块面板检测 + 识别，取问题少的那个。
    img.info["grid_marks"]：自动扫描从网格小图标读到的锁 / 星辉（autoscan.GridIcons）。"""
    grid = img.info.get("grid_marks") if hasattr(img, "info") else None
    src = img.convert("RGB")
    full = is_16_9(src.size)
    rec = None
    if full and kind in FIELDS and hasattr(engine, "rec_batch"):
        rec = recognize_fields(src, engine, cat, kind, name)
        rec.fast = True
        if _problems(rec) == 0:
            _apply_marks(rec, _base_panel(src), src, full, grid)
            return rec
    img, full = normalize(src)
    if full:
        box = LAYOUT["panel"]
        lines = engine(img.crop(box), offset=box[:2])
    else:
        lines = engine(img)
    if enhanced and hasattr(engine, "rec"):
        lines = reread(lines, src, src.size[0] / BASE[0] if full else 1.0, engine, cat, full)
    stars = rarity(img) if full else None
    slow = parse(lines, cat, name, None, stars)
    slow.stars = stars
    slow.fast = False
    if rec is not None and _problems(rec) <= _problems(slow):
        slow = rec
    _apply_marks(slow, img, src, full, grid)
    return slow


# ---------- 录屏和连续截图：去掉重复帧 ----------

def fingerprint(img) -> np.ndarray:
    """面板指纹：整屏截图先裁出详情面板（不是 16:9 的当作面板本身），灰度后缩小到 1/2。"""
    img, full = normalize(img)
    if full:
        img = img.crop(LAYOUT["panel"])
    w, h = img.size
    return np.asarray(img.convert("L").reduce(2) if min(w, h) >= 4 else img.convert("L"), dtype=np.int16)


def same(a: np.ndarray, b: np.ndarray) -> bool:
    """两个面板指纹是不是同一件（允许压缩噪声）。"""
    return a.shape == b.shape and int((np.abs(a - b) > SAME_DELTA).sum()) <= SAME_PIXELS


def unique(items: Iterable[tuple[str, Any]], stable: int = 1) -> Iterator[tuple[str, Any]]:
    """去掉相邻的重复画面。stable：同一画面要连续出现几次才算数（录屏用 2，跳过切换动画中间的帧）；
    产出这一段的第一帧。和上一次产出的画面一样时不再产出（停在同一件上、或者切走又马上切回来的闪烁）。"""
    last = cand = cand_fp = None
    run = 0
    for name, img in items:
        fp = fingerprint(img)
        if cand_fp is not None and same(fp, cand_fp):
            run += 1
        else:
            cand, cand_fp, run = (name, img), fp, 1
        if run == stable and (last is None or not same(cand_fp, last)):
            last = cand_fp
            yield cand


def frames(path: Path, every: float = 0.2) -> Iterator[tuple[str, Any]]:
    """录屏按 every 秒抽帧，产出 (名字, PIL Image)。用 rapidocr 依赖里带的 OpenCV 解码。"""
    cv2 = _require("cv2")
    Image = _require("PIL.Image")
    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        raise OcrUnavailable(f"打不开视频 {path}")
    step = max(1, round((cap.get(cv2.CAP_PROP_FPS) or 30) * every))
    i = 0
    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            if i % step == 0:
                yield f"{path.name}@{i}", Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
            i += 1
    finally:
        cap.release()


def images(src: Path, every: float = 0.2) -> Iterator[tuple[str, Any]]:
    """目录里的截图（按文件名排序）和录屏，或者单个文件。录屏只出停稳了的、和上一帧不同的画面。"""
    Image = _require("PIL.Image")
    files = sorted(p for p in src.iterdir() if p.is_file()) if src.is_dir() else [src]
    for f in files:
        ext = f.suffix.lower()
        if ext in IMAGE_EXTS:
            with Image.open(f) as img:
                yield f.name, img.copy()
        elif ext in VIDEO_EXTS:
            yield from unique(frames(f, every), stable=2)


def scan(src: Path, cat: Catalog, engine: Engine | None = None, every: float = 0.2) -> list[Recognized]:
    """识别目录里的全部截图 / 录屏。相邻两张面板一样的不再识别；识别出完全相同的条目也只留一个
    （录屏里同一件可能因为光标、高亮不同被当成两帧）。"""
    engine = engine or Engine()
    out: list[Recognized] = []
    for name, img in unique(images(src, every)):
        add(out, recognize(img, engine, cat, name))
    return out


def add(out: list[Recognized], rec: Recognized) -> bool:
    """和上一条识别出的条目完全相同就不加，返回是否加了。"""
    if out and rec.item is not None and out[-1].item == rec.item:
        return False
    out.append(rec)
    return True


def to_inventory(recs: list[Recognized], include_uncertain: bool = False) -> Inventory:
    """识别结果 → GOOD。默认只收没问题的条目；include_uncertain 时有问题但认出了名字的也收。"""
    ok = [r for r in recs if r.item is not None and (include_uncertain or not r.needs_review)]
    return Inventory(source="teyvat-copilot-ocr", version=3,
                     characters=[r.item for r in ok if r.kind == "character"],
                     artifacts=[r.item for r in ok if r.kind == "artifact"],
                     weapons=[r.item for r in ok if r.kind == "weapon"])


def review(recs: list[Recognized]) -> list[dict]:
    """待确认清单：图片、类型、置信度、问题、识别出的条目和 OCR 原文。"""
    return [{"image": r.image, "kind": r.kind, "confidence": r.confidence, "issues": r.issues,
             "item": r.item.model_dump() if r.item is not None else None, "ocr": r.raw}
            for r in recs if r.needs_review]
