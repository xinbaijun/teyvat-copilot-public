"""战绩类接口的共用会话、便笺缓存推算、challenge 有效期统计。都用假客户端和 MockTransport，不发真实请求。"""

import asyncio
import json
import sys
import time
from datetime import datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest
from test_note import ICONS, RAW
from test_records import FakeClient as RecordsClient
from test_store import login

from teyvat_copilot import cli, config
from teyvat_copilot.account import calculator, mihoyo, note, passport, records, session
from teyvat_copilot.account.note import CN
from teyvat_copilot.account.session import ChallengeError, RecordSession

T0 = 1_800_000_000  # 假的 Unix 时间


class FakeClient(RecordsClient):
    """战绩、角色、便笺都能请求的 genshin.Client 替身：带上 need 的 challenge 才通过。"""

    async def get_genshin_detailed_characters(self, uid, return_raw_data=False):
        self._check("characters")
        if return_raw_data:  # 角色同步要记派遣头像时取原始返回（mihoyo.fetch_inventory 的 side_icon_file）
            return {"list": [], "property_map": {}, "relic_property_options": {}, "relic_wiki": {},
                    "weapon_wiki": {}, "avatar_wiki": {}}
        return SimpleNamespace(characters=[])

    async def get_genshin_notes(self, uid, *, autoauth=True, return_raw_data=False):
        self._check("note")
        return RAW

    async def _request_genshin_record(self, endpoint, uid, **kw):
        if endpoint != "act_calendar":
            return await super()._request_genshin_record(endpoint, uid, **kw)
        self._check("calendar")
        return {"act_list": [], "fixed_act_list": []}


@pytest.fixture
def fake(monkeypatch):
    """mihoyo.make_client 换成同一个 FakeClient；pass_challenge 记下被调用了几次，返回 NEW。"""
    client = FakeClient(need_challenge="NEW")
    solved = []
    monkeypatch.setattr(mihoyo, "make_client", lambda *a, **kw: client)
    monkeypatch.setattr(mihoyo, "pass_challenge", lambda *a, **kw: solved.append(kw.get("client")) or "NEW")
    return SimpleNamespace(client=client, solved=solved)


def write_cache(path, challenge, obtained_at, **extra):
    path.write_text(json.dumps({"challenge": challenge, "obtained_at": obtained_at, **extra}))


# ---------- 会话共用 ----------

def test_one_session_verifies_once_for_every_kind(fake, tmp_path):
    cache = tmp_path / "challenge.json"
    write_cache(cache, "OLD", T0)
    s = RecordSession({}, "dev", "fp", cache, clock=lambda: T0 + 600)
    asyncio.run(mihoyo.fetch_inventory({}, 1, session=s))
    asyncio.run(records.fetch({}, 1, kinds=("abyss", "index"), session=s))
    raw = asyncio.run(note.fetch_raw({}, 1, session=s))
    assert raw["current_resin"] == 150
    assert len(fake.solved) == 1  # 第一个请求验证过，后面的直接带新 challenge
    assert fake.client.calls == ["characters", "characters", "abyss", "abyss", "index", "note"]
    assert mihoyo.load_challenge(cache) == "NEW"

    # 养成计算器也用会话里的新 challenge，不再验证
    def handler(req):
        assert req.headers["x-rpc-challenge"] == "NEW"
        return httpx.Response(200, json={"retcode": 0, "data": {"items": [], "has_user_info": True}})

    calculator.batch_compute({}, "1", "cn_gf01", [], "dev", "fp", session=s,
                             client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert len(fake.solved) == 1


def test_second_1034_in_same_session_does_not_pop_again(fake, tmp_path):
    s = RecordSession({}, challenge_file=tmp_path / "challenge.json")
    asyncio.run(note.fetch_raw({}, 1, session=s))
    fake.client.need = "NEWER"  # 刚换的 challenge 又被拒
    with pytest.raises(ChallengeError, match="已经验证过一次"):
        asyncio.run(note.fetch_raw({}, 1, session=s))
    assert len(fake.solved) == 1


def test_cancelled_verification_skips_the_rest(fake, tmp_path, monkeypatch):
    def cancel(*a, **kw):
        raise RuntimeError("人机验证超时")

    monkeypatch.setattr(mihoyo, "pass_challenge", cancel)
    s = RecordSession({}, challenge_file=tmp_path / "challenge.json")
    with pytest.raises(RuntimeError, match="超时"):
        asyncio.run(note.fetch_raw({}, 1, session=s))
    assert s.failed
    with pytest.raises(ChallengeError, match="没有完成"):
        asyncio.run(records.fetch({}, 1, kinds=("index",), session=s))


def test_calculator_1034_does_not_count_as_expiry(fake, tmp_path):
    cache = tmp_path / "challenge.json"
    write_cache(cache, "OLD", T0)
    calls = []

    def handler(req):
        calls.append(req.headers.get("x-rpc-challenge"))
        if req.headers.get("x-rpc-challenge") == "NEW":
            return httpx.Response(200, json={"retcode": 0, "data": {"list": []}})
        return httpx.Response(200, json={"retcode": 1034, "message": "需要验证", "data": None})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    calculator.sync_avatars({}, "1", "cn_gf01", challenge_file=cache, client=client)
    assert calls == ["OLD", "NEW"] and fake.solved == [client]  # 计算器把自己的 httpx 客户端交给验证
    assert "lifetimes" not in json.loads(cache.read_text())


# ---------- 有效期统计 ----------

def test_lifetime_recorded_on_rejection_and_estimate(fake, tmp_path, monkeypatch):
    cache = tmp_path / "challenge.json"
    write_cache(cache, "OLD", T0)
    fake.client.need = "OLD"
    s = RecordSession({}, challenge_file=cache, clock=lambda: T0 + 5 * 60)
    asyncio.run(note.fetch_raw({}, 1, session=s))  # 5 分钟时还能用
    assert json.loads(cache.read_text())["last_ok_at"] == T0 + 300
    assert fake.solved == []

    fake.client.need = "NEW"
    s = RecordSession({}, challenge_file=cache, clock=lambda: T0 + 25 * 60)
    asyncio.run(note.fetch_raw({}, 1, session=s))  # 25 分钟时被拒
    data = json.loads(cache.read_text())
    assert (data["challenge"], data["obtained_at"], data["last_ok_at"]) == ("NEW", T0 + 1500, T0 + 1500)  # 重试成功
    assert data["lifetimes"] == [{"obtained_at": T0, "rejected_at": T0 + 1500, "last_ok_at": T0 + 300}]
    assert set(data) == {"challenge", "obtained_at", "last_ok_at", "lifetimes"}  # 只存 challenge 和时间
    assert session.lifetimes(cache) == [(300, 1500)] and session.estimate(cache) == 1500
    if sys.platform != "win32":  # Windows 没有 POSIX 权限位（chmod 只管只读属性）
        assert oct(cache.stat().st_mode)[-3:] == "600"

    # 新 challenge 再被拒一次：统计累加，估计取中位数
    s = RecordSession({}, challenge_file=cache, clock=lambda: T0 + 40 * 60)
    fake.client.need = "NEWEST"
    monkeypatch.setattr(mihoyo, "pass_challenge", lambda *a, **kw: "NEWEST")
    asyncio.run(note.fetch_raw({}, 1, session=s))
    assert session.lifetimes(cache) == [(300, 1500), (0, 900)] and session.estimate(cache) == 1200


def test_expiry_hint_and_doctor_lines(tmp_path):
    cache = tmp_path / "challenge.json"
    assert session.expiry_hint(cache, T0) == ""  # 没有缓存
    write_cache(cache, "C", T0, lifetimes=[{"obtained_at": 0, "rejected_at": 1200, "last_ok_at": 300}])
    assert session.expiry_hint(cache, T0 + 10 * 60) == ""  # 还没到估计有效期
    assert session.expiry_hint(cache, T0 + 25 * 60) == "上次人机验证是 25 分钟前，按以往记录估计约 20 分钟失效，这次可能要验证"
    lines = session.describe(cache, T0 + 25 * 60)
    assert lines[0] == "当前缓存的 challenge 是 25 分钟前拿到的"
    assert "被拒 1 次，估计有效期约 20 分钟" in lines[1] and lines[2] == "  拿到后 5 分钟仍可用，20 分钟时被拒"
    write_cache(cache, "C", T0)
    assert session.describe(cache, T0)[-1] == "还没有 challenge 被拒的记录，有效期未知"


def test_save_challenge_keeps_lifetimes(tmp_path):
    cache = tmp_path / "challenge.json"
    write_cache(cache, "A", T0, last_ok_at=T0 + 1, lifetimes=[{"obtained_at": 1, "rejected_at": 2}])
    mihoyo.save_challenge("B", cache)
    data = json.loads(cache.read_text())
    assert data["challenge"] == "B" and data["lifetimes"] == [{"obtained_at": 1, "rejected_at": 2}]
    assert "last_ok_at" not in data


# ---------- 便笺缓存 ----------

NOW = datetime(2026, 11, 9, 22, 0, tzinfo=CN)


def test_advance_resin_and_expeditions():
    n = note.parse(RAW, NOW, ICONS)  # 150/200，24000 秒回满；第二个派遣还剩 7260 秒
    assert note.advance(n, NOW).resin == 150
    later = note.advance(n, NOW + timedelta(minutes=7, seconds=59))
    assert later.resin == 150
    later = note.advance(n, NOW + timedelta(minutes=8))
    assert later.resin == 151 and later.fetched_at == NOW and later.projected_at == NOW + timedelta(minutes=8)
    assert later.expeditions[1].remaining == 7260 - 480 and not later.expeditions[1].finished
    assert n.resin == 150  # 不改原对象
    done = note.advance(n, NOW + timedelta(hours=7))
    assert done.resin == 200 and done.resin_full and all(e.finished for e in done.expeditions)
    assert note.age_text(later) == "8 分钟前拉取，树脂和派遣按时间推算"
    assert note.resin_line(later) == "原粹树脂 151/200，明天 04:40 回满"


def test_load_cached_age_and_game_day(store, tmp_path):
    (p, _) = login(store)
    assert note.load_cached(p, NOW) is None
    note.save_cache(RAW, p.note_file, NOW)
    assert note.load_cached(p, NOW + timedelta(minutes=9), 10).resin == 151
    assert note.load_cached(p, NOW + timedelta(minutes=11), 10) is None
    assert note.load_cached(p, NOW + timedelta(minutes=5), 0) is None
    late = datetime(2026, 11, 10, 3, 55, tzinfo=CN)
    note.save_cache(RAW, p.note_file, late)
    assert note.load_cached(p, late + timedelta(minutes=4)) is not None
    assert note.load_cached(p, late + timedelta(minutes=6)) is None  # 跨过凌晨 4 点换日


@pytest.fixture
def offline_today(monkeypatch, tmp_path):
    from test_briefing import ANNS, DOMAINS, meta

    from teyvat_copilot.gacha import announce
    from teyvat_copilot.game import metadata

    monkeypatch.setattr(config, "CONFIG_FILE", tmp_path / "config.json")
    monkeypatch.delenv("TC_NOTE_CACHE_MINUTES", raising=False)
    monkeypatch.setattr(metadata, "Metadata", lambda *a, **kw: meta())
    monkeypatch.setattr(metadata, "fetch_domains", lambda *a, **kw: DOMAINS)
    monkeypatch.setattr(announce, "load", lambda *a, **kw: (ANNS, []))
    fetched = []

    def fetch(profile, icons=None, now=None, solver=None):
        fetched.append(now)
        note.save_cache(RAW, profile.note_file, now)
        return note.parse(RAW, now, icons)

    monkeypatch.setattr(note, "fetch", fetch)
    return fetched


def run(monkeypatch, *argv):
    monkeypatch.setattr(sys, "argv", ["tc", *argv])
    cli.main()


def test_cli_today_uses_cached_note(store, monkeypatch, capsys, offline_today):
    (p, _) = login(store)
    note.save_cache(RAW, p.note_file, datetime.now(CN) - timedelta(minutes=3))
    run(monkeypatch, "today")
    out = capsys.readouterr().out
    assert offline_today == [] and "3 分钟前拉取" in out
    run(monkeypatch, "today", "--fresh")
    assert len(offline_today) == 1 and "分钟前拉取" not in capsys.readouterr().out
    config.set_value("note.cache_minutes", "0")
    run(monkeypatch, "today")
    assert len(offline_today) == 2


# ---------- tc refresh ----------

def test_cli_refresh_one_verification(store, monkeypatch, capsys, fake):
    from teyvat_copilot.game import metadata

    (p, _) = login(store)
    write_cache(p.challenge_file, "OLD", int(time.time()) - 600, lifetimes=[{"obtained_at": 0, "rejected_at": 60}])
    monkeypatch.setattr(metadata, "Metadata", lambda *a, **kw: SimpleNamespace(avatars=lambda: {}))
    monkeypatch.setattr(cli, "_names", lambda meta=None: SimpleNamespace(to_good=lambda inv: inv, missing=lambda inv: []))
    monkeypatch.setattr(passport, "web_cookies", lambda account: {})
    run(monkeypatch, "refresh")
    out = capsys.readouterr().out
    assert "估计约 1 分钟失效，这次可能要验证" in out  # 命令开头的提示
    assert len(fake.solved) == 1
    # 便笺在最前面：第一个请求验证过，后面角色、战绩直接带新 challenge
    assert fake.client.calls[:3] == ["note", "note", "characters"]
    assert "[角色同步]" in out and "[战绩]" in out and "[活动日历]" in out and "原粹树脂 150/200" in out
    assert p.mihoyo_file.exists() and (p.records_dir / "index.json").exists() and p.note_file.exists()
    assert len(session.lifetimes(p.challenge_file)) == 2
