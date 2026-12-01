"""便笺阈值提醒：后台每分钟按本地便笺推算一次，到了设定值就提醒；只在快到点时低频拉一次便笺确认。

规则（什么时候提醒、同一件事不重复）见 account/note_alerts.py；这里管设置、调度、拉取频率和发通知。

拉取频率（每个 UID 单独算，只在设置里打开了提醒和「后台拉取」时）：
- 平时不拉：每分钟只读 note.json，用 note.advance 按时间推算树脂、派遣、质变仪、宝钱；
- 推算说某个提醒到点了、而便笺已经超过 CONFIRM_MINUTES 分钟没更新：先拉一次确认（中途可能用掉了树脂），
  确认还成立才提醒；
- 没有要到点的提醒时，便笺超过 BASELINE_HOURS 小时没更新才拉一次（发现新派出的派遣、换日）；
- 同一个 UID 两次后台拉取至少隔 MIN_FETCH_MINUTES 分钟，不管上次成没成功。
  所以一天大约 8 次基线拉取，加上每个提醒最多一次确认，一般一天十几次以内（页面「刷新」拉到的便笺也算数）。
- 遇到人机验证（1034）：后台不弹验证，这个 UID 的后台拉取暂停，状态里写明原因，页面提示用户点「刷新」自己完成验证；
  note.json 被更新（页面刷新成功）后自动恢复。暂停期间照样按旧便笺推算提醒，提醒正文注明是推算的。
不登录、只导入过抽卡记录的 UID 不拉，只按已有的 note.json 推算。

通知渠道：发行版（desktop.py）把系统通知（notify.send / 托盘气泡）交给 start(notifier=…)，channel 是 system；
tc ui 没有 notifier，channel 是 browser，页面轮询 GET /api/alerts 拿到新提醒后用浏览器 Notification 弹出（要用户授权）。
两种都把提醒记进内存里的最近列表（最多 KEEP_EVENTS 条），页面也会显示。
CLI 和测试不调用 start()，不起后台线程。
"""

from __future__ import annotations

import json
import logging
import threading
import time
from collections import deque
from collections.abc import Callable
from datetime import datetime, timedelta

from pydantic import BaseModel, Field

from ..account import note
from ..account.note import CN, Note
from ..account.note_alerts import Alert, AlertSettings, check, next_due
from ..account.session import RecordSession, record_rejection
from ..account.store import LOCAL, AccountStore, GameProfile

log = logging.getLogger(__name__)

CHECK_SECONDS = 60  # 多久推算一次
CONFIRM_MINUTES = 15  # 提醒到点时，便笺比这更旧就先拉一次确认
BASELINE_HOURS = 3  # 没有要到点的提醒时，最多隔这么久拉一次
MIN_FETCH_MINUTES = 30  # 同一个 UID 两次后台拉取的最小间隔
KEEP_EVENTS = 50
STATE_FILE = "note_alerts.json"  # UID 目录下：已经提醒过的 key，重启后不重复提醒
POLICY = (f"平时只按上次的便笺在本机推算，不请求米游社；提醒快到点且便笺超过 {CONFIRM_MINUTES} 分钟没更新时，先拉一次确认；"
          f"其余时候最多 {BASELINE_HOURS} 小时拉一次；同一个账号两次拉取至少隔 {MIN_FETCH_MINUTES} 分钟。"
          "遇到人机验证就停止后台拉取，等你在页面上点「刷新」完成验证。")
PAUSED = "米游社要求人机验证，后台拉取便笺已暂停：点「刷新」自己完成验证后自动恢复（提醒先按上次的便笺推算）"


# ---------- 设置 ----------

def load_settings(path=None) -> AlertSettings:
    from .. import config

    try:
        data = config.load_file(path).get("alerts") or {}
        return AlertSettings.model_validate(data)
    except ValueError as e:  # 配置文件坏了 / 手改错了：按默认（总开关关）
        log.warning("便笺提醒设置读不出来（%s），按默认值", e)
        return AlertSettings()


def save_settings(s: AlertSettings, path=None) -> AlertSettings:
    from .. import config

    data = config.load_file(path)
    data["alerts"] = s.model_dump()
    config.save_file(data, path)
    return s


# ---------- 状态和事件 ----------

class AlertEvent(BaseModel):
    id: str  # uid:key:时间戳，页面按它去重（多个标签页、刷新页面都不重复弹）
    uid: str
    account: str
    kind: str  # resin / expeditions / transformer / home_coin / test
    title: str
    body: str
    at: datetime
    estimated: bool = False  # 按旧便笺推算的（没能拉到最新的便笺确认）


class WatchView(BaseModel):
    uid: str
    account: str
    note_at: datetime | None = None  # 便笺的拉取时间
    last_fetch: datetime | None = None  # 后台最近一次尝试拉取
    next_due: datetime | None = None  # 下一个提醒按推算什么时候到
    fetch: bool = True  # 会不会后台拉取（没登录米游社、关了后台拉取时为 false）
    paused: str = ""  # 非空：后台拉取暂停了（人机验证），值是给用户看的说明
    error: str = ""  # 最近一次后台拉取失败的原因（网络等），不影响推算


class AlertStatus(BaseModel):
    running: bool  # 后台检查在运行（tc ui、发行版）；false 时只能改设置
    channel: str  # system：系统通知（发行版）；browser：浏览器通知（tc ui，页面要授权）；none：没在运行
    settings: AlertSettings
    policy: str = POLICY
    watching: list[WatchView] = Field(default_factory=list)
    events: list[AlertEvent] = Field(default_factory=list)  # 最近的提醒，旧→新


class VerificationNeeded(RuntimeError):
    """后台拉取遇到人机验证：不弹验证，暂停后台拉取。"""


class QuietSession(RecordSession):
    """后台用的会话：1034 时不创建验证、不弹页面，直接抛 VerificationNeeded（被拒的 challenge 照样记进有效期统计）。"""

    def verify(self, client=None, what: str = "米游社战绩接口", expired: bool = True) -> str:
        if self.challenge and expired and self.challenge_file:
            record_rejection(self.challenge_file, self.challenge, int(self.clock()))
        self.failed = True
        raise VerificationNeeded(PAUSED)


def _load_note(p: GameProfile) -> tuple[datetime, dict] | None:
    try:
        data = json.loads(p.note_file.read_text(encoding="utf-8"))
        return datetime.fromisoformat(data["fetched_at"]), data["data"]
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _state_file(p: GameProfile):
    return p.dir / STATE_FILE


def load_fired(p: GameProfile) -> set[str]:
    try:
        return set(json.loads(_state_file(p).read_text(encoding="utf-8")).get("fired") or [])
    except (OSError, ValueError, AttributeError):
        return set()


def save_fired(p: GameProfile, fired: set[str]) -> None:
    f = _state_file(p)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps({"fired": sorted(fired)}), encoding="utf-8")


def default_fetch(store: AccountStore, p: GameProfile, icons: dict[str, str]) -> Note:
    """后台拉一次便笺（存进 note.json）。会话用 QuietSession：要验证时抛 VerificationNeeded。"""
    from ..account import passport

    account = store.prepare_account(p.account())
    s = QuietSession(passport.web_cookies(account), account.device_id, account.device_fp, p.challenge_file)
    return note.fetch(p, icons, session=s)


class _Uid:
    """一个 UID 的调度状态（只在内存里）。"""

    def __init__(self):
        self.last_fetch: float = 0  # time.time()
        self.paused_at: datetime | None = None
        self.error = ""


class Watcher:
    def __init__(self, store: AccountStore, notifier: Callable[[str, str], object] | None = None,
                 fetch: Callable[[AccountStore, GameProfile, dict], Note] | None = None,
                 icons: Callable[[GameProfile], dict[str, str]] | None = None, clock=time.time):
        self.store, self.notifier, self.fetch, self.clock = store, notifier, fetch, clock
        self._icons = icons
        self.events: deque[AlertEvent] = deque(maxlen=KEEP_EVENTS)
        self.uids: dict[tuple[str, str], _Uid] = {}
        self.views: dict[tuple[str, str], WatchView] = {}
        self.lock = threading.Lock()
        self.thread: threading.Thread | None = None
        self.stop_event = threading.Event()

    @property
    def channel(self) -> str:
        return "system" if self.notifier else "browser"

    def icons(self, p: GameProfile) -> dict[str, str]:
        if self._icons:
            return self._icons(p)
        from ..game.metadata import Metadata
        from . import briefing

        if not hasattr(self, "_meta_icons"):
            self._meta_icons = briefing.side_icons(Metadata())
        return briefing.profile_icons(p, self._meta_icons)

    # ---- 一次检查 ----

    def tick(self, now: datetime | None = None) -> list[AlertEvent]:
        """检查所有 UID 一次，返回这次发出的提醒。"""
        s = load_settings()
        if not s.enabled:
            return []
        now = now or datetime.now(CN)
        out = []
        for p in self.store.profiles():
            if not p.uid:
                continue
            try:
                out += self._check(p, s, now)
            except Exception:  # noqa: BLE001 一个账号出错不影响别的，下一分钟再试
                log.exception("便笺提醒检查 UID %s 出错", p.uid)
        return out

    def _check(self, p: GameProfile, s: AlertSettings, now: datetime) -> list[AlertEvent]:
        st = self.uids.setdefault(p.key, _Uid())
        cached = _load_note(p)
        fired = load_fired(p)
        can_fetch = s.background_fetch and p.aid != LOCAL and p.account_file.exists()
        if st.paused_at and cached and cached[0] > st.paused_at:  # 用户在页面上刷新成功了：恢复
            st.paused_at = None
        n = note.advance(note.parse(cached[1], cached[0], self.icons(p), uid=p.uid), now) if cached else None
        if can_fetch and not st.paused_at and self._want_fetch(n, s, fired, now) and \
                self.clock() - st.last_fetch >= MIN_FETCH_MINUTES * 60:
            st.last_fetch = self.clock()
            try:
                n = (self.fetch or default_fetch)(self.store, p, self.icons(p))  # 调用时再取：web/testing.py 会替换
                st.error = ""
            except VerificationNeeded:
                st.paused_at = now
                log.info("UID %s 的后台便笺拉取遇到人机验证，暂停", p.uid)
            except Exception as e:  # noqa: BLE001 网络、凭证失效：只记原因，照旧推算
                st.error = f"{type(e).__name__}: {e}" if not isinstance(e, note.NoteError) else str(e)
                log.warning("UID %s 后台拉取便笺失败：%s", p.uid, st.error)
        events = []
        if n is not None:
            alerts, new_fired = check(n, s, fired)
            if new_fired != fired:
                save_fired(p, new_fired)
            stale = (n.now - n.fetched_at) > timedelta(minutes=CONFIRM_MINUTES)
            events = [self.emit(p, a, now, estimated=stale) for a in alerts]
            fired = new_fired
        self.views[p.key] = WatchView(
            uid=p.uid, account=p.label(), note_at=n.fetched_at if n else None,
            last_fetch=datetime.fromtimestamp(st.last_fetch, CN) if st.last_fetch else None,
            next_due=next_due(n, s, fired) if n else None, fetch=can_fetch,
            paused=PAUSED if st.paused_at else "", error=st.error)
        return events

    @staticmethod
    def _want_fetch(n: Note | None, s: AlertSettings, fired: set[str], now: datetime) -> bool:
        if n is None:
            return True
        age = now - n.fetched_at
        due = next_due(n, s, fired)
        if due is not None and due <= now and age > timedelta(minutes=CONFIRM_MINUTES):
            return True
        return age > timedelta(hours=BASELINE_HOURS)

    # ---- 发提醒 ----

    def emit(self, p: GameProfile | None, a: Alert, now: datetime, estimated: bool = False) -> AlertEvent:
        body = a.body + ("（按上次的便笺推算）" if estimated else "")
        account = p.label() if p else ""
        ev = AlertEvent(id=f"{p.uid if p else '-'}:{a.key}:{int(now.timestamp())}", uid=p.uid if p else "",
                        account=account, kind=a.kind, title=a.title, body=body, at=now, estimated=estimated)
        with self.lock:
            self.events.append(ev)
        if self.notifier:
            try:
                self.notifier(f"{a.title} · {account}" if account else a.title, body)
            except Exception:  # noqa: BLE001 系统通知发不出去不影响页面里的提醒
                log.exception("系统通知发送失败")
        return ev

    def test(self) -> AlertEvent:
        return self.emit(None, Alert(key="test", kind="test", title="teyvat-copilot 提醒测试",
                                     body="能看到这条，说明便笺提醒可以正常弹出"), datetime.now(CN))

    def status(self, running: bool = True) -> AlertStatus:
        with self.lock:
            events = list(self.events)
        keys = {p.key for p in self.store.profiles() if p.uid}
        return AlertStatus(running=running, channel=self.channel if running else "none", settings=load_settings(),
                           watching=[v for k, v in self.views.items() if k in keys], events=events)

    # ---- 后台线程 ----

    def start(self) -> None:
        if self.thread and self.thread.is_alive():
            return
        self.stop_event.clear()
        self.thread = threading.Thread(target=self._loop, name="tc-note-alerts", daemon=True)
        self.thread.start()

    def stop(self) -> None:
        self.stop_event.set()

    def _loop(self) -> None:
        while not self.stop_event.is_set():
            try:
                self.tick()
            except Exception:  # noqa: BLE001
                log.exception("便笺提醒检查出错")
            self.stop_event.wait(CHECK_SECONDS)


_watcher: Watcher | None = None


def start(store: AccountStore, notifier: Callable[[str, str], object] | None = None) -> Watcher:
    """tc ui / 发行版启动时调用：起后台检查线程。notifier 给了就发系统通知（发行版）。"""
    global _watcher
    if _watcher is not None:
        _watcher.stop()
    _watcher = Watcher(store, notifier)
    _watcher.start()
    return _watcher


def watcher() -> Watcher | None:
    return _watcher


def stop() -> None:
    """测试用：停掉后台线程，忘掉 watcher。"""
    global _watcher
    if _watcher is not None:
        _watcher.stop()
    _watcher = None
