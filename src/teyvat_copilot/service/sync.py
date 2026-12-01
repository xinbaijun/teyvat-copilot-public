"""从米游社同步：角色、战绩、一次刷新（便笺 → 角色 → 战绩 → 活动日历 → 已有材料 → 抽卡记录 → 公开数据）、养成计算器反推已有材料；
以及米游社同步、GOOD 导入、Enka 展柜的合并。

会请求米游社的函数都要调用方给 session（service.accounts.open_session），一次命令 / 一个任务共用一个，
最多弹一次人机验证。过程信息交给 report，文字和以前 CLI 打印的一样。
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

import httpx
from pydantic import BaseModel

from .. import pubnet
from ..account.gacha_log import GachaLogError
from ..account.store import GameProfile
from ..inventory import good_import
from . import Report, ServiceError, quiet

ENKA_FILE = "enka.good.json"  # tc inventory enka 的结果，放在 UID 目录下
ASCENSION_CALCULATOR, ASCENSION_INFERRED = "养成计算器", "按等级推算"
log = logging.getLogger(__name__)


class SyncResult(BaseModel):
    uid: str
    characters: int
    weapons: int
    artifacts: int
    ascension_changed: list[str] = []  # 养成计算器更新了突破状态的角色
    ascension_source: str = ASCENSION_INFERRED  # 这次的突破次数来自哪：养成计算器 / 按等级推算
    ascension_warning: str = ""  # 要了养成计算器但没拿到（失败原因），这时按等级推算
    panel_mismatches: list[str] = []  # 本地面板和米游社面板差得多的角色（calc/panel_check.py）
    missing_names: list[str] = []  # 元数据里没有、保留中文的名字
    merged: bool = False  # 是否重新生成了合并后的背包


class CharacterExtra(BaseModel):
    """一个角色 GOOD 放不下的数据（mihoyo.extra.json 里按 GOOD key 存）。"""

    id: int = 0
    name: str = ""  # 中文名（主角带元素，「旅行者（岩）」），和角色页的名字一致
    fetter: int = 0  # 好感等级
    ascension_source: str = ASCENSION_INFERRED  # 这个角色的突破次数来源
    panel: dict[str, dict] = {}  # 米游社算好的面板：词条 key → {type, name, base, add, final}（百分比是百分数）


class SyncExtra(BaseModel):
    """角色同步时 GOOD 放不下的（存在 mihoyo.extra.json，不进 GOOD 文件，合并后的背包仍是标准 GOOD）。"""

    fetched_at: str = ""
    ascension_source: str = ASCENSION_INFERRED
    ascension_warning: str = ""
    characters: dict[str, CharacterExtra] = {}

    @classmethod
    def load(cls, profile: GameProfile) -> SyncExtra | None:
        try:
            return cls.model_validate_json(profile.mihoyo_extra_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None


class RecordsSyncResult(BaseModel):
    uid: str
    saved: list[str] = []  # 「深境螺旋 第 81 期（2026-10-16 ~ 2026-11-15）」
    errors: list[str] = []


class StepResult(BaseModel):
    name: str
    status: str  # done / failed / skipped
    detail: str = ""  # done：一句话结果（「角色 52 个」）；failed / skipped：原因


class RefreshResult(BaseModel):
    uid: str
    steps: list[StepResult] = []

    @property
    def failed(self) -> list[str]:
        """失败和因为人机验证没完成而跳过的步骤（没有可做的跳过不算）。"""
        return [s.name for s in self.steps if s.status == "failed" or
                (s.status == "skipped" and s.detail == CAPTCHA_SKIPPED)]


class HaveChange(BaseModel):
    name: str
    old: int
    new: int
    exact: bool  # False：计算器只说够用，实际至少这么多


class HaveSyncResult(BaseModel):
    plan: str
    skipped: list[str] = []
    changes: list[HaveChange] = []
    diffs: list[str] = []  # 材料需求和本地计算不一致的条目
    warnings: list[str] = []
    confirmed: bool = True  # False：用户没确认，什么都没做


def write_merged(profile: GameProfile, names, report: Report = quiet) -> Path | None:
    """米游社同步、GOOD 导入、Enka 展柜有两个以上（或只有 Enka）时，合并成 inventory.merged.good.json（GOOD key），
    顾问优先读它。展柜比米游社同步新时，展柜里的角色和装备覆盖米游社的；背包仍以 GOOD 导入为准。"""
    from ..community import enka
    from ..models import Inventory

    base, scanned, shown = profile.mihoyo_file, profile.scanned_file, profile.dir / ENKA_FILE
    if not (base.exists() and scanned.exists()) and not shown.exists():
        return None
    inv = Inventory.model_validate_json(base.read_text(encoding="utf-8")) if base.exists() else None
    if shown.exists() and (inv is None or shown.stat().st_mtime >= base.stat().st_mtime):
        e = good_import.load_good(shown)
        inv = enka.overlay(names.to_good(inv), e) if inv else e
    if scanned.exists():
        inv = good_import.merge(inv, good_import.load_good(scanned), names) if inv else good_import.load_good(scanned)
    out = profile.merged_file
    out.write_text(inv.model_dump_json(indent=2), encoding="utf-8")
    report(f"已合并米游社 / GOOD 背包 / Enka 展柜：角色 {len(inv.characters)}，武器 {len(inv.weapons)}，"
           f"圣遗物 {len(inv.artifacts)}，保存在 {out}")
    return out


def sync_profile(profile: GameProfile, meta, names, session, ascension: bool = False,
                 report: Report = quiet, ascension_optional: bool = False) -> SyncResult:
    """同步角色。ascension：另外调养成计算器 sync/avatar/list 拿真实突破次数（命令行要先征得用户同意；
    网页的全部刷新默认带上）。和角色接口用同一个会话：前面已经验证过就直接带着 challenge，计算器再要求验证时
    不会弹第二次（RecordSession 一次会话最多验证一次）。
    ascension_optional：计算器失败（接口报错、人机验证没完成）时只记一条警告、按等级推算突破次数，这一步照样成功；
    False 时把错误抛出去（tc sync --ascension）。
    GOOD 放不下的（突破次数来源、好感、米游社面板）另存 mihoyo.extra.json，再用米游社面板校验本地面板。"""
    from ..account import mihoyo

    cookies = session.cookies
    extras: dict[str, dict] = {}
    inv = asyncio.run(mihoyo.fetch_inventory(cookies, int(profile.uid), avatars=meta.avatars(), session=session,
                                             extras=extras, side_icon_file=profile.side_icon_file))
    changed, covered, warning = [], set(), ""
    if ascension:  # 战绩接口不给角色突破次数，用养成计算器的 promote_level 覆盖按等级推算的下限
        from ..account import calculator

        try:
            avatars = calculator.sync_avatars(cookies, profile.uid, profile.region, session.device_id,
                                              session.device_fp, session=session)
        except Exception as e:  # noqa: BLE001 可选时任何失败都只降级成推算
            if not ascension_optional:
                raise
            warning = f"养成计算器没拿到突破次数（{type(e).__name__}: {e}），按等级推算"
            report(f"注意：{warning}")
            log.warning("角色同步：%s", warning)
        else:
            changed = calculator.apply_ascension(inv.characters, avatars,
                                                 {i: a["Name"] for i, a in meta.avatars().items()}, covered)
            report(f"养成计算器：{len(avatars)} 个角色，更新突破状态 {len(changed)} 个"
                   + (f"：{'；'.join(changed)}" if changed else ""))
    source = ASCENSION_CALCULATOR if covered else ASCENSION_INFERRED
    good = names.to_good(inv)
    if missing := names.missing(good):
        report(f"这些名字元数据里没有，保留中文：{'、'.join(missing)}")
    out = profile.mihoyo_file
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(good.model_dump_json(indent=2), encoding="utf-8")
    extra = SyncExtra(fetched_at=datetime.now().strftime("%Y-%m-%d %H:%M"), ascension_source=source,
                      ascension_warning=warning)
    for raw, c in zip(inv.characters, good.characters):  # to_good 不改顺序，按位置把中文名对上 GOOD key
        x = extras.get(raw.key) or {}
        shown = names.to_display(c.key) if hasattr(names, "to_display") else raw.key
        extra.characters[c.key] = CharacterExtra(
            id=int(x.get("id") or 0), name=shown, fetter=int(x.get("fetter") or 0), panel=x.get("panel") or {},
            ascension_source=ASCENSION_CALCULATOR if raw.key in covered else ASCENSION_INFERRED)
    profile.mihoyo_extra_file.write_text(extra.model_dump_json(indent=2), encoding="utf-8")
    profile.touch("synced_at")
    report(f"角色 {len(good.characters)}，已装备武器 {len(good.weapons)}，已装备圣遗物 {len(good.artifacts)}，保存在 {out}")
    if ascension and covered:
        rest = len(good.characters) - len(covered)
        report(f"突破次数：{len(covered)} 个来自养成计算器" + (f"，{rest} 个按等级推算" if rest else ""))
    mismatches = panel_mismatches(good, extra, meta, names, report)
    merged = write_merged(profile, names, report)
    return SyncResult(uid=profile.uid, characters=len(good.characters), weapons=len(good.weapons),
                      artifacts=len(good.artifacts), ascension_changed=changed, missing_names=missing or [],
                      merged=merged is not None, ascension_source=source, ascension_warning=warning,
                      panel_mismatches=mismatches)


def panel_mismatches(inv, extra: SyncExtra, meta, names, report: Report = quiet) -> list[str]:
    """用米游社面板校验本地面板（calc/panel_check.py），差得多的写日志、报告，返回「胡桃：攻击力 本地 1203 / 米游社 1350」。
    校验本身出错（元数据缺字段等）不影响同步。"""
    from ..calc import panel_check

    out = []
    for c in inv.characters:
        x = extra.characters.get(c.key)
        if not x or not x.panel:
            continue
        try:
            check = panel_check.check_character(meta, inv, c, x.panel, names)
        except Exception as e:  # noqa: BLE001 校验是附带的
            log.debug("面板校验跳过 %s：%s", c.key, e)
            continue
        if check and check.large:
            line = f"{check.name}：{check.summary}"
            out.append(line)
            log.warning("面板校验：%s", line)
    if out:
        report(f"注意：{len(out)} 个角色的本地面板和米游社差得较多（可能是元数据、词条换算或装备不一致）："
               + "；".join(out[:5]) + ("……" if len(out) > 5 else ""))
    return out


def update_role(profile: GameProfile, role: dict | None) -> bool:
    """用战绩 index 的 role（昵称、冒险等阶）更新 role.json。role.json 原来只在登录时按
    getUserGameRolesByStoken 写一次，之后升级、改名，账号页一直显示登录时的值。返回是否有变化。"""
    if not role:
        return False
    nickname, level = role.get("nickname") or profile.nickname, int(role.get("level") or 0) or profile.level
    if (nickname, level) == (profile.nickname, profile.level):
        return False
    profile.nickname, profile.level = nickname, level
    profile.save()
    return True


def sync_records(profile: GameProfile, session, kinds: tuple[str, ...] | None = None,
                 report: Report = quiet) -> RecordsSyncResult:
    from ..account import records

    recs, errors = asyncio.run(records.fetch(session.cookies, int(profile.uid), kinds=kinds or records.KINDS,
                                             session=session))
    records.save(recs, profile.records_dir)
    update_role(profile, next((r.data.get("role") for r in recs if r.kind == "index"), None))
    out = RecordsSyncResult(uid=profile.uid, errors=[str(e) for e in errors])
    for r in recs:
        out.saved.append(r.title + (f"（{r.period}）" if r.period else ""))
        report(f"  {out.saved[-1]}")
    for e in errors:
        report(f"  没拉到 {e}")
    if errors and not recs:
        raise RuntimeError("战绩一项都没拉到")
    report(f"战绩 {len(recs)} 份，保存在 {profile.records_dir}")
    return out


def have_sync(p: GameProfile, plan_name: str | None, meta, confirm: Callable[[str], bool], session_factory,
              report: Report = quiet) -> HaveSyncResult:
    """照胡桃「从养成计算器刷新背包」：把计划条目交给米游社养成计算器，按返回的缺少数量反推已有材料；
    顺带把计算器的材料需求和本地计算（cultivation/calc.py）对照。
    confirm(说明) 返回是否继续；session_factory() 返回会话（确认之后才建，不确认就不换 cookie）。"""
    from collections import Counter

    from ..account import calculator
    from ..cultivation import calc, stats
    from ..cultivation.plan import Cultivation, PlanError

    data = Cultivation.load(p)
    plan = data.plan(plan_name)
    sent, skipped = calculator.plan_items(plan, meta)
    out = HaveSyncResult(plan=plan.name, skipped=list(skipped))
    for s in skipped:
        report(f"跳过 {s}")
    if not sent:
        raise PlanError(f"计划「{plan.name}」里没有能交给养成计算器的条目")
    if not confirm(f"对计划「{plan.name}」的 {len(sent)} 个条目反推已有材料，"):
        out.confirmed = False
        return out
    session = session_factory()
    result = calculator.batch_compute(session.cookies, p.uid, p.region, [x for _, x in sent],
                                      session.device_id, session.device_fp, session=session)
    from ..cultivation.plan import now_text

    by_id = {m["Id"]: m for m in meta.load("Material")}
    data.have_synced_at = now_text()
    changes, warnings = calculator.merge_have(data.have, result, by_id, data.have_info, data.have_synced_at)
    data.save(p)
    out.warnings = list(warnings)
    out.changes = [HaveChange(name=n, old=old, new=new, exact=exact) for n, old, new, exact in changes]
    for w in warnings:
        report(f"注意：{w}")
    report(f"已有材料：更新 {len(changes)} 种（UID {p.uid} 的所有计划共用）")
    for name, old, new, exact in changes:
        report(f"  {name}  {old} → {new}" + ("" if exact else "（够用，实际至少这么多）"))

    # 对照：计算器每个条目的材料需求 vs 本地计算；90 级以上（无主的命星）计算器不算，本地也按 90 截断
    exp = {b: calc.exp_value(by_id.get(b, {})) for b in calc.EXP_BOOKS}
    for (e, _), consumption in zip(sent, result.get("items") or []):
        capped = e.model_copy(update={"level_from": min(e.level_from, calculator.MAX_LEVEL),
                                      "level_to": min(e.level_to, calculator.MAX_LEVEL)})
        rows = calculator.compare(stats.entry_cost(capped, meta, exp) or Counter(),
                                  calculator.consumption_cost(consumption))
        if rows:
            out.diffs.append(e.label())
            report(f"\n材料需求不一致：{e.label()}（本地 / 计算器）")
            for i, a, b in rows:
                report(f"  {by_id.get(i, {}).get('Name', i)}  {a} / {b}")
    if out.diffs:
        report("\n本地经验书按整本算，摩拉会比计算器多几千；其他差异可能是本地消耗表有误，或突破状态不一致")
    else:
        report("材料需求和本地计算一致")
    return out


class StepSkipped(Exception):
    """这一步没有可做的（比如还没有养成计划）：记为 skipped，不算失败。"""


CAPTCHA_SKIPPED = "人机验证没有完成"  # 会话里的人机验证取消 / 超时后，后面要验证的步骤都这样跳过
# 全部刷新的步骤，按这个顺序跑：便笺最容易过时、最快，放最前面；抽卡记录翻页最慢，放米游社的最后；
# 最后一步是和账号无关的官方公告，不走米游社会话、不需要人机验证，不管缓存过没过期都重新下载
# （平时打开页面只在后台按过期时间更新，见 background.py）。胡桃元数据和秘境随程序发布（game/bundled/），不再下载
# 活动日历（本人各活动的完成情况和奖励，今日简报的活动卡用）和旅行者札记（近 3 个月原石收入，抽卡计算器按它推算收入）
# 紧跟战绩，同一个会话
REFRESH_STEPS = ("实时便笺", "角色同步", "战绩", "活动日历", "旅行者札记", "已有材料", "抽卡记录", "官方公告")


# 公开数据下载失败时：旧缓存不动，步骤说明换成 pubnet.failed 的中文说明（不显示 _ssl.c 之类的原始错误）
PUBLIC_ERRORS = (httpx.HTTPError, RuntimeError, ValueError, KeyError, TypeError)


def refresh_announcements() -> str:
    """全部刷新的「官方公告」：重新抓官方游戏公告和米游社资讯标题。"""
    from ..gacha import announce

    try:
        data = announce.refresh()
    except PUBLIC_ERRORS as e:
        raise pubnet.failed("公告", announce.SERVER, e, announce.META_DIR / "announcements.json") from e
    return f"公告 {len(data.get('anns', []))} 条"


class InventorySyncResult(BaseModel):
    items: int = 0  # 发给养成计算器的请求项
    materials: int = 0  # 反推出数量的材料种数（含没变化的）
    changes: list[HaveChange] = []
    skipped: list[str] = []
    warnings: list[str] = []


def inventory_sync(p: GameProfile, meta, names, session, report: Report = quiet) -> InventorySyncResult:
    """全部刷新的「已有材料」：不管有没有养成计划，都用养成计算器反推背包里的养成材料。
    请求覆盖账号已有的全部角色（1→90、天赋 1→10）和武器（1→满级），加上养成计划里的条目
    （account/calculator.inventory_items），只调一次 batch_compute，和别的步骤共用会话（最多一次人机验证）。
    写入规则同 have_sync（calculator.merge_have）：缺的精确覆盖；够用的只知道下限，只在原来记的更少时提高，
    手填的更大数量保留；每种材料记下来源和时间（Cultivation.have_info）。
    没有角色数据（还没同步过）时抛 StepSkipped。"""
    from ..account import calculator
    from ..cultivation.plan import Cultivation, now_text

    try:
        inv = load_backpack(p)
    except ServiceError as e:
        raise StepSkipped("还没有角色数据") from e
    data = Cultivation.load(p)
    chars = [names.to_display(c.key) if names else c.key for c in inv.characters]
    weapons = [names.to_display(w.key) if names else w.key for w in inv.weapons]
    for plan in data.plans:
        for e in plan.entries:
            (weapons if e.kind == "weapon" else chars).append(e.name)
    items, skipped = calculator.inventory_items(meta, chars, weapons)
    out = InventorySyncResult(items=len(items), skipped=skipped)
    if skipped:
        report(f"  跳过 {len(skipped)} 个：{'、'.join(skipped)}")
    if not items:
        raise StepSkipped("没有能交给养成计算器的角色或武器")
    report(f"  养成计算器：{len(items)} 项（已有角色 1→90、天赋 1→10，武器 1→满级，含养成计划条目）")
    result = calculator.batch_compute(session.cookies, p.uid, p.region, items, session.device_id, session.device_fp,
                                      session=session)
    by_id = {m["Id"]: m for m in meta.load("Material")}
    data = Cultivation.load(p)  # 请求期间用户可能在页面上改过已有材料，重新读
    data.have_synced_at = now_text()
    changes, warnings = calculator.merge_have(data.have, result, by_id, data.have_info, data.have_synced_at)
    data.save(p)
    out.materials = len(calculator.owned(result))
    out.changes = [HaveChange(name=n, old=old, new=new, exact=exact) for n, old, new, exact in changes]
    out.warnings = list(warnings)
    for w in warnings:
        report(f"  注意：{w}")
    report(f"  已有材料：反推 {out.materials} 种，变化 {len(changes)} 种（UID {p.uid} 的所有计划和培养方案共用）")
    for name, old, new, exact in changes[:20]:
        report(f"    {name}  {old} → {new}" + ("" if exact else "（够用，实际至少这么多）"))
    return out


def refresh(p: GameProfile, meta, names, icons: Callable[[], dict], session, have: bool = False,
            report: Report = quiet, step: Callable[[str, int, int], None] | None = None,
            on_step: Callable[[StepResult], None] | None = None, store=None, public: bool = False,
            ledger: bool = False, calendar: bool = False) -> RefreshResult:
    """一次刷新：实时便笺 → 角色同步 → 战绩（→ 活动日历）（→ 旅行者札记）（→ 已有材料）（→ 抽卡记录）（→ 官方公告），
    共用一个会话，最多弹一次人机验证。
    have：用养成计算器（调用方先征得同意，或者是网页版的全部刷新）：角色同步时拿真实突破次数，
    再反推背包里的养成材料（不需要养成计划，inventory_sync）；
    store：给了就最后用 stoken 生成 authkey 拉抽卡记录（不走人机验证，所以验证没完成时也照样拉）；
    public：再重新下载官方公告，不走会话，验证没完成时也照样下载。
    calendar：拉米游社活动日历（account/act_calendar，同一个会话），今日简报的活动卡用它标出完成情况和奖励；
    ledger：读旅行者札记（service/gacha.fetch_ledger，同一个会话）；失败只记这一步，计算器照旧按估算。
    按顺序跑各步，一步失败不影响后面的；人机验证没完成（取消、超时）就跳过剩下要验证的步骤，不再弹。
    step(名字, 第几步, 共几步) 在每步开始前调用，on_step(结果) 在每步结束后调用（网页版推进度、记下完成的步骤）。"""
    from ..account import note

    def show_note() -> str:
        n = note.fetch(p, icons(), session=session)
        for line in (note.resin_line(n), note.commission_line(n), note.expedition_line(n)):
            report(f"  {line}")
        report(f"已保存到 {p.note_file}（tc today 在 note.cache_minutes 分钟内直接用）")
        return note.resin_line(n)

    def roles() -> str:
        # 突破次数顺带从养成计算器拿（同一个会话，不会多弹验证）；计算器失败只警告，按等级推算
        r = sync_profile(p, meta, names, session, ascension=have, report=report, ascension_optional=True)
        text = f"角色 {r.characters} 个"
        if have:
            text += "，突破次数来自养成计算器" if r.ascension_source == ASCENSION_CALCULATOR else \
                f"，突破次数按等级推算（{r.ascension_warning or '养成计算器没有对上的角色'}）"
        if r.panel_mismatches:
            text += f"，{len(r.panel_mismatches)} 个角色面板和米游社差得较多"
        return text

    def recs() -> str:
        r = sync_records(p, session, report=report)
        return f"{len(r.saved)} 份" + (f"，{len(r.errors)} 类没拉到" if r.errors else "")

    def calendar_step() -> str:
        from ..account import act_calendar

        cal = act_calendar.fetch(p, session)
        left = sum(not e.finished for e in cal.events)
        return f"活动 {len(cal.events)} 个，{left} 个还没完成" if cal.events else "米游社活动日历里没有活动"

    def ledger_step() -> str:
        from . import gacha as svc_gacha

        r = svc_gacha.fetch_ledger(p, session, report)
        return r.income.label if r.income.source == "ledger" else f"{len(r.months)} 个月，{r.income.note}"

    def materials() -> str:
        r = inventory_sync(p, meta, names, session, report)
        return f"反推 {r.materials} 种，变化 {len(r.changes)} 种"

    def gacha() -> str:
        from . import gacha as svc_gacha

        # 刚拉过就不再拉：连着点几次全部刷新时不去撞 getGachaLog 的频率限制（-110）
        if (ago := svc_gacha.recently_fetched(p.uid)) is not None:
            raise StepSkipped(f"{max(1, round(ago))} 分钟前刚拉过，{svc_gacha.RECENT_MINUTES} 分钟内不重复拉取")
        r = svc_gacha.fetch(store, svc_gacha.authkey_url(store, p), p, report)
        n = sum(r.counts.values())
        return f"新增 {n} 条" if n else "没有新记录"

    # (名字, 函数, 要不要走会话)：抽卡记录用 authkey，不经过战绩类接口的人机验证
    steps = [("实时便笺", show_note, True), ("角色同步", roles, True), ("战绩", recs, True)]
    if calendar:
        steps.append(("活动日历", calendar_step, True))
    if ledger:
        steps.append(("旅行者札记", ledger_step, True))
    if have:
        steps.append(("已有材料", materials, True))
    if store is not None:
        steps.append(("抽卡记录", gacha, False))
    if public:  # 调用时才查模块里的函数，测试和 web/testing.py 可以替换
        steps.append(("官方公告", lambda: refresh_announcements(), False))
    out = RefreshResult(uid=p.uid)
    for i, (name, fn, needs_session) in enumerate(steps, 1):
        if step:
            step(name, i, len(steps))
        report(f"[{name}]")
        if needs_session and session.failed:
            report(f"  跳过：{CAPTCHA_SKIPPED}")
            out.steps.append(StepResult(name=name, status="skipped", detail=CAPTCHA_SKIPPED))
        else:
            try:
                out.steps.append(StepResult(name=name, status="done", detail=fn() or ""))
            except StepSkipped as e:
                report(f"  跳过：{e}")
                out.steps.append(StepResult(name=name, status="skipped", detail=str(e)))
            except Exception as e:  # noqa: BLE001 一步失败不影响后面几步
                # 这两种的消息本身就是给用户看的中文说明，不加异常类名
                detail = str(e) if isinstance(e, (pubnet.FetchFailed, GachaLogError)) else f"{type(e).__name__}: {e}"
                out.steps.append(StepResult(name=name, status="failed", detail=detail))
                report(f"  失败：{detail}")
        if on_step:
            on_step(out.steps[-1])
    return out


def full_refresh(store, p: GameProfile, meta, names, icons: Callable[[], dict], session, report: Report = quiet,
                 step: Callable[[str, int, int], None] | None = None,
                 on_step: Callable[[StepResult], None] | None = None) -> RefreshResult:
    """全部刷新（网页版所有「刷新 / 同步」按钮都是它）：REFRESH_STEPS 里的每一步，能从米游社拉的都拉一遍，
    公开数据不管过没过期都重新下载。"""
    return refresh(p, meta, names, icons, session, have=True, report=report, step=step, on_step=on_step,
                   store=store, public=True, ledger=True, calendar=True)


# ---------- 背包：GOOD 导入、扫描、Enka 展柜 ----------

NO_BACKPACK_HINT = "点「刷新」从米游社拉取，或在「背包」页导入 GOOD 文件"


def backpack_file(profile: GameProfile) -> Path | None:
    """这个 UID 的背包该读哪个文件，没有任何数据时返回 None。配队、养成、评分、培养方案、养成计划、简报、
    网页背包都经 load_backpack 走这里，规则只有一处：
    1. inventory.merged.good.json：米游社同步、GOOD 导入、Enka 展柜有两份以上（或有展柜）时的合并结果。
       任何一份来源写入后都会重新合并（write_merged），所以它存在时就是最新的；
    2. mihoyo.good.json：只同步过米游社（角色、命座、天赋最可信，只有身上的装备）；
    3. inventory.good.json：只导入过 GOOD（外部扫描器、截图识别、抓包导出），这是背包导出器的唯一产物。
    2 和 3 同时存在却没有合并结果，只会是合并之前的旧数据，这时按 2（角色数据更可信），重新同步或导入一次就会合并。"""
    return next((f for f in (profile.merged_file, profile.mihoyo_file, profile.scanned_file) if f.exists()), None)


def load_backpack(profile: GameProfile | None, inventory: Path | None = None, show_path: bool = False):
    """账号的背包（GOOD key 的 Inventory），文件按 backpack_file 的优先级选；inventory 给了时直接读这个 GOOD 文件。
    GOOD 文件里元素可变的主角只写了 Traveler / Manekin 加 element 字段的，换成 TravelerGeo 这样的 key（同米游社同步）。
    没有数据时抛 ServiceError(no_data)；show_path：提示里带上账号目录。"""
    from ..game.names import PROTAGONISTS, protagonist_key

    f = Path(inventory) if inventory else profile and backpack_file(profile)
    if not f:
        where = f"（{profile.dir} 下没有背包文件）" if profile and show_path else ""
        raise ServiceError("no_data", f"还没有角色数据{where}：先运行 tc sync，或用 tc inventory import 导入 GOOD 文件",
                           NO_BACKPACK_HINT)
    inv = good_import.load_good(f)
    for c in inv.characters:
        if c.key in PROTAGONISTS and c.element:
            c.key = protagonist_key(PROTAGONISTS[c.key], c.element.capitalize()) or c.key
    return inv


def save_scanned(profile: GameProfile, inv, names_factory, append: bool = False, report: Report = quiet,
                 source: str = "import") -> None:
    """扫描 / OCR 得到的背包存成这个 UID 的 inventory.good.json，有米游社同步或 Enka 展柜时再合并。
    append：追加到已有的扫描结果（完全相同的条目只留一个），用于分几批截图识别。
    source：这一批是识别（ocr）还是导入（import），背包页按它标每件的来源（service/backpack.py）。"""
    from ..models import Inventory
    from .backpack import record_batch

    batch = inv

    f = profile.scanned_file
    if append and f.exists():
        old = good_import.load_good(f)
        inv = Inventory(characters=old.characters + [c for c in inv.characters if c not in old.characters],
                        artifacts=old.artifacts + [a for a in inv.artifacts if a not in old.artifacts],
                        weapons=old.weapons + [w for w in inv.weapons if w not in old.weapons])
    profile.dir.mkdir(parents=True, exist_ok=True)
    f.write_text(inv.model_dump_json(indent=2), encoding="utf-8")
    record_batch(profile, batch, source, append)
    report(f"角色 {len(inv.characters)}，武器 {len(inv.weapons)}，圣遗物 {len(inv.artifacts)}，"
           f"{'追加' if append else '导入'}到 {profile.label()}")
    if profile.mihoyo_file.exists() or (profile.dir / ENKA_FILE).exists():  # 有别的来源就重新合并，合并结果不能比导入旧
        write_merged(profile, names_factory(), report)


class EnkaResult(BaseModel):
    uid: str
    player: str  # enka.player_text()
    fetched: bool  # False：用的是 ttl 内的缓存
    characters: list[str] = []
    weapons: int = 0
    artifacts: int = 0
    warnings: list[str] = []


def enka_showcase(store, uid: str, meta, names, report: Report = quiet) -> EnkaResult:
    """按 UID 读游戏内角色展柜，转成 GOOD 存到这个 UID 下并合并。网络错误抛 community.net.SourceError。"""
    from ..community import enka

    data, fetched = enka.fetch(uid)
    inv, warnings = enka.to_inventory(data, meta)
    inv = names.to_good(inv)
    profile = store.profile_for_uid(uid)
    profile.dir.mkdir(parents=True, exist_ok=True)
    out = profile.dir / ENKA_FILE
    out.write_text(inv.model_dump_json(indent=2), encoding="utf-8")
    how = "已从 Enka 拉取" if fetched else f"用缓存（Enka 的 ttl {data.get('ttl', 0)} 秒内不重复请求）"
    report(f"{enka.player_text(data)}：{how}")
    shown = [names.to_display(c.key) for c in inv.characters]
    report(f"展柜角色 {len(inv.characters)}（{'、'.join(shown)}），"
           f"武器 {len(inv.weapons)}，圣遗物 {len(inv.artifacts)}，保存在 {out}")
    if missing := names.missing(inv):
        warnings.append(f"这些名字元数据里没有，保留中文：{'、'.join(missing)}")
    for w in warnings:
        report(f"注意：{w}")
    write_merged(profile, names, report)
    return EnkaResult(uid=uid, player=enka.player_text(data), fetched=fetched, characters=shown,
                      weapons=len(inv.weapons), artifacts=len(inv.artifacts), warnings=warnings)
