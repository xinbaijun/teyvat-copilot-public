"""胡桃数据库全服统计（Snap Hutao Remastered 的 homa 服务）。

接口取自胡桃客户端 Web/Endpoint/Hutao/IHomaSpiralAbyssEndpoints.cs、IHomaRoleCombatEndpoints.cs，匿名 GET：
- 深渊：Statistics/Overview（期数、记录数）、Avatar/AttendanceRate（出场率）、Avatar/UtilizationRate（使用率）、
  Avatar/HoldingRate（持有率和命座分布）、Team/Combination（每层上下半的队伍和出场次数）；
- 剧诗：RoleCombat/Statistics（只有角色的备选率，没有队伍）。

口径（胡桃文档 https://snaphutaorp.org/zh/features/hutao-API）：
- 使用率 = 这一层的出场次数 ÷ 持有该角色的记录数；出场率 = 出场次数 ÷ 这一层的记录数；
- 持有率 = 拥有该角色的玩家 ÷ 全部玩家；队伍只给出场次数，这里的「队伍出场率」= 次数 ÷ 本期深渊记录数；
- 服务器每月 1 日、16 日 4 点重新统计；样本只是上传了数据的胡桃用户。

条款里没有允许第三方程序调用（开放平台要申请开发者许可），所以默认关闭：tc config set community.homa on
之后 tc stats sync 才会请求。一次同步 6 个请求，间隔 1.5 秒；2 小时内不重复同步（同胡桃客户端的缓存时间）。
统计只用来标注「主流程度」，不参与配队打分。
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from pydantic import BaseModel, Field

from ..paths import data_dir
from .net import Fetcher, SourceError

ROOT = "https://homa.snaphutaorp.org"
COMMUNITY_DIR = data_dir() / "meta" / "community"
SOURCE = "胡桃数据库（Snap Hutao Remastered homa，玩家自愿上传）"
SOURCE_URL = "https://snaphutaorp.org/zh/features/hutao-API"
FRESH = timedelta(hours=2)
ABYSS_PATHS = {
    "overview": "Statistics/Overview", "attendance": "Statistics/Avatar/AttendanceRate",
    "utilization": "Statistics/Avatar/UtilizationRate", "holding": "Statistics/Avatar/HoldingRate",
    "teams": "Statistics/Team/Combination",
}
THEATER_PATH = "RoleCombat/Statistics"
# 元数据里没有的主角，统计里也按 id 出现
PROTAGONIST_IDS = {10000005: "旅行者", 10000007: "旅行者"}


class AbyssStats(BaseModel):
    schedule_id: int
    record_total: int  # 上传的记录数（含没打本期深渊的）
    abyss_total: int  # 有本期深渊数据的记录数
    updated_at: str  # 服务端统计时间
    fetched_at: str
    attendance: dict[int, dict[int, float]] = Field(default_factory=dict)  # 层 → 角色 id → 出场率
    utilization: dict[int, dict[int, float]] = Field(default_factory=dict)  # 层 → 角色 id → 使用率
    holding: dict[int, float] = Field(default_factory=dict)  # 角色 id → 持有率
    constellations: dict[int, list[float]] = Field(default_factory=dict)  # 角色 id → 持有者里 0~6 命的占比
    teams: dict[int, dict[str, list[tuple[list[int], int]]]] = Field(default_factory=dict)  # 层 → up/down → [(队伍, 次数)]


class TheaterStats(BaseModel):
    schedule_id: int
    record_total: int
    updated_at: str
    fetched_at: str
    rates: dict[int, float] = Field(default_factory=dict)  # 角色 id → 备选率


def _data(raw: dict, what: str):
    if not isinstance(raw, dict) or raw.get("retcode", raw.get("code")) != 0 or raw.get("data") is None:
        raise SourceError(f"胡桃数据库 {what} 返回异常：{str(raw)[:200]}")
    return raw["data"]


def _time(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M")


def _floors(items: list[dict]) -> dict[int, dict[int, float]]:
    return {f["Floor"]: {r["Item"]: r["Rate"] for r in f["Ranks"]} for f in items}


def _team(item: str) -> list[int]:
    return sorted(int(x) for x in item.split(","))


def parse_abyss(raw: dict[str, dict], now: datetime) -> AbyssStats:
    """raw：ABYSS_PATHS 的键 → 接口原始返回。"""
    ov = _data(raw["overview"], "深渊概览")
    holding = _data(raw["holding"], "持有率")
    return AbyssStats(
        schedule_id=ov["ScheduleId"], record_total=ov["RecordTotal"], abyss_total=ov["SpiralAbyssTotal"],
        updated_at=_time(ov["Timestamp"]), fetched_at=now.isoformat(timespec="seconds"),
        attendance=_floors(_data(raw["attendance"], "出场率")), utilization=_floors(_data(raw["utilization"], "使用率")),
        holding={h["AvatarId"]: h["HoldingRate"] for h in holding},
        constellations={h["AvatarId"]: [c["Rate"] for c in sorted(h["Constellations"], key=lambda c: c["Item"])]
                        for h in holding},
        teams={f["Floor"]: {half: [(_team(t["Item"]), t["Rate"]) for t in f.get(key) or []]
                            for half, key in (("up", "Up"), ("down", "Down"))}
               for f in _data(raw["teams"], "队伍")})


def parse_theater(raw: dict, now: datetime) -> TheaterStats:
    d = _data(raw, "剧诗统计")
    return TheaterStats(schedule_id=d["ScheduleId"], record_total=d["RecordTotal"], updated_at=_time(d["Timestamp"]),
                        fetched_at=now.isoformat(timespec="seconds"),
                        rates={r["Item"]: r["Rate"] for r in d.get("BackupAvatarRates") or []})


def _file(root: Path, kind: str) -> Path:
    return root / f"homa_{kind}.json"


def _fresh(root: Path, now: datetime) -> bool:
    files = [_file(root, "abyss"), _file(root, "theater")]
    if not all(f.exists() for f in files):
        return False
    fetched = AbyssStats.model_validate_json(files[0].read_text(encoding="utf-8")).fetched_at
    return now - datetime.fromisoformat(fetched) < FRESH


def sync(fetcher: Fetcher | None = None, root: Path = COMMUNITY_DIR, force: bool = False,
         now: datetime | None = None) -> tuple[AbyssStats, TheaterStats, bool]:
    """拉取深渊和剧诗统计并缓存。返回 (深渊, 剧诗, 是否真的请求了)；2 小时内同步过且没 force 时直接读缓存。
    任何一个接口失败就整体停止，旧缓存保持不变。"""
    now = now or datetime.now(timezone.utc)
    if not force and _fresh(root, now):
        abyss, theater = load(root)
        return abyss, theater, False
    f = fetcher or Fetcher("胡桃数据库")
    raw = {k: f.get_json(f"{ROOT}/{p}", {"Last": "false"}) for k, p in ABYSS_PATHS.items()}
    abyss = parse_abyss(raw, now)
    theater = parse_theater(f.get_json(f"{ROOT}/{THEATER_PATH}", {"Last": "false"}), now)
    root.mkdir(parents=True, exist_ok=True)
    _file(root, "abyss").write_text(abyss.model_dump_json(indent=1), encoding="utf-8")
    _file(root, "theater").write_text(theater.model_dump_json(indent=1), encoding="utf-8")
    return abyss, theater, True


def load(root: Path = COMMUNITY_DIR) -> tuple[AbyssStats | None, TheaterStats | None]:
    a, t = _file(root, "abyss"), _file(root, "theater")
    return (AbyssStats.model_validate_json(a.read_text(encoding="utf-8")) if a.exists() else None,
            TheaterStats.model_validate_json(t.read_text(encoding="utf-8")) if t.exists() else None)


def _base_name(name: str) -> str:
    """「旅行者（风）」→「旅行者」：统计里主角不分元素。"""
    return name.split("（")[0]


class Usage:
    """加载好的统计 + 角色 id ↔ 中文名，给配队、抽卡建议做标注。"""

    def __init__(self, abyss: AbyssStats | None, theater: TheaterStats | None, avatar_names: dict[int, str]):
        self.abyss, self.theater = abyss, theater
        self.names = {**PROTAGONIST_IDS, **avatar_names}
        self.ids: dict[str, int] = {}
        for i, n in self.names.items():
            self.ids.setdefault(n, i)

    @classmethod
    def load(cls, avatars: dict[int, dict], root: Path = COMMUNITY_DIR) -> Usage | None:
        """avatars：Metadata.avatars()。没有缓存时返回 None。"""
        abyss, theater = load(root)
        if abyss is None and theater is None:
            return None
        return cls(abyss, theater, {i: a["Name"] for i, a in avatars.items()})

    def name(self, avatar_id: int) -> str:
        return self.names.get(avatar_id, f"未知角色 {avatar_id}")

    def id_of(self, name: str) -> int | None:
        return self.ids.get(_base_name(name))

    def sample_text(self, kind: str = "abyss") -> str:
        if kind == "theater" and self.theater:
            t = self.theater
            return f"{SOURCE}，剧诗第 {t.schedule_id} 期，样本 {t.record_total} 份记录，统计于 {t.updated_at}"
        if self.abyss:
            a = self.abyss
            return (f"{SOURCE}，深渊第 {a.schedule_id} 期，样本 {a.abyss_total} 份深渊记录（共上传 {a.record_total} 份），"
                    f"统计于 {a.updated_at}")
        return ""

    def floor_rate(self, name: str, floor: int = 12, table: str = "utilization") -> float | None:
        i = self.id_of(name)
        if self.abyss is None or i is None:
            return None
        return getattr(self.abyss, table).get(floor, {}).get(i)

    def note(self, name: str, floor: int = 12) -> str:
        """「全服深渊第 124 期 12 层使用率 45%、持有率 82%」；没有这个角色的统计时返回空串。"""
        i = self.id_of(name)
        if i is None:
            return ""
        parts = []
        if self.abyss:
            u = self.abyss.utilization.get(floor, {}).get(i)
            h = self.abyss.holding.get(i)
            if u is not None:
                parts.append(f"{floor} 层使用率 {u:.0%}")
            if h is not None:
                parts.append(f"持有率 {h:.0%}")
            if parts:
                parts[0] = f"全服深渊第 {self.abyss.schedule_id} 期 " + parts[0]
        if self.theater and (r := self.theater.rates.get(i)) is not None:
            parts.append(f"剧诗第 {self.theater.schedule_id} 期备选率 {r:.0%}")
        return "、".join(parts)

    def team_count(self, members: list[str], floor: int, half: str) -> int | None:
        """这支队伍在统计里的出场次数；队伍没上榜返回 None。half：up / down。"""
        if self.abyss is None:
            return None
        ids = sorted(self.id_of(m) or -1 for m in members)
        return next((n for t, n in self.abyss.teams.get(floor, {}).get(half, []) if t == ids), None)

    def top_teams(self, floor: int, half: str, character: str | None = None) -> list[tuple[list[str], int]]:
        if self.abyss is None:
            return []
        i = self.id_of(character) if character else None
        return [([self.name(x) for x in t], n) for t, n in self.abyss.teams.get(floor, {}).get(half, [])
                if i is None or i in t]

    def annotate_advice(self, adv, scene) -> None:
        """给 Advice 的每支队伍在 reason 后面标注全服出场率，warnings 写样本量。不改分数和排序。"""
        if scene.kind == "abyss" and self.abyss:
            a = self.abyss
            for t in adv.teams:
                m = re.match(r"(\d+)-\d+ (上半|下半)", t.part)
                if not m:
                    continue
                floor, half = int(m.group(1)), "up" if m.group(2) == "上半" else "down"
                n = self.team_count(t.members, floor, half)
                if n is not None:
                    t.reason += (f"；全服出场率 {n / a.abyss_total:.1%}（{floor} 层{m.group(2)}出场 {n} 次 / "
                                 f"{a.abyss_total} 份记录）")
                else:
                    rates = [f"{x} {r:.0%}" for x in t.members if (r := self.floor_rate(x, floor)) is not None]
                    t.reason += f"；这支队伍不在全服 {floor} 层{m.group(2)}常见队伍里" + (
                        f"，成员 {floor} 层使用率：{'、'.join(rates)}" if rates else "")
            if (m := re.search(r"第 (\d+) 期", scene.title)) and int(m.group(1)) != a.schedule_id:
                adv.warnings.append(f"全服统计是深渊第 {a.schedule_id} 期的，这次推荐的是第 {m.group(1)} 期，出场率只能参考")
            adv.warnings.append(f"全服出场率来自{self.sample_text()}；只代表上传数据的胡桃用户，样本小，不参与打分")
            adv.sources.append(f"{SOURCE} {SOURCE_URL}")
        elif scene.kind == "theater" and self.theater:
            for t in adv.teams:
                rates = [f"{x} {r:.0%}" for x in t.members
                         if (i := self.id_of(x)) is not None and (r := self.theater.rates.get(i)) is not None]
                if rates:
                    t.reason += f"；全服剧诗备选率：{'、'.join(rates)}"
            adv.warnings.append(f"剧诗备选率来自{self.sample_text('theater')}；统计里没有队伍，只有角色，不参与打分")
            adv.sources.append(f"{SOURCE} {SOURCE_URL}")

    def annotate_gacha(self, result) -> None:
        """抽卡建议：给角色条目的 reason 加上这个角色的全服使用率、持有率。"""
        hit = False
        for it in result.items:
            if it.kind == "角色" and (n := self.note(it.target)):
                it.reason += f"。{n}"
                hit = True
        if hit:
            result.warnings.append(f"使用率、持有率来自{self.sample_text()}；只代表上传数据的胡桃用户，仅供参考")
            result.sources.append(f"{SOURCE} {SOURCE_URL}")
