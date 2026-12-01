#!/bin/sh
# 冒烟测试：用打好的程序起网页版（tc ui --no-browser），访问首页、用一次性链接换会话、调一个要登录的接口，然后停掉。
# 用法：sh packaging/smoke_serve.sh <打包后的可执行文件>（.github/workflows/release.yml 在 macOS / Linux 上用；Windows 见 smoke_serve.ps1）
# 数据目录用 TC_DATA_DIR（没设时用临时目录），不碰用户目录。只用 curl，不打印一次性 token。
set -eu

EXE=${1:?用法：sh packaging/smoke_serve.sh <可执行文件>}
TMP=$(mktemp -d)
export TC_DATA_DIR=${TC_DATA_DIR:-$TMP/data}
"$EXE" ui --no-browser > "$TMP/ui.log" 2>&1 &
PID=$!
trap 'kill $PID 2>/dev/null || true; rm -rf "$TMP"' EXIT

URL=
i=0
while [ -z "$URL" ]; do
  URL=$(grep -Eo 'http://127\.0\.0\.1:[0-9]+/#/auth\?t=[A-Za-z0-9_-]+' "$TMP/ui.log" | head -1 || true)
  i=$((i + 1))
  if [ $i -gt 150 ] || ! kill -0 $PID 2>/dev/null; then
    echo "tc ui 30 秒内没打印出链接：" >&2; sed 's/t=[A-Za-z0-9_-]*/t=***/' "$TMP/ui.log" >&2; exit 1
  fi
  sleep 0.2
done
BASE=${URL%%/#*}
TOKEN=${URL##*t=}
until curl -fs -o /dev/null "$BASE/"; do
  i=$((i + 1)); [ $i -gt 300 ] && { echo "$BASE/ 一直连不上" >&2; exit 1; }
  sleep 0.2
done

fail() { echo "失败：$*" >&2; exit 1; }
code() { curl -s -o "$TMP/body" -w '%{http_code}' "$@"; }
[ "$(code "$BASE/")" = 200 ] && grep -qi '<html' "$TMP/body" || fail "GET / 不是页面"
grep -q 'id="app"' "$TMP/body" || fail "GET / 不是构建好的前端（没有 #app）"
[ "$(code "$BASE/api/session")" = 401 ] || fail "没登录的 /api/session 应该是 401"
[ "$(code -c "$TMP/cookies" -H "Origin: $BASE" -H 'Content-Type: application/json' -d "{\"token\":\"$TOKEN\"}" \
  "$BASE/api/auth")" = 200 ] || fail "POST /api/auth 换会话失败"
[ "$(code -b "$TMP/cookies" "$BASE/api/session")" = 200 ] || fail "有会话的 /api/session 不是 200"
[ "$(code -b "$TMP/cookies" "$BASE/api/accounts")" = 200 ] || fail "GET /api/accounts 不是 200"
echo "网页版正常：${BASE}（首页、换会话、/api/session、/api/accounts）"
