#!/usr/bin/env python
"""用法: uv run python scripts/run_ocr.py <image> [prompt] [--max-tokens N] [--rep-penalty P] [--out file]"""
import argparse, sys, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from ocr.paddleocr_vl import PaddleOCRVL  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("image")
    ap.add_argument("prompt", nargs="?", default="OCR:")
    ap.add_argument("--model", default="data/models/paddleocr-vl-4bit")
    ap.add_argument("--max-tokens", type=int, default=2048)
    ap.add_argument("--temperature", type=float, default=0.0)
    ap.add_argument("--rep-penalty", type=float, default=1.0)
    ap.add_argument("--out", default="")
    args = ap.parse_args()

    eng = PaddleOCRVL(args.model)
    t = time.perf_counter(); eng.warmup(); print(f"[warmup] {time.perf_counter()-t:.2f}s", file=sys.stderr)
    res = eng.recognize(args.image, args.prompt, max_tokens=args.max_tokens,
                        temperature=args.temperature, repetition_penalty=args.rep_penalty)
    print(res.markdown)
    print("=== meta ===", res.meta, file=sys.stderr)
    if args.out:
        Path(args.out).write_text(res.markdown, encoding="utf-8")


if __name__ == "__main__":
    main()
