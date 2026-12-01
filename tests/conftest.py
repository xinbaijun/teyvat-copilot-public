import pytest

from teyvat_copilot import cli, config
from teyvat_copilot.account.store import AccountStore
from teyvat_copilot.rag import search


@pytest.fixture(autouse=True)
def isolated_config(tmp_path, monkeypatch):
    """配置文件和攻略索引都指到临时目录；清掉本机可能设置的新增环境变量，避免影响测试。"""
    monkeypatch.setattr(config, "CONFIG_FILE", tmp_path / "config.json")
    monkeypatch.setattr(config, "SCANNER_CONFIG", tmp_path / "scanner" / "config.json")
    monkeypatch.setattr(search, "RAG_DIR", tmp_path / "rag")
    for name in ("TC_LLM_PROVIDER", "TC_LLM_BIN", "TC_LLM_TIMEOUT", "TC_EMBED_BASE_URL", "TC_EMBED_API_KEY",
                 "TC_EMBED_MODEL", "TC_COMMUNITY_HOMA", "TC_COMMUNITY_SNAPSHOTS", "TC_NAME_TRAVELER", "TC_NAME_WANDERER", "TC_NAME_MANEKIN",
                 "TC_NAME_MANEKINA", "TC_ASK_ACCOUNT"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture(autouse=True)
def no_background_refresh():
    """create_app() 会打开公开数据的后台刷新（进程级开关）：每个测试结束后关掉，不影响别的测试。"""
    from teyvat_copilot import background

    yield
    background.reset()


@pytest.fixture(autouse=True)
def no_retry_backoff(monkeypatch):
    """公开数据下载的重试不等待（pubnet.BACKOFF），离线类测试不会每次多睡 1 秒。"""
    from teyvat_copilot import pubnet

    monkeypatch.setattr(pubnet, "BACKOFF", 0)


@pytest.fixture(autouse=True)
def store(tmp_path, monkeypatch):
    """所有测试的账号数据都放在 tmp_path/data 下，不碰本机真实的 data/。"""
    s = AccountStore(tmp_path / "data")
    monkeypatch.setattr(cli, "STORE", s)
    return s


@pytest.fixture(autouse=True)
def systems_user_dir(tmp_path, monkeypatch):
    """体系草稿（AI 草稿、推算导出）的目录指到临时目录：不读写本机 data/systems/。"""
    from teyvat_copilot.systems import derive

    monkeypatch.setattr(derive, "user_dir", lambda: tmp_path / "systems")


@pytest.fixture(autouse=True)
def fingerprint_service(monkeypatch):
    """设备注册默认走本地 mock，CLI 测试不访问真实米游社服务。"""
    from types import SimpleNamespace

    import httpx

    from teyvat_copilot.account import device

    def handler(request):
        return httpx.Response(200, json={"retcode": 0, "data": {"code": 200, "device_fp": "test-fp"}})

    monkeypatch.setattr(device, "httpx", SimpleNamespace(
        Client=lambda **kw: httpx.Client(transport=httpx.MockTransport(handler), **kw),
        HTTPError=httpx.HTTPError))


@pytest.fixture(autouse=True)
def gacha_fetch_state(monkeypatch):
    """抽卡记录：请求间隔和 -110 退避不真等（等待记到列表里），「刚拉过」的记录每个测试清空。"""
    from teyvat_copilot.account import gacha_log
    from teyvat_copilot.service import gacha

    waits = []
    monkeypatch.setattr(gacha_log, "_sleep", waits.append)
    monkeypatch.setattr(gacha_log, "INTERVAL", (0, 0))
    monkeypatch.setattr(gacha, "_fetched", {})
    return waits
