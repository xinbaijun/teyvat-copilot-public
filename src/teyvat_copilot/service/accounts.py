"""账号：解析 --account、账号列表视图、切换 / 备注 / 删除、登录后的收尾、tc doctor、战绩类请求的会话。

下发给网页的只有 AccountView（白名单）：GameProfile、store.Account、passport.Account 一律不直接序列化。
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx
from pydantic import BaseModel

from ..account import gacha_log, passport, session
from ..account.store import LOCAL, AccountError, AccountStore, GameProfile
from . import Report, ServiceError, quiet


class AccountView(BaseModel):
    """账号列表里的一行（TECH_STACK §4.4）。不含任何凭证：登录状态只给布尔值。"""

    aid: str  # 米游社账号 id（不是凭证，页面默认只显示后 4 位）；只拉过抽卡记录的是 local
    uid: str  # 空串：米游社账号登录了，但还没选到原神 UID
    nickname: str = ""
    remark: str = ""
    region_name: str = ""
    level: int = 0
    current: bool = False
    synced_at: str = ""
    gacha_at: str = ""
    note_at: str | None = None  # 便笺缓存的拉取时间（ISO）
    logged_in: bool = False  # 有没有保存米游社凭证
    challenge_hint: str = ""  # session.expiry_hint() 的文字


def resolve(store: AccountStore, name: str | None, optional: bool = False) -> GameProfile | None:
    """--account 指定的账号，不传就用当前账号。所有读写账号数据的命令都从这里拿路径。
    optional：一个账号都没有时返回 None（用 --inventory、只做概率计算时不需要账号）。"""
    p = store.resolve(name)
    if p is None:
        if optional:
            return None
        raise AccountError("还没登录，先运行 `tc login`")
    if not p.uid:
        raise AccountError(f"米游社账号 {p.aid} 还没有选择原神 UID：运行 tc doctor 或重新 tc login")
    return p


def login_profiles(store: AccountStore) -> list[GameProfile]:
    """所有登录过米游社的 UID（--all 用）。"""
    profiles = [p for p in store.profiles() if p.uid and p.account_file.exists()]
    if not profiles:
        raise AccountError("还没登录，先运行 `tc login`")
    return profiles


def _note_at(p: GameProfile) -> str | None:
    try:
        return json.loads(p.note_file.read_text(encoding="utf-8"))["fetched_at"]
    except (OSError, ValueError, KeyError, TypeError):
        return None


def view(p: GameProfile, current: GameProfile | None) -> AccountView:
    return AccountView(aid=p.aid, uid=p.uid, nickname=p.nickname, remark=p.remark,
                       region_name=p.region_name or p.region, level=p.level,
                       current=bool(current and current.key == p.key), synced_at=p.synced_at, gacha_at=p.gacha_at,
                       note_at=_note_at(p) if p.uid else None,
                       logged_in=p.aid != LOCAL and p.account_file.exists(),
                       challenge_hint=session.expiry_hint(p.challenge_file) if p.aid != LOCAL else "")


def views(store: AccountStore) -> list[AccountView]:
    profiles = store.profiles()
    cur = store.current(profiles)
    return [view(p, cur) for p in profiles]


def use(store: AccountStore, name: str) -> GameProfile:
    p = store.resolve(name)
    if p is None:
        raise AccountError("还没有账号，先运行 tc login")
    store.set_current(p)
    return p


def rename(store: AccountStore, name: str, remark: str) -> GameProfile:
    p = store.resolve(name)
    if p is None:
        raise AccountError("还没有账号，先运行 tc login")
    p.remark = remark
    p.save()
    return p


def removal(store: AccountStore, name: str, whole: bool | None = None) -> tuple[GameProfile, bool, str]:
    """要删除的账号、是否删除整个米游社账号、给用户确认的说明。whole 为 None 时：按 aid 指定就删除整个米游社账号。"""
    p = store.resolve(name)
    if p is None:
        raise AccountError("还没有账号，先运行 tc login")
    whole = (name == p.aid or not p.uid) if whole is None else whole or not p.uid
    if whole:
        n = len([q for q in store.profiles() if q.aid == p.aid and q.uid])
        what = f"米游社账号 {p.aid} 的凭证，以及其下 {n} 个 UID 的全部数据"
    else:
        what = f"{p.label()} 的全部数据（抽卡记录、背包、建议），米游社凭证保留"
    return p, whole, what


def finish_login(store: AccountStore, account: passport.Account,
                 report: Report = quiet) -> tuple[Path, bool, list[GameProfile]]:
    """登录拿到凭证之后：先存 stoken（后面拉角色失败，比如盐过期时不用重新登录，改好后跑 tc doctor 即可），
    再拉绑定的原神角色。返回 (凭证路径, 是否新账号, 这个米游社账号下的 UID)。选哪个当当前账号由调用方决定。"""
    path, new = store.save_account(account)
    report(f"登录成功（米游社 aid {account.aid}），{'已作为新账号加入' if new else '已更新这个账号的凭证'}，保存在 {path}")
    roles = passport.fetch_game_roles(account)
    if not roles:
        raise ServiceError("no_data", "这个米游社账号没有绑定原神角色")
    return path, new, store.add_roles(account.aid, roles)


# ---------- 战绩类请求的会话 ----------

def challenge_hint(profile: GameProfile, report: Report = quiet) -> None:
    """缓存的 challenge 已经超过估计有效期时提醒一句（只读本地文件，不发请求）。"""
    if hint := session.expiry_hint(profile.challenge_file):
        report(f"注意：{hint}")


def open_session(store: AccountStore, profile: GameProfile, solver=None, report: Report = quiet):
    """一次命令里这个 UID 的战绩类请求（角色、战绩、便笺、养成计算器）共用的会话：同一个客户端、同一个 challenge。
    设备参数只经过 prepare_account，这里不处理。"""
    from ..account.session import RecordSession

    account = store.prepare_account(profile.account())
    challenge_hint(profile, report)
    return RecordSession(passport.web_cookies(account), account.device_id, account.device_fp,
                         profile.challenge_file, solver)


# ---------- tc doctor ----------

class Check(BaseModel):
    name: str
    ok: bool
    detail: str = ""


class DoctorResult(BaseModel):
    aid: str
    uid: str = ""
    app_version: str = ""
    checks: list[Check] = []
    challenge_stats: list[str] = []  # session.describe() 的文字


def doctor(store: AccountStore, name: str | None, report: Report = quiet, solver=None) -> DoctorResult:
    """登录后逐步检查各个接口，定位是哪一步失败。每做完一项 report 一行（同 tc doctor 的输出）。
    solver：角色同步那一步要人机验证时用（网页版传 WebSolver，CLI 不传就在浏览器临时页里完成）。"""
    profile = store.resolve(name)
    if profile is None:
        raise AccountError("还没登录，先运行 `tc login`")
    # 登录后拉角色失败的米游社账号还没有 UID，只读凭证
    account = store.prepare_account(profile.account())
    out = DoctorResult(aid=account.aid, uid=account.game_uid, app_version=passport.APP_VERSION)
    report(f"账号 aid={account.aid} UID={account.game_uid or '未选择'} App 版本 {passport.APP_VERSION}")

    def step(name, fn):
        try:
            c = Check(name=name, ok=True, detail=fn() or "")
            report(f"  ✓ {name}" + (f"：{c.detail}" if c.detail else ""))
        except Exception as e:  # noqa: BLE001 逐项检查，报出原因即可
            c = Check(name=name, ok=False, detail=f"{type(e).__name__}: {e}")
            report(f"  ✗ {name}：{c.detail}")
        out.checks.append(c)
        return c.ok

    def roles():
        rs = passport.fetch_game_roles(account)
        added = store.add_roles(account.aid, rs)
        if added and not account.game_uid:
            store.set_current(added[0])
            account.game_uid, account.region, account.nickname = added[0].uid, added[0].region, added[0].nickname
            out.uid = account.game_uid
        return "、".join(f"{r['nickname']}({r['game_uid']})" for r in rs) or "没有绑定原神角色"

    def gacha():
        url = passport.gacha_url_from_authkey(passport.gen_authkey(account))
        api, params = gacha_log.build_query(url, "301", "0")
        data = httpx.get(api, params=params, timeout=15).json()
        if data.get("retcode") != 0:
            raise RuntimeError(f"getGachaLog 返回 {data.get('retcode')}: {data.get('message')}")
        return f"角色活动祈愿第一页 {len(data['data']['list'])} 条"

    cookies = {}

    def web():
        cookies.update(passport.web_cookies(account))
        return "cookie_token / ltoken 已获取"

    def chars():
        from ..account import mihoyo
        inv = asyncio.run(mihoyo.fetch_inventory(cookies, int(account.game_uid), account.device_id,
                                                 solver=solver, challenge_file=profile.challenge_file,
                                                 device_fp=account.device_fp))
        return f"角色 {len(inv.characters)} 个"

    report("检查：")
    step(f"拉取绑定的游戏角色（getUserGameRolesByStoken，LK2 盐，App {passport.APP_VERSION}）", roles)
    step("生成 authkey 并拉抽卡记录（genAuthKey，LK2 盐）", gacha)
    if step("stoken 换网页 cookie（passport，X4 盐）", web):
        step("同步角色和配装（genshin.py）", chars)
    out.challenge_stats = session.describe(profile.challenge_file)
    return out
