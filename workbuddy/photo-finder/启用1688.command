#!/bin/bash
set -eu
cd -- "$(dirname -- "$0")"
printf '%s\n' '请先自行在 1688 官方页确认本项目可用的只读图搜权限和调用额度。'
printf '%s\n' '官方授权入口：https://clawhub.1688.com/'
if ! command -v python3 >/dev/null; then
  printf '%s\n' '本机没有 Python 3，未配置、未联网。请先完成 WorkBuddy 的本地 Python 环境配置。'
  exit 1
fi
if ! python3 -c 'from PIL import Image' >/dev/null 2>&1; then
  printf '%s\n' '本机 Python 还没有 Pillow 图片处理组件。请先由维护者在同一 Python 环境安装 Pillow，未配置、未联网。'
  exit 1
fi
python3 -B skills/1688-photo-finder/scripts/photo_entry.py setup
printf '%s\n' '关闭此窗口后返回 WorkBuddy。'
