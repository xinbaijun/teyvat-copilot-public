#!/bin/zsh
# 真实冒烟测试（不进 pytest）：用本机命令行模型跑 tc config test 和 tc ask。
# 每个后端 2 次真实调用。会改写 data/config.json 的 llm.provider / llm.bin，跑完不还原。
# 用法：tests/smoke_rag.sh [claude] [codex]
set -eu
CLAUDE_BIN=${1:-claude}
CODEX_BIN=${2:-codex}

uv run tc rag build
uv run tc rag search "胡桃 元素战技" --character 胡桃 -k 2

for pair in "claude-cli $CLAUDE_BIN" "codex-cli $CODEX_BIN"; do
  provider=${pair%% *}; bin=${pair#* }
  echo "===== $provider ($bin) ====="
  uv run tc config set llm.provider "$provider" > /dev/null
  uv run tc config set llm.bin "$bin" > /dev/null
  uv run tc config test
  uv run tc ask "胡桃的元素战技有什么效果？" --character 胡桃 -k 3
done
