"""米游社设备信息：第一次使用时随机生成，存在 data/device.json（所有账号共用，见 account/store.py），之后一直复用。

同一次登录的所有请求（发短信、过人机验证后重发、登录）都要用同一个设备 id。
参考胡桃的 getFp 协议注册设备指纹，复用本地设备参数，每七天更新一次。
随机初始 device_fp 只用于注册请求，只有服务端返回的指纹才会用于业务请求。
"""

from __future__ import annotations

import json
import random
import secrets
import warnings
import string
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path

import httpx

GET_FP = "https://public-data-api.mihoyo.com/device-fp/api/getFp"
FP_TTL = 7 * 24 * 60 * 60


class DeviceFingerprintError(RuntimeError):
    pass


def _rand(n: int, chars: str = string.ascii_uppercase + string.digits) -> str:
    return "".join(random.choices(chars, k=n))


@dataclass
class Device:
    device_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    product: str = field(default_factory=lambda: _rand(6))
    device_name: str = field(default_factory=lambda: _rand(12))
    created: float = field(default_factory=time.time)
    device_fp: str = ""
    fingerprint_updated_at: float = 0
    fingerprint_device_id: str = field(default_factory=lambda: secrets.token_hex(8))
    seed_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    initial_fingerprint: str = field(default_factory=lambda: secrets.token_hex(7)[:13])

    def fingerprint_payload(self) -> dict:
        """Android / bbs_cn 协议；扩展字段是 JSON 字符串，和胡桃一致。"""
        from .passport import APP_VERSION

        ext = {
            "proxyStatus": 0, "isRoot": 0, "romCapacity": "256", "romRemain": "128",
            "deviceName": self.device_name, "productName": self.product,
            "hostname": "android", "screenSize": "1080x2400", "isTablet": 0,
            "aaid": "", "model": self.device_name, "brand": "XiaoMi", "hardware": "qcom",
            "deviceType": self.product, "devId": "REL", "serialNumber": "unknown",
            "sdCapacity": 256000, "sdRemain": 128000, "buildTime": "1640995200000",
            "buildUser": "android-build", "simState": 5, "ramRemain": "4096",
            "appUpdateTimeDiff": int(self.created * 1000),
            "deviceInfo": f"XiaoMi/{self.product}/{self.product}:12/SKQ1.211006.001/user/release-keys",
            "vaid": "", "buildType": "user", "sdkVersion": "31", "ui_mode": "UI_MODE_TYPE_NORMAL",
            "isMockLocation": 0, "cpuType": "arm64-v8a", "isAirMode": 0, "ringMode": 2,
            "chargeStatus": 1, "manufacturer": "XiaoMi", "emulatorStatus": 0,
            "appMemory": "512", "osVersion": "12", "vendor": "unknown",
            "accelerometer": "0x0x9.8", "buildTags": "release-keys",
            "packageName": "com.mihoyo.hyperion", "networkType": "WiFi", "oaid": "",
            "debugStatus": 0, "ramCapacity": "8192", "magnetometer": "0x0x0",
            "display": f"{self.product}_12", "appInstallTimeDiff": int(self.created * 1000),
            "packageVersion": APP_VERSION, "gyroscope": "0x0x0", "batteryStatus": 100,
            "hasKeyboard": 0, "board": "taro",
        }
        return {"device_id": self.fingerprint_device_id, "bbs_device_id": self.device_id,
                "seed_id": self.seed_id, "seed_time": str(int(time.time() * 1000)),
                "platform": "2", "app_name": "bbs_cn",
                "device_fp": self.device_fp or self.initial_fingerprint,
                "ext_fields": json.dumps(ext, separators=(",", ":"))}

    def ensure_fingerprint(self, path: Path, client: httpx.Client | None = None) -> str:
        """注册或刷新，成功后持久化；服务故障时保留旧值，下次在线操作重试。"""
        now = time.time()
        if self.device_fp and 0 <= now - self.fingerprint_updated_at < FP_TTL:
            return self.device_fp
        # 注册前保存标识，网络失败后也不会换一台设备。
        self.save(path)
        c = client or httpx.Client(timeout=15)
        try:
            response = c.post(GET_FP, json=self.fingerprint_payload())
            response.raise_for_status()
            body = response.json()
            data = body.get("data") if isinstance(body, dict) else None
            if (body.get("retcode") != 0 or not isinstance(data, dict)
                    or data.get("code") != 200):
                raise DeviceFingerprintError("设备指纹接口返回失败")
            fp = data.get("device_fp")
            if not isinstance(fp, str) or not fp.strip() or any(ord(ch) < 33 or ord(ch) > 126 for ch in fp):
                raise DeviceFingerprintError("设备指纹接口返回无效指纹")
        except (httpx.HTTPError, ValueError, AttributeError, DeviceFingerprintError):
            warnings.warn("米游社设备指纹获取失败，继续使用已有指纹（若有）；下次联网时重试", RuntimeWarning,
                          stacklevel=2)
            return self.device_fp
        finally:
            if client is None:
                c.close()
        self.device_fp, self.fingerprint_updated_at = fp, now
        self.save(path)
        return fp


    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")
        path.chmod(0o600)

    @classmethod
    def load(cls, path: Path) -> "Device":
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})
        d = cls()
        d.save(path)
        return d
