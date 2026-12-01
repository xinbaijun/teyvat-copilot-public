"""端到端测试用的假米游社：环境变量 TC_TEST_FAKE_MIHOYO=1 时，create_app() 把会请求米游社的函数换成本地假实现。

- 角色同步、战绩、实时便笺、活动日历、旅行者札记、已有材料（养成计算器）、拉抽卡记录、tc doctor 都不发任何请求，只读写本地文件；
  全部刷新里的公开数据（官方公告）也不下载，直接算完成；
- 每个会话第一次拉战绩或便笺时推一个 captcha 事件（模拟米游社要求人机验证），用来测提示条、取消和「哪些步骤完成了」；
  页面提交的验证结果原样收下，不做任何识别；
- 打包后的程序（sys.frozen）里永远不启用，环境变量也没用。

只给 frontend/e2e/ 的端到端测试用；正常运行 tc ui 时只检查一下环境变量，不替换任何函数。
"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime

ENV = "TC_TEST_FAKE_MIHOYO"
CAPTCHA = {"gt": "fake-gt", "challenge": "fake-challenge", "new_captcha": True}  # 假的极验参数，不对应任何真实验证


def enabled() -> bool:
    return os.environ.get(ENV) == "1" and not getattr(sys, "frozen", False)


class FakeSession:
    """open_session 的替身：只有 solver，没有任何凭证。"""

    def __init__(self, solver=None):
        self.solver, self.failed, self.cookies = solver, False, {}
        self.device_id = self.device_fp = ""
        self.verified = False

    def verify(self) -> None:
        """第一次请求战绩或便笺时要求人机验证；取消、超时时会话标记失败，后面的步骤跳过（同 RecordSession）。"""
        if self.verified or self.solver is None:
            return
        try:
            self.solver(False, dict(CAPTCHA))
        except BaseException:
            self.failed = True
            raise
        self.verified = True


def install() -> None:
    """把会请求米游社的函数换成假的。只在 enabled() 时由 create_app() 调用。"""
    from ..account import act_calendar, note
    from ..models import Inventory
    from ..service import accounts, alerts, gacha, sync
    from ..service.accounts import Check, DoctorResult
    from ..service.sync import HaveSyncResult, InventorySyncResult, RecordsSyncResult, SyncResult
    from .routes import gacha as r_gacha
    from .routes import records as r_records
    from .routes import today as r_today

    def open_session(store, p, solver=None, report=None):
        return FakeSession(solver)

    def sync_profile(p, meta, names, session, ascension=False, report=print, ascension_optional=False):
        inv = Inventory.model_validate_json(p.mihoyo_file.read_text(encoding="utf-8")) if p.mihoyo_file.exists() \
            else Inventory()
        p.touch("synced_at")
        report(f"角色 {len(inv.characters)}，已装备武器 {len(inv.weapons)}，已装备圣遗物 {len(inv.artifacts)}（假数据）")
        return SyncResult(uid=p.uid, characters=len(inv.characters), weapons=len(inv.weapons),
                          artifacts=len(inv.artifacts))

    def sync_records(p, session, kinds=None, report=print):
        session.verify()
        report("战绩没有变化（假数据）")
        return RecordsSyncResult(uid=p.uid)

    def have_sync(p, plan_name, meta, confirm, session_factory, report=print):
        session_factory().verify()
        report("已有材料没有变化（假数据）")
        return HaveSyncResult(plan=plan_name or "")

    def inventory_sync(p, meta, names, session, report=print):
        session.verify()
        report("已有材料没有变化（假数据）")
        return InventorySyncResult()

    def note_fetch(profile, icons=None, now=None, solver=None, session=None):
        (session or FakeSession(solver)).verify()
        raw = json.loads(profile.note_file.read_text(encoding="utf-8"))["data"]
        now = now or datetime.now(note.CN)
        note.save_cache(raw, profile.note_file, now)
        return note.parse(raw, now, icons or {}, uid=profile.uid)

    def calendar_fetch(profile, session, now=None):
        """有 act_calendar.json（e2e/seed.py 放的）就照它，只更新拉取时间；没有就是空的日历。"""
        session.verify()
        cal = act_calendar.load(profile) or act_calendar.ActCalendar(fetched_at=datetime.now(note.CN))
        cal.fetched_at = now or datetime.now(note.CN)
        act_calendar.save(cal, profile)
        return cal

    def gacha_fetch(store, url, profile=None, report=print, check=None):
        recs = gacha.records(profile)
        report(f"抽卡记录 {len(recs)} 条（假数据，没有请求）")
        profile.touch("gacha_at")
        return gacha.GachaFetchResult(uid=profile.uid, counts={"角色活动祈愿": len(recs)})

    def fetch_ledger(profile, session, report=print):
        """已经有 ledger.json 就照它算，没有就什么都不写（计算器按估算）。"""
        session.verify()
        _, view = gacha.ledger_income(profile)
        report("旅行者札记没有请求（假数据）")
        return gacha.LedgerFetchResult(months=view.months, income=view)

    def doctor(store, name, report=print, solver=None):
        p = store.resolve(name)
        return DoctorResult(aid=p.aid, uid=p.uid, checks=[Check(name="假米游社", ok=True, detail="测试模式，没有请求")])

    for mod in (accounts, r_records, r_today, r_gacha):
        mod.open_session = open_session
    sync.sync_profile, sync.sync_records, sync.have_sync = sync_profile, sync_records, have_sync
    sync.inventory_sync = inventory_sync
    sync.refresh_announcements = lambda: "没有下载（假数据）"
    note.fetch = note_fetch
    alerts.default_fetch = lambda store, p, icons: note_fetch(p, icons)  # 便笺提醒的后台拉取
    act_calendar.fetch = calendar_fetch
    gacha.authkey_url = lambda store, profile: "fake://gacha"
    gacha.fetch = gacha_fetch
    gacha.fetch_ledger = fetch_ledger
    accounts.doctor = doctor
    print(f"注意：{ENV}=1，米游社请求都换成了假实现（只用于端到端测试）", file=sys.stderr, flush=True)
