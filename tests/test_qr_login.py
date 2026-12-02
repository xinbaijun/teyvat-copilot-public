import json
import threading
import time

import httpx
import pytest

from teyvat_copilot.account import passport, qr_login
from teyvat_copilot.account.device import Device


def _panda(queries: dict[str, list[str]], seen: list | None = None):
    """模拟 panda/qrcode：第 n 次 fetch 发 ticket Tn；query 按 queries[ticket] 依次返回，最后一个一直重复。
    状态：Init / Scanned / Confirmed / expired（retcode -106）/ neterr（连不上）。"""
    fetched = []
    seen = seen if seen is not None else []

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/fetch"):
            fetched.append(1)
            url = f"https://user.mihoyo.com/qr_code_in_game.html?app_id=8&ticket=T{len(fetched)}&biz_key=hk4e_cn"
            return httpx.Response(200, json={"retcode": 0, "data": {"url": url}})
        if req.url.path.endswith("/query"):
            ticket = json.loads(req.content)["ticket"]
            q = queries[ticket]
            stat = q.pop(0) if len(q) > 1 else q[0]
            seen.append((ticket, stat))
            if stat == "neterr":
                raise httpx.ConnectError("boom", request=req)
            if stat == "expired":
                return httpx.Response(200, json={"retcode": -106, "message": "二维码已过期", "data": None})
            payload = {"proto": "Account", "raw": json.dumps({"uid": "42", "token": "GAME_TOKEN"})}
            return httpx.Response(200, json={"retcode": 0, "data": {"stat": stat, "payload": payload}})
        assert req.url.path.endswith("/getTokenByGameToken")
        assert json.loads(req.content) == {"account_id": 42, "game_token": "GAME_TOKEN"}
        return httpx.Response(200, json={"retcode": 0, "data": {
            "user_info": {"aid": "42", "mid": "m42"}, "token": {"token": "v2_STOKEN"}}})

    return httpx.Client(transport=httpx.MockTransport(handler)), fetched


class FakeUI:
    def __init__(self, refresh=("refresh",)):
        self.shown, self.states, self.refresh = [], [], list(refresh)

    def show(self, content):
        self.shown.append(content)

    def status(self, state, text):
        self.states.append((state, text))

    def wait(self, seconds):
        return None

    def wait_refresh(self, seconds):
        return self.refresh.pop(0) if self.refresh else None


def test_qr_poll_raises_on_expired_retcode():
    client, _ = _panda({"T1": ["expired"]})
    with pytest.raises(passport.QrExpired):
        passport.qr_poll(client, "dev", "T1")


def test_wait_confirmed_maps_states_to_chinese():
    client, _ = _panda({"T1": ["Init", "Scanned", "Confirmed"]})
    ui = FakeUI()
    assert qr_login.wait_confirmed(client, "dev", ui, interval=0) == {"uid": "42", "token": "GAME_TOKEN"}
    assert [s for s, _ in ui.states] == ["waiting", "waiting", "scanned", "confirmed"]
    assert "等待扫码" in ui.states[1][1] and "手机上确认" in ui.states[2][1]
    assert "ticket=T1" in ui.shown[0]


def test_network_error_backs_off_then_recovers_or_gives_up():
    client, _ = _panda({"T1": ["neterr", "neterr", "Confirmed"]})
    ui = FakeUI()
    waits = []
    ui.wait = lambda s: waits.append(s)
    assert qr_login.wait_confirmed(client, "dev", ui, interval=0.5, retries=3)["uid"] == "42"
    assert waits == [0.5, 1.0]  # 退避：interval、2×interval
    assert sum(s == "network" for s, _ in ui.states) == 2

    client, _ = _panda({"T1": ["neterr"]})
    with pytest.raises(passport.PassportError, match="网络错误"):
        qr_login.wait_confirmed(client, "dev", FakeUI(), interval=0, retries=2)


def test_expired_refresh_creates_new_qr():
    client, fetched = _panda({"T1": ["Init", "expired"], "T2": ["Scanned", "Confirmed"]})
    ui = FakeUI(refresh=["refresh"])
    assert qr_login.wait_confirmed(client, "dev", ui, interval=0)["token"] == "GAME_TOKEN"
    assert len(fetched) == 2 and "ticket=T2" in ui.shown[1]
    assert ("expired", "二维码已过期，点「刷新二维码」重新获取") in ui.states

    # 不刷新：报过期；页面点取消：QrCancelled
    client, _ = _panda({"T1": ["expired"]})
    with pytest.raises(passport.PassportError, match="过期"):
        qr_login.wait_confirmed(client, "dev", FakeUI(refresh=[]), interval=0)
    client, _ = _panda({"T1": ["expired"]})
    with pytest.raises(qr_login.QrCancelled):
        qr_login.wait_confirmed(client, "dev", FakeUI(refresh=["cancel"]), interval=0)


def test_local_timeout_counts_as_expired():
    client, fetched = _panda({"T1": ["Init"], "T2": ["Confirmed"]})
    ui = FakeUI(refresh=["refresh"])
    assert qr_login.wait_confirmed(client, "dev", ui, interval=0.01, timeout=0.05)["uid"] == "42"
    assert len(fetched) == 2


def test_login_by_qr_exchanges_game_token_and_reports_success():
    client, _ = _panda({"T1": ["Scanned", "Confirmed"]})
    ui = FakeUI()
    acc = passport.login_by_qr(Device(device_fp="fp"), ui, interval=0, client=client)
    assert (acc.aid, acc.mid, acc.stoken, acc.device_fp) == ("42", "m42", "v2_STOKEN", "fp")
    assert ui.states[-1] == ("success", "扫码登录成功")


def _get(url):
    return httpx.get(url, timeout=5)


def test_browser_page_status_refresh_and_cancel():
    seen = []
    client, fetched = _panda({"T1": ["Init", "expired"], "T2": ["Init"]}, seen)
    ui = qr_login.BrowserUI(linger=2)
    opened = []
    assert ui.start(opened.append) is not False and opened == [ui.url]
    result = {}

    def run():
        try:
            with ui:
                result["acc"] = passport.login_by_qr(Device(), ui, interval=0.02, timeout=30, client=client)
        except Exception as e:  # noqa: BLE001
            result["err"] = e

    t = threading.Thread(target=run)
    t.start()

    def wait_state(state):
        for _ in range(250):
            s = _get(ui.url + "/status").json()
            if s["state"] == state:
                return s
            time.sleep(0.02)
        raise AssertionError(f"没等到 {state}：{s}")

    page = _get(ui.url).text
    assert "米游社扫码登录" in page and "/qr.svg" in page
    s = wait_state("expired")
    assert s["version"] == 1 and "过期" in s["text"]
    assert _get(ui.url + "/qr.svg").headers["content-type"] == "image/svg+xml"
    assert _get(ui.url.rsplit("/", 1)[0] + "/wrong/status").status_code == 404

    assert httpx.post(ui.url + "/refresh").status_code == 204  # 一键刷新：后台重新 fetch
    s = wait_state("waiting")
    for _ in range(250):
        if len(fetched) == 2 and ("T2", "Init") in seen:
            break
        time.sleep(0.02)
    assert _get(ui.url + "/status").json()["version"] == 2

    # 结束时状态里不能带任何 token
    assert httpx.post(ui.url + "/cancel").status_code == 204
    s = wait_state("cancelled")
    t.join(5)
    assert isinstance(result["err"], qr_login.QrCancelled)
    assert "GAME_TOKEN" not in json.dumps(s, ensure_ascii=False)


def test_browser_page_success_and_no_token():
    client, _ = _panda({"T1": ["Init", "Scanned", "Confirmed"]})
    ui = qr_login.BrowserUI(linger=2)
    assert ui.start(lambda url: True)
    url = ui.url
    pushed, seen, codes = [], [], []
    cond = threading.Condition()
    stop = threading.Event()

    # 每次 status 都等页面查到这个状态才继续轮询：不依赖时序，慢机器上也不会漏掉 scanned 这类中间状态
    status = ui.status

    def status_seen(state, text):
        status(state, text)
        pushed.append(state)
        with cond:
            assert cond.wait_for(lambda: seen and seen[-1] == state, timeout=10), (state, seen)

    ui.status = status_seen

    def watch():  # 模拟页面每隔一会查一次状态
        while not stop.is_set():
            try:
                s = _get(url + "/status").json()
            except httpx.HTTPError:
                return
            with cond:
                seen.append(s["state"])
                cond.notify_all()
            codes.append("TOKEN" in json.dumps(s))
            if s["state"] == "success":
                return
            time.sleep(0.01)

    t = threading.Thread(target=watch)
    t.start()
    with ui:
        acc = passport.login_by_qr(Device(), ui, interval=0.05, client=client)
    stop.set()
    t.join(5)
    assert acc.stoken == "v2_STOKEN"
    dedup = [x for i, x in enumerate(seen) if i == 0 or x != seen[i - 1]]
    assert dedup == ["waiting", "scanned", "confirmed", "success"]  # 每个状态都看到了，按顺序推进
    assert pushed[-1] == "success" and set(pushed) == set(dedup)
    assert codes and not any(codes)
    with pytest.raises(httpx.HTTPError):  # 结束后服务关掉
        _get(url + "/status")


def test_browser_exit_on_error_marks_page():
    ui = qr_login.BrowserUI(linger=0)
    assert ui.start(lambda url: True)
    ui.status("confirmed", "已确认，正在登录…")  # 已确认后不能再刷新或取消
    assert httpx.post(ui.url + "/refresh").status_code == 409
    assert httpx.post(ui.url + "/cancel").status_code == 409
    with pytest.raises(passport.PassportError), ui:
        raise passport.PassportError("getTokenByGameToken 返回 -1")
    assert ui._state["state"] == "error"


def test_make_ui_falls_back_to_terminal(monkeypatch, tmp_path, capsys):
    monkeypatch.delenv("SSH_CONNECTION", raising=False)
    monkeypatch.delenv("SSH_TTY", raising=False)
    monkeypatch.setattr(qr_login, "_headless", lambda: False)
    assert isinstance(qr_login.make_ui(open_browser=lambda url: False), qr_login.TerminalUI)
    assert "无法打开浏览器" in capsys.readouterr().out
    ui = qr_login.make_ui(open_browser=lambda url: True)
    assert isinstance(ui, qr_login.BrowserUI)
    ui.linger = 0
    ui.__exit__(None, None, None)

    monkeypatch.undo()
    monkeypatch.setenv("SSH_CONNECTION", "1.2.3.4 1 5.6.7.8 22")
    assert isinstance(qr_login.make_ui(open_browser=lambda url: pytest.fail("SSH 下不该开浏览器")),
                      qr_login.TerminalUI)
    assert isinstance(qr_login.make_ui(terminal=True), qr_login.TerminalUI)
    assert isinstance(qr_login.make_ui(image=tmp_path / "qr.png"), qr_login.ImageUI)


def test_terminal_and_image_fallback(tmp_path, monkeypatch, capsys):
    client, _ = _panda({"T1": ["expired"], "T2": ["Confirmed"]})
    ui = qr_login.TerminalUI()
    monkeypatch.setattr("builtins.input", lambda prompt="": "")  # 过期后按回车刷新
    assert qr_login.wait_confirmed(client, "dev", ui, interval=0)["uid"] == "42"
    out = capsys.readouterr().out
    assert out.count("请用米游社 App 扫码") == 2 and "▀" in out

    def eof(prompt=""):
        raise EOFError
    monkeypatch.setattr("builtins.input", eof)
    assert ui.wait_refresh(1) is None

    png, svg = tmp_path / "qr.png", tmp_path / "sub" / "qr.svg"
    qr_login.ImageUI(png).show("https://example.com/?ticket=T1")
    qr_login.ImageUI(svg).show("https://example.com/?ticket=T1")
    assert png.read_bytes().startswith(b"\x89PNG\r\n\x1a\n") and b"<svg" in svg.read_bytes()
    Image = pytest.importorskip("PIL.Image")
    with Image.open(png) as im:
        im.load()
        assert im.size[0] == im.size[1] and im.size[0] % 8 == 0
