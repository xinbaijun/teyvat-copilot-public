"""关卡信息：深渊（每层每间上下半的怪物、等级、抗性、地脉异常、祝福）、秘境、剧诗、幽境危战。

剧诗每幕的敌人、幽境危战的首领和词条不在公开元数据里，只能从用户本人的战绩补（with_theater_record /
with_stygian_record，战绩见 account/records.py），所以只有本期、只有用户打到的部分。

统一转成 Scene：一个关卡由若干 Part 组成，每个 Part 由一支队伍打（深渊一间的上半/下半、秘境一整关）。
配队顾问（本地规则和大模型两种）都只读 Scene，不关心数据从哪来。
"""

from __future__ import annotations

from datetime import datetime, timezone

from pydantic import BaseModel, Field

from .metadata import ELEMENTS, Metadata, avatar_element, clean, fetch_domains, monster_resistances

ALL_ELEMENTS = ["火", "水", "草", "雷", "冰", "风", "岩"]
# 反应名 → 参与元素（按子串匹配，所以「星超导」「冰扩散」也能命中）
REACTIONS = {
    "蒸发": "火水", "融化": "火冰", "超载": "火雷", "超导": "冰雷", "感电": "水雷", "冻结": "水冰", "碎冰": "水冰",
    "绽放": "草水", "超绽放": "草水雷", "烈绽放": "草水火", "激化": "草雷", "燃烧": "火草", "扩散": "风", "结晶": "岩",
}


class Enemy(BaseModel):
    name: str
    count: int = 1
    level: int = 0
    boss: bool = False
    resist: dict[str, float] = Field(default_factory=dict)  # 元素/物理 → 抗性（0.1 = 10%）


class Part(BaseModel):
    name: str  # 「12-1 上半」「祝圣秘境：变奏 IV」
    waves: list[list[Enemy]] = Field(default_factory=list)
    buffs: list[str] = Field(default_factory=list)  # 地脉异常（只对这一半生效的也放这里）

    @property
    def enemies(self) -> list[Enemy]:
        return [e for w in self.waves for e in w]


class Scene(BaseModel):
    kind: str  # abyss / domain / theater / stygian
    title: str
    period: str = ""
    start: str = ""  # 深渊 / 剧诗 / 幽境危战：本期开始、结束时间（元数据原样）
    end: str = ""
    schedule_id: int = 0  # 深渊 / 剧诗 / 幽境危战的期数，用来对上同一期的战绩
    buffs: list[str] = Field(default_factory=list)  # 全场生效：深渊祝福、楼层地脉异常
    parts: list[Part] = Field(default_factory=list)
    allowed_elements: list[str] = Field(default_factory=list)  # 剧诗限定元素
    guest_characters: list[str] = Field(default_factory=list)  # 剧诗特邀/开幕角色
    recommended_elements: list[str] = Field(default_factory=list)  # 秘境官方推荐
    rewards: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _current(items: list[dict], start: str, end: str, now: datetime | None) -> dict:
    now = now or _now()
    for it in items:
        if datetime.fromisoformat(it[start]) <= now <= datetime.fromisoformat(it[end]):
            return it
    past = [it for it in items if datetime.fromisoformat(it[start]) <= now]
    if not past:
        raise LookupError("元数据里没有当期数据")
    return past[-1]


# ---------- 深渊 ----------

def abyss(meta: Metadata, floors: tuple[int, ...] = (9, 10, 11, 12), now: datetime | None = None,
          schedule_id: int | None = None) -> Scene:
    schedules = meta.load("TowerSchedule")
    s = (next(x for x in schedules if x["Id"] == schedule_id) if schedule_id
         else _current(schedules, "Open", "Close", now))
    floor_by_id = {f["Id"]: f for f in meta.load("TowerFloor")}
    levels = meta.load("TowerLevel")
    mons = meta.monsters_by_describe_id()

    def enemy(x: dict, level: int) -> Enemy:
        m = mons.get(x["Id"], {})
        return Enemy(name=m.get("Name") or f"未知怪物 {x['Id']}", count=x.get("Count", 1), level=level,
                     boss=m.get("Type") == 2, resist=monster_resistances(m))

    scene = Scene(kind="abyss", title=f"深境螺旋 第 {s['Id']} 期", period=f"{s['Open'][:10]} ~ {s['Close'][:10]}",
                  start=s["Open"], end=s["Close"], schedule_id=s["Id"],
                  buffs=[f"{s['BuffName']}：{clean(d)}" for d in s.get("Descriptions", [])])
    for fid in s["FloorIds"]:
        f = floor_by_id[fid]
        if f["Index"] not in floors:
            continue
        for lv in sorted((x for x in levels if x["GroupId"] == f["LevelGroupId"]), key=lambda x: x["Index"]):
            for half, key, desc in (("上半", "FirstWaves", "FirstDescriptions"), ("下半", "SecondWaves", "SecondDescriptions")):
                waves = [[enemy(m, lv["MonsterLevel"]) for m in w["Monsters"]] for w in lv.get(key) or []]
                waves = [w for w in waves if w]
                if half == "上半" and not waves and lv.get("FirstMonsters"):
                    waves = [[enemy({"Id": i}, lv["MonsterLevel"]) for i in lv["FirstMonsters"]]]
                scene.parts.append(Part(name=f"{f['Index']}-{lv['Index']} {half}", waves=waves,
                                        buffs=[clean(x) for x in f.get("Descriptions", []) + f.get(desc, [])]))
    if not any(p.waves for p in scene.parts):
        scene.notes.append("这一期的怪物配置还没解包公开，只有地脉异常和祝福")
    return scene


# ---------- 剧诗 / 幽境危战 ----------

def theater(meta: Metadata, now: datetime | None = None) -> Scene:
    s = _current(meta.load("RoleCombatSchedule"), "Begin", "End", now)

    def names(ids: list[int]) -> list[str]:
        return [meta.load(f"Avatar/{i}")["Name"] for i in ids]

    return Scene(kind="theater", title=f"幻想真境剧诗 第 {s['Id']} 期", period=f"{s['Begin'][:10]} ~ {s['End'][:10]}",
                 start=s["Begin"], end=s["End"], schedule_id=s["Id"],
                 allowed_elements=[ELEMENTS[e] for e in s["Elements"]],
                 guest_characters=names(s.get("SpecialAvatars", [])) + names(s.get("InitialAvatars", [])),
                 notes=["剧诗每幕的怪物不在公开元数据里，只能按限定元素选人"])


def stygian(meta: Metadata, now: datetime | None = None) -> Scene:
    s = _current(meta.load("HardChallengeSchedule"), "Begin", "End", now)
    return Scene(kind="stygian", title=f"幽境危战：{s['Name']}", period=f"{s['Begin'][:10]} ~ {s['End'][:10]}",
                 start=s["Begin"], end=s["End"], schedule_id=s["Id"], notes=["幽境危战的首领和词条不在公开元数据里"])


def _record_enemy(meta: Metadata | None, name: str, level, monster_id: int = 0, boss: bool = False) -> Enemy:
    """战绩里的怪物只有名字、等级（幽境危战还有 monster_id），抗性按 id、再按名字到元数据里找。"""
    m = {}
    if meta:
        m = meta.monsters_by_id().get(monster_id) or next((x for x in meta.load("Monster") if x.get("Name") == name), {})
    return Enemy(name=name, level=int(level or 0), boss=boss or m.get("Type") == 2, resist=monster_resistances(m))


def with_theater_record(scene: Scene, entry: dict, meta: Metadata | None = None) -> bool:
    """把本期剧诗战绩（role_combat 的一期 data）里每幕的敌人和试用角色补进 Scene。期数对不上时不改，返回 False。

    所有幕放进同一个 Part（每幕一波），配队时仍按整期选一队，和没有战绩时一样。
    """
    if not scene.schedule_id or str((entry.get("schedule") or {}).get("schedule_id")) != str(scene.schedule_id):
        return False
    rounds = (entry.get("detail") or {}).get("rounds_data") or []
    waves = [[_record_enemy(meta, e.get("name", ""), e.get("level")) for e in r.get("enemies") or []] for r in rounds]
    if any(waves):
        scene.parts = [Part(name=f"第 1-{len(rounds)} 幕", waves=[w for w in waves if w])]
        scene.notes = [n for n in scene.notes if "怪物不在公开元数据里" not in n]
        scene.notes.append(f"各幕敌人来自你本期的战绩（打到第 {len(rounds)} 幕），抗性按怪物名对应元数据")
    trial = [a.get("name", "") for r in rounds for a in r.get("avatars") or [] if a.get("avatar_type") == 2]
    scene.guest_characters += [n for n in dict.fromkeys(trial) if n and n not in scene.guest_characters]
    return True


def with_stygian_record(scene: Scene, entry: dict, meta: Metadata | None = None) -> bool:
    """把本期幽境危战战绩（hard_challenge 的一期 data）里的首领和词条补进 Scene，每个首领一个 Part。
    国服接口的 schedule_id 是字符串（"5269013"），元数据是整数，按字符串比较。"""
    from ..account.records import stygian_tag

    if not scene.schedule_id or str((entry.get("schedule") or {}).get("schedule_id")) != str(scene.schedule_id):
        return False
    parts = []
    for c in ((entry.get("single") or {}).get("challenge") or []):
        m = c.get("monster") or {}
        if not m.get("name"):
            continue
        texts = [x for x in m.get("desc") or [] if x] + [t.get("desc", "") for t in m.get("tags") or []]
        parts.append(Part(name=m["name"], buffs=[stygian_tag(t) for t in texts],
                          waves=[[_record_enemy(meta, m["name"], m.get("level"), int(m.get("monster_id") or 0), True)]]))
    if parts:
        scene.parts = parts
        scene.notes = [n for n in scene.notes if "不在公开元数据里" not in n]
        scene.notes.append("首领和词条来自你本期的战绩（单人挑战）")
    return True


# ---------- 秘境 ----------

DOMAIN_TYPES = {"artifact": "UI_ABYSSUS_RELIC", "talent": "UI_ABYSSUS_AVATAR_PROUD", "weapon": "UI_ABYSSUS_WEAPON_PROMOTE"}


def find_domains(keyword: str = "", kind: str = "artifact", domains: list[dict] | None = None) -> list[dict]:
    """按秘境名、入口名或掉落（比如圣遗物套装名）查找。"""
    domains = fetch_domains() if domains is None else domains
    want = DOMAIN_TYPES.get(kind)
    out = []
    for d in domains:
        if want and d.get("domainType") != want:
            continue
        hay = [d["name"], d.get("entranceName", "")] + [r["name"] for r in d.get("rewardPreview", [])]
        if not keyword or any(keyword in h for h in hay):
            out.append(d)
    return out


def domain(meta: Metadata, d: dict) -> Scene:
    mons = meta.monsters_by_id()
    level = d.get("recommendedLevel", 0)
    enemies = [Enemy(name=m["name"], level=level, boss=mons.get(m["id"], {}).get("Type") == 2,
                     resist=monster_resistances(mons.get(m["id"], {}))) for m in d.get("monsterList", [])]
    rewards = list(dict.fromkeys(r["name"] for r in d.get("rewardPreview", []) if r.get("rarity", 0) >= 4))
    return Scene(kind="domain", title=d["name"], period=" ".join(d.get("daysOfWeek", [])),
                 parts=[Part(name=d["name"], waves=[enemies], buffs=d.get("disorder", []))],
                 recommended_elements=[e.removesuffix("元素") for e in d.get("recommendedElements", [])],
                 rewards=rewards, notes=[f"{d.get('regionName', '')}·{d.get('entranceName', '')}"])


# ---------- 本地分析：每个元素在这一半的适配分 ----------

def element_scores(part: Part, scene_buffs: list[str] = ()) -> dict[str, float]:
    """确定性打分，越高越适合。

    - 抗性：首领权重 3，按数量加权平均；抗性每高 10% 扣 1 分，近乎免疫（≥100%）直接扣 10 分；
    - 地脉异常/祝福里提到「X元素伤害」加 2 分，提到某反应给参与元素各加 1 分。
    """
    scores = {e: 0.0 for e in ALL_ELEMENTS}
    enemies = part.enemies
    total = sum((3 if x.boss else 1) * x.count for x in enemies)
    if total:
        for e in ALL_ELEMENTS:
            r = sum((3 if x.boss else 1) * x.count * x.resist.get(e, 0.1) for x in enemies) / total
            scores[e] -= 10 if r >= 1 else (r - 0.1) * 10
    for text in list(scene_buffs) + part.buffs:
        for e in ALL_ELEMENTS:
            if f"{e}元素伤害" in text:
                scores[e] += 2
        hit = {r for r in REACTIONS if r in text}
        hit -= {r for r in hit if any(r != o and r in o for o in hit)}  # 「超绽放」命中时不重复算「绽放」
        for r in hit:
            for e in REACTIONS[r]:
                scores[e] += 1
    return {e: round(s, 2) + 0.0 for e, s in sorted(scores.items(), key=lambda kv: -kv[1])}


def element_of(meta: Metadata, name: str) -> str:
    a = meta.avatar_by_name().get(name)
    return avatar_element(a) if a else ""
