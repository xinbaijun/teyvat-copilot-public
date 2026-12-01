"""用户配置：对话模型和向量模型，保存在数据目录的 config.json（源码运行时是 data/config.json，见 paths.py；权限 600，已加入 .gitignore）。

格式：
{
  "llm": {"provider": "openai", "base_url": "...", "api_key": "...", "model": "...", "bin": "", "timeout": 0},
  "embedding": {"base_url": "...", "api_key": "...", "model": "..."},
  "community": {"homa": "", "snapshots": ""},
  "note": {"cache_minutes": ""},
  "names": {"traveler": "", "wanderer": "", "manekin": "", "manekina": ""},
  "ask": {"account": ""}
}
- llm.provider：openai（OpenAI 兼容 /chat/completions）、claude-cli、codex-cli；
  CLI 类用 llm.bin 指定可执行文件（默认 claude / codex），llm.model 可留空用 CLI 自己的默认模型；
- embedding：OpenAI 兼容 /embeddings，不配置时攻略检索只用关键词。
- community.homa：是否联网同步胡桃数据库的全服统计（on 开启），默认关闭，原因见 docs/PUBLIC_DATA_SOURCES.md。
- community.snapshots：体系规划是否用随程序发布的社区队伍快照（胡桃数据库常见队伍、KQM gcsim 库）推「社区统计」「社区模拟」体系，
  默认开（用户决定，2026-11-11）；off 关闭（不联网，只是不用快照）。见 docs/TEAM_SYSTEM_PLANNER.md §11.10。
- note.cache_minutes：tc today 多少分钟内直接用缓存的便笺（默认 10，0 表示总是重新拉）。
- ask.account：攻略问答是否附带当前账号的练度摘要（service/account_context.py，不含 UID 和任何凭证），默认开；
  off 关闭。没设置过（默认值）时网页第一次提问前先提示，用户选了开 / 关才写进配置文件。
- names：游戏里改过名的角色（旅行者、流浪者、奇偶男、奇偶女）显示的名字，背包 OCR 认「XX已装备」和角色页名字时用。
  没配时读本地扫描器配置 data/scanner/config.json 里的 traveler_name / wanderer_name / manekin_name / manekina_name
  （SCANNER_CONFIG，格式同 GGScanner 的配置），两边都没有就只认默认名字。

优先级：环境变量 > 配置文件 > 默认值，逐项覆盖。对应的环境变量是 TC_LLM_PROVIDER / TC_LLM_BASE_URL /
TC_LLM_API_KEY / TC_LLM_MODEL / TC_LLM_BIN / TC_LLM_TIMEOUT、TC_EMBED_BASE_URL / TC_EMBED_API_KEY / TC_EMBED_MODEL
、TC_COMMUNITY_HOMA、TC_COMMUNITY_SNAPSHOTS、TC_NOTE_CACHE_MINUTES、TC_ASK_ACCOUNT 和 TC_NAME_TRAVELER / TC_NAME_WANDERER / TC_NAME_MANEKIN /
TC_NAME_MANEKINA。
没设 TC_LLM_PROVIDER 但设了 TC_LLM_BASE_URL 时视为 openai，这样只用环境变量的老用法行为不变。
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from .paths import data_dir

CONFIG_FILE = data_dir() / "config.json"
SCANNER_CONFIG = data_dir() / "scanner" / "config.json"  # 本地扫描器的配置，这里只读改名角色的名字
PROVIDERS = ("openai", "claude-cli", "codex-cli")
DEFAULT_BIN = {"claude-cli": "claude", "codex-cli": "codex"}
DEFAULTS = {
    "llm": {"provider": "openai", "base_url": "", "api_key": "", "model": "", "bin": "", "timeout": 0},
    "embedding": {"base_url": "", "api_key": "", "model": ""},
    "community": {"homa": "", "snapshots": ""},
    "note": {"cache_minutes": ""},
    "names": {"traveler": "", "wanderer": "", "manekin": "", "manekina": ""},
    "ask": {"account": ""},
}
ENV = {
    ("llm", "provider"): "TC_LLM_PROVIDER", ("llm", "base_url"): "TC_LLM_BASE_URL",
    ("llm", "api_key"): "TC_LLM_API_KEY", ("llm", "model"): "TC_LLM_MODEL",
    ("llm", "bin"): "TC_LLM_BIN", ("llm", "timeout"): "TC_LLM_TIMEOUT",
    ("embedding", "base_url"): "TC_EMBED_BASE_URL", ("embedding", "api_key"): "TC_EMBED_API_KEY",
    ("embedding", "model"): "TC_EMBED_MODEL",
    ("community", "homa"): "TC_COMMUNITY_HOMA", ("community", "snapshots"): "TC_COMMUNITY_SNAPSHOTS",
    ("note", "cache_minutes"): "TC_NOTE_CACHE_MINUTES",
    ("names", "traveler"): "TC_NAME_TRAVELER", ("names", "wanderer"): "TC_NAME_WANDERER",
    ("names", "manekin"): "TC_NAME_MANEKIN", ("names", "manekina"): "TC_NAME_MANEKINA",
    ("ask", "account"): "TC_ASK_ACCOUNT",
}
# names.* → GOOD 的 location key（主角的元素由角色页另外认）
RENAMEABLE = {"traveler": "Traveler", "wanderer": "Wanderer", "manekin": "Manekin", "manekina": "Manekina"}
KEYS = [f"{s}.{k}" for s, k in ENV]
SWITCH = ("on", "off")


def load_file(path: Path | None = None) -> dict:
    f = path or CONFIG_FILE
    if not f.exists():
        return {}
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except ValueError as e:
        raise ValueError(f"配置文件 {f} 不是合法 JSON：{e}") from e


def save_file(data: dict, path: Path | None = None) -> Path:
    """写配置文件，权限 600（里面有 api_key）。"""
    f = path or CONFIG_FILE
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.touch(mode=0o600, exist_ok=True)
    tmp.chmod(0o600)
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(f)
    return f


def settings(path: Path | None = None) -> dict:
    """合并后的配置：环境变量 > 配置文件 > 默认值。"""
    file = load_file(path)
    out: dict = {}
    for section, defaults in DEFAULTS.items():
        sec = {**defaults, **{k: v for k, v in (file.get(section) or {}).items() if k in defaults}}
        for key in defaults:
            env = os.environ.get(ENV[(section, key)])
            if env:
                sec[key] = env
        out[section] = sec
    llm = out["llm"]
    if not os.environ.get("TC_LLM_PROVIDER") and os.environ.get("TC_LLM_BASE_URL"):
        llm["provider"] = "openai"
    llm["provider"] = (llm["provider"] or "openai").lower()
    llm["bin"] = llm["bin"] or DEFAULT_BIN.get(llm["provider"], "")
    try:
        llm["timeout"] = float(llm["timeout"] or 0)
    except (TypeError, ValueError):
        llm["timeout"] = 0.0
    return out


def set_value(key: str, value: str, path: Path | None = None) -> Path:
    """tc config set llm.model deepseek-chat。value 为空字符串表示清除这一项。"""
    if key not in KEYS:
        raise ValueError(f"未知配置项 {key}，可用：{', '.join(KEYS)}")
    section, name = key.split(".")
    if key == "llm.provider" and value and value not in PROVIDERS:
        raise ValueError(f"provider 只能是 {' / '.join(PROVIDERS)}")
    if key == "llm.timeout" and value:
        float(value)  # 不是数字时抛 ValueError
    if key == "note.cache_minutes" and value:
        float(value)  # 不是数字时抛 ValueError
    if key in ("community.homa", "community.snapshots", "ask.account") and value and value not in SWITCH:
        raise ValueError(f"{key} 只能是 on / off")
    data = load_file(path)
    sec = data.setdefault(section, {})
    if value:
        sec[name] = float(value) if key == "llm.timeout" else value
    else:
        sec.pop(name, None)
    return save_file(data, path)


def enabled(key: str, path: Path | None = None) -> bool:
    """开关类配置项（community.homa）是否打开：只认 on / 1 / true，其他（包括没配）都算关。"""
    section, name = key.split(".")
    return str(settings(path)[section][name]).strip().lower() in ("on", "1", "true")


def enabled_by_default(key: str, path: Path | None = None) -> bool:
    """默认开的开关（community.snapshots）：只有 off / 0 / false 算关，没配算开。"""
    section, name = key.split(".")
    return str(settings(path)[section][name]).strip().lower() not in ("off", "0", "false")


def note_cache_minutes(path: Path | None = None) -> float:
    """tc today 用缓存便笺的时限（分钟），没配或配错时用 note.CACHE_MINUTES。"""
    from .account.note import CACHE_MINUTES

    try:
        value = settings(path)["note"]["cache_minutes"]
        return float(value) if value not in ("", None) else CACHE_MINUTES
    except (TypeError, ValueError):
        return CACHE_MINUTES


def custom_names(path: Path | None = None, scanner: Path | None = None) -> dict[str, str]:
    """改过名的角色：显示的名字 → GOOD location key（{"应急食品": "Traveler"}）。
    每一项按 环境变量 > 配置文件 names.* > 扫描器配置 <角色>_name 取第一个非空的。"""
    names = settings(path)["names"]
    try:
        f = scanner or SCANNER_CONFIG
        native = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
    except (OSError, ValueError):
        native = {}
    out = {}
    for role, key in RENAMEABLE.items():
        name = str(names.get(role) or (native.get(f"{role}_name") if isinstance(native, dict) else "") or "").strip()
        if name:
            out[name] = key
    return out


def mask(secret: str) -> str:
    if not secret:
        return ""
    return secret[:3] + "***" + secret[-4:] if len(secret) > 10 else "***"


def source_of(key: str, path: Path | None = None) -> str:
    """这一项的值来自哪里：env / file / default。"""
    section, name = key.split(".")
    if os.environ.get(ENV[(section, name)]):
        return "env"
    if name in (load_file(path).get(section) or {}):
        return "file"
    return "default"


def show(path: Path | None = None) -> list[tuple[str, str, str]]:
    """(配置项, 显示值, 来源)，api_key 打码。"""
    s = settings(path)
    rows = []
    for key in KEYS:
        section, name = key.split(".")
        value = s[section][name]
        if name == "api_key":
            value = mask(value)
        rows.append((key, str(value) if value not in ("", 0, 0.0) else "", source_of(key, path)))
    return rows
