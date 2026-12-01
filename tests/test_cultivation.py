import json
from collections import Counter
import sys

import pytest
from test_store import login

from teyvat_copilot import cli
from teyvat_copilot.cultivation import calc, stats
from teyvat_copilot.cultivation.plan import Cultivation, Entry, Plan, PlanError, parse_have
from teyvat_copilot.game import metadata
from teyvat_copilot.game.metadata import Metadata
from teyvat_copilot.models import Character, Inventory, Talent, Weapon

# 摘自真实元数据 Snap.Metadata Genshin/CHS/Material.json：(Id, Name, Rank, RankLevel, TypeDescription)
MATERIALS = [
    (202, "摩拉", 10, 3, "通用货币"),
    (100029, "霓裳花", 312, 0, "璃月区域特产"),
    (104001, "流浪者的经验", 100, 2, "角色经验素材"),
    (104002, "冒险家的经验", 100, 3, "角色经验素材"),
    (104003, "大英雄的经验", 100, 4, "角色经验素材"),
    (104011, "精锻用杂矿", 5, 1, "武器强化素材"),
    (104012, "精锻用良矿", 5, 2, "武器强化素材"),
    (104013, "精锻用魔矿", 5, 3, "武器强化素材"),
    (104300, "无主的命星", 12108, 5, "消耗品"),
    (104111, "燃愿玛瑙碎屑", 12102, 2, "角色突破素材"),
    (104112, "燃愿玛瑙断片", 12102, 3, "角色突破素材"),
    (104113, "燃愿玛瑙块", 12102, 4, "角色突破素材"),
    (104114, "燃愿玛瑙", 12102, 5, "角色突破素材"),
    (104313, "「勤劳」的教导", 13105, 2, "角色天赋素材"),
    (104314, "「勤劳」的指引", 13105, 3, "角色天赋素材"),
    (104315, "「勤劳」的哲学", 13105, 4, "角色天赋素材"),
    (104319, "智识之冕", 14101, 5, "角色天赋素材"),
    (112002, "史莱姆凝液", 10601, 1, "角色与武器培养素材"),
    (112003, "史莱姆清", 10601, 2, "角色与武器培养素材"),
    (112004, "史莱姆原浆", 10601, 3, "角色与武器培养素材"),
    (112020, "地脉的旧枝", 10107, 2, "角色与武器培养素材"),
    (112021, "地脉的枯叶", 10107, 3, "角色与武器培养素材"),
    (112022, "地脉的新芽", 10107, 4, "角色与武器培养素材"),
    (112038, "骗骗花蜜", 10613, 1, "角色与武器培养素材"),
    (112039, "微光花蜜", 10613, 2, "角色与武器培养素材"),
    (112040, "原素花蜜", 10613, 3, "角色与武器培养素材"),
    (113014, "魔王之刃·残片", 11101, 5, "角色培养素材"),
    (113016, "未熟之玉", 11101, 4, "角色培养素材"),
    (114021, "漆黑陨铁的一粒", 15106, 2, "武器突破素材"),
    (114022, "漆黑陨铁的一片", 15106, 3, "武器突破素材"),
    (114023, "漆黑陨铁的一角", 15106, 4, "武器突破素材"),
    (114024, "漆黑陨铁的一块", 15106, 5, "武器突破素材"),
]
EXP = {104001: 1000, 104002: 5000, 104003: 20000, 104011: 400, 104012: 2000, 104013: 10000}
MATERIAL = [{"Id": i, "Name": n, "Rank": r, "RankLevel": q, "TypeDescription": t,
             "Description": f"经验素材，含有{EXP[i]}点经验值。" if i in EXP else ""} for i, n, r, q, t in MATERIALS]
# 合成链：同一系列相邻品级 3 合 1（真实 Combine.json 的 RecipeType=1），再加一条元素转换（RecipeType=2）干扰
SERIES = [(104111, 104114), (104313, 104315), (112002, 112004), (112020, 112022), (112038, 112040), (114021, 114024)]
COMBINE = [{"RecipeType": 1, "Result": {"Id": i + 1, "Count": 1}, "Materials": [{"Id": i, "Count": 3}]}
           for lo, hi in SERIES for i in range(lo, hi)]
COMBINE.append({"RecipeType": 2, "Result": {"Id": 104112, "Count": 1},
                "Materials": [{"Id": 104122, "Count": 1}, {"Id": 104201, "Count": 3}]})
HUTAO = {"Id": 10000046, "Name": "胡桃", "Quality": 5, "Weapon": 13, "FetterInfo": {"VisionBefore": "火"},
         "SkillDepot": {"Skills": [], "EnergySkill": {}, "Inherents": []},
         "CultivationItems": [104114, 113016, 100029, 112040, 104315, 113014]}
XINGQIU = {**HUTAO, "Id": 10000025, "Name": "行秋", "Quality": 4, "Weapon": 1, "FetterInfo": {"VisionBefore": "水"}}
HOMA = {"Id": 13501, "Name": "护摩之杖", "RankLevel": 5, "WeaponType": 13, "CultivationItems": [114024, 112022, 112004]}
EN = {104003: "Hero's Wit", 104313: "Teachings of Diligence", 202: "Mora"}
DATA = {"Avatar": {"10000046": HUTAO, "10000025": XINGQIU}, "Material": MATERIAL, "Combine": COMBINE,
        "Weapon": [HOMA], "EN/Material": [{"Id": i, "Name": n} for i, n in EN.items()]}
DOMAINS = [
    {"name": "精通秘境：太山府 IV", "domainType": "UI_ABYSSUS_AVATAR_PROUD", "daysOfWeek": ["周三", "周六", "周日"],
     "rewardPreview": [{"name": "「勤劳」的教导"}, {"name": "「勤劳」的指引"}, {"name": "「勤劳」的哲学"}]},
    {"name": "炼武秘境：震雷连山密宫 IV", "domainType": "UI_ABYSSUS_WEAPON_PROMOTE", "daysOfWeek": ["周二", "周五", "周日"],
     "rewardPreview": [{"name": "漆黑陨铁的一粒"}]},
]


def meta() -> Metadata:
    return Metadata(loader=lambda name: DATA[name])


def names(cost) -> dict[str, int]:
    by_id = {m["Id"]: m["Name"] for m in MATERIAL}
    return {by_id[i]: n for i, n in cost.items()}


# ---------- 材料计算，和社区公认数值核对 ----------
# 对照值出处：米游社「养成计算器」/ 原神 Wiki（BWIKI「角色突破」「天赋」「武器突破」页、Fandom Character/Talent/
# Weapon Ascension 页）里的累计消耗，社区攻略常引用；复活版胡桃离线计算器（Service/Cultivation/Offline）同样的表。
# 摩拉的差异：游戏里经验摩拉按实际经验算，这里和胡桃一样按整本经验书算，会多几千。

def test_avatar_1_to_90_matches_wiki():
    # 5 星角色 1→90：经验 8,362,650（≈419 本大英雄的经验），突破摩拉 420,000；
    # 元素晶石 1/9/9/6、首领材料 46、区域特产 168、普通怪材料 18/30/36。
    assert calc.total_exp(calc.AVATAR_EXP, 1, 90) == 8_362_650
    cost = names(calc.avatar_cost(HUTAO, 1, 90, False, (1, 1, 1), (1, 1, 1), 20000))
    assert cost == {"大英雄的经验": 419, "摩拉": 419 * 4000 + 420_000,
                    "燃愿玛瑙碎屑": 1, "燃愿玛瑙断片": 9, "燃愿玛瑙块": 9, "燃愿玛瑙": 6,
                    "未熟之玉": 46, "霓裳花": 168, "骗骗花蜜": 18, "微光花蜜": 30, "原素花蜜": 36}


def test_talent_1_to_10_matches_wiki():
    # 单个天赋 1→10：教导 3、指引 21、哲学 38，普通怪材料 6/22/31，周本 6，智识之冕 1，摩拉 1,652,500
    cost = names(calc.avatar_cost(HUTAO, 90, 90, True, (1, 1, 1), (1, 10, 1), 20000))
    assert cost == {"摩拉": 1_652_500, "「勤劳」的教导": 3, "「勤劳」的指引": 21, "「勤劳」的哲学": 38,
                    "骗骗花蜜": 6, "微光花蜜": 22, "原素花蜜": 31, "魔王之刃·残片": 6, "智识之冕": 1}


def test_weapon_5star_1_to_90_matches_wiki():
    # 5 星武器 1→90：经验 9,064,450（≈907 个精锻用魔矿），突破摩拉 225,000；
    # 武器素材 5/14/14/6，精英怪材料 23/27/41，普通怪材料 15/23/27。
    assert calc.total_exp(calc.WEAPON_EXP[5], 1, 90) == 9_064_450
    cost = names(calc.weapon_cost(HOMA, 1, 90, False, 10000))
    assert cost == {"精锻用魔矿": 907, "摩拉": 907_000 + 225_000,
                    "漆黑陨铁的一粒": 5, "漆黑陨铁的一片": 14, "漆黑陨铁的一角": 14, "漆黑陨铁的一块": 6,
                    "地脉的旧枝": 23, "地脉的枯叶": 27, "地脉的新芽": 41,
                    "史莱姆凝液": 15, "史莱姆清": 23, "史莱姆原浆": 27}


def test_ascensions_boundaries():
    assert calc.ascensions(1, 90) == [0, 1, 2, 3, 4, 5]
    assert calc.ascensions(80, 90) == [5]
    assert calc.ascensions(80, 90, ascended=True) == []  # 80 级已突破，只差经验
    assert calc.ascensions(70, 80) == [4]  # 升到 80 不用做 80 级的突破
    assert calc.ascensions(1, 70, top=4) == [0, 1, 2, 3]  # 1、2 星武器只有 4 次突破
    assert calc.max_level(2, weapon=True) == 70 and calc.max_level(5, weapon=True) == 90 and calc.max_level(5) == 100
    assert calc.exp_value(MATERIAL[4]) == 20000


# ---------- 统计：缺口、合成、体力、今日可刷 ----------

def test_summarize_gaps_resin_and_today():
    plan = Plan(name="深渊", entries=[
        Entry(kind="avatar", name="胡桃", level_from=1, level_to=90, talents_to=(1, 10, 10)),
        Entry(kind="weapon", name="护摩之杖", level_from=1, level_to=90),
        Entry(kind="avatar", name="不存在", level_to=90)])
    have = {"大英雄的经验": 100, "冒险家的经验": 10, "「勤劳」的教导": 30, "摩拉": 500_000, "未熟之玉": 46}
    res = stats.summarize(plan, have, meta(), DOMAINS, weekday=3)
    rows = {r.name: r for r in res.items}
    assert res.mode == "local" and res.data_version.startswith("Snap.Metadata")
    assert any("不存在" in w for w in res.warnings)
    # 经验书按经验值折算：100 本大英雄 + 10 本冒险家 = 2,050,000 经验 ≈ 102 本
    assert (rows["大英雄的经验"].need, rows["大英雄的经验"].have, rows["大英雄的经验"].gap) == (419, 102, 317)
    # 教导多出 24 本，合成 8 本指引
    assert (rows["「勤劳」的教导"].gap, rows["「勤劳」的指引"].need, rows["「勤劳」的指引"].gap) == (0, 42, 34)
    assert rows["未熟之玉"].gap == 0 and rows["魔王之刃·残片"].reason == "胡桃"
    assert [r.kind for r in res.items][:2] == ["摩拉", "角色经验"]
    resin = {r.kind: r for r in res.resin}
    assert "首领" not in resin  # 已经够了
    # 天赋书缺口折成教导：34×3 + 76×9 = 786，每次 10.12 本 → 78 次
    assert (resin["天赋书"].amount, resin["天赋书"].runs, resin["天赋书"].resin) == (786, 78, 1560)
    # 12 个 ÷ 2.4 = 5 次；没有便笺时按本周还有 3 次半价：3×30 + 2×60
    assert (resin["周本"].runs, resin["周本"].resin, resin["周本"].discounted) == (5, 210, 3)
    assert res.weekly_runs == 5 and res.weekly_discounts_left is None and "没有便笺" in res.weekly_hint
    assert res.total_resin == sum(r.resin for r in res.resin)
    assert res.days == -(-res.total_resin // 180)
    today = {d.domain: d for d in res.today}
    assert today["精通秘境：太山府"].open and today["精通秘境：太山府"].materials == ["「勤劳」的哲学"]
    assert not today["炼武秘境：震雷连山密宫"].open and today["炼武秘境：震雷连山密宫"].characters == ["护摩之杖"]
    assert res.today[0].open  # 开放的排前面


def test_summarize_all_owned_and_daily_resin():
    plan = Plan(name="小", entries=[Entry(kind="avatar", name="胡桃", level_from=80, ascended=True, level_to=90)])
    exp = calc.total_exp(calc.AVATAR_EXP, 80, 90)
    res = stats.summarize(plan, {"大英雄的经验": -(-exp // 20000), "摩拉": 10**7}, meta(), None, 1)
    assert all(r.gap == 0 for r in res.items) and res.resin == [] and res.days == 0
    assert "没有秘境数据" in res.warnings[0]
    res = stats.summarize(plan, {}, meta(), [], 1, daily_resin=240)
    assert res.days == -(-res.total_resin // 240)


# ---------- 已有材料导入 ----------

def test_parse_have_formats(tmp_path):
    f = tmp_path / "have.csv"
    f.write_text("材料名,数量\n大英雄的经验,120\n不存在的东西,3\n摩拉,1000\n", encoding="utf-8")
    have, warnings = parse_have(f, meta())
    assert have == {"大英雄的经验": 120, "摩拉": 1000} and "不存在的东西" in warnings[0]
    f = tmp_path / "have.json"
    f.write_text(json.dumps({"「勤劳」的教导": 9}, ensure_ascii=False), encoding="utf-8")
    assert parse_have(f, meta())[0] == {"「勤劳」的教导": 9}
    f.write_text(json.dumps([{"name": "摩拉", "count": 5}], ensure_ascii=False), encoding="utf-8")
    assert parse_have(f, meta())[0] == {"摩拉": 5}
    # GOOD：materials 的 key 是英文 GOOD key，用 EN 元数据按 id 对齐
    f.write_text(json.dumps({"format": "GOOD", "version": 2, "materials": {
        "HerosWit": 50, "TeachingsOfDiligence": 7, "Mora": 100, "SomethingNew": 1}}), encoding="utf-8")
    have, warnings = parse_have(f, meta())
    assert have == {"大英雄的经验": 50, "「勤劳」的教导": 7, "摩拉": 100} and "SomethingNew" in warnings[0]
    f.write_text(json.dumps({"format": "GOOD", "characters": []}), encoding="utf-8")
    with pytest.raises(PlanError, match="materials"):
        parse_have(f, meta())


def test_cultivation_file_plans(store):
    p = login(store)[0]
    data = Cultivation.load(p)
    with pytest.raises(PlanError, match="tc plan new"):
        data.plan()
    data.new("A")
    data.new("B")
    assert data.current == "B"
    with pytest.raises(PlanError, match="已经有"):
        data.new("A")
    data.remove("B")
    assert data.current == "A"
    assert data.save(p) == p.dir / "cultivation.json"
    assert Cultivation.load(p).plan().name == "A"


# ---------- CLI ----------

def run(monkeypatch, *argv):
    monkeypatch.setattr(sys, "argv", ["tc", *argv])
    cli.main()


@pytest.fixture
def account(store, monkeypatch):
    """两个 UID；第一个有同步数据：胡桃 Lv70 天赋 1/6/6，护摩之杖 Lv70；行秋满级。"""
    monkeypatch.setattr(metadata, "Metadata", lambda: meta())
    monkeypatch.setattr(metadata, "fetch_domains", lambda: DOMAINS)
    profiles = login(store)
    inv = Inventory(characters=[Character(key="胡桃", level=70, ascension=4, talent=Talent(auto=1, skill=6, burst=6)),
                                Character(key="行秋", level=90, talent=Talent(auto=1, skill=10, burst=10))],
                    weapons=[Weapon(key="护摩之杖", level=70, location="胡桃")])
    profiles[0].mihoyo_file.write_text(inv.model_dump_json(), encoding="utf-8")
    return profiles


def test_cli_plan_flow(account, monkeypatch, capsys, tmp_path):
    main, alt = account
    run(monkeypatch, "plan", "new", "深渊")
    run(monkeypatch, "plan", "add-avatar", "胡桃", "--level", "90", "--talents", "1,10,10", "--from-current")
    run(monkeypatch, "plan", "add-weapon", "护摩之杖", "--from-current")
    out = capsys.readouterr().out
    assert "胡桃 Lv70→90 天赋 1/6/6→1/10/10" in out and "Lv70 按还没突破算" in out
    entries = Cultivation.load(main).plan().entries
    assert [(e.kind, e.name, e.level_from, e.level_to) for e in entries] == [
        ("avatar", "胡桃", 70, 90), ("weapon", "护摩之杖", 70, 90)]

    run(monkeypatch, "plan", "have", "大英雄的经验", "100")
    csv = tmp_path / "have.csv"
    csv.write_text("「勤劳」的哲学,10\n", encoding="utf-8")
    run(monkeypatch, "plan", "have-import", str(csv))
    assert Cultivation.load(main).have == {"大英雄的经验": 100, "「勤劳」的哲学": 10}
    with pytest.raises(SystemExit, match="大英雄"):  # 名字不对时提示相近的
        run(monkeypatch, "plan", "have", "大英雄", "1")

    run(monkeypatch, "plan", "show", "--weekday", "3", "--daily-resin", "200")
    out = capsys.readouterr().out
    assert "===== 养成计划：深渊 =====" in out and "[天赋书] 「勤劳」的哲学" in out
    assert "每天 200 体力" in out and "✓ 开放 精通秘境：太山府" in out
    saved = json.loads((main.advice_dir / "plan_深渊.json").read_text(encoding="utf-8"))
    assert saved["mode"] == "local" and saved["weekday"] == 3 and saved["data_version"]

    run(monkeypatch, "plan", "done", "护摩之杖", "--consume")
    data = Cultivation.load(main)
    assert [e.name for e in data.plan().entries] == ["胡桃"]
    assert data.have["大英雄的经验"] == 100  # 武器不用经验书，没扣

    # --account：另一个 UID 的计划互不影响
    run(monkeypatch, "plan", "new", "B服", "--account", "B服号")
    run(monkeypatch, "plan", "add-weapon", "护摩之杖", "--from-level", "80", "--ascended", "--account", "B服号")
    assert Cultivation.load(alt).plan().entries[0].label() == "护摩之杖 Lv80+→90"
    assert Cultivation.load(main).current == "深渊"

    run(monkeypatch, "plan", "new", "备用")
    run(monkeypatch, "plan", "use", "深渊")
    run(monkeypatch, "plan", "remove", "备用", "--yes")
    run(monkeypatch, "plan", "list")
    assert "* 深渊（1 项）" in capsys.readouterr().out
    with pytest.raises(SystemExit, match="没有叫"):
        run(monkeypatch, "plan", "use", "不存在")


def test_cli_plan_rejects_bad_input(account, monkeypatch):
    run(monkeypatch, "plan", "new", "A")
    with pytest.raises(SystemExit, match="元数据里没有角色"):
        run(monkeypatch, "plan", "add-avatar", "不存在", "--level", "90")
    with pytest.raises(SystemExit, match="当前.*目标"):
        run(monkeypatch, "plan", "add-avatar", "胡桃", "--from-level", "90", "--level", "80")
    with pytest.raises(SystemExit, match="天赋"):
        run(monkeypatch, "plan", "add-avatar", "胡桃", "--talents", "1,11,1")
    run(monkeypatch, "plan", "new", "B", "--account", "B服号")
    with pytest.raises(SystemExit, match="还没有角色数据"):  # B 服号没同步过
        run(monkeypatch, "plan", "add-avatar", "胡桃", "--from-current", "--account", "B服号")
    with pytest.raises(SystemExit, match="没有「胡桃」"):
        run(monkeypatch, "plan", "done", "胡桃")


def test_cli_add_from_upgrade(account, monkeypatch, capsys):
    main, _ = account
    run(monkeypatch, "plan", "new", "养成")
    run(monkeypatch, "plan", "add-avatar", "胡桃", "--talents", "1,9,6", "--from-current")
    run(monkeypatch, "plan", "add-from-upgrade", "--team", "胡桃,行秋", "--top", "10")
    out = capsys.readouterr().out
    assert "跳过" in out and "圣遗物" in out  # 圣遗物不进养成计划
    entries = {e.name: e for e in Cultivation.load(main).plan().entries}
    hutao = entries["胡桃"]
    # 主 C：等级到 80、E/Q 到 8；已有的 E9 目标保留
    assert (hutao.level_from, hutao.level_to, hutao.talents_from, hutao.talents_to) == (70, 80, (1, 6, 6), (1, 9, 8))
    assert (entries["护摩之杖"].level_from, entries["护摩之杖"].level_to) == (70, 80)
    assert "行秋" not in entries  # 已满级满天赋


# ---------- 95/100 级、旅行者、突破状态、世界等级 ----------

def test_levels_above_90_use_masterless_stella_fortuna():
    # 6.0 起 90→95 要 1 个无主的命星，95→100 再要 2 个，不用经验书和摩拉（同胡桃 OfflineCalculator）
    assert calc.avatar_cost(HUTAO, 90, 95, False, (1, 1, 1), (1, 1, 1), 20000) == {calc.STELLA: 1}
    assert calc.avatar_cost(HUTAO, 95, 100, False, (1, 1, 1), (1, 1, 1), 20000) == {calc.STELLA: 2}
    cost = calc.avatar_cost(HUTAO, 80, 100, True, (1, 1, 1), (1, 1, 1), 20000)
    assert cost[calc.STELLA] == 3
    assert cost[calc.HEROS_WIT] == -(-calc.total_exp(calc.AVATAR_EXP, 80, 90) // 20000)  # 经验只算到 90
    assert [calc.valid_level(lv) for lv in (90, 91, 95, 99, 100)] == [True, False, True, False, True]
    assert calc.valid_level(95, weapon=True)  # 武器另按 max_level 限制


def test_traveler_materials_rotate_books_and_geo_normal_attack():
    assert calc.traveler("旅行者") is None and calc.traveler("旅行者（光）") is None
    assert calc.traveler("奇偶·男性（岩）") is None
    geo = calc.traveler("旅行者（岩）")
    # 普攻 1→10：风元素那一套（自由/抗争/诗文轮换，禁咒绘卷，东风的吐息），和 genshin-db Traveler (Anemo) 一致
    auto = calc.avatar_cost(geo, 90, 90, True, (1, 1, 1), (10, 1, 1), 20000)
    assert auto == {calc.MORA: 1_652_500, 104301: 3, 104305: 11, 104308: 4, 104302: 6, 104309: 20, 104303: 6,
                    104306: 12, 112008: 6, 112009: 22, 112010: 31, 113005: 6, calc.CROWN: 1}
    # E 1→10：璃月（繁荣/勤劳/黄金），历战的箭簇，北风之尾
    skill = calc.avatar_cost(geo, 90, 90, True, (1, 1, 1), (1, 10, 1), 20000)
    assert skill[104310] == 3 and skill[104314] == 11 and skill[104318] == 20 and skill[113006] == 6
    assert 113005 not in skill
    # 突破：璀璨原钻、风车菊、面具，没有首领材料
    asc = calc.avatar_cost(geo, 1, 90, False, (1, 1, 1), (1, 1, 1), 20000)
    assert asc[104104] == 6 and asc[100024] == 168 and asc[112007] == 36 and 0 not in asc
    assert calc.find_avatar(meta(), "旅行者（草）")["Name"] == "旅行者（草）"
    assert calc.find_avatar(meta(), "胡桃") is HUTAO and calc.find_avatar(meta(), "奇偶·女性（水）") is None


def test_is_ascended():
    assert calc.is_ascended(80, 6) and not calc.is_ascended(80, 5)
    assert calc.is_ascended(20, 1) and not calc.is_ascended(20, 0)
    assert not calc.is_ascended(75, 5)  # 不在突破等级上


def test_world_level_and_resin_of():
    assert stats.drops()["首领"] == (40, 3.0, 6000) and stats.drops(5)["周本"] == (60, 1.0, 7600)
    r9, r5 = stats.Resin(meta()), stats.Resin(meta(), world_level=5)
    cost = calc.avatar_cost(HUTAO, 90, 90, True, (1, 1, 1), (1, 10, 1), 20000)
    # 天赋 1→10：教导 3 + 指引 21×3 + 哲学 38×9 = 408 本教导 ÷ 10.12 → 41 次；周本 6 ÷ 2.4 → 3 次
    assert r9.of(cost) == 41 * 20 + 3 * 60 + stats.resin(Counter(), 1_652_500 - 41 * 3375 - 3 * 11100)[0].resin
    assert r5.of(cost) > r9.of(cost)  # 低世界等级掉得少
    plan = Plan(name="满级", entries=[Entry(kind="avatar", name="胡桃", level_from=90, level_to=100)])
    res = stats.summarize(plan, {}, meta(), None, 1, world_level=7)
    assert [(r.kind, r.need) for r in res.items] == [("无主的命星", 3)] and res.resin == []
    assert res.world_level == 7 and "世界等级 7" in res.sources[2]


def test_summarize_traveler_entry():
    plan = Plan(name="主角", entries=[Entry(kind="avatar", name="旅行者（岩）", level_from=90, level_to=90,
                                          talents_from=(1, 1, 1), talents_to=(1, 2, 1)),
                                    Entry(kind="avatar", name="奇偶·男性（岩）", level_to=90)])
    res = stats.summarize(plan, {}, meta(), None, 1)
    assert {r.id for r in res.items} == {calc.MORA, 104310, 112011}
    assert any("奇偶" in w and "没有可靠数据" in w for w in res.warnings)


def test_cli_plan_traveler_ascension_and_level_100(store, monkeypatch, capsys):
    monkeypatch.setattr(metadata, "Metadata", lambda: meta())
    monkeypatch.setattr(metadata, "fetch_domains", lambda: DOMAINS)
    main = login(store)[0]
    # 护摩之杖 Lv80 已突破（米游社给武器的 promote_level）；胡桃 Lv80 的 ascension 是按等级推算的下限
    inv = Inventory(characters=[Character(key="胡桃", level=80, ascension=5),
                                Character(key="TravelerGeo", level=60, ascension=5, talent=Talent(skill=4))],
                    weapons=[Weapon(key="护摩之杖", level=80, ascension=6, location="胡桃")])
    main.mihoyo_file.write_text(inv.model_dump_json(), encoding="utf-8")
    run(monkeypatch, "plan", "new", "A")
    run(monkeypatch, "plan", "add-weapon", "护摩之杖", "--from-current")
    run(monkeypatch, "plan", "add-avatar", "胡桃", "--level", "100", "--from-current")
    run(monkeypatch, "plan", "add-avatar", "旅行者（岩）", "--level", "70", "--talents", "1,6,1", "--from-current")
    out = capsys.readouterr().out
    assert "Lv80 按还没突破算（突破次数是按等级推算的" in out
    entries = {e.name: e for e in Cultivation.load(main).plan().entries}
    assert entries["护摩之杖"].ascended and entries["护摩之杖"].label() == "护摩之杖 Lv80+→90"
    assert not entries["胡桃"].ascended and entries["胡桃"].level_to == 100
    assert entries["旅行者（岩）"].ascended  # GOOD 里 ascension=5 > 60 级前的 3 次（比如扫描器导出的真实值）
    assert entries["旅行者（岩）"].talents_from == (1, 4, 1)
    with pytest.raises(SystemExit, match="95 或 100"):
        run(monkeypatch, "plan", "add-avatar", "胡桃", "--from-level", "90", "--level", "93")
    with pytest.raises(SystemExit, match="奇偶的养成材料"):
        run(monkeypatch, "plan", "add-avatar", "奇偶·男性（岩）", "--level", "90")
    run(monkeypatch, "plan", "show", "--weekday", "1", "--world-level", "8")
    out = capsys.readouterr().out
    assert "[无主的命星] 无主的命星  3 / 0 / 3" in out and "世界等级 8" in out
