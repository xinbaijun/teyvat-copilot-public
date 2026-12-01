#!/bin/sh
# 把 dist/TeyvatCopilot.app 做成「拖到应用程序文件夹」的 .dmg：卷里放 .app 和指向 /Applications 的快捷方式。
# 用法：sh packaging/make_dmg.sh <输出的 .dmg 路径> [.app 路径，默认 dist/TeyvatCopilot.app]（先跑完 PyInstaller）
# 只用系统自带的 hdiutil，不依赖 create-dmg 等第三方工具；没有自定义背景图和图标位置（要 Finder 脚本，CI 上不稳定）。
set -eu

OUT=${1:?用法：sh packaging/make_dmg.sh <输出的 .dmg 路径> [.app 路径]}
APP=${2:-dist/TeyvatCopilot.app}
[ -d "$APP" ] || { echo "没找到 $APP，先运行 PyInstaller" >&2; exit 1; }

STAGE=$(mktemp -d)
trap 'rm -rf "$STAGE"' EXIT
# ditto 保留符号链接、扩展属性和 PyInstaller 做的 ad-hoc 签名
ditto "$APP" "$STAGE/TeyvatCopilot.app"
ln -s /Applications "$STAGE/Applications"
rm -f "$OUT"
hdiutil create -volname TeyvatCopilot -srcfolder "$STAGE" -fs HFS+ -format UDZO -imagekey zlib-level=9 -ov "$OUT"
echo "生成了 $OUT"
