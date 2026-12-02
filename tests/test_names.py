import asyncio
import json
import stat
import sys
from types import SimpleNamespace

import genshin
import pytest

from teyvat_copilot import cli
from teyvat_copilot.account import mihoyo
from teyvat_copilot.advisor.profile import build_profiles
from teyvat_copilot.game.metadata import Metadata
from teyvat_copilot.game.names import Names, good_key, location_key, split_protagonist, stat_key
from teyvat_copilot.inventory import good_import
from teyvat_copilot.models import Artifact, Character, Inventory, SubStat, Talent, Weapon


def avatar(i, name, element="", weapon=13):
    return {"Id": i, "Name": name, "Quality": 5, "Weapon": weapon, "FetterInfo": {"VisionBefore": element},
            "SkillDepot": {"Skills": [], "EnergySkill": {}, "Inherents": []}}


DATA = {
    "Avatar": {"10000046": avatar(10000046, "胡桃", "火"), "10000025": avatar(10000025, "行秋", "水", 1)},
    "Weapon": [{"Id": 13501, "Name": "护摩之杖", "RankLevel": 5}, {"Id": 11401, "Name": "祭礼剑", "RankLevel": 4}],
    "ReliquarySet": [{"SetId": 15006, "Name": "炽烈的炎之魔女"}, {"SetId": 15020, "Name": "绝缘之旗印"}],
    "EN/Avatar": {"10000046": avatar(10000046, "Hu Tao"), "10000025": avatar(10000025, "Xingqiu")},
    "EN/Weapon": [{"Id": 13501, "Name": "Staff of Homa"}, {"Id": 11401, "Name": "Sacrificial Sword"}],
    "EN/ReliquarySet": [{"SetId": 15006, "Name": "Crimson Witch of Flames"},
                        {"SetId": 15020, "Name": "Emblem of Severed Fate"}],
}


def meta() -> Metadata:
    return Metadata(loader=lambda name: DATA[name])


def names() -> Names:
    return Names.load(meta())


def test_good_key_rules():
    assert good_key("Hu Tao") == "HuTao"
    assert good_key("Staff of Homa") == "StaffOfHoma"
    assert good_key("Raiden Shogun") == "RaidenShogun"
    assert good_key("Kaedehara Kazuha") == "KaedeharaKazuha"
    assert good_key("Wolf's Gravestone") == "WolfsGravestone"
    assert good_key('"The Catch"') == "TheCatch"
    assert good_key("Freedom-Sworn") == "FreedomSworn"
    assert good_key("Prayers for Illumination") == "PrayersForIllumination"


def test_protagonist_and_stat_keys():
    assert split_protagonist("TravelerAnemo") == ("Traveler", "风")
    assert split_protagonist("ManekinaHydro") == ("Manekina", "水")
    assert split_protagonist("HuTao") is None
    assert location_key("TravelerGeo") == "Traveler" and location_key("HuTao") == "HuTao"
    assert stat_key("暴击率") == "critRate_" and stat_key("critDMG_") == "critDMG_"
    assert stat_key("攻击力", "sands") == "atk_" and stat_key("攻击力", "plume") == "atk" and stat_key("攻击力") == "atk"


def test_metadata_localized_paths(tmp_path):
    en = Metadata(tmp_path).localized("EN")
    assert en.root == tmp_path and en.lang == "EN" and en.localized("CHS").lang == "CHS"
    assert meta().localized("EN").load("Weapon") == DATA["EN/Weapon"]
    (tmp_path / "EN").mkdir()
    (tmp_path / "EN" / "Weapon.json").write_text('[{"Id": 1, "Name": "Staff"}]', encoding="utf-8")
    assert en.load("Weapon") == [{"Id": 1, "Name": "Staff"}]  # 快照目录下的语言子目录


def test_names_round_trip():
    n = names()
    assert n.key("胡桃", "character") == "HuTao" and n.key("护摩之杖", "weapon") == "StaffOfHoma"
    assert n.key("炽烈的炎之魔女", "set") == "CrimsonWitchOfFlames"
    assert n.to_display("HuTao") == "胡桃" and n.to_display("StaffOfHoma") == "护摩之杖"
    assert n.to_display("critRate_") == "暴击率" and n.to_display("TravelerAnemo") == "旅行者（风）"
    assert n.to_display("Traveler") == "旅行者" and n.to_display("不认识") == "不认识"


def mihoyo_inventory() -> Inventory:
    """旧版同步的结果：全是中文名。"""
    return Inventory(source="mihoyo", characters=[
        Character(key="胡桃", level=90, constellation=1, talent=Talent(auto=10, skill=9, burst=8)),
        Character(key="TravelerAnemo", level=80)],
        weapons=[Weapon(key="护摩之杖", level=90, location="胡桃")],
        artifacts=[Artifact(setKey="炽烈的炎之魔女", slotKey="goblet", mainStatKey="火元素伤害加成", location="胡桃",
                            substats=[SubStat(key="暴击率", value=10.5), SubStat(key="攻击力%", value=5.8)]),
                   Artifact(setKey="炽烈的炎之魔女", slotKey="sands", mainStatKey="生命值", location="胡桃")])


def scanned_inventory() -> Inventory:
    """yas 之类导出的 GOOD 文件：英文 key，背包更全。"""
    return Inventory(source="yas", characters=[Character(key="HuTao", level=1), Character(key="Xingqiu", level=80)],
                     weapons=[Weapon(key="StaffOfHoma", level=90, refinement=2, location="HuTao"),
                              Weapon(key="SacrificialSword", level=90, location="Traveler"),
                              Weapon(key="SacrificialSword", level=1)],
                     artifacts=[Artifact(setKey="CrimsonWitchOfFlames", slotKey="circlet", mainStatKey="critDMG_",
                                         location="HuTao", substats=[SubStat(key="critRate_", value=10)]),
                                Artifact(setKey="EmblemOfSeveredFate", slotKey="flower", mainStatKey="hp",
                                         location="Traveler")])


def test_to_good_converts_everything():
    n = names()
    inv = n.to_good(mihoyo_inventory())
    assert [c.key for c in inv.characters] == ["HuTao", "TravelerAnemo"]
    assert inv.weapons[0].key == "StaffOfHoma" and inv.weapons[0].location == "HuTao"
    a, b = inv.artifacts
    assert a.setKey == "CrimsonWitchOfFlames" and a.mainStatKey == "pyro_dmg_" and a.location == "HuTao"
    assert [s.key for s in a.substats] == ["critRate_", "atk_"]
    assert b.mainStatKey == "hp_"  # 沙漏的「生命值」只能是百分比
    assert not n.missing(inv)
    assert mihoyo_inventory().characters[0].key == "胡桃"  # 不改原对象
    assert n.missing(Inventory(characters=[Character(key="新角色")])) == ["新角色"]


def test_merge_mihoyo_chinese_with_good_scan():
    inv = good_import.merge(mihoyo_inventory(), scanned_inventory(), names())
    keys = [c.key for c in inv.characters]
    assert keys == ["HuTao", "TravelerAnemo", "Xingqiu"]  # 胡桃只有一份，等级以米游社为准
    assert inv.characters[0].level == 90
    assert len(inv.weapons) == 3 and inv.weapons[0].refinement == 2  # 背包以扫描为准
    # 不传 names 时合并不了：胡桃和 HuTao 各算一个
    assert len(good_import.merge(mihoyo_inventory(), scanned_inventory()).characters) == 4


def test_profiles_from_good_keys_show_chinese():
    inv = good_import.merge(mihoyo_inventory(), scanned_inventory(), names())
    profiles, warnings = build_profiles(inv, meta(), names=names())
    assert len(warnings) == 1 and warnings[0].endswith("：行秋")  # 扫描里行秋身上没有武器
    assert set(profiles) == {"胡桃", "行秋", "旅行者（风）"}
    hu = profiles["胡桃"]
    assert hu.weapon == "护摩之杖（5星）" and hu.refinement == 2 and hu.element == "火"
    # 头在扫描里；杯和沙漏只有米游社同步有（扫描没扫到），合并时补上，不会丢
    assert hu.sets == {"炽烈的炎之魔女": 3} and hu.main_stats["circlet"] == "暴击伤害"
    assert hu.crit_value == pytest.approx(62.2 + 20 + 10.5 * 2)
    traveler = profiles["旅行者（风）"]
    assert traveler.element == "风" and traveler.weapon_type == "单手剑" and traveler.rarity == 5
    assert traveler.weapon.startswith("祭礼剑") and traveler.sets == {"绝缘之旗印": 1}  # location 是 "Traveler"


def test_profiles_load_names_lazily_and_warn_old_protagonist():
    inv = Inventory(characters=[Character(key="HuTao", level=90), Character(key="旅行者", level=90)])
    profiles, warnings = build_profiles(inv, meta())  # 有英文 key，自动用 meta.localized("EN") 建映射
    assert list(profiles) == ["胡桃"]
    assert any("旅行者" in w and "重新 tc sync" in w for w in warnings)


# ---------- 米游社同步 ----------

def prop(t, name, value):
    return SimpleNamespace(info=SimpleNamespace(type=t, name=name), value=value)


def detail(name, element, level=90):
    art = SimpleNamespace(pos=3, level=20, rarity=5, set=SimpleNamespace(name="绝缘之旗印"),
                          main_stat=prop(6, "攻击力", "46.6%"),
                          sub_stats=[prop(20, "暴击率", "3.9%"), prop(5, "攻击力", "19"), prop(0, "防御力", "5.8%")])
    return SimpleNamespace(id=0, name=name, element=element, level=level, constellation=2,
                           skills=[SimpleNamespace(id=0, skill_type=1, level=lv) for lv in (9, 8, 7)],
                           weapon=SimpleNamespace(name="祭礼剑", level=90, ascension=6, refinement=5),
                           artifacts=[art])


class FakeClient:
    """模拟 genshin.Client：带上 valid 里的 challenge 才返回数据，否则 1034。"""

    def __init__(self, valid):
        self.custom_headers = {}
        self.valid = valid
        self.calls = []

    async def get_genshin_detailed_characters(self, uid):
        self.calls.append(self.custom_headers.get("x-rpc-challenge"))
        if self.custom_headers.get("x-rpc-challenge") != self.valid:
            raise genshin.errors.GeetestError({"retcode": 1034, "message": "need verify"})
        return SimpleNamespace(characters=[detail("旅行者", "Anemo", 50), detail("奇偶·女性", "Hydro"),
                                           detail("行秋", "Hydro", 40)])


def run_fetch(monkeypatch, path, valid):
    client = FakeClient(valid)
    solved = []
    monkeypatch.setattr(mihoyo, "make_client", lambda *a: client)
    monkeypatch.setattr(mihoyo, "pass_challenge", lambda *a, **kw: solved.append(1) or valid)
    inv = asyncio.run(mihoyo.fetch_inventory({}, 100000001, challenge_file=path))
    return inv, client, solved


def test_fetch_inventory_protagonists_ascension_and_stats(monkeypatch, tmp_path):
    inv, _, _ = run_fetch(monkeypatch, tmp_path / "challenge.json", "c1")
    assert [c.key for c in inv.characters] == ["TravelerAnemo", "ManekinaHydro", "行秋"]
    assert [c.ascension for c in inv.characters] == [2, 6, 1]  # 50 级突破 2 次，40 级取下限
    assert [w.location for w in inv.weapons] == ["Traveler", "Manekina", "行秋"]
    a = inv.artifacts[0]
    assert a.location == "Traveler" and a.slotKey == "sands" and a.mainStatKey == "atk_"
    assert [s.key for s in a.substats] == ["critRate_", "atk", "def_"]  # 不认识的 type 按 % 判断
    assert a.substats[0].value == 3.9


def test_challenge_cached_and_reused(monkeypatch, tmp_path):
    f = tmp_path / "challenge.json"
    _, client, solved = run_fetch(monkeypatch, f, "c1")
    assert solved == [1] and client.calls == [None, "c1"]
    saved = json.loads(f.read_text())
    assert saved["challenge"] == "c1" and saved["obtained_at"] > 0
    if sys.platform != "win32":  # Windows 没有 POSIX 权限位（chmod 只管只读属性）
        assert stat.S_IMODE(f.stat().st_mode) == 0o600
    # 第二次直接带缓存，不用再验证
    _, client, solved = run_fetch(monkeypatch, f, "c1")
    assert solved == [] and client.calls == ["c1"]
    # 缓存失效（服务端又返回 1034）：重新验证并更新缓存
    _, client, solved = run_fetch(monkeypatch, f, "c2")
    assert solved == [1] and client.calls == ["c1", "c2"]
    assert mihoyo.load_challenge(f) == "c2"


def test_load_challenge_missing_or_broken(tmp_path):
    assert mihoyo.load_challenge(tmp_path / "none.json") == ""
    (tmp_path / "bad.json").write_text("{")
    assert mihoyo.load_challenge(tmp_path / "bad.json") == ""


# ---------- CLI 合并 ----------

def test_write_merged(store):
    p = store.add_roles("1", [{"game_uid": "100000001"}])[0]
    assert cli.write_merged(p, names()) is None  # 只有一边时不合并
    p.mihoyo_file.write_text(mihoyo_inventory().model_dump_json(), encoding="utf-8")
    p.scanned_file.write_text(scanned_inventory().model_dump_json(), encoding="utf-8")
    out = cli.write_merged(p, names())
    assert out == store.root / "accounts/1/100000001/inventory.merged.good.json"
    inv = good_import.load_good(out)
    assert [c.key for c in inv.characters] == ["HuTao", "TravelerAnemo", "Xingqiu"]


# ---------- 天赋扣掉命座加成 ----------

def depot(skill_ids, burst_id, c3, c5):
    """Avatar.SkillDepot 的子集；c3/c5 是 ExtraLevel.Index（1 普攻、2 战技、9 爆发）。"""
    talents = [{}, {}, {"ExtraLevel": {"Index": c3, "Level": 3}}, {}, {"ExtraLevel": {"Index": c5, "Level": 3}}, {}]
    return {"SkillDepot": {"Skills": [{"Id": i} for i in skill_ids], "EnergySkill": {"Id": burst_id},
                           "Talents": talents}}


def char(constellation, skills):
    return SimpleNamespace(constellation=constellation,
                           skills=[SimpleNamespace(id=i, skill_type=t, level=lv) for i, t, lv in skills])


def test_talents_remove_constellation_bonus():
    chongyun = depot([10401, 10402], 10403, c3=9, c5=2)  # 重云：C3 加爆发，C5 加战技
    c = char(6, [(10401, 1, 8), (10402, 1, 12), (10403, 1, 13), (10406, 2, 1)])
    assert mihoyo.talents(c, chongyun).model_dump() == {"auto": 8, "skill": 9, "burst": 10}
    # 只解锁到 C3：只扣爆发
    c = char(4, [(10401, 1, 8), (10402, 1, 9), (10403, 1, 13)])
    assert mihoyo.talents(c, chongyun).model_dump() == {"auto": 8, "skill": 9, "burst": 10}
    # C2 不扣；没有元数据时保留接口原值
    c = char(2, [(10401, 1, 8), (10402, 1, 12), (10403, 1, 13)])
    assert mihoyo.talents(c, chongyun).model_dump() == {"auto": 8, "skill": 12, "burst": 13}
    assert mihoyo.talents(char(6, [(1, 1, 8), (2, 1, 12), (3, 1, 13)]), None).model_dump() == \
        {"auto": 8, "skill": 12, "burst": 13}
    # C3 加普攻（那维莱特这类）
    c = char(3, [(1, 1, 13), (2, 1, 9), (3, 1, 9)])
    assert mihoyo.talents(c, depot([1, 2], 3, c3=1, c5=9)).auto == 10


def test_talents_match_by_skill_id():
    # 神里绫华的冲刺「霰步」也是战斗天赋，排在爆发前面时按顺序取会错位，按 id 对应才对
    ayaka = depot([10024, 10018, 10013], 10019, c3=9, c5=2)
    c = char(0, [(10024, 1, 6), (10018, 1, 8), (10013, 1, 1), (10019, 1, 9)])
    assert mihoyo.talents(c, ayaka).model_dump() == {"auto": 6, "skill": 8, "burst": 9}


def test_fetch_inventory_uses_avatars(monkeypatch, tmp_path):
    client = FakeClient("c1")
    d = detail("行秋", "Hydro")
    d.id, d.constellation = 10000025, 6
    d.skills = [SimpleNamespace(id=i, skill_type=1, level=lv) for i, lv in ((10251, 6), (10252, 12), (10255, 13))]

    async def get(uid):
        return SimpleNamespace(characters=[d])

    client.get_genshin_detailed_characters = get
    monkeypatch.setattr(mihoyo, "make_client", lambda *a: client)
    inv = asyncio.run(mihoyo.fetch_inventory({}, 1, challenge_file=tmp_path / "c.json",
                                             avatars={10000025: depot([10251, 10252], 10255, c3=2, c5=9)}))
    assert inv.characters[0].talent.model_dump() == {"auto": 6, "skill": 9, "burst": 10}


def test_talents_of_protagonists_use_constellation_text():
    # 旅行者、奇偶没有元数据：按接口返回的当前元素命座文字扣（岩主 C3 加爆发、C5 加战技）
    def con(effect, on=True):
        return SimpleNamespace(effect=effect, activated=on)

    skills = [SimpleNamespace(id=i, skill_type=1, level=lv, name=n)
              for i, lv, n in ((1, 6, "异邦岩锋"), (2, 12, "星陨剑"), (3, 9, "岩潮叠嶂"))]
    c = SimpleNamespace(constellation=5, skills=skills, constellations=[
        con("岩潮叠嶂的岩嶂……"),
        con("<color=#FFD780FF>岩潮叠嶂</color>的技能等级提高3级。\\n至多提升至15级。"),
        con("「星陨剑」的技能等级提高3级。")])
    assert mihoyo.talents(c, None).model_dump() == {"auto": 6, "skill": 9, "burst": 6}
    c.constellations[2].activated = False  # 只到 C4
    assert mihoyo.talents(c, None).model_dump() == {"auto": 6, "skill": 12, "burst": 6}
