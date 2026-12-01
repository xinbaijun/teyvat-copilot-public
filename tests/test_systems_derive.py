"""体系表之外的来源（docs/TEAM_SYSTEM_PLANNER.md §11）：本地推算（全角色搜索、你的实战）、社区统计（homa）、AI 草稿。

不联网、不调真实大模型（llm.chat_json 换成假的），草稿目录由 conftest 指到临时目录。
"""

import json
from types import SimpleNamespace

import pytest
import yaml

from teyvat_copilot import llm
from teyvat_copilot.community import homa, snapshot
from teyvat_copilot.game.metadata import Metadata
from teyvat_copilot.systems import derive, propose
from teyvat_copilot.systems.catalog import SysSlot, System, check_systems, load_systems
from teyvat_copilot.systems.evaluate import Eval
from teyvat_copilot.systems.roster import roster_names


@pytest.fixture(scope="module")
def meta():
    return Metadata()


@pytest.fixture(scope="module")
def m(meta):
    return derive.Meta.load(meta, roster_names(meta))


def _sys(sid, *slots, family="蒸发"):
    return System(id=sid, name=sid, family=family, sources=({"title": "t"},),
                  slots=tuple(SysSlot(any_of=tuple(s), core=i == 0, role="主C" if i == 0 else "") for i, s in enumerate(slots)))


CURATED = [_sys("hutao", ["胡桃"], ["行秋", "夜兰"], ["钟离", "希诺宁"], ["枫原万叶", "班尼特"])]


def obs(names, w=1.0, tag="深渊 第 1 期 12-1 上半", cleared=True, kind="records"):
    return derive.TeamObs(frozenset(names), w, kind, tag, cleared)


# ---------- 公共工具 ----------

def test_meta_roles_and_family_inference(m):
    assert "主C" in m.roles["胡桃"] and m.element["胡桃"] == "火"
    assert m.role_of("钟离") in ("护盾", "辅助", "副C")
    assert derive.infer_family("胡桃", ["胡桃", "行秋", "钟离", "枫原万叶"], m, []) == "蒸发"
    assert derive.infer_family("刻晴", ["刻晴", "纳西妲", "钟离", "枫原万叶"], m, []) == "激化"
    assert derive.infer_family("刻晴", ["刻晴", "胡桃", "行秋", "钟离"], m, []) == "感电"  # 先看元素，不照搬「刻晴激化」
    assert derive.infer_family("荒泷一斗", ["荒泷一斗", "五郎", "云堇", "钟离"], m, []) == "岩"
    # 推不出反应时沿用人工整理体系的大类，再不行写直伤
    assert derive.infer_family("胡桃", ["胡桃", "钟离", "五郎", "云堇"], m, CURATED) == "蒸发"
    assert derive.infer_family("胡桃", ["胡桃", "钟离", "五郎", "云堇"], m, []) == "直伤"
    assert derive.combine(0.5, 0.5) == 0.75 and derive.combine(0.9, 0.9, 0.9) == 0.95
    assert [derive.confidence_label(c) for c in (0.8, 0.5, 0.2, None)] == ["高", "中", "低", ""]


# ---------- 你的实战 ----------

def test_records_cluster_core_slots_and_evidence(m):
    lineups = [
        obs(["胡桃", "行秋", "钟离", "枫原万叶"]),  # 人工整理体系能放下：只记佐证
        obs(["胡桃", "行秋", "钟离", "枫原万叶"], tag="剧诗 第 3 期 第 1 幕"),
        obs(["魈", "重云", "雷泽", "班尼特"]), obs(["魈", "重云", "雷泽", "班尼特"]),
        obs(["魈", "重云", "雷泽", "钟离"], cleared=False),  # 和种子差一个：钟离进班尼特的槽位
        obs(["甘雨", "香菱", "班尼特", "钟离"]),  # 只用过一次：不成体系
        obs(["旅行者", "重云", "雷泽", "班尼特"]),  # 不在全角色名单里：忽略
    ]
    out, ev = derive.from_records(lineups, m, CURATED)
    assert ev == {"hutao": ["你的实战用过 2 次（剧诗 1 次、深渊 1 次）"]}
    assert len(out) == 1
    s = out[0]
    assert s.origin == "derived" and s.kinds == ("records",) and s.slots[0].core and s.slots[0].any_of == ("魈",)
    assert s.name.startswith("常用队：魈") and s.family
    bennett = next(sl for sl in s.slots if "班尼特" in sl.any_of)
    assert bennett.any_of == ("班尼特", "钟离")  # 用得多的在前
    assert s.confidence == pytest.approx(min(0.7, 0.25 + 0.3 + 0.1))
    assert "3 次" in s.evidence[0] and "2 次满星" in s.evidence[0]
    assert not check_systems((s,), m.names, set())  # 推算体系也满足体系表的一致性规则


def test_derivation_is_deterministic(m):
    lineups = [obs(["魈", "重云", "雷泽", "班尼特"]), obs(["魈", "重云", "雷泽", "钟离"]),
               obs(["甘雨", "香菱", "班尼特", "钟离"]), obs(["甘雨", "香菱", "班尼特", "钟离"])]
    a = derive.derive_all(CURATED, m, lineups=lineups)
    b = derive.derive_all(CURATED, m, lineups=list(reversed(lineups)))
    assert a == b and len(a) == 3 and a[0].id == "hutao"


def test_each_source_is_capped(m):
    """每类来源最多 MAX_PER_SOURCE 个（按可信度），体系地图不会被常用队淹没。"""
    names = sorted(m.names)[:60]
    lineups = [obs(names[i:i + 4]) for i in range(0, 60, 4) for _ in range(3)]  # 15 支互不相交、各用 3 次
    out, _ = derive.from_records(lineups, m, [])
    assert len(out) == derive.MAX_PER_SOURCE


# ---------- 全角色搜索 ----------

ARCH = SimpleNamespace(id="arch_x", name="原型X", slots=[SimpleNamespace(role="主C", any_of=[]), SimpleNamespace(role="副C", any_of=["行秋"]),
                                                       SimpleNamespace(role="护盾", any_of=[]), SimpleNamespace(role="加伤", any_of=[])])


def _e(names, dps, arch="arch_x"):
    return Eval(tuple(names), arch, "原型X", dps, 1.0)


def test_search_groups_by_archetype_and_core(m):
    part = [_e(["胡桃", "行秋", "钟离", "枫原万叶"], 100), _e(["宵宫", "行秋", "钟离", "枫原万叶"], 95),
            _e(["宵宫", "行秋", "莱依拉", "班尼特"], 90), _e(["迪卢克", "行秋", "钟离", "班尼特"], 70),
            _e(["烟绯", "行秋", "钟离", "班尼特"], 50)]  # 不到最优的 60%：不看
    curated = [*CURATED, _sys("hutao_arch", ["胡桃"], ["行秋"], ["钟离"], ["枫原万叶"])]
    out, ev = derive.from_search([("深渊 12-1 上半", part)], {"arch_x": ARCH}, curated, m)
    assert set(ev) == {"hutao"} and "第 1 名" in ev["hutao"][0]  # 胡桃那支人工整理已经收了
    assert [s.name for s in out] == ["宵宫 · 原型X"]  # 迪卢克最好只有 70%（< 85%）：不推
    s = out[0]
    assert s.archetypes == ("arch_x",) and s.slots[0].any_of == ("宵宫",) and s.slots[0].core
    assert s.slots[2].any_of == ("钟离", "莱依拉") and s.slots[3].any_of == ("枫原万叶", "班尼特")
    assert s.confidence <= derive.SEARCH_CAP and s.origin == "derived" and s.kinds == ("search",)
    assert "第 2 名" in s.evidence[0] and "95%" in s.evidence[0]


# ---------- 全服统计（homa） ----------

def _usage(meta, teams, total=5000):
    ids = {a["Name"]: i for i, a in meta.avatars().items()}
    rows = [([ids[n] for n in t], c) for t, c in teams]
    a = homa.AbyssStats(schedule_id=125, record_total=total + 100, abyss_total=total, updated_at="2026-11-01 04:00",
                        fetched_at="2026-11-11T00:00:00", teams={12: {"up": rows, "down": []}})
    return homa.Usage(a, None, {i: a["Name"] for i, a in meta.avatars().items()})


def test_homa_mining_from_fixture(meta, m):
    u = _usage(meta, [(["胡桃", "行秋", "钟离", "枫原万叶"], 400), (["那维莱特", "芙宁娜", "希诺宁", "枫原万叶"], 300),
                      (["那维莱特", "芙宁娜", "白术", "枫原万叶"], 100), (["甘雨", "香菱", "班尼特", "钟离"], 10)])
    teams, total, where = derive.homa_teams(snapshot.homa_from_stats(u.abyss), u.name)
    assert total == 5000 and "第 125 期" in where and "本机同步" in where and len(teams) == 4
    out, ev = derive.from_homa(teams, total, where, m, CURATED, homa.SOURCE_URL)
    assert "1000" not in json.dumps(ev) and "出场 400 次（样本 5000 份" in ev["hutao"][0]
    assert len(out) == 1  # 甘雨那支只占 0.2%：不够
    s = out[0]
    assert s.origin == "community" and s.kinds == ("homa",) and s.slots[0].any_of == ("那维莱特",)
    assert any(sl.any_of == ("希诺宁", "白术") for sl in s.slots)
    assert s.confidence == pytest.approx(min(0.8, 0.35 + 3 * 400 / 5000), abs=0.01)
    assert s.sources[0]["url"] == homa.SOURCE_URL
    small, _ = derive.from_homa(teams, 1000, where, m, CURATED)  # 样本小（< 2000）：打八折
    assert small[0].confidence == pytest.approx(0.8 * 0.8)
    assert s.family == "水" and s.name == "那维莱特 · 水"  # 双水、没有反应：按元素算纯水
    assert derive.homa_teams(None, u.name) == ([], 0, "")


# ---------- 合并：人工整理优先 ----------

def test_merge_never_overrides_curated(m):
    curated = list(load_systems())
    before = {s.id: s.slots for s in curated}
    hutao = next(s for s in curated if s.id == "hutao_vape")
    team = frozenset(sl.any_of[0] for sl in hutao.slots)
    dup = replace_id(derive._build([obs(team)], m, curated, "records"), "dup", conf=0.9)
    a = replace_id(derive._build([obs(["魈", "重云", "雷泽", "班尼特"])], m, curated, "records"), "a", conf=0.5)
    b = replace_id(derive._build([obs(["魈", "重云", "雷泽", "班尼特"], kind="homa")], m, curated, "homa"), "b", conf=0.4)
    out = derive.merge(curated, [dup, a, b], [{"hutao_vape": ["佐证"]}])
    assert out[:len(curated)] == [s if s.id != "hutao_vape" else out[curated.index(hutao)] for s in curated]
    assert {s.id: s.slots for s in out[:len(curated)]} == before  # 名单不变
    got = next(s for s in out if s.id == "hutao_vape")
    assert got.origin == "curated" and "佐证" in got.evidence and dup.evidence[0] in got.evidence
    extra = out[len(curated):]
    assert [s.id for s in extra] == ["a"]  # 同一支队伍的两个来源合成一个
    assert extra[0].kinds == ("records", "homa") and extra[0].confidence == derive.combine(0.5, 0.4)
    assert extra[0].origin == "derived"  # 有本地依据就算本地推算


def replace_id(s, sid, conf):
    from dataclasses import replace

    return replace(s, id=sid, confidence=conf, evidence=(f"依据 {sid}",), sources=({"title": sid},))


def test_merge_renames_name_clash_and_orders_by_family(m):
    curated = [*CURATED, _sys("x", ["魈"], ["重云"], ["雷泽"], ["钟离"], family="风")]
    s = System(id="auto_1", name="hutao", family="风", origin="derived", confidence=0.5, sources=({"title": "t"},),
               slots=tuple(SysSlot(any_of=(n,), core=i == 0) for i, n in enumerate(["魈", "重云", "雷泽", "班尼特"])))
    out = derive.merge(curated, [s])
    assert out[-1].name == "hutao（重云/雷泽/班尼特）"


# ---------- AI 草稿 ----------

GOOD = {"name": "测试火伤", "family": "蒸发", "targets": "single", "note": "一句话", "cited": [1],
        "slots": [{"role": "主C", "core": True, "any_of": ["宵宫"]}, {"role": "挂水", "any_of": ["夜兰", "行秋"]},
                  {"role": "增益", "any_of": ["班尼特"]}, {"role": "生存", "any_of": ["莱依拉", "钟离"]}]}


def test_ai_validation_marks_instead_of_dropping(m):
    bad = [
        {**GOOD, "name": "名字错", "slots": [{**GOOD["slots"][0], "any_of": ["宵宫宫"]}, *GOOD["slots"][1:]]},
        {**GOOD, "name": "三个槽", "slots": GOOD["slots"][:3]},
        {**GOOD, "name": "两个核心", "slots": [GOOD["slots"][0], {**GOOD["slots"][1], "core": True}, *GOOD["slots"][2:]]},
        {**GOOD, "name": "元素不对", "family": "激化"},
        {**GOOD, "name": "凑不齐", "slots": [{"core": True, "any_of": ["宵宫"]}, *[{"any_of": ["班尼特"]}] * 3]},
        {**GOOD, "name": "重复", "slots": [{"core": True, "any_of": ["胡桃"]}, {"any_of": ["行秋"]}, {"any_of": ["钟离"]},
                                          {"any_of": ["枫原万叶"]}]},
        "不是对象",
    ]
    props = propose.check({"systems": [GOOD, *bad]}, m, CURATED)
    assert [p.errors for p in props][0] == [] and props[0].system.confidence == propose.AI_CONFIDENCE
    errs = {p.system.name: "；".join(p.errors) for p in props[1:]}
    assert "宵宫宫" in errs["名字错"] and "应为 4" in errs["三个槽"] and "只有一个 core" in errs["两个核心"]
    assert "草" in errs["元素不对"] and "凑不出 4 个" in errs["凑不齐"] and "人工整理的「hutao」重复" in errs["重复"]
    assert "条目不是对象" in errs["（没有名字）"]
    assert propose.check({"oops": 1}, m, CURATED)[0].errors == ["输出里没有 systems 列表"]


def test_ai_propose_retries_once_then_writes_reviewable_drafts(m, monkeypatch, tmp_path):
    calls = []
    bad = {**GOOD, "name": "要改", "slots": GOOD["slots"][:3]}

    def fake(messages, **kw):
        calls.append(messages)
        return {"systems": [GOOD, bad]}  # 第二次还是不对：保留并标 invalid

    monkeypatch.setattr(llm, "chat_json", fake)
    from teyvat_copilot.rag.corpus import Chunk
    from teyvat_copilot.rag.search import Index

    idx = Index([Chunk(id="c1", title="宵宫/攻略·阵容搭配", text="队伍类型：蒸发 宵宫 夜兰 班尼特", kind="guide", source="BWIKI",
                       url="https://wiki.biligame.com/ys/宵宫/攻略", characters=["宵宫"], license="CC BY-NC-SA 4.0")])
    props, hits, notes = propose.propose(m, CURATED, focus=["宵宫"], index=idx)
    assert len(calls) == 2 and "槽位数 3" in calls[1][-1]["content"]  # 问题发回去让模型改一次
    assert "参考资料" in calls[0][1]["content"] and "宵宫" in calls[0][1]["content"]
    entries = propose.to_entries(props, hits, "fake-model", "2026-11-11 10:00")
    f = propose.write(entries, tmp_path / "ai.yaml")
    data = yaml.safe_load(f.read_text(encoding="utf-8"))
    assert [e["review"] for e in data["systems"]] == ["draft", "draft"]
    assert "invalid" not in data["systems"][0] and "槽位数 3" in data["systems"][1]["invalid"]
    assert "未经人工审核" in data["systems"][0]["sources"][0]["title"]
    assert data["systems"][0]["sources"][1]["url"].startswith("https://wiki.biligame.com/")  # 只存出处，不存原文
    assert "队伍类型" not in f.read_text(encoding="utf-8")
    # 加载：没通过校验的不进体系规划；rejected 的不显示；重新生成只替换 draft
    loaded = derive.load_drafts(f)
    merged = derive.merge(CURATED, loaded)
    assert [s.name for s in merged] == ["hutao", "测试火伤"] and merged[-1].origin == "ai"
    data["systems"][0]["review"] = "rejected"
    f.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    assert [s.name for s in derive.merge(CURATED, derive.load_drafts(f))] == ["hutao"]
    propose.write(entries[1:], f)
    again = yaml.safe_load(f.read_text(encoding="utf-8"))["systems"]
    assert [(e["name"], e["review"]) for e in again] == [("测试火伤", "rejected"), ("要改", "draft")]


def test_ai_needs_llm_but_app_works_without(monkeypatch):
    from teyvat_copilot.service import ServiceError
    from teyvat_copilot.service import systems as svc

    monkeypatch.setattr(llm, "available", lambda: False)
    with pytest.raises(ServiceError) as e:
        svc.propose_ai()
    assert e.value.code == "llm_not_configured"
    assert derive.load_drafts() == []  # 没有草稿文件：体系规划照常
    (derive.user_dir()).mkdir(parents=True, exist_ok=True)
    derive.drafts_file().write_text("systems: [oops", encoding="utf-8")
    assert derive.load_drafts() == []  # 坏文件当没有
