"""米游社养成计算器（account/calculator.py）和 tc plan have-sync / tc sync --ascension。

接口数据按胡桃 Web/Hoyolab/Takumi/Event/Calculate 的模型字段自己构造，不是真实账号数据；全部用 MockTransport，不联网。
"""

import json
import sys
from collections import Counter

import httpx
import pytest
from test_cultivation import DATA, HOMA, HUTAO, MATERIAL
from test_store import login

from teyvat_copilot import cli
from teyvat_copilot.account import calculator, geetest, mihoyo, passport
from teyvat_copilot.cultivation import calc
from teyvat_copilot.cultivation.plan import Cultivation, Entry, Plan
from teyvat_copilot.game import metadata
from teyvat_copilot.game.metadata import Metadata
from teyvat_copilot.models import Character, Inventory

# 技能组 id 同真实元数据（胡桃 4631/4632/4639）；第三个技能模拟神里绫华的冲刺：只有一个参数，不是天赋
SKILLS = {"Skills": [{"Id": 10461, "GroupId": 4631, "Proud": {"Parameters": [1, 2]}},
                     {"Id": 10462, "GroupId": 4632, "Proud": {"Parameters": [1, 2]}},
                     {"Id": 10469, "GroupId": 4633, "Proud": {"Parameters": [1]}}],
          "EnergySkill": {"Id": 10463, "GroupId": 4639}, "Inherents": []}
HUTAO_FULL = {**HUTAO, "SkillDepot": SKILLS}
COOKIES = {"account_id": "1001", "cookie_token": "ct", "ltuid": "1001", "ltoken": "lt"}


def meta() -> Metadata:
    data = {**DATA, "Avatar": {"10000046": HUTAO_FULL}}
    return Metadata(loader=lambda name: data[name])


def item(i: int, num: int, lack: int = 0) -> dict:
    """胡桃 Calculate.Item：id、name、icon_url、num、level、lack_num。"""
    name = next(m["Name"] for m in MATERIAL if m["Id"] == i)
    return {"id": i, "name": name, "icon_url": "", "num": num, "level": 4, "lack_num": lack}


def ok(data) -> httpx.Response:
    return httpx.Response(200, json={"retcode": 0, "message": "OK", "data": data})


# ---------- 请求 ----------

def test_avatar_and_weapon_delta():
    hutao = Entry(kind="avatar", name="胡桃", level_from=80, level_to=100, ascended=True,
                  talents_from=(1, 6, 6), talents_to=(1, 10, 10))
    d = calculator.avatar_delta(hutao, HUTAO_FULL)
    assert calculator.skill_ids(HUTAO_FULL) == [4631, 4632, 4639]  # 冲刺不算
    assert d["avatar_id"] == 10000046 and (d["avatar_level_current"], d["avatar_level_target"]) == (80, 90)
    assert d["avatar_promote_level"] == 6 and d["from_user_sync"] is True  # 80 级已突破 = 6 次
    assert d["skill_list"][1] == {"id": 4632, "level_current": 6, "level_target": 10}
    assert calculator.promote_level(80, False) == 5 and calculator.promote_level(81, False) == 6
    w = calculator.weapon_delta(Entry(kind="weapon", name="护摩之杖", level_from=1, level_to=90), HOMA)
    assert w["avatar_id"] == 0 and w["weapon"] == {"id": 13501, "level_current": 1, "level_target": 90}

    plan = Plan(name="p", entries=[hutao, Entry(kind="avatar", name="旅行者（岩）"), Entry(kind="weapon", name="不存在")])
    sent, skipped = calculator.plan_items(plan, meta())
    assert [e.name for e, _ in sent] == ["胡桃"] and len(skipped) == 2 and "旅行者暂不支持" in skipped[0]


def test_batch_compute_request_without_ds():
    seen = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen["url"], seen["headers"], seen["body"] = str(req.url), req.headers, json.loads(req.content)
        return ok({"items": [], "overall_consume": [], "available_material": [], "has_user_info": True})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    calculator.batch_compute(COOKIES, "100000001", "cn_gf01", [{"avatar_id": 1}], "dev", "fp", client=client)
    assert seen["url"] == calculator.BATCH_COMPUTE
    assert seen["body"] == {"items": [{"avatar_id": 1}], "uid": "100000001", "region": "cn_gf01"}
    h = seen["headers"]
    assert h["cookie"] == "account_id=1001;cookie_token=ct;ltuid=1001;ltoken=lt"
    assert h["referer"] == "https://webstatic.mihoyo.com" and h["x-rpc-device_fp"] == "fp"
    assert h["x-rpc-app_version"] == passport.APP_VERSION and "ds" not in h  # 胡桃不签 DS
    assert "x-rpc-challenge" not in h


def test_1034_runs_challenge_and_caches_it(tmp_path, monkeypatch):
    calls = []

    def handler(req: httpx.Request) -> httpx.Response:
        assert req.headers["x-rpc-device_fp"] == "fp"
        url = str(req.url)
        calls.append((url.split("?")[0], req.headers.get("x-rpc-challenge")))
        if url.startswith(mihoyo.CREATE_VERIFICATION):
            return ok({"gt": "g", "challenge": "c1", "new_captcha": 1, "success": 1})
        if url == mihoyo.VERIFY_VERIFICATION:
            return ok({"challenge": "passed"})
        if req.headers.get("x-rpc-challenge") == "passed":
            return ok({"items": [], "overall_consume": [], "has_user_info": True})
        return httpx.Response(200, json={"retcode": 1034, "message": "需要验证", "data": None})

    def solver(v4, params):
        assert params["challenge"] == "c1"
        return {"geetest_challenge": "c1", "geetest_validate": "v", "geetest_seccode": "v|jordan"}

    cache = tmp_path / "challenge.json"
    client = httpx.Client(transport=httpx.MockTransport(handler))
    calculator.batch_compute(COOKIES, "1", "cn_gf01", [], "dev", "fp", challenge_file=cache, client=client, solver=solver)
    assert [u for u, _ in calls] == [calculator.BATCH_COMPUTE, mihoyo.CREATE_VERIFICATION,
                                     mihoyo.VERIFY_VERIFICATION, calculator.BATCH_COMPUTE]
    assert calls[-1][1] == "passed" and mihoyo.load_challenge(cache) == "passed"
    if sys.platform != "win32":  # Windows 没有 POSIX 权限位（chmod 只管只读属性）
        assert oct(cache.stat().st_mode)[-3:] == "600"

    # 下次直接带缓存的 challenge，不再验证
    calls.clear()
    calculator.batch_compute(COOKIES, "1", "cn_gf01", [], "dev", "fp", challenge_file=cache, client=client, solver=solver)
    assert calls == [(calculator.BATCH_COMPUTE, "passed")]


def test_still_1034_after_challenge_raises(tmp_path):
    def handler(req: httpx.Request) -> httpx.Response:
        url = str(req.url)
        if url.startswith(mihoyo.CREATE_VERIFICATION):
            return ok({"gt": "g", "challenge": "c1"})
        if url == mihoyo.VERIFY_VERIFICATION:
            return ok({"challenge": "passed"})
        return httpx.Response(200, json={"retcode": 1034, "message": "需要验证", "data": None})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    solver = lambda v4, p: {"geetest_challenge": "c1", "geetest_validate": "v"}
    with pytest.raises(calculator.CalculatorError, match="1034"):
        calculator.batch_compute(COOKIES, "1", "cn_gf01", [], client=client, solver=solver)


def test_captcha_cancel_propagates():
    def handler(req: httpx.Request) -> httpx.Response:
        if str(req.url).startswith(mihoyo.CREATE_VERIFICATION):
            return ok({"gt": "g", "challenge": "c1"})
        return httpx.Response(200, json={"retcode": 1034, "message": "需要验证", "data": None})

    def cancel(v4, params):
        raise geetest.CaptchaCancelled("人机验证超时")

    with pytest.raises(geetest.CaptchaCancelled):
        calculator.batch_compute(COOKIES, "1", "cn_gf01", [], client=httpx.Client(transport=httpx.MockTransport(handler)),
                                 solver=cancel)


def test_sync_avatars_pages(monkeypatch):
    monkeypatch.setattr(calculator.time, "sleep", lambda s: None)
    pages = []

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content)
        pages.append(body["page"])
        n = 20 if body["page"] == 1 else 3
        return ok({"list": [{"id": 10000000 + body["page"] * 100 + k, "promote_level": 1} for k in range(n)]})

    got = calculator.sync_avatars(COOKIES, "1", "cn_gf01", client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert pages == [1, 2] and len(got) == 23


# ---------- 结果 ----------

def test_owned_and_merge_have():
    result = {"has_user_info": True, "overall_consume": [
        item(104003, 419, 300),  # 缺 300 → 已有 119（精确）
        item(113016, 46, 0),  # 够用：只知道至少 46
        item(100029, 168, 0),
        item(104319, 1, 1),  # 一个都没有
    ]}
    assert calculator.owned(result)[104003] == (119, True) and calculator.owned(result)[113016] == (46, False)
    have = {"未熟之玉": 50, "霓裳花": 10, "智识之冕": 2}
    by_id = {m["Id"]: m for m in MATERIAL}
    changes, warnings = calculator.merge_have(have, result, by_id)
    assert have == {"大英雄的经验": 119, "未熟之玉": 50, "霓裳花": 168}  # 原来记的更多就保留
    assert ("智识之冕", 2, 0, True) in changes and ("霓裳花", 10, 168, False) in changes and not warnings
    with pytest.raises(calculator.CalculatorError, match="has_user_info"):
        calculator.owned({"has_user_info": False, "overall_consume": []})


def test_consumption_cost_and_compare():
    consumption = {"avatar_consume": [item(104003, 10)], "avatar_skill_consume": [],
                   "skills_consume": [{"consume_list": [item(104319, 1)], "skill_info": {"id": 4632}}],
                   "weapon_consume": [item(104003, 1)]}
    remote = calculator.consumption_cost(consumption)
    assert remote == Counter({104003: 11, 104319: 1})
    assert calculator.compare(Counter({104003: 11, 202: 5}), remote) == [(202, 5, 0), (104319, 0, 1)]


def test_apply_ascension():
    chars = [Character(key="胡桃", level=80, ascension=5), Character(key="TravelerGeo", level=80, ascension=5)]
    avatars = [{"id": 10000046, "name": "胡桃", "level_current": 80, "promote_level": 6},
               {"id": 10000005, "name": "旅行者", "level_current": 80, "promote_level": 6}]
    covered = set()
    changed = calculator.apply_ascension(chars, avatars, {10000046: "胡桃"}, covered)
    # 旅行者按主角 key 对上（突破次数和元素无关；胡桃跳过旅行者，这里也写）
    assert chars[0].ascension == 6 and chars[1].ascension == 6 and covered == {"胡桃", "TravelerGeo"}
    assert changed == ["胡桃 Lv80 突破 5→6", "TravelerGeo Lv80 突破 5→6"]


# ---------- CLI ----------

def run(monkeypatch, *argv, answer=None):
    monkeypatch.setattr(sys, "argv", ["tc", *argv])
    if answer is not None:
        monkeypatch.setattr("builtins.input", lambda *_: answer)
    cli.main()


@pytest.fixture
def planned(store, monkeypatch):
    """当前 UID 有一个计划：胡桃 1→90，护摩之杖 1→90。"""
    monkeypatch.setattr(metadata, "Metadata", lambda: meta())
    monkeypatch.setattr(passport, "web_cookies", lambda account: COOKIES)
    p = login(store)[0]
    data = Cultivation(current="深渊", plans=[Plan(name="深渊", entries=[
        Entry(kind="avatar", name="胡桃", level_from=1, level_to=90),
        Entry(kind="weapon", name="护摩之杖", level_from=1, level_to=90)])], have={"未熟之玉": 50, "霓裳花": 10})
    data.save(p)
    return p


def test_cli_have_sync(planned, monkeypatch, capsys):
    seen = {}
    local_avatar = calc.avatar_cost(HUTAO_FULL, 1, 90, False, (1, 1, 1), (1, 1, 1), 20000)
    local_weapon = calc.weapon_cost(HOMA, 1, 90, False, 10000)
    avatar = [{"id": i, "num": n, "lack_num": 0} for i, n in local_avatar.items() if i != calc.MORA]
    avatar.append({"id": calc.MORA, "num": local_avatar[calc.MORA] - 2500, "lack_num": 0})  # 计算器的摩拉按实际经验算

    def fake(cookies, uid, region, items, device_id, device_fp, session=None):
        seen.update(uid=uid, region=region, items=items, challenge_file=session.challenge_file)
        return {"has_user_info": True,
                "items": [{"avatar_consume": avatar, "avatar_skill_consume": [], "weapon_consume": []},
                          {"avatar_consume": [], "avatar_skill_consume": [],
                           "weapon_consume": [{"id": i, "num": n} for i, n in local_weapon.items()]}],
                "overall_consume": [item(104003, 419, 300), item(113016, 46), item(100029, 168)]}

    monkeypatch.setattr(calculator, "batch_compute", fake)
    run(monkeypatch, "plan", "have-sync", answer="n")  # 不确认就不调接口
    assert not seen and "已取消" in capsys.readouterr().out

    run(monkeypatch, "plan", "have-sync", "--yes")
    out = capsys.readouterr().out
    assert "可能触发人机验证" in out
    assert (seen["uid"], seen["region"]) == ("100000001", "cn_gf01") and seen["challenge_file"] == planned.challenge_file
    assert [x["avatar_id"] for x in seen["items"]] == [10000046, 0]
    assert Cultivation.load(planned).have == {"大英雄的经验": 119, "未熟之玉": 50, "霓裳花": 168}
    assert "大英雄的经验  0 → 119" in out and "霓裳花  10 → 168（够用" in out
    # 对照：胡桃只有摩拉不一致，护摩之杖一致
    assert "材料需求不一致：胡桃 Lv1→90" in out and "护摩之杖" not in out.split("材料需求不一致")[1]
    assert f"摩拉  {local_avatar[calc.MORA]} / {local_avatar[calc.MORA] - 2500}" in out


def test_cli_sync_ascension_needs_confirm(store, monkeypatch, capsys):
    login(store)
    got = []
    monkeypatch.setattr("teyvat_copilot.game.metadata.Metadata", lambda: None)
    monkeypatch.setattr(cli, "_names", lambda meta=None: None)
    monkeypatch.setattr(cli, "sync_profile", lambda p, meta, names, ascension=False, session=None: got.append(ascension))
    run(monkeypatch, "sync", answer="y")  # 不加 --ascension 不问也不调计算器
    run(monkeypatch, "sync", "--ascension", answer="n")
    run(monkeypatch, "sync", "--ascension", "--yes")
    assert got == [False, False, True] and capsys.readouterr().out.count("可能触发人机验证") == 2


def test_sync_profile_with_ascension(store, monkeypatch):
    p = login(store)[0]
    inv = Inventory(characters=[Character(key="胡桃", level=80, ascension=5)])

    async def fetch_inventory(*a, **k):
        return inv

    class FakeNames:
        def to_good(self, inv):
            return inv

        def missing(self, inv):
            return []

    monkeypatch.setattr(passport, "web_cookies", lambda account: COOKIES)
    monkeypatch.setattr(mihoyo, "fetch_inventory", fetch_inventory)
    monkeypatch.setattr(calculator, "sync_avatars",
                        lambda *a, **k: [{"id": 10000046, "name": "胡桃", "promote_level": 6}])
    cli.sync_profile(p, meta(), FakeNames(), ascension=True)
    saved = Inventory.model_validate_json(p.mihoyo_file.read_text(encoding="utf-8"))
    assert saved.characters[0].ascension == 6
