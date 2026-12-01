"""多账号的本地存储：一个人可以有多个米游社账号，一个米游社账号下可以绑多个原神 UID（官服、B 服）。

布局（都在数据目录下：源码运行时是 data/，已在 .gitignore 里；打包后在用户目录，见 paths.py）：

    device.json                     这台电脑的设备 id，所有账号共用（account/device.py）
    accounts/current.json           当前账号：{"aid": …, "uid": …}，不含凭证
    accounts/<aid>/account.json     米游社凭证（stoken），权限 600
    accounts/<aid>/device.json      旧账号设备 id 不同于全局设备时的专用指纹缓存（权限 600）
    accounts/<aid>/challenge.json   战绩接口人机验证的 challenge 和有效期统计（只有时间），权限 600，按米游社账号缓存
    accounts/<aid>/<uid>/           按 UID 的数据：
        role.json                     服务器、昵称、冒险等阶、备注名、世界等级设置、最近同步时间（不含凭证）
        mihoyo.good.json、inventory.good.json、inventory.merged.good.json
        mihoyo.extra.json             角色同步时 GOOD 放不下的：突破次数来源、好感、米游社面板
        gacha_<uid>.uigf.json         文件名带 UID：单独拷出去导入胡桃时也认得出是谁的
        advice/                       配队、养成、抽卡建议
        records/                      战绩：每期一个 abyss_<期数>.json 等，加最新的 index.json（account/records.py）
        note.json                     最近一次拉到的实时便笺原始数据和拉取时间（account/note.py）
        ledger.json                   最近一次拉到的旅行者札记（近 3 个月原石、摩拉，account/ledger.py）
    accounts/local/<uid>/           没登录米游社、只用 --url / --game-dir 拉过抽卡记录的 UID

旧版本只有一个账号，全部放在 data/account/；第一次运行时由 AccountStore.migrate 搬到上面的布局。
"""

from __future__ import annotations

import json
import shutil
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime
from pathlib import Path

from ..paths import data_dir
from .device import Device
from .passport import Account

LOCAL = "local"  # 没有米游社账号时的占位 aid（米游社 aid 是纯数字，不会重名）
LEGACY_UID_FILES = ("mihoyo.good.json", "inventory.good.json", "inventory.merged.good.json")


class AccountError(RuntimeError):
    pass


@dataclass
class GameProfile:
    """一个米游社账号下的一个原神 UID，按 UID 存的数据都从这里拿路径。

    uid 为空表示米游社账号已登录、但还没选到原神角色（比如登录后拉角色失败），只能跑 tc doctor / tc login。
    和 advisor/profile.py 的 Profile（角色练度摘要）无关。
    """

    accounts_dir: Path = field(repr=False)
    aid: str
    uid: str = ""
    region: str = ""
    region_name: str = ""
    nickname: str = ""
    level: int = 0
    remark: str = ""  # 备注名，tc account rename
    synced_at: str = ""  # 最近一次 tc sync
    gacha_at: str = ""  # 最近一次 tc gacha-fetch
    world_level: int = 0  # 用户在设置里指定的世界等级；0 表示按冒险等阶自动取（cultivation/world.py）

    @property
    def account_dir(self) -> Path:
        return self.accounts_dir / self.aid

    @property
    def account_file(self) -> Path:
        return self.account_dir / "account.json"

    @property
    def challenge_file(self) -> Path:
        return self.account_dir / "challenge.json"

    @property
    def dir(self) -> Path:
        if not self.uid:
            raise AccountError(f"米游社账号 {self.aid} 还没有选择原神 UID：运行 tc doctor 或重新 tc login")
        return self.account_dir / self.uid

    @property
    def role_file(self) -> Path:
        return self.dir / "role.json"

    @property
    def mihoyo_file(self) -> Path:
        return self.dir / "mihoyo.good.json"

    @property
    def mihoyo_extra_file(self) -> Path:
        """角色同步时 GOOD 放不下的数据：突破次数来源、好感、米游社算好的面板（service/sync.py 的 SyncExtra）。"""
        return self.dir / "mihoyo.extra.json"

    @property
    def scanned_file(self) -> Path:
        return self.dir / "inventory.good.json"

    @property
    def merged_file(self) -> Path:
        return self.dir / "inventory.merged.good.json"

    @property
    def gacha_file(self) -> Path:
        return self.dir / f"gacha_{self.uid}.uigf.json"

    @property
    def advice_dir(self) -> Path:
        return self.dir / "advice"

    @property
    def records_dir(self) -> Path:
        return self.dir / "records"

    @property
    def note_file(self) -> Path:
        return self.dir / "note.json"

    @property
    def ledger_file(self) -> Path:
        """旅行者札记缓存（account/ledger.py），抽卡计算器按它推算收入。"""
        return self.dir / "ledger.json"

    @property
    def side_icon_file(self) -> Path:
        """派遣头像 → 角色名（角色同步时记下，见 account/mihoyo.save_side_icons）。"""
        return self.dir / "side_icons.json"

    @property
    def key(self) -> tuple[str, str]:
        return self.aid, self.uid

    def label(self) -> str:
        if not self.uid:
            return f"米游社账号 {self.aid}（未选 UID）"
        name = self.remark or self.nickname
        return f"{name}（UID {self.uid}）" if name else f"UID {self.uid}"

    def account(self) -> Account:
        """米游社凭证，game_uid / region / nickname 换成这个 UID 的。"""
        if self.aid == LOCAL:
            raise AccountError(f"UID {self.uid} 只导入过抽卡记录，没有关联米游社账号：先运行 tc login")
        acc = Account.load(self.account_file)
        acc.game_uid, acc.region, acc.nickname = self.uid, self.region, self.nickname
        return acc

    def save(self) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        data = {k: v for k, v in asdict(self).items() if k not in ("accounts_dir", "aid")}
        self.role_file.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def touch(self, what: str) -> None:
        """记下同步时间：what 是 synced_at 或 gacha_at。"""
        setattr(self, what, datetime.now().strftime("%Y-%m-%d %H:%M"))
        self.save()


class AccountStore:
    def __init__(self, root: Path | None = None):
        self.root = root = data_dir() if root is None else root
        self.accounts_dir = root / "accounts"
        self.current_file = self.accounts_dir / "current.json"
        self.device_file = root / "device.json"
        self.legacy_dir = root / "account"

    def device(self, *, register: bool = False) -> Device:
        dev = Device.load(self.device_file)
        if register:
            dev.ensure_fingerprint(self.device_file)
        return dev

    def prepare_account(self, account: Account) -> Account:
        """仅在线操作调用：补齐旧账号并刷新指纹，保留原设备 id 及 UID 数据。"""
        dev = self.device()
        path = self.device_file
        if account.device_id and account.device_id != dev.device_id:
            # 迁移/导入的账号可能属于另一个本地设备，不能借用全局设备的指纹。
            path = self.accounts_dir / account.aid / "device.json"
            dev = Device.load(path) if path.exists() else Device(device_id=account.device_id)
            if dev.device_id != account.device_id:
                dev = Device(device_id=account.device_id)
        if not dev.device_fp and account.device_fp and account.device_id == dev.device_id:
            dev.device_fp = account.device_fp
        dev.ensure_fingerprint(path)
        account.device_id, account.device_fp = dev.device_id, dev.device_fp
        self.save_account(account)
        return account

    # ---------- 查询 ----------

    def _load(self, aid: str, uid: str) -> GameProfile:
        p = GameProfile(self.accounts_dir, aid, uid)
        try:
            data = json.loads(p.role_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return p
        names = {f.name for f in fields(GameProfile)} - {"accounts_dir", "aid", "uid"}
        return GameProfile(self.accounts_dir, aid, uid, **{k: v for k, v in data.items() if k in names})

    def profiles(self) -> list[GameProfile]:
        """所有米游社账号下的所有 UID。登录了但还没有 UID 的米游社账号也列出来（uid 为空）。"""
        if not self.accounts_dir.is_dir():
            return []
        out = []
        for d in sorted(p for p in self.accounts_dir.iterdir() if p.is_dir()):
            uids = sorted(u.name for u in d.iterdir() if (u / "role.json").exists())
            if uids:
                out += [self._load(d.name, u) for u in uids]
            elif (d / "account.json").exists():
                out.append(GameProfile(self.accounts_dir, d.name))
        return out

    def current(self, profiles: list[GameProfile] | None = None) -> GameProfile | None:
        """current.json 记录的账号；没有或已被删除时取第一个。"""
        profiles = self.profiles() if profiles is None else profiles
        try:
            cur = json.loads(self.current_file.read_text(encoding="utf-8"))
            key = (cur["aid"], cur["uid"])
        except (OSError, ValueError, KeyError):
            key = None
        return next((p for p in profiles if p.key == key), profiles[0] if profiles else None)

    def resolve(self, name: str | None) -> GameProfile | None:
        """按 UID、米游社 aid、备注名或游戏昵称找账号；不传时返回当前账号，一个账号都没有时返回 None。"""
        profiles = self.profiles()
        if not name:
            return self.current(profiles)
        for match in ([p for p in profiles if p.uid == name], [p for p in profiles if p.aid == name],
                      [p for p in profiles if name in (p.remark, p.nickname)]):
            if len(match) == 1:
                return match[0]
            if match:
                cur = self.current(profiles)
                if cur and cur.key in {p.key for p in match}:  # 一个米游社账号下多个 UID 时，按 aid 找优先用当前的
                    return cur
                raise AccountError(f"「{name}」对应多个账号：{'、'.join(p.label() for p in match)}，请改用 UID 指定")
        raise AccountError(f"没找到账号「{name}」，用 tc account list 查看")

    def profile_for_uid(self, uid: str) -> GameProfile:
        """抽卡记录里的 UID 对应的账号：已有就用已有的，否则放到 accounts/local/<uid>/。"""
        found = [p for p in self.profiles() if p.uid == uid]
        if found:
            return next((p for p in found if p.aid != LOCAL), found[0])
        p = GameProfile(self.accounts_dir, LOCAL, uid)
        p.save()
        return p

    # ---------- 修改 ----------

    def set_current(self, p: GameProfile) -> None:
        self.accounts_dir.mkdir(parents=True, exist_ok=True)
        self.current_file.write_text(json.dumps({"aid": p.aid, "uid": p.uid}), encoding="utf-8")

    def save_account(self, account: Account) -> tuple[Path, bool]:
        """保存米游社凭证（权限 600）。返回 (路径, 是否新账号)；已有的账号只更新凭证，UID 数据不动。"""
        path = self.accounts_dir / account.aid / "account.json"
        new = not path.exists()
        Account(aid=account.aid, mid=account.mid, stoken=account.stoken, device_id=account.device_id,
                device_fp=account.device_fp).save(path)  # UID 相关字段记在各 UID 的 role.json 里
        return path, new

    def add_roles(self, aid: str, roles: list[dict]) -> list[GameProfile]:
        """记录米游社账号绑定的全部原神角色（getUserGameRolesByStoken 的 list），保留已有的备注名和同步时间。"""
        out = []
        for r in roles:
            p = self._load(aid, str(r["game_uid"]))
            p.region, p.region_name = r.get("region", ""), r.get("region_name", "")
            p.nickname, p.level = r.get("nickname", ""), int(r.get("level") or 0)
            p.save()
            out.append(p)
        return out

    def remove(self, p: GameProfile, whole_account: bool = False) -> None:
        """删除一个 UID 的数据；whole_account 时删除整个米游社账号（凭证和其下所有 UID）。"""
        shutil.rmtree(p.account_dir if whole_account or not p.uid else p.dir)
        cur = self.current()
        if cur:
            self.set_current(cur)
        else:
            self.current_file.unlink(missing_ok=True)

    # ---------- 旧布局迁移 ----------

    def migrate(self) -> str | None:
        """把旧的单账号布局 data/account/ 搬到新布局，返回给用户看的提示；没有旧布局时返回 None。

        aid 和 UID 取自旧 account.json。用 rename 移动，文件权限（account.json 的 600）不变。
        目标已存在的文件不覆盖、留在原处，所以重复运行没有副作用。
        """
        old = self.legacy_dir
        if not old.is_dir():
            return None
        moved = []

        def move(src: Path, dst: Path) -> None:
            if src.exists() and not dst.exists():
                dst.parent.mkdir(parents=True, exist_ok=True)
                src.rename(dst)
                moved.append(dst)

        move(old / "device.json", self.device_file)
        aid, uid, profile = LOCAL, "", None
        if (old / "account.json").exists():
            data = json.loads((old / "account.json").read_text(encoding="utf-8"))
            aid, uid = str(data["aid"]), str(data.get("game_uid") or "")
            move(old / "account.json", self.accounts_dir / aid / "account.json")
            move(old / "challenge.json", self.accounts_dir / aid / "challenge.json")
            if uid:
                profile = self._load(aid, uid)
                profile.region = profile.region or data.get("region", "")
                profile.nickname = profile.nickname or data.get("nickname", "")
                profile.save()
                for name in LEGACY_UID_FILES:
                    move(old / name, profile.dir / name)
        for f in old.glob("gacha_*.uigf.json"):
            u = f.name.removeprefix("gacha_").removesuffix(".uigf.json")
            p = self._load(aid if u == uid else LOCAL, u)  # 别的 UID 可能是 --url 拉的别人的记录
            p.save()
            move(f, p.gacha_file)
        advice = self.root / "advice"  # 旧版建议输出，跟着当时唯一的 UID 走
        if profile and advice.is_dir():
            for f in advice.iterdir():
                move(f, profile.advice_dir / f.name)
            if not any(advice.iterdir()):
                advice.rmdir()
        if not any(old.iterdir()):
            old.rmdir()
        if not moved:
            return None
        if profile and not self.current_file.exists():
            self.set_current(profile)
        left = f"；{old} 里还有没认出的文件，没有动" if old.exists() else ""
        who = f"米游社账号 {aid}，UID {uid}" if uid else f"米游社账号 {aid}"
        return f"已把旧的 {old}/ 迁移到 {self.accounts_dir}/（{who}，{len(moved)} 个文件）{left}"

