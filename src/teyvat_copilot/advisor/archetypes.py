"""队伍原型库（设计文档 4.2、4.4、4.5）：data/rules/archetypes/*.yaml。

每个原型写：槽位（具体角色或「任意 X 元素 + 定位」的条件）、核心反应、手法规格（出招顺序 + 每步耗时）、来源链接。
手法规格既给 calc/rotation.py 算循环伤害，也直接导出成 BetterGI 脚本，保证「算的」和「导出的」是同一个循环。

槽位条件（都写时要同时满足）：
- any_of：角色名列表，按偏好排序；
- element：元素列表；tags：治疗 / 护盾（档案里的 roles，满足其一即可）；weapon：武器类型列表；
- role：这个槽位在队伍里的作用（主C / 副C / 加攻 / 加伤 / 减抗 / 挂元素 / 治疗 / 护盾）；主C / 副C 以槽位为准，
  辅助位以角色效果表的 role 为准（见 Archetype.role_of）；
- reactions：这个槽位的伤害里走增幅 / 激化反应的占比，比如 {蒸发: 0.5}；
- needs：这个槽位对练度的要求，列表，每项 {who?: 角色名, cons?: 命座, er?: 充能, below_cons?: 命座, note: 说明}。
  who 不写时对槽位里的任何人生效；below_cons 表示只在命座低于它时才要求（魈 1 命前要堆充能）。
  不满足时写进队伍的「基于你的练度」（TeamPlan.fit），并降低可信度，不改 DPS。
护盾 / 治疗槽位不收等级低于 SURVIVAL_MIN_LEVEL 的角色（20 级的护盾扛不住深渊，DPS 估算又看不出生存）。

手法的每一步可以写 when：{min_cons, max_cons, with_set, without_set}，按这一步角色的命座和当前 4 件套取舍，
同一个原型就能写「0 命 / 1 命」两套手法（胡桃 0 命 9AZJ、1 命 10AAZS；追忆套不放大招，见 BWIKI 胡桃攻略）。
rotation_for() 按队伍的实际练度挑出要用的步骤，算伤害、导出 BetterGI 都用挑出来的这份。
找不到原型的队伍用 fallback() 的通用模板兜底（可信度低，结果里注明）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import cache
from itertools import product

import yaml

from ..bettergi.combat_script import validate_command
from ..calc.effects import RULES_DIR, character_rules
from ..calc.rotation import Step
from .profile import Profile

ARCHETYPE_DIR = RULES_DIR / "archetypes"
DAMAGE_ROLES = ("主C", "副C")
SURVIVAL_ROLES = ("护盾", "治疗")
PER_SLOT = 3  # 条件槽位每个位置最多试几个候选（按练度）
SURVIVAL_MIN_LEVEL = 60  # 护盾 / 治疗槽位的最低角色等级
WHEN_KEYS = {"min_cons", "max_cons", "with_set", "without_set"}
NEED_KEYS = {"who", "cons", "er", "below_cons", "note"}


@dataclass
class Slot:
    any_of: list[str] = field(default_factory=list)
    element: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    weapon: list[str] = field(default_factory=list)
    role: str = ""
    reactions: dict[str, float] = field(default_factory=dict)
    needs: list[dict] = field(default_factory=list)

    @property
    def survival(self) -> bool:
        return self.role in SURVIVAL_ROLES or any(t in SURVIVAL_ROLES for t in self.tags)

    def accepts(self, p: Profile, strict: bool = True) -> bool:
        """strict：自动选人时生存位不收低等级角色；用户指定的队伍照样匹配，只在练度说明里提醒。"""
        return ((not self.any_of or p.name in self.any_of)
                and (not self.element or p.element in self.element)
                and (not self.tags or any(t in p.roles for t in self.tags))
                and (not self.weapon or p.weapon_type in self.weapon)
                and not (strict and self.survival and p.level < SURVIVAL_MIN_LEVEL))

    def describe(self) -> str:
        if self.any_of:
            return "/".join(self.any_of)
        cond = "/".join(self.element) + ("元素" if self.element else "任意")
        return cond + (f"（{'/'.join(self.tags)}）" if self.tags else "") + (self.role or "")


@dataclass
class Archetype:
    id: str
    name: str
    slots: list[Slot]
    rotation: list[Step]
    reactions: list[str] = field(default_factory=list)
    transformative: list[dict] = field(default_factory=list)
    note: str = ""
    sources: list[str] = field(default_factory=list)
    fallback: bool = False

    def role_of(self, i: int, name: str) -> str:
        """槽位写了主C / 副C 就按槽位（同一个角色在不同队里可以是主 C 或副 C）；辅助位优先用角色自己的作用
        （「万叶 / 班尼特」共用一个槽位时，班尼特仍是加攻）。"""
        slot, own = self.slots[i].role, character_rules(name).get("role", "")
        if slot in DAMAGE_ROLES or (own in DAMAGE_ROLES and slot):  # 输出型角色坐辅助位（纯冰里的重云）按槽位
            return slot
        return own or slot or "辅助"

    def rotation_for(self, team: tuple[Profile, ...]) -> tuple[list[Step], list[str]]:
        """按队伍的实际命座 / 4 件套挑出手法步骤；返回 (步骤, 说明)。
        说明写带条件、被选中的步骤（「胡桃 0 命：…」），以及因为套装省掉的步骤（命座不够省掉的另一套手法不写）。"""
        steps, notes = [], []
        for st in self.rotation:
            if not st.when:
                steps.append(st)
                continue
            p = team[st.slot]
            what = st.note or "、".join(st.do)
            if step_applies(st.when, p):
                steps.append(st)
                if set(st.when) - {"without_set"}:  # 只写了 without_set 的是默认情况（没穿那套就照常放），不用说明
                    notes.append(f"{p.name}{when_text(st.when, p)}：{what}")
            elif st.when.get("without_set") or st.when.get("with_set"):
                four = {n for n, c in p.sets.items() if c >= 4}
                hit = four & set(st.when.get("without_set", []))
                why = f"穿着{'/'.join(sorted(hit))} 4 件" if hit else f"没穿{'/'.join(st.when.get('with_set', []))} 4 件"
                notes.append(f"{p.name}{why}：手法里省掉「{what}」")
        return steps, list(dict.fromkeys(notes))

    def unmet(self, team: tuple[Profile, ...]) -> list[str]:
        """槽位 needs 里这支队伍没达到的命座要求（充能要求按面板另算，见 needs_er）。"""
        out = []
        for slot, p in zip(self.slots, team):
            for n in slot.needs:
                if n.get("who", p.name) != p.name or "cons" not in n or p.constellation >= n["cons"]:
                    continue
                out.append(f"{p.name} {p.constellation} 命（这个队要 {n['cons']} 命）：{n['note']}")
        return out

    def needs_er(self, i: int, p: Profile) -> tuple[float, str] | None:
        """槽位 needs 里给这个角色写的充能要求 (充能, 说明)；命座够了不用堆充能的（below_cons）返回 (0, 说明)；
        没写返回 None（调用方再用攻略的通用值）。"""
        for n in self.slots[i].needs:
            if "er" in n and n.get("who", p.name) == p.name:
                return (float(n["er"]) if p.constellation < n.get("below_cons", 99) else 0.0), n["note"]
        return None

    def survival_role(self, i: int, p: Profile) -> str:
        """这个位置是不是生存位（护盾 / 治疗）：原型看槽位；通用模板没有槽位定位，非输出位按档案里的治疗 / 护盾。"""
        slot = self.slots[i]
        if slot.survival:
            return slot.role if slot.role in SURVIVAL_ROLES else next(t for t in slot.tags if t in SURVIVAL_ROLES)
        if self.fallback and slot.role not in DAMAGE_ROLES:
            return next((r for r in p.roles if r in SURVIVAL_ROLES), "")
        return ""


def step_applies(when: dict, p: Profile) -> bool:
    four = {n for n, c in p.sets.items() if c >= 4}
    return (when.get("min_cons", 0) <= p.constellation <= when.get("max_cons", 6)
            and (not when.get("with_set") or bool(four & set(when["with_set"])))
            and not four & set(when.get("without_set", [])))


def when_text(when: dict, p: Profile) -> str:
    out = f" {p.constellation} 命" if "min_cons" in when or "max_cons" in when else ""
    if when.get("with_set"):
        out += f"（{'/'.join(when['with_set'])} 4 件）"
    if when.get("without_set"):
        out += f"（没穿{'/'.join(when['without_set'])} 4 件）"
    return out


def _archetype(raw: dict) -> Archetype:
    slots = [Slot(**s) for s in raw["slots"]]
    steps = [Step(slot=s["slot"], do=[str(c) for c in s["do"]], time=float(s.get("time", 0)), note=s.get("note", ""),
                  procs={int(k): float(v) for k, v in (s.get("procs") or {}).items()}, when=s.get("when") or {})
             for s in raw["rotation"]]
    return Archetype(id=raw["id"], name=raw["name"], slots=slots, rotation=steps, reactions=raw.get("reactions", []),
                     transformative=raw.get("transformative", []), note=raw.get("note", ""),
                     sources=raw.get("sources", []))


@cache
def load_archetypes() -> tuple[Archetype, ...]:
    return tuple(_archetype(yaml.safe_load(f.read_text(encoding="utf-8")))
                 for f in sorted(ARCHETYPE_DIR.glob("*.yaml")))


def check_archetype(a: Archetype) -> list[str]:
    """原型自身的一致性：槽位编号、BetterGI 指令、反应名。tests/test_archetypes.py 对全部原型跑一遍。"""
    errors = []
    if len(a.slots) != 4:
        errors.append(f"{a.id}：槽位数 {len(a.slots)}，应为 4")
    for s in a.rotation:
        if not 0 <= s.slot < len(a.slots):
            errors.append(f"{a.id}：手法里的槽位 {s.slot} 不存在")
        if s.time <= 0:
            errors.append(f"{a.id}：手法第 {a.rotation.index(s) + 1} 步没写耗时")
        for c in s.do:
            try:
                validate_command(c)
            except ValueError as e:
                errors.append(f"{a.id}：{e}")
        if bad := set(s.when) - WHEN_KEYS:
            errors.append(f"{a.id}：手法第 {a.rotation.index(s) + 1} 步的 when 有不认识的条件 {sorted(bad)}")
    for i, slot in enumerate(a.slots):
        for n in slot.needs:
            if bad := set(n) - NEED_KEYS:
                errors.append(f"{a.id}：槽位 {i} 的 needs 有不认识的字段 {sorted(bad)}")
            if not ("cons" in n or "er" in n) or not n.get("note"):
                errors.append(f"{a.id}：槽位 {i} 的 needs 要写 cons 或 er，并写 note")
            if n.get("who") and slot.any_of and n["who"] not in slot.any_of:
                errors.append(f"{a.id}：槽位 {i} 的 needs.who「{n['who']}」不在 any_of 里")
    for t in a.transformative:
        if not 0 <= t.get("by", 0) < len(a.slots):
            errors.append(f"{a.id}：剧变反应的触发槽位 {t.get('by')} 不存在")
    if not a.sources:
        errors.append(f"{a.id}：没写来源")
    return errors


def match(a: Archetype, pool: list[Profile], per_slot: int = PER_SLOT, strict: bool = True) -> list[tuple[Profile, ...]]:
    """用账号角色池填原型的槽位：具体角色的槽位按 any_of 的顺序取，条件槽位按练度取前 per_slot 个；角色不重复。
    strict 见 Slot.accepts。"""
    options = []
    for s in a.slots:
        cands = [p for p in pool if s.accepts(p, strict)]
        if s.any_of:
            cands.sort(key=lambda p: s.any_of.index(p.name))
        else:
            cands.sort(key=lambda p: -p.strength)
        if not cands:
            return []
        options.append(cands[:per_slot])
    out, seen = [], set()
    for combo in product(*options):
        names = frozenset(p.name for p in combo)
        if len(names) == len(combo) and names not in seen:
            seen.add(names)
            out.append(combo)
    return out


def fallback(team: tuple[Profile, ...], carry: Profile) -> Archetype:
    """通用模板：生存位 E → 其他辅助 E/Q → 生存位 Q → 主 C 输出。不是角色专属手法，只在找不到原型时用。"""
    order = sorted(range(len(team)), key=lambda i: (team[i] is carry, not team[i].roles))
    slots, steps = [], []
    for i in range(len(team)):
        p = team[i]
        slots.append(Slot(any_of=[p.name], role="主C" if p is carry else ""))
    survival = [i for i in order if team[i].roles and team[i] is not carry]
    others = [i for i in order if team[i] is not carry and i not in survival]
    steps += [Step(i, ["skill"], 1.0, "生存位先挂盾 / 治疗") for i in survival]
    steps += [Step(i, ["skill", "burst"], 2.5, "辅助挂元素、开增益") for i in others]
    steps += [Step(i, ["burst"], 1.5) for i in survival]
    ci = team.index(carry)
    steps.append(Step(ci, ["skill", "burst", "attack(6)"], 9.0, "主 C 输出"))
    return Archetype(id="fallback", name="通用模板", slots=slots, rotation=steps, fallback=True,
                     note="通用模板：生存位 → 辅助 E/Q → 主 C，不是角色专属手法")
