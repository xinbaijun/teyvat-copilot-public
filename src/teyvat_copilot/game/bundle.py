"""开发者用：重新生成随程序发布的游戏元数据快照（game/bundled/，见 docs/RELEASE.md「元数据快照」）。

    tc meta bundle            # 下载最新的胡桃元数据 + genshin-db 秘境，覆盖 src/teyvat_copilot/game/bundled/
    tc meta bundle --ref <提交>  # 固定 Snap.Metadata 的某个提交

这两个数据源都在境外（raw.githubusercontent.com、genshin-db-api.vercel.app），国内不挂代理连不上，
所以程序运行时不再下载，每次发版前由开发者在能连上的网络里跑一次（代理照 httpx 默认读 HTTPS_PROXY 等环境变量）。

只带代码里真正读到的文件（BUNDLED_CHS / BUNDLED_EN）：
- CHS 原样保留字段；Avatar/{id}.json 合成一个 Avatar.json（id → 角色数据）；
- EN 只用来做中英名映射（game/names.py、cultivation/plan.py、rating/check.py），只留 Id / SetId 和 Name。
JSON 一条记录一行：比整份压成一行好看 diff，比缩进排版小。MANIFEST.json 记下来源提交、生成时间和每个文件的哈希。
社区队伍快照在 bundled/community/，由 tc meta community 单独生成，这里重新生成时原样保留。角色头像不随包（运行时下载，service/avatars.py）。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from .. import pubnet

SNAP_REPO = "https://github.com/SnapHutaoRemasteringProject/Snap.Metadata"
SNAP_RAW = "https://raw.githubusercontent.com/SnapHutaoRemasteringProject/Snap.Metadata/{ref}"
SNAP_FEED = SNAP_REPO + "/commits/main.atom"  # 不用 GitHub API：匿名调用很容易超限
GENSHIN_DB = "https://genshin-db-api.vercel.app/api/v5"
GENSHIN_DB_REPO = "https://github.com/theBowja/genshin-db"
GENSHIN_DB_LICENSE = "https://raw.githubusercontent.com/theBowja/genshin-db/main/LICENSE"
DOMAINS_PARAMS = {"query": "names", "matchCategories": "true", "verboseCategories": "true",
                  "resultLanguage": "ChineseSimplified"}

# 代码里 meta.load(...) 用到的 CHS 文件（加上 Avatar）。新代码要读别的文件时加在这里，再跑一次 tc meta bundle
BUNDLED_CHS = ("AvatarCurve", "AvatarPromote", "Combine", "GachaEvent", "HardChallengeSchedule", "Material",
               "Monster", "Reliquary", "ReliquaryAffixWeight", "ReliquaryMainAffix", "ReliquaryMainAffixLevel",
               "ReliquarySet", "ReliquarySubAffix", "RoleCombatSchedule", "TowerFloor", "TowerLevel",
               "TowerSchedule", "Weapon", "WeaponCurve", "WeaponPromote")
# EN 文件 → 保留的字段（只做中英名映射）
BUNDLED_EN = {"Avatar": ("Id", "Name"), "Weapon": ("Id", "Name"), "ReliquarySet": ("SetId", "Name"),
              "Material": ("Id", "Name")}

Get = Callable[[str, dict | None], str]  # (地址, 查询参数) → 响应正文
KEEP = ("community",)  # 社区队伍快照（tc meta community），重新生成元数据时不动


def _http_get(client: httpx.Client) -> Get:
    # 开发者那边经常走代理，连接类错误多试几次
    return lambda url, params=None: pubnet.get(url, client, retries=3, params=params,
                                               timeout=httpx.Timeout(60, connect=pubnet.TIMEOUT.connect)).text


def latest_commit(get: Get) -> tuple[str, str, str]:
    """Snap.Metadata main 分支最新的提交：(sha, 提交时间, 标题)，从提交记录的 Atom 订阅里取。"""
    feed = get(SNAP_FEED, None)
    m = re.search(r"Grit::Commit/([0-9a-f]{40}).*?<title>\s*(.*?)\s*</title>\s*<updated>(.*?)</updated>", feed, re.S)
    if not m:
        raise RuntimeError("没从提交记录里找到 Snap.Metadata 的最新提交")
    return m.group(1), m.group(3), m.group(2)


def dump(data: Any) -> str:
    """一条记录一行的 JSON（列表按元素、对象按键分行），合法 JSON，直接 json.loads。"""
    def one(x: Any) -> str:
        return json.dumps(x, ensure_ascii=False, separators=(",", ":"))
    if isinstance(data, list):
        return "[\n" + ",\n".join(one(x) for x in data) + "\n]\n"
    if isinstance(data, dict):
        return "{\n" + ",\n".join(f"{one(str(k))}:{one(v)}" for k, v in data.items()) + "\n}\n"
    return one(data) + "\n"


def _trim(data: Any, keys: tuple[str, ...]) -> Any:
    pick = (lambda x: {k: x[k] for k in keys if k in x})
    return {k: pick(v) for k, v in data.items()} if isinstance(data, dict) else [pick(x) for x in data]


def build(out: Path, get: Get, ref: str = "", now: datetime | None = None) -> dict:
    """下载并写出整个快照目录（先写到旁边的临时目录，全部成功后再替换 out）。返回 MANIFEST 的内容。"""
    now = now or datetime.now(UTC)
    if ref:
        sha, date, title = ref, "", ""
    else:
        sha, date, title = latest_commit(get)
    base = SNAP_RAW.format(ref=sha) + "/Genshin"

    def snap(lang: str, name: str) -> Any:
        return json.loads(get(f"{base}/{lang}/{name}.json", None))

    tmp = out.with_name(out.name + ".tmp")
    shutil.rmtree(tmp, ignore_errors=True)
    files: dict[str, dict] = {}

    def write(rel: str, data: Any, source_hash: str = "") -> None:
        text = dump(data)
        p = tmp / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        files[rel] = {"bytes": len(text.encode()), "sha256": hashlib.sha256(text.encode()).hexdigest()[:16]}
        if source_hash:
            files[rel]["source_hash"] = source_hash

    with ThreadPoolExecutor(4) as pool:
        for lang, names in (("CHS", BUNDLED_CHS), ("EN", tuple(BUNDLED_EN))):
            hashes = snap(lang, "Meta")
            missing = [n for n in names if n != "Avatar" and n not in hashes]
            if missing:
                raise RuntimeError(f"Snap.Metadata {lang} 里没有：{'、'.join(missing)}")
            ids = sorted((k.split("/")[1] for k in hashes if k.startswith("Avatar/")), key=int)
            avatars = dict(zip(ids, pool.map(lambda i: snap(lang, f"Avatar/{i}"), ids)))
            plain = [n for n in names if n != "Avatar"]
            loaded = dict(zip(plain, pool.map(lambda n: snap(lang, n), plain)))
            if lang == "CHS":
                write("CHS/Avatar.json", avatars)
                for n in plain:
                    write(f"CHS/{n}.json", loaded[n], hashes[n])
            else:
                write("EN/Avatar.json", _trim(avatars, BUNDLED_EN["Avatar"]))
                for n in plain:
                    write(f"EN/{n}.json", _trim(loaded[n], BUNDLED_EN[n]), hashes[n])
    domains = json.loads(get(f"{GENSHIN_DB}/domains", DOMAINS_PARAMS))
    if not isinstance(domains, list) or not domains:
        raise RuntimeError("genshin-db 返回的秘境列表是空的")
    write("domains.json", domains)
    (tmp / "LICENSE-Snap.Metadata.txt").write_text(get(f"{SNAP_RAW.format(ref=sha)}/LICENSE", None), encoding="utf-8")
    (tmp / "LICENSE-genshin-db.txt").write_text(get(GENSHIN_DB_LICENSE, None), encoding="utf-8")
    manifest = {
        "generated_at": now.isoformat(timespec="seconds"),
        "snap_metadata": {"repo": SNAP_REPO, "license": "MIT", "commit": sha, "commit_date": date,
                          "commit_title": title},
        "genshin_db": {"api": f"{GENSHIN_DB}/domains", "repo": GENSHIN_DB_REPO, "license": "MIT",
                       "fetched_at": now.isoformat(timespec="seconds"), "domains": len(domains)},
        "files": dict(sorted(files.items())),
    }
    (tmp / "MANIFEST.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    for keep in KEEP:  # 社区队伍快照由别的命令单独生成，换元数据时原样保留
        if (out / keep).is_dir():
            shutil.move(out / keep, tmp / keep)
    shutil.rmtree(out, ignore_errors=True)
    os.replace(tmp, out)
    return manifest


def bundle(out: Path, ref: str = "", get: Get | None = None) -> dict:
    """tc meta bundle：真的去下载。get 只给测试用。"""
    if get is not None:
        return build(out, get, ref)
    with pubnet.client() as c:
        return build(out, _http_get(c), ref)
