"""培养方向（data/rules/builds/）的校验。

    uv run python -m teyvat_copilot.rating.check [--snap <Snap.Metadata/Genshin 目录>]

检查：
- 文件能按 BuildTarget 解析，文件名就是 key；status / roles / 天赋 key 合法；
- 角色 key 和中文名在元数据里对得上（有 EN 元数据时按英文名转 GOOD key 比对；旅行者、奇偶按「主角 + 元素」）；
- 套装名、武器名在元数据里，武器类型和角色一致；
- 主词条只用这个部位可能出现的词条，副词条只用副词条，权重和天赋优先级在 0~1；
- 充能、参考线的数值在合理范围；complete 的角色必填字段齐全（套装、沙杯头、副词条权重、来源）；
- 数据来自 BWIKI 的文件，来源标了 CC BY-NC-SA 4.0，文件头写了按 CC BY-NC-SA 4.0 提供；
- 元数据里的每个角色都有文件。
tests/test_rating.py 用完整元数据（reference/ 或 TC_SNAP_DIR）和测试子集各跑一遍。
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import yaml
from pydantic import ValidationError

from ..calc.stats import ELEMENT_KEYS
from ..game.metadata import WEAPON_TYPES, Metadata
from ..game.names import ELEMENTS_EN, PROTAGONISTS, good_key
from .score import SUB_KEYS
from .targets import BUILDS_DIR, ROLES, STATUSES, TALENTS, BuildTarget

DMG = {f"{e}_dmg_" for e in ELEMENT_KEYS.values()}
MAIN_KEYS = {
    "sands": {"hp_", "atk_", "def_", "eleMas", "enerRech_"},
    "goblet": {"hp_", "atk_", "def_", "eleMas"} | DMG,
    "circlet": {"hp_", "atk_", "def_", "eleMas", "critRate_", "critDMG_", "heal_"},
}
BOUNDS = {"critRate_": (0.2, 1.0), "critDMG_": (0.5, 3.5), "enerRech_": (1.0, 3.5), "hp": (10000, 80000),
          "atk": (800, 6000), "def": (800, 5000), "eleMas": (50, 1500)}
BWIKI_LICENSE = "CC BY-NC-SA 4.0"


def snap_loader(root: Path):
    """Snap.Metadata 的 Genshin 目录（下面有 CHS、EN）；"EN/xxx" 读 EN，Avatar 读成 {id: 数据}。"""
    def load(name: str):
        lang = "CHS"
        if name.startswith("EN/"):
            lang, name = name.split("/", 1)
        base = root / lang
        if name == "Avatar":
            return {f.stem: json.loads(f.read_text(encoding="utf-8")) for f in (base / "Avatar").glob("*.json")}
        return json.loads((base / f"{name}.json").read_text(encoding="utf-8"))
    return load


def _en_keys(meta: Metadata) -> dict[str, dict] | None:
    """GOOD key → CHS 角色数据；没有 EN 元数据时返回 None（只按中文名核对）。"""
    try:
        en = meta.localized("EN").avatars()
    except (RuntimeError, KeyError, OSError, TypeError):
        return None
    return {good_key(en[i]["Name"]): a for i, a in meta.avatars().items() if i in en}


def check_target(t: BuildTarget, header: str, meta_names: dict[str, dict], sets: set[str], weapons: dict[str, dict],
                 by_key: dict[str, dict] | None) -> list[str]:
    who = f"{t.key}（{t.name}）"
    errors = []
    proto = next(((b, en) for b in ("Traveler", "Manekina", "Manekin") for en in ELEMENTS_EN
                  if t.key == f"{b}{en}"), None)
    avatar = None
    if proto:
        zh = PROTAGONISTS[proto[0]]
        if t.name != f"{zh}（{ELEMENTS_EN[proto[1]]}）":
            errors.append(f"{who}：主角的名字应该是「{zh}（{ELEMENTS_EN[proto[1]]}）」")
    elif by_key is not None:
        avatar = by_key.get(t.key)
        if not avatar:
            errors.append(f"{who}：元数据里没有这个 GOOD key")
        elif avatar["Name"] != t.name:
            errors.append(f"{who}：元数据里这个 key 的名字是「{avatar['Name']}」")
    else:
        avatar = meta_names.get(t.name)
        if not avatar:
            errors.append(f"{who}：元数据里没有这个角色")
    if t.status not in STATUSES:
        errors.append(f"{who}：status 只能是 {STATUSES}")
    if t.status != "missing" and not t.roles:
        errors.append(f"{who}：缺定位 roles")
    errors += [f"{who}：不认识的定位「{r}」" for r in t.roles if r not in ROLES]
    wtype = WEAPON_TYPES.get(avatar["Weapon"]) if avatar else t.weapon_type
    for i, b in enumerate(t.builds):
        at = f"{who} 第 {i + 1} 套「{b.label}」"
        for opt in b.sets:
            if opt.pieces not in (2, 4) or not opt.sets:
                errors.append(f"{at}：套装搭配要写 pieces 2 或 4 和至少一个套装")
            errors += [f"{at}：元数据里没有套装「{n}」" for n in opt.sets if n not in sets]
        for slot, keys in b.main_stats.items():
            if slot not in MAIN_KEYS:
                errors.append(f"{at}：主词条部位只能是沙 / 杯 / 头，不是 {slot}")
                continue
            errors += [f"{at}：{slot} 不会出现主词条 {k}" for k in keys if k not in MAIN_KEYS[slot]]
        for k, w in b.sub_weights.items():
            if k not in SUB_KEYS:
                errors.append(f"{at}：{k} 不是副词条")
            if not 0 <= w <= 1:
                errors.append(f"{at}：副词条权重 {k}={w} 不在 0~1")
        for k, w in b.talents.items():
            if k not in TALENTS or not 0 <= w <= 1:
                errors.append(f"{at}：天赋优先级 {k}={w} 不对（auto / skill / burst，0~1）")
        for w in b.weapons.best + b.weapons.good:
            if w not in weapons:
                errors.append(f"{at}：元数据里没有武器「{w}」")
            elif wtype and WEAPON_TYPES.get(weapons[w]["WeaponType"]) != wtype:
                errors.append(f"{at}：武器「{w}」不是{wtype}")
        if t.status == "complete":
            if not b.sets and i == 0:
                errors.append(f"{at}：缺推荐套装")
            if set(b.main_stats) != set(MAIN_KEYS) and i == 0:
                errors.append(f"{at}：沙 / 杯 / 头主词条不全")
            if not b.sub_weights:
                errors.append(f"{at}：缺副词条权重")
    for k, r in [*t.reference.items(), *([("enerRech_", t.er)] if t.er else [])]:
        lo, hi = BOUNDS.get(k, (None, None))
        if lo is None:
            errors.append(f"{who}：参考线不认识 {k}")
        elif not (lo <= r.min <= r.median <= r.max <= hi):
            errors.append(f"{who}：{k} 的参考值 {r} 不在 {lo}~{hi} 或大小顺序不对")
    if t.status != "missing" and not t.sources:
        errors.append(f"{who}：缺来源 sources")
    bwiki = [s for s in t.sources if "BWIKI" in s.name]
    errors += [f"{who}：来源「{s.name}」应标 {BWIKI_LICENSE}" for s in bwiki if s.license != BWIKI_LICENSE]
    if bwiki and BWIKI_LICENSE not in header:
        errors.append(f"{who}：数据来自 BWIKI，文件头要写明按 {BWIKI_LICENSE} 提供")
    return errors


def check_all(meta: Metadata, builds_dir: Path = BUILDS_DIR) -> list[str]:
    sets = {s["Name"] for s in meta.load("ReliquarySet")}
    weapons = {w["Name"]: w for w in meta.load("Weapon")}
    names = meta.avatar_by_name()
    by_key = _en_keys(meta)
    errors, seen = [], set()
    for f in sorted(builds_dir.glob("*.yaml")):
        if f.stem.startswith("_"):
            continue
        text = f.read_text(encoding="utf-8")
        try:
            t = BuildTarget.model_validate(yaml.safe_load(text))
        except ValidationError as e:
            errors.append(f"{f.name}：字段不对：{e}")
            continue
        if t.key != f.stem:
            errors.append(f"{f.name}：key 是 {t.key}，和文件名不一致")
        header = "".join(line for line in text.splitlines(keepends=True) if line.startswith("#"))
        errors += check_target(t, header, names, sets, weapons, by_key)
        seen.add(t.name)
    errors += [f"元数据里的角色「{n}」没有培养方向文件" for n in names if n not in seen]
    return errors


def main() -> None:
    ap = argparse.ArgumentParser(description="培养方向（data/rules/builds/）校验")
    ap.add_argument("--snap", help="Snap.Metadata 的 Genshin 目录（下面有 CHS、EN），不传用随包快照 game/bundled/")
    args = ap.parse_args()
    errors = check_all(Metadata(loader=snap_loader(Path(args.snap))) if args.snap else Metadata())
    for e in errors:
        print(e)
    print(f"{len(errors)} 处问题" if errors else "全部通过")
    raise SystemExit(1 if errors else 0)


if __name__ == "__main__":
    main()
