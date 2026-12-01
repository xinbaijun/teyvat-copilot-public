"""战绩类接口的会话：一次命令里角色同步、战绩、便笺、养成计算器共用同一个客户端和同一个 challenge。

以前每类请求各自 make_client、各自读 challenge 缓存，一个命令里前一个请求刚验证完，后一个请求还带着旧的
（或者在新 challenge 写回文件之前就读了），于是同一个命令里会弹好几次验证。现在：
- 会话开始时读一次 challenge 缓存，genshin.Client 只建一个（mihoyo.make_client），各个请求共用；
- 某个请求返回 1034 时由用户本人在浏览器里完成极验（mihoyo.pass_challenge），新 challenge 写回缓存，
  之后的请求直接带上；
- 一个会话最多验证一次：验证完仍然要求验证，就报错让用户隔一段时间再试，不再接着弹。

challenge 实际有效期（统计）：
缓存的 challenge 被战绩接口拒绝（1034）时，在 challenge.json 的 lifetimes 里记一条
{"obtained_at": 拿到的时间, "last_ok_at": 最后一次被接受的时间, "rejected_at": 被拒的时间}，只存时间，最多 MAX_LIFETIMES 条。
真实有效期在 last_ok_at - obtained_at 和 rejected_at - obtained_at 之间；估计值取被拒时已过时长的中位数。
养成计算器拒绝的不记：这个 challenge 对计算器是否有效本来就没验证过，混进来会把估计拉低。
统计只用来在命令开头提示「估计已经失效」，不会因此主动发请求。
"""

from __future__ import annotations

import json
import statistics
import time
from pathlib import Path

from . import mihoyo

MAX_LIFETIMES = 20


class ChallengeError(RuntimeError):
    """这次会话已经验证过一次，服务端仍然要求验证。"""


class RecordSession:
    """一个米游社账号的一次命令：cookie、设备参数、challenge 和 genshin.Client 都只准备一次。
    cookies、device_id、device_fp 由调用方给（cli._session：prepare_account 之后的账号），这里不处理设备指纹。"""

    def __init__(self, cookies: dict, device_id: str = "", device_fp: str = "", challenge_file: Path | None = None,
                 solver=None, clock=time.time):
        self.cookies, self.device_id, self.device_fp = cookies, device_id, device_fp
        self.challenge_file, self.solver, self.clock = challenge_file, solver, clock
        cache = read_cache(challenge_file) if challenge_file else {}
        self.challenge: str = cache.get("challenge", "")
        self.verified = False  # 这次会话里已经验证过
        self.failed = False  # 验证没完成（取消、超时）：后面的请求不用再试
        self._gc = None
        self._ok_saved = 0

    @property
    def gc(self):
        """共用的 genshin.Client；genshin.py 每个请求单独开连接，跨 asyncio.run 复用没问题。"""
        if self._gc is None:
            self._gc = mihoyo.make_client(self.cookies, self.device_id, self.device_fp)
        if self.challenge:
            self._gc.custom_headers["x-rpc-challenge"] = self.challenge
        return self._gc

    async def call(self, fn, *args, **kwargs):
        """战绩接口的一个请求：1034 时验证（会话里最多一次）后重试一次。"""
        import genshin

        try:
            data = await fn(*args, **kwargs)
        except genshin.errors.GeetestError:
            self.verify(what="米游社战绩接口", expired=True)
            data = await fn(*args, **kwargs)
        self._ok()
        return data

    def verify(self, client=None, what: str = "米游社战绩接口", expired: bool = True) -> str:
        """让用户本人完成极验，换回新 challenge 并写回缓存。expired：这次 1034 是战绩接口给的，记进有效期统计。"""
        if self.failed:
            raise ChallengeError("这次运行里人机验证没有完成，跳过后面的请求")
        if self.verified:
            raise ChallengeError(f"{what}在这次运行里已经验证过一次，仍然要求验证：隔一段时间再试")
        old = self.challenge
        print(f"{what}要求人机验证" + ("（缓存的验证已失效）" if old else ""))
        if old and expired and self.challenge_file:
            record_rejection(self.challenge_file, old, int(self.clock()))
        try:
            self.challenge = mihoyo.pass_challenge(self.cookies, self.device_id, client=client, solver=self.solver,
                                                   device_fp=self.device_fp)
        except Exception:
            self.failed = True
            raise
        self.verified = True
        if self.challenge_file:
            mihoyo.save_challenge(self.challenge, self.challenge_file, int(self.clock()))
        if self._gc is not None:
            self._gc.custom_headers["x-rpc-challenge"] = self.challenge
        return self.challenge

    def _ok(self) -> None:
        """带着 challenge 的请求成功了：记下最后一次被接受的时间（一分钟内只写一次文件）。"""
        now = int(self.clock())
        if not (self.challenge and self.challenge_file) or now - self._ok_saved < 60:
            return
        cache = read_cache(self.challenge_file)
        if cache.get("challenge") == self.challenge:
            cache["last_ok_at"] = now
            _write(self.challenge_file, cache)
            self._ok_saved = now


# ---------- challenge 缓存和有效期统计 ----------

def read_cache(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")
    path.chmod(0o600)


def record_rejection(path: Path, challenge: str, now: int) -> None:
    """缓存里的 challenge 被拒：记一条有效期（只存时间）。缓存已经换成别的 challenge 时不记。"""
    cache = read_cache(path)
    if cache.get("challenge") != challenge or not cache.get("obtained_at"):
        return
    entry = {"obtained_at": int(cache["obtained_at"]), "rejected_at": now}
    if cache.get("last_ok_at"):
        entry["last_ok_at"] = int(cache["last_ok_at"])
    cache["lifetimes"] = (cache.get("lifetimes") or [])[-(MAX_LIFETIMES - 1):] + [entry]
    _write(path, cache)


def lifetimes(path: Path) -> list[tuple[int, int]]:
    """每次被拒的 (拿到后最后一次被接受过了几秒, 被拒时过了几秒)；没有被接受过的记录前一项为 0。"""
    out = []
    for e in read_cache(path).get("lifetimes") or []:
        start = int(e.get("obtained_at") or 0)
        out.append((max(int(e.get("last_ok_at") or start) - start, 0), max(int(e.get("rejected_at") or start) - start, 0)))
    return out


def estimate(path: Path) -> int | None:
    """估计的有效期（秒）：被拒时已过时长的中位数。没有记录时返回 None。"""
    rows = lifetimes(path)
    return int(statistics.median(r for _, r in rows)) if rows else None


def minutes(seconds: int) -> str:
    m = seconds // 60
    return f"{m // 60} 小时 {m % 60} 分钟" if m >= 60 else f"{m} 分钟"


def expiry_hint(path: Path | None, now: float | None = None) -> str:
    """命令开头的提示：缓存的 challenge 已经超过估计有效期时说一声，只看本地文件，不发请求。"""
    if not path:
        return ""
    cache = read_cache(path)
    est = estimate(path)
    if not cache.get("challenge") or not cache.get("obtained_at") or est is None:
        return ""
    age = int((now if now is not None else time.time()) - int(cache["obtained_at"]))
    if age < est:
        return ""
    return f"上次人机验证是 {minutes(age)}前，按以往记录估计约 {minutes(est)}失效，这次可能要验证"


def describe(path: Path, now: float | None = None) -> list[str]:
    """tc doctor 显示的统计。"""
    cache = read_cache(path)
    out = []
    if cache.get("obtained_at"):
        age = int((now if now is not None else time.time()) - int(cache["obtained_at"]))
        out.append(f"当前缓存的 challenge 是 {minutes(age)}前拿到的")
    rows = lifetimes(path)
    if not rows:
        return out + ["还没有 challenge 被拒的记录，有效期未知"]
    out.append(f"被拒 {len(rows)} 次，估计有效期约 {minutes(estimate(path))}（被拒时已过时长的中位数）")
    for ok, rejected in rows[-5:]:
        out.append(f"  拿到后 {minutes(ok)}仍可用，{minutes(rejected)}时被拒" if ok else f"  拿到后 {minutes(rejected)}时被拒")
    return out
