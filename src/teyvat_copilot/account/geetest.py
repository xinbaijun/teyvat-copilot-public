"""米游社人机验证（极验 v3 / v4）：由用户本人在浏览器里完成，工具只负责传递结果。

v3 照胡桃（Snap.Hutao.Remastered 的 GeetestService）；v4 照 TeyvatGuide（src/components/func/geetest.vue）：
1. 接口返回 retcode -3101，响应头 x-rpc-aigis 是 {"session_id", "mmt_type", "data": "..."}；
   data 里 use_v4=true 时是极验 v4（gt 即 captcha_id，另有 risk_type），否则是 v3（gt + challenge）；
2. 在本机 127.0.0.1 起一个临时网页加载极验，用默认浏览器打开，用户点完后网页把 getValidate() 的结果 POST 回来；
3. 重发原请求，带上 x-rpc-aigis: session_id;base64(验证结果 JSON)。
   v3：{geetest_challenge, geetest_validate, geetest_seccode}；v4：{captcha_id, lot_number, pass_token, gen_time, captcha_output}。
不做自动识别验证码，也不把验证码转给第三方打码平台。
"""

from __future__ import annotations

import base64
import json
import secrets
import threading
import webbrowser
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PAGE = """<!doctype html><html><head><meta charset="utf-8"><meta name="referrer" content="no-referrer">
<title>米游社人机验证</title>
<style>body{font-family:sans-serif;display:flex;flex-direction:column;align-items:center;margin-top:15vh}</style></head>
<body><h3>teyvat-copilot：请完成米游社人机验证</h3><div id="captcha"></div><p id="msg"></p>
<script src="%(script)s"></script>
<script>
var params = %(params)s, v4 = %(v4)s;
var msg = document.getElementById("msg");
(v4 ? window.initGeetest4 : window.initGeetest)(params, function (c) {
  c.onReady(function () { v4 ? c.showCaptcha() : c.verify(); });
  c.onSuccess(function () {
    fetch("/%(token)s/result", {method: "POST", body: JSON.stringify(c.getValidate())})
      .then(function () { msg.innerText = "验证完成，可以关闭这个页面，回到终端。"; });
  });
  c.onError(function (e) { msg.innerText = "极验出错：" + JSON.stringify(e); });
  if (v4 && c.onClose) c.onClose(function () { msg.innerText = "验证窗口被关闭了，刷新页面重试。"; });
});
</script></body></html>"""
GT_V3 = "https://static.geetest.com/static/js/gt.0.5.2.js"
GT_V4 = "https://static.geetest.com/v4/gt4.js"


class CaptchaCancelled(RuntimeError):
    pass


def geetest_params(session: dict, data: dict) -> tuple[bool, dict]:
    """返回 (是否 v4, initGeetest 参数)。"""
    if data.get("use_v4"):
        return True, {"captchaId": data["gt"], "riskType": data.get("risk_type", ""), "product": "bind",
                      "language": "zho",
                      # App 接口（client_type 2）用 session_id；genshin.py 网页接口用的 mmt_key 在这里会导致 -3102
                      "userInfo": json.dumps({"session_id": session["session_id"]})}
    if "challenge" not in data:
        raise CaptchaCancelled(f"暂不支持这种验证类型：{sorted(data)}，请改用扫码登录")
    return False, {"gt": data["gt"], "challenge": data["challenge"], "new_captcha": True, "product": "bind",
                   "protocol": "https://", "api_server": "api.geetest.com"}


def solve_in_browser(v4: bool, params: dict, timeout: int = 300,
                     open_browser: Callable[[str], object] = webbrowser.open) -> dict:
    """打开本地验证页，等用户完成，返回极验 getValidate() 的结果。"""
    token = secrets.token_urlsafe(16)  # 防止本机其他程序乱 POST
    done = threading.Event()
    result: dict = {}
    page = (PAGE % {"script": GT_V4 if v4 else GT_V3, "params": json.dumps(params), "v4": json.dumps(v4),
                    "token": token}).encode()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            if self.path != f"/{token}":
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(page)

        def do_POST(self):  # noqa: N802
            if self.path != f"/{token}/result":
                self.send_error(404)
                return
            result.update(json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0)))))
            self.send_response(204)
            self.end_headers()
            done.set()

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}/{token}"
    print(f"需要人机验证，已在浏览器打开：{url}\n（没自动打开就手动复制到浏览器，{timeout} 秒内完成）", flush=True)
    open_browser(url)
    try:
        if not done.wait(timeout):
            raise CaptchaCancelled("人机验证超时")
    finally:
        server.shutdown()
        server.server_close()
    return result


V4_FIELDS = ("captcha_id", "lot_number", "pass_token", "gen_time", "captcha_output")


def aigis_header(raw_session: str, solver: Callable[[bool, dict], dict] = solve_in_browser) -> str:
    """把接口返回的 x-rpc-aigis 会话变成重发请求时要带的 x-rpc-aigis 头。"""
    session = json.loads(raw_session)
    v4, params = geetest_params(session, json.loads(session["data"]))
    r = solver(v4, params)
    if v4:
        payload = json.dumps({k: r[k] for k in V4_FIELDS})  # 同 TeyvatGuide / genshin.py
    else:
        payload = json.dumps({"geetest_challenge": r["geetest_challenge"], "geetest_validate": r["geetest_validate"],
                              "geetest_seccode": f"{r['geetest_validate']}|jordan"}, separators=(",", ":"))  # 同胡桃
    return f"{session['session_id']};{base64.b64encode(payload.encode()).decode()}"
