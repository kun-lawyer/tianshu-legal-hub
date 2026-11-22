#!/bin/sh
# 天枢中台安装（macOS）：检查并补齐 Python、Node.js、Git，建虚拟环境装依赖，再交给 工具/安装.py 完成其余配置。
# 用法：双击 安装.command，或在终端运行 sh install.sh [安装.py 的参数，如 --answers 应答.json]
set -e
REPO=$(cd "$(dirname "$0")" && pwd)

confirm() {
  [ "$TIANSHU_YES" = "1" ] && return 0
  printf '%s [Y/n] ' "$1"
  read -r a
  case "$a" in ''|[Yy]*) return 0 ;; *) return 1 ;; esac
}

install_tool() {
  # $1 说明，$2 Homebrew 包名
  if ! command -v brew >/dev/null 2>&1; then
    echo "缺少 $1，本机也没有 Homebrew。请先装 Homebrew（https://brew.sh），或手动安装 $1，再重新运行本脚本。"
    exit 1
  fi
  confirm "缺少 $1，用 Homebrew 安装（brew install $2）？" || { echo "请先安装 $1 再运行本脚本。"; exit 1; }
  brew install "$2"
}

# 版本够不够：$1 命令，$2 最低主版本，$3 最低次版本
version_ok() {
  command -v "$1" >/dev/null 2>&1 || return 1
  v=$("$1" --version 2>&1 | sed -n 's/[^0-9]*\([0-9][0-9]*\)\.\([0-9][0-9]*\).*/\1 \2/p' | head -n 1)
  [ -n "$v" ] || return 1
  set -- $v "$2" "$3"
  [ "$1" -gt "$3" ] || { [ "$1" -eq "$3" ] && [ "$2" -ge "$4" ]; }
}

echo '== 检查运行环境'
PY=python3
version_ok python3 3 10 || { install_tool 'Python 3.10 或更新' python@3.12; PY="$(brew --prefix python@3.12)/bin/python3.12"; }
if ! version_ok node 24 0; then
  install_tool 'Node.js 24 或更新' node@24
  # Homebrew 的 node@24 默认不在 PATH 上
  PATH="$(brew --prefix node@24)/bin:$PATH"; export PATH
  echo "提示：以后在终端里用 node，需把这一行加进 ~/.zshrc：export PATH=\"$(brew --prefix node@24)/bin:\$PATH\""
fi
command -v git >/dev/null 2>&1 || install_tool Git git
echo "   $("$PY" --version)，Node.js $(node --version)，$(git --version)"

echo '== Python 依赖'
VENV="$REPO/.venv"
[ -x "$VENV/bin/python" ] || "$PY" -m venv "$VENV"
"$VENV/bin/python" -m pip install --disable-pip-version-check -q -r "$REPO/requirements.txt" ||
  { echo 'Python 依赖没装上，请看上面的报错。'; exit 1; }

exec "$VENV/bin/python" "$REPO/工具/安装.py" "$@"
