"""角色头像：运行时下载、缓存在本机。候选顺序：战绩 index 里的官方地址 → 米游社观测枢（按中文名）→ Enka.Network；
下载一次就缓存、失败有冷却、连不上的域名整个跳过、离线读缓存，路由不能穿越目录。不联网（下载和观测枢接口都是假的）。"""

import json
import time

import httpx
import pytest
from test_web import authed, offline, seed  # noqa: F401 offline 是 fixture

from teyvat_copilot.account import records
from teyvat_copilot.service import avatars

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
WEBP = b"RIFF\x00\x00\x00\x00WEBPVP8 " + b"\x00" * 32
HUTAO = "https://act-webstatic.mihoyo.com/hk4e/e20200928calculate/item_icon/67c7f6c8/aaa.png"
TRAVELER = "https://act-webstatic.mihoyo.com/hk4e/e20200928calculate/item_icon/67c7f6c8/bbb.png"
INDEX = {"role": {"nickname": "测试员", "level": 60}, "avatars": [
    {"id": 10000046, "name": "胡桃", "image": HUTAO},
    {"id": 10000005, "name": "旅行者", "image": TRAVELER},
    {"id": 1, "name": "坏地址", "image": "https://evil.example.com/x.png"},
    {"id": 2, "name": "明文", "image": "http://act-webstatic.mihoyo.com/x.png"},
]}
OBC_HUTAO = "https://uploadstatic.mihoyo.com/ys-obc/2021/08/23/75276545/hutao.png"
OBC_ZHONGLI = "https://uploadstatic.mihoyo.com/ys-obc/2021/08/23/75276545/zhongli.png"
OBC_NEW = "https://act-upload.mihoyo.com/wiki-user-upload/2026/10/25/50494840/new.png"
OBC_WIND_1 = "https://act-upload.mihoyo.com/wiki-user-upload/2025/06/19/50494840/wind1.png"
OBC_WIND_2 = "https://act-upload.mihoyo.com/wiki-user-upload/2025/06/19/50494840/wind2.png"
OBC_ROCK = "https://act-upload.mihoyo.com/wiki-user-upload/2025/06/19/50494840/rock.png"
OBC_RESPONSE = {"retcode": 0, "message": "OK", "data": {"list": [{"id": 25, "name": "角色", "list": [
    {"content_id": 1627, "title": "胡桃", "icon": OBC_HUTAO},
    {"content_id": 1, "title": "钟离", "icon": OBC_ZHONGLI},
    {"content_id": 2, "title": "米提亚 ", "icon": OBC_NEW},  # 元数据快照之后的新角色，名字带空格
    {"content_id": 3, "title": "旅行者·风", "icon": OBC_WIND_1},
    {"content_id": 4, "title": "旅行者·风", "icon": OBC_WIND_2},  # 同名的第二条（男女主）
    {"content_id": 5, "title": "旅行者·岩", "icon": OBC_ROCK},
    {"content_id": 6, "title": "外链", "icon": "https://evil.example.com/a.png"},
    {"content_id": 7, "title": "../穿越", "icon": OBC_HUTAO},
    "坏记录",
]}]}}
ROSTER = {"胡桃": "UI_AvatarIcon_Hutao", "钟离": "UI_AvatarIcon_Zhongli", "可莉": "UI_AvatarIcon_Klee",
          **avatars.EXTRA}


def enka(icon: str) -> str:
    return avatars.ENKA.format(icon=icon)


def small(url: str) -> str:
    return f"{url}?{avatars.OSS_RESIZE}"


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    """元数据换成 ROSTER，进程内的缓存和失败记录清空。"""
    monkeypatch.setattr(avatars, "roster", lambda: ROSTER)
    avatars.reset()
    yield
    avatars.reset()


@pytest.fixture
def net(monkeypatch):
    """假的网络：obc 是观测枢接口的返回（None 表示请求失败），down 里的地址下载失败，其余返回图片。记下所有请求。"""
    state = {"obc": OBC_RESPONSE, "down": set(), "calls": [], "obc_calls": 0}

    def fake_download(url):
        state["calls"].append(url)
        if url in state["down"] or "*" in state["down"]:
            return None
        return WEBP if "x-oss-process" in url else PNG

    def fake_obc():
        state["obc_calls"] += 1
        return avatars.parse_obc(state["obc"]) if state["obc"] else {}

    monkeypatch.setattr(avatars, "_download", fake_download)
    monkeypatch.setattr(avatars, "_fetch_obc", fake_obc)
    return state


def with_index(store, data=INDEX):
    p = seed(store)[0]
    records.save([records.Record("index", fetched_at="now", data=data)], p.records_dir)
    return p


def test_allowed_hosts():
    assert avatars.allowed(HUTAO) and avatars.allowed(OBC_NEW)
    assert not avatars.allowed("http://act-webstatic.mihoyo.com/a.png")  # 只走 https
    assert not avatars.allowed("https://enka.network/ui/UI_AvatarIcon_Hutao.png")  # 战绩、观测枢里不认第三方地址
    assert not avatars.allowed("https://act-webstatic.mihoyo.com.evil.com/a.png")
    assert not avatars.allowed("https://user@act-webstatic.mihoyo.com/a.png")
    assert not avatars.allowed("https://act-webstatic.mihoyo.com:8443/a.png")
    assert not avatars.allowed("https://act-webstatic.mihoyo.com/a.html")
    assert not avatars.allowed("file:///etc/passwd")
    # 下载时另外放行我们自己拼的 Enka 地址，别的 Enka 路径不行
    assert avatars._downloadable(enka("UI_AvatarIcon_Hutao")) and avatars._downloadable(small(OBC_NEW))
    for bad in ("https://enka.network/api/uid/1", "https://enka.network/ui/../x.png", "http://enka.network/ui/UI_AvatarIcon_A.png",
                "https://enka.network/ui/UI_AvatarIcon_A.png?x=1", "https://enka.network/ui/a/UI_AvatarIcon_A.png"):
        assert not avatars._downloadable(bad), bad


def test_parse_obc():
    got = avatars.parse_obc(OBC_RESPONSE)
    assert got == {"胡桃": OBC_HUTAO, "钟离": OBC_ZHONGLI, "米提亚": OBC_NEW, "旅行者·风": OBC_WIND_1, "旅行者·岩": OBC_ROCK}
    for bad in (None, {}, {"data": None}, {"data": {"list": "x"}}, {"data": {"list": [None, {"list": "x"}]}}, []):
        assert avatars.parse_obc(bad) == {}


def test_official_icons_only_allowlisted(store):
    with_index(store)
    assert avatars.official_icons(store) == {"胡桃": HUTAO, "旅行者": TRAVELER}
    assert avatars.url_for(store, "旅行者（岩）") == TRAVELER  # 带元素后缀的名字对上基础名
    assert avatars.url_for(store, "../../etc/passwd") is None
    assert avatars.url_for(store, "钟离") is None


def test_candidate_order(store, net):
    with_index(store)
    assert list(avatars.candidates(store, "胡桃")) == [HUTAO, small(OBC_HUTAO), enka("UI_AvatarIcon_Hutao")]
    assert list(avatars.candidates(store, "钟离")) == [small(OBC_ZHONGLI), enka("UI_AvatarIcon_Zhongli")]
    assert list(avatars.candidates(store, "米提亚")) == [small(OBC_NEW)]  # 元数据里没有：只有观测枢
    assert list(avatars.candidates(store, "可莉")) == [enka("UI_AvatarIcon_Klee")]  # 观测枢里没有：只有 Enka
    # 旅行者：自己的官方头像 → Enka 的荧 → 观测枢「旅行者·<元素>」的第一条（分不出男女，排最后）
    assert list(avatars.candidates(store, "旅行者（岩）")) == [TRAVELER, enka("UI_AvatarIcon_PlayerGirl"), small(OBC_ROCK)]
    assert list(avatars.candidates(store, "旅行者")) == [TRAVELER, enka("UI_AvatarIcon_PlayerGirl"), small(OBC_WIND_1)]
    assert list(avatars.candidates(store, "奇偶·男性")) == [enka("UI_AvatarIcon_MannequinBoy")]
    assert list(avatars.candidates(store, "没有的角色")) == []
    assert list(avatars.candidates(store, "../坏名")) == []


def test_obc_map_cached_with_ttl(store, net, monkeypatch):
    assert avatars.obc_icons(store)["米提亚"] == OBC_NEW
    f = avatars.obc_file(store)
    assert f.parent == store.root / "cache" / "avatars"
    assert json.loads(f.read_text(encoding="utf-8"))["icons"]["胡桃"] == OBC_HUTAO
    avatars.reset()  # 进程重启：读本机文件，不再请求
    assert avatars.obc_icons(store)["钟离"] == OBC_ZHONGLI and net["obc_calls"] == 1
    later = time.time() + avatars.OBC_TTL + 10  # 过期了：重新请求
    monkeypatch.setattr(avatars.time, "time", lambda: later)
    net["obc"] = {"retcode": 0, "data": {"list": [{"list": [{"title": "胡桃", "icon": OBC_ZHONGLI}]}]}}
    assert avatars.obc_icons(store) == {"胡桃": OBC_ZHONGLI} and net["obc_calls"] == 2


def test_obc_failure_keeps_old_map_and_backs_off(store, net, monkeypatch):
    assert avatars.obc_icons(store)["胡桃"] == OBC_HUTAO
    later = time.time() + avatars.OBC_TTL + 10
    monkeypatch.setattr(avatars.time, "time", lambda: later)
    net["obc"] = None  # 接口挂了：先用旧的，冷却期内不再请求
    assert avatars.obc_icons(store)["胡桃"] == OBC_HUTAO
    assert avatars.obc_icons(store)["胡桃"] == OBC_HUTAO
    assert net["obc_calls"] == 2


def test_new_character_refreshes_stale_map(store, net, monkeypatch):
    net["obc"] = {"retcode": 0, "data": {"list": [{"list": [{"title": "胡桃", "icon": OBC_HUTAO}]}]}}
    assert list(avatars.candidates(store, "米提亚")) == []  # 列表刚取过：不为一个对不上的名字反复请求
    assert net["obc_calls"] == 1
    later = time.time() + avatars.OBC_STALE + 10
    monkeypatch.setattr(avatars.time, "time", lambda: later)
    net["obc"] = OBC_RESPONSE  # 一小时后新角色上了观测枢
    assert list(avatars.candidates(store, "米提亚")) == [small(OBC_NEW)] and net["obc_calls"] == 2
    assert list(avatars.candidates(store, "可莉")) == [enka("UI_AvatarIcon_Klee")] and net["obc_calls"] == 2  # 元数据里有的不提前刷新


def test_index_route(store, offline, net):
    with_index(store)
    c = authed(store)
    assert c.get("/api/assets/avatars").json()["names"] == sorted({*ROSTER, "胡桃", "旅行者"})
    assert net["obc_calls"] == 0  # 名单只读本机文件
    avatars.obc_icons(store)
    names = c.get("/api/assets/avatars").json()["names"]
    assert "米提亚" in names and "旅行者·风" not in names


def test_obc_first_and_cached_once(store, offline, net):
    c = authed(store)
    r = c.get("/api/assets/avatar/钟离")
    assert r.status_code == 200 and r.content == WEBP and r.headers["content-type"] == "image/webp"
    assert "Content-Security-Policy" in r.headers
    assert c.get("/api/assets/avatar/钟离").content == WEBP
    assert net["calls"] == [small(OBC_ZHONGLI)]  # 第二次读缓存
    f = avatars.cached_file(store, small(OBC_ZHONGLI))
    assert f.exists() and f.parent == store.root / "cache" / "avatars"
    avatars.reset()
    net["down"] = {"*"}  # 进程重启、断网：照样从缓存出图，也不请求观测枢
    assert c.get("/api/assets/avatar/钟离").content == WEBP
    assert net["calls"] == [small(OBC_ZHONGLI)] and net["obc_calls"] == 1


def test_official_first_when_owned(store, offline, net):
    with_index(store)
    c = authed(store)
    assert c.get("/api/assets/avatar/胡桃").content == PNG
    assert c.get("/api/assets/avatar/旅行者（风）").content == PNG
    assert net["calls"] == [HUTAO, TRAVELER] and net["obc_calls"] == 0  # 官方头像命中：不碰观测枢


def test_falls_back_to_enka(store, offline, net):
    net["obc"] = None  # 观测枢接口不通
    c = authed(store)
    r = c.get("/api/assets/avatar/钟离")
    assert r.status_code == 200 and r.content == PNG
    assert net["calls"] == [enka("UI_AvatarIcon_Zhongli")]
    avatars.reset()
    net["obc"], net["down"] = OBC_RESPONSE, {small(OBC_HUTAO)}  # 观测枢有，但图片下载失败
    assert c.get("/api/assets/avatar/胡桃").content == PNG
    assert net["calls"][1:] == [small(OBC_HUTAO), enka("UI_AvatarIcon_Hutao")]


def test_traveler_without_index_uses_enka_then_obc(store, offline, net):
    c = authed(store)
    assert c.get("/api/assets/avatar/旅行者（岩）").content == PNG
    net["down"] = {enka("UI_AvatarIcon_PlayerGirl")}
    avatars.reset()
    for f in avatars.cache_dir(store).glob("*.img"):
        f.unlink()
    assert c.get("/api/assets/avatar/旅行者（岩）").content == WEBP  # Enka 不通：观测枢的旅行者·岩


def test_all_fail_404_and_backoff(store, offline, net):
    with_index(store)
    net["down"] = {"*"}
    c = authed(store)
    r = c.get("/api/assets/avatar/胡桃")
    assert r.status_code == 404 and r.json()["error"]["code"] == "not_found"
    tried = [HUTAO, small(OBC_HUTAO), enka("UI_AvatarIcon_Hutao")]
    assert net["calls"] == tried
    assert c.get("/api/assets/avatar/胡桃").status_code == 404
    assert net["calls"] == tried  # 冷却期内不再请求
    net["down"] = set()
    avatars.reset()
    assert c.get("/api/assets/avatar/胡桃").content == PNG


def test_host_down_skips_other_urls(store, monkeypatch):
    """连不上的域名（超时、拒绝连接）冷却期内整个跳过：断网时不会每个头像都等一次超时。"""
    calls = []

    def handler(request):
        calls.append(str(request.url))
        raise httpx.ConnectTimeout("timeout", request=request)

    real = httpx.Client
    monkeypatch.setattr(avatars.httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    monkeypatch.setattr(avatars, "obc_icons", lambda *a, **kw: {})
    assert avatars.get(store, "胡桃") is None and avatars.get(store, "钟离") is None
    assert calls == [enka("UI_AvatarIcon_Hutao")]


def test_unknown_and_bad_names_never_fetch(store, offline, net):
    with_index(store)
    c = authed(store)
    for name in ("没有的角色", "坏地址", "明文", "外链", "..%2F..%2Fconfig.json", "a" * 60, "%00", "UI_AvatarIcon_Hutao.png"):
        r = c.get(f"/api/assets/avatar/{name}")
        assert r.status_code == 404, name
    assert net["calls"] == []


def test_requires_session(store, offline, net):
    from test_web import make_client

    with_index(store)
    assert make_client(store).get("/api/assets/avatar/胡桃").status_code == 401


def test_download_rejects_non_image_and_redirect(monkeypatch):
    def handler(request):
        if request.url.path.endswith("redirect.png"):
            return httpx.Response(302, headers={"Location": "http://127.0.0.1/x.png"})
        if request.url.path.endswith("html.png"):
            return httpx.Response(200, content=b"<html>")
        if request.url.path.endswith("big.png"):
            return httpx.Response(200, content=PNG + b"\x00" * avatars.MAX_BYTES)
        return httpx.Response(200, content=PNG)

    real = httpx.Client
    monkeypatch.setattr(avatars.httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    base = "https://act-webstatic.mihoyo.com/x/"
    assert avatars._download(base + "ok.png") == PNG
    assert avatars._download(enka("UI_AvatarIcon_Hutao")) == PNG
    assert avatars._download(base + "redirect.png") is None  # 不跟随跳转
    assert avatars._download(base + "html.png") is None
    assert avatars._download(base + "big.png") is None
    assert avatars._download("https://evil.example.com/x.png") is None  # 不在白名单：不发请求


def test_fetch_obc(monkeypatch):
    seen = []

    def handler(request):
        seen.append(request.url)
        return httpx.Response(200, json=OBC_RESPONSE)

    real = httpx.Client
    monkeypatch.setattr(avatars.httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    assert avatars._fetch_obc()["米提亚"] == OBC_NEW
    assert seen[0].host == "api-takumi-static.mihoyo.com" and seen[0].params["channel_id"] == "25"
    monkeypatch.setattr(avatars.httpx, "Client", lambda **kw: real(
        transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"retcode": -1, "data": None})), **kw))
    assert avatars._fetch_obc() == {}


def test_corrupt_caches_are_ignored(store):
    p = seed(store)[0]
    (p.records_dir / "index.json").write_text("{bad", encoding="utf-8")
    assert avatars.official_icons(store) == {}
    p.records_dir.joinpath("index.json").write_text(json.dumps({"kind": "index", "data": {"avatars": "x"}}))
    assert avatars.official_icons(store) == {}
    f = avatars.obc_file(store)
    f.parent.mkdir(parents=True)
    f.write_text("{bad", encoding="utf-8")
    assert avatars._read_obc(store) == (0.0, {})
    f.write_text(json.dumps({"fetched_at": time.time(), "icons": {"胡桃": "https://evil.example.com/a.png", "钟离": OBC_ZHONGLI}}))
    assert avatars._read_obc(store)[1] == {"钟离": OBC_ZHONGLI}


def test_real_roster_has_icons(monkeypatch):
    """真实的随包元数据：每个角色都有合规的头像文件名（Enka 回退要用），加上旅行者、奇偶。"""
    monkeypatch.undo()
    avatars.reset()
    got = avatars.roster()
    assert len(got) > 100 and got["胡桃"] == "UI_AvatarIcon_Hutao" and {"旅行者", "奇偶·男性", "奇偶·女性"} <= set(got)
