#!/usr/bin/env bash
# 下载 arm64 macOS pandoc 到 docscan/bin/pandoc（GitHub 慢时走 gh-proxy 镜像）
set -euo pipefail
VER="${1:-3.6.4}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DEST="$ROOT/bin/pandoc"
if [ -x "$DEST" ]; then echo "pandoc already exists: $DEST"; exit 0; fi
TMP="$(mktemp -d)"
URLS=(
  "https://github.com/jgm/pandoc/releases/download/${VER}/pandoc-${VER}-arm64-macOS.zip"
  "https://gh-proxy.com/https://github.com/jgm/pandoc/releases/download/${VER}/pandoc-${VER}-arm64-macOS.zip"
)
for u in "${URLS[@]}"; do
  echo "trying $u"
  if curl -fL --max-time 120 -o "$TMP/pandoc.zip" "$u"; then break; fi
done
unzip -oq "$TMP/pandoc.zip" -d "$TMP"
mkdir -p "$ROOT/bin"
cp "$TMP"/pandoc-*/bin/pandoc "$DEST"
chmod +x "$DEST"
rm -rf "$TMP"
"$DEST" --version | head -2
