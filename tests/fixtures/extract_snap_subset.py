"""从 Snap.Metadata（MIT，https://github.com/SnapHutaoRemasteringProject/Snap.Metadata）抽取测试用的子集 snap_subset.json。

用法：python tests/fixtures/extract_snap_subset.py <Snap.Metadata/Genshin/CHS 目录>
只保留测试要用的角色、武器和字段：角色的基础值 / 成长曲线 / 技能参数表和描述 / 固有天赋和命座描述，
武器的成长和特效文本（Affix），常用等级的成长曲线，全部主副词条档位和套装描述。
"""

import json
import sys
from pathlib import Path

AVATARS = ["胡桃", "雷电将军", "甘雨", "纳西妲", "香菱", "班尼特", "行秋", "钟离", "魈", "重云", "枫原万叶"]
WEAPONS = ["西风长枪", "「渔获」", "护摩之杖", "天空之脊", "薙草之稻光", "千夜浮梦", "阿莫斯之弓", "西风剑", "祭礼剑",
           "决斗之枪", "螭骨剑", "苍古自由之誓", "黑缨枪"]
LEVELS = [1, 20, 40, 50, 60, 70, 80, 90]
OUT = Path(__file__).parent / "snap_subset.json"


def skill(s: dict) -> dict:
    return {k: s[k] for k in ("Id", "Name", "Description", "Proud") if k in s}


def avatar(a: dict) -> dict:
    sd = a["SkillDepot"]
    return {"Id": a["Id"], "Name": a["Name"], "Quality": a["Quality"], "Weapon": a["Weapon"], "BaseValue": a["BaseValue"],
            "GrowCurves": a["GrowCurves"], "PromoteId": a["PromoteId"],
            "FetterInfo": {"VisionBefore": a["FetterInfo"]["VisionBefore"]},
            "SkillDepot": {"Skills": [skill(s) for s in sd["Skills"][:2]], "EnergySkill": skill(sd["EnergySkill"]),
                           "Inherents": [{"Name": t["Name"], "Description": t["Description"]} for t in sd["Inherents"]],
                           "Talents": [{k: t[k] for k in ("Name", "Description", "ExtraLevel") if k in t}
                                       for t in sd["Talents"]]}}


def main(root: Path) -> None:
    load = lambda name: json.loads((root / f"{name}.json").read_text(encoding="utf-8"))  # noqa: E731
    avatars = {}
    for f in (root / "Avatar").glob("*.json"):
        a = json.loads(f.read_text(encoding="utf-8"))
        if a["Name"] in AVATARS:
            avatars[f.stem] = avatar(a)
    weapons = [{k: w[k] for k in ("Id", "Name", "RankLevel", "WeaponType", "PromoteId", "GrowCurves", "Affix") if k in w}
               for w in load("Weapon") if w["Name"] in WEAPONS]
    promote_a = {a["PromoteId"] for a in avatars.values()}
    promote_w = {w["PromoteId"] for w in weapons}
    data = {
        "_source": "Snap.Metadata Genshin/CHS（MIT，https://github.com/SnapHutaoRemasteringProject/Snap.Metadata），"
                   "tests/fixtures/extract_snap_subset.py 抽取的子集",
        "Avatar": dict(sorted(avatars.items())),
        "AvatarCurve": [r for r in load("AvatarCurve") if r["Level"] in LEVELS],
        "AvatarPromote": [r for r in load("AvatarPromote") if r["Id"] in promote_a],
        "Weapon": weapons,
        "WeaponCurve": [r for r in load("WeaponCurve") if r["Level"] in LEVELS],
        "WeaponPromote": [r for r in load("WeaponPromote") if r["Id"] in promote_w],
        "ReliquaryMainAffixLevel": load("ReliquaryMainAffixLevel"),
        "ReliquarySubAffix": load("ReliquarySubAffix"),
        "ReliquarySet": [{k: s[k] for k in ("SetId", "Name", "NeedNumber", "Descriptions")} for s in load("ReliquarySet")],
        "ReliquaryAffixWeight": [],
    }
    OUT.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"{OUT}：{len(avatars)} 个角色、{len(weapons)} 把武器，{OUT.stat().st_size // 1024} KB")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
