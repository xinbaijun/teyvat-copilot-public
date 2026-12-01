"""便笺阈值提醒（service/alerts.py）：状态和最近的提醒、设置、测试通知。都不请求米游社。

页面（App 外壳）每分钟 GET /api/alerts 一次：channel=browser 时把新提醒用浏览器 Notification 弹出，
paused 非空时在今日页提示用户点「刷新」完成人机验证。
"""

from __future__ import annotations

from fastapi import APIRouter, Request

from ...account.note_alerts import AlertSettings
from ...service import ServiceError
from ...service import alerts as svc
from ...service.alerts import AlertEvent, AlertStatus
from . import store

router = APIRouter(prefix="/api", tags=["便笺提醒"])


@router.get("/alerts", response_model=AlertStatus)
def status(request: Request):
    """提醒设置、拉取频率说明、各 UID 的后台状态（便笺时间、下一个提醒、是否因人机验证暂停）和最近的提醒。"""
    w = svc.watcher()
    if w is None:  # CLI 起的测试应用、没调 start()：只读设置
        return svc.Watcher(store(request)).status(running=False)
    return w.status()


@router.put("/alerts/settings", response_model=AlertStatus)
def save(data: AlertSettings, request: Request):
    """保存提醒设置（所有账号共用）。打开总开关后，后台下一分钟开始检查。"""
    svc.save_settings(data)
    return status(request)


@router.post("/alerts/test", response_model=AlertEvent)
def test():
    """发一条测试提醒：发行版走系统通知；网页版进提醒列表，页面下次轮询时用浏览器通知弹出。"""
    w = svc.watcher()
    if w is None:
        raise ServiceError("invalid_input", "后台提醒没有在运行", "用 tc ui 或发行版打开时才有")
    return w.test()
