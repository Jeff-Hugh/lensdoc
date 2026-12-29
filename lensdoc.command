#!/bin/bash
# lensdoc 双击启动脚本（macOS）
# 双击后：自动定位项目 → 检查环境 → 找可用端口 → 启动本地服务 → 打开浏览器
# 关闭本终端窗口或按 Ctrl+C 即停止服务。
set -u

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
APP_DIR="$SCRIPT_DIR/docscan"
PY="$APP_DIR/.venv/bin/python"

pause_on_error() {
  echo ""
  echo "按任意键关闭窗口…"
  read -n 1 -s 2>/dev/null || true
}

if [ ! -d "$APP_DIR" ]; then
  echo "❌ 找不到主程序目录：$APP_DIR"
  pause_on_error; exit 1
fi
cd "$APP_DIR" || { pause_on_error; exit 1; }

if [ ! -x "$PY" ]; then
  echo "❌ 未找到 Python 运行环境：$APP_DIR/.venv"
  echo "请先按 README 的「快速开始」创建环境："
  echo "  cd \"$APP_DIR\""
  echo "  uv venv -p 3.12 .venv"
  echo "  uv pip install --python .venv/bin/python -r pyproject.toml"
  pause_on_error; exit 1
fi

# 缺少 pandoc 时自动下载（首次会联网约 36–100MB；不依赖脚本可执行位，zip 下载丢权限也能用）
PANDOC_BUNDLED="$APP_DIR/bin/pandoc"
if [ ! -x "$PANDOC_BUNDLED" ] && ! command -v pandoc >/dev/null 2>&1; then
  echo "未找到 pandoc，正在下载到 docscan/bin/pandoc …"
  SETUP_SCRIPT="$APP_DIR/scripts/setup_pandoc.sh"
  if [ -f "$SETUP_SCRIPT" ]; then
    bash "$SETUP_SCRIPT" || { echo "❌ pandoc 下载失败，请检查网络后重试"; pause_on_error; exit 1; }
  else
    # 极端情况：脚本缺失，直接内联下载 arm64 macOS pandoc
    PANDOC_VER="3.6.4"
    TMPD="$(mktemp -d)"
    OK=0
    for URL in \
      "https://github.com/jgm/pandoc/releases/download/${PANDOC_VER}/pandoc-${PANDOC_VER}-arm64-macOS.zip" \
      "https://gh-proxy.com/https://github.com/jgm/pandoc/releases/download/${PANDOC_VER}/pandoc-${PANDOC_VER}-arm64-macOS.zip"; do
      echo "  尝试下载：$URL"
      if curl -fL --max-time 180 -o "$TMPD/pandoc.zip" "$URL"; then OK=1; break; fi
    done
    if [ "$OK" = "1" ] && unzip -oq "$TMPD/pandoc.zip" -d "$TMPD" 2>/dev/null; then
      mkdir -p "$APP_DIR/bin"
      cp "$TMPD"/pandoc-*/bin/pandoc "$PANDOC_BUNDLED" && chmod +x "$PANDOC_BUNDLED"
      echo "✓ pandoc 已安装：$PANDOC_BUNDLED"
    else
      echo "❌ 自动下载 pandoc 失败（缺少 $SETUP_SCRIPT，且网络下载失败）"
      echo "   请检查网络，或手动下载 pandoc 放到：$PANDOC_BUNDLED"
      rm -rf "$TMPD"; pause_on_error; exit 1
    fi
    rm -rf "$TMPD"
  fi
fi

# 找一个空闲端口（默认 8766，被占用则顺延）
PORT="${DOCSCAN_PORT:-8766}"
TRIES=0
while lsof -nP -iTCP:"$PORT" -sTCP:LISTEN >/dev/null 2>&1; do
  PORT=$((PORT + 1)); TRIES=$((TRIES + 1))
  if [ "$TRIES" -ge 30 ]; then
    echo "❌ 找不到空闲端口（从 ${DOCSCAN_PORT:-8766} 起尝试了 30 个）"; pause_on_error; exit 1
  fi
done

URL="http://127.0.0.1:$PORT"

# 等服务就绪后打开浏览器（可用 LENSDOC_NO_BROWSER=1 跳过）
(
  for _ in $(seq 1 60); do
    if curl -s --max-time 1 -o /dev/null "$URL/api/config"; then
      if [ "${LENSDOC_NO_BROWSER:-0}" != "1" ]; then open "$URL"; fi
      break
    fi
    sleep 0.25
  done
) &

echo "=============================================="
echo "  lensdoc 启动中"
echo "  访问地址: $URL"
echo "  按 Ctrl+C 或关闭本窗口停止服务"
echo "=============================================="
echo ""

"$PY" scripts/serve.py --port "$PORT"
CODE=$?
if [ "$CODE" -ne 0 ]; then
  echo ""
  echo "❌ 服务异常退出（code=$CODE）"
  pause_on_error
fi
exit "$CODE"
