"""从 BWIKI 攻略和 Snap.Metadata 生成每个角色的培养方向（data/rules/builds/<GOOD key>.yaml）。开发时运行，产物进 git。

    uv run python -m teyvat_copilot.rating.extract --guides <guides.jsonl> --snap <Snap.Metadata/Genshin 目录>

输入：
- guides.jsonl：tc rag 抓的 BWIKI 角色攻略（原神 BWIKI，CC BY-NC-SA 4.0）。只取事实性字段，不复制说明文字：
  - 「配装推荐·简易推荐」：套装名、沙杯头主词条、副词条优先级（A、B＞C＞D）、毕业 / 可选武器名、天赋升级顺序；
  - 「阵容搭配」表（角色 / 主要属性 / 圣遗物 / 武器）：每个角色在各个配队里的属性要求数字（充能、双暴、生命值…）；
  - 「角色定位」第一句里的定位关键字（站场输出、后台、治疗、护盾…）。
- Snap.Metadata（MIT）：角色、元素、武器类型、套装和武器名（校验用），ReliquaryAffixWeight 的副词条权重。
- data/rules/effects/characters/<角色>.yaml 的 role（本项目的效果表）。
- data/rules/builds/_overrides.yaml：人工调整，每条写理由，最后覆盖。

副词条权重：有 ReliquaryAffixWeight 的角色用它（胡桃工具箱的表，0~100 ÷ 100）；否则按 BWIKI 的优先级分档折算
（第一档 1、第二档 0.75、第三档 0.5、之后 0.25，带括号条件的再 × 0.6）；两者都没有时按缩放属性推断（同 optimize/score.py）。
小词条（数值生命 / 攻击 / 防御）不写，评分时按基础值折算。
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
from collections import defaultdict
from datetime import date
from pathlib import Path

import yaml

from ..advisor.profile import infer_roles
from ..calc.effects import character_tables
from ..calc.stats import ELEMENT_KEYS
from ..game.metadata import WEAPON_TYPES, avatar_element
from ..game.names import ELEMENTS_EN, good_key
from ..optimize.score import AFFIX_WEIGHT_KEYS, default_weights
from .targets import BUILDS_DIR, ROLES

TIER_WEIGHTS = (1.0, 0.75, 0.5, 0.25)
CONDITIONAL = 0.6  # 带括号条件（「暴击率（装备西风剑）」）的副词条
TALENT_TIERS = (1.0, 0.6, 0.3)
TALENT_LOW = 0.3  # 「按需 / 酌情升级」
BWIKI_LICENSE = "CC BY-NC-SA 4.0"
EN_ELEMENT = {v: k for k, v in ELEMENTS_EN.items()}  # 风 → Anemo

# 中文词条名 → GOOD key。「生命值」「攻击力」「防御力」在主词条和副词条优先级里都指百分比（数值的写「数值生命值」）
STAT_ZH = {
    "暴击率": "critRate_", "暴击伤害": "critDMG_", "元素精通": "eleMas", "元素充能效率": "enerRech_", "充能效率": "enerRech_",
    "攻击力百分比": "atk_", "攻击力": "atk_", "生命值百分比": "hp_", "生命值": "hp_", "生命值上限": "hp_",
    "防御力百分比": "def_", "防御力": "def_", "数值攻击力": "atk", "数值生命值": "hp", "数值防御力": "def",
    "治疗加成": "heal_", "物理伤害加成": "physical_dmg_",
    **{f"{zh}元素伤害加成": f"{en}_dmg_" for zh, en in ELEMENT_KEYS.items() if zh != "物理"},
}
# 阵容搭配表里的属性名 → GOOD key（这里的生命值 / 攻击力 / 防御力是面板总值）
REQ_ZH = {"暴击率": "critRate_", "暴击伤害": "critDMG_", "元素充能效率": "enerRech_", "生命值": "hp", "攻击力": "atk",
          "防御力": "def", "元素精通": "eleMas"}
REQ_BOUNDS = {"critRate_": (0.2, 1.0), "critDMG_": (0.5, 3.5), "enerRech_": (1.0, 3.5), "hp": (10000, 80000),
              "atk": (800, 6000), "def": (800, 5000), "eleMas": (50, 1500)}
TALENT_ZH = (("auto", r"普通攻击|普攻"), ("skill", r"元素战技|战技"), ("burst", r"元素爆发|爆发|大招"))
NEGATE = re.compile(r"不升级|无需升级|不需要升级|不需升级|不用升级|可以不升|可不升|不必升级|无需|不需要")
LOW = re.compile(r"按需|酌情|视情况|有余力|可选")
# 角色定位第一句「X是一名火元素站场输出角色」里「是一名 … 角色」之间的关键字 → 定位
ROLE_PHRASE = re.compile(r"(?:是一名|是一位|是一个|是以|定位是|定位为)(.{0,40}?)(?:角色|，)")
ROLE_WORDS = (("副C", r"后台.{0,4}输出|副C"), ("主C", r"站场|驻场|主C|近战输出|(?<!后台)输出"), ("辅助", r"辅助|增益|增伤"),
              ("治疗", r"治疗"), ("护盾", r"护盾"))
EFFECT_ROLES = {"主C": "主C", "副C": "副C", "加攻": "辅助", "加伤": "辅助", "减抗": "辅助", "挂元素": "辅助",
                "治疗": "治疗", "护盾": "护盾"}
SIMPLE_KEYS = ("圣遗物1", "圣遗物2", "圣遗物3", "沙", "杯", "头", "副词条", "毕业武器", "毕业武器2", "毕业武器3",
               "可选武器1", "可选武器2", "可选武器3", "技能升级推荐")
HEADER = """\
# {name}（{key}）的培养方向。由 `python -m teyvat_copilot.rating.extract` 生成，人工调整写在 _overrides.yaml（带理由）。
# 字段说明见 docs/BUILD_TARGETS.md。
# 许可：本文件里提取自原神 BWIKI 的事实性信息（套装、主词条、副词条优先级、武器、天赋顺序、阵容搭配表里的属性要求、定位）
#   按 CC BY-NC-SA 4.0 提供（署名：原神 BWIKI 贡献者；非商业；相同方式共享），链接见 sources；
#   weights_source 为 ReliquaryAffixWeight 的副词条权重来自 Snap.Metadata（MIT）。
"""


# ---------- 读输入 ----------

def load_snap(root: Path) -> dict:
    """Snap.Metadata 的 CHS + EN：角色（含 GOOD key）、套装、武器、副词条权重表。"""
    chs, en = root / "CHS", root / "EN"
    avatars = {}
    for f in sorted((chs / "Avatar").glob("*.json")):
        a = json.loads(f.read_text(encoding="utf-8"))
        e = en / "Avatar" / f.name
        name_en = json.loads(e.read_text(encoding="utf-8"))["Name"] if e.exists() else ""
        if name_en:
            avatars[good_key(name_en)] = a
    return {
        "avatars": avatars,
        "sets": {s["Name"] for s in json.loads((chs / "ReliquarySet.json").read_text(encoding="utf-8"))},
        "weapons": {w["Name"]: w for w in json.loads((chs / "Weapon.json").read_text(encoding="utf-8"))},
        "affix": {r["AvatarId"]: r for r in json.loads((chs / "ReliquaryAffixWeight.json").read_text(encoding="utf-8"))},
    }


def load_guides(path: Path) -> dict[str, list[dict]]:
    """doc（bwiki:胡桃/攻略）→ 按文件顺序的块。"""
    out: dict[str, list[dict]] = defaultdict(list)
    for line in path.read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        if r.get("source") == "原神 BWIKI":
            out[r["doc"]].append(r)
    return out


# ---------- 解析 ----------

def _strip(item: str) -> tuple[str, str]:
    """「元素精通（增幅反应）」→ ("元素精通", "增幅反应")。"""
    m = re.match(r"^(.*?)[（(](.*)[）)]\s*$", item.strip())
    return (m.group(1).strip(), m.group(2).strip()) if m else (item.strip(), "")


def stat_keys(item: str, element: str) -> list[str]:
    """一个中文词条名 → GOOD key 列表；「X元素伤害加成」「染色对应元素伤害加成」按角色元素，认不出返回空。"""
    item = item.strip()
    if item in STAT_ZH:
        return [STAT_ZH[item]]
    if item == "双暴":
        return ["critRate_", "critDMG_"]
    out = []
    if "元素伤害加成" in item and not any(f"{zh}元素" in item for zh in ELEMENT_KEYS if zh != "物理"):
        out.append(f"{ELEMENT_KEYS.get(element, 'pyro')}_dmg_")
    if "物理伤害加成" in item:
        out.append("physical_dmg_")
    return out


def split_items(text: str) -> list[str]:
    """按顶层的「、」「/」切开，括号里的不切。"""
    out, buf, depth = [], "", 0
    for ch in text:
        depth += ch in "（("
        depth -= ch in "）)"
        if ch in "、/，," and depth <= 0:
            out.append(buf)
            buf = ""
        else:
            buf += ch
    return [x for x in (*out, buf) if x.strip()]


def parse_mains(text: str, element: str) -> list[str]:
    out: list[str] = []
    for item in split_items(text):
        for part in re.split(r"或", _strip(item)[0]):
            for k in stat_keys(part, element):
                if k not in out:
                    out.append(k)
    return out


def parse_subs(text: str, element: str) -> tuple[dict[str, float], list[str]]:
    """「暴击率、暴击伤害＞元素精通（增幅反应）＞攻击力百分比」→ 权重和说明。≥ ＝ 算同一档。"""
    weights: dict[str, float] = {}
    notes = []
    tiers = [t for t in re.split(r"[＞>]", text) if t.strip()]
    for i, tier in enumerate(tiers):
        w = TIER_WEIGHTS[min(i, len(TIER_WEIGHTS) - 1)]
        for item in split_items(re.sub(r"[≥＝=]", "、", tier)):
            name, cond = _strip(item)
            for k in stat_keys(name, element):
                if k in ("hp", "atk", "def"):  # 小词条评分时按基础值折算
                    continue
                v = round(w * (CONDITIONAL if cond else 1.0), 2)
                if v > weights.get(k, 0):
                    weights[k] = v
                if cond:
                    notes.append(f"{name}（{cond}）按条件词条 ×{CONDITIONAL}")
    return weights, notes


def parse_sets(values: list[str], known: set[str]) -> tuple[list[dict], list[str]]:
    out, unknown = [], []
    for v in values:
        pairs = re.findall(r"([^（）]+?)（([24])件套）", v)
        note = "；".join(x for x in re.findall(r"（([^（）]*?)）", v) if not re.fullmatch(r"[24]件套", x))
        if not pairs:
            pairs = [(v.strip(), "4")]
        names = [n.strip() for n, _ in pairs]
        ok = [n for n in names if n in known]
        unknown += [n for n in names if n not in known]
        if not ok:
            continue
        pieces = 2 if all(p == "2" for _, p in pairs) else 4
        if pieces == 4 and len(ok) > 1 and all(p == "4" for _, p in pairs):  # 「角斗士（4件套）追忆（4件套）」：各算一种
            out += [{"pieces": 4, "sets": [n]} for n in ok]
            continue
        opt = {"pieces": pieces, "sets": ok}
        if note:
            opt["note"] = note
        out.append(opt)
    return out, unknown


def parse_talents(text: str) -> dict[str, float]:
    """「普通攻击＞元素战技，按需升级元素爆发」→ {auto: 1, skill: 0.6, burst: 0.3}。没提到的是 0。"""
    out: dict[str, float] = {}
    rank = 0
    for clause in re.split(r"[，,；;。]", text):
        found = [(m.start(), k) for k, pat in TALENT_ZH for m in [re.search(pat, clause)] if m]
        if not found:
            continue
        if NEGATE.search(clause):
            for _, k in found:
                out.setdefault(k, 0.0)
            continue
        if LOW.search(clause):
            for _, k in found:
                out.setdefault(k, TALENT_LOW)
            continue
        for tier in re.split(r"[＞>]", clause):
            ks = [k for k, pat in TALENT_ZH if re.search(pat, tier) and k not in out]
            if ks:
                for k in ks:
                    out[k] = TALENT_TIERS[min(rank, len(TALENT_TIERS) - 1)]
                rank += 1
    return {k: out.get(k, 0.0) for k, _ in TALENT_ZH} if out else {}


def simple_blocks(chunks: list[dict]) -> list[dict[str, list[str]]]:
    """「配装推荐·简易推荐」的块 → 每套配装的「字段 → 值」。以「圣遗物1：」开头的块开始新的一套，
    其余块是上一套的续（RAG 切块有重叠，同一字段只取第一次出现的值）。"""
    builds: list[dict[str, str]] = []
    for c in chunks:
        if "简易推荐" not in c["title"]:
            continue
        text = c["text"]
        if text.startswith("圣遗物1：") or not builds:
            builds.append({})
        cur = builds[-1]
        for line in text.splitlines():
            k, sep, v = line.partition("：")
            if sep and k in SIMPLE_KEYS and k not in cur:
                cur[k] = v.strip()
    return [b for b in builds if b]


def role_words(chunks: list[dict]) -> list[str]:
    c = next((c for c in chunks if c["title"].endswith("角色定位")), None)
    if not c:
        return []
    m = ROLE_PHRASE.search(c["text"].split("。")[0])
    return [r for r, pat in ROLE_WORDS if m and re.search(pat, m.group(1))]


def _num(text: str) -> float | None:
    m = re.search(r"(\d+(?:\.\d+)?)\s*([%％]?)", text)
    if not m:
        return None
    v = float(m.group(1))
    return v / 100 if m.group(2) else v


def team_requirements(guides: dict[str, list[dict]], names: set[str]) -> dict[str, dict[str, list[tuple[float, str]]]]:
    """各攻略「阵容搭配」表里「角色 / 主要属性 / 圣遗物 / 武器」的行 → 角色 → 属性 → [(数值, 出处 doc)]。"""
    out: dict[str, dict[str, list[tuple[float, str]]]] = defaultdict(lambda: defaultdict(list))
    seen = set()
    for doc, chunks in guides.items():
        for c in chunks:
            if "阵容搭配" not in c["title"] and "配队" not in c["title"]:
                continue
            for line in c["text"].splitlines():
                cols = line.split(" / ")
                if len(cols) < 3 or cols[0] not in names or "：" not in cols[1]:
                    continue
                if (doc, line) in seen:
                    continue
                seen.add((doc, line))
                for part in re.split(r"[；;]", cols[1]):
                    k, sep, v = part.partition("：")
                    if not sep:
                        continue
                    k = re.sub(r"^.*）", "", k).strip()
                    keys = [REQ_ZH.get(x.strip()) for x in k.split("/")]
                    vals = v.split("/") if len(keys) > 1 else [v]
                    for key, val in zip(keys, vals):
                        x = _num(val)
                        if key and x is not None:
                            lo, hi = REQ_BOUNDS[key]
                            if lo <= x <= hi:
                                out[cols[0]][key].append((x, doc))
    return out


def summarize(values: list[tuple[float, str]]) -> dict:
    xs = [v for v, _ in values]
    return {"median": round(statistics.median(xs), 4), "min": round(min(xs), 4), "max": round(max(xs), 4), "n": len(xs)}


# ---------- 生成 ----------

def build_label(mains: dict[str, list[str]], used: set[str]) -> str:
    circlet, goblet = mains.get("circlet", []), mains.get("goblet", [])
    dmg = any(k.endswith("_dmg_") for k in goblet)
    label = ("治疗" if "heal_" in circlet[:2] else "输出" if dmg and {"critRate_", "critDMG_"} & set(circlet[:2])
             else "辅助")
    n = 2
    base = label
    while label in used:
        label = f"{base} {n}"
        n += 1
    used.add(label)
    return label


def from_bwiki(raw: dict[str, str], element: str, snap: dict, warnings: list[str], who: str) -> dict:
    mains = {slot: parse_mains(raw.get(zh, ""), element) for slot, zh in (("sands", "沙"), ("goblet", "杯"),
                                                                          ("circlet", "头"))}
    mains = {k: v for k, v in mains.items() if v}
    subs, notes = parse_subs(raw.get("副词条", ""), element)
    sets, unknown = parse_sets([raw[k] for k in ("圣遗物1", "圣遗物2", "圣遗物3") if raw.get(k)], snap["sets"])
    if unknown:
        warnings.append(f"{who}：认不出的套装名 {unknown}")
    weapons = {"best": [], "good": []}
    for k in ("毕业武器", "毕业武器2", "毕业武器3", "可选武器1", "可选武器2", "可选武器3"):
        w = raw.get(k, "").strip()
        if not w:
            continue
        if w in snap["weapons"]:
            weapons["best" if k.startswith("毕业") else "good"].append(w)
        else:
            warnings.append(f"{who}：认不出的武器名「{w}」")
    b = {"sets": sets, "main_stats": mains, "sub_weights": subs, "weights_source": "BWIKI 副词条优先级" if subs else "",
         "talents": parse_talents(raw.get("技能升级推荐", "")), "weapons": weapons}
    if notes:
        b["weights_note"] = "；".join(dict.fromkeys(notes))
    return b


def inferred_build(avatar: dict, element: str) -> dict:
    """没有攻略时按缩放属性推断（同 optimize/score.default_weights 的输出位）。"""
    _, scaling = infer_roles(avatar)
    key = {"生命值": "hp", "防御力": "def", "元素精通": "eleMas"}.get(scaling, "atk")
    sub = default_weights(key, True)
    sand = "eleMas" if key == "eleMas" else f"{key}_"
    return {"label": "输出", "sets": [], "main_stats": {
        "sands": [sand, "enerRech_"], "goblet": [f"{ELEMENT_KEYS.get(element, 'pyro')}_dmg_", sand],
        "circlet": ["critRate_", "critDMG_"]},
        "sub_weights": sub, "weights_source": "按缩放属性推断", "talents": {"auto": 1.0, "skill": 1.0, "burst": 1.0},
        "weapons": {"best": [], "good": []}}


def affix_weights(row: dict) -> dict[str, float]:
    return {k: round(row.get(f, 0) / 100, 2) for f, k in AFFIX_WEIGHT_KEYS.items() if row.get(f, 0) > 0}


def target_for(key: str, name: str, avatar: dict | None, element: str, weapon_type: str, chunks: list[dict],
               reqs: dict, snap: dict, today: str, warnings: list[str]) -> dict:
    t: dict = {"key": key, "name": name, "element": element, "weapon_type": weapon_type, "status": "complete",
               "game_version": "", "updated": today, "roles": [], "builds": [], "er": None, "reference": {},
               "links": [], "sources": []}
    raw_builds = simple_blocks(chunks)
    used: set[str] = set()
    for raw in raw_builds:
        b = from_bwiki(raw, element, snap, warnings, name)
        if not (b["main_stats"] or b["sets"] or b["sub_weights"]):
            continue
        t["builds"].append({"label": build_label(b["main_stats"], used), **b})
    if chunks:
        c = chunks[0]
        t["game_version"] = str(c.get("version", ""))
        t["sources"].append({"name": f"原神 BWIKI「{c['doc'].removeprefix('bwiki:')}」", "url": c["url"].split("#")[0],
                             "license": BWIKI_LICENSE, "version": str(c.get("version", "")), "fetched": c.get("fetched", ""),
                             "used_for": "定位、套装、主词条、副词条优先级、武器、天赋顺序"})
    row = snap["affix"].get(avatar["Id"]) if avatar else None
    if row:
        if not t["builds"]:
            t["builds"].append(inferred_build(avatar, element))
        b0 = t["builds"][0]
        if b0["sub_weights"] and b0["weights_source"].startswith("BWIKI"):
            b0["weights_note"] = ("；".join(x for x in (b0.get("weights_note", ""),
                                                       f"BWIKI 优先级折算为 {b0['sub_weights']}，与胡桃表不同时以胡桃表为准") if x))
        b0["sub_weights"], b0["weights_source"] = affix_weights(row), "ReliquaryAffixWeight"
        t["sources"].append({"name": "Snap.Metadata ReliquaryAffixWeight.json", "url":
                             "https://github.com/SnapHutaoRemasteringProject/Snap.Metadata", "license": "MIT",
                             "used_for": "第一套配装的副词条权重"})
    if not t["builds"]:
        if avatar:
            t["builds"].append(inferred_build(avatar, element))
            t["status"], t["status_note"] = "partial", "没有 BWIKI 配装推荐，副词条权重和主词条按缩放属性推断，没有套装和武器推荐"
        else:
            t["status"], t["status_note"] = "missing", "没有元数据也没有攻略，不评分"
    for b in t["builds"]:
        if not b.get("talents"):
            b["talents"] = {"auto": 1.0, "skill": 1.0, "burst": 1.0}
            b["weights_note"] = "；".join(x for x in (b.get("weights_note", ""), "攻略没写天赋顺序，三个天赋同等对待") if x)
    # 定位：攻略「角色定位」第一句 + 效果表 role + 配装（治疗头）
    roles = set(role_words(chunks))
    eff = character_tables().get(name, {}).get("role")
    if eff in EFFECT_ROLES:
        roles.add(EFFECT_ROLES[eff])
    for b in t["builds"]:
        if b["label"].startswith("治疗"):
            roles.add("治疗")
    if t["builds"] and t["builds"][0]["label"] == "输出" and not roles & {"主C", "副C"}:  # 首选配装是输出向
        roles.add("主C")
    t["roles"] = [r for r in ROLES if r in roles] or ["辅助"]
    # 阵容搭配表：充能和毕业参考线
    mine = reqs.get(name, {})
    if mine:
        docs = sorted({d for vs in mine.values() for _, d in vs})
        if "enerRech_" in mine:
            t["er"] = summarize(mine.pop("enerRech_"))
        t["reference"] = {k: summarize(v) for k, v in mine.items()}
        t["sources"].append({"name": f"原神 BWIKI 角色攻略「阵容搭配」表（{len(docs)} 篇：" + "、".join(
            d.removeprefix("bwiki:").removesuffix("/攻略") for d in docs[:12]) + ("…" if len(docs) > 12 else "") + "）",
            "url": "https://wiki.biligame.com/ys/", "license": BWIKI_LICENSE, "used_for": "充能要求、毕业参考线"})
    t["sources"].append({"name": "Snap.Metadata", "url": "https://github.com/SnapHutaoRemasteringProject/Snap.Metadata",
                         "license": "MIT", "used_for": "角色、元素、武器类型；套装和武器名校验"})
    return t


def apply_overrides(t: dict, patch: dict) -> None:
    """_overrides.yaml 的一条：顶层字段直接替换；builds 按下标合并（{0: {sub_weights: {...}}}）。reason 记进 status_note。"""
    for k, v in patch.items():
        if k == "reason":
            continue
        if k == "builds" and isinstance(v, dict):
            for i, bp in v.items():
                t["builds"][int(i)].update(bp)
        else:
            t[k] = v
    if patch.get("reason"):
        t["status_note"] = "；".join(x for x in (t.get("status_note", ""), f"人工调整：{patch['reason']}") if x)


def generate(guides_path: Path, snap_root: Path, out_dir: Path = BUILDS_DIR) -> list[str]:
    snap = load_snap(snap_root)
    guides = load_guides(guides_path)
    today = date.today().isoformat()
    warnings: list[str] = []
    names = {a["Name"] for a in snap["avatars"].values()}
    reqs = team_requirements(guides, names)
    overrides = {}
    if (out_dir / "_overrides.yaml").exists():
        overrides = yaml.safe_load((out_dir / "_overrides.yaml").read_text(encoding="utf-8")) or {}
    targets = []
    for key, a in sorted(snap["avatars"].items()):
        el = avatar_element(a)
        targets.append(target_for(key, a["Name"], a, el, WEAPON_TYPES.get(a["Weapon"], ""),
                                  guides.get(f"bwiki:{a['Name']}/攻略", []), reqs, snap, today, warnings))
    for zh, en in EN_ELEMENT.items():  # 旅行者按元素；奇偶没有攻略，标成数据不全
        targets.append(target_for(f"Traveler{en}", f"旅行者（{zh}）", None, zh, "单手剑",
                                  guides.get(f"bwiki:旅行者/{zh}/攻略", []), reqs, snap, today, warnings))
        for base, zh_name in (("Manekin", "奇偶·男性"), ("Manekina", "奇偶·女性")):
            targets.append(target_for(f"{base}{en}", f"{zh_name}（{zh}）", None, zh, "单手剑", [], {}, snap, today,
                                      warnings))
    for t in targets:
        if t["key"].startswith("Traveler") and t["status"] == "missing":
            t["status_note"] = "BWIKI 没有这个元素的旅行者攻略，不评分"
        if t["key"] in overrides:
            apply_overrides(t, overrides[t["key"]])
    out_dir.mkdir(parents=True, exist_ok=True)
    for f in out_dir.glob("*.yaml"):
        if not f.stem.startswith("_"):
            f.unlink()
    for t in targets:
        body = yaml.safe_dump(t, allow_unicode=True, sort_keys=False, width=120)
        (out_dir / f"{t['key']}.yaml").write_text(HEADER.format(name=t["name"], key=t["key"]) + body, encoding="utf-8")
    return warnings


def main() -> None:
    ap = argparse.ArgumentParser(description="从 BWIKI 攻略和 Snap.Metadata 生成角色培养方向")
    ap.add_argument("--guides", required=True, help="tc rag 抓的 guides.jsonl")
    ap.add_argument("--snap", required=True, help="Snap.Metadata 的 Genshin 目录（下面有 CHS、EN）")
    args = ap.parse_args()
    for w in generate(Path(args.guides), Path(args.snap)):
        print(w)


if __name__ == "__main__":
    main()
