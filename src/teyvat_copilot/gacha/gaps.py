"""账号缺口：本地规则，输入角色档案（advisor/profile.py 的 build_profiles），同样的输入永远给同样的结果。

规则（阈值都在下面的常量里）：
- G1 元素主 C：某个元素没有「练好的主 C」（主 C 倾向 carry ≥ 0.5 且练度 ≥ 70），中；
  风、岩的角色多数当辅助用，这两个元素缺主 C 记低；一个练好的主 C 都没有时全部升为高。
- G2 生存位：没有练好（练度 ≥ 60）的治疗或护盾角色，高；
  只缺其中一种时记「缺治疗」或「缺护盾」，低。治疗/护盾按技能文本推断，见 profile.infer_roles。
- G3 万金油辅助：没有练好的风元素角色（聚怪、扩散减抗，几乎什么队都能带），中；
  没有练好的岩元素角色（护盾、岩共鸣），低。
- G4 四星辅助命座：常用四星辅助没拥有或命座没到门槛，低。门槛是社区常见说法，改 FOUR_STAR_SUPPORTS 即可。

传了全服统计（community/homa.py 的 Usage）时，在涉及具体角色的缺口（G4）后面标注这个角色的全服使用率，
只是标注，不改判定和严重程度。

主 C 倾向是从配装推断的（伤害杯、双暴头、普攻天赋），没配装的角色会被当成辅助，结论要结合实际看。
"""

from __future__ import annotations

from pydantic import BaseModel

from ..advisor.profile import Profile

ELEMENTS = ["火", "水", "草", "雷", "冰", "风", "岩"]
CARRY_MIN = 0.5  # 主 C 倾向
CARRY_STRENGTH = 70  # 主 C 练度
SUPPORT_STRENGTH = 60  # 辅助/生存位练度

# 四星辅助：名字 → (建议命座, 理由)
FOUR_STAR_SUPPORTS = {
    "班尼特": (1, "1 命去掉攻击力加成的生命值限制"),
    "行秋": (6, "2 命延长雨帘剑并降低水抗，6 命回复元素能量，一般建议满命"),
    "香菱": (4, "4 命延长旋火轮持续时间"),
    "菲谢尔": (6, "6 命奥兹协同攻击"),
    "砂糖": (6, "6 命提供对应元素伤害加成"),
    "九条裟罗": (6, "6 命提高雷元素角色暴击伤害"),
}

SEVERITY_ORDER = {"高": 0, "中": 1, "低": 2}


class Gap(BaseModel):
    rule: str  # G1~G4
    kind: str  # 主C / 生存 / 治疗 / 护盾 / 万金油 / 四星命座
    target: str  # 元素、角色名或职能
    severity: str  # 高 / 中 / 低
    reason: str

    def text(self) -> str:
        return f"[{self.severity}] {self.reason}"


def is_built_carry(p: Profile) -> bool:
    return p.carry >= CARRY_MIN and p.strength >= CARRY_STRENGTH


def find_gaps(profiles: dict[str, Profile], usage=None) -> list[Gap]:
    gaps: list[Gap] = []
    built = [p for p in profiles.values() if p.strength >= SUPPORT_STRENGTH]
    carries = [p for p in profiles.values() if is_built_carry(p)]

    # G1 元素主 C
    carry_els = {p.element for p in carries}
    for el in ELEMENTS:
        if el not in carry_els:
            severity = "高" if not carries else "低" if el in ("风", "岩") else "中"
            gaps.append(Gap(rule="G1", kind="主C", target=el, severity=severity,
                            reason=f"没有练好的{el}元素主 C（主 C 倾向 ≥ {CARRY_MIN} 且练度 ≥ {CARRY_STRENGTH}）"
                                   + ("" if carries else "，账号里一个练好的主 C 都没有")))

    # G2 生存位
    healer = [p.name for p in built if "治疗" in p.roles]
    shield = [p.name for p in built if "护盾" in p.roles]
    if not healer and not shield:
        gaps.append(Gap(rule="G2", kind="生存", target="治疗/护盾", severity="高",
                        reason=f"没有练好（练度 ≥ {SUPPORT_STRENGTH}）的治疗或护盾角色，深渊和剧诗容错很低"))
    elif not healer:
        gaps.append(Gap(rule="G2", kind="治疗", target="治疗", severity="低",
                        reason=f"有护盾（{'、'.join(shield)}）但没有练好的治疗角色"))
    elif not shield:
        gaps.append(Gap(rule="G2", kind="护盾", target="护盾", severity="低",
                        reason=f"有治疗（{'、'.join(healer)}）但没有练好的护盾角色"))

    # G3 万金油辅助
    built_els = {p.element for p in built}
    if "风" not in built_els:
        gaps.append(Gap(rule="G3", kind="万金油", target="风", severity="中",
                        reason="没有练好的风元素角色：聚怪、扩散减抗，几乎什么队都能带"))
    if "岩" not in built_els:
        gaps.append(Gap(rule="G3", kind="万金油", target="岩", severity="低",
                        reason="没有练好的岩元素角色：护盾、岩共鸣，可以作为生存位"))

    # G4 四星辅助命座
    for name, (want, why) in FOUR_STAR_SUPPORTS.items():
        p = profiles.get(name)
        if p is None:
            gaps.append(Gap(rule="G4", kind="四星命座", target=name, severity="低", reason=f"没有{name}（{why}）"))
        elif p.constellation < want:
            gaps.append(Gap(rule="G4", kind="四星命座", target=name, severity="低",
                            reason=f"{name} {p.constellation} 命，建议 {want} 命（{why}）"))
    if usage is not None:
        for g in gaps:
            if g.rule == "G4" and (note := usage.note(g.target)):
                g.reason += f"；{note}"
    return sorted(gaps, key=lambda g: SEVERITY_ORDER[g.severity])


def fills(gap: Gap, name: str, element: str, roles: list[str]) -> bool:
    """一个新角色能不能补上这个缺口。元数据里没有角色定位，主 C 只能按元素判断，带治疗/护盾的不算主 C。"""
    if gap.kind == "主C":
        return element == gap.target and not roles
    if gap.kind == "生存":
        return bool(roles)
    if gap.kind in ("治疗", "护盾"):
        return gap.kind in roles
    if gap.kind == "万金油":
        return element == gap.target
    return gap.kind == "四星命座" and name == gap.target
