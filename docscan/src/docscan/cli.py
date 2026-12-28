"""docscan CLI：PDF / 多张图片 → Markdown / DOCX / LaTeX。"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .exports import export_docx, export_latex, export_markdown
from .mineru_runner import parse_to_dir

TIERS = ("flash", "basic", "standard", "advanced")
FORMATS = ("md", "docx", "latex")


def cmd_parse(args) -> int:
    inputs = [Path(p) for p in args.inputs]
    out_dir = Path(args.output)
    out_dir.mkdir(parents=True, exist_ok=True)
    name = args.name or (inputs[0].stem if len(inputs) == 1 else "document")

    info = parse_to_dir(
        inputs, out_dir,
        tier=args.tier, ocr_mode=args.ocr_mode, pages=args.pages,
        verbose=args.verbose,
    )

    fmts = FORMATS if args.formats == "all" else tuple(f.strip().lower() for f in args.formats.split(",") if f.strip())
    for f in fmts:
        if f not in FORMATS:
            raise SystemExit(f"未知导出格式: {f}（可选: {', '.join(FORMATS)} 或 all）")
    exports = out_dir / "exports"
    exports.mkdir(exist_ok=True)
    produced = {}
    if "md" in fmts:
        produced["md"] = export_markdown(out_dir, exports / f"{name}.md")
    if "docx" in fmts:
        ref = Path(args.reference_docx) if getattr(args, "reference_docx", None) else None
        produced["docx"] = export_docx(out_dir, exports / f"{name}.docx", reference_doc=ref)
    if "latex" in fmts:
        produced["latex"] = export_latex(out_dir, exports / f"{name}.tex")

    info["exports"] = {k: str(v) for k, v in produced.items()}
    (out_dir / "docscan_meta.json").write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[docscan] 输出目录: {out_dir}")
    for k, v in produced.items():
        print(f"  - {k}: {v}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="docscan", description="PDF / 多张图片 → Markdown / DOCX / LaTeX（本地 MinerU）")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("parse", help="解析文档并导出")
    p.add_argument("inputs", nargs="+", help="输入文件：一个 PDF、一张图片，或多个 PDF/图片（按顺序合并为一个文档）")
    p.add_argument("-o", "--output", required=True, help="输出目录")
    p.add_argument("--tier", default="standard", choices=TIERS, help="MinerU 解析档位（默认 standard）")
    p.add_argument("--formats", default="md", help="导出格式：md,docx,latex（逗号分隔）或 all（默认 md）")
    p.add_argument("--name", default="", help="导出文件名（默认取第一个输入的文件名）")
    p.add_argument("--pages", default=None, help="PDF 页码，如 '1-5,8' 或 'all'（默认全部）")
    p.add_argument("--ocr-mode", default="auto", choices=("auto", "ocr", "txt"), help="OCR 模式（默认 auto）")
    p.add_argument("--reference-docx", default=None, help="DOCX 样式模板（pandoc reference-doc）")
    p.add_argument("-v", "--verbose", action="store_true", help="显示 MinerU 原始日志")
    p.set_defaults(func=cmd_parse)
    return ap


def main(argv=None) -> int:
    ap = build_parser()
    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
