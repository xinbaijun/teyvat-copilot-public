"""随包的社区队伍快照（docs/TEAM_SYSTEM_PLANNER.md §11.10）：体系规划默认用它推「社区统计」「社区模拟」体系，运行时不联网。

两份快照都只存**聚合后的事实**，不存接口的原始返回：
- homa_teams.json：胡桃数据库深渊 12 层上下半的常见队伍（4 个角色 id + 出场次数）、期数、样本数、统计时间、出处。
  不存使用率、持有率、命座分布等其他统计（那些仍只在开关 community.homa 打开后由 tc stats sync 拉到本机）。
- kqm_teams.json：KQM gcsim 库（db.kqm.gg）里队伍条目的成员（gcsim key → 中文名）、命座、每目标平均 DPS、
  目标数、提交者、日期、条目 id（链接），以及说明的前 60 个字。**不存 gcsim 配置**（配置只在生成快照时读一次命座，随即丢弃）。

条款（2026-11-11 复核，详见 docs/PUBLIC_DATA_SOURCES.md §1.3、§4）：
- homa：没有允许第三方程序调用的条款，开放平台要申请开发者许可；网站协议要求非商业、仅供学习交流。
  本项目非商业，只发布聚合后的队伍出场次数并署名、链接出处；残余风险是没拿到开发者许可。维护者反对时删掉 homa_teams.json
  （或用户 tc config set community.snapshots off）即可，程序其余部分不受影响。
- KQM gcsim 库：查不到任何使用条款或许可证；gcsim 程序本身是 AGPL-3.0（2026-09-19 起，之前 MIT），不覆盖库里的条目。
  只发布条目的事实（谁和谁组队、模拟出的 DPS 数字）、提交者署名和链接，不发布配置原文。

快照由开发者发版前用 tc meta community 生成（docs/RELEASE.md），和元数据快照放在一起（game/bundled/community/）。
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from pydantic import BaseModel, Field

from ..game.metadata import BUNDLED_DIR
from .net import Fetcher, SourceError

SNAP_DIR = BUNDLED_DIR / "community"
HOMA_FILE = "homa_teams.json"
KQM_FILE = "kqm_teams.json"

HOMA_FLOORS = (12,)
HOMA_TOP = 40  # 每个半间留前几支（derive.HOMA_TOP 也是 40）
HOMA_TERMS = ("胡桃数据库没有公开允许第三方程序调用的条款（开放平台要申请开发者许可），网站协议要求非商业、仅供学习交流；"
              "这里只随程序发布聚合后的队伍出场次数，署名并链接出处，非商业使用")

KQM_API = "https://db.kqm.gg/api/db"
KQM_SITE = "https://db.kqm.gg"
KQM_SOURCE = "KQM gcsim 库（db.kqm.gg，社区提交、KQM 审核的 gcsim 模拟）"
KQM_PAGE = 100  # 一次请求的条目数（一页约 0.5 MB，主要是配置原文）
KQM_LIMIT = 600  # 默认看最近多少条（按提交时间从新到旧）
KQM_NOTE = 60  # 说明只留前多少个字
KQM_TERMS = ("db.kqm.gg 查不到使用条款或许可证；这里只随程序发布条目的事实（成员、命座、模拟 DPS）、提交者署名和链接，"
             "不含 gcsim 配置原文")
# gcsim 的角色 key 大多是 GOOD key 的小写；对不上的在这里补（gcsim key → 中文名）
KQM_ALIASES: dict[str, str] = {}
_TRAVELER = re.compile(r"^(aether|lumine)(anemo|geo|electro|dendro|hydro|pyro|cryo)$")
_CONS = re.compile(r"^\s*([a-z0-9]+)\s+char\b[^;]*?\bcons=(\d+)", re.M)

CST = timezone(timedelta(hours=8))


class HomaTeams(BaseModel):
    """胡桃数据库深渊常见队伍的聚合快照。teams：层 → up / down → [(4 个角色 id，从小到大), 出场次数]。"""

    source: str
    source_url: str
    terms: str = HOMA_TERMS
    schedule_id: int
    abyss_total: int  # 有本期深渊数据的记录数（样本）
    record_total: int
    updated_at: str  # 服务端统计时间（东八区）
    fetched_at: str
    teams: dict[int, dict[str, list[tuple[list[int], int]]]] = Field(default_factory=dict)


class KqmTeam(BaseModel):
    id: str  # 库里的条目 id，链接 https://db.kqm.gg/db/<id>
    members: list[str]  # 中文名（对不上的保留 gcsim key）
    cons: list[int]  # 各成员命座（和 members 同序；配置里没写时为 0）
    dps: int  # 每个目标的平均 DPS（mean_dps_per_target，取整）
    targets: int = 1  # 目标数
    note: str = ""  # 提交者写的说明（前 KQM_NOTE 个字）
    submitter: str = ""
    date: str = ""  # 提交日期（东八区）

    @property
    def url(self) -> str:
        return f"{KQM_SITE}/db/{self.id}"


class KqmTeams(BaseModel):
    source: str = KQM_SOURCE
    source_url: str = KQM_SITE
    terms: str = KQM_TERMS
    fetched_at: str
    scanned: int  # 看了多少条
    skipped: dict[str, int] = Field(default_factory=dict)  # 跳过的原因 → 条数
    unmapped: list[str] = Field(default_factory=list)  # 对不上中文名的 gcsim key
    teams: list[KqmTeam] = Field(default_factory=list)


def _fetcher(name: str) -> Fetcher:
    """开发者生成快照用：pubnet 的超时（连接 8 秒、读取 20 秒）和代理设置，限速同 Fetcher。"""
    from .. import pubnet

    return Fetcher(name, client=pubnet.client())


# ---------- 胡桃数据库 ----------

def homa_from_raw(overview: dict, teams: dict, now: datetime, floors: tuple[int, ...] = HOMA_FLOORS,
                  top: int = HOMA_TOP) -> HomaTeams:
    """Statistics/Overview 和 Statistics/Team/Combination 的原始返回 → 聚合快照（只留指定层、每半前 top 支）。"""
    from .homa import SOURCE, SOURCE_URL, _data, _team, _time

    ov = _data(overview, "深渊概览")
    out: dict[int, dict[str, list[tuple[list[int], int]]]] = {}
    for f in _data(teams, "队伍"):
        if f.get("Floor") not in floors:
            continue
        out[f["Floor"]] = {}
        for half, key in (("up", "Up"), ("down", "Down")):
            rows = sorted(((_team(t["Item"]), int(t["Rate"])) for t in f.get(key) or [] if len(t["Item"].split(",")) == 4),
                          key=lambda x: (-x[1], x[0]))
            out[f["Floor"]][half] = rows[:top]
    return HomaTeams(source=SOURCE, source_url=SOURCE_URL, schedule_id=ov["ScheduleId"], abyss_total=ov["SpiralAbyssTotal"],
                     record_total=ov["RecordTotal"], updated_at=_time(ov["Timestamp"]),
                     fetched_at=now.astimezone(CST).strftime("%Y-%m-%d %H:%M"), teams=out)


def homa_from_stats(a, floors: tuple[int, ...] = HOMA_FLOORS, top: int = HOMA_TOP) -> HomaTeams:
    """本机 tc stats sync 的缓存（AbyssStats）→ 同样格式（开关打开时体系规划用更新的那份）。"""
    from .homa import SOURCE, SOURCE_URL

    teams = {fl: {h: sorted(((sorted(t), int(n)) for t, n in a.teams.get(fl, {}).get(h, []) if len(t) == 4),
                            key=lambda x: (-x[1], x[0]))[:top] for h in ("up", "down")}
             for fl in floors if fl in a.teams}
    fetched = a.fetched_at
    try:
        fetched = datetime.fromisoformat(a.fetched_at).astimezone(CST).strftime("%Y-%m-%d %H:%M")
    except ValueError:
        pass
    return HomaTeams(source=SOURCE, source_url=SOURCE_URL, schedule_id=a.schedule_id, abyss_total=a.abyss_total,
                     record_total=a.record_total, updated_at=a.updated_at, fetched_at=fetched, teams=teams)


def fetch_homa(fetcher: Fetcher | None = None, now: datetime | None = None) -> HomaTeams:
    """开发者用：请求概览和队伍组合两个接口（间隔 1.5 秒），返回聚合快照。"""
    from .homa import ABYSS_PATHS, ROOT

    f = fetcher or _fetcher("胡桃数据库")
    ov = f.get_json(f"{ROOT}/{ABYSS_PATHS['overview']}", {"Last": "false"})
    teams = f.get_json(f"{ROOT}/{ABYSS_PATHS['teams']}", {"Last": "false"})
    return homa_from_raw(ov, teams, now or datetime.now(timezone.utc))


# ---------- KQM gcsim 库 ----------

def kqm_keymap(names) -> dict[str, str]:
    """gcsim 角色 key → 中文名：GOOD key 小写（game/names.Names.zh）+ KQM_ALIASES。"""
    out = {k.lower(): v for k, v in names.zh.items() if not re.search(r"[一-鿿]", k)}
    out.update(KQM_ALIASES)
    return out


def kqm_name(key: str, keymap: dict[str, str]) -> str | None:
    if key in keymap:
        return keymap[key]
    if _TRAVELER.match(key):
        return "旅行者"
    return None


def _cons(config: str) -> dict[str, int]:
    return {m.group(1): int(m.group(2)) for m in _CONS.finditer(config or "")}


def kqm_parse(entries: list[dict], keymap: dict[str, str]) -> tuple[list[KqmTeam], dict[str, int], set[str]]:
    """/api/db 的条目 → (队伍, 跳过原因计数, 对不上的 key)。只读 summary、description、submitter、create_date，
    配置原文只用来读命座。没通过库校验的、不是 4 人的、DPS 不是正数的跳过。"""
    out, skipped, unmapped = [], {}, set()

    def skip(why: str) -> None:
        skipped[why] = skipped.get(why, 0) + 1

    seen = set()
    for e in entries:
        if not isinstance(e, dict) or not e.get("_id"):
            skip("格式不对")
            continue
        if e["_id"] in seen:
            continue
        seen.add(e["_id"])
        s = e.get("summary") or {}
        keys = [str((c or {}).get("name") or "") for c in s.get("team") or []]
        dps = s.get("mean_dps_per_target")
        if e.get("is_db_valid") is False:
            skip("库里标了无效")
            continue
        if len(keys) != 4 or not all(keys):
            skip("不是 4 人队")
            continue
        if not isinstance(dps, (int, float)) or dps <= 0:
            skip("没有 DPS")
            continue
        names = []
        for k in keys:
            n = kqm_name(k, keymap)
            if n is None:
                unmapped.add(k)
            names.append(n or k)
        cons = _cons(str(e.get("config") or ""))
        note = re.sub(r"\s+", " ", str(e.get("description") or "")).strip()
        try:
            date = datetime.fromtimestamp(int(e.get("create_date") or 0), CST).strftime("%Y-%m-%d")
        except (TypeError, ValueError, OSError):
            date = ""
        out.append(KqmTeam(id=str(e["_id"]), members=names, cons=[cons.get(k, 0) for k in keys], dps=round(dps),
                           targets=int(s.get("target_count") or 1), note=note[:KQM_NOTE] + ("…" if len(note) > KQM_NOTE else ""),
                           submitter=str(e.get("submitter") or "")[:40], date=date))
    out.sort(key=lambda t: (t.date, t.id), reverse=True)
    return out, skipped, unmapped


def fetch_kqm(keymap: dict[str, str], fetcher: Fetcher | None = None, limit: int = KQM_LIMIT,
              now: datetime | None = None, report=lambda m: None) -> KqmTeams:
    """开发者用：按提交时间从新到旧分页取 limit 条（每页 KQM_PAGE 条，间隔 1.5 秒），解析成快照。"""
    f = fetcher or _fetcher("KQM gcsim 库")
    raw: list[dict] = []
    while len(raw) < limit:
        n = min(KQM_PAGE, limit - len(raw))
        got = f.get_json(KQM_API, {"q": json.dumps({"query": {}, "limit": n, "skip": len(raw)}, separators=(",", ":"))})
        page = got.get("data") if isinstance(got, dict) else None
        if not isinstance(page, list):
            raise SourceError(f"KQM gcsim 库返回异常：{str(got)[:200]}")
        raw += page
        report(f"KQM gcsim 库：已取 {len(raw)} 条")
        if len(page) < n:
            break
    teams, skipped, unmapped = kqm_parse(raw, keymap)
    return KqmTeams(fetched_at=(now or datetime.now(timezone.utc)).astimezone(CST).strftime("%Y-%m-%d %H:%M"),
                    scanned=len(raw), skipped=skipped, unmapped=sorted(unmapped), teams=teams)


# ---------- 读写 ----------

def write(snap: BaseModel, name: str, root: Path = SNAP_DIR) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    f = root / name
    # 一行一支队伍：快照小、diff 好看
    data = snap.model_dump(mode="json")
    rows = data.pop("teams")
    head = json.dumps(data, ensure_ascii=False, indent=1)[:-2]
    if isinstance(rows, list):
        body = ",\n".join("  " + json.dumps(r, ensure_ascii=False, separators=(",", ":")) for r in rows)
        text = f'{head},\n "teams": [\n{body}\n ]\n}}\n'
    else:
        text = f'{head},\n "teams": {json.dumps(rows, ensure_ascii=False, separators=(",", ":"))}\n}}\n'
    f.write_text(text, encoding="utf-8")
    return f


def load_homa(root: Path = SNAP_DIR) -> HomaTeams | None:
    f = root / HOMA_FILE
    try:
        return HomaTeams.model_validate_json(f.read_text(encoding="utf-8")) if f.exists() else None
    except ValueError:
        return None


def load_kqm(root: Path = SNAP_DIR) -> KqmTeams | None:
    f = root / KQM_FILE
    try:
        return KqmTeams.model_validate_json(f.read_text(encoding="utf-8")) if f.exists() else None
    except ValueError:
        return None
