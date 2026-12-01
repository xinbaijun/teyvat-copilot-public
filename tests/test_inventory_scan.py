"""外部扫描器适配：不运行任何真实的扫描器，subprocess.run 换成写一个 GOOD 文件的假进程。"""

import json
import os
import subprocess
import sys
import time

import pytest

from teyvat_copilot import cli
from teyvat_copilot.inventory import scanners

GOOD = {"format": "GOOD", "version": 2, "source": "yas",
        "artifacts": [{"setKey": "EmblemOfSeveredFate", "slotKey": "flower", "level": 20, "rarity": 5,
                       "mainStatKey": "hp", "substats": [{"key": "critRate_", "value": 3.9}]}]}


@pytest.fixture
def exe(tmp_path, monkeypatch):
    monkeypatch.setattr(scanners, "CONFIG", tmp_path / "scanners.json")
    f = tmp_path / "yas" / "yas_artifact.exe"
    f.parent.mkdir()
    f.write_bytes(b"")
    return f


def fake_run(calls, write=True):
    def run(cmd, **kwargs):
        calls.append((cmd, kwargs))
        if write:
            out = cmd[cmd.index("--output-dir") + 1] if "--output-dir" in cmd else kwargs["cwd"] / "GenshinData"
            (scanners.Path(out) / "good_20261109.json").write_text(json.dumps(GOOD), encoding="utf-8")
        return subprocess.CompletedProcess(cmd, 0)
    return run


def test_requires_windows(exe, monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    with pytest.raises(scanners.ScannerError, match="需要在 Windows 上运行"):
        scanners.run("yas", str(exe))


def test_run_yas_with_arg_list_and_remember_exe(exe, monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    calls = []
    monkeypatch.setattr(subprocess, "run", fake_run(calls))
    stale = exe.parent / "old.json"  # 上次扫描留下的，不能当成这次的结果
    stale.write_text(json.dumps(GOOD), encoding="utf-8")
    os.utime(stale, (time.time() - 3600,) * 2)
    f = scanners.run("yas", str(exe), extra=["--", "--min-star", "5"])
    assert f.name == "good_20261109.json"
    cmd, kwargs = calls[0]
    assert cmd == [str(exe), "--format", "good", "--output-dir", str(exe.parent.resolve()), "--min-star", "5"]
    assert scanners._yas_args(exe.parent / "yas.exe", exe.parent)[0] == "genshin"  # 多游戏版要子命令
    assert "shell" not in kwargs and kwargs["cwd"] == exe.parent
    # 记住路径：第二次不用 --exe
    assert json.loads(scanners.CONFIG.read_text(encoding="utf-8")) == {"yas": str(exe.resolve())}
    assert scanners.resolve_exe("yas", None) == exe.resolve()


def test_kamera_default_output_and_missing_export(exe, monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    calls = []
    monkeypatch.setattr(subprocess, "run", fake_run(calls, write=False))
    with pytest.raises(scanners.ScannerError, match="没找到本次导出的 GOOD"):
        scanners.run("kamera", str(exe))
    assert calls[0][0] == [str(exe)] and (exe.parent / "GenshinData").is_dir()


def test_missing_exe(exe):
    with pytest.raises(scanners.ScannerError, match="--exe"):
        scanners.resolve_exe("kamera", None)
    with pytest.raises(scanners.ScannerError, match="找不到"):
        scanners.resolve_exe("yas", str(exe.parent / "nope.exe"))


def test_cli_scan_imports_good(exe, store, monkeypatch, capsys):
    p = store.add_roles("1", [{"game_uid": "100000001"}])[0]
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(subprocess, "run", fake_run([]))
    monkeypatch.setattr("sys.argv", ["tc", "inventory", "scan", "--scanner", "yas", "--exe", str(exe)])
    cli.main()
    assert "圣遗物 1" in capsys.readouterr().out
    assert json.loads(p.scanned_file.read_text(encoding="utf-8"))["artifacts"][0]["setKey"] == "EmblemOfSeveredFate"
    monkeypatch.setattr(sys, "platform", "darwin")
    with pytest.raises(SystemExit, match="需要在 Windows 上运行"):
        cli.main()
