#!/usr/bin/env python
"""启动 docscan 本地 Web 服务。

用法：
  .venv/bin/python scripts/serve.py                       # 仅本机 127.0.0.1:8766
  .venv/bin/python scripts/serve.py --host 0.0.0.0 --token 我的口令   # 局域网访问 + 令牌
环境变量：DOCSCAN_TOKEN（等价 --token）、DOCSCAN_RETENTION_DAYS（默认 7）、
         DOCSCAN_MAX_JOBS（默认 100）、DOCSCAN_CLEAN_INTERVAL_H（默认 1）
"""
import argparse
import os
import socket
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


def _lan_ip() -> str | None:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return None


def main():
    import uvicorn
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8766)
    ap.add_argument("--token", default=None, help="访问令牌（不填则用环境变量 DOCSCAN_TOKEN；都没有则不鉴权）")
    args = ap.parse_args()

    if args.token is not None:
        os.environ["DOCSCAN_TOKEN"] = args.token.strip()

    token_on = bool(os.environ.get("DOCSCAN_TOKEN", "").strip())
    lan = args.host not in ("127.0.0.1", "localhost", "::1")
    if lan and not token_on:
        print("[docscan] ⚠ 正在监听局域网地址但未设置访问令牌（--token 或 DOCSCAN_TOKEN），局域网内任何人都能访问！", file=sys.stderr)
    print(f"[docscan] 本地访问: http://127.0.0.1:{args.port}")
    if lan:
        ip = _lan_ip()
        if ip:
            print(f"[docscan] 局域网访问: http://{ip}:{args.port}  （鉴权: {'已开启（令牌）' if token_on else '未开启'}）")
    uvicorn.run("docscan.server:app", host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
