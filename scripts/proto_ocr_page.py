#!/usr/bin/env python
"""M0 原型：版面分析(PP-DocLayoutV3 ONNX) + PaddleOCR-VL(MLX) 分区识别 → Markdown。
用法: python scripts/proto_ocr_page.py <image> [--out-dir data/pages/out_sample]
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from layout.doclayout import DocLayoutONNX  # noqa: E402
from layout.reconstruct import paddle_table_to_html  # noqa: E402
from ocr.paddleocr_vl import PaddleOCRVL  # noqa: E402

PROMPT_BY_LABEL = {
    "table": "Table Recognition:",
    "display_formula": "Formula Recognition:",
    "inline_formula": "Formula Recognition:",
    "chart": "Chart Recognition:",
}
HEADINGS = {"doc_title", "paragraph_title"}
SKIP = {"header", "footer", "number", "seal", "footnote", "vision_footnote", "aside_text"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("image")
    ap.add_argument("--out-dir", default="data/pages/out_proto")
    ap.add_argument("--layout-model", default="data/models/pp-doclayoutv3-onnx")
    ap.add_argument("--ocr-model", default="data/models/paddleocr-vl-4bit")
    args = ap.parse_args()

    out_dir = Path(args.out_dir); out_dir.mkdir(parents=True, exist_ok=True)
    assets = out_dir / "assets"; assets.mkdir(exist_ok=True)

    img = Image.open(args.image).convert("RGB")
    W, H = img.size
    t0 = time.perf_counter()
    layout = DocLayoutONNX(args.layout_model)
    boxes = layout.detect(args.image)
    t_layout = time.perf_counter() - t0
    print(f"[layout] {t_layout:.2f}s, {len(boxes)} boxes", file=sys.stderr)

    ocr = PaddleOCRVL(args.ocr_model)
    t_w = time.perf_counter(); ocr.warmup(); print(f"[warmup] {time.perf_counter()-t_w:.2f}s", file=sys.stderr)

    md: list[str] = []
    fig_i = 0
    timings = []
    for b in boxes:
        if b.label in SKIP:
            continue
        x0, y0, x1, y1 = (int(max(0, v)) for v in (b.bbox[0], b.bbox[1], b.bbox[2], b.bbox[3]))
        x1, y1 = min(W, x1), min(H, y1)
        if x1 - x0 < 10 or y1 - y0 < 10:
            continue
        if b.label in {"image", "figure", "header_image", "footer_image"}:
            fig_i += 1
            name = f"figure-{fig_i}.png"
            img.crop((x0, y0, x1, y1)).save(assets / name)
            md.append(f"![figure-{fig_i}](assets/{name})")
            print(f"[figure] {b.label} {[x0,y0,x1,y1]} -> {name}", file=sys.stderr)
            continue
        pad = 6
        crop = img.crop((max(0, x0 - pad), max(0, y0 - pad), min(W, x1 + pad), min(H, y1 + pad)))
        cpath = out_dir / "_crop.png"; crop.save(cpath)
        prompt = PROMPT_BY_LABEL.get(b.label, "OCR:")
        res = ocr.recognize(cpath, prompt, max_tokens=1024, repetition_penalty=1.05)
        timings.append((b.label, res.meta.get("wall_s"), res.meta.get("generation_tokens")))
        text = res.markdown.strip()
        print(f"[ocr] {b.label:<15} {res.meta.get('wall_s')}s tokens={res.meta.get('generation_tokens')} {text[:40]!r}", file=sys.stderr)
        if not text:
            continue
        if b.label == "table":
            md.append(paddle_table_to_html(text))
        elif b.label in HEADINGS:
            md.append("#" * (1 if b.label == "doc_title" else 2) + " " + text.replace("\n", " "))
        elif b.label in {"display_formula", "inline_formula"}:
            md.append(f"$$\n{text}\n$$")
        else:
            md.append(text)
    (out_dir / "page.md").write_text("\n\n".join(md) + "\n", encoding="utf-8")
    print(f"[done] total={time.perf_counter()-t0:.2f}s layout={t_layout:.2f}s timings={timings}", file=sys.stderr)


if __name__ == "__main__":
    main()
