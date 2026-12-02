"""实时便笺：dailyNote 解析、1034 人机验证和 challenge 缓存、tc note。数据都是构造的，不发真实请求。"""

import asyncio
import json
import sys
from datetime import datetime
from types import SimpleNamespace

import genshin
import pytest
from test_store import login

from teyvat_copilot import cli
from teyvat_copilot.account import mihoyo, note
from teyvat_copilot.account.note import CN

NOW = datetime(2026, 11, 9, 22, 0, tzinfo=CN)
# dailyNote 的 data（字段同胡桃 Web/Hoyolab/Takumi/GameRecord/DailyNote/DailyNote.cs），数值是编的
RAW = {
    "current_resin": 150, "max_resin": 200, "resin_recovery_time": "24000",  # 50 点 × 8 分钟
    "current_home_coin": 2400, "max_home_coin": 2400, "home_coin_recovery_time": "0",
    "finished_task_num": 3, "total_task_num": 4, "is_extra_task_reward_received": False,
    "remain_resin_discount_num": 1, "resin_discount_num_limit": 3,
    "current_expedition_num": 2, "max_expedition_num": 5,
    "expeditions": [
        {"avatar_side_icon": "https://act-webstatic.mihoyo.com/x/UI_AvatarIcon_Side_Xiangling.png",
         "status": "Finished", "remained_time": "0"},
        {"avatar_side_icon": "https://act-webstatic.mihoyo.com/x/UI_AvatarIcon_Side_Unknown.png",
         "status": "Ongoing", "remained_time": "7260"},
    ],
    "transformer": {"obtained": True, "recovery_time": {"Day": 2, "Hour": 3, "Minute": 0, "Second": 0,
                                                        "reached": False}},
    "daily_task": {"total_num": 4, "finished_num": 4, "is_extra_task_reward_received": True},
}
ICONS = {"UI_AvatarIcon_Side_Xiangling": "香菱"}


def test_parse_times_and_names():
    n = note.parse(RAW, NOW, ICONS, uid="100000001")
    assert (n.resin, n.max_resin, n.resin_full) == (150, 200, False)
    assert n.resin_full_at == datetime(2026, 11, 10, 4, 40, tzinfo=CN)
    assert n.home_coin_full_at == NOW  # 已满
    # 新版接口 daily_task 优先于顶层的旧字段
    assert (n.commissions_done, n.commissions_total, n.commission_reward_claimed) == (4, 4, True)
    assert [(e.avatar, e.finished) for e in n.expeditions] == [("香菱", True), ("派遣 2", False)]
    assert n.expeditions[1].done_at == datetime(2026, 11, 10, 0, 1, tzinfo=CN)
    assert n.transformer and not n.transformer_ready
    assert n.transformer_ready_at == datetime(2026, 11, 12, 1, 0, tzinfo=CN)
    assert (n.weekly_discounts_left, n.weekly_discounts_max) == (1, 3)


def test_parse_without_transformer_and_old_fields():
    raw = {k: v for k, v in RAW.items() if k not in ("transformer", "daily_task")}
    n = note.parse(raw, NOW)
    assert not n.transformer and n.transformer_ready_at is None
    assert (n.commissions_done, n.commission_reward_claimed) == (3, False)


def test_lines():
    text = "\n".join(note.lines(note.parse(RAW, NOW, ICONS)))
    assert "原粹树脂 150/200，明天 04:40 回满" in text
    assert "洞天宝钱 2400/2400，已满" in text
    assert "每日委托 4/4，额外奖励已领" in text
    assert "探索派遣 2/5，已完成 1，全部完成 明天 00:01" in text
    assert "香菱：已完成" in text and "还剩 2 小时 1 分" in text
    assert "参量质变仪 冷却中，11-12 01:00 可用" in text
    assert "周本半价 剩余 1/3 次" in text
    full = note.parse({**RAW, "current_resin": 200, "resin_recovery_time": "0"}, NOW)
    assert note.resin_line(full) == "原粹树脂 200/200，已回满（溢出浪费）"


class FakeClient:
    """模拟 genshin.Client：带上 valid 的 challenge 才返回便笺，否则 1034。"""

    def __init__(self, valid, error=None):
        self.custom_headers = {}
        self.valid = valid
        self.error = error
        self.calls = []

    async def get_genshin_notes(self, uid, *, autoauth=True, return_raw_data=False):
        assert autoauth is False and return_raw_data is True  # 不替用户改米游社的便笺设置
        self.calls.append(self.custom_headers.get("x-rpc-challenge"))
        if self.error:
            raise self.error
        if self.custom_headers.get("x-rpc-challenge") != self.valid:
            raise genshin.errors.GeetestError({"retcode": 1034, "message": "need verify"})
        return RAW


def run_fetch(monkeypatch, path, valid, error=None):
    client = FakeClient(valid, error)
    solved = []
    monkeypatch.setattr(mihoyo, "make_client", lambda *a: client)
    monkeypatch.setattr(mihoyo, "pass_challenge", lambda *a, **kw: solved.append(1) or valid)
    raw = asyncio.run(note.fetch_raw({}, 100000001, challenge_file=path))
    return raw, client, solved


def test_fetch_1034_saves_and_reuses_challenge(monkeypatch, tmp_path):
    path = tmp_path / "challenge.json"
    raw, client, solved = run_fetch(monkeypatch, path, "c1")
    assert raw["current_resin"] == 150
    assert client.calls == [None, "c1"] and solved == [1]
    assert json.loads(path.read_text())["challenge"] == "c1"
    if sys.platform != "win32":  # Windows 没有 POSIX 权限位（chmod 只管只读属性）
        assert oct(path.stat().st_mode)[-3:] == "600"
    _, client, solved = run_fetch(monkeypatch, path, "c1")  # 第二次直接带缓存，不用再验证
    assert client.calls == ["c1"] and solved == []
    _, client, solved = run_fetch(monkeypatch, path, "c2")  # 缓存失效：重新验证并更新缓存
    assert client.calls == ["c1", "c2"] and solved == [1]
    assert json.loads(path.read_text())["challenge"] == "c2"


def test_fetch_note_not_enabled(monkeypatch, tmp_path):
    err = genshin.errors.DataNotPublic({"retcode": 10102, "message": "data not public"})
    with pytest.raises(note.NoteError, match="实时便笺"):
        run_fetch(monkeypatch, tmp_path / "c.json", "c1", error=err)


def test_side_icons():
    meta = SimpleNamespace(avatars=lambda: {1: {"Name": "香菱", "SideIcon": "UI_AvatarIcon_Side_Xiangling"},
                                            2: {"Name": "旅行者"}})
    assert note.side_icons(meta) == {"UI_AvatarIcon_Side_Xiangling": "香菱"}


# ---------- CLI ----------

@pytest.fixture
def fake_fetch(monkeypatch):
    """不请求米游社：B 服号的凭证当作失效，其他返回 RAW。"""
    from teyvat_copilot.game import metadata

    monkeypatch.setattr(metadata, "Metadata", lambda *a, **kw: SimpleNamespace(avatars=lambda: {}))

    def fetch(profile, icons=None, now=None, solver=None):
        if profile.uid == "500000001":
            raise note.NoteError("凭证失效")
        return note.parse(RAW, NOW, ICONS, uid=profile.uid)

    monkeypatch.setattr(note, "fetch", fetch)


def run(monkeypatch, *argv):
    monkeypatch.setattr(sys, "argv", ["tc", *argv])
    cli.main()


def test_cli_note(store, monkeypatch, capsys, fake_fetch):
    login(store)
    run(monkeypatch, "note")
    out = capsys.readouterr().out
    assert "实时便笺 2026-11-09 22:00" in out and "原粹树脂 150/200" in out


def test_cli_note_all_json(store, monkeypatch, capsys, fake_fetch):
    login(store)
    run(monkeypatch, "note", "--all", "--json")
    data = json.loads(capsys.readouterr().out)
    assert [d["uid"] for d in data] == ["100000001", "500000001"]
    assert data[0]["note"]["resin"] == 150 and data[1]["error"] == "NoteError: 凭证失效"


def test_cli_note_all_one_fails(store, monkeypatch, capsys, fake_fetch):
    login(store)
    with pytest.raises(SystemExit):
        run(monkeypatch, "note", "--all")
    out = capsys.readouterr().out
    assert "原粹树脂 150/200" in out and "失败：NoteError: 凭证失效" in out
