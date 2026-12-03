"""命令行入口：tc <子命令>。

取数据、调模块的胶水在 service/（网页版共用），这里只负责解析参数、确认、打印。
"""

from __future__ import annotations

import argparse
import contextlib
import json
import sys
import time
from pathlib import Path

import httpx

from . import llm, utf8_stdio
from .account import gacha_log, passport
from .account.store import LOCAL, AccountError, AccountStore, GameProfile
from .cultivation.plan import PlanError
from .gacha import planner
from .inventory import good_import, scanners
from .service import ServiceError
from .service import accounts as svc_accounts
from .service import sync as svc_sync
from .service.knowledge import HOMA_OFF

STORE = AccountStore()


def _profile(args: argparse.Namespace, optional: bool = False) -> GameProfile | None:
    """--account 指定的账号，不传就用当前账号。所有读写账号数据的命令都从这里拿路径。
    optional：一个账号都没有时返回 None（用 --inventory、只做概率计算时不需要账号）。"""
    return svc_accounts.resolve(STORE, getattr(args, "account", None), optional)


def _advice_dir(p: GameProfile | None) -> Path:
    return p.advice_dir if p else STORE.root / "advice"


def _challenge_hint(profile: GameProfile) -> None:
    """缓存的 challenge 已经超过估计有效期时提醒一句（只读本地文件，不发请求）。"""
    svc_accounts.challenge_hint(profile, print)


def _session(profile: GameProfile, solver=None):
    """一次命令里这个 UID 的战绩类请求（角色、战绩、便笺、养成计算器）共用的会话：同一个客户端、同一个 challenge。"""
    return svc_accounts.open_session(STORE, profile, solver, print)


def cmd_login(args: argparse.Namespace) -> None:
    dev = STORE.device(register=True)
    if args.from_hutao:
        from getpass import getpass

        account = passport.account_from_cookie(getpass("粘贴胡桃「复制 Cookie」的内容（输入不显示）："), dev.device_id, dev.device_fp)
    elif args.mobile:
        session = passport.MobileLoginSession()
        with httpx.Client(timeout=15) as client:
            action_type = passport.send_mobile_captcha(args.mobile, dev, client=client, session=session)
            print("短信已发送")
            account = passport.login_by_mobile(args.mobile, input("短信验证码：").strip(), action_type, dev,
                                               client=client, session=session)
    else:
        from .account import qr_login

        with qr_login.make_ui(args.qr_terminal, args.qr_image) as ui:
            account = passport.login_by_qr(dev, ui, timeout=args.qr_timeout, interval=args.qr_interval)
    _, _, profiles = svc_accounts.finish_login(STORE, account, print)
    for i, p in enumerate(profiles):
        print(f"[{i}] {p.nickname}  UID {p.uid}  {p.region_name}  Lv.{p.level}")
    p = profiles[int(input("选择当前使用的 UID 序号（其他的也都记下了）：") or 0)] if len(profiles) > 1 else profiles[0]
    STORE.set_current(p)
    print(f"当前账号：{p.label()}，用 tc account list 查看全部账号")


def cmd_account_list(args: argparse.Namespace) -> None:
    """只显示 aid、昵称、UID、服务器和同步时间，不显示任何凭证。"""
    profiles = STORE.profiles()
    if not profiles:
        print("还没有账号，先运行 tc login")
        return
    cur = STORE.current(profiles)
    aid = None
    for p in profiles:
        if p.aid != aid:
            aid = p.aid
            print(f"米游社账号 {aid}" if aid != LOCAL else "未登录米游社（只拉过抽卡记录）")
        if not p.uid:
            print("    还没有选择 UID（运行 tc doctor 或重新 tc login）")
            continue
        mark = "*" if cur and p.key == cur.key else " "
        name = p.nickname + (f"（备注：{p.remark}）" if p.remark else "")
        print(f"  {mark} UID {p.uid}  {name or '-'}  {p.region_name or p.region or '服务器未知'}"
              f"  角色同步 {p.synced_at or '-'}  抽卡记录 {p.gacha_at or '-'}")
    print("* 为当前账号；切换用 tc account use <昵称|UID|aid>")


def cmd_account_use(args: argparse.Namespace) -> None:
    p = svc_accounts.use(STORE, args.name)
    print(f"当前账号：{p.label()}")


def cmd_account_rename(args: argparse.Namespace) -> None:
    p = svc_accounts.rename(STORE, args.name, args.remark)
    print(f"已设置备注名：{p.label()}")


def cmd_account_export(args: argparse.Namespace) -> None:
    """导出练度文本（不含 UID、昵称），贴给任何外部 AI。"""
    from .service.account_context import export

    r = export(_profile(args), args.format, args.brief, args.character)
    if args.output:
        Path(args.output).write_text(r.text, encoding="utf-8")
        print(f"已写入 {args.output}（{r.characters} 个角色，{r.chars} 字）")
    else:
        print(r.text, end="")


def cmd_account_remove(args: argparse.Namespace) -> None:
    p, whole, what = svc_accounts.removal(STORE, args.name)  # 按 aid 指定时删除整个米游社账号
    if not args.yes and input(f"将删除{what}。确认删除？[y/N] ").strip().lower() not in ("y", "yes"):
        print("已取消")
        return
    STORE.remove(p, whole)
    print(f"已删除{what}")


def cmd_doctor(args: argparse.Namespace) -> None:
    """登录后逐步检查各个接口，定位是哪一步失败。"""
    r = svc_accounts.doctor(STORE, args.account, print)
    print("LK2 相关失败（retcode -10001 等）多半是盐或 App 版本过期：设置 TC_MYS_APP_VERSION / TC_MYS_SALT_LK2 再试")
    print("人机验证 challenge 有效期（只按本地记录统计）：")
    for line in r.challenge_stats:
        print(f"  {line}")


def _names(meta=None):
    from .game.metadata import Metadata
    from .game.names import Names

    return Names.load(meta or Metadata())


ENKA_FILE = svc_sync.ENKA_FILE  # tc inventory enka 的结果，放在 UID 目录下


def write_merged(profile: GameProfile, names) -> Path | None:
    """米游社同步、GOOD 导入、Enka 展柜合并成 inventory.merged.good.json（见 service/sync.write_merged）。"""
    return svc_sync.write_merged(profile, names, print)


def for_all(fn, title: str) -> None:
    """--all：对所有登录过米游社的 UID 依次执行 fn(profile)，一个失败不影响其他的，最后汇总。"""
    profiles = svc_accounts.login_profiles(STORE)
    failed = []
    for p in profiles:
        print(f"\n===== {title}：{p.label()} =====")
        try:
            fn(p)
        except Exception as e:  # noqa: BLE001 一个账号失败（凭证过期、要人机验证等）不影响其他账号
            print(f"失败：{type(e).__name__}: {e}")
            failed.append(p)
    print(f"\n{title}：成功 {len(profiles) - len(failed)} 个"
          + (f"，失败 {len(failed)} 个（{'、'.join(p.label() for p in failed)}）" if failed else ""))
    if failed:
        raise SystemExit(1)


def _confirm_calculator(args: argparse.Namespace, what: str) -> bool:
    """养成计算器是可选功能：先说清楚会调用什么，用户确认后才执行，--yes 跳过。"""
    print(f"{what}会调用米游社养成计算器接口，可能触发人机验证（需要你在浏览器里完成）。")
    if args.yes or input("继续？[y/N] ").strip().lower() in ("y", "yes"):
        return True
    print("已取消")
    return False


def cmd_sync(args: argparse.Namespace) -> None:
    from .game.metadata import Metadata

    if args.ascension and not _confirm_calculator(args, "--ascension 同步角色突破状态"):
        args.ascension = False
    meta = Metadata()
    names = _names(meta)

    def run(p: GameProfile) -> None:
        session = sync_profile(p, meta, names, args.ascension)
        if args.records:
            sync_records(p, session=session)  # 和角色同步共用 challenge，最多验证一次

    if args.all:
        for_all(run, "同步角色")
    else:
        run(_profile(args))


def sync_profile(profile: GameProfile, meta, names, ascension: bool = False, session=None):
    """同步角色，返回用到的会话（tc sync --records、tc refresh 接着给后面的请求用）。"""
    session = session or _session(profile)
    svc_sync.sync_profile(profile, meta, names, session, ascension, print)
    return session

# ---------- 战绩 ----------

def _avatar_names(meta=None) -> dict[int, str]:
    """角色 id → 中文名（深渊战绩只给 id）。元数据拿不到时返回空，显示成「角色 <id>」。"""
    from .service.advise import avatar_names

    return avatar_names(meta)


def sync_records(profile: GameProfile, kinds: tuple[str, ...] | None = None, session=None) -> None:
    svc_sync.sync_records(profile, session or _session(profile), kinds, print)


def cmd_records_sync(args: argparse.Namespace) -> None:
    kinds = tuple(k for k in ("abyss", "theater", "stygian", "index") if getattr(args, k)) or None
    if args.all:
        for_all(lambda p: sync_records(p, kinds), "同步战绩")
    else:
        sync_records(_profile(args), kinds)


def cmd_records_show(args: argparse.Namespace) -> None:
    from .account import records

    profiles = [p for p in STORE.profiles() if p.uid] if args.all else [_profile(args)]
    names = _avatar_names() if args.kind != "index" else {}
    for p in profiles:
        if args.all:
            print(f"\n===== {p.label()} =====")
        try:
            r = records.pick(records.load(p.records_dir, args.kind), "本期" if args.kind == "index" else args.period)
        except ValueError as e:
            raise SystemExit(f"错误：{e}") from e
        if r is None:
            print(f"没有{args.period if args.kind != 'index' else ''}{records.KIND_NAMES[args.kind]}战绩：先运行 tc records sync")
        elif args.json:
            print(json.dumps(r.data, ensure_ascii=False, indent=2))
        else:
            print("\n".join(records.describe(r, names)))


def cmd_gacha_fetch(args: argparse.Namespace) -> None:
    from .service import gacha

    if args.all:
        if args.url or args.game_dir:
            raise SystemExit("--all 只能用米游社账号生成 authkey，不能和 --url / --game-dir 一起用")
        for_all(lambda p: fetch_gacha(gacha.authkey_url(STORE, p), p), "拉取抽卡记录")
    elif args.url:
        fetch_gacha(args.url)
    elif args.game_dir:
        fetch_gacha(gacha_log.extract_gacha_url(gacha_log.find_cache_file(Path(args.game_dir)).read_bytes()))
    else:
        p = _profile(args)
        fetch_gacha(gacha.authkey_url(STORE, p), p)


def fetch_gacha(url: str, profile: GameProfile | None = None) -> None:
    """拉取全部卡池，按记录里的 UID 存到对应账号下（--url / --game-dir 拉的不一定是当前账号）。"""
    from .service import gacha

    gacha.fetch(STORE, url, profile, print)


def _gacha_resources(args: argparse.Namespace):
    """gacha-plan 的资源参数。--char-pity / --char-guaranteed / --weapon-pity 一个都没给时从已导出的 UIGF 读保底，
    给了任何一个就全按参数（没给的按 0）。"""
    from .gacha.schema import Resources
    from .service import gacha

    res = Resources(primogems=args.primogems, fates=args.fates, starglitter=args.starglitter, welkin=args.welkin,
                    stardust=args.stardust, stardust_redeemed=args.stardust_redeemed, refund=not args.no_refund,
                    four_star=args.four_star, days=args.days if args.days or not args.advise else None,
                    char_pity=args.char_pity or 0, char_guaranteed=args.char_guaranteed,
                    weapon_pity=args.weapon_pity or 0, weapon_fate=args.weapon_fate)
    if args.char_pity is None and args.weapon_pity is None and not args.char_guaranteed:
        if args.uigf and not Path(args.uigf).exists():
            raise SystemExit(f"找不到抽卡记录文件 {args.uigf}")
        gacha.pity_from(None if args.uigf else _profile(args, optional=True), Path(args.uigf) if args.uigf else None,
                        res)
    return res


def print_gacha_result(r) -> None:
    print(f"\n===== {'本地规则' if r.mode == 'local' else 'AI'} 抽卡建议：{r.data_version} =====")
    print(f"现有资源：{r.resources or f'{r.pulls} 抽'}；{r.pity}")
    for b in r.banners:
        print(f"  卡池：{b}")
    for g in r.gaps:
        print(f"缺口：{g}")
    for it in r.items:
        prob = f"，概率 {it.probability:.1%}（{it.pulls} 抽）" if it.probability is not None else ""
        flag = "【校验未通过】" if it.status == "invalid" else ""
        print(f"\n[{it.verdict}] {it.target}{flag}  {it.banner}{prob}\n  理由：{it.reason}")
    for w in r.warnings:
        print(f"注意：{w}")
    print(f"依据：{'；'.join(r.sources)}")


def cmd_gacha_advise(args: argparse.Namespace, res) -> None:
    from .service import gacha

    profile = _profile(args, optional=bool(args.inventory))
    try:
        inv = gacha.load_inventory(profile, Path(args.inventory) if args.inventory else None, show_path=True)
    except ServiceError as e:
        raise SystemExit(e.message) from e
    out_dir = _advice_dir(profile)
    modes = ["local", "ai"] if args.mode == "both" else [args.mode]
    gacha.advise(inv, res, modes, args.target, args.months, out_dir, print, on_result=print_gacha_result)
    print(f"\n完整结果保存在 {out_dir}")


def cmd_banners(args: argparse.Namespace) -> None:
    from .service import gacha

    if args.history:
        h = gacha.banner_history(args.history, args.months, args.predict)
        print(h.summary)
        for b in h.history.banners:
            print(f"  {b.line()}")
        if h.rerun:
            print(h.rerun_summary)
            for p, x in h.rerun.windows:
                print(f"  {p.line()}：{x:.0%}")
        return
    v = gacha.banners(args.months, args.predict, args.recent, args.top)
    for title, group in (("当前", v.current), ("即将开放", v.upcoming), ("最近", v.recent)):
        print(f"\n[{title}]")
        for b in group:
            print(f"  {b.line()}")
        if not group and title == "即将开放":
            print("  元数据和官方公告里都还没有（元数据一般在开放前 2 天左右更新，卡池公告提前 2~5 天）")
    if args.predict:
        print(f"\n[预测] 按版本日历推算 {args.months} 个月内各期，每期列复刻概率最高的 {args.top} 个限定五星"
              "（按历史复刻间隔估计，不是官方信息；每期通常还有新角色）")
        for pr in v.predictions:
            print(f"  {pr.phase.line()}：" + "、".join(f"{n} {x:.0%}" for n, x in pr.items))
    for w in v.warnings:
        print(f"注意：{w}")


# ---------- 实时便笺、今日简报 ----------

def _login_profiles(args: argparse.Namespace) -> list[GameProfile]:
    """--all 时是所有登录过米游社的 UID，否则是 --account 指定的或当前账号。"""
    if not args.all:
        return [_profile(args)]
    return svc_accounts.login_profiles(STORE)


def _stderr(message: str) -> None:
    print(message, file=sys.stderr)


def _side_icons(meta) -> dict[str, str]:
    """派遣角色头像 → 中文名；元数据拿不到时派遣显示头像文件名，不影响便笺。"""
    from .service.briefing import side_icons

    return side_icons(meta, _stderr)


def cmd_note(args: argparse.Namespace) -> None:
    from .account import note
    from .game.metadata import Metadata
    from .service.briefing import fetch_note

    profiles = _login_profiles(args)
    icons = _side_icons(Metadata())
    if args.json:
        out = []
        for p in profiles:
            try:
                with contextlib.redirect_stdout(sys.stderr):  # 人机验证的提示不混进 JSON
                    n = fetch_note(p, icons, report=print)
                out.append({"account": p.label(), "uid": p.uid, "note": n.model_dump(mode="json")})
            except Exception as e:  # noqa: BLE001 一个账号失败不影响其他账号
                out.append({"account": p.label(), "uid": p.uid, "error": f"{type(e).__name__}: {e}"})
        print(json.dumps(out if args.all else out[0], ensure_ascii=False, indent=2))
        return

    def show(p: GameProfile) -> None:
        n = fetch_note(p, icons, report=print)
        print(f"实时便笺 {n.fetched_at.astimezone(note.CN):%Y-%m-%d %H:%M}")
        for line in note.lines(n):
            print(f"  {line}")

    if args.all:
        for_all(show, "实时便笺")
    else:
        show(profiles[0])


def cmd_today(args: argparse.Namespace) -> None:
    from datetime import datetime

    from .account.note import CN
    from .briefing import render
    from .game.metadata import Metadata
    from .service.briefing import briefing, shared_sources

    profiles = _login_profiles(args) if args.all else [_profile(args, optional=True)]
    meta = Metadata()
    now = datetime.now(CN)
    shared = shared_sources(meta, _stderr)
    if args.json:
        with contextlib.redirect_stdout(sys.stderr):  # 人机验证的提示不混进 JSON
            out = [briefing(p, meta, now, shared, not args.no_note, args.fresh, report=print).model_dump(mode="json")
                   for p in profiles]
        print(json.dumps(out if args.all else out[0], ensure_ascii=False, indent=2))
        return
    first = None
    for p in profiles:
        b = briefing(p, meta, now, shared, not args.no_note, args.fresh, report=print)
        first = first or b
        print(render.header(b))
        print(render.render(b, render.PERSONAL if args.all else render.PERSONAL + render.SHARED))
    if args.all and first:
        print("\n===== 所有账号共用 =====")
        print(render.render(first, render.SHARED))


def cmd_refresh(args: argparse.Namespace) -> None:
    """一次刷新：实时便笺 → 角色同步 → 战绩 → 活动日历（→ 已有材料），共用一个会话，最多弹一次人机验证。"""
    from functools import cache

    from .game.metadata import Metadata

    if args.have and not _confirm_calculator(args, "--have 用所有养成计划反推已有材料，"):
        args.have = False
    meta = Metadata()
    names = _names(meta)
    icons = cache(lambda: _side_icons(meta))

    def run(p: GameProfile) -> None:
        refresh_profile(p, meta, names, icons, have=args.have)

    if args.all:
        for_all(run, "刷新")
    else:
        run(_profile(args))


def refresh_profile(p: GameProfile, meta, names, icons, have: bool = False) -> None:
    """按顺序跑各步，一步失败不影响后面的；人机验证没完成（取消、超时）就跳过剩下的，不再弹。"""
    r = svc_sync.refresh(p, meta, names, icons, _session(p), have, print, calendar=True)
    if r.failed:
        raise RuntimeError(f"没完成：{'、'.join(r.failed)}")


def _plan_refund(args: argparse.Namespace, res):
    """不加 --advise 时的返还模型：有角色数据（--inventory 或账号的背包）就按命座算，没有按 --four-star 假设。
    返回 (Refund 或 None, 说明)。"""
    from .service import gacha

    p = None if args.inventory else _profile(args, optional=True)
    f = Path(args.inventory) if args.inventory else p and svc_sync.backpack_file(p)
    return gacha.plan_refund(res, f, args.char_copies, args.weapon_copies)


def cmd_gacha_plan(args: argparse.Namespace) -> None:
    res = _gacha_resources(args)
    if res.pity_source != "参数":
        from .gacha.local import pity_text

        print(f"保底状态：{pity_text(res)}")
        for n in res.pity_notes:
            print(f"注意：{n}")
    if args.advise:
        cmd_gacha_advise(args, res)
        return
    from .service import gacha

    refund, notes = _plan_refund(args, res)
    r = gacha.plan(res, args.days, args.char_copies, args.weapon_copies, refund, notes,
                   getattr(args, "chronicled_copies", 0) or 0, _topup(args))
    print(f"可用 {r.pulls.total} 抽{r.pulls.extra}，含 {args.days} 天收入估算" + ("和充值" if r.topup else ""))
    print(f"  分项：{r.pulls.text}")
    t = r.topup
    if t:
        print(f"  充值 {t.yuan:,} 元 ≈ {t.primogems:,} 原石" + (f" + {t.fates} 纠缠之缘" if t.fates else "")
              + f" ≈ {t.pulls} 抽：" + "；".join(t.lines))
    for n in r.notes + (t.notes if t else []):
        print(f"注意：{n}")
    for g in r.goals:
        print(f"{g.kind} ×{g.copies}：50% 需 {g.p50} 抽，90% 需 {g.p90} 抽，最坏 {g.worst} 抽")
    if r.success is not None:
        if t and t.success_without is not None:
            print(f"按顺序全部达成的概率：不充值 {t.success_without:.1%}；充值 {t.yuan:,} 元后 {r.success:.1%}"
                  f"（+{(r.success - t.success_without) * 100:.1f} 个百分点）")
        else:
            print(f"按顺序全部达成的概率：{r.success:.1%}")


def _topup(args: argparse.Namespace):
    """--topup 648,98 / --topup-custom / --first-double / --buy-welkin / --battle-pass → gacha.topup.TopUp；都没给时 None。"""
    from .gacha.topup import TopUp

    def ints(s: str | None) -> list[int]:
        return [int(x) for x in (s or "").replace("，", ",").split(",") if x.strip()]

    tiers: dict[int, int] = {}
    for k in ints(getattr(args, "topup", None)):
        tiers[k] = tiers.get(k, 0) + 1
    try:
        t = TopUp(tiers=tiers, custom_yuan=getattr(args, "topup_custom", 0) or 0,
                  first_double=ints(getattr(args, "first_double", None)),
                  welkin=getattr(args, "buy_welkin", 0) or 0, battle_pass=bool(getattr(args, "battle_pass", False)))
    except ValueError as e:
        raise SystemExit(f"充值参数不对：{e}") from e
    return None if t.empty else t


def cmd_inventory_import(args: argparse.Namespace) -> None:
    profile = _profile(args)
    inv = good_import.load_good(Path(args.file))
    save_scanned(profile, inv, getattr(args, "append", False))
    if json.loads(Path(args.file).read_text(encoding="utf-8")).get("materials"):
        print(f"这个文件还带了材料数量，可以用 tc plan have-import {args.file} 导入养成计划的已有材料")


def save_scanned(profile: GameProfile, inv, append: bool = False, source: str = "import") -> None:
    """扫描 / OCR 得到的背包存成这个 UID 的 inventory.good.json，有米游社同步或 Enka 展柜时再合并。
    append：追加到已有的扫描结果（完全相同的条目只留一个），用于分几批截图识别。
    source：识别（ocr）还是导入（import），背包页标来源用（service/backpack.py）。"""
    svc_sync.save_scanned(profile, inv, _names, append, print, source)

def _ocr_catalog():
    from .game.metadata import Metadata
    from .inventory.parse import Catalog

    meta = Metadata()
    return Catalog.load(meta, _names(meta))


def cmd_inventory_ocr(args: argparse.Namespace) -> None:
    from .inventory import ocr

    profile = _profile(args)
    src = Path(args.src)
    if not src.exists():
        raise SystemExit(f"错误：{src} 不存在")
    try:
        recs = ocr.scan(src, _ocr_catalog(), every=args.every)
    except ocr.OcrUnavailable as e:
        raise SystemExit(f"错误：{e}") from e
    print(f"识别 {len(recs)} 张：", end="")
    _save_ocr(profile, recs, args)


def _save_ocr(profile: GameProfile, recs: list, args: argparse.Namespace, partial: str = "") -> None:
    """OCR / 自动扫描的结果：写 inventory.ocr.good.json 和待确认清单 ocr_review.json，认出来的再导入背包。
    partial（不完整的原因，自动扫描中途停止 / 中断 / 只扫了一部分时）：结果另存成 inventory.ocr.partial.good.json，
    不导入、不动账号里的背包（以前中断的扫描会拿半份结果把完整的背包覆盖掉）。"""
    from .inventory import ocr

    inv = ocr.to_inventory(recs, args.include_uncertain)
    todo = ocr.review(recs)
    profile.dir.mkdir(parents=True, exist_ok=True)
    stem = "inventory.ocr.partial" if partial else "inventory.ocr"
    out, review_file = profile.dir / f"{stem}.good.json", profile.dir / ("ocr_review.partial.json" if partial else "ocr_review.json")
    out.write_text(inv.model_dump_json(indent=2), encoding="utf-8")
    review_file.write_text(json.dumps(todo, ensure_ascii=False, indent=2), encoding="utf-8")
    print((f"角色 {len(inv.characters)}，" if inv.characters else "")
          + f"圣遗物 {len(inv.artifacts)}，武器 {len(inv.weapons)}，待确认 {len(todo)} 件"
          + ("（已一并收进 GOOD）" if args.include_uncertain and todo else ""))
    for r in todo[:20]:
        print(f"  {r['image']}（置信度 {r['confidence']:.2f}）：{'；'.join(r['issues'])}")
    if todo:
        print(f"待确认清单：{review_file}（含 OCR 原文）；改好后可以写进 GOOD 文件，再 tc inventory import")
    print(f"识别结果：{out}")
    if partial:
        print(f"这次扫描不完整（{partial}），结果没有导入、账号里的背包没动；"
              f"确认要用的话：tc inventory import {out}{'' if args.append else ' --append'}")
        return
    if inv.artifacts or inv.weapons or inv.characters:
        save_scanned(profile, inv, args.append, "ocr")


def cmd_inventory_autoscan(args: argparse.Namespace) -> None:
    """Windows 上自动扫描背包（圣遗物、武器）和角色界面并识别。默认从大世界开始一条龙：按 B 开背包、切页签、
    拉到最上面、逐格扫，关背包、按 C 扫角色，最后合并成一份结果。默认关闭：要显式运行这个子命令，
    并确认风险说明（--yes 跳过）。"""
    from .inventory import autorun, autoscan, character, grid, ocr, window

    profile = _profile(args)
    kinds = list(autorun.KINDS) if args.kind == "all" else [args.kind]
    nav = not args.no_nav
    if not nav and len(kinds) > 1:
        raise SystemExit("错误：--no-nav 时要用 --kind 指定一类（artifact / weapon / character），并先手动打开对应界面")
    dump = Path(args.dump) if args.dump else None
    if not args.calibrate:
        print(autoscan.RISK.format(key=args.stop_key.capitalize(),
                                   prepare=autoscan.PREPARE_NAV if nav else autoscan.PREPARE[kinds[0]]))
        if args.check_nav:
            print("--check-nav：只走一遍导航（开背包、切页签、拉到顶、关背包、开角色界面、回大世界），不点物品、不识别")
        if not args.yes and input("确认开始？输入 y 继续：").strip().lower() not in ("y", "yes"):
            raise SystemExit("已取消")
    try:
        # 先加载 OCR 模型和元数据（要几秒），再把游戏切到前台
        cat = ccat = None
        if not args.calibrate:
            if not args.check_nav and set(kinds) & {"artifact", "weapon"}:
                cat = _ocr_catalog()
            if "character" in kinds:
                ccat = _character_catalog()
            if not args.check_nav or ccat is not None:
                _make_engine(ocr, 1)  # 没装 OCR 依赖时尽早报错（扫描时每个 OCR 线程各自建一个）
        backend = window.WindowsBackend(stop_key=args.stop_key)
        if not ocr.is_16_9(backend.size):
            raise grid.UnsupportedResolution(f"不支持 {backend.size[0]}×{backend.size[1]}：只支持 16:9")
    except (ocr.OcrUnavailable, window.WindowUnavailable, grid.UnsupportedResolution) as e:
        raise SystemExit(f"错误：{e}") from e
    if args.calibrate:
        _autoscan_calibrate(backend, kinds, dump or profile.dir / "autoscan")
        return
    if not window.is_admin():
        print("提示：当前终端不是管理员权限。游戏以管理员权限运行时点击和按键会发不进去，导航第一步就会停下")
    if args.check_nav:
        _autoscan_check_nav(backend, kinds, ccat, dump or profile.dir / "autoscan" / "check_nav")
        return
    opts = autorun.AutoOptions(
        nav=nav, workers=args.ocr_workers, min_rarity=args.min_rarity, max_items=args.max_items, dump=dump,
        scan=autoscan.Options(interval=args.interval, max_wait=args.max_wait, scroll_delay=args.scroll_delay,
                              max_items=args.max_items),
        chars=character.Options(max_chars=args.max_items))
    started = time.monotonic()
    out = autorun.run(backend, kinds, lambda: _make_engine(ocr, args.ocr_threads), cat, ccat, opts)
    elapsed = time.monotonic() - started
    n_items = len(out.recs)
    print(f"总耗时 {elapsed:.0f} s，{n_items} 件 / 个，平均 {elapsed / max(1, n_items) * 1000:.0f} ms")
    # 只有三类都完整扫完才导入（替换）账号里的背包；停止、中断、--max-items、只扫一类都算不完整，另存不导入
    missing = [autorun.PAGES[k] for k in autorun.KINDS if k not in out.complete]
    partial = ""
    if out.stopped or out.failed:
        partial = "中途停止" if out.stopped else "扫描中断"
    elif missing and not args.append:
        partial = f"没有完整扫完：{'、'.join(missing)}"
    print(f"识别 {len(out.recs)} 件 / 个：", end="")  # 已经识别的结果照常保存
    _save_ocr(profile, out.recs, args, partial)
    if out.failed:
        raise SystemExit("扫描没有走完（见上面的导航失败 / 扫描中断），已经识别的结果已保存；"
                         "可以先用 --check-nav 核对导航，或者 --no-nav 手动打开界面后单独扫一类")


def _make_engine(ocr, threads: int):
    """OCR 引擎，限定 onnxruntime 线程数（见 inventory/pipeline.py）。测试里 ocr.Engine 会换成不收参数的假引擎。"""
    try:
        return ocr.Engine(threads=threads)
    except TypeError:
        return ocr.Engine()


def _autoscan_calibrate(backend, kinds: list[str], dump: Path) -> None:
    """只截一张图、画出版式和导航取色的位置，不点击、不按键：给用户核对坐标，校准时把图发回来。"""
    from .inventory import character, grid, navigate

    dump.mkdir(parents=True, exist_ok=True)
    img = backend.capture()
    img.save(dump / "calibrate_raw.png")
    p = navigate.probe(img)
    if p.world:
        where = "大世界"
    elif p.tab:
        where = f"背包「{navigate.TAB_NAMES[p.tab]}」页"
    elif p.backpack:
        where = "背包（页签没认出来）"
    else:
        where = "不是大世界也不是背包（可能是角色界面）"
    navigate.draw(img).save(dump / "calibrate_nav.png")
    files = ["calibrate_raw.png", "calibrate_nav.png"]
    for kind in kinds:
        out = character.draw(img) if kind == "character" else grid.Grid(backend.size, kind).draw(img)
        out.save(dump / f"calibrate_{kind}_grid.png")
        files.append(f"calibrate_{kind}_grid.png")
    print(f"游戏窗口客户区 {backend.size[0]}×{backend.size[1]}，现在看起来在：{where}")
    print(f"导航取色：{p.describe()}")
    print(f"截图和版式图在 {dump}（{'、'.join(files)}）。calibrate_nav.png：青色圆环应该套在页签和右上角关闭按钮外圈、"
          "品红点在左上角派蒙图标上、橙点在「5 星圣遗物」开关上；背包截图核对绿框是不是正好框住每一格、青框是不是详情面板；"
          "角色界面截图核对红框是不是框住名字、等级和天赋等级，绿圈是不是套住命座图标")
    if img.convert("L").getextrema()[1] < 16:
        print("截图是全黑的：独占全屏时可能截不到画面，请把游戏改成窗口化或无边框全屏")


def _autoscan_check_nav(backend, kinds: list[str], ccat, dump: Path) -> None:
    """只走导航不扫：每一步截图存下来、打印取色，确认在这个分辨率下每一步都能认出来。"""
    from .inventory import autoscan, character, navigate, ocr

    dump.mkdir(parents=True, exist_ok=True)
    engine = _make_engine(ocr, 2) if "character" in kinds else None
    nav = navigate.Navigator(backend, char_screen=lambda f: character.read_name(f, engine, ccat),
                             attributes=lambda f: character.is_attributes(f, engine))
    step = 0

    def shot(name: str) -> None:
        nonlocal step
        step += 1
        img = backend.capture()
        navigate.draw(img).save(dump / f"{step:02d}_{name}.png")
        print(f"  通过：{name}（{navigate.probe(img).describe()}）")

    try:
        nav.to_world()
        shot("大世界")
        for kind in kinds:
            if kind == "character":
                nav.open_characters()
                shot("角色界面属性页")
                continue
            nav.open_backpack(kind)
            shot(f"背包{navigate.TAB_NAMES[kind]}页")
            scanner = autoscan.Scanner(backend, kind)
            scanner.mouse = nav.mouse
            nav.scroll_to_top(scanner)
            nav.mouse = scanner.mouse
            shot(f"{navigate.TAB_NAMES[kind]}页已在最上面")
        nav.close()
        shot("回到大世界")
        print(f"导航检查通过，每一步的截图在 {dump}")
    except (navigate.NavError, autoscan.Stopped) as e:
        print(f"导航检查没通过：{e}")
        img = backend.capture()
        img.save(dump / f"{step + 1:02d}_failed_raw.png")
        navigate.draw(img).save(dump / f"{step + 1:02d}_failed.png")
        raise SystemExit(f"卡住时的截图在 {dump}，可以发回来校准") from e


def cmd_inventory_capture(args: argparse.Namespace) -> None:
    """抓包导入（默认关闭）：pktmon 抓登录时的数据包，或解析已有的 pcapng / 解密好的消息文件，转成 GOOD 导入。"""
    import time

    from .game.metadata import Metadata
    from .inventory import capture
    from .inventory.capture import export, pcap, pktmon
    from .inventory.capture import keys as capture_keys

    profile = _profile(args)
    dump = Path(args.dump) if args.dump else None
    try:
        if args.payloads:
            files = [f for p in map(Path, args.payloads) for f in (sorted(p.glob("*.bin")) if p.is_dir() else [p])]
            res = capture.from_payloads(files)
        else:
            keys = capture_keys.load([Path(k) for k in args.keys] if args.keys else None)
            print(f"密钥：{keys.summary()}")
            src, temp = (Path(args.pcap) if args.pcap else None), []
            if src is None:
                print(capture.RISK)
                print(capture.STEPS)
                if not args.yes and input("确认开始？输入 y 继续：").strip().lower() not in ("y", "yes"):
                    raise SystemExit("已取消")
                work = profile.dir / "capture"
                stamp = time.strftime("%Y%m%d-%H%M%S")
                etl, src = work / f"{stamp}.etl", work / f"{stamp}.pcapng"
                temp = [etl, src]

                def wait() -> None:
                    if args.duration:
                        print(f"现在启动游戏并登录；{args.duration:g} 秒后自动结束")
                        time.sleep(args.duration)
                    else:
                        input("现在启动游戏并登录，进入大世界后按回车结束抓包：")

                pktmon.run(etl, src, wait)
            try:
                res = capture.from_pcap(src, keys, dump)
            finally:
                if temp and not args.keep_capture:
                    for f in temp:
                        f.unlink(missing_ok=True)
                elif temp:
                    print(f"抓包文件保留在 {src}（含登录凭证，请勿分享）")
    except (capture_keys.KeyFileError, pktmon.PktmonError, pcap.PcapError, OSError) as e:
        raise SystemExit(f"错误：{e}") from e
    if res.stats is not None:
        s = res.stats
        print(f"UDP 包 {s.packets}，解开消息 {s.commands}，解不开 {s.rejected}；登录握手{'有' if s.key_exchange else '无'}，"
              f"会话密钥{'找到' if s.session_key else '没找到'}")
    print(f"认出：{res.summary()}")
    if h := capture.hint(res.stats, res):
        print(f"提示：{h}")
    if not res.captured.avatars and not res.captured.items:
        raise SystemExit("没有可导入的数据")
    meta = Metadata()
    inv, warnings = export.to_inventory(res.captured, export.GameData(meta), args.min_weapon_rarity,
                                        args.min_artifact_rarity)
    names = _names(meta)
    inv = names.to_good(inv)
    for w in warnings:
        print(f"注意：{w}")
    profile.dir.mkdir(parents=True, exist_ok=True)
    out = profile.dir / "inventory.capture.good.json"
    out.write_text(inv.model_dump_json(indent=2), encoding="utf-8")
    print(f"GOOD 文件：{out}")
    save_scanned(profile, inv, args.append)


def _character_catalog():
    from .game.metadata import Metadata
    from .inventory.character import CharacterCatalog

    meta = Metadata()
    return CharacterCatalog.load(meta, _names(meta))


def cmd_inventory_diff(args: argparse.Namespace) -> None:
    """两份 GOOD 逐项对比，比如我们的扫描和 GGScanner 的导出。"""
    from .inventory import diff

    try:
        a, b = good_import.load_good(Path(args.a)), good_import.load_good(Path(args.b))
    except (OSError, ValueError) as e:
        raise SystemExit(f"错误：{e}") from e
    r = diff.diff(a, b)
    if args.json:
        print(json.dumps(r.to_dict(), ensure_ascii=False, indent=2))
        return
    print(f"A = {args.a}（{a.source}）\nB = {args.b}（{b.source}）")
    print("\n".join(r.lines(limit=args.limit)))


def cmd_inventory_scan(args: argparse.Namespace) -> None:
    profile = _profile(args)
    try:
        f = scanners.run(args.scanner, args.exe, Path(args.output_dir) if args.output_dir else None,
                         args.extra, timeout=args.timeout)
    except scanners.ScannerError as e:
        raise SystemExit(f"错误：{e}") from e
    print(f"扫描器导出：{f}")
    save_scanned(profile, good_import.load_good(f), args.append, "ocr")


def _load_scene(args: argparse.Namespace):
    from .service.advise import load_scene

    try:
        p = _profile(args, optional=True) if args.kind in ("theater", "stygian") else None
    except AccountError:  # 剧诗、幽境危战只是拿账号的战绩补全，账号有问题也照常显示
        p = None
    return load_scene(args.kind, args.floor, args.schedule, args.keyword, args.domain_type, p)


def print_scene(scene) -> None:
    from .game.scenes import element_scores

    print(f"{scene.title}  {scene.period}")
    for b in scene.buffs:
        print(f"  祝福/全场：{b}")
    if scene.allowed_elements:
        print(f"  限定元素：{'/'.join(scene.allowed_elements)}")
    if scene.guest_characters:
        print(f"  特邀/开幕角色：{'、'.join(scene.guest_characters)}")
    if scene.recommended_elements:
        print(f"  官方推荐元素：{'/'.join(scene.recommended_elements)}")
    if scene.rewards:
        print(f"  掉落：{'、'.join(scene.rewards)}")
    for p in scene.parts:
        print(f"\n[{p.name}]")
        for b in p.buffs:
            print(f"  地脉异常：{b}")
        for i, w in enumerate(p.waves, 1):
            for e in w:
                res = "，".join(f"{k}{v:.0%}" for k, v in e.resist.items() if v != 0.1)
                print(f"  第{i}波 {e.name}×{e.count} Lv{e.level}" + ("【首领】" if e.boss else "")
                      + (f"  抗性：{res}" if res else ""))
        top = list(element_scores(p, scene.buffs).items())
        print("  元素适配：" + "  ".join(f"{k}{v:+g}" for k, v in top))
    for n in scene.notes:
        print(f"  注：{n}")


def cmd_scene(args: argparse.Namespace) -> None:
    _, scene = _load_scene(args)
    if args.json:
        print(scene.model_dump_json(indent=2))
    else:
        print_scene(scene)


def print_advice(adv) -> None:
    print(f"\n===== {'本地规则' if adv.mode == 'local' else 'AI'} 推荐：{adv.scene} {adv.data_version} =====")
    for t in adv.teams:
        if t.score is None:
            score = ""
        elif t.engine == "formula":
            score = f"（估算 DPS {t.score:,.0f}，{t.archetype or '通用模板'}，可信度 {t.confidence:.0%}）"
        else:
            score = f"（规则分 {t.score:g}）"
        print(f"\n[{t.part}] {' / '.join(t.members)}{score}")
        if t.roles:
            print("  定位：" + "、".join(f"{n} {r}" for n, r in t.roles.items()))
        if t.reason:
            print(f"  理由：{t.reason}")
        for b in t.builds:
            line = f"  · {b.character}：{b.weapon or '-'} | {b.artifacts or '-'} | {b.main_stats or '-'}"
            print(line + (f"\n      问题：{'；'.join(b.issues)}" if b.issues else ""))
            for c in b.changes:
                print(f"      {c}")
        if t.rotation:
            print("  手法：" + " → ".join(f"{s.character}({', '.join(s.commands)})" for s in t.rotation))
        if t.rotation_note:
            print(f"        {t.rotation_note}")
        for f in t.fit:
            print(f"  基于你的练度：{f}")
        if t.unmodeled:
            print(f"  未建模（没算进 DPS）：{'；'.join(t.unmodeled)}")
    for g in adv.gaps:
        print(f"缺口：{g}")
    for w in adv.warnings:
        print(f"注意：{w}")
    print(f"依据：{'；'.join(adv.sources)}")


def cmd_advise(args: argparse.Namespace) -> None:
    from .service import advise
    from .service.gacha import load_inventory

    profile = _profile(args, optional=bool(args.inventory))
    inv = load_inventory(profile, Path(args.inventory) if args.inventory else None)
    meta, scene = _load_scene(args)
    modes = ["local", "ai"] if args.mode == "both" else [args.mode]
    out_dir = _advice_dir(profile)

    def show(adv) -> None:
        print_advice(adv)
        if args.bettergi:
            bg = Path(args.bettergi)
            bg.mkdir(parents=True, exist_ok=True)
            for t in adv.teams:
                if t.rotation:
                    name = f"{adv.mode}_{t.part.replace(' ', '_')}.txt"
                    (bg / name).write_text(t.to_bettergi("teyvat-copilot " + adv.mode).to_script(), encoding="utf-8")
            print(f"BetterGI 战斗策略已写到 {bg}")

    advise.advise(profile, inv, meta, scene, modes, advise.teams_arg(args.team), args.engine, out_dir, print,
                  on_result=show)
    print(f"\n完整结果保存在 {out_dir}")


STATE_MARK = {"成型": "●", "勉强": "◑", "差1": "◐", "差2": "○", "差3+": "○", "不适合": "–"}


def print_pull_plans(r, sc, threshold: float | None = None) -> None:
    """抽卡方案：成体系 / 散抽 / 深渊够用最少 / 不抽（阈值不是默认值时本地重选）。"""
    from .systems import plan as sp
    from .systems import plans as pp

    th = r.abyss_threshold if threshold is None else threshold
    adv = next((a for a in r.plans if a.scope == sc.id), None)
    if adv is None or th != r.abyss_threshold:
        adv = pp.choose(r.groups, sc.weights, th, sp.abyss_of(sc.weights), sc.id)
    print(f"\n抽卡方案（只用当前 / 即将 UP、你没有的五星：{'、'.join(r.actionable) or '没有'}）：")
    for p in adv.plans:
        star = "★ " if p.recommended else "  "
        if p.kind == "none" or not p.members:
            print(f"{star}{p.label}" + (f"：{p.note}" if p.note else ""))
            continue
        prob = "" if p.probability is None else f" · 按卡池顺序抽到 {p.probability:.1%}" + ("（资源不够）" if p.short else "")
        syn = f" · 协同 {p.synergy:+.1f}" if len(p.members) > 1 else ""
        per = "" if p.per100 is None else f" · 每 100 抽 {p.per100:.1f}"
        who = f"（{' → '.join(p.members)}）" if p.kind == "system" else ""
        print(f"{star}{p.label}{who}：价值 +{p.value:.1f}{syn} · 期望 {p.expected} 抽 · 九成把握 {p.p90} 抽{prob}{per}"
              + (f" · {'、'.join(p.structural)}只看结构" if p.structural else ""))
        if p.note:
            print(f"    {p.note}")
    print(f"结论：{adv.advice}")


def print_systems(r, scope: str = "combined", top: int = 10, unlock: str | None = None,
                  threshold: float | None = None) -> None:
    """体系规划的文字版：关卡得分、离成型最近的体系、最值得抽的角色（或单个角色解锁什么）。"""
    from .systems import plan as sp

    sc = next((s for s in r.scopes if s.id == scope), r.scopes[0])
    print(f"体系规划（{sc.label}）· 没拥有的角色按{r.tier_label}：{r.tier_note}")
    print(f"数据覆盖：结构层 {r.coverage.structure}/{r.coverage.total} 个角色、数值层 {r.coverage.numeric} 个；"
          f"{r.coverage.systems} 个体系（{r.coverage.systems_numeric} 个能算伤害）"
          + (f"；用时 {r.elapsed} 秒，估算 {r.evaluated} 支队伍" if not r.cached else "（缓存）"))
    for c in r.contents:
        if c.id in sc.weights:
            own = "—" if c.score is None else f"{c.score:.0f}"
            print(f"  {c.label}（{c.title}）：你的得分 {own} / 100（100 = 全角色最优）")
    got = {c.id for c in r.contents}
    lost = [sp.CONTENT_LABELS[c] for c in sp.NEXT_IDS if sc.weights.get(c, 0) > 0 and c not in got]
    if lost:
        print(f"  {'、'.join(lost)}：" + ("元数据里还没有下一期，没法计算" if r.include_next else "没算（加 --next）"))
    names = {c.name: c for c in r.characters}
    if unlock:
        c = names.get(unlock)
        if c is None:
            print(f"\n{unlock} 你已经有了，或者不在全角色名单里")
            return
        print(f"\n抽 {c.name}（{c.availability.label}）：{sc.label}价值 +{c.value.get(sc.id, 0):.1f}")
        if c.systems_new or c.systems_new_extra:
            print(f"  新成型：{'、'.join(c.systems_new + c.systems_new_extra)}")
        if c.systems_closer:
            print(f"  离成型更近：{'、'.join(c.systems_closer)}")
        for d in c.parts:
            print(f"  {d.part.split(':', 1)[1]}：{d.before or 0:.0f} → {d.after or 0:.0f}（{'·'.join(d.team)}）")
        if c.coverage != "A":
            print("  这个角色还没有效果表或原型，只能看结构（凑不凑得齐），没有伤害数值")
        if c.cost:
            p = "" if c.cost.probability is None else f"，到卡池结束抽到概率 {c.cost.probability:.1%}"
            print(f"  抽数：期望 {c.cost.expected} 抽，九成把握 {c.cost.p90} 抽{p}")
        if c.build_gap.get(sc.id):
            print(f"  注意：按{r.tier_label}算只 +{c.value_std.get(sc.id, 0):.1f}，收益主要来自现有角色练度不足"
                  + (f"（先练 {'、'.join(c.underbuilt)}）" if c.underbuilt else ""))
        return
    near = sorted(r.systems, key=lambda s: (s.missing, s.name))
    print("\n体系进度（● 成型 ◑ 勉强 ◐ 差 1 人 ○ 差 2 人以上）：")
    for s in near[:top]:
        fill = "；能补：" + " / ".join("+".join(f) for f in s.fillers[:4]) if s.fillers else ""
        tag = "" if s.source == "curated" else f"［{s.source_label} · 可信度{s.confidence_label}］"
        print(f"  {STATE_MARK.get(s.state, '?')} {s.name}（{s.family}）{tag}{s.state}{fill}")
    ranked = sorted(r.characters, key=lambda c: -c.value.get(sc.id, 0))
    print(f"\n抽谁最值（{sc.label}，只列有提升的）：")
    for c in [c for c in ranked if c.value.get(sc.id, 0) > 0 or c.systems_new][:top]:
        cost = f" · 期望 {c.cost.expected} 抽" if c.cost else ""
        prob = f" · 概率 {c.cost.probability:.0%}" if c.cost and c.cost.probability is not None else ""
        gap = " · 先练更划算" if c.build_gap.get(sc.id) else ""
        fresh = c.systems_new + c.systems_new_extra
        new = f" · 新成型 {'、'.join(fresh)}" if fresh else ""
        print(f"  +{c.value.get(sc.id, 0):5.1f} {c.name}（{c.availability.label}）{new}{cost}{prob}{gap}")
    if got & {c for c, w in sc.weights.items() if w > 0}:
        print_pull_plans(r, sc, threshold)
    for w in r.warnings:
        print(f"注意：{w}")


def cmd_systems(args: argparse.Namespace) -> None:
    from .gacha.schema import Resources
    from .service import systems
    from .systems import plan as sp

    profile = _profile(args, optional=True)
    res = Resources(primogems=args.primogems, fates=args.fates) if (args.primogems or args.fates) else None
    # 下期深渊、下期剧诗默认不算（冷启动约翻倍）；--next 或只看下期时才算
    include_next = args.next or args.scope in sp.NEXT_IDS
    r = systems.plan(profile, args.tier, res, refresh=args.refresh, report=print, include_next=include_next,
                     inventory=Path(args.inventory) if args.inventory else None,
                     progress=lambda step, i, n: print(f"[{i}/{n}] {step}") if args.verbose else None)
    if args.json:
        print(r.model_dump_json(indent=2))
        return
    print_systems(r, args.scope, args.top, args.unlock, args.threshold)


def cmd_pull_advice(args: argparse.Namespace) -> None:
    """该抽谁：当期、下期 UP 逐个给结论、理由、概率、不抽会怎样和数据可信度，再列多期方案（§14）。"""
    from .gacha.schema import Resources
    from .service import pull_advice

    profile = _profile(args, optional=True)
    res = Resources(primogems=args.primogems, fates=args.fates, starglitter=args.starglitter, welkin=args.welkin,
                    refund=not args.no_refund)
    r = pull_advice.advise(profile, args.tier, res, args.scope, income=args.income, refresh=args.refresh,
                           include_next=True if args.next else None, report=print if args.verbose else (lambda m: None),
                           inventory=Path(args.inventory) if args.inventory else None,
                           progress=lambda step, i, n: print(f"[{i}/{n}] {step}") if args.verbose else None)
    if args.json:
        print(r.model_dump_json(indent=2))
        return
    print_pull_advice(r, args.top)


def left_text(left: int | None) -> str:
    if left is None:
        return ""
    return f"抽完约剩 {left} 抽" if left >= 0 else f"按期望还差 {-left} 抽"


def print_pull_advice(r, top: int = 6) -> None:
    """该抽谁的文字版：一句话结论、每个候选、多期方案、先练比先抽。"""
    print(f"该抽谁（{r.scope_label}；没拥有的角色按{r.tier_label}）")
    print(f"结论：{r.summary}")
    res = r.resources
    print(f"资源：{res.text if res.given else '没填原石和纠缠之缘，只算期望抽数'}；{res.pity}")
    print(f"收入：{res.income}")
    if r.scores:
        print("现有角色得分（100 = 全角色最优）：" + "、".join(f"{x.label} {x.score:.0f}" for x in r.scores))
    for c in r.candidates:
        trust = f"可信度{c.trust.label}"
        val = "" if c.value is None else f" · 提升 {c.value:+.1f}{'（≈，仅供参考）' if c.trust.level == 'low' else ''}"
        print(f"\n[{c.verdict}] {c.name}（{c.kind}，{c.when} {c.banner}）{val} · {trust}")
        for x in c.reasons[:4]:
            print(f"    {x}")
        o = c.odds
        line = f"    抽一个：期望 {o.expected} 抽、九成把握 {o.p90} 抽"
        if o.probability is not None:
            line += f"；到卡池结束可用 {o.pulls} 抽，抽到概率 {o.probability:.0%}，{left_text(o.left_expected)}"
        print(line)
        if not c.owned:
            print(f"    不抽：{c.skip.text}")
        if c.skip.rerun:
            print(f"    {c.skip.rerun}")
        if c.trust.level != "high":
            print("    可信度：" + "；".join(c.trust.items))
    if r.plans:
        print("\n多期方案（按卡池顺序，保底带过去）：")
        for p in r.plans[:top]:
            mark = "★" if p.recommended else " "
            prob = "" if p.probability is None else f" · 全部抽到 {p.probability:.0%} · {left_text(p.left_expected)}"
            cost = f" · 期望 {p.expected} 抽" if p.members else ""
            print(f"{mark} {p.label}：提升 {p.value:+.1f}{cost}{prob}" + (f"（{p.note}）" if p.note else ""))
    if r.build_first:
        print(f"\n{r.build_first.text}")
    if r.watch:
        print("以后可能复刻、值得等（预测）：" + "、".join(f"{w.name} +{w.value:.1f}（{w.label}）" for w in r.watch))
    for w in r.warnings:
        print(f"注意：{w}")


def cmd_systems_apply(args: argparse.Namespace) -> None:
    """成型队伍的练度和「练度提升加入养成计划」（先预览，确认后写入）。"""
    from .service import team_build as svc

    p = _profile(args)
    inv = Path(args.inventory) if args.inventory else None
    raw = args.team.replace("，", ",")
    names = [x.strip() for x in raw.split(",") if x.strip()] if "," in raw else None
    members = svc.resolve_members(p, None if names else raw, names, inventory=inv)
    b = svc.builds(p, args.tier, members, inventory=inv, with_tier_strength=False)
    if args.json and args.yes:
        print(svc.apply(p, members, args.tier, args.plan, args.strategy, args.create, inventory=inv).model_dump_json(indent=2))
        return
    print(f"===== 队伍练度（对照{b.tier_label}：{b.tier_note}）=====")
    for m in b.members:
        weapon = f"{m.weapon} Lv{m.weapon_level} 精{m.refinement}" if m.weapon else "没有武器"
        rating = f"养成评分 {m.rating:g}（{m.rating_tier}）" if m.rating is not None else "没有养成评分"
        print(f"{m.name}  Lv{m.level}{'+' if m.ascended else ''} C{m.constellation} 天赋 {'/'.join(map(str, m.talents))} | "
              f"{weapon} | {m.sets} | 练度分 {m.strength:g} | {rating}")
        print("    " + ("已到档位（等级、天赋、武器）" if m.at_target else "目标：" + "；".join(e.label() for e in m.entries)))
        for g in m.gaps[:2]:
            print(f"    差距：{g.text}" + ("" if g.plan else "（不进养成计划）"))
    prev = svc.apply(p, members, args.tier, args.plan, args.strategy, args.create, dry_run=True, inventory=inv)
    actions = {"add": "新增", "update": "修改", "skip": "跳过", "same": "不变"}
    print(f"\n加入养成计划「{prev.plan}」" + ("（会新建）" if prev.created else "") + "会这样改：")
    for ch in prev.changes:
        print(f"  {actions[ch.action]} {ch.after.label() if ch.after else ch.name}"
              + (f"（原来：{ch.before.label()}）" if ch.before and ch.action != "same" else ""))
    if prev.at_target:
        print(f"  不变（已到档位）：{'、'.join(prev.at_target)}")
    for n in prev.notes:
        print(f"注意：{n}")
    if not any(ch.action in ("add", "update") for ch in prev.changes):
        print("没有要写入的条目")
        return
    if not args.yes and input(f"加入养成计划「{prev.plan}」？[y/N] ").strip().lower() not in ("y", "yes"):
        print("已取消")
        return
    out = svc.apply(p, members, args.tier, args.plan, args.strategy, args.create, inventory=inv)
    print(f"已加入养成计划「{out.plan}」" + ("（新建）" if out.created else "") + "，tc plan show 查看材料")


def cmd_systems_propose(args: argparse.Namespace) -> None:
    """体系草稿（docs/TEAM_SYSTEM_PLANNER.md §11）：local 本地推算导出成可审阅的 YAML；ai 让大模型提草稿、本地校验后保存。"""
    from .calc.effects import RULES_DIR
    from .service import systems as svc
    from .systems import derive

    if args.promote:
        r = svc.promote_by_id(args.promote, _profile(args, optional=True), args.tier, report=print)
        print(r.yaml, end="")
        for e in r.errors:
            print(f"# 一致性问题：{e}")
        for n in r.notes:
            print(f"# {n}")
        return
    if args.mode == "ai":
        focus = [x.strip() for x in (args.characters or "").replace("，", ",").split(",") if x.strip()] or None
        props, f, notes = svc.propose_ai(args.max, focus, path=Path(args.out) if args.out else None)
        for n in notes:
            print(f"注意：{n}")
        for p in props:
            s = p.system
            mark = "✗ 没通过校验" if p.errors else "✓"
            slots = " | ".join(("★" if x.core else "") + "/".join(x.any_of) for x in s.slots)
            print(f"{mark} {s.name}（{s.family}）：{slots}")
            if p.errors:
                print(f"    问题：{'；'.join(p.errors)}")
            elif s.note:
                print(f"    {s.note}")
        ok = sum(not p.errors for p in props)
        print(f"\n{len(props)} 个草稿（{ok} 个通过本地校验）写到 {f}；体系规划会把通过校验的标成「AI 草稿」显示，"
              "在体系规划页的「AI 体系草稿」里接受 / 拒绝（或把文件里的 review 改成 accepted / rejected）")
        return
    out = Path(args.out) if args.out else derive.derived_file()
    search_only = RULES_DIR.resolve() in out.resolve().parents
    if search_only:
        print("写进仓库的规则目录：只导出全角色搜索推出的体系（你的战绩、全服统计只能留在本机）")
    profile = _profile(args, optional=True)
    r = svc.plan(profile, args.tier, report=print, inventory=Path(args.inventory) if args.inventory else None)
    path, n = svc.export_derived(r, out, search_only)
    for s in r.systems:
        if s.source in ("derived", "community", "sim") and (not search_only or set(s.kinds) == {"search"}):
            kinds = "、".join(derive.KIND_LABELS.get(k, k) for k in s.kinds)
            print(f"  [{s.source_label} · 可信度{s.confidence_label}] {s.name}（{s.family}，依据：{kinds}）")
            for e in s.evidence[:2]:
                print(f"      {e}")
    print(f"{n} 个推算体系写到 {path}（只给人审阅，体系规划运行时会重新推算）")


def print_upgrade(adv) -> None:
    from .advisor.upgrade import WEEKDAYS

    print(f"\n===== {'本地规则' if adv.mode == 'local' else 'AI'} 养成优先级：{adv.scene} {adv.data_version} =====")
    for t in adv.teams:
        print(f"参考队伍：{t[0]}（主 C） / {' / '.join(t[1:])}")
    for i, it in enumerate(adv.items, 1):
        if it.invalid:
            print(f"{i:>2}. 【无效】{it.id}：{it.reason}")
            continue
        score = f"{it.score:g}" if it.score is not None else "-"
        where = f" | {it.domain}" + (f"（{'/'.join(it.days)}）" if it.days else "") if it.domain else ""
        print(f"{i:>2}. [{score}] {it.character} {it.kind} → {it.target}  收益约 {it.benefit:g}% / 约 {it.cost} 体力{where}")
        print(f"      {it.reason}" + (f"\n      材料：{'、'.join(it.materials)}" if it.materials else ""))
    if adv.today:
        print(f"\n今天（{WEEKDAYS[adv.weekday - 1]}）：")
        for d in adv.today:
            print(f"  {'✓ 开放' if d.open else '  未开'} {d.domain}：{'、'.join(d.materials)}（{'、'.join(d.characters)}）"
                  + ("" if d.open else f"，{'/'.join(d.days)} 开放"))
    for w in adv.warnings:
        print(f"注意：{w}")
    print(f"依据：{'；'.join(adv.sources)}")


def cmd_upgrade(args: argparse.Namespace) -> None:
    from .game.metadata import Metadata
    from .service import advise
    from .service.gacha import load_inventory

    profile = _profile(args, optional=bool(args.inventory))
    inv = load_inventory(profile, Path(args.inventory) if args.inventory else None)
    meta, scene = _load_scene(args) if args.kind else (Metadata(), None)
    out_dir = _advice_dir(profile)
    from .cultivation import world

    for r in advise.upgrade(inv, meta, scene, args.mode, advise.teams_arg(args.team), args.weekday,
                            world.pick(profile, args.world_level), out_dir, print):
        print_upgrade(r)
    print(f"\n完整结果保存在 {out_dir}")

# ---------- 养成计划（F13） ----------

def _inventory_path(args: argparse.Namespace) -> Path | None:
    return Path(args.inventory) if getattr(args, "inventory", None) else None


def cmd_plan_new(args: argparse.Namespace) -> None:
    from .service import plans

    p = _profile(args)
    plans.new(p, args.name)
    print(f"已新建养成计划「{args.name}」并设为当前计划（{p.label()}）")


def cmd_plan_list(args: argparse.Namespace) -> None:
    from .cultivation.plan import Cultivation

    p = _profile(args)
    data = Cultivation.load(p)
    if not data.plans:
        print("还没有养成计划：tc plan new <名字>")
    for plan in data.plans:
        print(f"{'*' if plan.name == data.current else ' '} {plan.name}（{len(plan.entries)} 项）")
        for e in plan.entries:
            print(f"    {e.label()}")
    print(f"已有材料 {len(data.have)} 种（tc plan have 查看）")


def cmd_plan_use(args: argparse.Namespace) -> None:
    from .service import plans

    plans.use(_profile(args), args.name)
    print(f"当前养成计划：{args.name}")


def cmd_plan_remove(args: argparse.Namespace) -> None:
    from .cultivation.plan import Cultivation
    from .service import plans

    p = _profile(args)
    plan = Cultivation.load(p).plan(args.name)
    if not args.yes and input(f"删除计划「{plan.name}」（{len(plan.entries)} 项）？[y/N] ").strip().lower() not in ("y", "yes"):
        print("已取消")
        return
    data = plans.remove(p, plan.name)
    print(f"已删除计划「{plan.name}」" + (f"，当前计划：{data.current}" if data.current else ""))


def _print_change(c) -> None:
    print(f"{'已更新' if c.replaced else '已加入'}「{c.plan}」：{c.entry.label()}")
    for n in c.notes:
        print(n)


def cmd_plan_add_avatar(args: argparse.Namespace) -> None:
    from .service import plans

    _print_change(plans.add_avatar(_profile(args), args.name, args.plan, args.level, args.talents, args.from_current,
                                   _inventory_path(args), args.from_level, args.from_talents, args.ascended, print))


def cmd_plan_add_weapon(args: argparse.Namespace) -> None:
    from .service import plans

    _print_change(plans.add_weapon(_profile(args), args.name, args.plan, args.level, args.from_current,
                                   _inventory_path(args), args.from_level, args.ascended, print))


def cmd_plan_add_from_upgrade(args: argparse.Namespace) -> None:
    """把 tc upgrade（本地规则）排在前面的养成项加进计划：等级、天赋、武器合并到同一个条目，圣遗物跳过。"""
    from .service import plans

    r = plans.add_from_upgrade(_profile(args), args.plan, args.top, args.team, _inventory_path(args),
                               args.world_level, print)
    print(f"从养成优先级加入「{r.plan}」：{len(r.added)} 项" + (f"，跳过 {len(r.skipped)} 项（{'、'.join(r.skipped)}）"
                                                         if r.skipped else ""))
    for x in r.added:
        print(f"  + {x}")


def print_plan(res) -> None:
    from .advisor.upgrade import WEEKDAYS

    print(f"\n===== 养成计划：{res.plan} =====")
    for e in res.entries:
        print(f"  · {e}")
    if res.items:
        print("\n材料（需要 / 已有 / 缺口）：")
    for r in res.items:
        mark = "✓" if r.gap == 0 else " "
        print(f"  {mark} [{r.kind}] {r.name}  {r.need} / {r.have} / {r.gap}")
    if res.resin:
        print("\n体力（按缺口）：" + "；".join(f"{r.kind} {r.runs} 次 {r.resin}" for r in res.resin))
        print(f"合计约 {res.total_resin} 体力，每天 {res.daily_resin} 体力约 {res.days} 天")
        if res.weekly_hint:
            print(res.weekly_hint)
    elif res.items:
        print("\n材料都够了")
    if res.today:
        print(f"\n今天（{WEEKDAYS[res.weekday - 1]}）：")
        for d in res.today:
            print(f"  {'✓ 开放' if d.open else '  未开'} {d.domain}：{'、'.join(d.materials)}（{'、'.join(d.characters)}）"
                  + ("" if d.open else f"，{'/'.join(d.days)} 开放"))
    if res.world_level_note:
        print(f"世界等级：{res.world_level}（{res.world_level_note}）")
    if res.have_note:
        print(res.have_note)
    for w in res.warnings:
        print(f"注意：{w}")
    print(f"依据：{'；'.join(res.sources)}")


def cmd_plan_show(args: argparse.Namespace) -> None:
    from .service import plans

    p = _profile(args)
    out_dir = _advice_dir(p)
    res = plans.summary(p, args.plan, args.weekday, args.daily_resin, args.world_level, out_dir, print)
    print_plan(res)
    print(f"\n完整结果保存在 {out_dir / f'plan_{res.plan}.json'}")


def cmd_plan_done(args: argparse.Namespace) -> None:
    from .cultivation.plan import Cultivation
    from .service import plans

    p = _profile(args)
    name = Cultivation.load(p).plan(args.plan).name
    e = plans.done(p, args.name, args.plan, args.consume)
    print(f"已完成并移出「{name}」：{e.label()}" + ("，已从已有材料里扣掉用量" if args.consume else ""))


def cmd_plan_have(args: argparse.Namespace) -> None:
    from .cultivation.plan import Cultivation
    from .service import plans

    p = _profile(args)
    if args.name is None:
        data = Cultivation.load(p)
        for name, n in sorted(data.have.items()):
            info = data.have_info.get(name)
            src = f"（{info.source}{'，至少' if not info.exact else ''}，{info.at}）" if info else ""
            print(f"  {name}  {n}{src}")
        print(data.have_note())
        print(f"共 {len(data.have)} 种（tc plan have <材料名> <数量> 修改，数量 0 删除）")
        return
    if args.count is None:
        raise SystemExit("要给数量：tc plan have <材料名> <数量>")
    _, name = plans.set_have(p, args.name, args.count)
    print(f"已有 {name}：{args.count}")


def cmd_plan_have_import(args: argparse.Namespace) -> None:
    from .service import plans

    data, have, warnings = plans.import_have(_profile(args), Path(args.file), args.replace)
    for w in warnings:
        print(f"注意：{w}")
    print(f"导入已有材料 {len(have)} 种{'（替换原有）' if args.replace else ''}，现在共 {len(data.have)} 种")

def _usage(meta):
    """全服统计：开关打开且同步过时返回 community.homa.Usage，否则 None（配队、抽卡就不标注）。"""
    from .service.advise import usage

    return usage(meta)

def cmd_stats_sync(args: argparse.Namespace) -> None:
    from . import config
    from .community import homa
    from .community.net import Fetcher, SourceError

    if not config.enabled("community.homa"):
        raise SystemExit(HOMA_OFF)
    f = Fetcher("胡桃数据库")
    try:
        abyss, theater, fetched = homa.sync(f, force=args.force)
    except SourceError as e:
        raise SystemExit(f"错误：{e}") from e
    print(f"{'已同步' if fetched else '2 小时内同步过，用缓存（--force 强制重新拉取）'}（请求 {f.requests} 次），"
          f"保存在 {homa.COMMUNITY_DIR}")
    print(f"深渊第 {abyss.schedule_id} 期：样本 {abyss.abyss_total} 份深渊记录（共上传 {abyss.record_total} 份），"
          f"统计于 {abyss.updated_at}")
    print(f"剧诗第 {theater.schedule_id} 期：样本 {theater.record_total} 份记录，统计于 {theater.updated_at}")
    print(f"来源：{homa.SOURCE} {homa.SOURCE_URL}；只代表上传数据的胡桃用户")


def print_stats(usage, kind: str, char: str | None, floor: int, top: int) -> None:
    from .community import homa

    if kind == "theater":
        t = usage.theater
        if t is None:
            raise SystemExit("缓存里没有剧诗统计：重新 tc stats sync")
        print(usage.sample_text("theater"))
        rows = sorted(t.rates.items(), key=lambda x: -x[1])
        if char:
            i = usage.id_of(char)
            rank = next((n for n, (k, _) in enumerate(rows, 1) if k == i), None)
            print(f"{char}：备选率 {t.rates[i]:.1%}（第 {rank} 名）" if i in t.rates else f"{char}：统计里没有")
        else:
            print("备选率（角色出现在剧诗备选名单里的记录占比）：")
            for n, (k, r) in enumerate(rows[:top], 1):
                print(f"  {n:>2}. {usage.name(k)} {r:.1%}")
        print(f"胡桃的剧诗统计只有角色，没有队伍。来源：{homa.SOURCE} {homa.SOURCE_URL}")
        return
    a = usage.abyss
    if a is None:
        raise SystemExit("缓存里没有深渊统计：重新 tc stats sync")
    print(usage.sample_text())
    if char:
        i = usage.id_of(char)
        cons = a.constellations.get(i)
        print(f"{char}：持有率 {a.holding.get(i, 0):.1%}"
              + ("；持有者命座 " + " ".join(f"{c}命 {r:.0%}" for c, r in enumerate(cons)) if cons else ""))
        for fl in sorted(a.utilization):
            u, att = a.utilization[fl].get(i), a.attendance.get(fl, {}).get(i)
            print(f"  {fl} 层：使用率 {'-' if u is None else f'{u:.1%}'}，出场率 {'-' if att is None else f'{att:.1%}'}")
    else:
        rows = sorted(a.attendance.get(floor, {}).items(), key=lambda x: -x[1])
        print(f"{floor} 层出场率前 {top}（出场率 = 出场次数 ÷ 这一层的记录数；使用率 = 出场次数 ÷ 持有者的记录数）：")
        for n, (k, r) in enumerate(rows[:top], 1):
            u = a.utilization.get(floor, {}).get(k)
            print(f"  {n:>2}. {usage.name(k)} 出场率 {r:.1%}" + (f"，使用率 {u:.1%}" if u is not None else "")
                  + f"，持有率 {a.holding.get(k, 0):.0%}")
    for half, label in (("up", "上半"), ("down", "下半")):
        teams = usage.top_teams(floor, half, char)[:top]
        print(f"\n{floor} 层{label}常见队伍" + (f"（含{char}）" if char else "") + "：")
        for members, cnt in teams:
            print(f"  {' / '.join(members)}  出场 {cnt} 次（{cnt / a.abyss_total:.1%}）")
        if not teams:
            print("  无")
    print(f"\n来源：{homa.SOURCE} {homa.SOURCE_URL}；样本小，只代表上传数据的胡桃用户")


def cmd_stats_show(args: argparse.Namespace) -> None:
    from .community import homa
    from .game.metadata import Metadata

    usage = homa.Usage.load(Metadata().avatars())
    if usage is None:
        raise SystemExit("还没有全服统计：先 tc stats sync（要先开启，见 tc stats sync 的提示）")
    if args.character and usage.id_of(args.character) is None:
        raise SystemExit(f"不认识角色「{args.character}」")
    print_stats(usage, args.kind, args.character, args.floor, args.top)


def cmd_inventory_enka(args: argparse.Namespace) -> None:
    from .community import enka
    from .community.net import SourceError
    from .game.metadata import Metadata

    meta = Metadata()
    try:
        svc_sync.enka_showcase(STORE, args.uid, meta, _names(meta), print)
    except SourceError as e:
        raise SystemExit(f"错误：{e}") from e
    print(f"来源：{enka.SOURCE}；之后用 tc advise <关卡> --account {args.uid} 给这个账号配队")

def cmd_config(args: argparse.Namespace) -> None:
    from . import config

    if args.action == "set":
        if not args.key:
            raise SystemExit(f"用法：tc config set <配置项> <值>；可用配置项：{', '.join(config.KEYS)}")
        try:
            f = config.set_value(args.key, args.value or "")
        except ValueError as e:
            raise SystemExit(f"错误：{e}") from e
        print(f"已{'写入' if args.value else '清除'} {args.key}（{f}，权限 600）")
    elif args.action == "test":
        _config_test()
        return
    print(f"配置文件：{config.CONFIG_FILE}（环境变量优先）")
    for key, value, source in config.show():
        print(f"  {key:<20} {value or '-':<40} [{source}]")


def _config_test() -> None:
    """用最小请求测一下对话模型和向量模型。"""
    from .service.knowledge import config_test

    for r in config_test():
        mark = {True: "✓", False: "✗", None: "-"}[r.ok]
        print(f"{mark} {r.name}：{r.detail}" + (f"，耗时 {r.seconds:.1f}s" if r.seconds is not None else ""))

def _embed_index(index) -> None:
    from . import llm

    if not llm.embedding_available():
        return
    try:
        n = index.embed_missing()
        print(f"向量：新算 {n} 条")
    except llm.LLMError as e:
        print(f"向量计算失败，只能用关键词检索：{e}")


def cmd_meta_bundle(args: argparse.Namespace) -> None:
    """开发者用：重新下载胡桃元数据和 genshin-db 秘境，覆盖随包快照（发版前跑，见 docs/RELEASE.md）。"""
    from .game import bundle
    from .game.metadata import BUNDLED_DIR

    out = Path(args.out) if args.out else BUNDLED_DIR
    m = bundle.bundle(out, args.ref or "")
    snap = m["snap_metadata"]
    size = sum(f["bytes"] for f in m["files"].values())
    print(f"已写入 {out}：{len(m['files'])} 个文件，{size / 1e6:.1f} MB")
    print(f"Snap.Metadata {snap['commit'][:12]}（{snap['commit_date'] or '时间未知'}，{snap['commit_title']}）；"
          f"秘境 {m['genshin_db']['domains']} 个")


def cmd_meta_avatars(args: argparse.Namespace) -> None:
    """可选：把全部角色的头像预先下载进本机数据目录的缓存（cache/avatars/）。平时不用跑，页面第一次显示某个角色时会按需下载。"""
    from concurrent.futures import ThreadPoolExecutor

    from .service import avatars

    avatars.obc_icons(STORE)  # 先取一次观测枢列表，列表里的新角色也一起下载
    names = avatars.names(STORE)
    with ThreadPoolExecutor(avatars.MAX_PARALLEL) as pool:
        got = dict(zip(names, pool.map(lambda n: avatars.get(STORE, n), names)))
    files = {hit[0] for hit in got.values() if hit}
    size = sum(f.stat().st_size for f in files)
    print(f"已缓存到 {avatars.cache_dir(STORE)}：{len(names) - list(got.values()).count(None)}/{len(names)} 个角色，"
          f"{len(files)} 张图，{size / 1e6:.2f} MB")
    if lack := [n for n, hit in got.items() if hit is None]:
        print(f"没取到（页面显示文字占位，过一会儿再试）：{'、'.join(lack)}")


def cmd_meta_community(args: argparse.Namespace) -> None:
    """开发者用：生成随包的社区队伍快照（发版前跑，见 docs/RELEASE.md；条款见 community/snapshot.py）。"""
    from .community import snapshot as snap
    from .community.net import SourceError
    from .game.metadata import Metadata
    from .game.names import Names

    out = Path(args.out) if args.out else snap.SNAP_DIR
    try:
        if args.only in (None, "homa"):
            h = snap.fetch_homa()
            f = snap.write(h, snap.HOMA_FILE, out)
            n = sum(len(v) for d in h.teams.values() for v in d.values())
            print(f"已写入 {f}（{f.stat().st_size / 1e3:.1f} KB）：胡桃数据库深渊第 {h.schedule_id} 期，样本 {h.abyss_total} 份，"
                  f"统计于 {h.updated_at}，{n} 支队伍")
        if args.only in (None, "kqm"):
            k = snap.fetch_kqm(snap.kqm_keymap(Names.load(Metadata())), limit=args.kqm_limit, report=print)
            f = snap.write(k, snap.KQM_FILE, out)
            dates = sorted(t.date for t in k.teams if t.date)
            print(f"已写入 {f}（{f.stat().st_size / 1e3:.1f} KB）：KQM gcsim 库 {k.scanned} 条里 {len(k.teams)} 条可用"
                  + (f"（{dates[0]} ~ {dates[-1]}）" if dates else "")
                  + (f"；跳过 {'、'.join(f'{w} {c} 条' for w, c in k.skipped.items())}" if k.skipped else ""))
            if k.unmapped:
                print(f"对不上中文名的 gcsim key（补到 community/snapshot.py 的 KQM_ALIASES）：{'、'.join(k.unmapped)}")
    except SourceError as e:
        raise SystemExit(f"错误：{e}") from e


def cmd_meta_effects(args: argparse.Namespace) -> None:
    """开发者用：把 Genshin Optimizer（MIT）的角色表转成效果表草稿（见 calc/go_effects.py、docs/RELEASE.md）。"""
    import httpx

    from . import pubnet
    from .calc import go_effects
    from .calc.effects import all_character_tables
    from .game.metadata import Metadata
    from .game.names import Names
    from .systems.roster import roster_names

    meta = Metadata()
    names = list(args.names)
    if args.missing:
        have = all_character_tables()
        names += [n for n in roster_names(meta) if n not in have and n not in names]
    if not names:
        raise SystemExit("错误：给出角色中文名，或者 --missing 转换所有还没有效果表的角色")
    with pubnet.client() as client:
        def get(url: str) -> str:
            return pubnet.get(url, client, retries=2, timeout=httpx.Timeout(60, connect=pubnet.TIMEOUT.connect)).text

        results = go_effects.run(names, meta, Names.load(meta), get, ref=args.ref or "",
                                 out_dir=Path(args.out) if args.out else None,
                                 cache=Path(args.cache) if args.cache else None,
                                 compare_only=args.compare, force=args.force)
    for r in results:
        if r.error:
            print(f"{r.name}：失败，{r.error}")
            continue
        print(go_effects.coverage_line(r.converted) + (f" → {r.path}" if r.path else ""))
        if r.comparison is not None:
            labels = {"same": "一致", "same_needs_review": "数值一致、覆盖率待审核", "differs": "不一致",
                      "hand_unmodeled_go_has": "手写没建模、GO 有公式", "hand_only": "只有手写", "go_only": "只有 GO"}
            for k, label in labels.items():
                if r.comparison[k]:
                    print(f"  {label}（{len(r.comparison[k])}）：")
                    for x in r.comparison[k]:
                        print(f"    {x}")
        elif r.path is None and not args.compare:
            print("  已有效果表，没覆盖（--compare 对比，--force 覆盖）")


def cmd_meta_check_kqm(args: argparse.Namespace) -> None:
    """开发者用：用随包的 KQM gcsim 快照校验数值层的相对强弱（排序和量级，见 systems/kqm_check.py）。"""
    from .systems import kqm_check

    rep = kqm_check.check(tier=args.tier, max_cons5=args.max_cons)
    if args.json:
        print(json.dumps(rep.as_dict(), ensure_ascii=False, indent=1))
    else:
        print("\n".join(kqm_check.format_report(rep)))


def cmd_rag_build(args: argparse.Namespace) -> None:
    from .game.metadata import Metadata
    from .rag.search import Index, rebuild_game

    index = Index.load()
    n = rebuild_game(index, Metadata())
    _embed_index(index)
    index.save()
    guides = sum(c.kind == "guide" for c in index.chunks)
    print(f"游戏数据 {n} 块（版本 {index.current_version}），用户攻略 {guides} 块，索引在 {index.root}")


def print_hits(hits) -> None:
    from .rag.wiki import license_notes

    for n, h in enumerate(hits, 1):
        tags = "、".join(h.chunk.characters[:4] + h.chunk.scene)
        print(f"\n[{n}] {h.cite()}  分数 {h.score:.3g}" + (f"  ×{h.weight:g}" if h.weight != 1 else "")
              + (f"  [{tags}]" if tags else ""))
        text = h.chunk.text.replace("\n", " ")
        print(f"    {text[:160]}{'…' if len(text) > 160 else ''}")
    for line in license_notes([h.chunk for h in hits]):
        print(f"\n{line}")


def cmd_rag_search(args: argparse.Namespace) -> None:
    from .rag.search import Index

    index = Index.load()
    if not index.chunks:
        raise SystemExit("索引是空的：先运行 tc rag build，或 tc guides add 导入攻略")
    hits, notes = index.search(args.query, k=args.k, characters=args.character, scene=args.scene,
                               min_version=args.min_version, kind=args.kind)
    for n in notes:
        print(f"注意：{n}")
    if not hits:
        print("没有检索到相关资料")
    print_hits(hits)


def cmd_rag_fetch(args: argparse.Namespace) -> None:
    from .game.metadata import Metadata
    from .rag import search, wiki
    from .rag.corpus import version_starts
    from .rag.search import Index

    kinds = [k.strip() for k in args.kinds.replace("，", ",").split(",") if k.strip()]
    if bad := [k for k in kinds if k not in wiki.KINDS]:
        raise SystemExit(f"不认识的类别：{'、'.join(bad)}；可选 {', '.join(wiki.KINDS)}")
    names = [n.strip() for n in (args.characters or "").replace("，", ",").split(",") if n.strip()]
    if "character" in kinds and not names and not args.all:
        raise SystemExit("用 --characters 胡桃,夜兰 指定角色，或者 --all（全部角色攻略页）")
    meta = Metadata()
    site = wiki.SITES[args.site]
    index = Index.load()
    if not index.meta.get("characters"):
        print("提示：还没运行 tc rag build，块里提到的角色不会自动标注")
    fetcher = wiki.Fetcher(site)
    print(f"从{site.name}抓 {'、'.join(kinds)}（api.php，间隔 ≥{wiki.MIN_INTERVAL} 秒），"
          f"内容按 {site.license} 提供，只存在本地 {index.root or search.RAG_DIR}")
    try:
        titles = {}
        for kind in kinds:
            # 角色攻略按名字抓时直接拼标题；其余（和 --all）从分类列出全部页面
            ts = [wiki.guide_title(n) for n in names] if kind == "character" and names else wiki.list_titles(fetcher, kind)
            titles[kind] = ts[:args.limit] if args.limit else ts
        r = wiki.fetch_pages(index, titles, fetcher, version_starts(meta))
    except wiki.FetchError as e:
        raise SystemExit(f"错误：{e}（已发 {fetcher.requests} 次请求）") from e
    _embed_index(index)
    index.save()
    for kind, (pages, chunks) in r.by_kind.items():
        print(f"  {kind}：{pages} 页，{chunks} 块")
    print(f"共 {r.pages} 页，{r.chunks} 块，{r.requests} 次请求，耗时 {r.seconds:.1f} 秒")
    if r.missing:
        print(f"页面不存在：{'、'.join(r.missing)}")
    if r.skipped:
        print(f"robots.txt 不允许，没有请求：{'、'.join(r.skipped)}")
    if r.empty:
        print(f"页面格式不认识，没有切出内容：{'、'.join(r.empty)}")
    if "character" in kinds and args.all:
        got = {t.split("/")[0] for t in titles["character"]}
        if lack := [a["Name"] for _, a in sorted(meta.avatars().items()) if a["Name"] not in got]:
            print(f"没有攻略页的角色：{'、'.join(lack)}")


def cmd_rag_eval(args: argparse.Namespace) -> None:
    from .rag import evaluate
    from .rag.search import DEFAULT_WEIGHTS, Index

    index = Index.load()
    if not index.chunks:
        raise SystemExit("索引是空的：先运行 tc rag build 和 tc rag fetch")
    qs = evaluate.load_questions(Path(args.questions))
    if empty := evaluate.coverage(index, qs):
        print(f"索引里没有相关块的问题 {len(empty)} 条（记 0 分）：{'、'.join(empty)}")
    configs = {**evaluate.CONFIGS, "当前默认": DEFAULT_WEIGHTS}
    results = [evaluate.evaluate(index, qs, w, name) for name, w in configs.items()]
    print(f"{len(qs)} 个问题，索引 {len(index.chunks)} 块（只用关键词检索，不调用向量模型）\n")
    print(evaluate.table(results))
    if results[-1].misses:
        print(f"\n当前默认参数下前 5 名没命中：{'、'.join(results[-1].misses)}")


def cmd_guides_add(args: argparse.Namespace) -> None:
    from .rag.search import Index, import_guides

    index = Index.load()
    defaults = {k: v for k, v in (("characters", args.character), ("scene", [args.scene] if args.scene else None),
                                   ("version", args.version), ("source", args.source)) if v}
    total = 0
    for p in args.paths:
        try:
            for f, n in import_guides(index, Path(p), defaults):
                print(f"  {f}：{n} 块")
                total += n
        except (ValueError, OSError) as e:
            raise SystemExit(f"错误：{e}") from e
    _embed_index(index)
    index.save()
    print(f"导入 {total} 块，索引在 {index.root}")
    if not index.meta.get("characters"):
        print("提示：还没运行 tc rag build，没法按角色名自动标注；可以在 front matter 里写 characters")


def cmd_guides_list(args: argparse.Namespace) -> None:
    from .rag.search import Index

    docs: dict[str, list] = {}
    for c in Index.load().chunks:
        if c.kind == "guide":
            docs.setdefault(c.doc, []).append(c)
    if not docs:
        print("还没有导入攻略：tc guides add <文件或目录>")
    for doc, cs in docs.items():
        c = cs[0]
        print(f"{c.title.split('·')[0]}  {len(cs)} 块  版本 {c.version or '-'}  {c.source}  {c.url}\n    {doc}")


def cmd_ask(args: argparse.Namespace) -> None:
    from .service.knowledge import ask

    r, hits = ask(args.question, args.k, args.character, args.scene, profile=_profile(args, optional=True),
                  use_account=False if args.no_account else None)
    for n in r.notes:
        print(f"注意：{n}")
    ctx = r.account
    if ctx and ctx.attached:
        detail = f"，详细：{'、'.join(ctx.focus)}" if ctx.focus else ""
        print(f"附带了账号练度摘要（{ctx.chars} 字，约 {ctx.tokens} tokens{detail}；不含 UID）。"
              "不想附带：--no-account，或 tc config set ask.account off")
        if not ctx.confirmed:
            print("提示：第一次附带账号数据。确认后 tc config set ask.account on 不再提示；--show-context 看发了什么")
        if args.show_context:
            print(f"\n----- 发给模型的账号摘要 -----\n{ctx.text}\n-----------------------------\n")
    if not hits and not (ctx and ctx.attached and r.llm):
        print("没有检索到相关资料，无法回答。" + ("索引是空的：先运行 tc rag build 或 tc guides add。" if r.empty_index else ""))
        return
    if not r.llm:
        print("没有配置对话模型（tc config），下面只列出检索到的资料：")
        print_hits(hits)
        return
    print(r.answer)
    if not hits:
        print("\n注意：没有检索到攻略，这个回答只依据账号数据和模型自己的知识。")
        return
    if not r.used:
        print("\n注意：回答里没有标注引用，请对照下面的资料核实。")
    print("\n出处：")
    for n in r.used or range(1, len(hits) + 1):
        print(f"  [{n}] {hits[n - 1].cite()}")
    for line in r.licenses:
        print(f"  {line}")

# 体力按期望掉落估算（cultivation/stats.py，世界等级 1~9）；不给时用账号的（设置里指定的或按冒险等阶推的）
WORLD_LEVEL_ARG = {"type": int, "default": None, "choices": range(1, 10), "metavar": "1-9",
                   "help": "世界等级，影响每次期望掉落和体力估算（默认按账号：网页设置里指定的，或按冒险等阶推）"}


def _scene_args(sp: argparse.ArgumentParser) -> None:
    sp.add_argument("kind", choices=["abyss", "theater", "stygian", "domain"],
                    help="abyss 深渊 / theater 剧诗 / stygian 幽境危战 / domain 秘境")
    sp.add_argument("keyword", nargs="?", help="秘境名、入口名或掉落的圣遗物套装名，如「绝缘」")
    sp.add_argument("--floor", default="12", help="深渊层数，如 12 或 9-12")
    sp.add_argument("--schedule", type=int, help="深渊期数（默认当期）")
    sp.add_argument("--domain-type", default="artifact", choices=["artifact", "talent", "weapon"])


def cmd_plan_have_sync(args: argparse.Namespace) -> None:
    """照胡桃「从养成计算器刷新背包」：把计划条目交给米游社养成计算器，按返回的缺少数量反推已有材料；
    顺带把计算器的材料需求和本地计算（cultivation/calc.py）对照。"""
    from .game.metadata import Metadata

    have_sync(_profile(args), args.plan, Metadata(), lambda what: _confirm_calculator(args, what))


def have_sync(p: GameProfile, plan_name: str | None, meta, confirm, session=None) -> None:
    """tc plan have-sync 的主体（service/sync.have_sync）。confirm(说明) 返回是否继续；
    session 同 sync_profile（tc refresh --have 共用）。"""
    svc_sync.have_sync(p, plan_name, meta, confirm, lambda: session or _session(p), print)

def _rating_inputs(args: argparse.Namespace):
    """评分命令共用：元数据、库存（--inventory 或账号的合并背包）、中英名。"""
    from .game.metadata import Metadata
    from .service import rating as svc_rating

    meta = Metadata()
    inv = svc_sync.load_backpack(None if args.inventory else _profile(args), args.inventory and Path(args.inventory))
    return meta, inv, svc_rating.names_for(meta)


def cmd_characters(args: argparse.Namespace) -> None:
    """角色养成评分（rating/score.py）：列表，或 --detail 看各项拆分和还差什么。"""
    from .advisor.profile import build_profiles
    from .service import rating as svc_rating

    meta, inv, names = _rating_inputs(args)
    profiles, warnings = build_profiles(inv, meta, engine="formula", names=names)
    ratings = svc_rating.rate_inventory(inv, meta, profiles, names)
    if args.json:
        print(json.dumps({k: v.model_dump() for k, v in ratings.items()}, ensure_ascii=False, indent=2))
        return
    if args.detail:
        r = ratings.get(args.detail) or next((v for v in ratings.values() if v.key == args.detail), None)
        if not r:
            raise SystemExit(f"库存里没有「{args.detail}」，或者没有它的培养方向")
        total = "—" if r.total is None else f"{r.total:.0f}"
        print(f"{r.character} 养成评分 {total}（{r.tier}）按「{r.build}」配装 · 定位 {'/'.join(r.roles)}")
        for i in r.items:
            score = "不计分" if i.score is None else f"{i.points:4.1f} / {i.weight:g}"
            print(f"  {i.label:4} {score:>12}  {i.detail}")
            for g in i.gaps:
                print(f"         还差：{g}")
        for slot, p in r.pieces.items():
            print(f"  {slot:8} {p.score:5.1f} {p.tier}  有效词条 {p.effective:g} / 上限 {p.ceiling:g}"
                  + (f"  {'；'.join(p.notes)}" if p.notes else ""))
        print("来源：" + "；".join(r.sources))
        return
    rows = sorted(ratings.values(), key=lambda r: -(r.total if r.total is not None else -1))
    print(f"{'角色':10}{'评分':>6} {'分档':6}{'等级':>5}{'天赋':>5}{'武器':>5}{'套装':>5}{'主词条':>6}{'副词条':>6}{'充能':>5}  命座")
    for r in rows:
        cells = {i.key: ("-" if i.score is None else f"{i.score * 100:.0f}") for i in r.items}
        total = "—" if r.total is None else f"{r.total:.0f}"
        cons = next((i.detail.split(" ")[0] for i in r.items if i.key == "constellation"), "")
        print(f"{r.character:10}{total:>6} {r.tier:6}" + "".join(
            f"{cells.get(k, '-'):>5}" for k in ("level", "talents", "weapon", "sets"))
            + f"{cells.get('main_stats', '-'):>6}{cells.get('substats', '-'):>6}{cells.get('er', '-'):>5}  {cons}")
    print("各项是 0~100 的得分；口径见 docs/BUILD_TARGETS.md。tc characters --detail 角色名 看还差什么")
    for w in warnings:
        print(f"注意：{w}")


def cmd_artifacts(args: argparse.Namespace) -> None:
    """圣遗物评分：默认每件对装备者的分数和最适合的角色；--best-for 角色名 把背包按这个角色排序。"""
    from .rating.score import SLOT_ZH
    from .service import rating as svc_rating

    meta, inv, names = _rating_inputs(args)

    def describe(a) -> str:
        subs = "、".join(f"{names.to_display(s.key)}{s.value:g}" for s in a.substats)
        return f"{names.to_display(a.setKey)} {SLOT_ZH.get(a.slotKey, a.slotKey)} {names.to_display(a.mainStatKey)} +{a.level}（{subs}）"

    if args.best_for:
        t, rows = svc_rating.ranked_for(inv, meta, args.best_for, names, args.slot or "")
        print(f"背包里对{t.name}最好的圣遗物（共 {len(rows)} 件，显示前 {args.top}）：")
        for i, a, s in rows[:args.top]:
            owner = names.to_display(a.location) if a.location else "背包"
            print(f"  #{i:<4}{s.score:5.1f} {s.tier}  {describe(a)}  装备者：{owner}  有效词条 {s.effective:g}"
                  + (f"  {'；'.join(s.notes)}" if s.notes else ""))
        return
    res = svc_rating.rate_artifacts(inv, meta, args.scope, names)
    for r in res.artifacts:
        a = inv.artifacts[r.index]
        if args.slot and a.slotKey != args.slot:
            continue
        own = f"{r.owner} {r.owner_score.score:.0f}（{r.owner_score.tier}）" if r.owner and r.owner_score else (r.owner or "背包")
        best = "、".join(f"{b.character} {b.score:.0f}" for b in r.best)
        print(f"#{r.index:<4}{describe(a)}\n      装备者：{own}  最适合：{best}")
    for w in res.warnings:
        print(f"注意：{w}")


def cmd_proposals(args: argparse.Namespace) -> None:
    """培养方案：方向 × 档位（轻度 / 中度 / 深度），--add-to 把选中的一个方案加进养成计划。"""
    from .service import proposals as svc

    p = _profile(args)
    res = svc.for_profile(p, args.name, args.mode, args.tier, args.direction, args.world_level, args.daily_resin,
                          report=print)
    if args.json:
        print(res.model_dump_json(indent=2))
        return
    for r in (res.local, res.ai):
        if r is None:
            continue
        print(f"\n{r.character} 培养方案（{'本地计算' if r.mode == 'local' else 'AI 推荐'}）" + ("：已毕业" if r.graduated else ""))
        names = {d.id: d for d in r.directions}
        for d in r.directions:
            print(f"  方向 {d.id} {d.name}" + ("（已毕业）" if d.graduated else "") + f"\n    {d.description}")
        for x in r.items:
            e, c = x.effect, x.cost
            head = f"  [{x.direction} {x.tier_label}]" + ("（未通过校验：" + x.invalid_reason + "）" if x.invalid else "")
            if x.done:
                print(head + " 已达成")
                continue
            score = f"评分 {e.score_from:.0f} → {e.score_to:.0f}" if e.score_from is not None and e.score_to is not None else ""
            dmg = f" · 代表伤害 {e.damage_from:,.0f} → {e.damage_to:,.0f}" if e.damage_to else ""
            print(f"{head} {score}{dmg} · 材料 {c.resin} 体力（{c.days} 天）+ 圣遗物约 {c.artifact_resin} 体力，"
                  f"合计约 {c.total_days} 天")
            for t in x.targets:
                print(f"      · {t}")
            if x.weapon and x.weapon.note:
                print(f"      武器：{x.weapon.note}")
            gaps = [f"{m.name} 缺 {m.gap}" for m in c.materials if m.gap]
            if gaps:
                print(f"      材料缺口：{'、'.join(gaps[:8])}" + (" …" if len(gaps) > 8 else ""))
            if x.reason:
                print(f"      理由：{x.reason}")
            if x.direction not in names:
                print(f"      （方向 {x.direction} 不在候选里）")
        for w in r.warnings:
            print(f"注意：{w}")
        print("圣遗物体力是估算（口径见 docs/BUILD_TARGETS.md 第 8 节）；材料体力同 tc plan show")
    if args.add_to:
        pool = [x for x in (res.local or res.ai).items if not x.invalid and not x.done]
        if len(pool) != 1:
            raise SystemExit(f"--add-to 要正好选中一个方案（现在 {len(pool)} 个）：用 --direction 和 --tier 各指定一个")
        prev = svc.apply(p, args.add_to, pool[0], args.strategy, args.create, dry_run=True)
        actions = {"add": "新增", "update": "修改", "skip": "跳过", "same": "不变"}
        for ch in prev.changes:
            print(f"  {actions[ch.action]} {ch.after.label() if ch.after else ch.name}"
                  + (f"（原来：{ch.before.label()}）" if ch.before and ch.action != "same" else ""))
        if not args.yes and input(f"加入养成计划「{args.add_to}」？[y/N] ").strip().lower() not in ("y", "yes"):
            print("已取消")
            return
        out = svc.apply(p, args.add_to, pool[0], args.strategy, args.create)
        print(f"已加入养成计划「{out.plan}」" + ("（新建）" if out.created else "") + "，tc plan show 查看材料")
        for n in out.notes:
            print(f"注意：{n}")


def cmd_ui(args: argparse.Namespace) -> None:
    """网页版：只监听 127.0.0.1，打开带一次性 token 的链接。"""
    try:
        from .web import app
    except ImportError as e:
        raise SystemExit(f"网页版需要可选依赖：在项目目录运行 uv sync --extra web（{e.name} 没装）") from e
    if args.no_browser:
        print("加了 --no-browser：把下面的链接复制到浏览器打开")
    app.run(args.port, open_browser=not args.no_browser)


def main() -> None:
    utf8_stdio()
    p = argparse.ArgumentParser(prog="tc", description="teyvat-copilot 的命令行。想用网页版就 tc ui；子命令后面加 -h 看具体用法。")
    sub = p.add_subparsers(required=True)
    # 读写账号数据的命令共用：--account 临时指定账号
    acc = argparse.ArgumentParser(add_help=False)
    acc.add_argument("--account", metavar="昵称|UID|aid", help="临时指定账号（默认用当前账号，见 tc account list）")

    lg = sub.add_parser("login", help="米游社登录：默认扫码；--from-hutao 从胡桃导入；--mobile 用手机号验证码")
    lg.add_argument("--mobile", help="手机号（不含 +86）")
    lg.add_argument("--from-hutao", action="store_true", help="导入复活版胡桃里已登录账号的 Cookie（账号列表 →「复制 Cookie」）")
    # 扫码：默认在本机临时网页显示二维码和状态；SSH / 打不开浏览器时自动退回终端
    lg.add_argument("--qr-terminal", action="store_true", help="扫码时在终端打印 ASCII 二维码，不打开浏览器")
    lg.add_argument("--qr-image", type=Path, metavar="路径", help="把二维码存成图片（.png 或 .svg），过期刷新时覆盖")
    lg.add_argument("--qr-interval", type=float, default=2.0, metavar="秒", help="查询扫码状态的间隔（默认 2）")
    lg.add_argument("--qr-timeout", type=float, default=180, metavar="秒", help="每张二维码最多等多久（默认 180）")
    lg.set_defaults(func=cmd_login)

    am = sub.add_parser("account", help="多账号管理：list / use / rename / remove；export 导出练度文本").add_subparsers(required=True)
    am.add_parser("list", help="列出所有米游社账号和其下的 UID（不显示凭证）").set_defaults(func=cmd_account_list)
    ax = am.add_parser("export", parents=[acc], help="导出练度文本（Markdown / 纯文本，不含 UID），贴给任何外部 AI")
    ax.add_argument("--format", choices=["md", "text"], default="md")
    ax.add_argument("--brief", action="store_true", help="每个角色只写一行概要（默认写详细配装）")
    ax.add_argument("--character", action="append", help="只导出这个角色，可重复")
    ax.add_argument("-o", "--output", help="写到文件，不给时打印")
    ax.set_defaults(func=cmd_account_export)
    au = am.add_parser("use", help="切换当前账号")
    au.add_argument("name", metavar="昵称|UID|aid")
    au.set_defaults(func=cmd_account_use)
    an = am.add_parser("rename", help="给 UID 加备注名，之后也能用备注名指定账号")
    an.add_argument("name", metavar="昵称|UID|aid")
    an.add_argument("remark", metavar="备注名")
    an.set_defaults(func=cmd_account_rename)
    ar = am.add_parser("remove", help="删除一个 UID 的数据；给 aid 时删除整个米游社账号")
    ar.add_argument("name", metavar="昵称|UID|aid")
    ar.add_argument("--yes", action="store_true", help="不再确认")
    ar.set_defaults(func=cmd_account_remove)

    d = sub.add_parser("doctor", parents=[acc], help="登录后逐项检查：游戏角色、authkey、网页 cookie、角色同步")
    d.set_defaults(func=cmd_doctor)

    sc = sub.add_parser("scene", help="查看关卡：深渊每间怪物和抗性、剧诗限定元素、秘境")
    _scene_args(sc)
    sc.add_argument("--json", action="store_true")
    sc.set_defaults(func=cmd_scene)

    ad = sub.add_parser("advise", parents=[acc], help="配队 + 配装 + 手法推荐（本地规则 / AI / 两者对比）")
    _scene_args(ad)
    ad.add_argument("--mode", default="local", choices=["local", "ai", "both"])
    ad.add_argument("--team", action="append", help="指定队伍，逗号分隔，可重复，如 --team 胡桃,行秋,夜兰,钟离")
    ad.add_argument("--inventory", help="GOOD 文件（默认读账号的背包：合并结果 > 米游社同步 > GOOD 导入）")
    ad.add_argument("--bettergi", metavar="DIR", help="把手法导出为 BetterGI 战斗策略到这个目录")
    ad.add_argument("--engine", default="formula", choices=["formula", "rules"],
                    help="练度和配装：formula 按面板和伤害公式算、在库存里搜配装（缺数据自动降级）；rules 旧的手拍规则")
    ad.set_defaults(func=cmd_advise)

    sy = sub.add_parser("systems", parents=[acc], help="体系规划：用全角色配队，看离哪个体系最近、抽谁最值（docs/TEAM_SYSTEM_PLANNER.md）")
    sy.add_argument("unlock", nargs="?", metavar="角色", help="只看抽这个角色能解锁什么")
    sy.add_argument("--tier", default="standard", choices=["standard", "graduate"], help="没拥有的角色按哪档练度：标准 / 毕业")
    sy.add_argument("--scope", default="combined",
                    choices=["combined", "abyss", "theater", "stygian", "overworld", "abyss_next", "theater_next"],
                    help="评估范围：综合（本期深渊 0.4 / 剧诗 0.3 / 幽境 0.2 / 大世界 0.1）或只看一类关卡（含下期深渊、下期剧诗）")
    sy.add_argument("--next", action="store_true",
                    help="也算下期深渊、下期剧诗（--json 时一起输出；--scope 选下期时自动打开；多花约一倍时间）")
    sy.add_argument("--threshold", type=float, default=None, help="「深渊够用」阈值：每个半间相对得分 ≥ 这个数（默认 85）")
    sy.add_argument("--primogems", type=int, default=0, help="原石（给了才算到卡池结束的抽到概率）")
    sy.add_argument("--fates", type=int, default=0, help="纠缠之缘")
    sy.add_argument("--top", type=int, default=10)
    sy.add_argument("--inventory", help="GOOD 文件（默认读账号的背包）")
    sy.add_argument("--refresh", action="store_true", help="忽略缓存重新计算")
    sy.add_argument("--verbose", action="store_true", help="打印计算进度")
    sy.add_argument("--json", action="store_true")
    sy.set_defaults(func=cmd_systems)

    pa = sub.add_parser("pull-advice", parents=[acc],
                        help="该抽谁：当期、下期 UP 的角色和武器逐个给结论、理由、概率和不抽会怎样，再比多期方案（docs/TEAM_SYSTEM_PLANNER.md §14）")
    pa.add_argument("--scope", default="combined",
                    choices=["combined", "abyss", "theater", "stygian", "overworld", "abyss_next", "theater_next"],
                    help="评估范围（同 tc systems）")
    pa.add_argument("--tier", default="standard", choices=["standard", "graduate"], help="没拥有的角色按哪档练度")
    pa.add_argument("--primogems", type=int, default=0, help="原石（给了才算到卡池结束的抽到概率）")
    pa.add_argument("--fates", type=int, default=0, help="纠缠之缘")
    pa.add_argument("--starglitter", type=int, default=0, help="星辉")
    pa.add_argument("--welkin", action="store_true", help="有空月祝福（收入每天 +90，按估算时才加）")
    pa.add_argument("--income", default="auto", choices=["auto", "estimate"],
                    help="收入：auto 有旅行者札记就按它，estimate 一律按估算")
    pa.add_argument("--no-refund", action="store_true", help="不估算抽卡中返还的星辉、星尘")
    pa.add_argument("--next", action="store_true", help="也算下期深渊、下期剧诗（--scope 选下期时自动打开）")
    pa.add_argument("--top", type=int, default=6, help="多期方案列几个")
    pa.add_argument("--inventory", help="GOOD 文件（默认读账号的背包）")
    pa.add_argument("--refresh", action="store_true", help="忽略体系规划的缓存重新计算")
    pa.add_argument("--verbose", action="store_true", help="打印计算进度")
    pa.add_argument("--json", action="store_true")
    pa.set_defaults(func=cmd_pull_advice)

    sa = sub.add_parser("systems-apply", parents=[acc],
                        help="看成型队伍还差多少练度，把要升的等级、天赋、武器加进养成计划（先预览再确认）")
    sa.add_argument("team", metavar="体系id|角色,角色", help="体系 id（如 hutao_vape，取你已有的成员）或用逗号分隔的已有角色")
    sa.add_argument("--tier", default="standard", choices=["standard", "graduate"], help="对照哪档练度：标准 / 毕业")
    sa.add_argument("--plan", help="加到哪个养成计划（默认当前计划）")
    sa.add_argument("--create", action="store_true", help="计划不存在时新建")
    sa.add_argument("--strategy", default="keep_higher", choices=["keep_higher", "overwrite", "skip"],
                    help="和计划里已有条目冲突时：保留较高目标 / 覆盖 / 跳过")
    sa.add_argument("--inventory", help="GOOD 文件（默认读账号的背包）")
    sa.add_argument("--yes", action="store_true", help="不询问直接写入")
    sa.add_argument("--json", action="store_true", help="和 --yes 一起用：直接写入并输出结果 JSON")
    sa.set_defaults(func=cmd_systems_apply)

    sp_ = sub.add_parser("systems-propose", parents=[acc],
                         help="体系草稿：local 把本地推算的体系（全角色搜索、你的战绩、全服统计）导出成可审阅的 YAML；"
                              "ai 让大模型提新体系，本地校验后存成草稿（docs/TEAM_SYSTEM_PLANNER.md §11）")
    sp_.add_argument("--mode", default="local", choices=["local", "ai"])
    sp_.add_argument("--out", help="写到哪个文件（默认数据目录的 systems/derived.yaml 或 systems/ai_drafts.yaml）；"
                                   "写进仓库 data/rules/ 时只导出全角色搜索的结果")
    sp_.add_argument("--tier", default="standard", choices=["standard", "graduate"], help="local：全角色搜索按哪档练度")
    sp_.add_argument("--inventory", help="local：GOOD 文件（默认读账号的背包）")
    sp_.add_argument("--max", type=int, default=8, help="ai：最多几个草稿")
    sp_.add_argument("--characters", help="ai：优先覆盖这些角色（逗号分隔；默认挑体系表里出现最少的）")
    sp_.add_argument("--promote", metavar="ID", help="转成人工整理：把这个推算体系或已接受的 AI 草稿输出成 data/rules/systems.yaml "
                                                       "格式的片段（只打印，不改文件）")
    sp_.set_defaults(func=cmd_systems_propose)

    up = sub.add_parser("upgrade", parents=[acc], help="养成优先级：先练谁、先升哪个天赋、今天刷哪个秘境（不给关卡时只看账号）")
    up.add_argument("kind", nargs="?", choices=["abyss", "theater", "stygian", "domain"],
                    help="abyss 深渊 / theater 剧诗 / stygian 幽境危战 / domain 秘境；不填只看账号")
    up.add_argument("keyword", nargs="?", help="秘境名、入口名或掉落的圣遗物套装名")
    up.add_argument("--floor", default="12", help="深渊层数，如 12 或 9-12")
    up.add_argument("--schedule", type=int, help="深渊期数（默认当期）")
    up.add_argument("--domain-type", default="artifact", choices=["artifact", "talent", "weapon"])
    up.add_argument("--team", action="append", help="指定队伍，逗号分隔，可重复")
    up.add_argument("--mode", default="local", choices=["local", "ai", "both"])
    up.add_argument("--weekday", type=int, choices=range(1, 8), metavar="1-7", help="星期几（默认按服务器时间）")
    up.add_argument("--inventory", help="GOOD 文件（默认读账号的背包，同 tc advise）")
    up.add_argument("--world-level", **WORLD_LEVEL_ARG)
    up.set_defaults(func=cmd_upgrade)

    s = sub.add_parser("sync", parents=[acc], help="从米游社同步角色、命座、天赋和已装备的武器圣遗物")
    s.add_argument("--all", action="store_true", help="所有账号的所有 UID 依次同步")
    s.add_argument("--records", action="store_true", help="同时拉取深渊、剧诗、幽境危战和个人主页战绩（同 tc records sync）")
    s.add_argument("--ascension", action="store_true",
                   help="另外调米游社养成计算器拿角色的突破状态（可选功能，会先确认；默认按等级推算）")
    s.add_argument("--yes", action="store_true", help="--ascension 时不再确认")
    s.set_defaults(func=cmd_sync)

    rc = sub.add_parser("records", help="本人战绩：深渊、剧诗、幽境危战、个人主页（sync 拉取 / show 查看）").add_subparsers(required=True)
    rcs = rc.add_parser("sync", parents=[acc], help="从米游社拉取战绩，存到 UID 目录的 records/；不指定类别时全部拉取")
    rcs.add_argument("--all", action="store_true", help="所有账号的所有 UID 依次拉取")
    for k, h in (("abyss", "深境螺旋（本期和上期）"), ("theater", "幻想真境剧诗"), ("stygian", "幽境危战"), ("index", "个人主页统计")):
        rcs.add_argument(f"--{k}", action="store_true", help=h)
    rcs.set_defaults(func=cmd_records_sync)
    rsh = rc.add_parser("show", parents=[acc], help="查看已保存的战绩")
    rsh.add_argument("kind", choices=["abyss", "theater", "stygian", "index"],
                     help="abyss 深渊 / theater 剧诗 / stygian 幽境危战 / index 个人主页")
    rsh.add_argument("--period", default="本期", help="本期（默认，已保存的最新一期）、上期，或数字期数")
    rsh.add_argument("--all", action="store_true", help="所有 UID 的都显示")
    rsh.add_argument("--json", action="store_true", help="输出接口原始数据")
    rsh.set_defaults(func=cmd_records_show)

    f = sub.add_parser("gacha-fetch", parents=[acc], help="拉取全部抽卡记录（默认用已登录账号生成 authkey）")
    f.add_argument("--all", action="store_true", help="所有账号的所有 UID 依次拉取")
    f.add_argument("--game-dir", help="改为从游戏缓存读取 authkey（不登录米游社时使用，需在 Windows 上）")
    f.add_argument("--url", help="直接给带 authkey 的祈愿记录地址")
    f.set_defaults(func=cmd_gacha_fetch)

    g = sub.add_parser("gacha-plan", parents=[acc], help="抽卡规划：达成目标的概率；--advise 结合卡池和账号缺口给出抽不抽")
    g.add_argument("--primogems", type=int, default=0)
    g.add_argument("--fates", type=int, default=0, help="纠缠之缘数量")
    g.add_argument("--starglitter", type=int, default=0, help="现有无主的星辉（5 个换 1 抽，不限购）")
    g.add_argument("--stardust", type=int, default=0, help="现有无主的星尘（75 个换 1 抽，每月限 5 次）")
    g.add_argument("--stardust-redeemed", type=int, default=0, help="本月已经用星尘换了几个纠缠之缘（0~5）")
    g.add_argument("--no-refund", action="store_true", help="不估算抽卡中返还的星辉、星尘（用来对比）")
    g.add_argument("--four-star", default="dup", choices=list(planner.ASSUME),
                   help="没有角色数据时对四星命座的假设：new 多数没有 / dup 多为重复未满命（默认）/ full 大多已满命")
    g.add_argument("--days", type=int, default=0,
                   help="距离目标卡池的天数，用于估算收入（--advise 时不填则按距每个卡池结束的天数）")
    g.add_argument("--welkin", action="store_true")
    g.add_argument("--char-copies", type=int, default=0, help="要几个限定角色（0 命=1，2 命=3）")
    g.add_argument("--char-pity", type=int, help="角色池已垫抽数（不填则从抽卡记录读取，读不到按 0）")
    g.add_argument("--char-guaranteed", action="store_true")
    g.add_argument("--weapon-copies", type=int, default=0)
    g.add_argument("--weapon-pity", type=int, help="武器池已垫抽数（不填则从抽卡记录读取，读不到按 0）")
    g.add_argument("--weapon-fate", action="store_true", help="定轨值已满")
    g.add_argument("--chronicled-copies", type=int, default=0, help="集录祈愿定轨目标要几个（保底从抽卡记录读）")
    g.add_argument("--topup", metavar="档位,…", help="算一算充值：逗号分隔的档位（元），如 648,648,98；默认不充值")
    g.add_argument("--topup-custom", type=int, default=0, metavar="元", help="自定义充值金额，按档位从大到小拆")
    g.add_argument("--first-double", metavar="档位,…", help="首充双倍还没用掉的档位，如 648,328；不给就按非首充算")
    g.add_argument("--buy-welkin", type=int, default=0, metavar="次", help="算上新买几次空月祝福（30 元）")
    g.add_argument("--battle-pass", action="store_true", help="算上珍珠纪行（68 元，按升满 50 级）")
    g.add_argument("--uigf", help="抽卡记录 UIGF 文件（默认用当前账号 tc gacha-fetch 导出的记录）")
    g.add_argument("--advise", action="store_true", help="对当前和即将开放的 UP 五星给出「抽 / 可抽 / 跳过」")
    g.add_argument("--mode", default="local", choices=["local", "ai", "both"], help="--advise 的模式")
    g.add_argument("--inventory", help="GOOD 文件（默认用 tc sync 的结果）")
    g.add_argument("--target", metavar="名字", help="--advise 时规划这个五星：在哪一期、到时候的抽数和概率（含复刻预测）")
    g.add_argument("--months", type=int, default=36, help="--advise 时复刻预测看多远（月），默认 3 年，让「最晚」落在范围内")
    g.set_defaults(func=cmd_gacha_plan)

    bn = sub.add_parser("banners", help="卡池时间线：当前、即将开放（元数据 + 官方公告）、最近；--predict 显示复刻预测")
    bn.add_argument("--recent", type=int, default=2, help="列出最近几期已结束的卡池")
    bn.add_argument("--history", metavar="名字", help="角色或武器名，列出历次 UP 和复刻间隔（加 --predict 显示复刻预测）")
    bn.add_argument("--predict", action="store_true", help="按版本日历和历史复刻间隔预测未来各期（不是官方信息）")
    bn.add_argument("--months", type=int, default=3, help="看多远（月）")
    bn.add_argument("--top", type=int, default=4, help="--predict 每期列几个最可能复刻的五星")
    bn.set_defaults(func=cmd_banners)

    nt = sub.add_parser("note", parents=[acc], help="实时便笺：树脂、洞天宝钱、委托、派遣、参量质变仪、周本半价（米游社）")
    nt.add_argument("--all", action="store_true", help="所有登录过的账号")
    nt.add_argument("--json", action="store_true")
    nt.set_defaults(func=cmd_note)

    rf_ = sub.add_parser("refresh", parents=[acc],
                         help="一次刷新实时便笺、角色同步、战绩（可选已有材料），共用一次人机验证")
    rf_.add_argument("--all", action="store_true", help="所有登录过的账号")
    rf_.add_argument("--have", action="store_true",
                     help="最后再用米游社养成计算器按所有计划反推已有材料（同 tc plan have-sync，会先确认）")
    rf_.add_argument("--yes", action="store_true", help="--have 时不再确认")
    rf_.set_defaults(func=cmd_refresh)

    td = sub.add_parser("today", parents=[acc], help="今日简报：便笺、今天开放的秘境、计划进度、卡池、活动、深渊剩余天数、生日")
    td.add_argument("--all", action="store_true", help="所有登录过的账号（卡池、活动等共用的块只显示一次）")
    td.add_argument("--json", action="store_true", help="输出结构化数据")
    td.add_argument("--no-note", action="store_true", help="不请求米游社便笺（养成计划按一天 180 体力估算）")
    td.add_argument("--fresh", action="store_true",
                    help="重新拉便笺；默认 10 分钟内（tc config set note.cache_minutes N）用缓存并按时间推算树脂和派遣")
    td.set_defaults(func=cmd_today)

    i = sub.add_parser("inventory-import", parents=[acc], help="导入 GOOD 文件（同 tc inventory import）")
    i.add_argument("file")
    i.set_defaults(func=cmd_inventory_import)

    iv = sub.add_parser("inventory", help="背包：import 导入 GOOD / scan 调用外部扫描器（Windows）/ ocr 识别截图或录屏 / "
                                          "autoscan 自动扫描（Windows）/ capture 抓包导入（Windows）/ diff 对比两份 GOOD / enka 读角色展柜")
    isub = iv.add_subparsers(required=True)
    ii = isub.add_parser("import", parents=[acc], help="导入 yas / Inventory Kamera / 椰羊等导出的 GOOD 文件")
    ii.add_argument("file")
    ii.add_argument("--append", action="store_true", help="追加到已有的扫描结果，而不是替换")
    ii.set_defaults(func=cmd_inventory_import)
    isc = isub.add_parser("scan", parents=[acc], help="调用自己下载的扫描器扫背包，导出 GOOD 后自动导入（只能在 Windows 上）")
    isc.add_argument("--scanner", required=True, choices=list(scanners.SCANNERS),
                     help="；".join(f"{k}：{v.title}" for k, v in scanners.SCANNERS.items()))
    isc.add_argument("--exe", help="扫描器可执行文件路径（给过一次会记住，存在数据目录的 scanners.json）")
    isc.add_argument("--output-dir", help="扫描器的导出目录（默认：yas 在 exe 同目录，Inventory Kamera 在 exe 旁的 GenshinData，AdeptiScanner 在 ScannerFiles）")
    isc.add_argument("--timeout", type=float, default=3600, help="最多等多少秒")
    isc.add_argument("--append", action="store_true", help="追加到已有的扫描结果，而不是替换")
    isc.add_argument("extra", nargs=argparse.REMAINDER, help="-- 之后的参数原样传给扫描器")
    isc.set_defaults(func=cmd_inventory_scan)
    io = isub.add_parser("ocr", parents=[acc], help="识别背包详情面板的截图或录屏（跨平台，需 uv sync --extra ocr）")
    io.add_argument("src", help="截图目录、单张截图或录屏文件（16:9 整屏截图，或已裁好的详情面板）")
    io.add_argument("--every", type=float, default=0.2, help="录屏每隔多少秒取一帧（同一画面连续两帧一样才识别）")
    io.add_argument("--include-uncertain", action="store_true", help="待确认的条目也收进 GOOD（默认只进待确认清单）")
    io.add_argument("--append", action="store_true", help="追加到已有的扫描结果，而不是替换（分几批截图时用）")
    io.set_defaults(func=cmd_inventory_ocr)
    ia = isub.add_parser("autoscan", parents=[acc],
                         help="（Windows，默认关闭）自动点开背包里的每一件并识别：会模拟鼠标点击和滚轮，开始前要确认风险说明")
    ia.add_argument("--kind", default="all", choices=["all", "artifact", "weapon", "character"],
                    help="扫哪些：all（默认）= 圣遗物 → 武器 → 角色一条龙、合并成一份结果；也可以只扫一类")
    ia.add_argument("--no-nav", action="store_true",
                    help="不自动导航：自己先打开对应界面（背包页签拉到最上面 / 角色界面属性页），只能配合单个 --kind")
    ia.add_argument("--min-rarity", type=int, default=None, choices=range(1, 6),
                    help="数出来的星级低于这个就停（背包按品质排序时低星都在最后）；默认同 GGScanner 和抓包导入："
                         "圣遗物 4、武器 3，1 = 全扫")
    ia.add_argument("--yes", action="store_true", help="跳过风险确认")
    ia.add_argument("--interval", type=float, default=0.0, help="每件之间至少间隔多少秒（默认 0 = 面板刷新完就点下一格）")
    ia.add_argument("--max-wait", type=float, default=0.2,
                    help="圣遗物点击后最多等面板刷新多少秒（默认 0.2，同 GGScanner；串件时调大）")
    ia.add_argument("--scroll-delay", type=float, default=0.2, help="翻页滚完后等多少秒（默认 0.2，最少 0.2）")
    ia.add_argument("--ocr-workers", type=int, default=4, help="后台 OCR 线程数（默认 4）")
    ia.add_argument("--ocr-threads", type=int, default=2, help="每个 OCR 线程给 onnxruntime 几个 CPU 线程（默认 2）")
    ia.add_argument("--max-items", type=int, default=0, help="每类最多扫多少件 / 多少个角色（0 = 不限，试跑时可以先扫 10 件）")
    ia.add_argument("--stop-key", default="esc", choices=["esc", "end", "pause", "f8", "f9", "f10", "f12"],
                    help="按这个键停止（移动鼠标、切走窗口也会停）")
    ia.add_argument("--dump", help="把每一件的截图存到这个目录（校准和排查用）")
    ia.add_argument("--calibrate", action="store_true",
                    help="只截一张图，画出网格、面板和导航取色的位置并打印取色值，不点击不按键（用来核对坐标）")
    ia.add_argument("--check-nav", action="store_true",
                    help="只走一遍导航（B 开背包、切页签、拉到顶、Esc、C 开角色界面、回大世界），每步截图，不点物品不识别")
    ia.add_argument("--include-uncertain", action="store_true", help="待确认的条目也收进 GOOD（默认只进待确认清单）")
    ia.add_argument("--append", action="store_true", help="追加到已有的扫描结果，而不是替换")
    ia.set_defaults(func=cmd_inventory_autoscan)
    icp = isub.add_parser("capture", parents=[acc],
                          help="（Windows，默认关闭）抓包导入：用 pktmon 抓登录时的数据包、解密出全部角色 / 武器 / 圣遗物，"
                               "要管理员权限和自备密钥，开始前确认风险说明（docs/CAPTURE.md）")
    icp_src = icp.add_mutually_exclusive_group()
    icp_src.add_argument("--pcap", help="不实时抓包，解析已有的 pcapng / pcap 文件（pktmon etl2pcap、Wireshark 都行）")
    icp_src.add_argument("--payloads", nargs="+", metavar="PATH",
                     help="不抓包也不解密，直接认已经解密好的消息文件（*.bin，每个文件一条；可以给目录）")
    icp.add_argument("--keys", nargs="+", metavar="PATH",
                     help="密钥目录或文件（gi.json、private_key_*.pem），默认数据目录的 capture_keys/")
    icp.add_argument("--duration", type=float, default=0, help="抓多少秒后自动结束（默认等你按回车）")
    icp.add_argument("--keep-capture", action="store_true", help="保留抓包文件（含登录凭证，默认解析完就删除）")
    icp.add_argument("--dump", help="把每条解密后的消息存到这个目录（排查协议变化用）")
    icp.add_argument("--min-weapon-rarity", type=int, default=3, choices=range(1, 6), help="只导出这个星级及以上的武器（默认 3）")
    icp.add_argument("--min-artifact-rarity", type=int, default=4, choices=range(1, 6),
                     help="只导出这个星级及以上的圣遗物（默认 4）")
    icp.add_argument("--yes", action="store_true", help="跳过风险确认")
    icp.add_argument("--append", action="store_true", help="追加到已有的扫描结果，而不是替换")
    icp.set_defaults(func=cmd_inventory_capture)
    idf = isub.add_parser("diff", help="两份 GOOD 文件逐项对比（比如自己的扫描和 GGScanner 的导出），列出角色、武器、圣遗物的差异")
    idf.add_argument("a", help="第一份 GOOD 文件")
    idf.add_argument("b", help="第二份 GOOD 文件")
    idf.add_argument("--limit", type=int, default=50, help="每类最多列多少条（默认 50）")
    idf.add_argument("--json", action="store_true")
    idf.set_defaults(func=cmd_inventory_diff)
    ie = isub.add_parser("enka", help="按 UID 读游戏内角色展柜（最多 8 个角色和身上的装备，不需要登录，国服可用），转成 GOOD 并合并")
    ie.add_argument("uid")
    ie.set_defaults(func=cmd_inventory_enka)

    ch = sub.add_parser("characters", parents=[acc], help="角色养成评分：等级、天赋、武器、圣遗物、充能，离培养方向的毕业还差什么")
    ch.add_argument("--detail", metavar="角色", help="看一个角色的各项拆分和还差什么")
    ch.add_argument("--inventory", help="用这个 GOOD 文件，不读账号数据")
    ch.add_argument("--json", action="store_true")
    ch.set_defaults(func=cmd_characters)
    af = sub.add_parser("artifacts", parents=[acc], help="圣遗物评分：每件对装备者的分数和最适合的角色；--best-for 按某个角色排序")
    af.add_argument("--best-for", metavar="角色", help="把背包里的圣遗物按对这个角色的分数排序")
    af.add_argument("--slot", choices=["flower", "plume", "sands", "goblet", "circlet"], help="只看一个部位")
    af.add_argument("--top", type=int, default=20, help="--best-for 时显示前几件")
    af.add_argument("--scope", choices=["owned", "all"], default="owned",
                    help="「最适合」在账号已有的角色里找（owned），还是全部有培养方向的角色（all）")
    af.add_argument("--inventory", help="用这个 GOOD 文件，不读账号数据")
    af.set_defaults(func=cmd_artifacts)
    pp = sub.add_parser("proposals", parents=[acc], help="培养方案：按方向 × 轻度 / 中度 / 深度给出养成目标、成本和预期效果")
    pp.add_argument("name", metavar="角色")
    pp.add_argument("--mode", choices=["local", "ai", "both"], default="local")
    pp.add_argument("--tier", action="append", choices=["light", "medium", "deep"], help="只看这一档，可重复")
    pp.add_argument("--direction", action="append", metavar="ID", help="只看这个方向（如 b0s0），可重复")
    pp.add_argument("--world-level", **WORLD_LEVEL_ARG)
    pp.add_argument("--daily-resin", type=int, default=180, help="每天用多少体力（默认 180）")
    pp.add_argument("--json", action="store_true")
    pp.add_argument("--add-to", metavar="计划", help="把选中的一个方案（--direction + --tier）加进这个养成计划")
    pp.add_argument("--create", action="store_true", help="--add-to 的计划不存在时新建")
    pp.add_argument("--strategy", choices=["overwrite", "keep_higher", "skip"], default="keep_higher",
                    help="和计划里已有条目冲突时：覆盖 / 保留较高目标（默认）/ 跳过")
    pp.add_argument("--yes", action="store_true", help="不再确认")
    pp.set_defaults(func=cmd_proposals)

    stp = sub.add_parser("stats", help="全服统计（胡桃数据库，默认关闭）：sync 拉取 / show 查看使用率、持有率、常见队伍")
    sts = stp.add_subparsers(required=True)
    ss = sts.add_parser("sync", help="拉取深渊和剧诗统计，缓存到数据目录的 meta/community/（需要 tc config set community.homa on）")
    ss.add_argument("--force", action="store_true", help="2 小时内同步过也重新拉取")
    ss.set_defaults(func=cmd_stats_sync)
    sh = sts.add_parser("show", help="查看缓存的统计")
    sh.add_argument("kind", nargs="?", default="abyss", choices=["abyss", "theater"])
    sh.add_argument("--character", metavar="角色", help="只看这个角色：各层使用率、持有率、命座分布、含他的队伍")
    sh.add_argument("--floor", type=int, default=12, help="深渊层数（默认 12）")
    sh.add_argument("--top", type=int, default=10)
    sh.set_defaults(func=cmd_stats_show)

    pl = sub.add_parser("plan", help="养成计划：材料需要/已有/缺口、体力、今天能刷什么（本地计算）").add_subparsers(required=True)
    pn = pl.add_parser("new", parents=[acc], help="新建计划并设为当前计划")
    pn.add_argument("name")
    pn.set_defaults(func=cmd_plan_new)
    pl.add_parser("list", parents=[acc], help="列出计划和条目，* 为当前计划").set_defaults(func=cmd_plan_list)
    pu = pl.add_parser("use", parents=[acc], help="切换当前计划")
    pu.add_argument("name")
    pu.set_defaults(func=cmd_plan_use)
    pr = pl.add_parser("remove", parents=[acc], help="删除计划")
    pr.add_argument("name")
    pr.add_argument("--yes", action="store_true", help="不再确认")
    pr.set_defaults(func=cmd_plan_remove)
    # 加条目的命令共用：--plan 指定计划、--from-current 取同步数据、--ascended
    target = argparse.ArgumentParser(add_help=False)
    target.add_argument("--plan", help="加到哪个计划（默认当前计划）")
    target.add_argument("--from-current", action="store_true", help="当前等级/天赋取同步数据（tc sync 或 GOOD 导入）")
    target.add_argument("--inventory", help="--from-current 用的 GOOD 文件（默认用同步数据）")
    target.add_argument("--from-level", type=int, default=1, help="当前等级（不用 --from-current 时）")
    target.add_argument("--ascended", action="store_true",
                        help="当前等级卡在 20/40/…/80 且已经突破（--from-current 时武器自动判断，角色米游社不给）")
    pa = pl.add_parser("add-avatar", parents=[acc, target], help="加角色：等级 + 天赋，同名条目会被替换")
    pa.add_argument("name", metavar="角色", help="中文名；旅行者写「旅行者（岩）」")
    pa.add_argument("--level", type=int, help="目标等级，最高 100（95/100 用无主的命星；不填不升级）")
    pa.add_argument("--talents", help="目标天赋 普攻,E,Q，如 9,9,9（不填不升天赋）")
    pa.add_argument("--from-talents", default="1,1,1", help="当前天赋（不用 --from-current 时）")
    pa.set_defaults(func=cmd_plan_add_avatar)
    pw = pl.add_parser("add-weapon", parents=[acc, target], help="加武器，同名条目会被替换")
    pw.add_argument("name", metavar="武器")
    pw.add_argument("--level", type=int, help="目标等级（默认满级）")
    pw.set_defaults(func=cmd_plan_add_weapon)
    pg = pl.add_parser("add-from-upgrade", parents=[acc], help="把 tc upgrade 排在前面的养成项加进计划（圣遗物跳过）")
    pg.add_argument("--top", type=int, default=5, help="取前几项")
    pg.add_argument("--team", action="append", help="指定队伍，逗号分隔，可重复，同 tc upgrade")
    pg.add_argument("--plan", help="加到哪个计划（默认当前计划）")
    pg.add_argument("--inventory", help="GOOD 文件（默认用同步数据）")
    pg.add_argument("--world-level", **WORLD_LEVEL_ARG)
    pg.set_defaults(func=cmd_plan_add_from_upgrade)
    ps = pl.add_parser("show", parents=[acc], help="材料汇总、缺口、体力、今天能刷什么、预计天数")
    ps.add_argument("--plan", help="看哪个计划（默认当前计划）")
    ps.add_argument("--weekday", type=int, choices=range(1, 8), metavar="1-7", help="星期几（默认按服务器时间）")
    ps.add_argument("--daily-resin", type=int, default=180, help="每天用多少体力（默认 180 自然恢复）")
    ps.add_argument("--world-level", **WORLD_LEVEL_ARG)
    ps.set_defaults(func=cmd_plan_show)
    pd = pl.add_parser("done", parents=[acc], help="完成一个条目，从计划里移除")
    pd.add_argument("name", metavar="角色或武器")
    pd.add_argument("--plan", help="哪个计划（默认当前计划）")
    pd.add_argument("--consume", action="store_true", help="同时从已有材料里扣掉这一项的用量")
    pd.set_defaults(func=cmd_plan_done)
    ph = pl.add_parser("have", parents=[acc], help="已有材料：不带参数列出；<材料名> <数量> 修改，数量 0 删除")
    ph.add_argument("name", nargs="?", metavar="材料名")
    ph.add_argument("count", nargs="?", type=int, metavar="数量")
    ph.set_defaults(func=cmd_plan_have)
    pi = pl.add_parser("have-import", parents=[acc], help="从 GOOD（materials 字段）、JSON 或 CSV 导入已有材料")
    pi.add_argument("file")
    pi.add_argument("--replace", action="store_true", help="先清空已有材料再导入（默认按材料覆盖数量）")
    pi.set_defaults(func=cmd_plan_have_import)
    py = pl.add_parser("have-sync", parents=[acc],
                       help="用米游社养成计算器反推计划条目用到的已有材料，并和本地计算对照（可选功能，会先确认）")
    py.add_argument("--plan", help="哪个计划（默认当前计划）")
    py.add_argument("--yes", action="store_true", help="不再确认")
    py.set_defaults(func=cmd_plan_have_sync)

    cf = sub.add_parser("config", help="对话模型和向量模型配置：show 查看（api_key 打码）/ set 修改 / test 测试连通")
    cf.add_argument("action", choices=["show", "set", "test"], nargs="?", default="show")
    cf.add_argument("key", nargs="?", help="配置项，如 llm.provider、llm.bin、llm.model、embedding.base_url、community.homa")
    cf.add_argument("value", nargs="?", help="新值；留空表示清除这一项")
    cf.set_defaults(func=cmd_config)

    mt = sub.add_parser("meta", help="随包游戏元数据快照（开发者用）：bundle 重新下载并生成元数据，avatars 预先下载角色头像").add_subparsers(required=True)
    mb = mt.add_parser("bundle", help="下载最新的胡桃元数据 + genshin-db 秘境，覆盖 game/bundled/（境外地址，可用 HTTPS_PROXY）")
    mb.add_argument("--ref", help="Snap.Metadata 的提交或分支，默认 main 最新提交")
    mb.add_argument("--out", help="输出目录，默认 src/teyvat_copilot/game/bundled/")
    mb.set_defaults(func=cmd_meta_bundle)
    ma = mt.add_parser("avatars", help="可选：把全部角色头像预先下载到本机数据目录的缓存（平时页面用到时按需下载）")
    ma.set_defaults(func=cmd_meta_avatars)
    mc = mt.add_parser("community", help="生成随包的社区队伍快照 game/bundled/community/：胡桃数据库深渊常见队伍、"
                                         "KQM gcsim 库的队伍（只存聚合后的事实，境外地址，可用 HTTPS_PROXY）")
    mc.add_argument("--only", choices=["homa", "kqm"], help="只更新一份")
    mc.add_argument("--kqm-limit", type=int, default=600, help="KQM gcsim 库看最近多少条（按提交时间从新到旧，默认 600）")
    mc.add_argument("--out", help="输出目录，默认 src/teyvat_copilot/game/bundled/community/")
    mc.set_defaults(func=cmd_meta_community)
    me = mt.add_parser("effects", help="把 Genshin Optimizer（MIT）的角色表转成效果表草稿，写到 data/rules/effects/characters/"
                                       "（已有的不覆盖；带条件的效果标 review: draft，人工审核后才参与计算）")
    me.add_argument("names", nargs="*", help="角色中文名")
    me.add_argument("--missing", action="store_true", help="所有还没有效果表的角色")
    me.add_argument("--compare", action="store_true", help="只和已有的手写效果表逐项对比，不写文件")
    me.add_argument("--force", action="store_true", help="覆盖已有的效果表（手写的会丢，慎用）")
    me.add_argument("--ref", help="Genshin Optimizer 的提交或分支，默认 master 最新提交")
    me.add_argument("--out", help="输出目录，默认 data/rules/effects/characters/")
    me.add_argument("--cache", help="下载缓存目录（按提交分目录，重复转换不再下载）")
    me.set_defaults(func=cmd_meta_effects)
    mk = mt.add_parser("check-kqm", help="用随包的 KQM gcsim 快照校验体系规划数值层的相对强弱（排序和量级，列出差得多的队伍）")
    mk.add_argument("--tier", default="standard", help="练度档位（data/rules/build_tiers.yaml），默认 standard")
    mk.add_argument("--max-cons", type=int, default=0, help="只比五星不超过几命的 KQM 条目，默认 0")
    mk.add_argument("--json", action="store_true", help="输出 JSON")
    mk.set_defaults(func=cmd_meta_check_kqm)

    rg = sub.add_parser("rag", help="攻略检索索引：build 重建游戏数据索引 / fetch 导入 wiki 攻略 / search 检索 / eval 评测")
    rsub = rg.add_subparsers(required=True)
    rb = rsub.add_parser("build", help="从胡桃元数据生成角色技能/命座、圣遗物套装、武器特效的索引")
    rb.set_defaults(func=cmd_rag_build)
    rs = rsub.add_parser("search", help="检索攻略片段")
    rs.add_argument("query")
    rs.add_argument("--character", action="append", help="只看涉及这个角色的片段，可重复")
    rs.add_argument("--scene", help="场景：深渊 / 剧诗 / 幽境危战 / 秘境 …")
    rs.add_argument("--min-version", help="只看不低于这个版本的资料，如 5.0")
    rs.add_argument("--kind", choices=["game", "guide"], help="game 游戏数据 / guide 攻略（自己导入的和 wiki 的）")
    rs.add_argument("-k", type=int, default=5)
    rs.set_defaults(func=cmd_rag_search)
    rf = rsub.add_parser("fetch", help="从开放许可的 wiki 导入攻略（目前只有原神 BWIKI，CC BY-NC-SA 4.0）")
    rf.add_argument("site", choices=["bwiki"])
    rf.add_argument("--kinds", default="character",
                    help="逗号分隔：character 角色攻略 / weapon 武器 / artifact 圣遗物套装 / challenge 深渊和剧诗总览；"
                         "后三类总是抓分类里的全部页面")
    rf.add_argument("--characters", help="角色名，逗号分隔，如 胡桃,夜兰")
    rf.add_argument("--all", action="store_true", help="全部角色攻略页（按「分类:角色攻略整合」列出）")
    rf.add_argument("--limit", type=int, help="每类最多抓几页")
    rf.set_defaults(func=cmd_rag_fetch)
    re_ = rsub.add_parser("eval", help="用评测集算 Recall@k 和 MRR，对比几组版本降权和攻略加权参数")
    re_.add_argument("--questions", default="tests/rag_eval/questions.jsonl")
    re_.set_defaults(func=cmd_rag_eval)

    gd = sub.add_parser("guides", help="导入自己的攻略（.md / .txt），作为 RAG 语料")
    gsub = gd.add_subparsers(required=True)
    ga = gsub.add_parser("add", help="导入文件或目录；同一文件重新导入会替换旧内容")
    ga.add_argument("paths", nargs="+")
    ga.add_argument("--character", action="append", help="front matter 没写 characters 时用这个，可重复")
    ga.add_argument("--scene", help="front matter 没写 scene 时用这个")
    ga.add_argument("--version", help="front matter 没写 version 时用这个")
    ga.add_argument("--source", help="front matter 没写 source 时用这个")
    ga.set_defaults(func=cmd_guides_add)
    gl = gsub.add_parser("list", help="列出已导入的攻略")
    gl.set_defaults(func=cmd_guides_list)

    ak = sub.add_parser("ask", parents=[acc], help="检索攻略后让对话模型回答，带 [n] 引用和出处；默认附带当前账号的练度摘要")
    ak.add_argument("question")
    ak.add_argument("--character", action="append", help="只检索涉及这个角色的片段，可重复")
    ak.add_argument("--scene")
    ak.add_argument("-k", type=int, default=6)
    ak.add_argument("--no-account", action="store_true", help="这次不附带账号练度摘要（长期关闭：tc config set ask.account off）")
    ak.add_argument("--show-context", action="store_true", help="打印发给模型的账号摘要")
    ak.set_defaults(func=cmd_ask)

    ui = sub.add_parser("ui", help="网页版：在本机启动服务并用浏览器打开（需要 uv sync --extra web）")
    ui.add_argument("--port", type=int, help="端口（默认 8765，被占用时自动往后找）")
    ui.add_argument("--no-browser", action="store_true", help="不自动打开浏览器，只打印链接")
    ui.set_defaults(func=cmd_ui)

    args = p.parse_args()
    if msg := STORE.migrate():
        print(msg)
    try:
        args.func(args)
    except (passport.PassportError, llm.LLMError, AccountError, PlanError) as e:
        raise SystemExit(f"错误：{e}") from e
    except ServiceError as e:
        raise SystemExit(e.message) from e


if __name__ == "__main__":
    main()
