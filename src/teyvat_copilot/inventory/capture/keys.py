"""解密要用的两类密钥，由用户自己提供，项目不附带：

- 分发密钥表 gi.json：{"版本号": "4096 字节的 base64", ...}，按版本号查（crypto.dispatch_version）；
- 客户端 RSA 私钥 *.pem（PKCS#1），用来解登录响应里的服务端种子。

这些是从游戏客户端里提取出来的密钥材料，不是我们写的东西，也不宜随仓库分发：GGScanner 的 genshin/keys/gi.json
（它的说明写的是和 StarDB Exporter 的公开表同步）、auto-artifactarium 的 keys/private_key_*.pem（MIT）都有。
默认放在数据目录的 capture_keys/ 下（源码运行时是 data/capture_keys/，已在 .gitignore 里），
也可以用 --keys 指定目录或文件。游戏大版本更新后分发密钥会换，过期时解密会报「没有版本 N 的分发密钥」。
"""

from __future__ import annotations

import base64
import json
from dataclasses import dataclass, field
from pathlib import Path

from ...paths import data_dir

KEYS_DIR = data_dir() / "capture_keys"


class KeyFileError(ValueError):
    pass


@dataclass
class Keys:
    dispatch: dict[int, bytes] = field(default_factory=dict)
    rsa: list = field(default_factory=list)  # rsa.PrivateKey

    def summary(self) -> str:
        return f"分发密钥 {len(self.dispatch)} 个、RSA 私钥 {len(self.rsa)} 个"


def _load_dispatch(f: Path, keys: Keys) -> None:
    try:
        table = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise KeyFileError(f"{f} 读不出来：{e}") from e
    if not isinstance(table, dict):
        raise KeyFileError(f"{f} 不是 {{版本号: base64}} 格式")
    for ver, b64 in table.items():
        try:
            key = base64.b64decode(b64, validate=True)
            v = int(ver)
        except (ValueError, TypeError):
            continue
        if len(key) == 4096:
            keys.dispatch[v] = key


def _load_pem(f: Path, keys: Keys) -> None:
    import rsa

    try:
        keys.rsa.append(rsa.PrivateKey.load_pkcs1(f.read_bytes()))
    except (OSError, ValueError) as e:
        raise KeyFileError(f"{f} 不是 PKCS#1 RSA 私钥：{e}") from e


def load(paths: list[Path] | None = None) -> Keys:
    """从目录（读里面的 *.json 和 *.pem）或单个文件读密钥；不给就读默认目录。"""
    keys = Keys()
    for p in paths or [KEYS_DIR]:
        p = Path(p).expanduser()
        files = sorted([*p.glob("*.json"), *p.glob("*.pem")]) if p.is_dir() else [p] if p.exists() else []
        for f in files:
            if f.suffix.lower() == ".json":
                _load_dispatch(f, keys)
            elif f.suffix.lower() == ".pem":
                _load_pem(f, keys)
    if not keys.dispatch:
        where = "、".join(str(p) for p in (paths or [KEYS_DIR]))
        raise KeyFileError(f"在 {where} 没找到分发密钥表（gi.json）：项目不附带解密密钥，"
                           "请自己把 gi.json 和 private_key_*.pem 放进去，或用 --keys 指定，见 docs/CAPTURE.md")
    if not keys.rsa:
        raise KeyFileError("没找到 RSA 私钥（*.pem）：没有它解不出登录后的会话密钥，见 docs/CAPTURE.md")
    return keys
