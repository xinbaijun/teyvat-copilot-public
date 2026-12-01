"""伤害计算（设计见 docs/LOCAL_ADVISOR_DESIGN.md 第 4 节）。纯函数，不依赖 advisor。

- stats.py：面板（基础值 × 成长曲线 + 突破 + 武器 + 圣遗物主副词条 + 静态 2 件套）
- talents.py：从 Proud.Descriptions / Parameters 解析技能倍率和缩放属性
- formula.py：伤害公式（增伤、暴击、防御区、抗性区、增幅 / 剧变 / 激化反应）
- effects.py：data/rules/ 下的规则表（2 件套、角色 / 武器 / 4 件套效果）；check_effects.py 把效果表数值和元数据文本比对
- damage.py：把以上组装成一个角色的「代表伤害」，给练度分和配装搜索用
- rotation.py：按原型的手法规格叠加队伍增益，算一个循环的总伤害和 DPS（配队和配装共用）

数值都来自 Snap.Metadata（经 game/metadata.py 的 Metadata）；元数据里没有的（反应等级系数、套装效果）在 data/rules/。
"""
