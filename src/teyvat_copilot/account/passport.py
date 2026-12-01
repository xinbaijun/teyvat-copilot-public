"""米游社登录（国服）。

扫码和手机号登录对齐胡桃工具箱（Snap.Hutao.Remastered 的 PandaClient / PassportClient）；
保留极验 v3/v4 的用户交互支持。登录后的请求参考 TeyvatGuide（takumiReq.ts）。

- 从胡桃导入：在复活版胡桃里登录后点「复制 Cookie」，粘贴给 tc login --from-hutao
- 扫码：hk4e 游戏扫码（panda/qrcode）→ 米游社 App 扫码确认 → game_token → 换 stoken v2
- 手机号：createLoginCaptcha 发短信 → loginByMobileCaptcha → 直接拿到 stoken v2；
  触发人机验证（-3101）时由用户在浏览器里完成极验，见 account/geetest.py
- 有了 stoken：
  - genAuthKey 生成抽卡记录 authkey，不用打开游戏、不读游戏缓存；
  - 换 cookie_token / ltoken，给 genshin.py 拉角色和配装。
同一次登录的所有请求都用同一个本地设备 id（account/device.py）。
凭证保存在哪由 account/store.py 决定（多账号），这里只负责读写给定的文件。

签名（DS）：
- genAuthKey、按 stoken 取游戏角色：LK2 盐、第一代算法；
- stoken 换 cookie：X4 盐、第二代算法（query 参与签名）；
- 短信发送和登录：PROD 盐、第二代算法，六位小写字母数字随机串（胡桃）；
- game_token 换 stoken：不签 DS（胡桃）。
盐和米游社 App 版本号绑定，米游社更新后可能失效，可用环境变量 TC_MYS_APP_VERSION / TC_MYS_SALT_LK2 /
TC_MYS_SALT_X4 覆盖；最新值可以对照 TeyvatGuide 的 src/utils/bbs/TGBbs.ts。
"""

from __future__ import annotations

import hashlib
import json
import os
import random
import string
import time
from contextlib import nullcontext
from dataclasses import asdict, dataclass, field
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse

import httpx

from .device import Device

APP_ID = "bll8iq97cem8"
APP_VERSION = os.environ.get("TC_MYS_APP_VERSION", "2.117.0")
SALT_LK2 = os.environ.get("TC_MYS_SALT_LK2", "4751cb5557bfad5e249e58462c39fb0a")
SALT_X4 = os.environ.get("TC_MYS_SALT_X4", "xV8v4Qu54lUKrEYFZkJhB8cuOh9Asafs")
SALT_PROD = "JwYDpKvLj6MrMqqYU6jTKF17KNO2PXoS"  # 胡桃手机号登录 PROD 签名
UA_MOBILE = f"Mozilla/5.0 (Linux; Android 12) Mobile miHoYoBBS/{APP_VERSION}"
UA_PC = f"Mozilla/5.0 (Windows NT 10.0; Win64; x64) miHoYoBBS/{APP_VERSION}"

QR_FETCH = "https://hk4e-sdk.mihoyo.com/hk4e_cn/combo/panda/qrcode/fetch"
QR_QUERY = "https://hk4e-sdk.mihoyo.com/hk4e_cn/combo/panda/qrcode/query"
STOKEN_BY_GAME_TOKEN = "https://passport-api.mihoyo.com/account/ma-cn-session/app/getTokenByGameToken"
CREATE_LOGIN_CAPTCHA = "https://passport-api.mihoyo.com/account/ma-cn-verifier/verifier/createLoginCaptcha"
LOGIN_BY_MOBILE = "https://passport-api.mihoyo.com/account/ma-cn-passport/app/loginByMobileCaptcha"
COOKIE_TOKEN_BY_STOKEN = "https://passport-api.mihoyo.com/account/auth/api/getCookieAccountInfoBySToken"
LTOKEN_BY_STOKEN = "https://passport-api.mihoyo.com/account/auth/api/getLTokenBySToken"
GAME_ROLES_BY_STOKEN = "https://api-takumi.mihoyo.com/binding/api/getUserGameRolesByStoken"
GEN_AUTHKEY = "https://api-takumi.mihoyo.com/binding/api/genAuthKey"
QR_EXPIRED = (-106, -3501)  # 胡桃 KnownReturnCode：QrCodeExpired（panda 游戏扫码）、QRLoginExpired（通行证扫码）

# https://github.com/UIGF-org/Hoyolab.Salt#cn-passport-api-rsa_public_key
RSA_PUBLIC_KEY = b"""-----BEGIN PUBLIC KEY-----
MIGfMA0GCSqGSIb3DQEBAQUAA4GNADCBiQKBgQDDvekdPMHN3AYhm/vktJT+YJr7
cI5DcsNKqdsx5DZX0gDuWFuIjzdwButrIYPNmRJ1G8ybDIF7oDW2eEpm5sMbL9zs
9ExXCdvqrn51qELbqj0XxtMTIpaCHFSI50PfPpTFV9Xt/hmyVwokoOXFlAEgCn+Q
CgGs52bFoYMtyi+xEQIDAQAB
-----END PUBLIC KEY-----
"""

class PassportError(RuntimeError):
    pass


class NeedCaptcha(PassportError):
    """触发了人机验证（极验）。session 是响应头 x-rpc-aigis 的原文，交给 geetest.aigis_header 处理。"""

    def __init__(self, message: str, session: str = ""):
        super().__init__(message)
        self.session = session


class QrExpired(PassportError):
    """扫码登录的二维码过期了（panda/qrcode/query 返回 QR_EXPIRED 里的 retcode）。"""


@dataclass
class Account:
    aid: str  # 米游社通行证 id（stuid）
    mid: str
    stoken: str
    device_id: str = ""
    device_fp: str = ""
    game_uid: str = ""
    region: str = ""
    nickname: str = ""

    def stoken_cookie(self) -> str:
        return f"stuid={self.aid};stoken={self.stoken};mid={self.mid}"

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(asdict(self), ensure_ascii=False, indent=2), encoding="utf-8")
        path.chmod(0o600)

    @classmethod
    def load(cls, path: Path) -> "Account":
        if not path.exists():
            raise PassportError("还没登录，先运行 `tc login`")
        data = json.loads(path.read_text(encoding="utf-8"))
        return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})


# ---------- 签名 ----------

def ds_gen1(salt: str = SALT_LK2) -> str:
    t = int(time.time())
    r = "".join(random.choices(string.ascii_letters + string.digits, k=6))
    check = hashlib.md5(f"salt={salt}&t={t}&r={r}".encode()).hexdigest()
    return f"{t},{r},{check}"


def ds_gen2(body: str = "", query: str = "", salt: str = SALT_PROD, *, include_chars: bool = False) -> str:
    t = int(time.time())
    r = ("".join(random.choices(string.ascii_lowercase + string.digits, k=6))
         if include_chars else str(random.randint(100000, 200000)))
    check = hashlib.md5(f"salt={salt}&t={t}&r={r}&b={body}&q={query}".encode()).hexdigest()
    return f"{t},{r},{check}"


def encrypt(text: str) -> str:
    import base64

    import rsa

    key = rsa.PublicKey.load_pkcs1_openssl_pem(RSA_PUBLIC_KEY)
    return base64.b64encode(rsa.encrypt(text.encode(), key)).decode()


def device_id40(device_id: str) -> str:
    return hashlib.sha1(device_id.encode()).hexdigest()


# ---------- 请求 ----------

def _passport_headers(device_id: str, ds: str = "", device_fp: str = "") -> dict:
    """照胡桃 XRpc2Configuration，供短信登录与 game_token 换 stoken 使用。"""
    return {"User-Agent": UA_PC, "Accept": "application/json", "x-rpc-aigis": "", "x-rpc-app_id": APP_ID,
            "x-rpc-app_version": APP_VERSION, "x-rpc-client_type": "2", "x-rpc-device_id": device_id,
            "x-rpc-device_name": "", "x-rpc-game_biz": "bbs_cn", "x-rpc-sdk_version": "2.16.0",
            "Content-Type": "application/json", **({"DS": ds} if ds else {}),
            **({"x-rpc-device_fp": device_fp} if device_fp else {})}


def _mobile_headers(dev: Device, body: str, aigis: str = "") -> dict:
    """胡桃 PassportClient：XRpc2 请求头与 PROD Gen2 签名。"""
    headers = _passport_headers(dev.device_id, ds_gen2(body, include_chars=True), dev.device_fp)
    headers["x-rpc-aigis"] = aigis
    return headers


def _app_headers(account: Account, ds: str) -> dict:
    """照 TeyvatGuide getRequestHeader（takumi 接口）。"""
    headers = {"User-Agent": UA_PC, "x-rpc-app_version": APP_VERSION, "x-rpc-client_type": "5",
               "x-requested-with": "com.mihoyo.hyperion", "Referer": "https://webstatic.mihoyo.com",
               "x-rpc-device_id": account.device_id, "DS": ds, "Cookie": account.stoken_cookie()}
    if account.device_fp:
        headers["x-rpc-device_fp"] = account.device_fp
    return headers


def _check(resp: httpx.Response) -> dict:
    data = resp.json()
    if data.get("retcode") != 0:
        if data.get("retcode") == -3101 or resp.headers.get("x-rpc-aigis"):
            raise NeedCaptcha("触发了人机验证", resp.headers.get("x-rpc-aigis", ""))
        hint = "（可能是请求太频繁被风控，隔一段时间再试，或改用扫码登录：tc login）" if data.get("retcode") == -3102 else ""
        raise PassportError(f"{resp.request.url.path} 返回 {data.get('retcode')}: {data.get('message')}{hint}")
    return data["data"]


def _post_passport(client: httpx.Client, url: str, payload: dict, device_id: str, device_fp: str = "") -> dict:
    body = json.dumps(payload)
    return _check(client.post(url, content=body, headers=_passport_headers(device_id, device_fp=device_fp)))


@dataclass
class MobileLoginSession:
    """仅保存在本次登录内存中，发送短信后的验证结果继续用于提交短信。"""

    aigis: str = field(default="", repr=False)


def _with_captcha(send, solver=None, session: MobileLoginSession | None = None) -> dict:
    """send(aigis) 发一次请求。触发人机验证时，让用户在浏览器里完成极验，再带着结果重发一次。"""
    from . import geetest

    try:
        return send(session.aigis if session else "")
    except NeedCaptcha as e:
        if not e.session:
            raise NeedCaptcha("触发了人机验证，但接口没有返回验证信息，请改用扫码登录：tc login") from e
        aigis = geetest.aigis_header(e.session, *([solver] if solver else []))
    data = send(aigis)
    if session is not None:
        session.aigis = aigis
    return data


def _account_from_login(data: dict, dev: Device | None = None, device_id: str = "") -> Account:
    return Account(aid=str(data["user_info"]["aid"]), mid=data["user_info"]["mid"], stoken=data["token"]["token"],
                   device_id=dev.device_id if dev else device_id, device_fp=dev.device_fp if dev else "")


# ---------- 从胡桃导入 ----------

def account_from_cookie(text: str, device_id: str = "", device_fp: str = "") -> Account:
    """解析胡桃「复制 Cookie」的内容：stuid=…;stoken=…;mid=…;ltuid=…;ltoken=…;account_id=…;cookie_token=…"""
    kv = dict(part.strip().split("=", 1) for part in text.strip().strip("'\"").split(";") if "=" in part)
    aid = kv.get("stuid") or kv.get("ltuid_v2") or kv.get("account_id_v2") or kv.get("account_id")
    mid = kv.get("mid") or kv.get("ltmid_v2") or kv.get("account_mid_v2")
    if not (aid and kv.get("stoken") and mid):
        raise PassportError("没找到 stuid / stoken / mid，请在胡桃的账号列表里点「复制 Cookie」后完整粘贴")
    return Account(aid=aid, mid=mid, stoken=kv["stoken"], device_id=device_id, device_fp=device_fp)


# ---------- 扫码登录 ----------

def qr_create(client: httpx.Client, device_id: str) -> tuple[str, str]:
    """返回 (二维码内容, ticket)。"""
    data = _check(client.post(QR_FETCH, json={"app_id": 8, "device": device_id40(device_id)}))
    url = data["url"]
    return url, parse_qs(urlparse(url).query)["ticket"][0]


def qr_poll(client: httpx.Client, device_id: str, ticket: str) -> tuple[str, dict | None]:
    """返回 (状态, payload)。状态：Init / Scanned / Confirmed；二维码过期时抛 QrExpired。"""
    d40 = device_id40(device_id)
    resp = client.post(QR_QUERY, json={"app_id": 8, "device": d40, "ticket": ticket},
                       headers={"x-rpc-device_id": d40})
    if resp.json().get("retcode") in QR_EXPIRED:
        raise QrExpired("二维码已过期")
    data = _check(resp)
    payload = json.loads(data["payload"]["raw"]) if data["stat"] == "Confirmed" else None
    return data["stat"], payload


def login_by_qr(dev: Device, ui=None, timeout: float = 180, interval: float = 2.0, retries: int = 3,
                client: httpx.Client | None = None) -> Account:
    """游戏扫码使用设备 id，换 stoken 时携带已注册的设备指纹。
    二维码显示、状态提示、过期刷新和轮询节奏见 account/qr_login.py（ui 默认终端）。"""
    from . import qr_login

    ui = ui or qr_login.TerminalUI()
    with (nullcontext(client) if client is not None else httpx.Client(timeout=15)) as client:
        payload = qr_login.wait_confirmed(client, dev.device_id, ui, interval, timeout, retries)
        data = _post_passport(client, STOKEN_BY_GAME_TOKEN,
                              {"account_id": int(payload["uid"]), "game_token": payload["token"]},
                              dev.device_id, dev.device_fp)
        ui.status("success", "扫码登录成功")
        return _account_from_login(data, dev)


# ---------- 手机号登录 ----------

def send_mobile_captcha(mobile: str, dev: Device, client: httpx.Client | None = None, solver=None,
                        session: MobileLoginSession | None = None) -> str:
    """发送短信验证码，返回 action_type（登录时要带回去）。触发人机验证时会打开浏览器让用户完成。"""
    body = json.dumps({"area_code": encrypt("+86"), "mobile": encrypt(mobile)})
    with (nullcontext(client) if client is not None else httpx.Client(timeout=15)) as c:
        data = _with_captcha(lambda aigis: _check(
            c.post(CREATE_LOGIN_CAPTCHA, content=body, headers=_mobile_headers(dev, body, aigis))), solver, session)
    return data["action_type"]


def login_by_mobile(mobile: str, captcha: str, action_type: str, dev: Device,
                    client: httpx.Client | None = None, solver=None,
                    session: MobileLoginSession | None = None) -> Account:
    body = json.dumps({"area_code": encrypt("+86"), "mobile": encrypt(mobile), "action_type": action_type,
                       "captcha": captcha})
    with (nullcontext(client) if client is not None else httpx.Client(timeout=15)) as c:
        data = _with_captcha(lambda aigis: _check(
            c.post(LOGIN_BY_MOBILE, content=body, headers=_mobile_headers(dev, body, aigis))), solver, session)
    return _account_from_login(data, dev)


# ---------- 登录后 ----------

def fetch_game_roles(account: Account, client: httpx.Client | None = None) -> list[dict]:
    with (nullcontext(client) if client is not None else httpx.Client(timeout=15)) as c:
        data = _check(c.get(GAME_ROLES_BY_STOKEN, params={"game_biz": "hk4e_cn"},
                            headers=_app_headers(account, ds_gen1())))
    return data["list"]


def gen_authkey(account: Account, client: httpx.Client | None = None) -> str:
    """用 stoken 生成抽卡记录 authkey（有效期约 24 小时）。"""
    if not account.game_uid:
        raise PassportError("账号没有绑定原神角色，先运行 `tc login` 选择 UID")
    payload = {"auth_appid": "webview_gacha", "game_biz": "hk4e_cn",
               "game_uid": int(account.game_uid), "region": account.region}
    with (nullcontext(client) if client is not None else httpx.Client(timeout=15)) as c:
        data = _check(c.post(GEN_AUTHKEY, json=payload, headers=_app_headers(account, ds_gen1())))
    return data["authkey"]


def gacha_url_from_authkey(authkey: str) -> str:
    q = {"authkey_ver": "1", "sign_type": "2", "auth_appid": "webview_gacha", "init_type": "301",
         "lang": "zh-cn", "authkey": authkey}
    return "https://public-operation-hk4e.mihoyo.com/gacha_info/api/getGachaLog?" + urlencode(q)


def web_cookies(account: Account) -> dict:
    """stoken 换网页 cookie（cookie_token + ltoken），给 genshin.py 用。照 TeyvatGuide getPassportHeaders。"""
    query = f"stoken={account.stoken}"

    def headers(client_type: str) -> dict:
        return {**_app_headers(account, ds_gen2(query=query, salt=SALT_X4)), "x-rpc-client_type": client_type,
                "Cookie": f"mid={account.mid};stoken={account.stoken};"}

    params = {"stoken": account.stoken}
    with httpx.Client(timeout=15) as c:
        ct = _check(c.get(COOKIE_TOKEN_BY_STOKEN, params=params, headers=headers("2")))
        lt = _check(c.get(LTOKEN_BY_STOKEN, params=params, headers=headers("5")))
    return _cookie_dict(account, ct["cookie_token"], lt["ltoken"])


def _cookie_dict(account: Account, cookie_token: str, ltoken: str) -> dict:
    """带 v2_ 前缀的是 v2 token，键名要加 _v2 并带 mid；否则是 v1 token（实测这两个接口返回的就是 v1）。"""
    out = {}
    if cookie_token.startswith("v2_"):
        out |= {"account_id_v2": account.aid, "account_mid_v2": account.mid, "cookie_token_v2": cookie_token}
    else:
        out |= {"account_id": account.aid, "cookie_token": cookie_token}
    if ltoken.startswith("v2_"):
        out |= {"ltuid_v2": account.aid, "ltmid_v2": account.mid, "ltoken_v2": ltoken}
    else:
        out |= {"ltuid": account.aid, "ltoken": ltoken}
    return out
