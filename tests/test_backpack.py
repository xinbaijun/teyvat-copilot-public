"""背包的两步：第二步每批的来源、合并后每件物品的来源标注、两步的进度和过期提醒；上传截图 / 录屏识别
（截图、录屏、超过上限、手机比例被拒）。不跑真实 OCR：识别引擎换成假的，只验证上传、版式检查、进度和保存。"""

import json
from datetime import datetime, timedelta

import pytest
from PIL import Image
from test_web import authed, offline, seed, wait_job  # noqa: F401  offline 是 autouse 的 fixture，导入就生效

from teyvat_copilot.inventory import ocr
from teyvat_copilot.inventory.parse import Recognized
from teyvat_copilot.models import Artifact, Inventory, SubStat, Weapon
from teyvat_copilot.service import backpack
from teyvat_copilot.service import sync as svc_sync
from teyvat_copilot.web.routes import inventory as routes

CRIT = [SubStat(key="critRate_", value=3.9)]


@pytest.fixture(autouse=True)
def names(monkeypatch):
    """测试元数据里没有英文名表，Names.load 换成只认一个套装的（同 test_web 的截图识别测试）。"""
    from teyvat_copilot.game.names import Names

    monkeypatch.setattr(Names, "load", classmethod(lambda cls, meta: Names({"set": [("角斗士的终幕礼", "Gladiator's Finale")]})))


def art(slot="flower", level=20, location="", set_key="GladiatorsFinale", main="hp", subs=CRIT):
    return Artifact(setKey=set_key, slotKey=slot, level=level, mainStatKey=main, location=location, substats=subs)


def profile(store):
    p = store.add_roles("1", [{"game_uid": "100000001"}])[0]
    store.set_current(p)
    p.dir.mkdir(parents=True, exist_ok=True)
    return p


def mihoyo(p, inv):
    p.mihoyo_file.write_text(inv.model_dump_json(), encoding="utf-8")


def test_sources_follow_merge_rules(store):
    p = profile(store)
    worn, upgraded = art(location="HuTao"), art(slot="plume", level=16, location="HuTao", main="atk")
    only_mihoyo = art(slot="sands", location="HuTao", main="atk_")
    mihoyo(p, Inventory(artifacts=[worn, upgraded, only_mihoyo], weapons=[Weapon(key="StaffOfHoma", level=90, location="HuTao")]))
    # 第一批识别：身上那件（指纹相同，识别时漏了装备者）、强化到 +20 的羽毛（识别出也在胡桃身上）、一件闲置；
    # 第二批导入：一件闲置圣遗物和一把闲置武器
    scanned_plume = art(slot="plume", level=20, main="atk", location="HuTao")
    idle_ocr, idle_import = art(slot="goblet", main="pyro_dmg_"), art(slot="circlet", main="critRate_")
    svc_sync.save_scanned(p, Inventory(artifacts=[art(), scanned_plume, idle_ocr]), lambda: None, source=backpack.OCR)
    svc_sync.save_scanned(p, Inventory(artifacts=[idle_import], weapons=[Weapon(key="TheCatch", level=90)]),
                          lambda: None, append=True, source=backpack.IMPORT)
    assert [b.source for b in backpack.batches(p)] == ["ocr", "import"]

    inv = svc_sync.load_backpack(p)
    arts, weps = backpack.sources(p, inv)
    by = {(a.slotKey, a.level): s for a, s in zip(inv.artifacts, arts, strict=True)}
    assert by[("flower", 20)] == ["mihoyo", "ocr"]  # 两边都有：合成一件，装备者以米游社为准
    assert by[("plume", 20)] == ["mihoyo", "ocr"]  # 同一个部位同一套，强化过：算米游社那件，数值用识别的
    assert ("plume", 16) not in by
    assert by[("sands", 20)] == ["mihoyo"]  # 识别里没有（比如扫描时没扫到）：原样保留
    assert by[("goblet", 20)] == ["ocr"] and by[("circlet", 20)] == ["import"]
    assert dict(zip([w.key for w in inv.weapons], weps, strict=True)) == {"StaffOfHoma": ["mihoyo"], "TheCatch": ["import"]}

    s = backpack.status(p)
    assert s.mihoyo.artifacts == 3 and s.idle.artifacts == 4 and s.idle.weapons == 1
    assert [(b.source, b.artifacts, b.weapons) for b in s.idle_batches] == [("ocr", 3, 0), ("import", 1, 1)]
    assert (s.equipped_artifacts, s.idle_artifacts, s.equipped_weapons, s.idle_weapons) == (3, 2, 1, 1)
    assert (s.from_mihoyo, s.from_step2, s.overlap) == (4, 5, 2)
    assert not s.stale and s.stale_days == 0

    # 不追加的导入整份替换第二步的结果，来源也只剩这一批
    svc_sync.save_scanned(p, Inventory(artifacts=[idle_ocr]), lambda: None, source=backpack.IMPORT)
    assert [b.source for b in backpack.batches(p)] == ["import"]
    inv = svc_sync.load_backpack(p)
    arts, _ = backpack.sources(p, inv)
    assert ["import"] in arts and not any("ocr" in s for s in arts)


def test_status_steps_and_stale(store):
    p = profile(store)
    s = backpack.status(p)  # 什么都没有
    assert s.mihoyo is None and s.idle is None and s.idle_batches == [] and s.from_mihoyo == 0
    assert s.upload.image_mb == 20 and s.upload.video_mb == 2048 and ".mp4" in s.upload.video_exts

    mihoyo(p, Inventory(artifacts=[art(location="HuTao")]))
    s = backpack.status(p)  # 只做了第一步
    assert s.mihoyo.artifacts == 1 and s.idle is None and s.from_mihoyo == 1 and not s.stale

    # 记来源之前就有的第二步结果：标成 scanned（识别或导入）
    p.scanned_file.write_text(Inventory(weapons=[Weapon(key="TheCatch")]).model_dump_json(), encoding="utf-8")
    svc_sync.write_merged(p, None)
    inv = svc_sync.load_backpack(p)
    assert backpack.sources(p, inv)[1] == [["scanned"]]
    later = datetime.now().astimezone() + timedelta(days=backpack.STALE_DAYS + 1)
    s = backpack.status(p, now=later)
    assert s.stale and s.stale_days == backpack.STALE_DAYS + 1 and s.idle_batches == []


def test_cli_records_source(store, tmp_path, monkeypatch):
    from teyvat_copilot import cli

    p = profile(store)
    f = tmp_path / "x.good.json"
    f.write_text(json.dumps({"format": "GOOD", "version": 2, "artifacts": [art().model_dump()]}), encoding="utf-8")
    monkeypatch.setattr("sys.argv", ["tc", "inventory", "import", str(f)])
    cli.main()
    assert [b.source for b in backpack.batches(p)] == ["import"]


# ---------- 上传截图 / 录屏 ----------

def shot(color: int, size=(1920, 1080)) -> bytes:
    import io

    buf = io.BytesIO()
    Image.new("RGB", size, (color, color, color)).save(buf, "PNG")
    return buf.getvalue()


@pytest.fixture
def fake_engine(monkeypatch):
    """假的识别：每张不同的画面认出一件 +N 的圣遗物（N 是第几张），第 3 张没把握（进待确认）。"""
    seen = []

    def recognize(img, engine, cat, name=""):
        seen.append(name)
        n = len(seen)
        return Recognized(image=name, kind="artifact", item=art(level=n), confidence=0.9,
                          issues=["副词条数值不在档位上"] if n == 3 else [])

    monkeypatch.setattr(routes, "_catalog", lambda: None)
    monkeypatch.setattr(ocr, "Engine", lambda: None)
    monkeypatch.setattr(ocr, "recognize", recognize)
    return seen


def test_upload_screenshots(store, fake_engine):
    p = seed(store)[0]
    c = authed(store)
    files = [("files", (f"IMG_{i}.png", shot(40 * i), "image/png")) for i in range(1, 4)]
    r = c.post("/api/inventory/ocr/upload", files=files)
    assert r.status_code == 200, r.text
    j = wait_job(c, r.json()["job_id"])
    assert j["status"] == "done", j
    res = j["result"]
    assert res["recognized"] == 3 and res["artifacts"] == 2 and len(res["review"]) == 1 and res["warnings"] == []
    assert fake_engine == ["IMG_1.png", "IMG_2.png", "IMG_3.png"]  # 按上传顺序，名字去掉了临时目录里的序号
    assert res["review"][0]["image"] == "IMG_3.png"
    saved = json.loads(p.scanned_file.read_text(encoding="utf-8"))
    assert [a["level"] for a in saved["artifacts"]] == [1, 2]
    assert [b.source for b in backpack.batches(p)] == ["ocr"]

    inv = c.get("/api/inventory").json()
    assert len(inv["artifact_sources"]) == len(inv["artifacts"]) and len(inv["weapon_sources"]) == len(inv["weapons"])
    assert ["ocr"] in inv["artifact_sources"] and ["mihoyo"] in inv["artifact_sources"]
    st = c.get("/api/inventory/status").json()
    assert st["mihoyo"]["artifacts"] > 0 and st["idle"]["artifacts"] == 2 and st["idle_batches"][0]["source"] == "ocr"


def test_upload_progress_and_temp_cleanup(store, fake_engine, monkeypatch, tmp_path):
    import tempfile

    from test_web import read_events

    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    seed(store)
    c = authed(store)
    r = c.post("/api/inventory/ocr/upload", files=[("files", ("a.png", shot(10), "image/png")),
                                                   ("files", ("b.png", shot(200), "image/png"))])
    job = r.json()["job_id"]
    assert wait_job(c, job)["status"] == "done"
    progress = [d["message"] for _, ev, d in read_events(c, job) if ev == "progress"]
    assert any("第 1/2 个：a.png" in m for m in progress) and any("第 2/2 个：b.png" in m for m in progress)
    assert not list(tmp_path.glob("tc-ocr-*"))  # 临时目录识别完就删


def test_upload_video(store, fake_engine, monkeypatch):
    seed(store)
    c = authed(store)
    frames = [Image.new("RGB", (1920, 1080), (v, v, v)) for v in (0, 0, 120, 120, 250, 250)]  # 每个画面停两帧
    monkeypatch.setattr(backpack, "media_size", lambda f: (1920, 1080))
    monkeypatch.setattr(ocr, "frames", lambda path, every=0.2: ((f"{path.name}@{i}", im) for i, im in enumerate(frames)))
    r = c.post("/api/inventory/ocr/upload", files=[("files", ("bag.mp4", b"\x00" * 1024, "video/mp4"))])
    assert r.status_code == 200, r.text
    j = wait_job(c, r.json()["job_id"])
    assert j["status"] == "done" and j["result"]["recognized"] == 3, json.dumps(j, ensure_ascii=False)
    assert fake_engine == ["bag.mp4@0", "bag.mp4@2", "bag.mp4@4"]


def test_upload_limits(store, monkeypatch, tmp_path):
    import tempfile

    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    seed(store)
    c = authed(store)
    monkeypatch.setattr(backpack, "MAX_IMAGE", 1024)
    monkeypatch.setattr(backpack, "MAX_VIDEO", 4096)
    r = c.post("/api/inventory/ocr/upload", files=[("files", ("big.png", shot(1), "image/png"))])
    assert r.status_code == 422 and "big.png 超过" in r.json()["error"]["message"] and "截图的上限" in r.json()["error"]["message"], r.text
    # 录屏的上限单独放宽：同样大小的录屏能过大小检查（这里走到版式检查）
    monkeypatch.setattr(backpack, "media_size", lambda f: (1920, 1080))
    monkeypatch.setattr(routes, "start", lambda *a, **kw: {"job_id": "x", "events": "", "poll": ""})
    r = c.post("/api/inventory/ocr/upload", files=[("files", ("a.mp4", b"\x00" * 5000, "video/mp4"))])
    assert r.status_code == 422 and "录屏的上限" in r.json()["error"]["message"] and "分几段" in r.json()["error"]["hint"]
    r = c.post("/api/inventory/ocr/upload", files=[("files", ("notes.txt", b"x", "text/plain"))])
    assert r.status_code == 422 and "不支持的文件类型" in r.json()["error"]["message"]
    monkeypatch.setattr(backpack, "MAX_FILES", 1)
    r = c.post("/api/inventory/ocr/upload", files=[("files", ("a.png", b"x", "image/png"))] * 2)
    assert r.status_code == 422 and "一次最多 1 个" in r.json()["error"]["message"]
    assert not list(tmp_path.glob("tc-ocr-*"))  # 被拒的上传不留临时文件
    monkeypatch.setattr(backpack, "MAX_FILES", 500)
    assert c.post("/api/inventory/ocr/upload", files=[("files", ("a.mp4", b"\x00" * 2000, "video/mp4"))]).status_code == 200


def test_upload_rejects_phone_layout(store, fake_engine):
    p = seed(store)[0]
    c = authed(store)
    files = [("files", ("pc.png", shot(1), "image/png")), ("files", ("phone.png", shot(2, (1170, 2532)), "image/png")),
             ("files", ("ipad.png", shot(3, (2048, 1536)), "image/png"))]
    r = c.post("/api/inventory/ocr/upload", files=files)
    assert r.status_code == 422, r.text
    err = r.json()["error"]
    assert err["code"] == "invalid_input" and err["message"].startswith(backpack.UNSUPPORTED_LAYOUT)
    assert "phone.png（1170×2532）" in err["message"] and "ipad.png（2048×1536）" in err["message"]
    assert "pc.png" not in err["message"]
    assert fake_engine == [] and not p.scanned_file.exists()  # 整批不进识别
    # 2K、4K 的 16:9 都行
    r = c.post("/api/inventory/ocr/upload", files=[("files", ("2k.png", shot(5, (2560, 1440)), "image/png"))])
    assert r.status_code == 200 and wait_job(c, r.json()["job_id"])["status"] == "done"


def test_upload_nothing_recognized_warns(store, monkeypatch):
    seed(store)
    c = authed(store)
    monkeypatch.setattr(routes, "_catalog", lambda: None)
    monkeypatch.setattr(ocr, "Engine", lambda: None)
    monkeypatch.setattr(ocr, "recognize", lambda img, engine, cat, name="": Recognized(image=name, kind="unknown"))
    r = c.post("/api/inventory/ocr/upload", files=[("files", ("x.png", shot(1), "image/png"))])
    j = wait_job(c, r.json()["job_id"])
    assert j["status"] == "done" and j["result"]["artifacts"] == 0 and len(j["result"]["review"]) == 1
    # 认不出名字的进待确认，不算「什么都没认出」；全都没有时才提示
    monkeypatch.setattr(ocr, "unique", lambda items, stable=1: iter(()))
    r = c.post("/api/inventory/ocr/upload", files=[("files", ("x.png", shot(1), "image/png"))])
    j = wait_job(c, r.json()["job_id"])
    assert "没有认出任何圣遗物或武器" in j["result"]["warnings"][0]
