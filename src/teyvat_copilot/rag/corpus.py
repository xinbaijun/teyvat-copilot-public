"""攻略语料：结构化游戏数据 + 用户自己提供的攻略，统一切成 Chunk。

1. 游戏数据（tc rag build 自动生成）：胡桃元数据里的角色技能、固有天赋、命座，圣遗物套装效果，武器特效。
   游戏文本版权归米哈游，Snap.Metadata 以 MIT 分发；每条带版本和出处。
2. 用户攻略（tc guides add）：.md / .txt，可以带 front matter：
   ---
   title: 胡桃蒸发队攻略
   source: 自己整理
   url: https://...
   author: xxx
   version: 5.3
   characters: 胡桃, 行秋
   scene: 深渊
   ---
   按标题和段落切块，每块不超过 CHUNK_SIZE 字，超长段落按句子切，相邻块重叠 OVERLAP 字。
"""

from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone
from pathlib import Path

from pydantic import BaseModel, Field

from ..game.metadata import Metadata, WEAPON_TYPES, avatar_element, clean

CHUNK_SIZE = 500
OVERLAP = 80
META_REPO = "https://github.com/SnapHutaoRemasteringProject/Snap.Metadata"
GUIDE_SUFFIXES = (".md", ".txt", ".markdown")


class Chunk(BaseModel):
    id: str
    title: str
    text: str
    kind: str = "guide"  # game 游戏数据 / guide 用户攻略
    source: str = ""  # 出处名称
    url: str = ""
    author: str = ""
    version: str = ""  # 对应的游戏版本，如 5.3
    license: str = ""  # 许可证，如 CC BY-NC-SA 4.0；引用时一起显示，满足署名要求
    fetched: str = ""  # 抓取日期（网上抓的来源才有）
    characters: list[str] = Field(default_factory=list)
    subject: str = ""  # 块讲的主体，不写时取 characters[0]；wiki 的武器、圣遗物套装页是武器/套装名，不是推荐的角色
    scene: list[str] = Field(default_factory=list)  # 深渊 / 剧诗 / 幽境危战 / 秘境 / 大世界…
    doc: str = ""  # 来源文档（攻略文件路径），重新导入同一文件时整体替换
    tokens: list[str] = Field(default_factory=list)  # 预先分好的词，检索时不用再切

    def cite(self) -> str:
        """引用格式：标题 — 作者，出处（版本，许可证） 链接。"""
        parts = [self.title]
        if self.author:
            parts.append(f" — {self.author}")
        if self.source:
            parts.append(f"，{self.source}")
        if extra := "，".join(x for x in (self.version, self.license) if x):
            parts.append(f"（{extra}）")
        if self.url:
            parts.append(f" {self.url}")
        return "".join(parts)


# ---------- 结构化游戏数据 ----------

def version_starts(meta: Metadata, now: datetime | None = None) -> list[tuple[str, str]]:
    """[(版本, 开始时间 ISO)]，按时间排序，只到当前版本。开始时间取这个版本最早的卡池，来自 GachaEvent。"""
    now = now or datetime.now(timezone.utc)
    first: dict[str, datetime] = {}
    for e in meta.load("GachaEvent"):
        start = datetime.fromisoformat(e["From"])
        v = e.get("Version")
        if v and start <= now and (v not in first or start < first[v]):
            first[v] = start
    return [(v, first[v].isoformat()) for v in sorted(first, key=first.get)]


def game_versions(meta: Metadata, now: datetime | None = None) -> list[str]:
    """按时间排序的版本号（只到当前版本），最后一个就是当前版本。"""
    return [v for v, _ in version_starts(meta, now)]


def game_chunks(meta: Metadata, version: str) -> list[Chunk]:
    """角色技能/固有天赋/命座、武器特效、圣遗物套装，每项一块。"""
    out = []

    def add(cid: str, title: str, text: str, source: str, characters: list[str] | None = None) -> None:
        text = clean(text).strip()
        if text:
            out.append(Chunk(id=f"game:{cid}", title=title, text=text, kind="game", source=source, url=META_REPO,
                             version=version, characters=characters or []))

    for aid, a in sorted(meta.avatars().items()):
        name, depot = a["Name"], a.get("SkillDepot") or {}
        src = f"Snap.Metadata Avatar/{aid}"
        head = f"{name}（{avatar_element(a)}元素，{WEAPON_TYPES.get(a.get('Weapon'), '')}）"
        skills = depot.get("Skills") or []
        labels = ["普通攻击", "元素战技"] + ["技能"] * max(0, len(skills) - 2)
        for i, (label, s) in enumerate(zip(labels, skills)):
            add(f"{aid}:skill{i}", f"{name}·{label}·{s.get('Name', '')}", f"{head}\n{s.get('Description', '')}",
                src, [name])
        if q := depot.get("EnergySkill"):
            add(f"{aid}:burst", f"{name}·元素爆发·{q.get('Name', '')}", f"{head}\n{q.get('Description', '')}",
                src, [name])
        for i, p in enumerate(depot.get("Inherents") or []):
            add(f"{aid}:passive{i}", f"{name}·固有天赋·{p.get('Name', '')}", p.get("Description", ""), src, [name])
        for i, t in enumerate(depot.get("Talents") or [], 1):
            add(f"{aid}:c{i}", f"{name}·{i}命·{t.get('Name', '')}", t.get("Description", ""), src, [name])

    for w in meta.load("Weapon"):
        affix = w.get("Affix") or {}
        descs = affix.get("Descriptions") or []
        if not descs:
            continue
        kind = WEAPON_TYPES.get(w.get("WeaponType"), "")
        add(f"weapon:{w['Id']}", f"{w['Name']}·{affix.get('Name', '')}",
            f"{w.get('RankLevel', '')}星{kind}，武器特效（精炼1）：{descs[0]['Description']}", "Snap.Metadata Weapon")

    for s in meta.load("ReliquarySet"):
        if not s.get("Name") or not s.get("Descriptions"):
            continue
        effects = "\n".join(f"{n}件套：{d}" for n, d in zip(s.get("NeedNumber") or [], s["Descriptions"]))
        add(f"set:{s['SetId']}", f"圣遗物套装·{s['Name']}", effects, "Snap.Metadata ReliquarySet")
    return out


def game_vocabulary(meta: Metadata) -> dict[str, list[str]]:
    """分词词典和角色识别用的名字：角色、武器、圣遗物套装。"""
    return {"characters": sorted(a["Name"] for a in meta.avatars().values()),
            "words": sorted({w["Name"] for w in meta.load("Weapon")}
                            | {s["Name"] for s in meta.load("ReliquarySet") if s.get("Name")})}


# ---------- 用户攻略 ----------

_LIST_SPLIT = re.compile(r"[,，、/\s]+")
_HEADING = re.compile(r"^(#{1,6})\s+(.*)")
_SENTENCE = re.compile(r"(?<=[。！？!?；;\n])")


def parse_front_matter(text: str) -> tuple[dict, str]:
    """简单的 `key: value` front matter；characters / scene 支持「a, b」「a、b」或「[a, b]」。"""
    lines = text.lstrip("﻿").splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, text
    try:
        end = next(i for i, line in enumerate(lines[1:], 1) if line.strip() == "---")
    except StopIteration:
        return {}, text
    fm: dict = {}
    for line in lines[1:end]:
        key, sep, value = line.partition(":")
        if not sep:
            continue
        key, value = key.strip().lower(), value.strip().strip("\"'")
        if key in ("characters", "scene"):
            fm[key] = [v for v in _LIST_SPLIT.split(value.strip("[]")) if v]
        else:
            fm[key] = value
    return fm, "\n".join(lines[end + 1:])


def _split_long(text: str, size: int, overlap: int) -> list[str]:
    """超长段落按句子拼到 size 以内；单句超长时硬切，相邻块重叠 overlap 字。"""
    pieces, buf = [], ""
    for sent in (s for s in _SENTENCE.split(text) if s):
        while len(sent) > size:
            pieces.append((buf + sent)[:size])
            sent = (buf + sent)[size - overlap:]
            buf = ""
        if len(buf) + len(sent) > size:
            pieces.append(buf)
            buf = buf[-overlap:] + sent
        else:
            buf += sent
    if buf.strip():
        pieces.append(buf)
    return [p.strip() for p in pieces if p.strip()]


def chunk_text(text: str, size: int = CHUNK_SIZE, overlap: int = OVERLAP) -> list[tuple[str, str]]:
    """按 Markdown 标题分节、按空行分段，同一节里的段落拼到 size 以内。返回 [(小节标题, 正文)]。"""
    sections: list[tuple[str, list[str]]] = [("", [])]
    para: list[str] = []

    def end_para() -> None:
        if para:
            sections[-1][1].append("\n".join(para).strip())
            para.clear()

    for line in text.splitlines():
        if m := _HEADING.match(line):
            end_para()
            sections.append((m.group(2).strip(), []))
        elif not line.strip():
            end_para()
        else:
            para.append(line)
    end_para()

    out = []
    for heading, paras in sections:
        buf = ""
        for p in paras:
            if not p:
                continue
            if len(p) > size:
                if buf:
                    out.append((heading, buf))
                    buf = ""
                out += [(heading, piece) for piece in _split_long(p, size, overlap)]
            elif len(buf) + len(p) + 1 > size:
                out.append((heading, buf))
                buf = p
            else:
                buf = f"{buf}\n{p}" if buf else p
        if buf:
            out.append((heading, buf))
    return out


def guide_files(path: Path) -> list[Path]:
    if path.is_dir():
        return sorted(f for f in path.rglob("*") if f.suffix.lower() in GUIDE_SUFFIXES and f.is_file())
    if path.suffix.lower() not in GUIDE_SUFFIXES:
        raise ValueError(f"{path} 不是 .md / .txt 文件")
    return [path]


def guide_chunks(text: str, doc: str, known_characters: list[str] = (), defaults: dict | None = None) -> list[Chunk]:
    """一篇攻略 → 若干 Chunk。没在 front matter 写 characters 时，按已知角色名在块里出现与否自动标注。"""
    fm, body = parse_front_matter(text)
    fm = {**(defaults or {}), **fm}
    title = fm.get("title") or Path(doc).stem
    names = [n for n in known_characters if len(n) >= 2]  # 「空」「荧」单字会误配
    base = hashlib.sha1(doc.encode()).hexdigest()[:10]
    out = []
    for i, (heading, piece) in enumerate(chunk_text(body)):
        chars = list(fm.get("characters") or [])
        chars += [n for n in names if n in piece and n not in chars]
        out.append(Chunk(id=f"guide:{base}:{i}", title=f"{title}·{heading}" if heading else title, text=piece,
                         kind="guide", source=fm.get("source") or "用户提供", url=fm.get("url", ""),
                         author=fm.get("author", ""), version=fm.get("version", ""), characters=chars,
                         scene=list(fm.get("scene") or []), doc=doc))
    return out
