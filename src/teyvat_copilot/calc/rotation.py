"""队伍循环伤害（设计文档 4.1 第 3 步、4.4、4.5）：按手法规格把队伍增益叠到每次攻击上，算一个循环的总伤害和时长。

输入：
- 队员 Member：Unit（面板和技能倍率）+ 命座、武器、套装件数、圣遗物数值，加上这一队里的反应占比；
- 手法 Step：第几个队员、BetterGI 指令、这一步耗时（秒）。同一份手法既用来算伤害，也导出成 BetterGI 脚本；
- 敌人：若干 (formula.Enemy, 权重)，按权重平均。

每条指令对应哪些伤害段见 effects/characters/<角色>.yaml 的 actions；没写的角色用默认：
- skill / burst：战技 / 爆发里倍率最高的一行打一次；
- attack(秒)：普攻各段（不含重击、下落）按武器类型的一轮时长折算；charge：重击一次；
- jump 等移动指令没有伤害（魈这类靠下落攻击的角色在 actions 里写 jump）；
- 伤害段的 n 是命中次数（激化的加算按次数算），同一段上追加的倍率写 plus（雷电将军愿力）；
  写了 cons 的伤害段只在角色命座够时算（命座增加的命中次数），写了 passive 的只在固有天赋解锁后算；
  倍率不在技能参数表里的（固有天赋、命座的「造成 65% 攻击力的伤害」）写 value + stat；
- 「视为月感电 / 星超导伤害」的段写 reaction（月感电 / 月绽放 / 月结晶 / 星超导 / 星扩散，或「月反应」= 这一队的月反应），
  按 formula.special_damage 算：不吃增伤和防御，吃精通、反应加成、基础伤害提升、擢升、暴击。

增益（calc/effects.py 的 Effect）分两步叠加：先加固定值算出面板，再按面板算转模（班尼特大招按自己的基础攻击力、
护摩之杖按装备者的生命值）。转模只算一层，不处理「转模的结果再被转模」。
反应：增幅 / 激化按队员的反应占比折成期望；剧变按原型写的触发次数算。
月反应 / 星烁（docs/TEAM_SYSTEM_PLANNER.md §13）：
- 月兆：效果表顶层写 moonsign: true 的是月兆角色；队里没有月兆角色时月反应不触发（列为未建模），
  两个及以上是「满辉」，非月兆角色施放 E / Q 后按自己的属性给全队 20 秒月反应伤害加成（formula.GLEAM_RATE，至多 36%；
  按 gcsim 取最后一个施放者的属性，按手法折成时间平均，见 gleam_holders）；
- 月感电 / 月结晶反应本身按原型 transformative 的 count 算，每次按贡献者（by 列出的队员，默认按元素）折算；
- 星超导：transformative 写 {reaction: 星超导, stacks: 极星辉域层数, uptime}，给全队冰 / 雷伤、星超导系数提升、物理减抗，
  反应本身不造成伤害；星扩散反应按 count 算（能暴击）。
所有运算只用加减乘除和 numpy.minimum，队员的圣遗物数值可以是 numpy 数组（配装搜索一次算一批）。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import numpy as np

from .damage import Unit
from .effects import (PASSIVE_ASCENSION, Effect, character_effects, character_rules, known_weapon, set_effects,
                      weapon_effects)
from .formula import (ADDITIVE, AMPLIFYING, GLEAM_CAP, GLEAM_RATE, LUNAR, POLESTAR_DMG, POLESTAR_MULT,
                      POLESTAR_PHYS_SHRED, SPECIAL, TRANSFORMATIVE, Enemy, contributor_total, hit_damage,
                      special_damage, transformative_damage)
from .stats import ELEMENT_KEYS
from .talents import STAT_NAMES, Row

# 反应 → 反应伤害加成的 key（魔女 4 件「蒸发、融化 +15%」写成 vaporize_dmg_ / melt_dmg_）
REACTION_KEYS = {"蒸发": "vaporize", "融化": "melt", "超激化": "aggravate", "蔓激化": "spread", "超载": "overloaded",
                 "感电": "electrocharged", "超导": "superconduct", "扩散": "swirl", "燃烧": "burning", "绽放": "bloom",
                 "烈绽放": "burgeon", "超绽放": "hyperbloom", "碎冰": "shattered",
                 **{k: v.key for k, v in SPECIAL.items()}}
# 月反应的「贡献者」：参与反应的元素（gcsim lunarcharged.go 按目标身上谁的水 / 雷附着，这里按队员元素）
CONTRIBUTORS = {"月感电": ("水", "雷"), "月结晶": ("水", "岩")}
# 「月反应」（哥伦比娅的引力干涉这类按队伍反应变化的伤害）按队伍元素认：有原型写的月反应时用它
LUNAR_BY_ELEMENTS = (("月感电", {"水", "雷"}), ("月绽放", {"水", "草"}), ("月结晶", {"水", "岩"}))
# 普攻一轮的大致时长（秒），actions 没写 attack 时用；只用来把 attack(秒) 折成段数
COMBO_TIME = {"单手剑": 2.4, "双手剑": 3.0, "长柄武器": 2.6, "法器": 2.2, "弓": 2.2}
NO_DAMAGE = {"wait", "after", "等待", "ready", "完成", "check", "检测", "walk", "行走", "w", "a", "s", "d", "dash",
             "冲刺", "aim", "r", "瞄准", "mousedown", "mouseup", "click", "moveby", "keydown", "keyup", "keypress",
             "scroll", "verticalscroll", "round"}
ALIASES = {"e": "skill", "q": "burst", "普攻": "attack", "普通攻击": "attack", "重击": "charge", "j": "jump",
           "跳跃": "jump"}
SWIRLABLE = ("火", "水", "雷", "冰")
GLEAM_SECONDS = 20.0  # 满辉加成的持续时间（gcsim setup.go：modifier.NewBase("ascendant-gleam", 20*60)）
_CMD = re.compile(r"^\s*([^\s(]+)\s*(?:\((.*)\))?\s*$")


@dataclass
class Member:
    unit: Unit
    constellation: int = 0
    weapon: str = ""  # 武器中文名
    refinement: int = 1
    sets: dict[str, int] = field(default_factory=dict)  # 套装中文名 → 件数
    extra: dict = field(default_factory=dict)  # 圣遗物主副词条 + 2 件套（stats.equip_stats）
    reactions: dict[str, float] = field(default_factory=dict)  # 这一队里的反应占比，比如 {"蒸发": 0.5}

    @property
    def name(self) -> str:
        return self.unit.name

    def effects(self) -> list[Effect]:
        """常驻面板效果已经算在 unit.panel 里（make_unit 按角色和武器取的 passives），这里去掉免得重复。"""
        out = character_effects(self.name, self.constellation, self.unit.ascension)
        if self.weapon:
            out += weapon_effects(self.weapon, self.refinement, self.name)
        baked = {e.id for e in self.unit.passives}
        return [e for e in out if e.id not in baked] + set_effects(self.sets, self.name)


@dataclass
class Step:
    slot: int
    do: list[str]
    time: float = 0.0
    note: str = ""
    procs: dict[int, float] = field(default_factory=dict)  # 这一步里后台队员的协同攻击（actions.proc）触发几次
    when: dict = field(default_factory=dict)  # 原型手法的练度条件（命座 / 套装，见 advisor/archetypes.py），这里不用


@dataclass
class Hit:
    kind: str  # auto / skill / burst
    mults: dict[str, float]  # 属性 → 倍率（已乘次数）
    attack: str  # normal / charged / plunging / skill / burst
    element: str
    n: float = 1.0
    reaction: str = ""  # 月反应 / 星烁的直伤（「视为月感电反应伤害」），见 formula.special_damage
    moonsign: int = 0  # 队里至少要有几个月兆角色才有这一段（菲林斯满辉时大招额外的段）
    lunar: str = ""  # 只在这一队的月反应是它时才有这一段（哥伦比娅的引力干涉按积攒最多的月反应类型）


@dataclass
class TeamDamage:
    total: object  # float 或 numpy 数组
    duration: float
    by_member: dict[str, object]
    unmodeled: list[str] = field(default_factory=list)  # 没建模的效果 / 反应 / 缺效果表的角色
    notes: list[str] = field(default_factory=list)

    @property
    def dps(self):
        return self.total / self.duration if self.duration else 0.0


def parse_command(cmd: str) -> tuple[str, str]:
    m = _CMD.match(cmd)
    name = (m.group(1) if m else cmd).lower()
    return ALIASES.get(name, name), (m.group(2) or "").strip() if m else ""


def _attack_type(kind: str, label: str) -> str:
    if kind != "auto":
        return kind
    if "坠" in label or "下落" in label:
        return "plunging"
    if re.search(r"[一二三四五六七八九十]段伤害$", label) and "蓄力" not in label:
        return "normal"
    return "charged"


def _row(unit: Unit, kind: str, label: str) -> Row | None:
    s = unit.skills.get(kind)
    return next((r for r in s.rows if r.label.startswith(label) and r.usable()), None) if s else None


def _spec_hit(unit: Unit, spec: dict) -> Hit | None:
    """actions 里的一项 → Hit。label 按前缀匹配技能参数表的行；param 直接取第几个参数（1 起，按 stat 缩放）；
    value 是固定倍率（固有天赋 / 命座里写死的「65% 攻击力」，按 stat 缩放）。
    写了 cons 的项只在命座够时算（重云 6 命的第四柄灵刃、行秋 6 命的强化剑雨），写了 passive 的只在固有天赋解锁后算。
    reaction：这一段是月反应 / 星烁的直伤。"""
    if spec.get("cons", 0) > unit.constellation:
        return None
    if PASSIVE_ASCENSION.get(spec.get("passive", 0), 0) > unit.ascension:
        return None
    kind = spec.get("talent", "auto")
    reaction = spec.get("reaction", "")
    if "value" in spec:
        attack = spec.get("type") or (kind if kind != "auto" else "normal")
        return Hit(kind, {spec.get("stat", "atk"): float(spec["value"])}, attack,
                   spec.get("element") or (SPECIAL[reaction].element if reaction in SPECIAL else unit.element),
                   spec.get("n", 1), reaction, spec.get("moonsign", 0), spec.get("lunar", ""))
    s = unit.skills.get(kind)
    if not s:
        return None
    params = s.params(unit.level_of(kind))
    if "param" in spec:
        i = spec["param"] - 1
        if i >= len(params):
            return None
        mults, label = {spec.get("stat", "atk"): params[i]}, spec.get("label", "")
    else:
        row = _row(unit, kind, spec["label"])
        if not row:
            return None
        mults, label = {k: v for k, v in row.multipliers(params).items() if k in STAT_NAMES}, row.label
    for x in spec.get("plus", []):  # 同一段上追加的倍率（雷电将军愿力：每层 param × 层数），不是额外的命中
        if x["param"] - 1 < len(params):
            stat = x.get("stat", "atk")
            mults[stat] = mults.get(stat, 0.0) + params[x["param"] - 1] * x.get("k", 1)
    attack = spec.get("type") or _attack_type(kind, label)
    if reaction:  # 特殊伤害的元素按反应（星超导默认雷，奥黛塔的写 element: 冰）
        element = spec.get("element") or (SPECIAL[reaction].element if reaction in SPECIAL else unit.element)
    else:
        element = spec.get("element") or _element(unit, kind, attack)
    return Hit(kind, mults, attack, element, spec.get("n", 1), reaction, spec.get("moonsign", 0), spec.get("lunar", ""))


def _element(unit: Unit, kind: str, attack: str) -> str:
    if kind != "auto" or unit.weapon_type == "法器" or unit.rules.get("infusion"):
        return unit.element
    if unit.weapon_type == "弓" and attack == "charged":
        return unit.element
    return "物理"


def _default_hits(unit: Unit, action: str) -> tuple[list[Hit], float]:
    """没写 actions 的角色：返回 (一次动作的伤害段, attack 的一轮时长)。"""
    kind = {"skill": "skill", "skill(hold)": "skill", "burst": "burst"}.get(action, "auto")
    s = unit.skills.get(kind)
    if not s:
        return [], 0.0
    params = s.params(unit.level_of(kind))
    rows = [r for r in s.rows if r.kind == "damage" and r.usable()]
    if kind != "auto":
        if not rows:
            return [], 0.0
        r = max(rows, key=lambda r: sum(r.multipliers(params).values()))
        return [Hit(kind, r.multipliers(params), kind, unit.element)], 0.0
    if action == "attack":
        rows = [r for r in rows if _attack_type("auto", r.label) == "normal"]
    elif action == "charge":
        # 弓的「瞄准射击 / 满蓄力瞄准射击」标签里没有「伤害」，分类成 other，这里补回来（取满蓄力那一行）
        aimed = [r for r in s.rows if "瞄准射击" in r.label and r.usable()]
        rows = aimed[-1:] if aimed else [r for r in rows if _attack_type("auto", r.label) == "charged"][:1]
    else:
        return [], 0.0
    hits = [Hit("auto", r.multipliers(params), _attack_type("auto", r.label),
                _element(unit, "auto", _attack_type("auto", r.label))) for r in rows]
    return hits, COMBO_TIME.get(unit.weapon_type, 2.5)


def action_hits(unit: Unit, cmd: str) -> list[Hit]:
    """一条 BetterGI 指令打出的伤害段（attack(秒) 已按一轮时长折成次数）。"""
    name, arg = parse_command(cmd)
    if name in NO_DAMAGE:
        return []
    key = f"{name}({arg})" if arg and name != "attack" else name
    actions = unit.rules.get("actions", {})
    spec = actions.get(key, actions.get(name))
    if spec is None:
        hits, combo = _default_hits(unit, key if key in ("skill(hold)",) else name)
    elif isinstance(spec, dict):  # attack: {time: 一轮秒数, hits: [...]}
        hits, combo = [h for x in spec.get("hits", []) if (h := _spec_hit(unit, x))], spec.get("time", 2.5)
    else:
        hits, combo = [h for x in spec if (h := _spec_hit(unit, x))], 0.0
    if name == "attack":
        seconds = float(arg) if arg and re.fullmatch(r"[\d.]+", arg) else 0.0
        times = seconds / combo if seconds and combo else 1 / max(1, len(hits))  # 不带秒数时只打一下
        hits = [Hit(h.kind, h.mults, h.attack, h.element, h.n * times, h.reaction, h.moonsign, h.lunar) for h in hits]
    return hits


def _talent_value(owner: Unit, e: Effect) -> float:
    if "param" in e.talent:  # 直接取第几个参数（GO 转换的效果，参数表那一行有几个参数或后缀认不出时）
        s = owner.skills.get(e.talent["kind"])
        params = s.params(owner.level_of(e.talent["kind"])) if s else []
        i = e.talent["param"] - 1
        return float(params[i]) if 0 <= i < len(params) else 0.0
    row = _row(owner, e.talent["kind"], e.talent["label"])
    if not row:
        return 0.0
    params = owner.skills[e.talent["kind"]].params(owner.level_of(e.talent["kind"]))
    mults = row.multipliers(params)
    # 「攻击力加成比例|{param4:P}」取比例；「防御力提升|{param2:I}」（五郎）这类只有固定值的取固定值
    return sum(v for k, v in mults.items() if k != "flat") or mults.get("flat", 0.0)


def burst_cost(unit: Unit) -> float:
    """元素爆发的能量（参数表「元素能量」那一行）。"""
    row = _row(unit, "burst", "元素能量")
    s = unit.skills.get("burst")
    return float(row.multipliers(s.params(1)).get("flat", 0.0)) if row and s else 0.0


def _effect_amount(e: Effect, owner: Unit, owner_panel: dict, self_panel: dict, receiver: Unit):
    """效果的数值：技能参数或固定值；有 from 时乘上来源属性（减 offset、不超过 cap）。

    from.stat 是 burst_cost 时取接收者自己的元素爆发能量（雷电将军 E）。
    """
    ratio = _talent_value(owner, e) if e.talent else e.value
    if e.conv:
        if e.conv["stat"] == "burst_cost":
            src = burst_cost(receiver)
        else:
            src = (owner_panel if e.conv.get("of", "self") == "owner" else self_panel).get(e.conv["stat"], 0.0)
        src = src - e.conv.get("offset", 0.0)
        src = np.maximum(src, 0.0)
        amount = e.conv.get("ratio", ratio) * src * e.conv.get("k", 1.0)  # k：额外系数（阿蕾奇诺按生命之契百分比）
        if "cap" in e.conv:
            amount = np.minimum(amount, e.conv["cap"])
        if "cap_base" in e.conv:
            amount = np.minimum(amount, e.conv["cap_base"] * self_panel.get(f"base_{e.stats[0]}", 0.0))
    else:
        amount = ratio
    return amount * e.uptime


def _receivers(e: Effect, owner: int, members: list[Member]) -> list[int]:
    idx = {"self": [owner], "team": range(len(members)), "others": [i for i in range(len(members)) if i != owner]}
    return [i for i in idx.get(e.target, []) if e.applies_to(members[i].unit.element, members[i].unit.weapon_type)]


def _add(d: dict, k: str, v) -> None:
    d[k] = d.get(k, 0.0) + v


def team_damage(members: list[Member], steps: list[Step], enemies: list[tuple[Enemy, float]] | None = None,
                transformative: list[dict] | None = None, scene_extra: dict | None = None,
                focus: int | None = None) -> TeamDamage:
    """一个循环的总伤害（期望值，单目标）和时长。enemies 为空时按 90 级、10% 抗性的木桩。

    scene_extra：关卡给全队的加成（地脉异常的元素伤害加成等）。
    focus：只算这个队员的伤害（配装搜索时其他人不变，省掉他们的伤害段），by_member 里其他人为 0。
    """
    enemies = enemies or [(Enemy(level=90), 1.0)]
    unmodeled, notes = [], []
    effects = [(i, e) for i, m in enumerate(members) for e in m.effects()]
    for i, m in enumerate(members):
        if not character_rules(m.name).get("effects") and not character_rules(m.name).get("actions"):
            unmodeled.append(f"{m.name}：没有效果表，只算技能倍率")
        if m.weapon and not known_weapon(m.weapon):
            unmodeled.append(f"{m.name}的{m.weapon}：武器特效没建模")
    for _, e in effects:
        if e.unmodeled:
            unmodeled.append(f"{e.source}：{e.unmodeled}")
    moonsign = [i for i, m in enumerate(members) if character_rules(m.name).get("moonsign")]
    team_reactions = {t.get("reaction") for t in transformative or []}
    live = [(i, e) for i, e in effects if not e.unmodeled and len(moonsign) >= e.moonsign
            and (not e.team_reaction or e.team_reaction in team_reactions)
            and not (e.no_team_reaction and e.no_team_reaction in team_reactions)]

    # 第一步：固定值增益 → 面板；第二步：转模和技能参数增益（按第一步的面板）
    flat: list[dict] = [dict(m.extra) for m in members]
    for k, v in (scene_extra or {}).items():
        for d in flat:
            _add(d, k, v)
    # 这一队的月反应、极星辉域（星超导）
    lunar_kind = team_lunar(members, transformative)
    field_shred = 0.0
    for t in transformative or []:
        if t.get("reaction") != "星超导":
            continue
        stacks, up = max(0, min(int(t.get("stacks", 12)), len(POLESTAR_MULT) - 1)), float(t.get("uptime", 1.0))
        for d in flat:
            for k in ("electro_dmg_", "cryo_dmg_"):
                _add(d, k, POLESTAR_DMG[stacks] * up)
            _add(d, "stellarconduct_mult_", POLESTAR_MULT[stacks] * up)
        field_shred += POLESTAR_PHYS_SHRED * up
        notes.append(f"极星辉域 {stacks} 层、覆盖率 {up:.0%}：冰 / 雷伤 +{POLESTAR_DMG[stacks]:.0%}、"
                     f"星超导系数 +{POLESTAR_MULT[stacks]:.0%}、物理抗性 -40%")
    infusion: dict[int, str] = {}
    hit_buffs: list[list[tuple[Effect, object]]] = [[] for _ in members]  # 加算伤害、只对某些攻击生效的增伤
    enemy_fx = []
    for owner, e in live:
        if e.target == "enemy":
            enemy_fx.append((owner, e))
            continue
        if e.conv or e.talent:
            continue
        for r in _receivers(e, owner, members):
            if "infusion" in e.stats:
                infusion.setdefault(r, e.element or members[owner].unit.element)
            elif e.only.get("attack") or e.only.get("hit_element") or "flat_dmg" in e.stats:
                hit_buffs[r].append((e, e.value * e.uptime))
            else:
                for s in e.stats:
                    _add(flat[r], s, e.value * e.uptime)
    panel0 = [m.unit.panel(flat[i]) for i, m in enumerate(members)]
    final_extra = [dict(f) for f in flat]
    for owner, e in live:
        if e.target == "enemy" or not (e.conv or e.talent):
            continue
        for r in _receivers(e, owner, members):
            amount = _effect_amount(e, members[owner].unit, panel0[owner], panel0[r], members[r].unit)
            if e.only.get("attack") or e.only.get("hit_element") or "flat_dmg" in e.stats:
                hit_buffs[r].append((e, amount))
            else:
                for s in e.stats:
                    _add(final_extra[r], s, amount)
    panels = [m.unit.panel(final_extra[i]) for i, m in enumerate(members)]
    if len(moonsign) >= 2:  # 月兆·满辉：非月兆角色 E / Q 后按自己的属性给全队月反应伤害加成（按手法折成时间平均）
        gleam = 0.0
        for i, w in gleam_holders(steps, members, moonsign):
            stat, rate = GLEAM_RATE[members[i].unit.element]
            gleam = gleam + w * np.minimum(panels[i].get(stat, 0.0) * rate, GLEAM_CAP)
        for p in panels:
            for r in LUNAR:
                _add(p, f"{SPECIAL[r].key}_dmg_", gleam)

    # 敌人：减抗（swirled 按队里能被扩散的元素）、减防
    team_elements = {m.unit.element for m in members}
    shred: dict[str, float] = {}
    def_red = 0.0
    if field_shred:
        shred["物理"] = shred.get("物理", 0.0) + field_shred
    for owner, e in enemy_fx:  # 申鹤 Q 这类减抗随天赋等级变化的用 talent 取参数表
        amount = (_effect_amount(e, members[owner].unit, panel0[owner], panel0[owner], members[owner].unit)
                  if e.talent or e.conv else e.value * e.uptime)
        if "def_red" in e.stats:
            def_red += amount
            continue
        targets = ({"火", "水", "草", "雷", "冰", "风", "岩", "物理"} if e.element == "all"
                   else {x for x in SWIRLABLE if x in team_elements} if e.element == "swirled" else {e.element})
        for t in targets:
            shred[t] = shred.get(t, 0.0) + amount
    foes = [(Enemy(level=en.level, resist={k: en.res(k) - shred.get(k, 0.0)
                                           for k in ("火", "水", "草", "雷", "冰", "风", "岩", "物理")},
                   def_reduction=en.def_reduction + def_red, def_ignore=en.def_ignore), w) for en, w in enemies]
    wsum = sum(w for _, w in foes)

    # 每一步的伤害段
    per_member: dict[str, object] = {m.name: 0.0 for m in members}
    counts: list[list[Hit]] = [[] for _ in members]
    for st in steps:
        if 0 <= st.slot < len(members):
            for c in st.do:
                counts[st.slot] += action_hits(members[st.slot].unit, c)
        for slot, n in st.procs.items():
            if 0 <= slot < len(members):
                procs = action_hits(members[slot].unit, "proc")
                if not procs:
                    unmodeled.append(f"{members[slot].name}：效果表没写协同攻击（actions.proc），手法里的 procs 没算")
                counts[slot] += [Hit(h.kind, h.mults, h.attack, h.element, h.n * n, h.reaction, h.moonsign, h.lunar)
                                 for h in procs]
    for i, m in enumerate(members):
        counts[i] = [h for h in counts[i] if h.moonsign <= len(moonsign) and (not h.lunar or h.lunar == lunar_kind)]
        if focus is not None and i != focus:
            continue
        p = panels[i]
        eligible: dict[str, float] = {}  # 加算伤害按 hits_cap 平摊到所有符合条件的段上
        for h in counts[i]:
            for e, _ in hit_buffs[i]:
                if not h.reaction and _hit_ok(e, h, infusion.get(i)):
                    eligible[e.id] = eligible.get(e.id, 0.0) + h.n
        total = 0.0
        for h in counts[i]:
            if h.reaction:  # 月反应 / 星烁的直伤
                r = lunar_kind if h.reaction == "月反应" else h.reaction
                if r not in SPECIAL:
                    unmodeled.append(f"{m.name}：{h.reaction}伤害认不出（这一队没有月反应），没算")
                    continue
                element = SPECIAL[r].element if h.reaction == "月反应" else h.element
                base = sum(v * p.get(k, 0.0) for k, v in h.mults.items())
                total = total + h.n * _special(m, r, p, foes, wsum, base, element, hit_buffs[i])
                continue
            element = infusion[i] if h.element == "物理" and i in infusion and h.attack in (
                "normal", "charged", "plunging") else h.element
            base = sum(v * p.get(k, 0.0) for k, v in h.mults.items())
            bonus = p.get(f"{ELEMENT_KEYS[element]}_dmg_", 0.0) + p.get(f"{h.attack}_dmg_", 0.0) + p.get("all_dmg_", 0.0)
            crit_rate, crit_dmg = p["critRate_"], p["critDMG_"]
            for e, amount in hit_buffs[i]:
                if not _hit_ok(e, h, infusion.get(i)):
                    continue
                share = min(1.0, e.hits_cap / eligible[e.id]) if e.hits_cap and eligible.get(e.id) else 1.0
                if "flat_dmg" in e.stats:
                    base = base + amount * share
                elif "critRate_" in e.stats:
                    crit_rate = crit_rate + amount * share
                elif "critDMG_" in e.stats:
                    crit_dmg = crit_dmg + amount * share
                else:  # 只对某些攻击生效的增伤：列了几个 key 也只加一次
                    bonus = bonus + amount * share
            total = total + h.n * _expected(m, h, element, base, bonus, crit_rate, crit_dmg, p, foes, wsum)
        per_member[m.name] = total

    for t in transformative or []:
        r, by = t["reaction"], t.get("by", 0)
        if r in SPECIAL:
            _special_reaction(t, members, panels, foes, wsum, moonsign, per_member, unmodeled, notes, focus)
            continue
        if r not in TRANSFORMATIVE:
            unmodeled.append(f"{r}：反应伤害没实现（资料不全），没算进 DPS")
            continue
        if not 0 <= by < len(members) or (focus is not None and by != focus):
            continue
        m, p = members[by], panels[by]
        bonus = p.get(f"{REACTION_KEYS.get(r, r)}_dmg_", 0.0)
        dmg = sum(w * transformative_damage(r, m.unit.level, p.get("eleMas", 0.0), foe, t.get("element", ""), bonus)
                  for foe, w in foes) / wsum
        per_member[m.name] = per_member[m.name] + t.get("count", 1) * dmg
    total = sum(per_member.values())
    duration = sum(s.time for s in steps)
    return TeamDamage(total=total, duration=duration, by_member=per_member, unmodeled=unmodeled, notes=notes)


def gleam_holders(steps: list[Step], members: list[Member], moonsign: list[int]) -> list[tuple[int, float]]:
    """满辉加成在一轮里由谁给、各占多少时间（gcsim pkg/simulation/setup.go setupAscendantGleam，a284a499b336）：
    非月兆角色施放 E / Q 时，全队获得 20 秒的月反应加成，数值按**最后一个**施放的非月兆角色的属性（每秒刷新）；
    月兆角色施放不改变它。手法按循环处理：每个施放者从自己那一步开始、到下一个非月兆角色施放为止，至多 20 秒。
    返回 [(队员下标, 占一轮时间的比例)]；一轮里没有非月兆角色放 E / Q 时为空（没有满辉加成）。"""
    t, casts = 0.0, []
    for st in steps:
        if (0 <= st.slot < len(members) and st.slot not in moonsign and members[st.slot].unit.element in GLEAM_RATE
                and any(parse_command(c)[0] in ("skill", "burst") for c in st.do)):
            casts.append((t, st.slot))
        t += st.time
    if not casts or t <= 0:
        return []
    out = []
    for k, (t0, i) in enumerate(casts):
        t1 = casts[k + 1][0] if k + 1 < len(casts) else casts[0][0] + t
        out.append((i, min(t1 - t0, GLEAM_SECONDS) / t))
    return out


def team_lunar(members: list[Member], transformative: list[dict] | None) -> str:
    """这一队的月反应：原型 transformative 里写了的优先，否则按队伍元素（水雷 → 月感电，水草 → 月绽放，水岩 → 月结晶）。"""
    for t in transformative or []:
        if t.get("reaction") in LUNAR:
            return t["reaction"]
    elements = {m.unit.element for m in members}
    return next((r for r, need in LUNAR_BY_ELEMENTS if need <= elements), "")


def _special(m: Member, r: str, p: dict, foes, wsum: float, base=None, element: str = "",
             hit_buffs: list | None = None):
    """月反应 / 星烁一段伤害的期望（按敌人加权平均）。base 为 None 时是反应本身（等级系数）。
    暴击：角色暴击 + 该反应的暴击加成 + 只对某元素生效的暴击加成（哥伦比娅 6 命的水 / 雷 / 草 / 岩暴伤）。"""
    k = SPECIAL[r].key
    element = element or SPECIAL[r].element
    crit_rate = p["critRate_"] + p.get(f"{k}_critRate_", 0.0)
    crit_dmg = p["critDMG_"] + p.get(f"{k}_critDMG_", 0.0)
    if r == "星超导" and element == "雷":
        crit_dmg = crit_dmg + p.get("stellarconduct_electro_critDMG_", 0.0)
    for e, amount in hit_buffs or []:
        if e.only.get("attack") or element not in e.only.get("hit_element", ()):
            continue
        if "critRate_" in e.stats:
            crit_rate = crit_rate + amount
        elif "critDMG_" in e.stats:
            crit_dmg = crit_dmg + amount
    flat = p.get(f"{k}_dmgInc", 0.0) + p.get(f"{k}_{'reaction' if base is None else 'direct'}DmgInc", 0.0)
    return sum(w * special_damage(r, foe, p.get("eleMas", 0.0), base, m.unit.level, element,
                                  p.get(f"{k}_dmg_", 0.0), p.get(f"{k}_baseDmg_", 0.0), flat, crit_rate, crit_dmg,
                                  p.get(f"{k}_specialDmg_", 0.0), p.get(f"{k}_mult_", 0.0))
               for foe, w in foes) / wsum


def _special_reaction(t: dict, members: list[Member], panels: list[dict], foes, wsum: float, moonsign: list[int],
                      per_member: dict, unmodeled: list[str], notes: list[str], focus: int | None) -> None:
    """原型 transformative 里的月反应 / 星烁反应本身：月感电 / 月结晶按贡献者折算，星扩散按触发者算，
    星超导（极星辉域，已经加到面板）、月绽放（只产生草露，伤害在角色的直伤里）没有反应伤害。"""
    r = t["reaction"]
    sp = SPECIAL[r]
    if sp.lunar and not moonsign:
        unmodeled.append(f"{r}：队里没有月兆角色，不会触发{r}，没算")
        return
    if not sp.reaction:
        return
    by = t.get("by")
    if r in CONTRIBUTORS:
        who = ([by] if isinstance(by, int) else list(by)) if by is not None else [
            i for i, m in enumerate(members) if m.unit.element in CONTRIBUTORS[r]]
    else:
        who = [by if isinstance(by, int) else (by or [0])[0]]
    who = [i for i in who if 0 <= i < len(members)]
    if not who:
        unmodeled.append(f"{r}：队里没有能参与反应的角色，没算")
        return
    parts = [_special(members[i], r, panels[i], foes, wsum) for i in who]
    # 额外一次的概率（哥伦比娅天赋 2：雷暴云 33% 概率多一次雷击、月笼 33% 概率多攻击一次），取队里最高的
    extra = max(float(np.max(p.get(f"{sp.key}_extra_", 0.0))) for p in panels)
    if r in CONTRIBUTORS:
        _, shares = contributor_total(parts)
        hits = t.get("hits", 3 if r == "月结晶" else 1)  # 月结晶：每次月笼共鸣打 3 下
    else:
        shares, hits = parts, 1
    for i, share in zip(who, shares):
        if focus is None or i == focus:
            per_member[members[i].name] = per_member[members[i].name] + t.get("count", 1) * (1 + extra) * hits * share
    if r in CONTRIBUTORS and len(who) > 1:
        notes.append(f"{r}按 {len(who)} 个贡献者折算（0.6 / 0.3 / 0.05 / 0.05）")


def _hit_ok(e: Effect, h: Hit, infused: str | None) -> bool:
    element = infused if h.element == "物理" and infused and h.attack in ("normal", "charged", "plunging") else h.element
    return ((not e.only.get("attack") or h.attack in e.only["attack"])
            and (not e.only.get("hit_element") or element in e.only["hit_element"]))


def _expected(m: Member, h: Hit, element: str, base, bonus, crit_rate, crit_dmg, p: dict, foes, wsum: float):
    """一段伤害按反应占比折成期望，再对敌人加权平均。"""
    em = p.get("eleMas", 0.0)
    parts = [(1.0, "")]
    for r, share in m.reactions.items():
        amp = (r, element) in AMPLIFYING
        add = r in ADDITIVE and ADDITIVE[r][0] == element
        if amp or add:
            parts.append((share, r))
            parts[0] = (parts[0][0] - share, "")
    out = 0.0
    for share, r in parts:
        if share <= 0:
            continue
        rb = p.get(f"{REACTION_KEYS.get(r, '')}_dmg_", 0.0) if r else 0.0
        out = out + share * sum(w * hit_damage(base, bonus, crit_rate, crit_dmg, m.unit.level, foe, element, r, em, rb)
                                for foe, w in foes) / wsum
    return out
