"""圣遗物评分、角色养成评分和培养方向数据（rating/、data/rules/builds/、data/rules/rating.yaml）。

培养方向的完整校验需要一份 Snap.Metadata（reference/ 或 TC_SNAP_DIR，要有 CHS 和 EN），找不到时跳过；
算法用例用自己构造的培养方向，不依赖生成出来的数据。解析用例的输入是自己写的短句，不是 BWIKI 原文。
"""

import pytest
from test_calc import snap_meta
from test_effects import snap_dir

from teyvat_copilot.calc.stats import sub_max_rolls
from teyvat_copilot.game.metadata import Metadata
from teyvat_copilot.models import Artifact, Character, Inventory, SubStat, Talent, Weapon
from teyvat_copilot.rating import check, extract
from teyvat_copilot.rating.score import (
    best_for,
    effective_ceiling,
    rate_character,
    score_artifact,
    score_piece,
    useful_two_piece,
)
from teyvat_copilot.rating.targets import (
    BUILDS_DIR,
    Build,
    BuildTarget,
    Range,
    SetOption,
    Source,
    Weapons,
    find_target,
    load_targets,
    rating_config,
)
from teyvat_copilot.service import rating as svc

SLOTS = ("flower", "plume", "sands", "goblet", "circlet")
MAINS = {"flower": "hp", "plume": "atk", "sands": "hp_", "goblet": "pyro_dmg_", "circlet": "critDMG_"}


def target(**kw) -> BuildTarget:
    build = Build(label="输出", sets=[SetOption(pieces=4, sets=["追忆之注连"]),
                                    SetOption(pieces=2, sets=["角斗士的终幕礼", "炽烈的炎之魔女"])],
                  main_stats={"sands": ["hp_", "eleMas"], "goblet": ["pyro_dmg_"], "circlet": ["critRate_", "critDMG_"]},
                  sub_weights={"critRate_": 1.0, "critDMG_": 1.0, "hp_": 0.75, "eleMas": 0.75},
                  talents={"auto": 1.0, "skill": 0.6, "burst": 0.0},
                  weapons=Weapons(best=["护摩之杖"], good=["决斗之枪"]))
    data = {"key": "HuTao", "name": "胡桃", "element": "火", "weapon_type": "长柄武器", "roles": ["主C"], "builds": [build],
                "sources": [Source(name="原神 BWIKI「胡桃/攻略」", license="CC BY-NC-SA 4.0")]}
    data.update(kw)
    return BuildTarget(**data)


def piece(slot: str, rolls: dict[str, float], main: str | None = None, level: int = 20, set_key="追忆之注连",
          location="HuTao") -> Artifact:
    """rolls：副词条 → 满档次数（数值 = 次数 × 五星单次最大值，百分比写成 GOOD 的百分数）。"""
    mx = sub_max_rolls(snap_meta())
    subs = [SubStat(key=k, value=round(n * mx[k] * (100 if k.endswith("_") else 1), 2)) for k, n in rolls.items()]
    return Artifact(setKey=set_key, slotKey=slot, level=level, mainStatKey=main or MAINS[slot], substats=subs,
                    location=location)


GOOD_ROLLS = {"critRate_": 3, "critDMG_": 3, "hp_": 1, "eleMas": 1}


def good_piece(slot: str, **kw) -> Artifact:
    rolls = {k: v for k, v in GOOD_ROLLS.items() if k != MAINS[slot]}
    if MAINS[slot] in GOOD_ROLLS:  # 主词条占掉的那条换成小攻击
        rolls["atk"] = 1
    return piece(slot, rolls, **kw)


# ---------- 单件评分 ----------

def test_piece_score_formula_set_and_main_stat():
    m, t = snap_meta(), target()
    cfg = rating_config()["artifact"]
    a = piece("circlet", {"critRate_": 3, "hp_": 1, "eleMas": 1, "atk": 1})
    s = score_piece(m, a, t, t.builds[0], "追忆之注连")
    # 有效词条：暴击 3 + 生命% 0.75 + 精通 0.75（小攻击权重 0：攻击% 没有权重）
    assert s.effective == pytest.approx(4.5, abs=0.01)
    # 理论上限：暴伤是主词条，剩下权重最高的 4 种是暴击 1、生命% 0.75、精通 0.75、小生命 0.75 × 0.4
    assert s.ceiling == pytest.approx(6 + 0.75 + 0.75 + 0.3)
    expect = cfg["sub_points"] * 4.5 / 7.8 + cfg["set_points"]
    assert s.score == pytest.approx(expect, abs=0.1) and s.set_ok and s.main_ok
    off = score_piece(m, a, t, t.builds[0], "某个套装")
    assert off.score == pytest.approx(expect - cfg["set_points"], abs=0.1) and not off.set_ok
    # 主词条不在推荐里：有用的词条（生命% 权重 0.75）扣 partial，没用的（防御%）扣满
    hp_head = score_piece(m, piece("circlet", {"critRate_": 3}, main="hp_"), t, t.builds[0], "追忆之注连")
    def_head = score_piece(m, piece("circlet", {"critRate_": 3}, main="def_"), t, t.builds[0], "追忆之注连")
    base = cfg["sub_points"] * 3 / effective_ceiling(t.builds[0].sub_weights | {"hp": 0.3}, "hp_") + cfg["set_points"]
    assert hp_head.score == pytest.approx(base - cfg["main_penalty_partial"], abs=0.1) and hp_head.main_ok is False
    assert def_head.score < hp_head.score and "不在推荐里" in def_head.notes[0]
    # 2+2 里的套装也算推荐；花不看主词条
    assert score_piece(m, good_piece("flower"), t, t.builds[0], "角斗士的终幕礼").set_ok
    assert score_piece(m, good_piece("flower"), t, t.builds[0], "x").main_ok is None


def test_tiers_follow_config_and_unleveled_note():
    m, t = snap_meta(), target()
    tiers = rating_config()["artifact"]["tiers"]
    s = score_artifact(m, good_piece("sands"), t, "追忆之注连")
    assert s.score >= tiers[0][0] and s.tier == tiers[0][1]  # 7 次满档有效词条 + 套装 + 主词条 → 毕业
    junk = score_artifact(m, piece("sands", {"def": 2, "atk_": 2}, level=4), t, "x")
    assert junk.tier == tiers[-1][1] and any("还没满级" in n for n in junk.notes)
    assert score_artifact(m, junk and good_piece("sands"), target(status="missing"), "x") is None


def test_same_piece_scores_differently_for_different_characters():
    m = snap_meta()
    hutao = target()
    support = target(key="Bennett", name="班尼特", builds=[Build(
        label="治疗", sets=[SetOption(pieces=4, sets=["昔日宗室之仪"])],
        main_stats={"sands": ["enerRech_"], "goblet": ["hp_"], "circlet": ["heal_"]},
        sub_weights={"enerRech_": 1.0, "hp_": 0.75})])
    crit = piece("flower", {"critRate_": 3, "critDMG_": 3, "atk_": 1})
    er = piece("flower", {"enerRech_": 4, "hp_": 2, "def": 1}, set_key="昔日宗室之仪")
    assert [s.character for s in best_for(m, crit, [support, hutao], "追忆之注连")] == ["胡桃", "班尼特"]
    assert [s.character for s in best_for(m, er, [support, hutao], "昔日宗室之仪", n=1)] == ["班尼特"]


def test_multiple_builds_take_best():
    m = snap_meta()
    t = target()
    em = Build(label="辅助", main_stats={"sands": ["eleMas"], "goblet": ["eleMas"], "circlet": ["eleMas"]},
               sub_weights={"eleMas": 1.0, "enerRech_": 0.75})
    t2 = target(builds=[t.builds[0], em])
    a = piece("goblet", {"eleMas": 4, "enerRech_": 2}, main="eleMas")
    assert score_artifact(m, a, t2, "x").build == "辅助"
    assert score_artifact(m, a, t2, "x").score > score_artifact(m, a, t, "x").score


# ---------- 角色养成评分 ----------

def weapon_meta(name: str) -> dict:
    return next(w for w in snap_meta().load("Weapon") if w["Name"] == name)


def test_graduated_character_scores_high_and_lists_no_gaps():
    m, t = snap_meta(), target()
    char = Character(key="HuTao", level=90, constellation=1, talent=Talent(auto=10, skill=9, burst=1))
    arts = [good_piece(s) for s in SLOTS]
    r = rate_character(m, t, char, Weapon(key="StaffOfHoma", level=90, location="HuTao"), arts,
                       {"追忆之注连": "追忆之注连"}, {"enerRech_": 1.2}, weapon_meta("护摩之杖"), "长柄武器")
    items = {i.key: i for i in r.items}
    assert r.total >= rating_config()["character"]["tiers"][0][0] and r.tier == "毕业"
    assert items["er"].score is None and items["er"].weight == rating_config()["character"]["weights"]["er"]
    assert items["talents"].score == 1 and items["weapon"].score == pytest.approx(1)  # 元素爆发权重 0，不看
    assert items["constellation"].score is None and "1 命" in items["constellation"].detail
    assert sum(i.points for i in r.items) == pytest.approx(r.total, abs=0.2)
    assert all(not i.gaps for i in r.items if i.key != "substats") and set(r.pieces) == set(SLOTS)


def test_unbuilt_character_gaps_and_er():
    m = snap_meta()
    t = target(er=Range(median=1.8, min=1.4, max=2.2, n=5),
               reference={"critRate_": Range(median=0.7, min=0.6, max=0.8, n=3)})
    char = Character(key="HuTao", level=40, talent=Talent(auto=1, skill=4, burst=1))
    wrong = [piece("goblet", {"def": 1}, main="atk_", set_key="x")]
    r = rate_character(m, t, char, Weapon(key="WhiteTassel", level=1), wrong, {"x": "某套装"},
                       {"enerRech_": 1.2, "critRate_": 0.3})
    items = {i.key: i for i in r.items}
    assert r.total < 30 and r.tier == "待培养"
    assert items["level"].gaps == ["等级 40 → 90"]
    assert "普通攻击 1 → 9" in items["talents"].gaps and "元素战技 4 → 9" in items["talents"].gaps
    assert any("护摩之杖" in g for g in items["weapon"].gaps) and items["sets"].score == 0
    assert any("空之杯：现在攻击力%" in g for g in items["main_stats"].gaps)
    assert items["er"].score == pytest.approx(0.2 / 0.8) and "120% → 180%" in items["er"].gaps[0]
    assert any("暴击率 30%，参考 70%" in g for g in items["substats"].gaps)


def test_missing_target_is_not_scored():
    r = rate_character(snap_meta(), target(status="missing", builds=[]), Character(key="ManekinGeo"), None, [], {})
    assert r.total is None and r.tier == "数据不全" and r.items[0].key == "constellation"


def test_build_switch_only_when_clearly_better():
    m = snap_meta()
    em = Build(label="辅助", sets=[SetOption(pieces=4, sets=["翠绿之影"])],
               main_stats={"sands": ["eleMas"], "goblet": ["eleMas"], "circlet": ["eleMas"]},
               sub_weights={"eleMas": 1.0, "enerRech_": 0.75}, talents={"burst": 1.0})
    t = target(builds=[target().builds[0], em])
    char = Character(key="HuTao", level=90, talent=Talent(auto=1, skill=1, burst=9))
    arts = [piece(s, {"eleMas": 5, "enerRech_": 2}, main=None if s in ("flower", "plume") else "eleMas",
                  set_key="VV") for s in SLOTS]
    r = rate_character(m, t, char, None, arts, {"VV": "翠绿之影"})
    assert r.build == "辅助"
    # 什么都没练时两套差不多，按首选
    assert rate_character(m, t, Character(key="HuTao"), None, [], {}).build == "输出"


def test_sets_partial_credit_for_useful_two_pieces():
    b = target().builds[0]
    assert useful_two_piece("角斗士的终幕礼", b.model_copy(update={"sub_weights": {"atk_": 0.5}}))
    assert useful_two_piece("渡过烈火的贤人", b) is False  # 火抗对输出没用
    assert useful_two_piece("炽烈的炎之魔女", b)  # 火伤是推荐的杯子主词条
    m = snap_meta()
    char = Character(key="HuTao", level=90)
    two = [piece(s, {}, set_key=k) for s, k in zip(SLOTS, ("A", "A", "B", "B", "C"))]
    items = {i.key: i for i in rate_character(m, target(), char, None, two,
                                              {"A": "炽烈的炎之魔女", "B": "角斗士的终幕礼", "C": "x"}).items}
    assert items["sets"].score == rating_config()["character"]["sets_score"]["two_two"]  # 备选的 2+2
    t1 = target(builds=[target().builds[0].model_copy(update={"sets": [SetOption(pieces=4, sets=["追忆之注连"])]})])
    items = {i.key: i for i in rate_character(m, t1, char, None, two,
                                              {"A": "炽烈的炎之魔女", "B": "冰风迷途的勇士", "C": "x"}).items}
    assert items["sets"].score == rating_config()["character"]["sets_score"]["useful_one"]


# ---------- 提取和校验 ----------

def test_extract_parsers():
    w, notes = extract.parse_subs("暴击率、暴击伤害＞元素精通（反应队）、生命值百分比＞攻击力百分比＞数值生命值", "火")
    assert w == {"critRate_": 1.0, "critDMG_": 1.0, "eleMas": 0.45, "hp_": 0.75, "atk_": 0.5} and notes
    assert extract.parse_subs("元素充能效率≥暴击率", "水")[0] == {"enerRech_": 1.0, "critRate_": 1.0}
    assert extract.parse_mains("物理伤害加成或附魔元素伤害加成、攻击力百分比", "冰") == ["physical_dmg_", "cryo_dmg_", "atk_"]
    assert extract.parse_talents("普通攻击＞元素战技，按需升级元素爆发") == {"auto": 1.0, "skill": 0.6, "burst": 0.3}
    assert extract.parse_talents("只升级元素爆发，不升级普通攻击与元素战技") == {"auto": 0.0, "skill": 0.0, "burst": 1.0}
    assert extract.parse_talents("元素战技＝元素爆发＞普通攻击") == {"auto": 0.6, "skill": 1.0, "burst": 1.0}
    assert extract.parse_talents("普通攻击、元素战技、元素爆发均不需要升级") == {"auto": 0.0, "skill": 0.0, "burst": 0.0}
    sets, unknown = extract.parse_sets(["追忆之注连（4件套）", "角斗士的终幕礼（2件套）炽烈的炎之魔女（2件套）（任意两个）",
                                        "不存在的套装（4件套）"], {"追忆之注连", "角斗士的终幕礼", "炽烈的炎之魔女"})
    assert sets == [{"pieces": 4, "sets": ["追忆之注连"]},
                    {"pieces": 2, "sets": ["角斗士的终幕礼", "炽烈的炎之魔女"], "note": "任意两个"}]
    assert unknown == ["不存在的套装"]


def test_extract_blocks_and_team_requirements():
    chunks = [{"title": "某角色/攻略·配装推荐·简易推荐", "text": "圣遗物1：甲（4件套）\n沙：攻击力百分比\n技能升级推荐：普通攻击"},
              {"title": "某角色/攻略·配装推荐·简易推荐", "text": "攻击力百分比\n沙：元素精通\n头：暴击率"},
              {"title": "某角色/攻略·配装推荐·简易推荐", "text": "圣遗物1：乙（4件套）\n杯：生命值百分比"}]
    blocks = extract.simple_blocks(chunks)
    assert blocks == [{"圣遗物1": "甲（4件套）", "沙": "攻击力百分比", "技能升级推荐": "普通攻击", "头": "暴击率"},
                      {"圣遗物1": "乙（4件套）", "杯": "生命值百分比"}]  # 续块里重复的「沙」取第一次
    guides = {"bwiki:A/攻略": [{"title": "A/攻略·阵容搭配·某队", "text": (
        "角色 / 主要属性 / 圣遗物 / 武器\n"
        "乙 / 暴击率/暴击伤害：70%/140%以上；元素充能效率：180%以上（单水）/160%以上（双水） / 套 / 武器\n"
        "乙 / （以某武器为例）；生命值：30000以上；元素充能效率：1600% / 套 / 武器")}]}
    req = extract.team_requirements(guides, {"乙"})["乙"]
    assert req["critRate_"] == [(0.7, "bwiki:A/攻略")] and req["critDMG_"][0][0] == 1.4
    assert [v for v, _ in req["enerRech_"]] == [1.8]  # 1600% 超出合理范围，丢掉
    assert extract.summarize([(1.6, ""), (2.0, ""), (2.4, "")]) == {"median": 2.0, "min": 1.6, "max": 2.4, "n": 3}


def test_checker_reports_bad_targets():
    m = snap_meta()
    sets = {s["Name"] for s in m.load("ReliquarySet")}
    weapons = {w["Name"]: w for w in m.load("Weapon")}
    good = target()
    header = "# 按 CC BY-NC-SA 4.0 提供"
    assert check.check_target(good, header, m.avatar_by_name(), sets, weapons, None) == []
    bad = target(roles=["主C", "打工"], builds=[Build(
        label="x", sets=[SetOption(pieces=4, sets=["不存在"])], main_stats={"sands": ["critRate_"]},
        sub_weights={"critRate_": 1.5, "heal_": 0.5}, talents={"auto": 2}, weapons=Weapons(best=["西风剑", "无名"]))],
        er=Range(median=0.5, min=0.5, max=0.5, n=1))
    errors = "\n".join(check.check_target(bad, "", m.avatar_by_name(), sets, weapons, None))
    for word in ("打工", "不存在", "不会出现主词条 critRate_", "critRate_=1.5", "heal_ 不是副词条", "auto=2",
                 "无名", "不是长柄武器", "沙 / 杯 / 头主词条不全", "enerRech_ 的参考值", "文件头要写明"):
        assert word in errors, word


def test_build_files_load_and_cover_fixture_characters():
    targets = load_targets()
    assert len(targets) > 100 and {t.status for t in targets.values()} <= {"complete", "partial", "missing"}
    names = {a["Name"] for a in snap_meta().avatars().values()}
    assert names <= {t.name for t in targets.values()}
    assert find_target("旅行者（岩）").key == "TravelerGeo" and find_target("ManekinGeo").status == "missing"
    hutao = (BUILDS_DIR / "HuTao.yaml").read_text(encoding="utf-8")
    assert "CC BY-NC-SA 4.0" in hutao.split("key:")[0]
    m = snap_meta()
    sets = {s["Name"] for s in m.load("ReliquarySet")}
    for n in names:  # 子集里的角色：除了子集里没有的武器，其余必须全对
        t = find_target(n)
        errs = check.check_target(t, "# CC BY-NC-SA 4.0", m.avatar_by_name(), sets,
                                  {w["Name"]: w for w in m.load("Weapon")}, None)
        assert [e for e in errs if "元数据里没有武器" not in e] == [], errs


def test_build_files_match_full_metadata():
    root = snap_dir()
    if not root or not (root.parent / "EN").is_dir():
        pytest.skip("没有 Snap.Metadata 副本（reference/ 或 TC_SNAP_DIR，要有 CHS 和 EN）")
    assert check.check_all(Metadata(loader=check.snap_loader(root.parent))) == []


# ---------- service ----------

def test_service_artifact_ratings_and_best_for():
    m = snap_meta()
    inv = Inventory(characters=[Character(key="胡桃", level=90), Character(key="班尼特", level=90)])
    inv.artifacts = [good_piece("flower", location="胡桃", set_key="追忆之注连"),
                     piece("sands", {"enerRech_": 4, "hp_": 2}, main="enerRech_", location="", set_key="昔日宗室之仪")]
    res = svc.rate_artifacts(inv, m)
    first, second = res.artifacts
    assert first.owner == "胡桃" and first.owner_score.character == "胡桃" and first.best[0].character == "胡桃"
    assert second.owner == "" and second.owner_score is None and second.best[0].character == "班尼特"
    assert {s.character for s in first.best} <= {"胡桃", "班尼特"} and len(first.best) <= 3
    wide = svc.rate_artifacts(inv, m, scope="all")
    assert len(wide.artifacts[0].best) == rating_config()["artifact"]["best_for"]
    t, rows = svc.ranked_for(inv, m, "胡桃")
    assert t.key == "HuTao" and rows[0][0] == 0
    ratings = svc.rate_inventory(inv, m)
    assert set(ratings) == {"胡桃", "班尼特"} and ratings["胡桃"].total is not None
    assert svc.criteria().sources and svc.criteria().artifact_tiers[0][1] == "毕业"
