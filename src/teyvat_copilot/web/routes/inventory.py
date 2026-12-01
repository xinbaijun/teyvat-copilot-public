"""背包：查看合并后的 GOOD（每件标来源）、两步的进度、导入 GOOD、截图识别（OCR，上传或本机路径）和确认、
按 UID 读 Enka 展柜、外部扫描器。

截图识别的本机路径、扫描器只接受本机绝对路径（页面上让用户确认后再提交），不提供任意文件读取接口；
上传的截图 / 录屏落在临时目录，识别完就删。结果只写进这个 UID 的目录。
"""

from __future__ import annotations

import json
import shlex
import shutil
import sys
import tempfile
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Request, UploadFile
from pydantic import BaseModel, Field

from ...inventory import good_import
from ...models import Artifact, Inventory, Weapon
from ...service import ServiceError
from ...service import backpack
from ...service import sync as svc_sync
from ..jobs import Job
from . import JobStarted, profile, start, store

router = APIRouter(prefix="/api", tags=["背包"])
MAX_UPLOAD = 20 * 1024 * 1024


def _names():
    from ...game.metadata import Metadata
    from ...game.names import Names

    return Names.load(Metadata())


class InventoryView(Inventory):
    """合并后的背包，附上 GOOD key 的中文名（页面不用自己维护对照表）。"""

    names: dict[str, str] = {}  # 出现过的套装、武器、角色（装备者）key → 中文名
    sets: dict[str, str] = {}  # 元数据里全部圣遗物套装 key → 中文名（截图识别改套装时用）
    merged_at: str = ""  # 这份背包文件的写入时间
    # 每件的来源，下标和 artifacts / weapons 一一对应：mihoyo 米游社、enka 展柜、ocr 识别、import 导入、
    # scanned 识别或导入（记来源之前的旧数据）。同一件两边都有时两个都在（service/backpack.sources）
    artifact_sources: list[list[str]] = []
    weapon_sources: list[list[str]] = []
    warnings: list[str] = []


def _names_or_none(warnings: list[str]):
    try:
        return _names()
    except Exception as e:  # noqa: BLE001 元数据拿不到时照样显示 key
        warnings.append(f"元数据加载失败（{e}），套装和武器显示英文 key")
        return None


def _set_names(names) -> dict[str, str]:
    return {k: zh for zh, k in names.good.get("set", {}).items()} if names else {}


@router.get("/inventory", response_model=InventoryView)
def inventory(request: Request, account: str | None = None):
    """合并后的背包（米游社 + GOOD 导入 + Enka 展柜），没有合并结果时用其中有的那份（service.sync.backpack_file）。"""
    p = profile(request, account)
    f = svc_sync.backpack_file(p)
    if f is None:
        raise ServiceError("no_data", "还没有背包数据", "导入 GOOD 文件，或者用截图识别")
    inv = svc_sync.load_backpack(p, f)
    warnings: list[str] = []
    names = _names_or_none(warnings)
    keys = {a.setKey for a in inv.artifacts} | {w.key for w in inv.weapons} | {c.key for c in inv.characters} \
        | {x.location for x in [*inv.artifacts, *inv.weapons] if x.location}
    arts, weps = backpack.sources(p, inv, names)
    return InventoryView(**inv.model_dump(), names={k: names.to_display(k) for k in keys} if names else {},
                         sets=_set_names(names), warnings=warnings, artifact_sources=arts, weapon_sources=weps,
                         merged_at=datetime.fromtimestamp(f.stat().st_mtime).astimezone().isoformat(timespec="seconds"))


class InventoryImportResult(BaseModel):
    characters: int
    weapons: int
    artifacts: int
    warnings: list[str] = []


@router.post("/inventory/import", response_model=InventoryImportResult)
async def import_good(file: UploadFile, request: Request, account: str | None = None, append: bool = False):
    """导入 yas / Inventory Kamera / 椰羊等导出的 GOOD 文件（≤ 20 MB）。"""
    p = profile(request, account)
    raw = await file.read(MAX_UPLOAD + 1)
    if len(raw) > MAX_UPLOAD:
        raise ServiceError("invalid_input", "文件超过 20 MB")
    warnings = []
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "in.good.json"
        f.write_bytes(raw)
        try:
            inv = good_import.load_good(f)
            if json.loads(raw).get("materials"):
                warnings.append("这个文件还带了材料数量，可以在「养成计划 → 已有材料」里导入")
        except (ValueError, KeyError, TypeError) as e:
            raise ServiceError("invalid_input", f"不是 GOOD 文件：{e}") from e
    svc_sync.save_scanned(p, inv, _names, append, source=backpack.IMPORT)
    return InventoryImportResult(characters=len(inv.characters), weapons=len(inv.weapons),
                                 artifacts=len(inv.artifacts), warnings=warnings)


class OcrIn(BaseModel):
    path: str = Field(description="截图目录、单张截图或录屏文件的本机绝对路径")
    every: float = 0.5
    include_uncertain: bool = False
    append: bool = False


class OcrReviewItem(BaseModel):
    """inventory.ocr.review() 的一条：没把握的识别结果，由用户确认或丢弃。"""

    id: str
    image: str = ""
    kind: str = ""  # artifact / weapon
    confidence: float | None = None
    issues: list[str] = []
    item: dict | None = None  # 识别出的 Artifact / Weapon（GOOD）
    ocr: str = ""  # OCR 原文


class OcrResult(BaseModel):
    recognized: int
    artifacts: int
    weapons: int
    review: list[OcrReviewItem]
    sets: dict[str, str] = {}  # 套装 key → 中文名（确认时改套装用）
    names: dict[str, str] = {}  # 待确认条目里的 key → 中文名
    warnings: list[str] = []


REVIEW_FILE = "ocr_review.json"


@router.post("/inventory/ocr", response_model=JobStarted)
def ocr(data: OcrIn, request: Request, account: str | None = None):
    """截图识别（任务）。待确认的条目默认不进 GOOD。"""
    src = Path(data.path)
    if not src.is_absolute():
        raise ServiceError("invalid_input", "只接受绝对路径")
    if not src.exists():
        raise ServiceError("invalid_input", f"{src} 不存在")
    p = profile(request, account)

    def run(job: Job) -> OcrResult:
        from ...inventory import ocr as engine

        job.progress("识别截图", 1, 1)
        recs = engine.scan(src, _catalog(), every=data.every)
        job.check()
        return _save_ocr(p, recs, data.include_uncertain, data.append, job)

    return start(request, "ocr", "截图识别", run, p)


def _catalog():
    from ...game.metadata import Metadata
    from ...game.names import Names
    from ...inventory.parse import Catalog

    meta = Metadata()
    return Catalog.load(meta, Names.load(meta))


def _save_ocr(p, recs: list, include_uncertain: bool, append: bool, job: Job) -> OcrResult:
    """识别结果写 inventory.ocr.good.json 和待确认清单，认出来的存进第二步（来源记为识别）。"""
    from ...inventory import ocr as engine

    inv = engine.to_inventory(recs, include_uncertain)
    # review() 的 ocr 是逐行的列表（parse.Recognized.raw），页面按多行文字显示
    todo = [OcrReviewItem(id=str(i), **{**x, "ocr": x["ocr"] if isinstance(x["ocr"], str) else "\n".join(x["ocr"])})
            for i, x in enumerate(engine.review(recs), 1)]
    p.dir.mkdir(parents=True, exist_ok=True)
    (p.dir / "inventory.ocr.good.json").write_text(inv.model_dump_json(indent=2), encoding="utf-8")
    (p.dir / REVIEW_FILE).write_text(json.dumps([x.model_dump() for x in todo], ensure_ascii=False, indent=2),
                                     encoding="utf-8")
    if inv.artifacts or inv.weapons:
        svc_sync.save_scanned(p, inv, _names, append, job.report, source=backpack.OCR)
    names = _names_or_none([])
    keys = {str(x.item[k]) for x in todo if x.item for k in ("setKey", "key") if x.item.get(k)}
    warnings = [] if inv.artifacts or inv.weapons or todo else [
        "没有认出任何圣遗物或武器：确认截的是背包里点开一件物品后右侧的详情界面（录屏要在每件上停半秒左右）"]
    return OcrResult(recognized=len(recs), artifacts=len(inv.artifacts), weapons=len(inv.weapons), review=todo,
                     sets=_set_names(names), names={k: names.to_display(k) for k in keys} if names else {},
                     warnings=warnings)


@router.get("/inventory/status", response_model=backpack.BackpackStatus)
def inventory_status(request: Request, account: str | None = None):
    """背包的两步做到哪了：米游社同步（身上的装备）、识别 / 导入（闲置的），合并后的统计，闲置部分多久没补。
    还没有任何数据时也返回（各项为空），页面据此显示步骤卡。"""
    p = profile(request, account)
    return backpack.status(p, _names_or_none([]))


UPLOAD_CHUNK = 1024 * 1024


@router.post("/inventory/ocr/upload", response_model=JobStarted)
async def ocr_upload(files: list[UploadFile], request: Request, account: str | None = None, append: bool = False,
                     include_uncertain: bool = False, every: float = 0.5):
    """上传截图 / 录屏识别（任务，同 POST /inventory/ocr，只是文件从页面上传）。
    截图每张 ≤ 20 MB，录屏每个 ≤ 2 GB（理由见 service/backpack.py），一次最多 500 个；只收电脑 16:9 画面，
    手机、iPad 比例在这里直接拒绝（invalid_input），不进识别。文件先存到临时目录，任务结束（含失败、取消）就删。
    done 的 result 是 OcrResult。"""
    from ...inventory import ocr as engine

    p = profile(request, account)
    if not files:
        raise ServiceError("invalid_input", "没有收到文件")
    if len(files) > backpack.MAX_FILES:
        raise ServiceError("invalid_input", f"一次最多 {backpack.MAX_FILES} 个文件，分几批上传，勾选「追加」")
    exts = engine.IMAGE_EXTS + engine.VIDEO_EXTS
    if bad := [f.filename for f in files if Path(f.filename or "").suffix.lower() not in exts]:
        raise ServiceError("invalid_input", f"不支持的文件类型：{'、'.join(map(str, bad[:3]))}",
                           f"截图支持 {' '.join(engine.IMAGE_EXTS)}，录屏支持 {' '.join(engine.VIDEO_EXTS)}")
    tmp = Path(tempfile.mkdtemp(prefix="tc-ocr-"))
    try:
        saved = []
        for i, f in enumerate(files, 1):
            name = Path(f.filename or "").name
            video = Path(name).suffix.lower() in engine.VIDEO_EXTS
            limit = backpack.MAX_VIDEO if video else backpack.MAX_IMAGE
            out = tmp / f"{i:04d}_{name}"  # 序号在前：识别按文件名排序，保持上传的顺序；也避免同名覆盖
            size = 0
            with out.open("wb") as w:
                while chunk := await f.read(UPLOAD_CHUNK):
                    size += len(chunk)
                    if size > limit:
                        raise ServiceError("invalid_input",
                                           f"{name} 超过 {limit // 2**20} MB（{'录屏' if video else '截图'}的上限）",
                                           "录屏可以分几段上传，勾选「追加」" if video else "")
                    w.write(chunk)
            saved.append(out)
        backpack.check_layout(saved)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise

    def run(job: Job) -> OcrResult:
        try:
            recs = _scan_files(saved, every, job)
            return _save_ocr(p, recs, include_uncertain, append, job)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    # 长录屏逐帧识别可能超过默认的 30 分钟：有录屏时放宽到 2 小时（中途可以在任务列表里取消）
    timeout = 2 * 3600 if any(f.suffix.lower() in engine.VIDEO_EXTS for f in saved) else None
    return start(request, "ocr", "截图识别", run, p, steps=["准备识别", "识别截图", "保存结果"], timeout=timeout)


def _scan_files(saved: list[Path], every: float, job: Job) -> list:
    """逐个文件识别，进度按文件报：「第 3/40 个：xxx.png，已认出 12 件」。去重规则同 inventory.ocr.scan。"""
    from ...inventory import ocr as engine

    job.progress("准备识别", 1, 3, "加载 OCR 模型和元数据")
    cat, eng = _catalog(), engine.Engine()
    job.step_done("准备识别")
    out: list = []

    def frames():
        for i, f in enumerate(saved, 1):
            job.progress("识别截图", 2, 3, f"第 {i}/{len(saved)} 个：{f.name.split('_', 1)[-1]}，已认出 {len(out)} 件")
            yield from engine.images(f, every)

    for name, img in engine.unique(frames()):
        job.check()
        engine.add(out, engine.recognize(img, eng, cat, name.split("_", 1)[-1]))
    job.step_done("识别截图")
    job.progress("保存结果", 3, 3, f"认出 {len(out)} 件")
    return out


class OcrConfirmIn(BaseModel):
    ids: list[str] = []  # 确认收下的
    discard: list[str] = []  # 丢弃的
    edits: dict[str, dict] = {}  # id → 页面上改过的字段（setKey / mainStatKey / level …）


@router.post("/inventory/ocr/confirm", response_model=InventoryImportResult)
def ocr_confirm(data: OcrConfirmIn, request: Request, account: str | None = None):
    """把确认过的待确认条目（可带页面上的修改）追加进背包；处理过的条目从待确认清单里去掉。"""
    p = profile(request, account)
    f = p.dir / REVIEW_FILE
    try:
        todo = [OcrReviewItem.model_validate(x) for x in json.loads(f.read_text(encoding="utf-8"))]
    except (OSError, ValueError) as e:
        raise ServiceError("no_data", "没有待确认的识别结果", "先做一次截图识别") from e
    by_id = {x.id: x for x in todo}
    if bad := [i for i in [*data.ids, *data.discard] if i not in by_id]:
        raise ServiceError("invalid_input", f"待确认清单里没有这些条目：{'、'.join(bad)}")
    inv, warnings = Inventory(source="teyvat-copilot-ocr"), []
    for i in data.ids:
        x = by_id[i]
        item = {**(x.item or {}), **data.edits.get(i, {})}
        try:
            if x.kind == "weapon":
                inv.weapons.append(Weapon.model_validate(item))
            else:
                inv.artifacts.append(Artifact.model_validate(item))
        except ValueError:
            warnings.append(f"第 {i} 条没认出完整的物品，跳过")
    if inv.artifacts or inv.weapons:
        svc_sync.save_scanned(p, inv, _names, append=True, source=backpack.OCR)
    done = set(data.ids) | set(data.discard)
    f.write_text(json.dumps([x.model_dump() for x in todo if x.id not in done], ensure_ascii=False, indent=2),
                 encoding="utf-8")
    return InventoryImportResult(characters=0, weapons=len(inv.weapons), artifacts=len(inv.artifacts),
                                 warnings=warnings)


@router.post("/inventory/enka/{uid}", response_model=JobStarted)
def enka(uid: str, request: Request):
    """按 UID 读游戏内角色展柜（任务，不需要登录；Enka 的 ttl 内不重复请求）。done 的 result 是 EnkaResult。"""
    if not uid.isdigit() or not 6 <= len(uid) <= 10:
        raise ServiceError("invalid_input", "UID 是 9~10 位数字")

    def run(job: Job):
        from ...game.metadata import Metadata
        from ...game.names import Names

        job.progress("读取展柜", 1, 1)
        meta = Metadata()
        return svc_sync.enka_showcase(store(request), uid, meta, Names.load(meta), job.report)

    return start(request, "enka", "读取角色展柜", run)


class ScannerStatus(BaseModel):
    available: bool
    reason: str = ""
    scanners: dict[str, str] = {}  # 名字 → 说明
    paths: dict[str, str] = {}  # 名字 → 上次用的可执行文件路径


@router.get("/inventory/scanners", response_model=ScannerStatus)
def scanners():
    """外部扫描器（yas / Inventory Kamera / AdeptiScanner）只能在 Windows 上用。"""
    from ...inventory import scanners as sc

    if sys.platform != "win32":
        return ScannerStatus(available=False, reason="扫描器只能在 Windows 上运行（tc inventory scan）")
    return ScannerStatus(available=True, scanners={k: v.title for k, v in sc.SCANNERS.items()}, paths=sc.remembered())


class ScanIn(BaseModel):
    scanner: str = Field(pattern="^(yas|kamera|adepti)$")
    exe: str = Field(description="扫描器可执行文件的本机绝对路径（页面先让用户确认）")
    args: str = Field("", max_length=500, description="附加参数，按命令行规则切分，不经过 shell")
    append: bool = False


@router.post("/inventory/scanners/run", response_model=JobStarted)
def scanner_run(data: ScanIn, request: Request, account: str | None = None):
    """运行用户自己下载的扫描器，等它导出 GOOD 再导入（任务，同 tc inventory scan）。
    done 的 result 是 InventoryImportResult。"""
    from ...inventory import scanners as sc

    if sys.platform != "win32":
        raise ServiceError("unavailable", "扫描器只能在 Windows 上运行")
    if not Path(data.exe).is_absolute():
        raise ServiceError("invalid_input", "只接受绝对路径")
    try:
        extra = shlex.split(data.args, posix=False)
    except ValueError as e:
        raise ServiceError("invalid_input", f"附加参数不对：{e}") from e
    p = profile(request, account)

    def run(job: Job) -> InventoryImportResult:
        job.progress("运行扫描器", 1, 2, sc.SCANNERS[data.scanner].hint)
        try:
            f = sc.run(data.scanner, data.exe, extra=extra)
        except sc.ScannerError as e:
            raise ServiceError("invalid_input", str(e)) from e
        job.step_done("运行扫描器")
        job.progress("导入 GOOD", 2, 2)
        inv = good_import.load_good(f)
        svc_sync.save_scanned(p, inv, _names, data.append, job.report, source=backpack.OCR)
        return InventoryImportResult(characters=len(inv.characters), weapons=len(inv.weapons),
                                     artifacts=len(inv.artifacts))

    return start(request, "scanner", "运行扫描器", run, p, steps=["运行扫描器", "导入 GOOD"])
