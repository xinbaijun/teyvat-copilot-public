"""圣遗物评分和角色养成评分（docs/BUILD_TARGETS.md 第 3、4 节）。口径都在 data/rules/rating.yaml。

单件圣遗物对某个角色：
    分数 = 副词条分 + 套装分 − 主词条扣分（0~100），副词条分 = sub_points × 有效词条 ÷ 理论上限；
    有效词条直接用 optimize/score.roll_value 的加权 Roll Value（权重来自培养方向，小词条按 with_flats 折算），
    所以和配装推荐里「有效词条 x」是同一个口径。角色有几套配装时取分数最高的那套。
角色养成：等级、天赋、武器、套装、主词条、副词条、充能各算 0~1，按权重加总成 0~100；命座只展示。

这里的分数是「离培养方向的毕业还差多少」，和 advisor/profile.py 的练度分（formula_strength：代表伤害相对标杆）
是两回事：练度分回答「现在打多少伤害」，养成评分回答「按攻略的方向练到了几成」。两者共用面板（calc/）和有效词条。
"""

from __future__ import annotations

from collections import Counter

from pydantic import BaseModel, Field

from ..game.metadata import Metadata
from ..game.names import GOOD_STATS
from ..models import Artifact, Character, Weapon
from ..optimize.score import roll_value, with_flats
from .targets import SLOTS, Build, BuildTarget, rating_config

SUB_KEYS = ("hp", "atk", "def", "hp_", "atk_", "def_", "eleMas", "enerRech_", "critRate_", "critDMG_")
SLOT_ZH = {"flower": "生之花", "plume": "死之羽", "sands": "时之沙", "goblet": "空之杯", "circlet": "理之冠"}
TALENT_ZH = {"auto": "普通攻击", "skill": "元素战技", "burst": "元素爆发"}


def stat_zh(key: str) -> str:
    return GOOD_STATS.get(key, key)


def tier_of(score: float | None, tiers: list) -> str:
    if score is None:
        return "数据不全"
    return next((name for lo, name in tiers if score >= lo), tiers[-1][1])


class ArtifactScore(BaseModel):
    """一件圣遗物对一个角色的评分。"""

    character: str  # 中文名
    key: str  # 角色 GOOD key
    score: float  # 0~100
    tier: str  # 毕业 / 优秀 / 可用 / 狗粮
    build: str = ""  # 按哪套配装算的
    effective: float = 0.0  # 有效词条（加权，满档次数）
    ceiling: float = 0.0  # 理论上限
    main_ok: bool | None = None  # 主词条是否推荐；花、羽是 None
    set_ok: bool = False  # 套装是否推荐
    notes: list[str] = Field(default_factory=list)


def effective_ceiling(weights: dict[str, float], main: str) -> float:
    """理论上限：9 次都满档、5 次升级都进权重最高的词条（副词条不能和主词条相同）。"""
    ws = sorted((weights.get(k, 0.0) for k in SUB_KEYS if k != main), reverse=True)[:4]
    ws += [0.0] * (4 - len(ws))
    return 6 * ws[0] + ws[1] + ws[2] + ws[3]


def set_names_in(build: Build) -> list[str]:
    return [n for opt in build.sets for n in opt.sets]


TALENT_DMG = {"normal_dmg_": "auto", "charged_dmg_": "auto", "plunging_dmg_": "auto", "skill_dmg_": "skill",
              "burst_dmg_": "burst"}


def useful_two_piece(set_name: str, build: Build) -> bool:
    """2 件套效果（effects/sets.yaml）对这套配装有没有用，口径见 rating.yaml 的 sets_score。"""
    from ..calc.effects import load_rules

    mains = set(build.main_stats.get("goblet", [])) | set(build.main_stats.get("circlet", []))
    for k in load_rules("effects/sets.yaml")["sets"].get(set_name, {}):
        if build.sub_weights.get(k, 0.0) >= 0.5 or k in mains or build.talents.get(TALENT_DMG.get(k, ""), 0) >= 0.6:
            return True
    return False


def score_piece(meta: Metadata, art: Artifact, target: BuildTarget, build: Build, set_name: str) -> ArtifactScore:
    """一件圣遗物按某一套配装的评分。set_name 是套装中文名（培养方向按中文名写）。"""
    cfg = rating_config()["artifact"]
    weights = with_flats(meta, build.sub_weights, discount=cfg["flat_discount"])
    eff = roll_value(meta, art, weights)[0]
    ceil = effective_ceiling(weights, art.mainStatKey)
    sub_pts = cfg["sub_points"] * min(1.0, eff / ceil) if ceil else 0.0
    set_ok = set_name in set_names_in(build)
    notes = []
    main_ok, penalty = None, 0.0
    if art.slotKey in SLOTS:
        wanted = build.main_stats.get(art.slotKey, [])
        main_ok = not wanted or art.mainStatKey in wanted
        if not main_ok:
            useful = weights.get(art.mainStatKey, 0.0) >= 0.5
            penalty = cfg["main_penalty_partial"] if useful else cfg["main_penalty"]
            notes.append(f"主词条{stat_zh(art.mainStatKey)}不在推荐里（推荐 {' / '.join(map(stat_zh, wanted))}）")
    if art.level < 20:
        notes.append(f"还没满级（+{art.level}），分数会随强化变化")
    score = max(0.0, min(100.0, sub_pts + (cfg["set_points"] if set_ok else 0) - penalty))
    return ArtifactScore(character=target.name, key=target.key, score=round(score, 1),
                         tier=tier_of(score, cfg["tiers"]), build=build.label, effective=round(eff, 2),
                         ceiling=round(ceil, 2), main_ok=main_ok, set_ok=set_ok, notes=notes)


def score_artifact(meta: Metadata, art: Artifact, target: BuildTarget, set_name: str) -> ArtifactScore | None:
    """对一个角色的评分：各套配装里取最高。数据不全的角色返回 None。"""
    if target.status == "missing" or not target.builds:
        return None
    return max((score_piece(meta, art, target, b, set_name) for b in target.builds), key=lambda s: s.score)


def best_for(meta: Metadata, art: Artifact, targets: list[BuildTarget], set_name: str,
             n: int | None = None) -> list[ArtifactScore]:
    """这件对哪些角色最好（分数从高到低，前 n 个）。"""
    scores = [s for t in targets if (s := score_artifact(meta, art, t, set_name))]
    scores.sort(key=lambda s: (-s.score, s.character))
    return scores[:n] if n else scores


# ---------- 角色养成评分 ----------

class ScoreItem(BaseModel):
    key: str  # level / talents / weapon / sets / main_stats / substats / er / constellation
    label: str
    score: float | None  # 0~1；None = 不计分（没有数据，或命座）
    weight: float  # 这一项的权重（满分）
    points: float = 0.0  # 折算到 0~100 总分里的分
    detail: str = ""  # 现在的状态
    gaps: list[str] = Field(default_factory=list)  # 还差什么


class CharacterRating(BaseModel):
    character: str  # 中文名
    key: str  # GOOD key
    total: float | None  # 0~100；数据不全时 None
    tier: str
    build: str = ""  # 按哪套配装算的
    roles: list[str] = Field(default_factory=list)
    status: str = "complete"
    status_note: str = ""
    items: list[ScoreItem] = Field(default_factory=list)
    pieces: dict[str, ArtifactScore] = Field(default_factory=dict)  # 部位 → 身上这件的评分
    game_version: str = ""
    sources: list[str] = Field(default_factory=list)  # 「原神 BWIKI「胡桃/攻略」（CC BY-NC-SA 4.0）」这样的说明


def _talents(char: Character, build: Build, cfg: dict) -> ScoreItem:
    levels = {"auto": char.talent.auto, "skill": char.talent.skill, "burst": char.talent.burst}
    ws = {k: w for k, w in build.talents.items() if w > 0}
    order = "＞".join(TALENT_ZH[k] for k in sorted(ws, key=lambda k: -ws[k]))
    detail = "/".join(str(levels[k]) for k in ("auto", "skill", "burst"))
    if not ws:
        return ScoreItem(key="talents", label="天赋", score=None, weight=0, detail=f"{detail}（攻略：天赋不用升级，不计分）")
    got, gaps = 0.0, []
    for k, w in ws.items():
        goal = cfg["talent_target"] if w >= 0.6 else cfg["talent_target_low"]
        got += w * min(1.0, (levels[k] - 1) / (goal - 1))
        if levels[k] < goal:
            gaps.append(f"{TALENT_ZH[k]} {levels[k]} → {goal}")
    return ScoreItem(key="talents", label="天赋", score=got / sum(ws.values()), weight=0,
                     detail=f"{detail}（优先 {order}）", gaps=gaps)


def _weapon(weapon: Weapon | None, wname: str, rarity: int, wtype_ok: bool, build: Build, cfg: dict) -> ScoreItem:
    parts, rec = cfg["weapon_parts"], cfg["weapon_recommend"]
    best, good = build.weapons.best, build.weapons.good
    if not weapon:
        return ScoreItem(key="weapon", label="武器", score=0.0, weight=0, detail="没有武器",
                         gaps=[f"装备推荐武器：{' / '.join((best + good)[:3])}" if best or good else "装备一把武器"])
    kind = "best" if wname in best else "good" if wname in good else "other"
    r = rec[kind] if wtype_ok else 0.0
    lv = min(weapon.level, 90) / 90
    ref = 1.0 if rarity >= 5 else (weapon.refinement - 1) / 4
    gaps = []
    if kind != "best" and (best or good):
        gaps.append(f"推荐武器：{' / '.join(best[:3]) or ' / '.join(good[:3])}"
                    + ("（现在是可选武器）" if kind == "good" else ""))
    if weapon.level < 90:
        gaps.append(f"武器等级 {weapon.level} → 90")
    if rarity < 5 and weapon.refinement < 5:
        gaps.append(f"精炼 {weapon.refinement} → 5")
    label = {"best": "毕业武器", "good": "可选武器", "other": "非推荐武器"}[kind]
    return ScoreItem(key="weapon", label="武器", score=parts["recommend"] * r + parts["level"] * lv + parts["refine"] * ref,
                     weight=0, detail=f"{wname} Lv.{weapon.level} 精{weapon.refinement}（{label}）", gaps=gaps)


def _sets(counts: Counter, build: Build, cfg: dict) -> ScoreItem:
    sc = cfg["sets_score"]
    have = "、".join(f"{n}×{c}" for n, c in counts.most_common()) or "没有圣遗物"
    if not build.sets:
        return ScoreItem(key="sets", label="套装", score=None, weight=0, detail=f"{have}（培养方向里没有推荐套装）")
    best, which = 0.0, ""
    for i, opt in enumerate(build.sets):
        if opt.pieces == 4:
            ok = any(counts.get(n, 0) >= 4 for n in opt.sets)
            s = sc["first"] if i == 0 else sc["other"]
        else:
            ok = sum(counts.get(n, 0) >= 2 for n in opt.sets) >= min(2, len(opt.sets))
            s = sc["first"] if i == 0 else sc["two_two"]
        if ok and s > best:
            best, which = s, ("、".join(opt.sets) if opt.pieces == 2 else opt.sets[0])
    names = set(set_names_in(build))
    if not best and any(counts.get(n, 0) >= 2 for n in names):
        best = sc["partial"]
    if not best:  # 都不是推荐套装：看 2 件套效果对这个角色有没有用
        useful = [n for n, c in counts.items() if c >= 2 and useful_two_piece(n, build)]
        best = sc["useful_two_two"] if len(useful) >= 2 else sc["useful_one"] if useful else 0.0
        which = "、".join(useful) + "（2 件套有用，但不是推荐套装）" if useful else ""
    first = build.sets[0]
    want = f"{first.sets[0]} 4 件" if first.pieces == 4 else f"{'、'.join(first.sets)} 任选两个 2 件套"
    gaps = [] if best >= sc["first"] else [f"首选 {want}" + (f"（现在 {first.sets[0]} {counts.get(first.sets[0], 0)} 件）"
                                                            if first.pieces == 4 else "")]
    return ScoreItem(key="sets", label="套装", score=best, weight=0,
                     detail=have + (f"（符合推荐：{which}）" if which else ""), gaps=gaps)


def _mains(arts: dict[str, Artifact], build: Build) -> ScoreItem:
    got, gaps, now = 0.0, [], []
    for slot in SLOTS:
        a = arts.get(slot)
        wanted = build.main_stats.get(slot, [])
        if not a:
            gaps.append(f"{SLOT_ZH[slot]}：没有装备（推荐 {' / '.join(map(stat_zh, wanted))}）")
            continue
        now.append(stat_zh(a.mainStatKey))
        if not wanted or a.mainStatKey in wanted:
            got += 1
        else:
            gaps.append(f"{SLOT_ZH[slot]}：现在{stat_zh(a.mainStatKey)}，推荐 {' / '.join(map(stat_zh, wanted))}")
    return ScoreItem(key="main_stats", label="主词条", score=got / len(SLOTS), weight=0, detail=" / ".join(now) or "—",
                     gaps=gaps)


def _subs(pieces: dict[str, ArtifactScore], target: BuildTarget, panel: dict[str, float], cfg: dict) -> ScoreItem:
    ratios = [min(1.0, p.effective / p.ceiling) if p.ceiling else 0.0 for p in pieces.values()]
    avg = sum(ratios) / 5  # 缺的部位算 0
    total = sum(p.effective for p in pieces.values())
    gaps = []
    weak = sorted(pieces.items(), key=lambda kv: kv[1].effective / kv[1].ceiling if kv[1].ceiling else 0)
    for slot, p in weak[:2]:
        if p.ceiling and p.effective / p.ceiling < cfg["substat_graduate"]:
            gaps.append(f"{SLOT_ZH[slot]}有效词条 {p.effective:g}（毕业线约 {cfg['substat_graduate'] * p.ceiling:.1f}）")
    for k, r in target.reference.items():  # BWIKI 阵容搭配表的属性参考线
        now = panel.get(k)
        if now is not None and now < r.median * 0.97:
            gaps.append(f"{stat_zh(k)} {_fmt(k, now)}，参考 {_fmt(k, r.median)}（BWIKI 阵容搭配 {r.n} 条中位数）")
    return ScoreItem(key="substats", label="副词条", score=min(1.0, avg / cfg["substat_graduate"]), weight=0,
                     detail=f"五件有效词条共 {total:.1f}，平均达到理论上限的 {avg:.0%}", gaps=gaps)


def _fmt(key: str, v: float) -> str:
    return f"{v * 100:.0f}%" if key.endswith("_") else f"{v:,.0f}"


def _er(target: BuildTarget, panel: dict[str, float]) -> ScoreItem:
    if not target.er:
        return ScoreItem(key="er", label="充能", score=None, weight=0, detail="没查到充能要求，不计分")
    now = panel.get("enerRech_", 1.0)
    goal = target.er.median
    s = 1.0 if goal <= 1 else max(0.0, min(1.0, (now - 1) / (goal - 1)))
    rng = f"{target.er.min * 100:.0f}%~{target.er.max * 100:.0f}%"
    gaps = [(f"充能 {now * 100:.0f}% → {goal * 100:.0f}%（BWIKI 阵容搭配 {target.er.n} 条的中位数，范围 {rng}，"
            "看队伍和武器）")] if s < 1 else []
    return ScoreItem(key="er", label="充能", score=s, weight=0, detail=f"{now * 100:.0f}%（参考 {goal * 100:.0f}%）",
                     gaps=gaps)


def source_lines(target: BuildTarget) -> list[str]:
    return [f"{s.name}（{s.license}）" if s.license else s.name for s in target.sources]


def rate_character(meta: Metadata, target: BuildTarget, char: Character, weapon: Weapon | None,
                   arts: list[Artifact], set_names: dict[str, str], panel: dict[str, float] | None = None,
                   weapon_meta: dict | None = None, weapon_type: str = "") -> CharacterRating:
    """一个角色的养成评分。set_names：setKey → 套装中文名；weapon_meta：Snap.Metadata 的武器（取中文名、星级、类型）；
    panel：calc 算出的面板（GOOD key，百分比是小数），没有时充能按 100%、参考线不比较。"""
    cfg = rating_config()["character"]
    base = CharacterRating(character=target.name, key=target.key, total=None, tier="数据不全", roles=target.roles,
                           status=target.status, status_note=target.status_note, game_version=target.game_version,
                           sources=source_lines(target))
    if target.status == "missing" or not target.builds:
        base.items = [ScoreItem(key="constellation", label="命座", score=None, weight=0,
                                detail=f"{char.constellation} 命（只展示，不计分）")]
        return base
    panel = panel or {}
    by_slot = {a.slotKey: a for a in arts}
    counts = Counter(set_names.get(a.setKey, a.setKey) for a in arts)
    wname = (weapon_meta or {}).get("Name", weapon.key if weapon else "")
    rarity = (weapon_meta or {}).get("RankLevel", 4)
    from ..game.metadata import WEAPON_TYPES

    wtype_ok = not weapon_meta or not weapon_type or WEAPON_TYPES.get(weapon_meta.get("WeaponType")) in (None, weapon_type)
    results = []
    for build in target.builds:
        pieces = {a.slotKey: score_piece(meta, a, target, build, set_names.get(a.setKey, a.setKey)) for a in arts}
        items = [
            ScoreItem(key="level", label="等级", score=min(char.level, 90) / 90, weight=0, detail=f"Lv.{char.level}",
                      gaps=[f"等级 {char.level} → 90"] if char.level < 90 else []),
            _talents(char, build, cfg),
            _weapon(weapon, wname, rarity, wtype_ok, build, cfg),
            _sets(counts, build, cfg),
            _mains(by_slot, build),
            _subs(pieces, target, panel, cfg),
            _er(target, panel),
        ]
        weights = cfg["weights"]
        used = sum(weights[i.key] for i in items if i.score is not None)
        for i in items:
            i.weight = weights[i.key]
            i.points = round(100 * i.score * i.weight / used, 1) if i.score is not None and used else 0.0
            i.score = round(i.score, 3) if i.score is not None else None
        total = round(sum(i.points for i in items), 1)
        results.append((total, build, items, pieces))
    # 默认按首选配装算；别的配装明显更贴合现在的练法（高出 build_switch 分）才换
    best = max(results, key=lambda r: r[0])
    total, build, items, pieces = best if best[0] >= results[0][0] + cfg["build_switch"] else results[0]
    items.append(ScoreItem(key="constellation", label="命座", score=None, weight=0,
                           detail=f"{char.constellation} 命（只展示，不计分）"))
    base.total, base.tier, base.build = total, tier_of(total, cfg["tiers"]), build.label
    base.items, base.pieces = items, {s: pieces[s] for s in ("flower", "plume", *SLOTS) if s in pieces}
    return base

