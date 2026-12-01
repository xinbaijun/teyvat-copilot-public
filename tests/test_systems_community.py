"""体系来源扩充第二期（docs/TEAM_SYSTEM_PLANNER.md §11.10）：随包的社区快照（胡桃数据库、KQM gcsim 库）、默认开、
AI 草稿的审核接口和后台任务、转成人工整理、「新成型」提示。

不联网（快照的下载用 MockTransport）、不调真实大模型（llm.chat_json 换成假的）。
"""

import json
import random
import sys

import httpx
import pytest
import yaml

from teyvat_copilot import cli, config
from teyvat_copilot.community import homa, snapshot
from teyvat_copilot.community.net import Fetcher
from teyvat_copilot.game.metadata import Metadata
from teyvat_copilot.game.names import Names
from teyvat_copilot.systems import derive, promote
from teyvat_copilot.systems.catalog import SysSlot, System, check_systems, load_systems
from teyvat_copilot.systems.roster import roster_names


@pytest.fixture(scope="module")
def meta():
    return Metadata()


@pytest.fixture(scope="module")
def m(meta):
    return derive.Meta.load(meta, roster_names(meta))


@pytest.fixture(scope="module")
def ids(meta):
    return {a["Name"]: i for i, a in meta.avatars().items()}


# 公开仓库暂不带社区快照（授权未确认），没有快照时跳过用到它的测试
needs_snapshots = pytest.mark.skipif(snapshot.load_homa() is None or snapshot.load_kqm() is None,
                                     reason="没有随包的社区队伍快照（game/bundled/community/）")


def _mock(handler) -> Fetcher:
    return Fetcher("测试", client=httpx.Client(transport=httpx.MockTransport(handler)), interval=0)


# ---------- 胡桃数据库快照 ----------

def _homa_raw(ids):
    def item(names):
        return ",".join(str(ids[n]) for n in reversed(names))

    overview = {"retcode": 0, "data": {"ScheduleId": 124, "RecordTotal": 884, "SpiralAbyssTotal": 401,
                                       "Timestamp": 1794387900000}}
    teams = {"retcode": 0, "data": [
        {"Floor": 11, "Up": [{"Item": item(["胡桃", "行秋", "钟离", "枫原万叶"]), "Rate": 99}], "Down": []},
        {"Floor": 12, "Up": [{"Item": item(["那维莱特", "芙宁娜", "希诺宁", "枫原万叶"]), "Rate": 30},
                             {"Item": item(["胡桃", "行秋", "钟离", "枫原万叶"]), "Rate": 45},
                             {"Item": item(["胡桃", "行秋", "钟离"]), "Rate": 7}],  # 3 人：丢掉
         "Down": [{"Item": item(["甘雨", "香菱", "班尼特", "钟离"]), "Rate": 5}]}]}
    return overview, teams


def test_homa_snapshot_keeps_only_aggregated_teams(ids, tmp_path):
    ov, teams = _homa_raw(ids)
    snap = snapshot.homa_from_raw(ov, teams, snapshot.datetime(2026, 11, 11, 9, 0, tzinfo=snapshot.timezone.utc), top=1)
    assert snap.schedule_id == 124 and snap.abyss_total == 401 and snap.record_total == 884
    assert list(snap.teams) == [12]  # 只留 12 层
    assert snap.teams[12]["up"] == [(sorted([ids[n] for n in ("胡桃", "行秋", "钟离", "枫原万叶")]), 45)]  # 按次数、前 top 支
    assert snap.fetched_at == "2026-11-11 17:00" and snap.terms and "非商业" in snap.terms
    f = snapshot.write(snap, snapshot.HOMA_FILE, tmp_path)
    assert snapshot.load_homa(tmp_path) == snap
    data = json.loads(f.read_text(encoding="utf-8"))
    assert set(data) == {"source", "source_url", "terms", "schedule_id", "abyss_total", "record_total", "updated_at",
                         "fetched_at", "teams"}  # 没有使用率、持有率等其他统计
    (tmp_path / snapshot.HOMA_FILE).write_text("{坏文件", encoding="utf-8")
    assert snapshot.load_homa(tmp_path) is None


def test_fetch_homa_requests_two_endpoints(ids):
    ov, teams = _homa_raw(ids)
    seen = []

    def handler(req):
        seen.append(req.url.path)
        return httpx.Response(200, json=ov if req.url.path.endswith("Overview") else teams)

    snap = snapshot.fetch_homa(_mock(handler))
    assert seen == ["/Statistics/Overview", "/Statistics/Team/Combination"]
    assert len(snap.teams[12]["up"]) == 2 and len(snap.teams[12]["down"]) == 1


# ---------- KQM gcsim 库快照 ----------

CONFIG = 'raidenshogun char lvl=90/90 cons=2 talent=9,9,9;\nxiangling char lvl=90/90 cons=6 talent=9,9,9;\n' \
         'options iteration=1000; # 配置原文：SECRET-CONFIG-TEXT'


def _entry(i, names, dps=50000.5, valid=True, config=CONFIG, desc="Raiden national. " * 10, date=1794137867):
    return {"_id": f"e{i}", "config": config, "description": desc, "submitter": "someone", "create_date": date,
            "is_db_valid": valid, "summary": {"team": [{"name": n} for n in names], "mean_dps_per_target": dps,
                                              "target_count": 1}}


def test_kqm_keymap_and_parse(meta):
    km = snapshot.kqm_keymap(Names.load(meta))
    assert km["raidenshogun"] == "雷电将军" and km["kamisatoayaka"] == "神里绫华" and km["xiangling"] == "香菱"
    assert snapshot.kqm_name("luminecryo", km) == "旅行者" and snapshot.kqm_name("nobody", km) is None
    entries = [_entry(1, ["raidenshogun", "xiangling", "xingqiu", "bennett"]),
               _entry(1, ["raidenshogun", "xiangling", "xingqiu", "bennett"]),  # 重复 id
               _entry(2, ["raidenshogun", "xiangling", "xingqiu"]),  # 3 人
               _entry(3, ["raidenshogun", "xiangling", "xingqiu", "bennett"], valid=False),
               _entry(4, ["raidenshogun", "xiangling", "xingqiu", "bennett"], dps=0),
               _entry(5, ["raidenshogun", "xiangling", "xingqiu", "mysterykey"]), "not a dict"]
    teams, skipped, unmapped = snapshot.kqm_parse(entries, km)
    assert [t.id for t in teams] == ["e5", "e1"]  # 新的在前（同一天按 id 倒序）
    t = teams[1]
    assert t.members == ["雷电将军", "香菱", "行秋", "班尼特"] and t.cons == [2, 6, 0, 0] and t.dps == 50000
    assert t.url == "https://db.kqm.gg/db/e1" and t.date == "2026-11-08" and t.submitter == "someone"
    assert len(t.note) <= snapshot.KQM_NOTE + 1 and t.note.endswith("…")
    assert skipped == {"不是 4 人队": 1, "库里标了无效": 1, "没有 DPS": 1, "格式不对": 1}
    assert unmapped == {"mysterykey"} and teams[0].members[3] == "mysterykey"
    assert "config" not in t.model_dump() and "SECRET" not in t.model_dump_json()


def test_fetch_kqm_pages_and_never_stores_config(meta, tmp_path):
    km = snapshot.kqm_keymap(Names.load(meta))
    pool = [_entry(i, ["raidenshogun", "xiangling", "xingqiu", "bennett"]) for i in range(5)]
    queries = []

    def handler(req):
        q = json.loads(req.url.params["q"])
        queries.append(q)
        return httpx.Response(200, json={"data": pool[q["skip"]:q["skip"] + q["limit"]]})

    snap = snapshot.fetch_kqm(km, _mock(handler), limit=4)
    assert [(q["skip"], q["limit"]) for q in queries] == [(0, 4)]
    assert snap.scanned == 4 and len(snap.teams) == 4
    monkey = snapshot.KQM_PAGE
    try:
        snapshot.KQM_PAGE = 2
        queries.clear()
        snap = snapshot.fetch_kqm(km, _mock(handler), limit=10)
    finally:
        snapshot.KQM_PAGE = monkey
    assert [(q["skip"], q["limit"]) for q in queries] == [(0, 2), (2, 2), (4, 2)]  # 第三页不满：停
    assert snap.scanned == 5
    f = snapshot.write(snap, snapshot.KQM_FILE, tmp_path)
    text = f.read_text(encoding="utf-8")
    assert "SECRET-CONFIG-TEXT" not in text and "cons=" not in text and "\"config\"" not in text
    assert snapshot.load_kqm(tmp_path) == snap
    with pytest.raises(snapshot.SourceError):
        snapshot.fetch_kqm(km, _mock(lambda req: httpx.Response(200, json={"oops": 1})))


# ---------- 随包快照：小、带出处、推算确定 ----------

@needs_snapshots
def test_bundled_snapshots_are_small_attributed_and_mapped(m):
    h, k = snapshot.load_homa(), snapshot.load_kqm()
    assert h is not None and k is not None
    for name in (snapshot.HOMA_FILE, snapshot.KQM_FILE):
        assert (snapshot.SNAP_DIR / name).stat().st_size < 300_000
    assert h.terms and h.source_url.startswith("https://") and h.abyss_total > 0 and h.teams.get(12)
    assert k.terms and "配置" in k.terms and k.teams and not k.unmapped
    assert all(len(t.members) == 4 and len(t.cons) == 4 and t.dps > 0 for t in k.teams)
    known = m.names | {"旅行者"}
    assert sum(set(t.members) <= known for t in k.teams) > 0.9 * len(k.teams)  # 中文名都映射上了
    raw = (snapshot.SNAP_DIR / snapshot.KQM_FILE).read_text(encoding="utf-8")
    assert "\"config\"" not in raw and " char lvl=" not in raw


@needs_snapshots
def test_bundled_snapshots_derive_deterministically(meta, m):
    curated = list(load_systems())
    h, k = snapshot.load_homa(), snapshot.load_kqm()
    names = {i: a["Name"] for i, a in meta.avatars().items()}
    obs, total, where = derive.homa_teams(h, lambda i: names.get(i, str(i)), bundled=True)
    assert "随程序发布的快照" in where and total == h.abyss_total
    a1, ev1 = derive.from_homa(obs, total, where, m, curated, homa.SOURCE_URL)
    shuffled = list(obs)
    random.Random(7).shuffle(shuffled)
    a2, ev2 = derive.from_homa(shuffled, total, where, m, curated, homa.SOURCE_URL)
    assert a1 == a2 and ev1 == ev2
    b1, kev1 = derive.from_kqm(k.teams, m, curated, "KQM", k.source_url)
    teams = list(k.teams)
    random.Random(3).shuffle(teams)
    b2, kev2 = derive.from_kqm(teams, m, curated, "KQM", k.source_url)
    assert b1 == b2 and kev1 == kev2
    assert b1 and all(s.origin == "sim" and s.kinds == ("kqm",) and 0 < s.confidence <= derive.KQM_CAP for s in b1)
    assert all(s.sources[0]["url"].startswith("https://db.kqm.gg/db/") for s in b1)
    assert all(s.origin == "community" for s in a1)
    # 推算出来的体系也满足体系表的一致性（4 个槽位、一个核心、角色都在元数据里、有来源）
    assert check_systems(tuple(a1 + b1), m.names, set()) == []
    merged = derive.derive_all(curated, m, homa=(obs, total, where, homa.SOURCE_URL), kqm=(k.teams, "KQM", k.source_url))
    assert merged[:len(curated)] != [] and [s.id for s in merged[:len(curated)]] == [s.id for s in curated]
    assert {s.origin for s in merged[len(curated):]} <= {"community", "sim"}


def test_kqm_rules(m):
    """五星有命座的模拟不用；能放进人工整理体系的只记佐证；一簇至少 2 条才成为「社区模拟」体系。"""
    curated = [System(id="hutao", name="胡桃", family="蒸发", sources=({"title": "t"},),
                      slots=(SysSlot(("胡桃",), "主C", True), SysSlot(("行秋", "夜兰")), SysSlot(("钟离",)),
                             SysSlot(("枫原万叶",))))]

    def e(i, names, cons=(0, 0, 0, 0), dps=1000):
        return snapshot.KqmTeam(id=f"k{i}", members=list(names), cons=list(cons), dps=dps, date=f"2026-10-0{i % 9 + 1}")

    entries = [e(1, ["胡桃", "行秋", "钟离", "枫原万叶"], dps=9000),
               e(2, ["那维莱特", "芙宁娜", "希诺宁", "枫原万叶"], dps=5000),
               e(3, ["那维莱特", "芙宁娜", "白术", "枫原万叶"], dps=4000),
               e(4, ["那维莱特", "芙宁娜", "希诺宁", "枫原万叶"], cons=(2, 0, 0, 0)),  # 五星 2 命：不用
               e(5, ["甘雨", "香菱", "班尼特", "钟离"]),  # 一簇只有 1 条：不够
               e(6, ["香菱", "行秋", "班尼特", "重云"], cons=(6, 6, 6, 6))]  # 四星命座不限
    out, ev = derive.from_kqm(entries, derive.Meta(m.element, m.rarity, m.roles), curated, "KQM gcsim 库快照", "u")
    assert ev == {"hutao": ["KQM gcsim 库：1 条五星 0 命的模拟能放进这个体系（最高每个目标 9,000 DPS）"]}
    assert len(out) == 1
    s = out[0]
    assert s.origin == "sim" and s.slots[0].any_of == ("那维莱特",) and any(sl.any_of == ("希诺宁", "白术") for sl in s.slots)
    assert s.confidence == pytest.approx(0.35 + 0.05 * 2) and derive.confidence_label(s.confidence) == "中"
    assert "2 条五星 0 命的模拟" in s.evidence[0] and "5,000 DPS" in s.evidence[0]
    assert [x["url"] for x in s.sources[:2]] == ["https://db.kqm.gg/db/k2", "https://db.kqm.gg/db/k3"]
    assert s.sources[-1] == {"title": "KQM gcsim 库快照", "url": "u"}
    assert derive.source_label(s) == "社区模拟" and derive.hint_name(s) == f"{s.name}（社区模拟）"


# ---------- 默认开 ----------

@needs_snapshots
def test_snapshots_are_used_by_default_and_can_be_turned_off(meta, monkeypatch, tmp_path):
    from teyvat_copilot.service import advise
    from teyvat_copilot.service import systems as svc

    assert config.enabled_by_default("community.snapshots")  # 没配：开
    got = svc.community_teams(meta)
    assert got is not None and got[0] and "随程序发布的快照" in got[2] and got[3] == homa.SOURCE_URL
    kq = svc.kqm_teams()
    assert kq is not None and kq[0] and kq[2] == "https://db.kqm.gg"
    on_key = svc.cache_key(None, "standard", None, snapshot.datetime(2026, 11, 11))
    # 打开 community.homa 并同步过、而且比随包的新：用本机那份
    h = snapshot.load_homa()
    live = homa.AbyssStats(schedule_id=h.schedule_id + 1, record_total=10, abyss_total=5000, updated_at="2099-01-01 04:00",
                           fetched_at="2099-01-01T00:00:00+00:00", teams={12: {"up": [(t, n) for t, n in h.teams[12]["up"]]}})
    monkeypatch.setattr(advise, "usage", lambda meta: homa.Usage(live, None, {}))
    got = svc.community_teams(meta)
    assert "本机同步" in got[2] and got[1] == 5000
    # 本机的比随包的旧：仍用随包的
    old = live.model_copy(update={"schedule_id": h.schedule_id - 1})
    monkeypatch.setattr(advise, "usage", lambda meta: homa.Usage(old, None, {}))
    assert "随程序发布的快照" in svc.community_teams(meta)[2]
    monkeypatch.setattr(advise, "usage", lambda meta: None)
    config.set_value("community.snapshots", "off")
    assert not config.enabled_by_default("community.snapshots")
    assert svc.community_teams(meta) is None and svc.kqm_teams() is None
    assert svc.cache_key(None, "standard", None, snapshot.datetime(2026, 11, 11)) != on_key
    with pytest.raises(ValueError):
        config.set_value("community.snapshots", "maybe")
    monkeypatch.setenv("TC_COMMUNITY_SNAPSHOTS", "on")
    assert config.enabled_by_default("community.snapshots")


# ---------- 转成人工整理 ----------

def _derived(m):
    return System(id="auto_test", name="魈 · 风", family="风", origin="derived", kinds=("records",), confidence=0.7,
                  slots=(SysSlot(("魈",), "主C", True), SysSlot(("重云", "行秋"), "副C"), SysSlot(("雷泽",)),
                         SysSlot(("班尼特",), "辅助")),
                  evidence=("你的实战用过 6 次", "最近：深渊 第 124 期 7-1 下半"), note="原来的说明：魈下落",
                  sources=({"title": "你的米游社战绩（只在本机）"},))


def test_promote_snippet_passes_check_systems(m):
    from teyvat_copilot.advisor.archetypes import load_archetypes

    curated = load_systems()
    text = promote.snippet(_derived(m), "本地推算")
    assert text.startswith("  # 从「本地推算」转来") and "TODO" in text and "依据：你的实战用过 6 次" in text
    assert "原说明（只作参考" in text and "{role: 主C, core: true, any_of: [魈]}" in text
    archs = {a.id for a in load_archetypes()}
    assert promote.check(text, curated, m.names, archs) == []
    items = promote.parse(text)
    assert len(items) == 1 and len(items[0].slots) == 4 and sum(s.core for s in items[0].slots) == 1
    assert items[0].note == promote.NOTE_TODO and items[0].sources
    # 片段能直接接到 systems.yaml 的 systems: 列表后面
    whole = "systems:\n" + text
    assert len(yaml.safe_load(whole)["systems"]) == 1
    # 和体系表的 id 撞了、角色名不对：检查得出来
    dup = promote.snippet(System(**{**_derived(m).__dict__, "id": curated[0].id}), "本地推算")
    assert any("id 重复" in e for e in promote.check(dup, curated, m.names, archs))
    bad = text.replace("[魈]", "[不存在的人]")
    assert any("不存在的人" in e for e in promote.check(bad, curated, m.names, archs))


def test_promote_service_and_cli_never_edit_rules(monkeypatch, capsys, tmp_path):
    from teyvat_copilot.calc.effects import RULES_DIR
    from teyvat_copilot.service import ServiceError
    from teyvat_copilot.service import systems as svc
    from teyvat_copilot.systems.schema import PromoteIn, SlotView, Source

    before = (RULES_DIR / "systems.yaml").stat().st_mtime_ns
    slots = [SlotView(role="主C", core=True, candidates=["魈"]), SlotView(role="副C", candidates=["重云"]),
             SlotView(role="", candidates=["雷泽"]), SlotView(role="辅助", candidates=["班尼特"])]
    r = svc.promote(PromoteIn(id="auto_x", name="魈 · 风", family="风", slots=slots, source="derived",
                              sources=[Source(title="你的米游社战绩（只在本机）")], evidence=["你的实战用过 6 次"]))
    assert r.errors == [] and "- id: auto_x" in r.yaml and "程序不会自动改" in r.yaml
    assert any("公开的攻略链接" in n for n in r.notes)
    with pytest.raises(ServiceError) as e:
        svc.promote(PromoteIn(id="ai_x", name="x", slots=slots, source="ai", review="draft"))
    assert "先「接受」" in e.value.message
    with pytest.raises(ServiceError):
        svc.promote(PromoteIn(id="x", name="x", slots=slots[:3], source="derived"))
    # CLI：已接受的 AI 草稿直接按 id 输出
    entry = {"id": "ai_ok", "name": "测试草稿", "family": "风", "targets": "both", "origin": "ai", "kinds": ["ai"],
             "confidence": 0.3, "review": "accepted", "note": "模型写的说明",
             "slots": [{"role": "主C", "core": True, "any_of": ["魈"]}, {"role": "", "any_of": ["重云"]},
                       {"role": "", "any_of": ["雷泽"]}, {"role": "", "any_of": ["班尼特"]}],
             "sources": [{"title": "AI 草稿：大模型 fake，2026-11-11 生成"}]}
    derive.drafts_file().parent.mkdir(parents=True, exist_ok=True)
    derive.drafts_file().write_text(derive.to_yaml([entry], "测试"), encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["tc", "systems-propose", "--promote", "ai_ok"])
    cli.main()
    out = capsys.readouterr().out
    assert "从「AI 草稿（已审核）」转来" in out and "- id: ai_ok" in out and "一致性问题" not in out
    assert (RULES_DIR / "systems.yaml").stat().st_mtime_ns == before


# ---------- 「新成型」提示的门槛 ----------

def test_hint_threshold_and_label():
    s = System(id="a", name="常用队：魈·重云·雷泽·班尼特", family="风", origin="derived", confidence=0.7,
               slots=(SysSlot(("魈",), core=True), SysSlot(("重云",)), SysSlot(("雷泽",)), SysSlot(("班尼特",))))
    assert derive.HINT_MIN_CONFIDENCE == 0.7 and derive.confidence_label(derive.HINT_MIN_CONFIDENCE) == "高"
    assert derive.hint_name(s) == "常用队：魈·重云·雷泽·班尼特（本地推算）"
    acc = System(id="b", name="草稿", family="风", origin="ai", review="accepted", slots=s.slots)
    assert derive.source_label(acc) == "AI 草稿（已审核）" and derive.hint_name(acc) == "草稿（AI 草稿（已审核））"
    assert derive.hint_name(System(id="c", name="胡桃蒸发", family="蒸发", slots=s.slots)) == "胡桃蒸发"
