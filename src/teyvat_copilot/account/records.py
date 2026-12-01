"""米游社战绩：深境螺旋、幻想真境剧诗、幽境危战、个人主页 index（都是用户本人的记录）。

都用 genshin.py 现成的方法拉原始 JSON（raw=True），不经过它的模型，字段名和胡桃 GameRecord/ 下的模型一致：
- 深渊：get_genshin_spiral_abyss（spiralAbyss?schedule_type=1 本期 / 2 上期）；
- 剧诗：get_imaginarium_theater（role_combat?need_detail=true，一次返回本期和之前几期）；
- 幽境危战：get_stygian_onslaught（hard_challenge?need_detail=true，同样返回多期，is_valid 为假的跳过）；
- index：genshin.py 只有解析成模型的 get_partial_genshin_user，这里直接调它内部的 _request_genshin_record
  拿原始数据（参数同 get_partial_genshin_user）。
签名和请求头由 genshin.py 处理，和 mihoyo.fetch_inventory 一样。

遇到 1034 走 account/session.py 的 RecordSession：先带上 challenge 缓存；仍要验证就由用户本人在浏览器里完成极验，
拿到新 challenge 写回缓存再重试一次，同一次命令里后面的请求直接带上。注意 mihoyo.pass_challenge 的 x-rpc-challenge_path 固定是 character/list，
胡桃按接口分别填 index / spiralAbyss / role_combat / hard_challenge 的路径（CardVerificationHeaders.cs），
如果真实账号验证后仍返回 1034，要给 pass_challenge 加 path 参数。

保存在 UID 目录下的 records/（GameProfile.records_dir）：每期一个文件 <kind>_<期数>.json，
index 没有期数，只保留最新一份 index.json。文件内容：

    {"kind": "abyss", "schedule_id": 81, "start": "…", "end": "…", "fetched_at": "…", "data": 接口原始 data}
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path


KINDS = ("abyss", "theater", "stygian", "index")
KIND_NAMES = {"abyss": "深境螺旋", "theater": "幻想真境剧诗", "stygian": "幽境危战", "index": "个人主页"}
CN_TZ = timezone(timedelta(hours=8))  # 国服时间
HALVES = {1: "上半", 2: "下半"}
# 深渊统计：接口字段 → 显示名（同胡桃 SpiralAbyssView 的几个排行）
ABYSS_RANKS = {"reveal_rank": "出战最多", "defeat_rank": "击破最多", "damage_rank": "最强一击",
               "take_damage_rank": "承受伤害最多", "normal_skill_rank": "元素战技最多", "energy_skill_rank": "元素爆发最多"}
THEATER_DIFFICULTY = {1: "简单", 2: "普通", 3: "困难", 4: "卓越", 5: "月谕"}
THEATER_AVATAR_TYPES = {2: "试用", 3: "助演"}  # 1 是自己的角色
STYGIAN_BEST = {1: "最强一击", 2: "总伤害最高"}
# 幽境危战首领词条里的元素图标（同 genshin.py HardChallengeTagElement，其他元素的编号还没见过）
SPRITE_ELEMENTS = {"{SPRITE_PRESET#11001}": "冰", "{SPRITE_PRESET#11002}": "水",
                   "{SPRITE_PRESET#11003}": "火", "{SPRITE_PRESET#11007}": "草"}
INDEX_STATS = {"active_day_number": "活跃天数", "achievement_number": "成就", "avatar_number": "角色",
               "full_fetter_avatar_num": "满好感角色", "spiral_abyss": "深境螺旋", "way_point_number": "传送锚点",
               "domain_number": "秘境"}
OCULI = {"anemoculus_number": "风神瞳", "geoculus_number": "岩神瞳", "electroculus_number": "雷神瞳",
         "dendroculus_number": "草神瞳", "hydroculus_number": "水神瞳", "pyroculus_number": "火神瞳",
         "moonoculus_number": "月神瞳", "iceculus_number": "冰神瞳"}  # iceculus：genshin.py 的 cryoculi
CHESTS = {"luxurious_chest_number": "华丽", "precious_chest_number": "珍贵", "exquisite_chest_number": "精致",
          "common_chest_number": "普通", "magic_chest_number": "奇馈"}


@dataclass
class Record:
    kind: str  # abyss / theater / stygian / index
    schedule_id: int = 0  # 期数，和胡桃元数据 TowerSchedule / RoleCombatSchedule / HardChallengeSchedule 的 Id 一致
    start: str = ""
    end: str = ""
    fetched_at: str = ""
    data: dict = field(default_factory=dict)

    @property
    def file_name(self) -> str:
        return f"{self.kind}.json" if self.kind == "index" else f"{self.kind}_{self.schedule_id}.json"

    @property
    def title(self) -> str:
        if self.kind == "stygian":
            name = (self.data.get("schedule") or {}).get("name", "")
            return f"幽境危战 第 {self.schedule_id} 期" + (f"「{name}」" if name else "")
        if self.kind == "index":
            return "个人主页"
        return f"{KIND_NAMES[self.kind]} 第 {self.schedule_id} 期"

    @property
    def period(self) -> str:
        return f"{self.start[:10]} ~ {self.end[:10]}" if self.start else ""


@dataclass
class Battle:
    """深渊一间的上半或下半：给配队顾问用（advisor/records.py）。"""

    part: str  # 「12-1 上半」，和 game/scenes.py 深渊 Part 的名字一致
    members: list[str]
    stars: int  # 这一间的星数（接口只按间给星数，上下半共用）
    time: str  # 完成时间（接口不给每间用时）
    period: str = ""  # 「本期」「上期」「第 81 期」，由 battles_for 填


def _time(ts) -> str:
    try:
        return datetime.fromtimestamp(int(ts), CN_TZ).strftime("%Y-%m-%d %H:%M")
    except (TypeError, ValueError):
        return ""


def _now() -> str:
    return datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M")


def _schedule_record(kind: str, entry: dict, fetched_at: str) -> Record:
    s = entry.get("schedule") or entry  # 深渊的期数字段在最外层
    return Record(kind, int(s.get("schedule_id") or 0), _time(s.get("start_time")), _time(s.get("end_time")),
                  fetched_at, entry)


# ---------- 拉取 ----------

async def fetch(cookies: dict, uid: int, device_id: str = "", kinds: tuple[str, ...] = KINDS, solver=None,
                challenge_file: Path | None = None, device_fp: str = "",
                session=None) -> tuple[list[Record], list[str]]:
    """拉取 kinds 里的战绩，返回 (记录, 失败说明)。一类失败（未解锁、战绩未公开等）不影响其他几类；
    人机验证没完成会直接抛出。challenge_file、session 同 mihoyo.fetch_inventory：所有请求共用一个会话，
    1034 时用户本人完成验证，之后的请求直接带新 challenge。"""
    import genshin

    from .session import RecordSession

    s = session or RecordSession(cookies, device_id, device_fp, challenge_file, solver)
    gc, call = s.gc, s.call

    now = _now()
    out: list[Record] = []
    errors: list[str] = []
    for kind in kinds:
        try:
            if kind == "abyss":
                for previous in (False, True):
                    data = await call(gc.get_genshin_spiral_abyss, uid, previous=previous, raw=True)
                    if data.get("schedule_id"):
                        out.append(_schedule_record(kind, dict(data), now))
            elif kind == "theater":
                data = await call(gc.get_imaginarium_theater, uid, raw=True)
                out += [_schedule_record(kind, e, now) for e in data.get("data") or []
                        if (e.get("schedule") or {}).get("schedule_id")]
            elif kind == "stygian":
                data = await call(gc.get_stygian_onslaught, uid, raw=True)
                out += [_schedule_record(kind, e, now) for e in data or []
                        if (e.get("schedule") or {}).get("is_valid")]
            elif kind == "index":
                data = await call(gc._request_genshin_record, "index", uid, payload={"avatar_list_type": 0})
                out.append(Record(kind, fetched_at=now, data=dict(data)))
        except genshin.errors.GeetestError:
            raise
        except genshin.errors.DataNotPublic:
            errors.append(f"{KIND_NAMES[kind]}：战绩没有公开（米游社 App →「我的」→ 战绩 → 设置里打开）")
        except genshin.errors.GenshinException as e:
            errors.append(f"{KIND_NAMES[kind]}：{e}")
    return out, errors


# ---------- 保存和读取 ----------

def save(records: list[Record], folder: Path) -> list[Path]:
    folder.mkdir(parents=True, exist_ok=True)
    paths = []
    for r in records:
        p = folder / r.file_name
        p.write_text(json.dumps(asdict(r), ensure_ascii=False, indent=2), encoding="utf-8")
        paths.append(p)
    return paths


def load(folder: Path, kind: str) -> list[Record]:
    """某一类的全部记录，期数从新到旧。"""
    out = []
    for p in folder.glob(f"{kind}*.json") if folder.is_dir() else []:
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if d.get("kind") == kind:
            out.append(Record(**{k: d[k] for k in Record.__dataclass_fields__ if k in d}))
    return sorted(out, key=lambda r: -r.schedule_id)


def pick(records: list[Record], period: str = "本期") -> Record | None:
    """本期 = 已保存的最新一期，上期 = 再往前一期；也可以直接给期数。"""
    if period.isdigit():
        return next((r for r in records if r.schedule_id == int(period)), None)
    i = {"本期": 0, "上期": 1}.get(period)
    if i is None:
        raise ValueError(f"不认识的期数「{period}」：用 本期、上期 或数字期数")
    return records[i] if len(records) > i else None


# ---------- 解读 ----------

def _name(names: dict[int, str], avatar_id) -> str:
    return names.get(int(avatar_id or 0)) or f"角色 {avatar_id}"


def abyss_battles(r: Record, names: dict[int, str]) -> list[Battle]:
    """每间上下半的出战队伍。names：角色 id → 中文名（深渊接口只给 id）。"""
    out = []
    for f in r.data.get("floors") or []:
        for lv in f.get("levels") or []:
            for b in lv.get("battles") or []:
                out.append(Battle(part=f"{f['index']}-{lv['index']} {HALVES.get(b.get('index'), b.get('index'))}",
                                  members=[_name(names, a.get("id")) for a in b.get("avatars") or []],
                                  stars=int(lv.get("star") or 0), time=_time(b.get("timestamp"))))
    return out


def battles_for(records: list[Record], schedule_id: int, names: dict[int, str]) -> list[Battle]:
    """配队时参考的深渊实战：优先本期（已经打过），否则取最近一期有出战记录的。"""
    for r in sorted(records, key=lambda r: (r.schedule_id != schedule_id, -r.schedule_id)):
        if r.schedule_id > schedule_id > 0:
            continue
        battles = abyss_battles(r, names)
        if battles:
            label = ("本期" if r.schedule_id == schedule_id else
                     "上期" if r.schedule_id == schedule_id - 1 else f"第 {r.schedule_id} 期")
            for b in battles:
                b.period = label
            return battles
    return []


def describe(r: Record, names: dict[int, str] | None = None) -> list[str]:
    """给 tc records show 打印的文字。"""
    head = f"{r.title}" + (f"（{r.period}）" if r.period else "") + f"  拉取于 {r.fetched_at}"
    return [head] + {"abyss": _abyss_lines, "theater": _theater_lines, "stygian": _stygian_lines,
                     "index": _index_lines}[r.kind](r.data, names or {})


def _abyss_lines(d: dict, names: dict[int, str]) -> list[str]:
    if not d.get("floors"):
        return ["  这一期还没有挑战记录"]
    lines = [f"  最深抵达 {d.get('max_floor', '-')}，9-12 层总星数 {d.get('total_star', 0)}，"
             f"战斗 {d.get('total_battle_times', 0)} 次 / 胜利 {d.get('total_win_times', 0)} 次"]
    stats = []
    for key, label in ABYSS_RANKS.items():
        top = next((x for x in d.get(key) or [] if x.get("avatar_id")), None)
        if top:
            stats.append(f"{label} {_name(names, top['avatar_id'])} {int(top.get('value') or 0):,}")
    if stats:
        lines.append("  " + "；".join(stats))
    for f in d["floors"]:
        lines.append(f"\n  [第 {f['index']} 层] {f.get('star', 0)}/{f.get('max_star', 9)} 星")
        for lv in f.get("levels") or []:
            halves = "  ".join(f"{HALVES.get(b.get('index'), '')} {'/'.join(_name(names, a.get('id')) for a in b.get('avatars') or [])}"
                               for b in lv.get("battles") or [])
            last = max((int(b.get("timestamp") or 0) for b in lv.get("battles") or []), default=0)
            lines.append(f"  {f['index']}-{lv['index']} {lv.get('star', 0)} 星  {halves or '未挑战'}"
                         + (f"  完成于 {_time(last)}" if last else ""))
    return lines


def _theater_avatar(a: dict) -> str:
    kind = THEATER_AVATAR_TYPES.get(a.get("avatar_type"))
    return a.get("name", "") + (f"（{kind}）" if kind else "")


def theater_medals(st: dict) -> tuple[int, int | None]:
    """剧诗明星挑战：(拿到几幕, 共几幕)。有每幕列表 get_medal_round_list 时按它数；
    国服实际返回里常常只有 medal_num（拿到的个数），这时共几幕不知道，返回 None。"""
    medals = st.get("get_medal_round_list")
    if medals:
        return sum(1 for m in medals if m), len(medals)
    return int(st.get("medal_num") or 0), None


def _theater_lines(d: dict, names: dict[int, str]) -> list[str]:
    st = d.get("stat") or {}
    if not d.get("has_data"):
        return ["  这一期还没有挑战记录"]
    got, total = theater_medals(st)
    lines = [f"  难度 {THEATER_DIFFICULTY.get(st.get('difficulty_id'), st.get('difficulty_id'))}，"
             f"最佳 第 {st.get('max_round_id', 0)} 幕，明星挑战 {got}" + (f"/{total}" if total else "") +
             f"，消耗幻剧之花 {st.get('coin_num', 0)}，助演被借用 {st.get('rent_cnt', 0)} 次"]
    detail = d.get("detail") or {}
    fs = detail.get("fight_statisic") or {}
    stats = [f"{label} {a.get('name') or _name(names, a.get('avatar_id'))} {a.get('value', '')}"
             for key, label in (("max_damage_avatar", "最高伤害"), ("max_defeat_avatar", "击败最多"),
                                ("max_take_damage_avatar", "承受伤害最多"))
             if (a := fs.get(key)) and a.get("avatar_id")]
    if fs.get("total_use_time"):
        stats.append(f"总用时 {fs['total_use_time']} 秒")
    if stats:
        lines.append("  " + "；".join(stats))
    for rd in detail.get("rounds_data") or []:
        enemies = "、".join(f"{e.get('name')} Lv{e.get('level')}" for e in rd.get("enemies") or [])
        lines.append(f"  第 {rd.get('round_id')} 幕{' ★' if rd.get('is_get_medal') else ''}  "
                     f"{'/'.join(_theater_avatar(a) for a in rd.get('avatars') or [])}"
                     + (f"  敌人：{enemies}" if enemies else ""))
    return lines


def stygian_tag(desc: str) -> str:
    from ..game.metadata import clean

    for k, v in SPRITE_ELEMENTS.items():
        desc = desc.replace(k, v)
    return clean(desc)


def _stygian_lines(d: dict, names: dict[int, str]) -> list[str]:
    lines = []
    for key, label in (("single", "单人"), ("mp", "联机")):
        e = d.get(key) or {}
        if not e.get("has_data"):
            continue
        best = e.get("best") or {}
        lines.append(f"  [{label}] 最高难度 {best.get('difficulty', '-')}，用时 {best.get('second', '-')} 秒")
        for c in e.get("challenge") or []:
            m = c.get("monster") or {}
            team = "/".join(a.get("name") or _name(names, a.get("avatar_id")) for a in c.get("teams") or [])
            lines.append(f"  {c.get('name', '')}：首领 {m.get('name', '-')} Lv{m.get('level', '-')}，"
                         f"用时 {c.get('second', '-')} 秒，队伍 {team or '-'}")
            for b in c.get("best_avatar") or []:
                lines.append(f"    {STYGIAN_BEST.get(b.get('type'), '数据')}：{_name(names, b.get('avatar_id'))} {b.get('dps')}")
            for text in [x for x in m.get("desc") or [] if x] + [t.get("desc", "") for t in m.get("tags") or []]:
                lines.append(f"    词条：{stygian_tag(text)}")
    return lines or ["  这一期还没有挑战记录"]


def _index_lines(d: dict, names: dict[int, str]) -> list[str]:
    role, st = d.get("role") or {}, d.get("stats") or {}
    lines = [f"  {role.get('nickname', '')}  冒险等阶 {role.get('level', '-')}  {role.get('region', '')}"]
    lines.append("  " + "，".join(f"{v} {st[k]}" for k, v in INDEX_STATS.items() if k in st))
    rc, hc = st.get("role_combat") or {}, st.get("hard_challenge") or {}
    if rc.get("is_unlock"):
        lines.append(f"  幻想真境剧诗 最佳第 {rc.get('max_round_id', 0)} 幕")
    if hc.get("is_unlock"):
        lines.append(f"  幽境危战 {hc.get('name', '')}（难度 {hc.get('difficulty', '-')}）")
    lines.append("  神瞳：" + "，".join(f"{v} {st[k]}" for k, v in OCULI.items() if k in st))
    lines.append("  宝箱：" + "，".join(f"{v} {st[k]}" for k, v in CHESTS.items() if k in st))
    areas = [f"{w.get('name')} {int(w.get('exploration_percentage') or 0) / 10:g}%"
             for w in sorted(d.get("world_explorations") or [], key=lambda w: w.get("id", 0))]
    if areas:
        lines.append("  探索度：" + "，".join(areas))
    return lines
