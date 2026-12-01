"""把用户本人的实战阵容加注到配队结果上（local.advise 传了 records 时调用，AI 模式也加）：深渊、剧诗、幽境危战。

只做提示，不改分数，推荐的队伍不变：
- 深渊：推荐理由后面写上同一半实战用的队伍和星数；实战已满星的间在 warnings 里提示可以保留原队。
- 剧诗：每幕一队。推荐队伍和某一幕你自己的角色重合 ≥ 3 人时写「你本期第 N 幕用过 A/B/C（★）」，
  否则写队里哪些是你剧诗出场最多的角色。试用、助演角色不是你的，不算进你的阵容和出场次数；
  用的是往期战绩时，你的角色本期因为元素限制不能上（不是特邀）的标在 unavailable 里。
- 幽境危战：每个首领一队。本期打过同一个首领就写你用的队伍、难度和用时；用的是往期战绩时按重合人数对。
  幽境危战的战绩只给最高难度那一次的每关队伍，所以标的难度就是你打到的最高难度。
结构化的阵容放在 Advice.lineups（页面「你的实战阵容」），自己角色的出场次数放在 Advice.usage。

用哪一期（pick）：本期打过就用本期，否则用最近一期有出战记录的；比关卡新的期不用。
接口字段同 genshin.py 的 ImgTheaterData / HardChallenge 模型（account/records.py 存的原始 data）。
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime

from ..account.records import CN_TZ, THEATER_AVATAR_TYPES, THEATER_DIFFICULTY, Record
from .schema import Advice, Lineup

MATCH = 3  # 推荐队伍和实战阵容重合这么多人算「用过这队」
KIND_NAMES = {"abyss": "深渊", "theater": "剧诗", "stygian": "幽境危战"}


def _name(names: dict[int, str], a: dict) -> str:
    return a.get("name") or names.get(int(a.get("avatar_id") or a.get("id") or 0)) or f"角色 {a.get('avatar_id')}"


def _time(ts) -> str:
    try:
        return datetime.fromtimestamp(int(ts), CN_TZ).strftime("%Y-%m-%d %H:%M") if int(ts) else ""
    except (TypeError, ValueError):
        return ""


def period_label(schedule_id: int, current: int) -> str:
    if schedule_id == current:
        return "本期"
    return "上期" if schedule_id == current - 1 else f"第 {schedule_id} 期"


# ---------- 提取 ----------

def abyss_lineups(battles: list) -> list[Lineup]:
    """account.records.battles_for 的结果（Battle）→ Lineup。"""
    return [Lineup(kind="abyss", period=b.period, part=b.part, members=list(b.members), own=list(b.members),
                   result=f"{b.stars} 星", cleared=b.stars >= 3, time=b.time) for b in battles]


def theater_lineups(data: dict, names: dict[int, str], schedule_id: int = 0, period: str = "") -> list[Lineup]:
    """剧诗一期（role_combat 的一期 data）每幕的出战角色。avatar_type：1 自己的、2 试用、3 助演。"""
    if not data.get("has_data") and not (data.get("detail") or {}).get("rounds_data"):
        return []
    st = data.get("stat") or {}
    diff = THEATER_DIFFICULTY.get(st.get("difficulty_id"), "")
    out = []
    for rd in (data.get("detail") or {}).get("rounds_data") or []:
        avatars = rd.get("avatars") or []
        kinds = {t: [_name(names, a) for a in avatars if a.get("avatar_type") == t] for t in THEATER_AVATAR_TYPES}
        own = [_name(names, a) for a in avatars if a.get("avatar_type") not in THEATER_AVATAR_TYPES]
        medal = bool(rd.get("is_get_medal"))
        out.append(Lineup(kind="theater", period=period, schedule_id=schedule_id, part=f"第 {rd.get('round_id')} 幕",
                          members=[_name(names, a) for a in avatars], own=own, trial=kinds[2], support=kinds[3],
                          result="明星挑战 ★" if medal else "通过", cleared=medal, difficulty=diff,
                          time=_time(rd.get("finish_time"))))
    return out


def stygian_lineups(data: dict, names: dict[int, str], schedule_id: int = 0, period: str = "") -> list[Lineup]:
    """幽境危战一期（hard_challenge 的一期 data）：单人、联机每关的队伍。只有最高难度那一次的记录。"""
    out = []
    for key, mode in (("single", "单人"), ("mp", "联机")):
        e = data.get(key) or {}
        if not e.get("has_data"):
            continue
        best = e.get("best") or {}
        diff = f"难度 {best['difficulty']}" if best.get("difficulty") is not None else ""
        for c in e.get("challenge") or []:
            m = c.get("monster") or {}
            members = [_name(names, a) for a in c.get("teams") or []]
            if not members:
                continue
            sec = c.get("second")
            out.append(Lineup(kind="stygian", period=period, schedule_id=schedule_id, part=m.get("name") or c.get("name", ""),
                              members=members, own=members, result=f"用时 {sec} 秒" if sec is not None else "通关",
                              cleared=True, difficulty=diff, mode=mode))
    return out


EXTRACT = {"theater": theater_lineups, "stygian": stygian_lineups}


def pick(records: list[Record], schedule_id: int, names: dict[int, str]) -> list[Lineup]:
    """剧诗 / 幽境危战：本期有出战记录就用本期，否则用最近一期有记录的；比关卡新的期不用。"""
    for r in sorted(records, key=lambda r: (r.schedule_id != schedule_id, -r.schedule_id)):
        if r.schedule_id > schedule_id > 0:
            continue
        got = EXTRACT[r.kind](r.data, names, r.schedule_id, period_label(r.schedule_id, schedule_id))
        if got:
            return got
    return []


# ---------- 加注 ----------

def _as_lineups(items: list) -> list[Lineup]:
    return [x if isinstance(x, Lineup) else abyss_lineups([x])[0] for x in items]


def _overlap(team: list[str], lu: Lineup) -> list[str]:
    return [m for m in lu.own if m in team]


def annotate(adv: Advice, items: list, scene=None, profiles: dict | None = None) -> None:
    """items：Lineup 列表（也接受 account.records.Battle，按深渊处理）。scene 用来判断剧诗元素限制，profiles 给元素。"""
    lineups = _as_lineups(items)
    if not lineups:
        return
    kind = lineups[0].kind
    parts = {t.part for t in adv.teams} | set(adv.element_scores)
    # 深渊只列这次看的层（其他层的实战对这几间没用）；一个都对不上时全列，至少能看到你打过哪些
    adv.lineups = [lu for lu in lineups if lu.part in parts] or lineups if kind == "abyss" else lineups
    adv.usage = dict(Counter(m for lu in lineups for m in lu.own).most_common())
    for lu in lineups:
        lu.matched = [t.part for t in adv.teams if len(_overlap(t.members, lu)) >= MATCH]
    {"abyss": _abyss, "theater": _theater, "stygian": _stygian}[kind](adv, lineups, scene, profiles or {})
    adv.sources.append(f"你{lineups[0].period}的{KIND_NAMES[kind]}战绩（米游社）")


def _abyss(adv: Advice, lineups: list[Lineup], scene, profiles: dict) -> None:
    by_part = {lu.part: lu for lu in lineups}
    parts = {t.part for t in adv.teams} | set(adv.element_scores)
    for t in adv.teams:
        lu = by_part.get(t.part)
        if lu:
            note = f"你{lu.period} {lu.part}用的是 {'/'.join(lu.members)}，这间 {lu.result}"
            t.reason += f"；{note}" + (f"，完成于 {lu.time}" if lu.time else "")
    full = list(dict.fromkeys(lu.part.split()[0] for lu in lineups if lu.cleared and lu.part in parts))
    if full:
        adv.warnings.append(f"你{lineups[0].period} {'、'.join(full)} 实战已满星：实战已满星的队伍可以保留，不一定要换成推荐队伍")


def _theater(adv: Advice, lineups: list[Lineup], scene, profiles: dict) -> None:
    period = lineups[0].period
    allowed = set(getattr(scene, "allowed_elements", None) or [])
    guests = set(getattr(scene, "guest_characters", None) or [])
    if period != "本期" and allowed:
        for lu in lineups:
            lu.unavailable = [m for m in lu.own if m in profiles and profiles[m].element not in allowed and m not in guests]
    top = [n for n, _ in Counter(m for lu in lineups for m in lu.own).most_common(6)]
    for t in adv.teams:
        hits = sorted(((len(_overlap(t.members, lu)), lu) for lu in lineups), key=lambda x: -x[0])
        used = [lu for n, lu in hits if n >= MATCH]
        if used:
            same = [lu for lu in used if set(lu.own) == set(t.members)]
            text = "、".join(f"{lu.part}（{lu.result}）" for lu in (same or used)[:3])
            t.reason += (f"；和你{period}剧诗{text}的队伍相同" if same else
                         f"；你{period}剧诗{text}用过其中 {'/'.join(_overlap(t.members, used[0]))}")
        elif fav := [m for m in t.members if m in top]:
            t.reason += f"；队里 {'/'.join(fav)} 是你{period}剧诗出场最多的角色"
    lu0 = lineups[0]
    stars = sum(lu.cleared for lu in lineups)
    adv.warnings.append(f"你{period}剧诗{f'（{lu0.difficulty}）' if lu0.difficulty else ''}打了 {len(lineups)} 幕、"
                        f"明星挑战 {stars} 个，出过场的角色 {len(adv.usage)} 个；剧诗每幕换人，推荐的是整期最强的一队")
    borrowed = sorted({m for lu in lineups for m in lu.trial + lu.support})
    if borrowed:
        adv.warnings.append(f"实战阵容里的试用 / 助演角色（{'、'.join(borrowed)}）不是你的，只在那一期可用，"
                            "不算进你的阵容和出场次数")
    out = sorted({m for lu in lineups for m in lu.unavailable})
    if out:
        adv.warnings.append(f"{period}阵容里的 {'、'.join(out)} 本期因为元素限制不能上场（不是特邀角色）")


def _stygian(adv: Advice, lineups: list[Lineup], scene, profiles: dict) -> None:
    period = lineups[0].period
    single = [lu for lu in lineups if lu.mode == "单人"]
    for t in adv.teams:
        same = next((lu for lu in single if lu.part == t.part and lu.period == "本期"), None)
        if same:
            t.reason += (f"；你本期打这个首领（{same.difficulty}）用的是 {'/'.join(same.members)}，{same.result}"
                         + ("，和推荐相同" if set(same.members) == set(t.members) else ""))
            continue
        hit = max(single, key=lambda lu: len(_overlap(t.members, lu)), default=None)
        if hit and len(_overlap(t.members, hit)) >= MATCH:
            t.reason += f"；你{period}幽境危战（{hit.difficulty}）打「{hit.part}」用过其中 {'/'.join(_overlap(t.members, hit))}，{hit.result}"
    diffs = list(dict.fromkeys(f"{lu.mode}{lu.difficulty}" for lu in lineups if lu.difficulty))
    if diffs:
        keep = "：实战已通关的队伍可以保留" if period == "本期" else ""
        adv.warnings.append(f"你{period}幽境危战最高打到 {'、'.join(diffs)}{keep}；"
                            "战绩只有最高难度那一次的队伍，推荐按你的练度估算 DPS，没有按难度的血量和时限调整")
