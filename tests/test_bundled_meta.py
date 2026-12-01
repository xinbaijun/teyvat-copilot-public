"""随包的游戏元数据快照（game/bundled/）：不联网就能读；tc meta bundle 用假的下载函数生成。"""

import json

import httpx
import pytest

from teyvat_copilot.game import bundle, metadata
from teyvat_copilot.game.metadata import BUNDLED_DIR, Metadata, fetch_domains, manifest


@pytest.fixture
def no_network(monkeypatch):
    def boom(*a, **kw):
        raise AssertionError("读随包元数据不应该发网络请求")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", boom)
    monkeypatch.setattr(httpx, "get", boom)


def test_bundled_snapshot_loads_without_network(no_network):
    meta = Metadata()
    assert meta.root == BUNDLED_DIR
    avatars = meta.avatars()
    assert len(avatars) > 100 and meta.avatar_by_name()["胡桃"]["Id"] == 10000046
    assert meta.load("Avatar/10000046")["Name"] == "胡桃"
    for name in bundle.BUNDLED_CHS:  # 代码用到的文件都在
        assert meta.load(name)
    en = meta.localized("EN")
    assert en.avatars()[10000046]["Name"] == "Hu Tao"
    assert set(en.load("Weapon")[0]) == {"Id", "Name"}  # EN 只留名字
    domains = fetch_domains()
    assert len(domains) > 100 and all("name" in d for d in domains)


def test_manifest_and_licenses_present():
    m = manifest()
    assert len(m["snap_metadata"]["commit"]) == 40 and m["snap_metadata"]["license"] == "MIT"
    assert m["genshin_db"]["license"] == "MIT" and m["genshin_db"]["domains"] > 0
    assert m["generated_at"]
    for rel, info in m["files"].items():
        assert (BUNDLED_DIR / rel).stat().st_size == info["bytes"], rel
    assert "MIT License" in (BUNDLED_DIR / "LICENSE-Snap.Metadata.txt").read_text(encoding="utf-8")
    assert "MIT License" in (BUNDLED_DIR / "LICENSE-genshin-db.txt").read_text(encoding="utf-8")


def test_missing_file_is_key_error(tmp_path):
    with pytest.raises(KeyError):
        Metadata(tmp_path).load("Weapon")
    with pytest.raises(KeyError):
        fetch_domains(tmp_path)
    assert metadata.manifest(tmp_path) == {}


def test_old_data_meta_cache_is_ignored(tmp_path, monkeypatch, no_network):
    """老用户数据目录里的 meta/（以前的下载缓存）不再读，也不会被删或改。"""
    old = tmp_path / "meta"
    old.mkdir()
    (old / "Weapon.json").write_text("[]", encoding="utf-8")
    (old / "Meta.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(metadata, "META_DIR", old)
    assert Metadata().load("Weapon") and (old / "Weapon.json").read_text(encoding="utf-8") == "[]"


SHA = "a" * 40
FEED = f"""<feed><entry><id>tag:github.com,2008:Grit::Commit/{SHA}</id>
<title>
        update to 9.9
    </title>
    <updated>2026-11-07T12:05:25Z</updated></entry></feed>"""


def fake_get(calls):
    chs_names = list(bundle.BUNDLED_CHS)

    def get(url, params=None):
        calls.append(url)
        if url == bundle.SNAP_FEED:
            return FEED
        if url.endswith("/LICENSE"):
            return "MIT License\n"
        if url.endswith("/domains"):
            assert params == bundle.DOMAINS_PARAMS
            return json.dumps([{"name": "秘境"}])
        assert f"/{SHA}/Genshin/" in url
        lang, name = url.split("/Genshin/")[1].removesuffix(".json").split("/", 1)
        if name == "Meta":
            return json.dumps({n: f"h-{n}" for n in chs_names + ["Material", "Avatar/1", "Avatar/2", "Achievement"]})
        if name.startswith("Avatar/"):
            i = int(name.split("/")[1])
            return json.dumps({"Id": i, "Name": f"{lang}{i}", "SkillDepot": {"x": 1}})
        if name == "ReliquarySet":
            return json.dumps([{"SetId": 1, "Name": f"{lang}套装", "Descriptions": ["长"]}])
        return json.dumps([{"Id": 1, "Name": f"{lang}{name}", "Description": "长文本"}])
    return get


def test_bundle_builds_snapshot_with_fakes(tmp_path):
    calls = []
    out = tmp_path / "bundled"
    out.mkdir()
    (out / "stale.json").write_text("{}", encoding="utf-8")  # 旧快照里的文件整体替换
    m = bundle.bundle(out, get=fake_get(calls))
    assert not (out / "stale.json").exists() and not (tmp_path / "bundled.tmp").exists()
    assert m["snap_metadata"]["commit"] == SHA and m["snap_metadata"]["commit_title"] == "update to 9.9"
    assert m["snap_metadata"]["commit_date"] == "2026-11-07T12:05:25Z" and m["genshin_db"]["domains"] == 1
    assert json.loads((out / "MANIFEST.json").read_text(encoding="utf-8")) == m
    assert m["files"]["CHS/Weapon.json"]["source_hash"] == "h-Weapon"
    assert not any("Achievement" in u for u in calls)  # 没用到的文件不下载
    meta = Metadata(out)
    assert meta.avatar_ids() == [1, 2] and meta.load("Avatar/2")["SkillDepot"] == {"x": 1}  # CHS 原样
    assert meta.localized("EN").load("Avatar") == {"1": {"Id": 1, "Name": "EN1"}, "2": {"Id": 2, "Name": "EN2"}}
    assert meta.localized("EN").load("ReliquarySet") == [{"SetId": 1, "Name": "EN套装"}]
    assert fetch_domains(out) == [{"name": "秘境"}]
    text = (out / "CHS" / "Weapon.json").read_text(encoding="utf-8")
    assert text.startswith("[\n{") and json.loads(text)[0]["Name"] == "CHSWeapon"  # 一条记录一行


def test_bundle_failure_keeps_old_snapshot(tmp_path):
    calls = []
    good = fake_get(calls)

    def broken(url, params=None):
        if url.endswith("/domains"):
            raise httpx.ConnectError("断网")
        return good(url, params)

    out = tmp_path / "bundled"
    out.mkdir()
    (out / "MANIFEST.json").write_text('{"old": true}', encoding="utf-8")
    with pytest.raises(httpx.ConnectError):
        bundle.bundle(out, get=broken)
    assert json.loads((out / "MANIFEST.json").read_text(encoding="utf-8")) == {"old": True}


def test_bundle_pinned_ref_skips_feed(tmp_path):
    calls = []
    m = bundle.bundle(tmp_path / "b", ref=SHA, get=fake_get(calls))
    assert bundle.SNAP_FEED not in calls and m["snap_metadata"]["commit"] == SHA
