"""圣遗物评分和角色养成评分（docs/BUILD_TARGETS.md）。

- targets.py：每个角色的培养方向（data/rules/builds/<GOOD key>.yaml）的模型和加载；
- extract.py：从 BWIKI 攻略「配装推荐」「阵容搭配」和 Snap.Metadata 生成培养方向（开发时运行，产物进 git）；
- check.py：培养方向的校验（角色、套装、武器、词条名都要在元数据里，权重 0~1，必填字段齐全）；
- score.py：单件圣遗物对某个角色的评分、背包「最适合谁」、角色养成评分。
"""
