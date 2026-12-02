"""大模型调用。对话模型三种后端，按 config.py 的 llm.provider 分派：

- openai：OpenAI 兼容的 /chat/completions（DeepSeek、通义、Kimi、OpenAI、本地 vLLM/Ollama 都行）；
- claude-cli：本机已登录的 Claude Code，`<bin> -p --output-format json`，prompt 从 stdin 传入；
- codex-cli：本机已登录的 Codex，`<bin> exec --json`，最后一条回复写到临时文件里读。
CLI 后端走用户自己的订阅，本项目不读取、不传递任何凭据；都在空的临时目录里运行，
不加载当前项目给 CLI 的说明文件，也禁用工具，只当纯文本模型用。

向量模型（可选）：OpenAI 兼容的 /embeddings，供攻略 RAG 做向量检索。

配置见 config.py：环境变量 TC_LLM_* / TC_EMBED_* 优先于 data/config.json。
发给模型的只有库存摘要、账号练度摘要（service/account_context.py，不含 UID）、关卡信息和攻略片段，不含 stoken、cookie。
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile

import httpx

from . import config as cfg


class LLMError(RuntimeError):
    pass


CLI_TIMEOUT = 240  # CLI 每次都要冷启动，比 HTTP 慢得多
HTTP_TIMEOUT = 180
# 包装脚本（自己写的 CLI 启动脚本）可能先往 stdout 打印提示行，比如「[wrapper] 已启动」
_WRAPPER_LINE = re.compile(r"^\[[\w.-]+\]\s")
# 子进程环境：去掉父进程遗留的 CLI 会话环境变量。父进程本身跑在某个 CLI 里时会带上这些变量，
# 子进程看到它们会以为自己是那个会话的一部分（被当成子任务、沿用沙箱设置）。按后端列出变量名前缀，
# 不管调哪个后端，全部清掉
_SESSION_ENV_PREFIX = {
    "claude-cli": ("CLAUDE_CODE_MESSAGING", "CLAUDE_CODE_SESSION", "CLAUDE_CODE_CHILD", "CLAUDECODE", "CLAUDE_PID",
                   "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_EFFORT"),
    "codex-cli": ("CODEX_SANDBOX",),
}
_DROP_ENV_PREFIX = tuple(x for prefixes in _SESSION_ENV_PREFIX.values() for x in prefixes)
# codex 禁用的 feature：只要文本回答，不需要 shell、浏览器、插件等工具
CODEX_DISABLE = ["shell_tool", "unified_exec", "apps", "plugins", "multi_agent", "image_generation", "browser_use",
                 "computer_use", "hooks", "view_image", "skill_search", "tool_suggest", "goals", "code_mode_host",
                 "sleep_tool", "in_app_browser"]


def config() -> tuple[str, str, str]:
    """(base_url, api_key, model)，保留给只关心 OpenAI 兼容接口的调用方。"""
    s = cfg.settings()["llm"]
    return s["base_url"].rstrip("/"), s["api_key"], s["model"]


def available() -> bool:
    """openai 要有 base_url 和 model；CLI 类要能找到可执行文件。"""
    s = cfg.settings()["llm"]
    if s["provider"] == "openai":
        return bool(s["base_url"] and s["model"])
    if s["provider"] in cfg.DEFAULT_BIN:
        import shutil

        return shutil.which(s["bin"]) is not None
    return False


def describe() -> str:
    """给 Advice.sources 等处显示用：「deepseek-chat」「codex-cli（codex）」。"""
    s = cfg.settings()["llm"]
    if s["provider"] == "openai":
        return s["model"]
    return f"{s['provider']}（{s['bin']}{' ' + s['model'] if s['model'] else ''}）"


def chat_json(messages: list[dict], client: httpx.Client | None = None, temperature: float = 0.3) -> dict:
    """请求 JSON 输出。openai 后端在接口不支持 response_format 时去掉重试一次；CLI 后端忽略 client 和 temperature。"""
    s = cfg.settings()["llm"]
    if s["provider"] == "openai":
        text = _chat_openai(s, messages, client, temperature)
    elif s["provider"] in cfg.DEFAULT_BIN:
        text = chat_cli(s, messages)
    else:
        raise LLMError(f"未知的 llm.provider「{s['provider']}」，可选 {' / '.join(cfg.PROVIDERS)}")
    return parse_json(text)


def _chat_openai(s: dict, messages: list[dict], client: httpx.Client | None, temperature: float) -> str:
    base, key, model = s["base_url"].rstrip("/"), s["api_key"], s["model"]
    if not (base and model):
        raise LLMError("没有配置大模型：设置 TC_LLM_BASE_URL、TC_LLM_API_KEY、TC_LLM_MODEL，"
                       "或者 tc config set llm.provider codex-cli（或 claude-cli）改用本机命令行模型")
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    body = {"model": model, "messages": messages, "temperature": temperature,
            "response_format": {"type": "json_object"}}
    c = client or httpx.Client(timeout=s["timeout"] or HTTP_TIMEOUT)
    try:
        r = c.post(f"{base}/chat/completions", json=body, headers=headers)
        if r.status_code == 400 and "response_format" in r.text:
            body.pop("response_format")
            r = c.post(f"{base}/chat/completions", json=body, headers=headers)
    finally:
        if client is None:
            c.close()
    if r.status_code != 200:
        raise LLMError(f"大模型接口返回 {r.status_code}: {r.text[:300]}")
    return r.json()["choices"][0]["message"]["content"] or ""


def parse_json(text: str) -> dict:
    text = text.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1].rsplit("```", 1)[0]
    start, end = text.find("{"), text.rfind("}")
    try:
        return json.loads(text[start:end + 1])
    except ValueError as e:
        raise LLMError(f"大模型没有返回合法 JSON：{text[:200]}") from e


# ---------- 命令行后端 ----------

def render_transcript(messages: list[dict]) -> tuple[str, str]:
    """把 OpenAI 风格 messages 渲染为 (system, 纯文本对话)；只有一条 user 时直接用它。"""
    system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
    rest = [m for m in messages if m["role"] != "system"]
    if len(rest) == 1 and rest[0]["role"] == "user":
        return system, rest[0]["content"]
    role = {"user": "用户", "assistant": "助手"}
    parts = [f"### {role.get(m['role'], m['role'])}\n{m.get('content') or ''}" for m in rest]
    return system, "\n\n".join(parts) + "\n\n### 助手\n"


def strip_wrapper_lines(out: str) -> str:
    """去掉包装脚本打印在 stdout 的「[xxx] …」提示行。"""
    return "\n".join(line for line in out.splitlines() if not _WRAPPER_LINE.match(line))


def _env() -> dict:
    return {k: v for k, v in os.environ.items() if not k.startswith(_DROP_ENV_PREFIX)}


def _run(cmd: list[str], stdin: str, cwd: str, timeout: float) -> subprocess.CompletedProcess:
    try:
        # 显式 UTF-8：claude / codex 都按 UTF-8 读写，Windows 上默认的系统代码页（cp1252、GBK）会解码出错
        return subprocess.run(cmd, input=stdin, capture_output=True, text=True, encoding="utf-8", errors="replace",
                              cwd=cwd, env=_env(), timeout=timeout)
    except FileNotFoundError as e:
        raise LLMError(f"找不到命令 {cmd[0]}：确认已安装并在 PATH 里，或用 tc config set llm.bin 指定") from e
    except subprocess.TimeoutExpired as e:
        raise LLMError(f"{cmd[0]} 超过 {timeout:g} 秒没有返回") from e


def chat_cli(s: dict, messages: list[dict]) -> str:
    system, prompt = render_transcript(messages)
    timeout = s["timeout"] or CLI_TIMEOUT
    with tempfile.TemporaryDirectory(prefix="tc-llm-") as d:
        if s["provider"] == "claude-cli":
            return _claude(s["bin"], s["model"], system, prompt, d, timeout)
        return _codex(s["bin"], s["model"], system, prompt, d, timeout)


def _claude(bin_: str, model: str, system: str, prompt: str, cwd: str, timeout: float) -> str:
    # --tools "" 禁用全部工具，--setting-sources "" 不加载用户/项目设置，--strict-mcp-config 不加载 MCP
    cmd = [bin_, "-p", "--output-format", "json", "--system-prompt", system or "你是一个有帮助的助手。",
           "--tools", "", "--strict-mcp-config", "--setting-sources", "", "--disable-slash-commands",
           "--no-session-persistence"]
    if model:
        cmd += ["--model", model]
    p = _run(cmd, prompt, cwd, timeout)
    return parse_claude_output(p.stdout, p.stderr, p.returncode, bin_)


def parse_claude_output(stdout: str, stderr: str, returncode: int, bin_: str = "claude") -> str:
    """`claude -p --output-format json` 的输出是一个 JSON 对象，回答在 result 字段。"""
    out = strip_wrapper_lines(stdout).strip()
    try:
        d = json.loads(out[out.find("{"):out.rfind("}") + 1])
    except ValueError:
        d = None
    if not isinstance(d, dict):
        raise LLMError(f"{bin_} 退出码 {returncode}，输出无法解析：{(out + stderr).strip()[-300:]}")
    if d.get("is_error") or returncode != 0:
        raise LLMError(f"{bin_} 返回错误（退出码 {returncode}）：{str(d.get('result'))[:300]}")
    return d.get("result") or ""


def _codex(bin_: str, model: str, system: str, prompt: str, cwd: str, timeout: float) -> str:
    full = ((f"# 系统指令（必须遵守）\n{system}\n\n" if system else "")
            + "# 运行约束\n你在一个空目录里，不要调用任何工具、不要执行命令、不要读写文件，直接给出文本回答。\n\n"
            + f"# 输入\n{prompt}")
    last = os.path.join(cwd, "last.txt")
    cmd = [bin_, "exec", "--json", "--skip-git-repo-check", "--ephemeral", "-s", "read-only", "--color", "never",
           "-C", cwd, "-c", "project_doc_max_bytes=0", "-c", 'web_search="disabled"', "-o", last]
    for feat in CODEX_DISABLE:
        cmd += ["--disable", feat]
    if model:
        cmd += ["-m", model]
    cmd.append("-")  # prompt 从 stdin 读
    p = _run(cmd, full, cwd, timeout)
    text = open(last, encoding="utf-8").read() if os.path.exists(last) else ""
    return parse_codex_output(p.stdout, p.stderr, p.returncode, text, bin_)


def parse_codex_output(stdout: str, stderr: str, returncode: int, last_message: str = "",
                       bin_: str = "codex") -> str:
    """`codex exec --json` 的 stdout 是 JSONL 事件流；回答优先取 -o 文件，没有再取最后一条 agent_message。"""
    errors, messages = [], []
    for line in strip_wrapper_lines(stdout).splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if not isinstance(ev, dict):
            continue
        t, item = ev.get("type", ""), ev.get("item") or {}
        if t == "error" and "Reconnecting" in str(ev.get("message", "")):
            continue  # 自动重连，结果仍可能完整
        if t in ("error", "turn.failed"):
            errors.append(json.dumps(ev, ensure_ascii=False)[:300])
        elif t == "item.completed" and item.get("type") == "agent_message":
            messages.append(item.get("text", ""))
    text = last_message.strip() or (messages[-1].strip() if messages else "")
    if returncode != 0 or (errors and not text):
        raise LLMError(f"{bin_} 返回错误（退出码 {returncode}）：{' '.join(errors)[:300]} {stderr.strip()[-300:]}")
    if not text:
        raise LLMError(f"{bin_} 没有返回回答：{(stdout + stderr).strip()[-300:]}")
    return text


# ---------- 向量模型 ----------

def embedding_available() -> bool:
    s = cfg.settings()["embedding"]
    return bool(s["base_url"] and s["model"])


def embed(texts: list[str], client: httpx.Client | None = None, batch: int = 64) -> list[list[float]]:
    """OpenAI 兼容 /embeddings，按 batch 分批。"""
    s = cfg.settings()["embedding"]
    if not (s["base_url"] and s["model"]):
        raise LLMError("没有配置向量模型：tc config set embedding.base_url / embedding.model")
    headers = {"Authorization": f"Bearer {s['api_key']}"} if s["api_key"] else {}
    out: list[list[float]] = []
    c = client or httpx.Client(timeout=HTTP_TIMEOUT)
    try:
        for i in range(0, len(texts), batch):
            r = c.post(f"{s['base_url'].rstrip('/')}/embeddings", headers=headers,
                       json={"model": s["model"], "input": texts[i:i + batch]})
            if r.status_code != 200:
                raise LLMError(f"向量接口返回 {r.status_code}: {r.text[:300]}")
            out += [d["embedding"] for d in sorted(r.json()["data"], key=lambda d: d.get("index", 0))]
    except httpx.HTTPError as e:
        raise LLMError(f"连接向量接口失败：{e}") from e
    finally:
        if client is None:
            c.close()
    return out
