"""圣遗物评分和角色养成评分（网页「角色与配装」「背包」、tc characters / tc artifacts）。只读本地数据。

评分本身在 rating/score.py，培养方向在 data/rules/builds/，口径在 data/rules/rating.yaml，说明见 docs/BUILD_TARGETS.md。
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from ..account.store import GameProfile
from ..models import Artifact, Inventory
from ..rating.score import ArtifactScore, CharacterRating, best_for, rate_character, score_artifact
from ..rating.targets import BuildTarget, find_target, load_targets, rating_config
from . import ServiceError

DOC = "docs/BUILD_TARGETS.md"


class RatingCriteria(BaseModel):
    """评分口径和来源，页面上「评分标准」弹层用。"""

    artifact_tiers: list[tuple[float, str]]
    character_tiers: list[tuple[float, str]]
    character_weights: dict[str, float]
    sources: list[str] = Field(default_factory=lambda: [
        "副词条权重：胡桃工具箱 Snap.Metadata ReliquaryAffixWeight（MIT，28 个角色）",
        ("套装、主词条、副词条优先级、武器、天赋顺序、充能和属性参考线：原神 BWIKI 角色攻略（CC BY-NC-SA 4.0，"
        "署名：原神 BWIKI 贡献者；本项目只提取事实性信息，数据文件按 CC BY-NC-SA 4.0 提供）"),
        "分档阈值和各项权重：本项目约定（data/rules/rating.yaml）",
    ])
    doc: str = DOC


def criteria() -> RatingCriteria:
    cfg = rating_config()
    return RatingCriteria(artifact_tiers=[tuple(t) for t in cfg["artifact"]["tiers"]],
                          character_tiers=[tuple(t) for t in cfg["character"]["tiers"]],
                          character_weights=cfg["character"]["weights"])


def names_for(meta):
    from ..game.names import Names

    try:
        return Names.load(meta)
    except (RuntimeError, KeyError):
        return Names()


def _target(key: str, name: str) -> BuildTarget | None:
    return find_target(key) or find_target(name)


def rate_inventory(inv: Inventory, meta, profiles: dict | None = None, names=None) -> dict[str, CharacterRating]:
    """库存里每个角色的养成评分：展示名（中文）→ 评分。profiles 是 build_profiles 的结果（取 formula 面板）；
    没有培养方向的角色跳过。"""
    from ..game.metadata import WEAPON_TYPES
    from ..game.names import location_key

    names = names or names_for(meta)
    try:
        weapons = {w["Name"]: w for w in meta.load("Weapon")}
        avatars = meta.avatar_by_name()
    except (RuntimeError, KeyError):  # 简化元数据：武器星级、类型按未知处理
        weapons, avatars = {}, {}
    set_names = {a.setKey: names.to_display(a.setKey) for a in inv.artifacts}
    out = {}
    for c in inv.characters:
        name = names.to_display(c.key)
        target = _target(names.key(c.key, "character"), name)
        if not target:
            continue
        locs = {c.key, name, location_key(c.key)}
        w = next((w for w in inv.weapons if w.location in locs), None)
        arts = [a for a in inv.artifacts if a.location in locs]
        p = (profiles or {}).get(name)
        wtype = WEAPON_TYPES.get(avatars[name]["Weapon"], "") if name in avatars else target.weapon_type
        out[name] = rate_character(meta, target, c, w, arts, set_names, p.panel if p else None,
                                   w and weapons.get(names.to_display(w.key)), wtype)
    return out


def load_backpack(profile: GameProfile) -> Inventory:
    """同网页「背包」：按 service.sync.backpack_file 的优先级读（下标和 GET /api/inventory 一致）。"""
    from .sync import load_backpack

    return load_backpack(profile)


def character_ratings(profile: GameProfile, meta=None) -> tuple[dict[str, CharacterRating], list[str]]:
    """账号里全部角色的养成评分（含 formula 面板）和警告。"""
    from ..advisor.profile import build_profiles
    from ..game.metadata import Metadata

    meta = meta or Metadata()
    inv = load_backpack(profile)
    names = names_for(meta)
    profiles, warnings = build_profiles(inv, meta, engine="formula", names=names)
    return rate_inventory(inv, meta, profiles, names), warnings


def character_rating(profile: GameProfile, name: str, meta=None) -> CharacterRating | None:
    return character_ratings(profile, meta)[0].get(name)


# ---------- 背包 ----------

class ArtifactRating(BaseModel):
    index: int  # 在 GET /api/inventory 的 artifacts 里的下标
    owner: str = ""  # 装备者中文名，空 = 背包闲置
    owner_score: ArtifactScore | None = None  # 对当前装备者的评分
    best: list[ArtifactScore] = Field(default_factory=list)  # 最适合的几个角色


class ArtifactRatings(BaseModel):
    artifacts: list[ArtifactRating]
    scope: str  # owned：只在账号已有的角色里找；all：全部有培养方向的角色
    criteria: RatingCriteria
    warnings: list[str] = Field(default_factory=list)


class ArtifactAllRatings(BaseModel):
    index: int
    artifact: Artifact
    owner: str = ""
    scores: list[ArtifactScore]  # 分数从高到低
    scope: str
    criteria: RatingCriteria


def _scope_targets(inv: Inventory, names, scope: str) -> list[BuildTarget]:
    if scope == "all":
        return [t for t in load_targets().values() if t.status != "missing"]
    out, seen = [], set()
    for c in inv.characters:
        t = _target(names.key(c.key, "character"), names.to_display(c.key))
        if t and t.status != "missing" and t.key not in seen:
            seen.add(t.key)
            out.append(t)
    return out


def _owner_target(inv: Inventory, names, location: str) -> tuple[str, BuildTarget | None]:
    """装备者：GOOD 的 location 是角色 key（主角是 Traveler），找到库存里对应的角色。"""
    from ..game.names import location_key

    if not location:
        return "", None
    c = next((c for c in inv.characters if location in (c.key, location_key(c.key), names.to_display(c.key))), None)
    key = c.key if c else location
    name = names.to_display(key)
    return name, _target(names.key(key, "character"), name)


def rate_artifacts(inv: Inventory, meta, scope: str = "owned", names=None) -> ArtifactRatings:
    names = names or names_for(meta)
    n = rating_config()["artifact"]["best_for"]
    targets = _scope_targets(inv, names, scope)
    rows, warnings = [], []
    if not targets:
        warnings.append("没有可评分的角色（先同步角色，或者用 scope=all 看全部角色）")
    for i, a in enumerate(inv.artifacts):
        set_name = names.to_display(a.setKey)
        owner, t = _owner_target(inv, names, a.location)
        rows.append(ArtifactRating(index=i, owner=owner, owner_score=t and score_artifact(meta, a, t, set_name),
                                   best=best_for(meta, a, targets, set_name, n)))
    return ArtifactRatings(artifacts=rows, scope=scope, criteria=criteria(), warnings=warnings)


def artifact_ratings(profile: GameProfile, meta=None, scope: str = "owned") -> ArtifactRatings:
    from ..game.metadata import Metadata

    return rate_artifacts(load_backpack(profile), meta or Metadata(), scope)


def artifact_all(profile: GameProfile, index: int, meta=None, scope: str = "owned") -> ArtifactAllRatings:
    """某件圣遗物对所有角色的评分。"""
    from ..game.metadata import Metadata

    meta = meta or Metadata()
    inv = load_backpack(profile)
    if not 0 <= index < len(inv.artifacts):
        raise ServiceError("invalid_input", f"没有第 {index} 件圣遗物（共 {len(inv.artifacts)} 件）")
    names = names_for(meta)
    a = inv.artifacts[index]
    owner, _ = _owner_target(inv, names, a.location)
    return ArtifactAllRatings(index=index, artifact=a, owner=owner, scope=scope, criteria=criteria(),
                              scores=best_for(meta, a, _scope_targets(inv, names, scope), names.to_display(a.setKey)))


def ranked_for(inv: Inventory, meta, character: str, names=None, slot: str = "") -> tuple[BuildTarget, list]:
    """tc artifacts --best-for：库存里所有圣遗物对某个角色的评分，从高到低 [(下标, 圣遗物, 评分)]。"""
    names = names or names_for(meta)
    t = _target(names.key(character, "character"), character)
    if not t:
        raise ServiceError("invalid_input", f"没有「{character}」的培养方向")
    if t.status == "missing":
        raise ServiceError("no_data", f"{t.name}的培养方向数据不全，不评分：{t.status_note}")
    rows = [(i, a, score_artifact(meta, a, t, names.to_display(a.setKey))) for i, a in enumerate(inv.artifacts)
            if not slot or a.slotKey == slot]
    rows.sort(key=lambda r: -r[2].score)
    return t, rows
