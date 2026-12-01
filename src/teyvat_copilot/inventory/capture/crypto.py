"""游戏消息的 XOR 解密和会话密钥恢复。

协议（社区公开的分析，auto-artifactarium 等抓包库实现过，这里按理解用 Python 重写）：
- 每条消息整体和一个 4096 字节的密钥循环异或；解开后以 0x4567 开头、0x89AB 结尾（见 sniffer.Command）；
- 登录前几条消息用「分发密钥」（dispatch key）：按密文前两字节异或 0x4567 得到的版本号查表（keys.py 读的 gi.json）；
- 登录响应（GetPlayerTokenRsp）里有一个用客户端 RSA 公钥加密、再 base64 的「服务端种子」；
  用对应的 RSA 私钥（keys.py 读的 *.pem，PKCS#1 v1.5）解出 8 字节大端整数；
- 会话密钥 = MT19937-64( MT19937-64(客户端种子 ^ 服务端种子) 的第一个输出 ) 跳过一个输出后的 512 个输出（大端拼成 4096 字节）；
- 客户端种子是 .NET System.Random(毫秒时间戳截成 int32) 的前几次 NextDouble × 2^64：
  时间戳取登录响应包头的 sent_ms，前后各试 1500 毫秒、每个时间戳试前 5 个数，用下一条消息的魔数验证。

MT19937-64 按 Matsumoto & Nishimura 的参考实现（mt19937-64.c）写；System.Random 按 .NET Framework 公开的
Knuth 减法生成器写（Random.cs）。验证时只算到需要的那几个字节，见 _first_key_word。
"""

from __future__ import annotations

import base64

MASK64 = (1 << 64) - 1
MAGIC_HEAD, MAGIC_TAIL = b"\x45\x67", b"\x89\xab"
KEY_LEN = 4096


def xor(data: bytes, key: bytes) -> bytes:
    """data 和 key 循环异或（key 4096 字节）。用大整数一次异或，比逐字节快得多。"""
    n = len(data)
    if not n:
        return b""
    reps = -(-n // len(key))
    stream = (key * reps)[:n]
    return (int.from_bytes(data, "little") ^ int.from_bytes(stream, "little")).to_bytes(n, "little")


def looks_decrypted(data: bytes) -> bool:
    return len(data) >= 4 and data[:2] == MAGIC_HEAD and data[-2:] == MAGIC_TAIL


def dispatch_version(data: bytes) -> int:
    """密文前两字节异或魔数 0x4567 就是分发密钥的版本号。"""
    return int.from_bytes(data[:2], "big") ^ 0x4567


# ---------- MT19937-64 ----------
_NN, _MM = 312, 156
_MATRIX_A = 0xB5026F5AA96619E9
_UM, _LM = 0xFFFFFFFF80000000, 0x7FFFFFFF


def _init_state(seed: int, upto: int = _NN) -> list[int]:
    mt = [seed & MASK64]
    for i in range(1, upto):
        prev = mt[-1]
        mt.append((6364136223846793005 * (prev ^ (prev >> 62)) + i) & MASK64)
    return mt


def _temper(x: int) -> int:
    x ^= (x >> 29) & 0x5555555555555555
    x ^= (x << 17) & 0x71D67FFFEDA60000
    x ^= (x << 37) & 0xFFF7EEE000000000
    x ^= x >> 43
    return x & MASK64


def _twist_word(mt: list[int], i: int) -> int:
    """第一次生成时位置 i（i < NN - MM）的新状态，只依赖初始状态的 i、i+1、i+MM。"""
    x = (mt[i] & _UM) | (mt[i + 1] & _LM)
    return mt[i + _MM] ^ (x >> 1) ^ (_MATRIX_A if x & 1 else 0)


class MT64:
    """完整的 MT19937-64，用于生成整把密钥和测试。"""

    def __init__(self, seed: int):
        self.mt = _init_state(seed)
        self.i = _NN

    def _twist(self) -> None:
        mt = self.mt
        for i in range(_NN):
            x = (mt[i] & _UM) | (mt[(i + 1) % _NN] & _LM)
            mt[i] = mt[(i + _MM) % _NN] ^ (x >> 1) ^ (_MATRIX_A if x & 1 else 0)
        self.i = 0

    def next_u64(self) -> int:
        if self.i >= _NN:
            self._twist()
        x = self.mt[self.i]
        self.i += 1
        return _temper(x)


def _mt64_first(seed: int, index: int) -> int:
    """MT19937-64(seed) 的第 index 个输出（index < 156），不做整轮 twist。"""
    mt = _init_state(seed, index + _MM + 1)
    return _temper(_twist_word(mt, index))


def session_key(seed: int) -> bytes:
    inner = MT64(MT64(seed).next_u64())
    inner.next_u64()  # 第一个输出丢掉
    return b"".join(inner.next_u64().to_bytes(8, "big") for _ in range(KEY_LEN // 8))


def _first_key_word(seed: int) -> int:
    """session_key(seed) 的前 8 字节（大端整数），只算需要的状态，用来快速筛种子。"""
    return _mt64_first(_mt64_first(seed, 0), 1)


# ---------- .NET System.Random ----------
_MBIG, _MSEED = 2147483647, 161803398


class DotNetRandom:
    def __init__(self, seed: int):
        seed = ((seed + (1 << 31)) % (1 << 32)) - (1 << 31)  # 截成 int32（和强转一样回绕）
        sub = _MBIG if seed == -(1 << 31) else abs(seed)
        a = [0] * 56
        mj = _MSEED - sub
        a[55] = mj
        mk = 1
        for i in range(1, 55):
            ii = (21 * i) % 55
            a[ii] = mk
            mk = mj - mk
            if mk < 0:
                mk += _MBIG
            mj = a[ii]
        for _ in range(4):
            for i in range(1, 56):
                a[i] -= a[1 + (i + 30) % 55]
                if a[i] < 0:
                    a[i] += _MBIG
        self.a, self.inext, self.inextp = a, 0, 21

    def _sample(self) -> int:
        self.inext = 1 if self.inext + 1 >= 56 else self.inext + 1
        self.inextp = 1 if self.inextp + 1 >= 56 else self.inextp + 1
        r = self.a[self.inext] - self.a[self.inextp]
        if r == _MBIG:
            r -= 1
        if r < 0:
            r += _MBIG
        self.a[self.inext] = r
        return r

    def next_double(self) -> float:
        return self._sample() * (1.0 / _MBIG)

    def next_u64(self) -> int:
        return int(self.next_double() * 18446744073709551616.0)  # 2^64，和 u64::MAX 转成浮点一样


def find_session_key(encrypted: bytes, server_seeds: list[int], sent_ms_candidates: list[int],
                     window: int = 1500, depth: int = 5) -> tuple[int, bytes] | None:
    """用第一条会话密文找会话密钥：时间戳从 sent_ms 往两边试，返回 (客户端种子所用的时间戳, 密钥)。"""
    if len(encrypted) < 4:
        return None
    want = int.from_bytes(encrypted[:2], "big") ^ 0x4567  # 密钥头两个字节应该是这个
    for base in dict.fromkeys(sent_ms_candidates):
        for i in range(2 * window):
            t = base + (i // 2 if i % 2 == 0 else -((i - 1) // 2))
            rnd = DotNetRandom(t)
            for _ in range(depth):
                client = rnd.next_u64()
                for server in server_seeds:
                    seed = (client ^ server) & MASK64
                    if _first_key_word(seed) >> 48 != want:
                        continue
                    key = session_key(seed)
                    if looks_decrypted(xor(encrypted, key)):
                        return t, key
    return None


def rsa_seeds(payload: bytes, private_keys: list) -> list[int]:
    """登录响应里找服务端种子：每个长度字段都试 base64 → RSA 私钥解密，得到 8 字节的就收下。"""
    import rsa  # 项目已有依赖（米游社登录用）

    from . import proto

    out = []
    for _, wt, value in proto.parse_all(payload) or ():
        if wt != proto.LEN or not value:
            continue
        try:
            blob = base64.b64decode(bytes(value), validate=True)
        except ValueError:
            continue
        for k in private_keys:
            try:
                plain = rsa.decrypt(blob, k)
            except (rsa.DecryptionError, ValueError, OverflowError):
                continue
            if len(plain) == 8:
                out.append(int.from_bytes(plain, "big"))
    return out
