import json
import sys

import pytest

from teyvat_copilot import cli
from teyvat_copilot.account import gacha_log, passport
from teyvat_copilot.account.store import AccountError
from teyvat_copilot.models import GachaRecord, Inventory

ROLES = [{"game_uid": "100000001", "region": "cn_gf01", "region_name": "天空岛", "nickname": "大号", "level": 60},
         {"game_uid": "500000001", "region": "cn_qd01", "region_name": "世界树", "nickname": "B服号", "level": 40}]


def run(monkeypatch, *argv, answer=None):
    monkeypatch.setattr(sys, "argv", ["tc", *argv])
    if answer is not None:
        monkeypatch.setattr("builtins.input", lambda *_: answer)
    cli.main()


def login(store, aid="1001", roles=ROLES, stoken="fake-stoken"):
    store.save_account(passport.Account(aid=aid, mid="m", stoken=stoken, device_id="dev"))
    return store.add_roles(aid, roles)


# ---------- 旧布局迁移 ----------

def legacy(store):
    old = store.legacy_dir
    old.mkdir(parents=True)
    passport.Account(aid="1001", mid="m", stoken="fake", game_uid="100000001", region="cn_gf01",
                     nickname="大号").save(old / "account.json")
    (old / "challenge.json").write_text("{}")
    (old / "challenge.json").chmod(0o600)
    (old / "device.json").write_text('{"device_id": "dev"}')
    for name in ("mihoyo.good.json", "inventory.good.json", "inventory.merged.good.json"):
        (old / name).write_text("{}")
    (old / "gacha_100000001.uigf.json").write_text("{}")
    (old / "gacha_200000002.uigf.json").write_text("{}")  # 用 --url 拉的别的 UID
    (store.root / "advice").mkdir()
    (store.root / "advice/abyss_local.json").write_text("{}")
    return old


def test_migrate_legacy_layout(store):
    old = legacy(store)
    msg = store.migrate()
    assert "米游社账号 1001，UID 100000001" in msg and "9 个文件" in msg
    acc = store.root / "accounts/1001"
    if sys.platform != "win32":  # Windows 没有 POSIX 权限位（chmod 只管只读属性）
        assert oct((acc / "account.json").stat().st_mode)[-3:] == "600"  # 权限跟着文件走
        assert oct((acc / "challenge.json").stat().st_mode)[-3:] == "600"
    assert (store.root / "device.json").exists()
    for name in ("mihoyo.good.json", "inventory.good.json", "inventory.merged.good.json", "gacha_100000001.uigf.json",
                 "advice/abyss_local.json"):
        assert (acc / "100000001" / name).exists()
    assert (store.root / "accounts/local/200000002/gacha_200000002.uigf.json").exists()
    assert not old.exists() and not (store.root / "advice").exists()
    cur = store.current()
    assert (cur.aid, cur.uid, cur.region, cur.nickname) == ("1001", "100000001", "cn_gf01", "大号")
    assert cur.account().stoken == "fake" and cur.account().game_uid == "100000001"
    assert store.migrate() is None  # 幂等
    assert [p.key for p in store.profiles()] == [("1001", "100000001"), ("local", "200000002")]


def test_migrate_keeps_existing_files_and_unknown_files(store):
    old = legacy(store)
    (old / "notes.txt").write_text("x")
    target = store.root / "accounts/1001/100000001/mihoyo.good.json"
    target.parent.mkdir(parents=True)
    target.write_text("new")  # 新布局里已经有的不覆盖
    msg = store.migrate()
    assert "没有动" in msg and target.read_text() == "new"
    assert (old / "notes.txt").exists() and (old / "mihoyo.good.json").exists()
    assert store.migrate() is None


def test_migrate_runs_once_from_cli(store, monkeypatch, capsys):
    legacy(store)
    run(monkeypatch, "account", "list")
    out = capsys.readouterr().out
    assert out.startswith("已把旧的") and "* UID 100000001" in out
    run(monkeypatch, "account", "list")
    assert "已把旧的" not in capsys.readouterr().out


def test_no_legacy_no_migration(store):
    assert store.migrate() is None and not store.accounts_dir.exists()


# ---------- 账号列表、切换、备注、删除 ----------

def test_list_use_rename_without_tokens(store, monkeypatch, capsys):
    login(store, stoken="SECRET-STOKEN")
    login(store, aid="2002", roles=[{"game_uid": "100000003", "nickname": "小号", "region_name": "天空岛"}])
    run(monkeypatch, "account", "list")
    out = capsys.readouterr().out
    assert "米游社账号 1001" in out and "米游社账号 2002" in out and "* UID 100000001" in out
    assert "SECRET" not in out and "stoken" not in out
    run(monkeypatch, "account", "use", "小号")
    assert store.current().uid == "100000003"
    run(monkeypatch, "account", "rename", "500000001", "B服")
    assert store.resolve("B服").uid == "500000001"
    capsys.readouterr()
    run(monkeypatch, "account", "list")
    assert "* UID 100000003" in capsys.readouterr().out
    assert json.loads(store.current_file.read_text()) == {"aid": "2002", "uid": "100000003"}


def test_resolve_by_uid_aid_nickname(store):
    login(store)
    assert store.resolve(None).uid == "100000001"  # 没有 current.json 时取第一个
    assert store.resolve("500000001").region == "cn_qd01"
    assert store.resolve("B服号").uid == "500000001"
    store.set_current(login(store, "2002", [{"game_uid": "100000003"}])[0])
    with pytest.raises(AccountError, match="对应多个账号"):  # aid 下两个 UID，当前账号又不在里面
        store.resolve("1001")
    store.set_current(store.resolve("500000001"))
    assert store.resolve("1001").uid == "500000001"  # 按 aid 指定时优先当前 UID
    with pytest.raises(AccountError, match="没找到"):
        store.resolve("不存在")


def test_account_option_on_commands(store, monkeypatch, tmp_path):
    login(store)
    good = tmp_path / "good.json"
    good.write_text(Inventory().model_dump_json())
    run(monkeypatch, "inventory-import", str(good), "--account", "B服号")
    assert store.resolve("500000001").scanned_file.exists()
    assert not store.resolve("100000001").scanned_file.exists()
    with pytest.raises(SystemExit, match="没找到账号"):
        run(monkeypatch, "inventory-import", str(good), "--account", "999")


def test_remove_needs_confirmation(store, monkeypatch):
    login(store)
    store.set_current(store.resolve("500000001"))
    run(monkeypatch, "account", "remove", "500000001", answer="n")
    assert store.resolve("500000001")
    run(monkeypatch, "account", "remove", "500000001", answer="y")
    assert [p.uid for p in store.profiles()] == ["100000001"]
    assert store.current().uid == "100000001"  # 当前账号被删后换成剩下的
    assert (store.accounts_dir / "1001/account.json").exists()  # 只删 UID 时凭证保留
    run(monkeypatch, "account", "remove", "1001", "--yes")
    assert store.profiles() == [] and not (store.accounts_dir / "1001").exists()
    assert not store.current_file.exists()


# ---------- 登录 ----------

def test_login_adds_or_updates_account(store, monkeypatch):
    acc = passport.Account(aid="1001", mid="m", stoken="s1")
    from teyvat_copilot.account import qr_login

    monkeypatch.setattr(qr_login, "make_ui", lambda *a: qr_login.TerminalUI())  # 不打开浏览器
    monkeypatch.setattr(passport, "login_by_qr", lambda dev, ui, **kw: acc)
    monkeypatch.setattr(passport, "fetch_game_roles", lambda a: ROLES)
    run(monkeypatch, "login", answer="1")
    f = store.accounts_dir / "1001/account.json"
    if sys.platform != "win32":  # Windows 没有 POSIX 权限位（chmod 只管只读属性）
        assert oct(f.stat().st_mode)[-3:] == "600"
    assert [p.uid for p in store.profiles()] == ["100000001", "500000001"] and store.current().uid == "500000001"
    p = store.resolve("100000001")
    p.remark = "主号"
    p.touch("synced_at")
    acc.stoken = "s2"
    run(monkeypatch, "login", answer="0")  # 已有账号：只更新凭证，备注名和同步时间保留
    assert passport.Account.load(f).stoken == "s2"
    p = store.resolve("主号")
    assert p.uid == "100000001" and p.synced_at and store.current().uid == "100000001"
    assert (store.root / "device.json").exists()


# ---------- --all ----------

def gacha_records(uid):
    return [GachaRecord(id="1", uid=uid, gacha_type="301", time="2026-11-01 00:00:00", name="x", item_type="角色",
                        rank_type="3")]


def test_gacha_fetch_all_continues_after_failure(store, monkeypatch, capsys):
    login(store)
    login(store, aid="2002", roles=[{"game_uid": "100000003", "region": "cn_gf01"}])

    def gen_authkey(account):
        if account.game_uid == "500000001":
            raise passport.PassportError("stoken 过期")
        return account.game_uid

    monkeypatch.setattr(passport, "gen_authkey", gen_authkey)
    monkeypatch.setattr(passport, "gacha_url_from_authkey", lambda k: k)
    monkeypatch.setattr(gacha_log, "fetch_gacha_type", lambda url, t, stop=None: gacha_records(url) if t == "301" else [])
    with pytest.raises(SystemExit) as e:
        run(monkeypatch, "gacha-fetch", "--all")
    assert e.value.code == 1
    out = capsys.readouterr().out
    assert "成功 2 个，失败 1 个（B服号（UID 500000001））" in out and "stoken 过期" in out
    for uid in ("100000001", "100000003"):
        p = store.resolve(uid)
        assert p.gacha_file.exists() and p.gacha_at
    assert not store.resolve("500000001").gacha_file.exists()


def test_sync_all_continues_after_failure(store, monkeypatch, capsys):
    login(store)
    synced = []

    def sync_profile(p, meta, names, ascension=False):
        if p.uid == "100000001":
            raise RuntimeError("要人机验证")
        synced.append(p.uid)

    monkeypatch.setattr("teyvat_copilot.game.metadata.Metadata", lambda: None)
    monkeypatch.setattr(cli, "_names", lambda meta=None: None)
    monkeypatch.setattr(cli, "sync_profile", sync_profile)
    with pytest.raises(SystemExit):
        run(monkeypatch, "sync", "--all")
    assert synced == ["500000001"] and "失败 1 个" in capsys.readouterr().out


def test_gacha_fetch_by_url_saves_under_record_uid(store, monkeypatch):
    login(store)
    monkeypatch.setattr(gacha_log, "fetch_gacha_type", lambda url, t, stop=None: gacha_records("500000001") if t == "301" else [])
    run(monkeypatch, "gacha-fetch", "--url", "u")  # 当前账号是 100000001，记录是 500000001 的
    assert store.resolve("500000001").gacha_file.exists()
    monkeypatch.setattr(gacha_log, "fetch_gacha_type", lambda url, t, stop=None: gacha_records("8") if t == "301" else [])
    run(monkeypatch, "gacha-fetch", "--url", "u")  # 不认识的 UID 放到 local 下
    assert (store.accounts_dir / "local/8/gacha_8.uigf.json").exists()
    with pytest.raises(AccountError, match="没有关联米游社账号"):
        store.resolve("8").account()
