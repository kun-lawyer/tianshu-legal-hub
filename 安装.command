#!/bin/sh
# macOS 上双击运行。第一次双击若提示「无法验证开发者」，在访达里按住 control 点它选「打开」，或在终端运行 sh install.sh
cd "$(dirname "$0")" || exit 1
sh ./install.sh "$@"
printf '\n按回车关闭窗口……'
read -r _
