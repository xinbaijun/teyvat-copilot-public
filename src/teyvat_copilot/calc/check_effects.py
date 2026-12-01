"""效果表校验：把 data/rules/effects/ 里的数值和元数据文本里的数字比对，对不上就报错（设计文档 4.2）。

用法：uv run python -m teyvat_copilot.calc.check_effects [--snap Snap.Metadata/Genshin/CHS 目录]
（不传 --snap 时读 data/meta/ 的缓存，没有时下载 Snap.Metadata）。
tests/test_effects.py 用测试元数据跑同一个函数。

比对规则：
- 武器：每个精炼的数值要出现在 Weapon.Affix.Descriptions[精炼-1] 里；不分精炼的数值看精炼 1；
- 4 件套 / 2 件套：出现在 ReliquarySet.Descriptions 对应的那一条里；
- 角色：cons: N 看第 N 命座的描述，passive: N 看第 N 个固有天赋，text: skill / burst 看技能描述；
  talent: {kind, label} 只检查技能参数表里有这一行（数值取自参数表，不用比）；
  actions 里的 label 要能在参数表里找到、param 不能超出参数个数；固定倍率 value 要在 cons / passive 指的文本里，
  reaction 只能是月反应 / 星烁（formula.SPECIAL）或「月反应」。
- 百分比类属性（key 以 _ 结尾、减抗、减防）和转模比例按百分数比（0.2 ↔ 「20%」），其余按原数比（精通 80 ↔ 「80」）；
  层数 stacks 之前的单层数值才是文本里的数；check 可以手写要找的数，check: false 跳过（数值是推出来的，写明理由）；
- unmodeled 的效果只检查来源存在，不比数值；
- panel: true（常驻面板效果）只能是 target: self、不带 uptime / only / talent、属性是面板上有的那些（check_panel_flag）。
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

from ..game.metadata import Metadata, clean
from .effects import all_character_tables, load_rules
from .formula import SPECIAL
from .talents import parse_skills

_PCT = re.compile(r"(\d+(?:\.\d+)?)%")
_NUM = re.compile(r"(?<![\d.])(\d+(?:\.\d+)?)(?![\d.]*%)")
PERCENT_STATS = ("res", "def_red", "flat_dmg_ratio")
KINDS = ("auto", "skill", "burst")


def _numbers(text: str) -> tuple[list[float], list[float]]:
    t = clean(text)
    return [float(x) for x in _PCT.findall(t)], [float(x) for x in _NUM.findall(t)]


def _is_percent(stat) -> bool:
    stats = stat if isinstance(stat, list) else [stat]
    return all(isinstance(s, str) and (s.endswith("_") or s in PERCENT_STATS) for s in stats)


def _found(v: float, text: str, percent: bool) -> bool:
    pct, num = _numbers(text)
    if percent:
        return any(abs(x - v * 100) < 0.006 for x in pct)
    return any(abs(x - v) < 0.006 for x in num + pct)


def _wanted(raw: dict) -> list[tuple[object, bool]]:
    """要在文本里找的 (数值或按精炼的列表, 是否百分数)。"""
    if raw.get("check") is False or raw.get("unmodeled"):
        return []
    if "check" in raw:
        return [(c, isinstance(c, str) and c.endswith("%")) for c in raw["check"]]
    out = []
    if "value" in raw and not raw.get("talent") and not raw.get("from"):
        out.append((raw["value"], _is_percent(raw.get("stat"))))
    conv = raw.get("from") or {}
    if "ratio" in conv:
        out.append((conv["ratio"], True))
    elif "value" in raw and conv:
        out.append((raw["value"], True))
    if "cap" in conv:
        out.append((conv["cap"], _is_percent(raw.get("stat"))))
    return out


def _check_values(raw: dict, texts: list[str], where: str) -> list[str]:
    """texts：按精炼排的文本（不分精炼的只有一条）。"""
    errors = []
    for value, percent in _wanted(raw):
        if isinstance(value, str):  # 手写的 check：直接找原文
            if not any(value.rstrip("%") in clean(t) for t in texts):
                errors.append(f"{where} {raw['id']}：文本里找不到「{value}」")
            continue
        values = value if isinstance(value, list) else [value]
        for r, v in enumerate(values):
            text = texts[min(r, len(texts) - 1)]
            if not _found(float(v), text, percent):
                shown = f"{v * 100:g}%" if percent else f"{v:g}"
                errors.append(f"{where} {raw['id']}：精炼 / 层 {r + 1} 的 {shown} 在文本里找不到：{clean(text)[:80]}…")
    return errors


PANEL_STATS = {"hp", "hp_", "atk", "atk_", "def", "def_", "eleMas", "critRate_", "critDMG_", "enerRech_", "heal_",
               "physical_dmg_", "pyro_dmg_", "hydro_dmg_", "electro_dmg_", "cryo_dmg_", "anemo_dmg_", "geo_dmg_",
               "dendro_dmg_"}


def check_panel_flag(raw: dict, where: str) -> list[str]:
    """panel: true（常驻面板效果）只能是无条件、给自己、面板上有的属性，否则会被当成常驻算进面板。"""
    if not raw.get("panel"):
        return []
    stats = raw.get("stat", [])
    stats = stats if isinstance(stats, list) else [stats]
    bad = [k for k in ("uptime", "only", "talent", "unmodeled", "hits_cap") if k in raw]
    if raw.get("target", "self") != "self":
        bad.append("target")
    if (raw.get("from") or {}).get("of", "self") != "self":
        bad.append("from.of")
    if not stats or not set(stats) <= PANEL_STATS:
        bad.append("stat")
    return [f"{where} {raw['id']}：panel: true 的效果不能带 {' / '.join(bad)}"] if bad else []


def check_weapons(meta: Metadata) -> list[str]:
    weapons = {w["Name"]: w for w in meta.load("Weapon")}
    errors = []
    for name, effects in load_rules("effects/weapons.yaml").get("weapons", {}).items():
        w = weapons.get(name)
        if not w:
            errors.append(f"武器「{name}」：元数据里没有")
            continue
        texts = [d["Description"] for d in sorted((w.get("Affix") or {}).get("Descriptions", []),
                                                  key=lambda d: d["Level"])]
        if not texts:
            errors.append(f"武器「{name}」：元数据里没有特效文本")
            continue
        for raw in effects:
            errors += _check_values(raw, texts, f"武器「{name}」") + check_panel_flag(raw, f"武器「{name}」")
    return errors


def check_sets(meta: Metadata) -> list[str]:
    sets = {s["Name"]: s for s in meta.load("ReliquarySet")}
    errors = []
    for name, effects in load_rules("effects/sets4.yaml").get("sets", {}).items():
        s = sets.get(name)
        if not s:
            errors.append(f"套装「{name}」：元数据里没有")
            continue
        for raw in effects:
            i = 0 if raw.get("piece", 4) == 2 else len(s["Descriptions"]) - 1
            errors += _check_values(raw, [s["Descriptions"][i]], f"套装「{name}」")
    return errors


def check_characters(meta: Metadata) -> list[str]:
    """全部角色效果表，含整份还是草稿的（草稿不参与计算，但转换出来的数值同样要和元数据文本对得上）。"""
    avatars = meta.avatar_by_name()
    errors = []
    for name, table in all_character_tables().items():
        a = avatars.get(name)
        if not a:
            errors.append(f"角色「{name}」：元数据里没有")
            continue
        errors += check_character_table(name, table, a)
    return errors


def check_effect(raw: dict, avatar: dict, where: str, skills: dict | None = None) -> list[str]:
    """一条角色效果：数值在对应的命座 / 固有天赋 / 技能文本里，talent 引用的参数存在。"""
    sd = avatar.get("SkillDepot") or {}
    skills = skills if skills is not None else parse_skills(avatar)
    raw_skills = dict(zip(KINDS, [*(sd.get("Skills") or [])[:2], sd.get("EnergySkill") or {}]))
    errors = check_panel_flag(raw, where)
    if str(raw.get("review", "")) == "draft":  # 草稿不参与计算，数值对不上的原因写在 note 里，审核时再改；只查结构
        raw = {k: v for k, v in raw.items() if k not in ("value", "from", "check")} | {"check": False}
    if raw.get("cons"):
        talents = sd.get("Talents") or []
        if raw["cons"] > len(talents) or not talents[raw["cons"] - 1].get("Description"):
            return errors + [f"{where} {raw['id']}：没有第 {raw['cons']} 命座的描述"]
        errors += _check_values(raw, [talents[raw["cons"] - 1]["Description"]], where)
    elif raw.get("passive"):
        inh = sd.get("Inherents") or []
        if raw["passive"] > len(inh) or not inh[raw["passive"] - 1].get("Description"):
            return errors + [f"{where} {raw['id']}：没有第 {raw['passive']} 个固有天赋的描述"]
        errors += _check_values(raw, [inh[raw["passive"] - 1]["Description"]], where)
    elif raw.get("text"):
        errors += _check_values(raw, [raw_skills.get(raw["text"], {}).get("Description", "")], where)
    if raw.get("talent"):
        t = raw["talent"]
        s = skills.get(t["kind"])
        if "param" in t:
            if not s or not 1 <= t["param"] <= len(s.params(1)):
                errors.append(f"{where} {raw['id']}：{t['kind']} 没有第 {t['param']} 个参数")
        elif not s or not any(r.label.startswith(t["label"]) for r in s.rows):
            errors.append(f"{where} {raw['id']}：{t['kind']} 的参数表里没有「{t['label']}」")
    return errors


def check_character_table(name: str, table: dict, avatar: dict) -> list[str]:
    skills = parse_skills(avatar)
    errors = []
    for raw in table.get("effects", []):
        errors += check_effect(raw, avatar, f"角色「{name}」", skills)
    for action, spec in (table.get("actions") or {}).items():
        hits = spec.get("hits", []) if isinstance(spec, dict) else spec
        for h in hits:
            if h.get("reaction") and h["reaction"] not in SPECIAL and h["reaction"] != "月反应":
                errors.append(f"角色「{name}」actions.{action}：认不出的 reaction「{h['reaction']}」")
            if "value" in h:  # 固定倍率（固有天赋 / 命座文本里的「65% 攻击力」）：数值要在对应文本里
                src = {k: h[k] for k in ("cons", "passive") if k in h}
                if not src:
                    errors.append(f"角色「{name}」actions.{action}：value 要写 cons 或 passive（倍率出自哪段文本）")
                    continue
                errors += check_effect({"id": f"actions.{action}", **src, "value": h["value"], "stat": "x_",
                                        **({"check": h["check"]} if "check" in h else {})},
                                       avatar, f"角色「{name}」", skills)
                continue
            s = skills.get(h.get("talent", "auto"))
            if not s:
                errors.append(f"角色「{name}」actions.{action}：没有 {h.get('talent', 'auto')} 的参数")
            elif "param" in h:
                if h["param"] > len(s.params(1)):
                    errors.append(f"角色「{name}」actions.{action}：param{h['param']} 超出参数个数")
            elif not any(r.label.startswith(h["label"]) and r.usable() for r in s.rows):
                errors.append(f"角色「{name}」actions.{action}：参数表里没有可用的「{h['label']}」")
            if s and any(x["param"] > len(s.params(1)) for x in h.get("plus", [])):
                errors.append(f"角色「{name}」actions.{action}：plus 的 param 超出参数个数")
    return errors


def check_all(meta: Metadata) -> list[str]:
    return check_weapons(meta) + check_sets(meta) + check_characters(meta)


def snap_loader(root: Path):
    """直接读一份 Snap.Metadata 目录（比如 reference/ 下的只读副本），Avatar 读成 {id: 数据}。"""
    def load(name: str):
        if name == "Avatar":
            return {f.stem: json.loads(f.read_text(encoding="utf-8")) for f in (root / "Avatar").glob("*.json")}
        return json.loads((root / f"{name}.json").read_text(encoding="utf-8"))
    return load


def main() -> None:
    ap = argparse.ArgumentParser(description="效果表数值和元数据文本比对")
    ap.add_argument("--snap", help="Snap.Metadata 的 Genshin/CHS 目录，不传用 data/meta 缓存")
    args = ap.parse_args()
    errors = check_all(Metadata(loader=snap_loader(Path(args.snap))) if args.snap else Metadata())
    for e in errors:
        print(e)
    print(f"效果表校验：{len(errors)} 处不一致")
    raise SystemExit(1 if errors else 0)


if __name__ == "__main__":
    main()
