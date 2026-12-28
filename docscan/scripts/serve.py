#!/usr/bin/env python
"""启动 docscan 本地 Web 服务：.venv/bin/python scripts/serve.py [--host 127.0.0.1] [--port 8766]"""
import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


def main():
    import uvicorn
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8766)
    args = ap.parse_args()
    uvicorn.run("docscan.server:app", host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
