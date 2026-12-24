#!/usr/bin/env python
"""启动本地 Web 服务: python scripts/serve.py [--port 8765] [--host 127.0.0.1] [--device 1]"""
import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import uvicorn  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--device", type=int, default=None)
    args = ap.parse_args()
    if args.device is not None:
        import os
        os.environ["TRUMPETFISH_DEVICE"] = str(args.device)
    uvicorn.run("server.app:app", host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
