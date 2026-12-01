"""问答附带账号练度（service/account_context.py）：摘要的构造、裁剪、开关、没有账号时的行为、导出文本，
以及 tc ask / tc account export 和 /api/ask/context、/api/ask/export。
不调真实大模型（llm.chat_json 换成假的），不联网（沿用 test_web 的 offline）。"""

import pytest
from test_rag import advisor_index
from test_web import SECRETS, assert_clean, authed, seed, wait_job
from test_web import offline  # noqa: F401 autouse：不联网、元数据用测试数据

from teyvat_copilot import cli, config, llm
from teyvat_copilot.account import passport
from teyvat_copilot.service import ServiceError, knowledge
from teyvat_copilot.service import account_context as ac
from teyvat_copilot.service import systems as svc_systems
from teyvat_copilot.systems.schema import ContentView, Coverage, SystemPlanResult, SystemView


@pytest.fixture
def profile(store):
    return seed(store)[0]


@pytest.fixture
def fake_llm(monkeypatch):
    """假的对话模型：记下每次的 messages。"""
    calls = []

    def chat(messages, client=None, temperature=0.3):
        calls.append(messages)
        return {"answer": "你的火C 已经练好了，可以配水辅 [1]。", "cited": [1]}

    monkeypatch.setattr(llm, "available", lambda: True)
    monkeypatch.setattr(llm, "describe", lambda: "fake-model")
    monkeypatch.setattr(llm, "chat_json", chat)
    return calls


def no_identity(text: str, p) -> None:
    for s in (p.uid, p.nickname, p.aid, "天空岛", *SECRETS):
        assert s not in text, f"摘要里出现了身份信息 {s}"


# ---------- 构造 ----------

def test_focus_character_gets_detail_others_brief(profile):
    c = ac.build(profile, "我的火C 该怎么练？")
    assert c.attached and c.focus == ["火C"]
    keys = [s.key for s in c.sections]
    assert keys[:3] == ["account", "focus", "roster"]
    focus = next(s for s in c.sections if s.key == "focus").lines[0]
    assert focus.startswith("火C（火·单手剑·5星）") and "天赋 10/9/9" in focus and "主词条" in focus
    assert "副词条合计 暴击伤害" in focus and "双暴词条值" in focus
    roster = next(s for s in c.sections if s.key == "roster").lines
    assert len(roster) == 7 and not any(x.startswith("火C") for x in roster)
    assert roster[0].startswith("冰C Lv90")  # 按评分 / 等级排序，练得好的在前
    assert "冒险等阶 60" in c.text and "当前计划「计划」：火C Lv1→80" in c.text
    assert c.chars == len(c.text) and 0 < c.tokens <= c.chars
    no_identity(c.text, profile)


def test_records_detail_only_when_asked(profile):
    plain = ac.build(profile, "火C 怎么练")
    assert "第 81 期" in plain.text and "12-1 ★3/3" not in plain.text and "第 1 幕" not in plain.text
    abyss = ac.build(profile, "这期深渊怎么打")
    assert "12-1 ★3/3：上半 火C/水辅/岩盾/奶妈 | 下半 冰C/风辅/雷辅/冰辅" in abyss.text
    assert "第 1 幕" not in abyss.text  # 只问深渊，不给剧诗明细
    assert abyss.focus == []  # 没提到角色：全部是概要


def test_mentioned_aliases_and_filter():
    owned = ["雷电将军", "枫原万叶", "胡桃", "夜兰"]
    assert ac.mentioned("雷神和万叶怎么配", owned) == ["雷电将军", "枫原万叶"]
    assert ac.mentioned("夜兰带什么", owned, ["胡桃", "不存在"]) == ["夜兰", "胡桃"]
    assert ac.mentioned("草神怎么样", owned) == []  # 没拥有的角色不写详细


def test_systems_only_from_cache(profile, monkeypatch):
    assert "体系规划" not in ac.build(profile, "配队").text  # 没有缓存：不给，也不去算
    r = SystemPlanResult(tier="standard", tier_label="标准练度", computed_at="2026-11-12 10:00",
                         coverage=Coverage(total=1, structure=1, numeric=1, systems=1, systems_numeric=1),
                         contents=[ContentView(id="abyss", label="深渊", title="深境螺旋 第 81 期 12 层", score=82.4)],
                         systems=[SystemView(id="x", name="火C 蒸发", family="蒸发", targets="both", state="成型", missing=0)])
    monkeypatch.setattr(svc_systems, "lookup", lambda *a, **k: ("key", r))
    text = ac.build(profile, "配队").text
    assert "【体系规划（缓存）】" in text and "只用已有角色 82 分" in text and "已成型的体系：火C 蒸发" in text


# ---------- 裁剪 ----------

def test_trim_drops_low_priority_lines_first():
    secs = [ac.Section(key="focus", title="角色详细", lines=["详细" * 50], keep=1),
            ac.Section(key="roster", title="概要", lines=[f"角色{i} " + "x" * 30 for i in range(20)], priority=1, keep=2),
            ac.Section(key="records", title="战绩", lines=["深渊" * 20, "剧诗" * 20], priority=4)]
    assert ac.trim(secs, 400)
    assert len(ac.render(secs)) <= 400
    assert secs[0].lines == ["详细" * 50]  # 详细角色不删
    assert secs[1].omitted > 0 and secs[2].omitted == 0  # 先删概要
    assert "…另有" in ac.render(secs)
    assert not ac.trim(secs, 10_000)


def test_budget_keeps_focus_and_reports_trimming(profile):
    full = ac.build(profile, "火C 怎么练")
    small = ac.build(profile, "火C 怎么练", budget=len(full.text) - 80)
    assert not full.trimmed and small.trimmed
    roster = next(s for s in small.sections if s.key == "roster")
    assert roster.omitted >= 1 and small.focus == ["火C"]
    assert "…另有" in small.text and "冰C Lv90" in small.text  # 排在最后的先删，前面的留着
    # 概要删了行：概况里列出全部角色名，模型不会把删掉的当成没拥有
    assert "拥有的全部角色：火C、冰C、" in small.text and "拥有的全部角色" not in full.text


# ---------- 开关、没有账号 ----------

def test_switch_off_sends_nothing(profile, fake_llm):
    advisor_index().save()
    config.set_value("ask.account", "off")
    c = ac.for_ask(profile, "火C 怎么练")
    assert not c.enabled and not c.attached and c.text == "" and c.confirmed
    r, _ = knowledge.ask("火C 怎么配队", profile=profile)
    assert r.answer and not r.account.attached
    assert "【我的账号】" not in fake_llm[-1][1]["content"] and "【我的账号】" not in fake_llm[-1][0]["content"]


def test_default_on_but_unconfirmed(profile, fake_llm):
    advisor_index().save()
    r, _ = knowledge.ask("火C 怎么配队", profile=profile)
    assert r.account.attached and r.account.enabled and not r.account.confirmed
    system, user = fake_llm[-1][0]["content"], fake_llm[-1][1]["content"]
    assert "【我的账号】是提问者本人账号的练度摘要" in system
    assert user.startswith("【我的账号】\n") and "火C（火·单手剑·5星）" in user and "[1] 火C攻略" in user
    assert r.account.text in user
    no_identity(user, profile)
    config.set_value("ask.account", "on")
    assert ac.for_ask(profile, "x").confirmed
    # 这一次明确不要
    r, _ = knowledge.ask("火C 怎么配队", profile=profile, use_account=False)
    assert not r.account.attached and "【我的账号】" not in fake_llm[-1][1]["content"]


def test_account_question_without_hits_still_answers(profile, fake_llm):
    r, hits = knowledge.ask("我的火C 练得怎么样", profile=profile)  # 索引是空的
    assert not hits and r.empty_index and r.answer and r.account.attached and r.used == []
    assert "（没有检索到相关攻略）" in fake_llm[-1][1]["content"]


def test_no_account(store, fake_llm):
    c = ac.for_ask(None, "火C 怎么练")
    assert c.enabled and not c.attached and "没有登录" in c.note
    r, hits = knowledge.ask("完全无关 xyz", profile=None)
    assert not hits and not fake_llm and not r.account.attached  # 没资料也没账号：不调模型
    with pytest.raises(ServiceError) as e:
        ac.export(None)
    assert e.value.code == "no_account"


def test_account_without_data(store):
    store.save_account(passport.Account(aid="2002", mid="m", stoken="s", device_id="d", device_fp="f"))
    p = store.add_roles("2002", [{"game_uid": "100000009", "region": "cn_gf01", "nickname": "新号", "level": 5}])[0]
    c = ac.build(p, "火C")
    assert not c.attached and "还没有角色数据" in c.note and c.text == ""
    with pytest.raises(ServiceError) as e:
        ac.export(p)
    assert e.value.code == "no_data"


# ---------- 导出 ----------

def test_export_markdown_and_text(profile):
    md = ac.export(profile, "md")
    assert md.text.startswith("# 原神账号练度（") and "不含 UID" in md.text
    assert "## 角色\n- 火C（火·单手剑·5星）\n  - 等级 90" in md.text and md.characters == 8
    assert "## 本期战绩" in md.text and "12-1 ★3/3" in md.text  # 导出不裁剪，战绩明细都给
    no_identity(md.text, profile)
    text = ac.export(profile, "text", brief=True)
    assert "【角色概要】\n火C Lv90" in text.text and "（火·单手剑·5星）" not in text.text and "- " not in text.text
    one = ac.export(profile, "md", characters=["水辅"])
    assert one.characters == 1 and "水辅（水·单手剑·5星）" in one.text and "火C（" not in one.text
    with pytest.raises(ServiceError):
        ac.export(profile, "html")


# ---------- 命令行 ----------

def test_cli_account_export(profile, monkeypatch, capsys, tmp_path):
    monkeypatch.setattr("sys.argv", ["tc", "account", "export", "--format", "text", "--brief"])
    cli.main()
    out = capsys.readouterr().out
    assert out.startswith("原神账号练度（") and "火C Lv90" in out and profile.uid not in out
    f = tmp_path / "me.md"
    monkeypatch.setattr("sys.argv", ["tc", "account", "export", "-o", str(f), "--character", "火C"])
    cli.main()
    assert "1 个角色" in capsys.readouterr().out and f.read_text(encoding="utf-8").startswith("# 原神账号练度")


def test_cli_ask_shows_what_was_sent(profile, fake_llm, monkeypatch, capsys):
    advisor_index().save()
    monkeypatch.setattr("sys.argv", ["tc", "ask", "火C 怎么配队", "--show-context"])
    cli.main()
    out = capsys.readouterr().out
    assert "附带了账号练度摘要" in out and "详细：火C" in out and "第一次附带账号数据" in out
    assert "----- 发给模型的账号摘要 -----" in out and "火C（火·单手剑·5星）" in out
    monkeypatch.setattr("sys.argv", ["tc", "ask", "火C 怎么配队", "--no-account"])
    cli.main()
    out = capsys.readouterr().out
    assert "附带了账号练度摘要" not in out and "【我的账号】" not in fake_llm[-1][1]["content"]


# ---------- 网页接口 ----------

def test_web_context_export_and_ask(store, fake_llm):
    seed(store)
    advisor_index().save()
    c = authed(store)
    r = c.get("/api/ask/context", params={"question": "火C 深渊"})
    assert r.status_code == 200, r.text
    got = r.json()
    assert got["attached"] and got["focus"] == ["火C"] and not got["confirmed"] and "12-1 ★3/3" in got["text"]
    assert_clean(r.text)
    assert "100000001" not in r.text
    r = c.get("/api/ask/export", params={"format": "md", "brief": "true"})
    assert r.status_code == 200 and r.json()["text"].startswith("# 原神账号练度") and r.json()["characters"] == 8
    assert_clean(r.text)
    assert c.get("/api/ask/export", params={"format": "html"}).status_code == 422

    job = c.post("/api/ask", json={"question": "我的火C 怎么配队"}).json()
    done = wait_job(c, job["job_id"])
    assert done["status"] == "done", done
    res = done["result"]
    assert res["account"]["attached"] and res["account"]["text"] in fake_llm[-1][1]["content"]
    assert_clean(str(done))

    assert c.put("/api/config/ask.account", json={"value": "off"}).status_code == 200
    got = c.get("/api/ask/context", params={"question": "火C"}).json()
    assert not got["enabled"] and not got["attached"] and got["confirmed"] and got["text"] == ""
    assert c.put("/api/config/ask.account", json={"value": "maybe"}).status_code == 422
