"""发行版：数据目录（源码运行 / 打包后 / TC_DATA_DIR）、随包资源、单实例、迁移旧数据、包内容检查、自检。

打包后的情况在子进程里模拟（sys.frozen + sys._MEIPASS），因为各模块在导入时就取好了数据目录。
"""

import json
import os
import subprocess
import sys
from pathlib import Path

from fastapi.testclient import TestClient

from teyvat_copilot import desktop, paths
from teyvat_copilot.calc import effects
from teyvat_copilot.web import auth
from teyvat_copilot.web.app import INSTANCE_PATH, create_app

PORT = 8765
BASE = f"http://127.0.0.1:{PORT}"
ROOT = Path(__file__).resolve().parents[1]
# 子进程里打印各模块的数据路径
PROBE = """
import json, sys
{setup}
from teyvat_copilot import config, paths
from teyvat_copilot.account.store import AccountStore
from teyvat_copilot.calc import effects
from teyvat_copilot.community import homa
from teyvat_copilot.game import metadata
from teyvat_copilot.inventory import scanners
from teyvat_copilot.rag import search
print(json.dumps({{"data": str(paths.data_dir()), "config": str(config.CONFIG_FILE), "meta": str(metadata.META_DIR),
    "rag": str(search.RAG_DIR), "scanners": str(scanners.CONFIG), "community": str(homa.COMMUNITY_DIR),
    "store": str(AccountStore().root), "rules": str(effects.RULES_DIR)}}))
"""


def probe(tmp_path, setup: str = "", **env) -> dict:
    """在干净的子进程里导入各模块，返回它们用的路径。HOME / APPDATA / XDG_DATA_HOME 都指到 tmp_path，不碰本机目录。"""
    home = tmp_path / "home"
    e = {k: v for k, v in os.environ.items() if k not in ("TC_DATA_DIR", "XDG_DATA_HOME")}
    e.update(HOME=str(home), USERPROFILE=str(home), APPDATA=str(home / "AppData" / "Roaming"), **env)
    r = subprocess.run([sys.executable, "-c", PROBE.format(setup=setup)], cwd=tmp_path, env=e,
                       capture_output=True, text=True, check=True)
    return json.loads(r.stdout)


def test_source_run_keeps_repo_data_dir(tmp_path):
    """从源码运行：和以前一样是当前目录下的 data/；规则表按源码位置找。"""
    p = probe(tmp_path)
    assert p["data"] == "data" and p["store"] == "data"
    assert Path(p["config"]) == Path("data/config.json")
    assert Path(p["meta"]) == Path("data/meta") and Path(p["community"]) == Path("data/meta/community")
    assert Path(p["rag"]) == Path("data/rag") and Path(p["scanners"]) == Path("data/scanners.json")
    assert Path(p["rules"]) == ROOT / "data" / "rules"
    assert (effects.RULES_DIR / "reaction_level.yaml").exists()


def test_frozen_uses_user_dir_and_bundled_rules(tmp_path):
    """打包后：数据在用户目录（按平台），规则表在解包目录，都和当前目录无关。"""
    bundle = tmp_path / "bundle"
    p = probe(tmp_path, f"sys.frozen = True; sys._MEIPASS = {str(bundle)!r}")
    home = tmp_path / "home"
    expect = {"win32": home / "AppData" / "Roaming", "darwin": home / "Library" / "Application Support"}.get(
        sys.platform, home / ".local" / "share") / "teyvat-copilot"
    assert Path(p["data"]) == expect and Path(p["store"]) == expect
    assert Path(p["config"]) == expect / "config.json"
    assert Path(p["meta"]) == expect / "meta" and Path(p["rag"]) == expect / "rag"
    assert Path(p["scanners"]) == expect / "scanners.json"
    assert Path(p["rules"]) == bundle / "data" / "rules"


def test_tc_data_dir_overrides_both(tmp_path):
    custom = tmp_path / "custom"
    for setup in ("", "sys.frozen = True"):
        p = probe(tmp_path, setup, TC_DATA_DIR=str(custom))
        assert Path(p["data"]) == custom and Path(p["store"]) == custom
        assert Path(p["config"]) == custom / "config.json" and Path(p["rag"]) == custom / "rag"


def test_linux_xdg(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    assert paths.user_data_dir() == tmp_path / "teyvat-copilot"


def test_import_data(tmp_path):
    old, new = tmp_path / "old", tmp_path / "new"
    (old / "accounts" / "1001").mkdir(parents=True)
    (old / "accounts" / "1001" / "account.json").write_text('{"stoken": "x"}', encoding="utf-8")
    (old / "accounts" / "1001" / "account.json").chmod(0o600)
    (old / "device.json").write_text("{}", encoding="utf-8")
    (old / "rules").mkdir()
    (old / "rules" / "reaction_level.yaml").write_text("level: {}", encoding="utf-8")
    (new).mkdir()
    (new / "device.json").write_text('{"keep": 1}', encoding="utf-8")
    copied, skipped = desktop.import_data(old, new)
    assert copied == 1 and skipped == ["device.json"]
    assert json.loads((new / "device.json").read_text(encoding="utf-8")) == {"keep": 1}  # 已有的不覆盖
    assert (new / "accounts" / "1001" / "account.json").exists()
    assert not (new / "rules").exists()  # 规则表随程序发布，不拷
    if sys.platform != "win32":
        assert (new / "accounts" / "1001" / "account.json").stat().st_mode & 0o777 == 0o600


def test_import_data_rejects_other_dirs(tmp_path):
    import pytest

    (tmp_path / "x").mkdir()
    with pytest.raises(SystemExit, match="不是 teyvat-copilot"):
        desktop.import_data(tmp_path / "x", tmp_path / "new")
    with pytest.raises(SystemExit, match="不是目录"):
        desktop.import_data(tmp_path / "missing", tmp_path / "new")


def test_leaks(tmp_path):
    """包里只允许 data/rules；reference/、账号数据、凭证都要报出来。"""
    (tmp_path / "data" / "rules").mkdir(parents=True)
    (tmp_path / "data" / "rules" / "reaction_level.yaml").write_text("", encoding="utf-8")
    (tmp_path / "numpy").mkdir()
    assert desktop._leaks(tmp_path) == []
    (tmp_path / "data" / "accounts").mkdir()
    (tmp_path / "reference").mkdir()
    (tmp_path / "lib").mkdir()
    (tmp_path / "lib" / "mys.cookie").write_text("", encoding="utf-8")
    (tmp_path / "lib" / "account.json").write_text("", encoding="utf-8")
    found = {Path(p).name for p in desktop._leaks(tmp_path)}
    assert found == {"accounts", "reference", "mys.cookie", "account.json"}


def test_single_instance_lock(tmp_path):
    first = desktop._lock(tmp_path / "instance.lock")
    assert first is not None
    assert desktop._lock(tmp_path / "instance.lock") is None  # 第二个实例拿不到
    first.close()
    again = desktop._lock(tmp_path / "instance.lock")
    assert again is not None
    again.close()


def test_instance_route_renews_token(store):
    """再次双击：带对的实例密钥才行；浏览器模式下返回新的一次性链接，旧 token 作废、新 token 能换会话。"""
    guard = auth.Guard(PORT, token="launch-token")
    shell = desktop.Shell(guard, "instance-key")
    c = TestClient(create_app(store, PORT, guard, static_dir=Path("/nonexistent-static"), extra=(shell.router(),)),
                   base_url=BASE)
    origin = {"Origin": BASE}
    assert c.post(INSTANCE_PATH, headers=origin).status_code == 403
    assert c.post(INSTANCE_PATH, headers={**origin, desktop.INSTANCE_HEADER: "wrong"}).status_code == 403
    r = c.post(INSTANCE_PATH, headers={**origin, desktop.INSTANCE_HEADER: "instance-key"})
    assert r.status_code == 200
    url = r.json()["url"]
    assert url.startswith(f"{BASE}/#/auth?t=") and "launch-token" not in url
    assert c.post("/api/auth", json={"token": "launch-token"}, headers=origin).status_code == 401
    assert c.post("/api/auth", json={"token": url.split("t=", 1)[1]}, headers=origin).status_code == 200
    # 退出接口和其他 /api 一样要会话和 CSRF
    assert TestClient(c.app, base_url=BASE).post("/api/app/quit", headers=origin).status_code == 401


def test_main_version_and_selftest(capsys):
    assert desktop.main(["--version"]) == 0
    assert "teyvat-copilot" in capsys.readouterr().out
    assert desktop.main(["--selftest"]) == 0
    assert "自检通过" in capsys.readouterr().out


def test_output_survives_legacy_console_encoding(tmp_path):
    """Windows 输出被重定向时 stdout 是系统代码页（cp1252 等）：入口把 stdout / stderr 改成 UTF-8，打印中文不崩。
    子进程里用 PYTHONIOENCODING=cp1252 模拟（关掉 UTF-8 模式）。"""
    src = str(ROOT / "src")
    e = {**os.environ, "PYTHONIOENCODING": "cp1252", "PYTHONUTF8": "0", "TC_DATA_DIR": str(tmp_path / "数据"),
         "PYTHONPATH": os.pathsep.join(filter(None, [src, os.environ.get("PYTHONPATH")]))}
    for args in ([str(ROOT / "packaging" / "entry.py"), "--version"], ["-m", "teyvat_copilot.cli", "--help"]):
        r = subprocess.run([sys.executable, *args], cwd=tmp_path, env=e, capture_output=True, timeout=120)
        assert r.returncode == 0, r.stderr.decode("utf-8", "replace")
        out = r.stdout.decode("utf-8")
        assert ("数据目录" in out) if "--version" in args else ("米游社登录" in out)


def test_utf8_stdio_reconfigures_cp1252(monkeypatch):
    import io

    from teyvat_copilot import utf8_stdio

    out, err = (io.TextIOWrapper(io.BytesIO(), encoding="cp1252") for _ in range(2))
    monkeypatch.setattr(sys, "stdout", out)
    monkeypatch.setattr(sys, "stderr", err)
    assert desktop.main(["--version"]) == 0
    print("\U0001f600", file=sys.stderr)  # 不在 cp1252 里的字符也不报错
    for s in (out, err):
        s.flush()
        assert s.encoding == "utf-8"
    assert "数据目录" in out.buffer.getvalue().decode("utf-8")
    monkeypatch.setattr(sys, "stdout", None)  # Windows GUI 模式没有控制台
    utf8_stdio()


def test_selftest_ocr_missing(monkeypatch, capsys):
    """没装 OCR 依赖：源码运行只提示，发行版（都带 OCR）算失败。"""
    monkeypatch.setitem(sys.modules, "rapidocr", None)  # import rapidocr 抛 ImportError
    assert desktop._check_ocr() == []
    assert "跳过 OCR 检查" in capsys.readouterr().out
    monkeypatch.setattr(desktop.paths, "frozen", lambda: True)
    assert desktop._check_ocr()[0].startswith("OCR 组件缺失")


def test_main_passes_args_to_cli(monkeypatch):
    from teyvat_copilot import cli

    seen = []
    monkeypatch.setattr(cli, "main", lambda: seen.append(sys.argv[1:]))
    assert desktop.main(["account", "list"]) == 0
    assert seen == [["account", "list"]]
