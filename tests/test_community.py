import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

from teyvat_copilot import cli, config
from teyvat_copilot.advisor import local
from teyvat_copilot.advisor.profile import build_profiles
from teyvat_copilot.community import enka, homa
from teyvat_copilot.community.net import USER_AGENT, Fetcher, SourceError
from teyvat_copilot.gacha.gaps import find_gaps
from teyvat_copilot.gacha.schema import GachaItem, GachaResult
from teyvat_copilot.game import scenes
from teyvat_copilot.game.metadata import Metadata
from teyvat_copilot.game.names import Names
from teyvat_copilot.models import Artifact, Character, Inventory, Weapon

import test_advisor

FIXTURES = Path(__file__).parent / "fixtures" / "community"
HOMA = json.loads((FIXTURES / "homa.json").read_text(encoding="utf-8"))
ENKA = json.loads((FIXTURES / "enka.json").read_text(encoding="utf-8"))
NOW = datetime(2026, 11, 9, tzinfo=timezone.utc)


def avatar(i, name, skills=(), burst=None):
    return {"Id": i, "Name": name, "Quality": 5, "Weapon": 13, "FetterInfo": {"VisionBefore": "火"},
            "SkillDepot": {"Skills": [{"Id": s} for s in skills], "EnergySkill": {"Id": burst} if burst else {},
                           "Inherents": []}}


DATA = {
    "Avatar": {"10000046": avatar(10000046, "胡桃", (10461, 10462), 10463), "10000025": avatar(10000025, "行秋"),
               "10000060": avatar(10000060, "夜兰"), "10000030": avatar(10000030, "钟离")},
    "Weapon": [{"Id": 13501, "Name": "护摩之杖"}, {"Id": 11401, "Name": "祭礼剑"}],
    "ReliquarySet": [{"SetId": 15006, "Name": "炽烈的炎之魔女"}],
    "EN/Avatar": {"10000046": avatar(10000046, "Hu Tao"), "10000025": avatar(10000025, "Xingqiu"),
                  "10000060": avatar(10000060, "Yelan"), "10000030": avatar(10000030, "Zhongli")},
    "EN/Weapon": [{"Id": 13501, "Name": "Staff of Homa"}, {"Id": 11401, "Name": "Sacrificial Sword"}],
    "EN/ReliquarySet": [{"SetId": 15006, "Name": "Crimson Witch of Flames"}],
}


def meta() -> Metadata:
    return Metadata(loader=lambda name: DATA[name])


def homa_client(calls: list, fail: int | None = None) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if fail is not None:
            return httpx.Response(fail, text="blocked")
        return httpx.Response(200, json=HOMA[request.url.path.lstrip("/")])
    return httpx.Client(transport=httpx.MockTransport(handler))


def synced(tmp_path, calls=None):
    return homa.sync(Fetcher("胡桃数据库", homa_client(calls if calls is not None else []), interval=0),
                     root=tmp_path, now=NOW)


def usage(tmp_path) -> homa.Usage:
    synced(tmp_path)
    return homa.Usage.load(meta().avatars(), tmp_path)


# ---------- 胡桃数据库 ----------

def test_homa_sync_parses_and_caches(tmp_path):
    calls = []
    abyss, theater, fetched = synced(tmp_path, calls)
    assert fetched and len(calls) == 6
    assert all(r.headers["User-Agent"] == USER_AGENT and r.url.params["Last"] == "false" for r in calls)
    assert calls[0].url.host == "homa.snaphutaorp.org"
    assert (abyss.schedule_id, abyss.record_total, abyss.abyss_total) == (124, 900, 400)
    assert abyss.updated_at.startswith("2026-11")
    assert abyss.utilization[12][10000060] == 0.7 and abyss.holding[10000025] == 0.9
    assert abyss.constellations[10000046][:2] == [0.8, 0.1]  # 按命座排序
    assert abyss.teams[12]["up"][0] == ([10000025, 10000030, 10000046, 10000060], 20)
    assert abyss.teams[12]["down"][0][0] == [10000025, 10000030, 10000046, 10000060]  # 队伍成员排过序
    assert (theater.schedule_id, theater.record_total, theater.rates[10000060]) == (31, 1700, 0.6)

    # 2 小时内不重复请求；force 时重新拉
    _, _, again = homa.sync(Fetcher("x", homa_client(calls), interval=0), root=tmp_path, now=NOW + timedelta(hours=1))
    assert not again and len(calls) == 6
    _, _, forced = homa.sync(Fetcher("x", homa_client(calls), interval=0), root=tmp_path, force=True,
                             now=NOW + timedelta(hours=1))
    assert forced and len(calls) == 12


def test_homa_stops_on_http_error_without_retry(tmp_path):
    calls = []
    with pytest.raises(SourceError, match="HTTP 403.*不会重试"):
        homa.sync(Fetcher("胡桃数据库", homa_client(calls, fail=403), interval=0), root=tmp_path, now=NOW)
    assert len(calls) == 1 and not list(tmp_path.iterdir())


def test_homa_bad_retcode(tmp_path):
    bad = {**HOMA, "Statistics/Overview": {"retcode": 1, "message": "err", "data": None}}

    def handler(request):
        return httpx.Response(200, json=bad[request.url.path.lstrip("/")])
    with pytest.raises(SourceError, match="深渊概览"):
        homa.sync(Fetcher("x", httpx.Client(transport=httpx.MockTransport(handler)), interval=0), root=tmp_path, now=NOW)


def test_usage_notes_and_teams(tmp_path):
    u = usage(tmp_path)
    assert u.note("胡桃") == "全服深渊第 124 期 12 层使用率 50%、持有率 50%、剧诗第 31 期备选率 30%"
    assert u.note("钟离") == "全服深渊第 124 期 12 层使用率 55%"
    assert u.note("不存在") == ""
    assert u.team_count(["夜兰", "胡桃", "钟离", "行秋"], 12, "up") == 20  # 顺序无关
    assert u.team_count(["夜兰", "胡桃", "钟离", "行秋"], 11, "up") is None
    assert u.top_teams(12, "up", "旅行者（风）") == [(["旅行者", "行秋", "钟离", "胡桃"], 3)]
    assert "样本 400 份深渊记录（共上传 900 份）" in u.sample_text()


def test_annotate_advice_does_not_touch_scores(tmp_path):
    """用 test_advisor 的假账号跑一次本地配队，带统计和不带统计的分数、队伍完全一样，只多了标注。"""
    m = test_advisor.meta()
    names = {int(k): a["Name"] for k, a in test_advisor.AVATARS.items()}
    profiles, _ = build_profiles(test_advisor.inventory(), m)
    scene = scenes.abyss(m, (12,), now=test_advisor.NOW)
    plain = local.advise(scene, profiles)
    up, down = plain.teams
    ids = {n: i for i, n in names.items()}
    stats = homa.AbyssStats(schedule_id=124, record_total=900, abyss_total=400, updated_at="", fetched_at="",
                            utilization={12: {ids[up.members[0]]: 0.42}},
                            teams={12: {"up": [(sorted(ids[x] for x in up.members), 20)], "down": []}})
    u = homa.Usage(stats, None, names)
    adv = local.advise(scene, profiles, usage=u)
    assert [(t.members, t.score) for t in adv.teams] == [(t.members, t.score) for t in plain.teams]
    assert "全服出场率 5.0%（12 层上半出场 20 次 / 400 份记录）" in adv.teams[0].reason
    assert "不在全服 12 层下半常见队伍里" in adv.teams[1].reason
    assert any("统计是深渊第 124 期的，这次推荐的是第 2 期" in w for w in adv.warnings)
    assert any("样本 400 份深渊记录" in w and "不参与打分" in w for w in adv.warnings)
    assert any("胡桃数据库" in s for s in adv.sources)


def test_annotate_theater_and_gacha(tmp_path):
    u = usage(tmp_path)
    from teyvat_copilot.advisor.schema import Advice, TeamPlan

    adv = Advice(mode="local", scene="剧诗", teams=[TeamPlan(part="剧诗", members=["胡桃", "夜兰", "行秋", "钟离"])])
    u.annotate_advice(adv, scenes.Scene(kind="theater", title="幻想真境剧诗 第 31 期"))
    assert adv.teams[0].reason == "；全服剧诗备选率：胡桃 30%、夜兰 60%"
    assert "1700 份记录" in adv.warnings[0]

    r = GachaResult(mode="local", items=[GachaItem(target="夜兰", banner="b", verdict="抽", reason="能补缺口"),
                                         GachaItem(target="护摩之杖", banner="b", kind="武器", verdict="跳过")])
    u.annotate_gacha(r)
    assert r.items[0].reason == "能补缺口。全服深渊第 124 期 12 层使用率 70%、剧诗第 31 期备选率 60%"
    assert r.items[1].reason == "" and r.warnings and r.sources


def test_gaps_usage_note_only_on_named_characters():
    class Fake:
        def note(self, name):
            return "全服使用率 99%" if name == "行秋" else ""

    plain = {g.target: g.reason for g in find_gaps({})}
    noted = {g.target: g.reason for g in find_gaps({}, Fake())}
    assert noted["行秋"] == plain["行秋"] + "；全服使用率 99%"
    assert all(noted[k] == v for k, v in plain.items() if k != "行秋")


def test_homa_switch_defaults_off(monkeypatch):
    assert not config.enabled("community.homa")
    with pytest.raises(ValueError, match="on / off"):
        config.set_value("community.homa", "yes")
    config.set_value("community.homa", "on")
    assert config.enabled("community.homa")
    monkeypatch.setenv("TC_COMMUNITY_HOMA", "off")
    assert not config.enabled("community.homa")


def test_stats_sync_refuses_when_off(monkeypatch):
    def boom(*a, **kw):
        raise AssertionError("开关关闭时不应该发请求")
    monkeypatch.setattr(homa, "sync", boom)
    with pytest.raises(SystemExit, match="community.homa on"):
        cli.cmd_stats_sync(type("A", (), {"force": False})())
    assert cli._usage(meta()) is None


# ---------- Enka 展柜 ----------

def enka_client(calls: list, status: int = 200, body=None) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(status, json=body if body is not None else ENKA)
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_enka_to_inventory():
    inv, warnings = enka.to_inventory(ENKA, meta())
    hu, traveler = inv.characters
    assert (hu.key, hu.level, hu.ascension, hu.constellation) == ("胡桃", 90, 6, 2)
    assert hu.talent.model_dump() == {"auto": 10, "skill": 9, "burst": 8}  # 不含命座加成
    assert (traveler.key, traveler.level, traveler.ascension, traveler.constellation) == ("TravelerAnemo", 80, 5, 0)
    assert traveler.talent.model_dump() == {"auto": 6, "skill": 8, "burst": 4}
    homa_w, sword = inv.weapons
    assert (homa_w.key, homa_w.level, homa_w.ascension, homa_w.refinement, homa_w.location) == ("护摩之杖", 90, 6, 1, "胡桃")
    assert (sword.refinement, sword.location) == (3, "Traveler")
    flower, goblet = inv.artifacts
    assert (flower.setKey, flower.slotKey, flower.level, flower.mainStatKey) == ("炽烈的炎之魔女", "flower", 20, "hp")
    assert [(s.key, s.value) for s in flower.substats] == [("critRate_", 10.5), ("critDMG_", 21.0)]
    assert (goblet.slotKey, goblet.level, goblet.mainStatKey) == ("goblet", 16, "pyro_dmg_")
    assert any("10000999" in w for w in warnings) and any("99999" in w for w in warnings)

    good = Names.load(meta()).to_good(inv)
    assert [c.key for c in good.characters] == ["HuTao", "TravelerAnemo"]
    assert good.weapons[0].key == "StaffOfHoma" and good.artifacts[0].setKey == "CrimsonWitchOfFlames"
    assert good.artifacts[0].location == "HuTao"


def test_enka_closed_showcase():
    with pytest.raises(SourceError, match="展柜没有公开"):
        enka.to_inventory({"uid": "100000001", "playerInfo": {}, "ttl": 60}, meta())


def test_enka_fetch_respects_ttl(tmp_path):
    calls = []
    f = Fetcher("Enka.Network", enka_client(calls), interval=0)
    data, fetched = enka.fetch("100000001", f, tmp_path, now=1000.0)
    assert fetched and len(calls) == 1 and data["region"] == "CN"
    assert calls[0].url.path == "/api/uid/100000001/" and calls[0].headers["User-Agent"] == USER_AGENT
    _, fetched = enka.fetch("100000001", f, tmp_path, now=1059.0)  # ttl=60 内读缓存
    assert not fetched and len(calls) == 1
    _, fetched = enka.fetch("100000001", f, tmp_path, now=1061.0)
    assert fetched and len(calls) == 2


@pytest.mark.parametrize("status, why", [(424, "游戏维护"), (429, "限流"), (404, "玩家不存在")])
def test_enka_errors_stop(tmp_path, status, why):
    calls = []
    f = Fetcher("Enka.Network", enka_client(calls, status, {}), interval=0, messages=enka.STATUS)
    with pytest.raises(SourceError, match=why):
        enka.fetch("100000001", f, tmp_path)
    assert len(calls) == 1 and not enka.cache_file("100000001", tmp_path).exists()
    with pytest.raises(SourceError, match="格式不对"):
        enka.fetch("12ab", f, tmp_path)
    assert len(calls) == 1


def test_enka_overlay_and_write_merged(store):
    base = Inventory(characters=[Character(key="HuTao", level=80), Character(key="Xingqiu", level=90)],
                     weapons=[Weapon(key="DragonsBane", location="HuTao"), Weapon(key="SacrificialSword", location="Xingqiu")],
                     artifacts=[Artifact(setKey="X", slotKey="flower", mainStatKey="hp", location="HuTao")])
    shown = Names.load(meta()).to_good(enka.to_inventory(ENKA, meta())[0])
    out = enka.overlay(base, shown)
    assert [(c.key, c.level) for c in out.characters] == [("Xingqiu", 90), ("HuTao", 90), ("TravelerAnemo", 80)]
    assert [w.key for w in out.weapons] == ["SacrificialSword", "StaffOfHoma", "SacrificialSword"]
    assert all(a.setKey == "CrimsonWitchOfFlames" for a in out.artifacts)

    # 只有展柜（朋友的 UID）：合并结果就是展柜；米游社同步更新时不用旧展柜覆盖
    p = store.profile_for_uid("100000001")
    p.dir.mkdir(parents=True, exist_ok=True)
    (p.dir / cli.ENKA_FILE).write_text(shown.model_dump_json(), encoding="utf-8")
    assert [c.key for c in Inventory.model_validate_json(cli.write_merged(p, Names.load(meta())).read_text()).characters] \
        == ["HuTao", "TravelerAnemo"]
    p.mihoyo_file.write_text(base.model_dump_json(), encoding="utf-8")
    p.scanned_file.write_text(Inventory(weapons=[Weapon(key="StaffOfHoma")]).model_dump_json(), encoding="utf-8")
    old = p.dir / cli.ENKA_FILE
    os.utime(old, (1, 1))
    merged = Inventory.model_validate_json(cli.write_merged(p, Names.load(meta())).read_text())
    assert [(c.key, c.level) for c in merged.characters] == [("HuTao", 80), ("Xingqiu", 90)]
    os.utime(old, None)
    merged = Inventory.model_validate_json(cli.write_merged(p, Names.load(meta())).read_text())
    assert ("HuTao", 90) in [(c.key, c.level) for c in merged.characters]
    # 背包以 GOOD 导入为准；展柜里胡桃拿着护摩、米游社里行秋拿着祭礼剑，扫描里没有的装备补进来
    # （扫描里那把 Lv.1 的护摩在背包里，和展柜里 Lv.90 的不是同一把）
    assert [(w.key, w.location) for w in merged.weapons] == [
        ("StaffOfHoma", ""), ("SacrificialSword", "Xingqiu"), ("StaffOfHoma", "HuTao"), ("SacrificialSword", "Traveler")]
