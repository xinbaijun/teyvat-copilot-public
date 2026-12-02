import json
import stat
import sys

import pytest

from teyvat_copilot import config, llm


def test_config_file_roundtrip_mask_and_permissions():
    f = config.set_value("llm.api_key", "sk-1234567890abcdef")
    config.set_value("llm.provider", "openai")
    config.set_value("llm.base_url", "http://llm.test/v1")
    config.set_value("llm.model", "m")
    if sys.platform != "win32":  # Windows 没有 POSIX 权限位（chmod 只管只读属性）
        assert stat.S_IMODE(f.stat().st_mode) == 0o600
    s = config.settings()["llm"]
    assert (s["provider"], s["base_url"], s["model"]) == ("openai", "http://llm.test/v1", "m")
    rows = {k: (v, src) for k, v, src in config.show()}
    assert rows["llm.api_key"] == ("sk-***cdef", "file")
    assert "1234567890" not in json.dumps(rows)
    assert llm.available() and llm.config() == ("http://llm.test/v1", "sk-1234567890abcdef", "m")
    config.set_value("llm.model", "")  # 清除
    assert "model" not in config.load_file()["llm"] and not llm.available()


def test_config_rejects_unknown_key_and_provider():
    with pytest.raises(ValueError):
        config.set_value("llm.nope", "x")
    with pytest.raises(ValueError):
        config.set_value("llm.provider", "gemini")
    with pytest.raises(ValueError):
        config.set_value("llm.timeout", "abc")


def test_env_overrides_file(monkeypatch):
    config.set_value("llm.provider", "claude-cli")
    config.set_value("llm.bin", "claude")
    config.set_value("embedding.model", "file-embed")
    s = config.settings()
    assert s["llm"]["provider"] == "claude-cli" and s["llm"]["bin"] == "claude"
    # 只设了 TC_LLM_* 的老用法：视为 openai，行为和以前一样
    monkeypatch.setenv("TC_LLM_BASE_URL", "http://env.test/v1")
    monkeypatch.setenv("TC_LLM_MODEL", "env-model")
    monkeypatch.setenv("TC_EMBED_MODEL", "env-embed")
    s = config.settings()
    assert s["llm"]["provider"] == "openai" and s["llm"]["model"] == "env-model"
    assert s["embedding"]["model"] == "env-embed"
    assert dict((k, src) for k, _, src in config.show())["llm.model"] == "env"
    monkeypatch.setenv("TC_LLM_PROVIDER", "codex-cli")
    monkeypatch.delenv("TC_LLM_BIN", raising=False)
    s = config.settings()["llm"]
    assert s["provider"] == "codex-cli" and s["bin"] == "claude"  # bin 仍来自配置文件


def test_default_bin_for_cli_providers():
    config.set_value("llm.provider", "codex-cli")
    assert config.settings()["llm"]["bin"] == "codex"


# ---------- CLI 后端 ----------

# 假命令是带 #! 的 Python 脚本，Windows 不能直接执行（WinError 193）；包成 .cmd 又会引入 cmd.exe 的参数转义和超时杀进程的差异，
# 测的就不是后端逻辑了。这几个测试只在 macOS / Linux 上跑
posix_only = pytest.mark.skipif(sys.platform == "win32", reason="假 CLI 是 #! 脚本，Windows 不能直接执行")


def fake_cli(tmp_path, name: str, body: str):
    """写一个假的可执行文件（Python 脚本），模拟 claude / codex。"""
    f = tmp_path / name
    f.write_text(f"#!{sys.executable}\nimport json, os, sys\n{body}\n", encoding="utf-8")
    f.chmod(0o755)
    return f


CLAUDE_OK = """
print("[wrapper] 已启动")
args = sys.argv[1:]
prompt = sys.stdin.read()
reply = {"system": args[args.index("--system-prompt") + 1], "prompt": prompt, "cwd": os.getcwd(),
         "tools_off": args[args.index("--tools") + 1] == "", "print_mode": "-p" in args}
print(json.dumps({"type": "result", "is_error": False, "result": "```json\\n" + json.dumps(reply) + "\\n```"}))
"""


@posix_only
def test_claude_cli_backend_strips_wrapper_line(tmp_path, monkeypatch):
    exe = fake_cli(tmp_path, "claude", CLAUDE_OK)
    monkeypatch.chdir(tmp_path)
    config.set_value("llm.provider", "claude-cli")
    config.set_value("llm.bin", str(exe))
    assert llm.available()
    out = llm.chat_json([{"role": "system", "content": "只输出 JSON"}, {"role": "user", "content": "你好"}])
    assert out["system"] == "只输出 JSON" and out["prompt"] == "你好"
    assert out["tools_off"] and out["print_mode"]
    assert out["cwd"] != str(tmp_path) and "tc-llm-" in out["cwd"]  # 在临时目录里运行


@posix_only
def test_claude_cli_errors(tmp_path):
    s = {"provider": "claude-cli", "bin": str(tmp_path / "nope"), "model": "", "timeout": 5}
    with pytest.raises(llm.LLMError, match="找不到命令"):
        llm.chat_cli(s, [{"role": "user", "content": "x"}])
    bad = fake_cli(tmp_path, "bad", 'print("[wrapper] 已启动"); print("登录已过期", file=sys.stderr); sys.exit(1)')
    with pytest.raises(llm.LLMError, match="登录已过期"):
        llm.chat_cli({**s, "bin": str(bad)}, [{"role": "user", "content": "x"}])
    err = fake_cli(tmp_path, "err", 'print(json.dumps({"is_error": True, "result": "Credit balance is too low"}))')
    with pytest.raises(llm.LLMError, match="Credit balance"):
        llm.chat_cli({**s, "bin": str(err)}, [{"role": "user", "content": "x"}])
    slow = fake_cli(tmp_path, "slow", "import time; time.sleep(5)")
    with pytest.raises(llm.LLMError, match="秒没有返回"):
        llm.chat_cli({**s, "bin": str(slow), "timeout": 0.5}, [{"role": "user", "content": "x"}])


CODEX_OK = """
print("[wrapper] 已启动")
args = sys.argv[1:]
assert args[0] == "exec" and args[-1] == "-" and "--json" in args
prompt = sys.stdin.read()
print(json.dumps({"type": "thread.started"}))
print(json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "{\\"from\\": \\"events\\"}"}}))
print(json.dumps({"type": "turn.completed", "usage": {}}))
with open(args[args.index("-o") + 1], "w") as f:
    f.write(json.dumps({"ok": True, "has_system": "系统指令" in prompt and "只输出 JSON" in prompt}))
"""


@posix_only
def test_codex_cli_backend(tmp_path, monkeypatch):
    exe = fake_cli(tmp_path, "codex", CODEX_OK)
    monkeypatch.setenv("TC_LLM_PROVIDER", "codex-cli")
    monkeypatch.setenv("TC_LLM_BIN", str(exe))
    out = llm.chat_json([{"role": "system", "content": "只输出 JSON"}, {"role": "user", "content": "你好"}])
    assert out == {"ok": True, "has_system": True}


def test_parse_codex_output_fallback_and_errors():
    stdout = "\n".join(["[wrapper] 已启动",
                        json.dumps({"type": "error", "message": "Reconnecting... 1/5"}),
                        json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "答案"}}),
                        json.dumps({"type": "turn.completed"})])
    assert llm.parse_codex_output(stdout, "", 0) == "答案"
    failed = json.dumps({"type": "turn.failed", "error": {"message": "usage limit"}})
    with pytest.raises(llm.LLMError, match="usage limit"):
        llm.parse_codex_output(failed, "", 1)
    with pytest.raises(llm.LLMError, match="没有返回回答"):
        llm.parse_codex_output("[wrapper] 已启动", "", 0)


def test_parse_claude_output_and_transcript():
    out = '[wrapper] 已启动\n{"is_error": false, "result": "hi"}\n'
    assert llm.parse_claude_output(out, "", 0) == "hi"
    system, prompt = llm.render_transcript([{"role": "system", "content": "S"}, {"role": "user", "content": "a"},
                                            {"role": "assistant", "content": "b"}, {"role": "user", "content": "c"}])
    assert system == "S" and "### 用户\na" in prompt and "### 助手\nb" in prompt and prompt.endswith("### 助手\n")


def test_cli_env_drops_parent_session_vars(monkeypatch):
    """父进程遗留的各家 CLI 会话变量都不传给子进程，其他变量照常传。"""
    prefixes = [x for v in llm._SESSION_ENV_PREFIX.values() for x in v]
    assert set(llm._SESSION_ENV_PREFIX) <= set(config.DEFAULT_BIN) and prefixes
    for x in prefixes:
        monkeypatch.setenv(x + "_X", "1")
    monkeypatch.setenv("TC_KEEP_ME", "1")
    env = llm._env()
    assert not [k for k in env if k.startswith(tuple(prefixes))]
    assert env["TC_KEEP_ME"] == "1" and "PATH" in env


def test_unknown_provider_from_env(monkeypatch):
    monkeypatch.setenv("TC_LLM_PROVIDER", "gemini")
    assert not llm.available()
    with pytest.raises(llm.LLMError, match="未知"):
        llm.chat_json([])
