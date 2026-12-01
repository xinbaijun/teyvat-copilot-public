"""背包的「两步」：第一步米游社同步拿全部角色身上的装备，第二步用截图 / 录屏识别、GOOD 导入补闲置的圣遗物和武器。

这里只做三件事，合并本身仍是 service/sync.write_merged 和 inventory/good_import.merge：
- 记下第二步每一批的来源（record_batch，存在 UID 目录的 inventory.sources.json，不进 GOOD 文件）：
  inventory.good.json 里分不出哪件是截图识别的、哪件是导入的，所以每批存一份物品指纹；
- 给合并后的每件物品标来源（sources）：米游社 / 展柜 / 识别 / 导入，同一件两边都有时两个都标；
- 两步各做到哪了（status）：上次同步、上次补充的时间和件数，闲置部分多久没补。

上传截图 / 录屏的大小上限和版式检查（check_layout）也在这里：网页上传和 CLI 共用一套说法。
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel

from ..account.store import GameProfile
from ..inventory import good_import
from ..models import Inventory
from . import ServiceError
from . import sync as svc_sync

SOURCES_FILE = "inventory.sources.json"
# 来源代号：mihoyo 米游社同步；enka 角色展柜；ocr 截图 / 录屏识别、扫描器、自动扫描；import GOOD 文件、抓包导出；
# scanned 第二步的结果但不知道是哪种（记来源之前就导入过的旧数据）
MIHOYO, ENKA, OCR, IMPORT, SCANNED = "mihoyo", "enka", "ocr", "import", "scanned"
# 闲置部分多少天没补就提醒：大约半个版本，这期间刷本、合成、强化攒下的新圣遗物已经不少，配装建议会漏掉它们
STALE_DAYS = 30

# 上传上限。截图一张 1080p PNG 约 3~5 MB、4K 约 15 MB；录屏按常见的 1080p 60 帧、8~10 Mbps 算，
# 一分钟约 70 MB，逐件点开 1500 件圣遗物每件停半秒要十几分钟，所以录屏单个放宽到 2 GB。
# 后端只监听本机，上传是本机回环拷贝，不走网络；文件先落到临时目录，识别完就删
MAX_IMAGE = 20 * 1024 * 1024
MAX_VIDEO = 2 * 1024 * 1024 * 1024
MAX_FILES = 500
UNSUPPORTED_LAYOUT = "目前只支持电脑 16:9 画面，手机/iPad 适配开发中"


class UploadLimits(BaseModel):
    image_mb: int = MAX_IMAGE // 2**20
    video_mb: int = MAX_VIDEO // 2**20
    max_files: int = MAX_FILES
    image_exts: list[str] = []
    video_exts: list[str] = []


def upload_limits() -> UploadLimits:
    from ..inventory import ocr

    return UploadLimits(image_exts=list(ocr.IMAGE_EXTS), video_exts=list(ocr.VIDEO_EXTS))


# ---------- 第二步每一批的来源 ----------

class Batch(BaseModel):
    source: str  # ocr / import
    at: str  # 写入时间（ISO）
    weapons: int = 0
    artifacts: int = 0
    items: list[str] = []  # 这一批里每件的指纹（_fp），标来源用


def _fp(x) -> str:
    ident = good_import.weapon_id(x) if hasattr(x, "refinement") else good_import.artifact_id(x)
    return json.dumps(ident, ensure_ascii=False)


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def batches(profile: GameProfile) -> list[Batch]:
    try:
        data = json.loads((profile.dir / SOURCES_FILE).read_text(encoding="utf-8"))
        return [Batch.model_validate(b) for b in data.get("batches", [])]
    except (OSError, ValueError):
        return []


def record_batch(profile: GameProfile, inv: Inventory, source: str, append: bool = False) -> None:
    """save_scanned 写完 inventory.good.json 后调用：记下这一批的来源。不追加时第二步的结果整份换掉，旧批次也清掉。"""
    old = batches(profile) if append else []
    b = Batch(source=source, at=_now(), weapons=len(inv.weapons), artifacts=len(inv.artifacts),
              items=[_fp(x) for x in [*inv.artifacts, *inv.weapons]])
    profile.dir.mkdir(parents=True, exist_ok=True)
    (profile.dir / SOURCES_FILE).write_text(
        json.dumps({"batches": [x.model_dump() for x in [*old, b]]}, ensure_ascii=False), encoding="utf-8")


# ---------- 每件物品的来源 ----------

def _load(f: Path, names) -> Inventory | None:
    if not f.exists():
        return None
    try:
        inv = good_import.load_good(f)
    except (OSError, ValueError):
        return None
    return names.to_good(inv) if names else inv


def _idle_sources(profile: GameProfile, names) -> dict[str, str]:
    """第二步结果里每件的指纹（统一成 GOOD key 之后）→ 来源。同一件出现在好几批里时取最新的一批。"""
    f = profile.scanned_file
    if not f.exists():
        return {}
    try:
        raw = good_import.load_good(f)
    except (OSError, ValueError):
        return {}
    by_fp = {fp: b.source for b in batches(profile) for fp in b.items}
    good = names.to_good(raw) if names else raw
    out = {}
    for r, g in zip([*raw.artifacts, *raw.weapons], [*good.artifacts, *good.weapons], strict=True):
        out[_fp(g)] = by_fp.get(_fp(r), SCANNED)
    return out


def sources(profile: GameProfile, inv: Inventory, names=None) -> tuple[list[list[str]], list[list[str]]]:
    """合并后背包里每件圣遗物、每把武器的来源（下标和 inv.artifacts / inv.weapons 一一对应）。

    规则跟着 good_import.merge 走：
    - 指纹相同（套装、部位、主词条、星级、等级、副词条都一样）就是同一件：米游社和第二步都有时两个都标，
      装备者以米游社为准；
    - 指纹不同但米游社里同一个角色同一个部位上是同一套同主词条（两次之间强化过），也算米游社那件，数值用第二步的；
    - 只在第二步里有的就是闲置（或米游社同步之后才换上的）。"""
    mihoyo, enka = _load(profile.mihoyo_file, names), _load(profile.dir / svc_sync.ENKA_FILE, names)
    m_fps = {_fp(x) for x in [*mihoyo.artifacts, *mihoyo.weapons]} if mihoyo else set()
    m_art = {(a.location, a.slotKey): (a.setKey, a.mainStatKey) for a in mihoyo.artifacts if a.location} if mihoyo else {}
    m_wep = {w.location: w.key for w in mihoyo.weapons if w.location} if mihoyo else {}
    e_fps = {_fp(x) for x in [*enka.artifacts, *enka.weapons]} if enka else set()
    idle = _idle_sources(profile, names)

    def one(x, same_slot: bool) -> list[str]:
        fp = _fp(x)
        out = [MIHOYO] if fp in m_fps or same_slot else []
        if fp in e_fps:
            out.append(ENKA)
        if fp in idle:
            out.append(idle[fp])
        return out

    arts = [one(a, bool(a.location) and m_art.get((a.location, a.slotKey)) == (a.setKey, a.mainStatKey))
            for a in inv.artifacts]
    weps = [one(w, bool(w.location) and m_wep.get(w.location) == w.key) for w in inv.weapons]
    return arts, weps


# ---------- 两步各做到哪了 ----------

class SourceStat(BaseModel):
    at: str = ""  # 文件写入时间（ISO）
    characters: int = 0
    weapons: int = 0
    artifacts: int = 0


class IdleBatch(BaseModel):
    source: str  # ocr 识别 / import 导入
    at: str
    weapons: int = 0
    artifacts: int = 0


class BackpackStatus(BaseModel):
    mihoyo: SourceStat | None = None  # 第一步：米游社同步（只有角色身上的装备）
    idle: SourceStat | None = None  # 第二步：识别 / 导入的结果（inventory.good.json），at 是上次补充时间
    idle_batches: list[IdleBatch] = []  # 第二步的每一批（追加时有好几批），旧的在前
    enka: SourceStat | None = None  # 角色展柜
    # 合并后的背包（和 GET /inventory 是同一份）
    equipped_artifacts: int = 0
    equipped_weapons: int = 0
    idle_artifacts: int = 0  # 没有装备者的
    idle_weapons: int = 0
    from_mihoyo: int = 0  # 来源里有米游社的件数（圣遗物 + 武器）
    from_step2: int = 0  # 来源里有识别 / 导入的件数
    overlap: int = 0  # 两边都有、合成一件的
    stale_days: int = 0  # 上次补充闲置物品距今的天数
    stale: bool = False  # stale_days ≥ STALE_DAYS
    stale_after: int = STALE_DAYS
    upload: UploadLimits = UploadLimits()


def _stat(f: Path) -> SourceStat | None:
    if not f.exists():
        return None
    at = datetime.fromtimestamp(f.stat().st_mtime).astimezone().isoformat(timespec="seconds")
    try:
        inv = good_import.load_good(f)
    except (OSError, ValueError):
        return SourceStat(at=at)
    return SourceStat(at=at, characters=len(inv.characters), weapons=len(inv.weapons), artifacts=len(inv.artifacts))


def status(profile: GameProfile, names=None, now: datetime | None = None) -> BackpackStatus:
    out = BackpackStatus(mihoyo=_stat(profile.mihoyo_file), idle=_stat(profile.scanned_file),
                         enka=_stat(profile.dir / svc_sync.ENKA_FILE), upload=upload_limits())
    if out.idle:
        out.idle_batches = [IdleBatch(source=b.source, at=b.at, weapons=b.weapons, artifacts=b.artifacts)
                            for b in batches(profile)]
        now = now or datetime.now().astimezone()
        out.stale_days = max(0, (now - datetime.fromisoformat(out.idle.at)).days)
        out.stale = out.stale_days >= STALE_DAYS
    try:
        inv = svc_sync.load_backpack(profile)
    except ServiceError:
        return out
    out.equipped_artifacts = sum(1 for a in inv.artifacts if a.location)
    out.equipped_weapons = sum(1 for w in inv.weapons if w.location)
    out.idle_artifacts, out.idle_weapons = len(inv.artifacts) - out.equipped_artifacts, len(inv.weapons) - out.equipped_weapons
    arts, weps = sources(profile, inv, names)
    for s in [*arts, *weps]:
        step2 = any(x in (OCR, IMPORT, SCANNED) for x in s)
        out.from_mihoyo += MIHOYO in s
        out.from_step2 += step2
        out.overlap += MIHOYO in s and step2
    return out


# ---------- 上传的截图 / 录屏 ----------

def media_size(f: Path) -> tuple[int, int]:
    """截图或录屏的画面尺寸（宽, 高）。截图只读文件头；录屏用 OpenCV 读视频信息，不解码。"""
    from ..inventory import ocr

    if f.suffix.lower() in ocr.VIDEO_EXTS:
        try:
            import cv2
        except ImportError as e:
            raise ocr.OcrUnavailable("没有读录屏用的 OpenCV（OCR 依赖里带的）") from e
        cap = cv2.VideoCapture(str(f))
        try:
            if not cap.isOpened():
                raise ServiceError("invalid_input", f"{f.name} 打不开，可能不是视频或者文件不完整")
            return int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        finally:
            cap.release()
    try:
        from PIL import Image
    except ImportError as e:
        raise ocr.OcrUnavailable("没有读截图用的 Pillow（OCR 依赖里带的）") from e
    try:
        with Image.open(f) as img:
            return img.size
    except OSError as e:
        raise ServiceError("invalid_input", f"{f.name} 打不开，可能不是图片或者文件不完整") from e


def check_layout(files: list[Path]) -> None:
    """上传的截图 / 录屏必须是电脑 16:9 整屏（1080p、2K、4K 都行，等比缩放）。手机、iPad 的比例和版式都不一样，
    识别引擎会把非 16:9 的图当作已经裁好的详情面板去认，结果是一堆认不出的条目，所以在这里先拦下、说清楚。
    （已经裁好的详情面板仍可以用本机路径识别：tc inventory ocr / 页面上的「本机路径」。）"""
    from ..inventory import ocr

    bad = []
    for f in files:
        w, h = media_size(f)
        if not w or not h or not ocr.is_16_9((w, h)):
            bad.append(f"{f.name}（{w}×{h}）")
    if bad:
        more = f" 等 {len(bad)} 个" if len(bad) > 3 else ""
        raise ServiceError("invalid_input", f"{UNSUPPORTED_LAYOUT}：{'、'.join(bad[:3])}{more}不是 16:9",
                           "在电脑上截游戏全屏或窗口化 16:9 的画面再上传；手机上可以先导入 GOOD 文件")
