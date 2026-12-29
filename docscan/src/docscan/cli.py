"""docscan CLI：PDF / 多张图片 → Markdown / DOCX / LaTeX（支持目录批量、每文件单独输出、清理）。"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from .cleanup import cleanup_jobs, default_jobs_dir, default_max_jobs, default_retention_days
from .docx_style import save_style_for_doc
from .exports import export_docx, export_latex, export_markdown
from .mineru_runner import IMAGE_EXTS, parse_to_dir

TIERS = ("flash", "basic", "standard", "advanced")
FORMATS = ("md", "docx", "latex")
ALLOWED_EXTS = {".pdf"} | IMAGE_EXTS


def _is_input(p: Path) -> bool:
    return p.is_file() and p.suffix.lower() in ALLOWED_EXTS and not p.name.startswith(".")


def expand_inputs(raw_inputs: list[Path], recursive: bool = False) -> tuple[list[Path], bool]:
    """展开目录输入；返回 (文件列表, 是否包含目录)。"""
    files: list[Path] = []
    had_dir = False
    for p in raw_inputs:
        if p.is_dir():
            had_dir = True
            it = p.rglob("*") if recursive else p.iterdir()
            for f in sorted(it, key=lambda x: str(x).lower()):
                if f.is_dir():
                    continue
                if _is_input(f):
                    files.append(f)
        elif p.is_file():
            files.append(p)
        else:
            raise SystemExit(f"输入不存在: {p}")
    if not files:
        raise SystemExit("没有找到可解析的文件（支持 .pdf 与常见图片）")
    return files, had_dir


def _safe_stem(p: Path) -> str:
    return re.sub(r"[\\/:*?\"<>|\s]+", "_", p.stem).strip("._") or "document"


def _parse_one(inputs: list[Path], out_dir: Path, name: str, fmts: tuple[str, ...],
               args, export_names: dict[str, Path] | None = None) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    info = parse_to_dir(
        inputs, out_dir,
        tier=args.tier, ocr_mode=args.ocr_mode, pages=args.pages,
        verbose=args.verbose,
    )
    # 从原 PDF 提取排版风格（字体/字号/页边距/行距等），用于生成贴近原文档的 DOCX 模板
    style = save_style_for_doc(out_dir, inputs)
    if style:
        info["docx_style"] = {k: style[k] for k in ("page", "margins_cm", "body") if k in style}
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
    return info


def cmd_parse(args) -> int:
    raw = [Path(p) for p in args.inputs]
    files, had_dir = expand_inputs(raw, recursive=args.recursive)
    out_root = Path(args.output)
    out_root.mkdir(parents=True, exist_ok=True)

    if args.formats == "all":
        fmts = FORMATS
    else:
        fmts = tuple(f.strip().lower() for f in args.formats.split(",") if f.strip())
        for f in fmts:
            if f not in FORMATS:
                raise SystemExit(f"未知导出格式: {f}（可选: {', '.join(FORMATS)} 或 all）")

    # 拆分模式：目录默认逐文件；--split 强制逐文件；--merge 强制合并
    if args.merge and args.split:
        raise SystemExit("--merge 与 --split 不能同时使用")
    split = True if args.split else (had_dir and not args.merge)

    if split:
        if len(files) == 1 and not had_dir:
            # 单个文件无需分批
            split = False
        else:
            print(f"[docscan] 批量模式：{len(files)} 个文件，每个文件单独输出到 {out_root}/<文件名>/")
            summary = {"total": len(files), "done": 0, "failed": 0, "items": []}
            used_dirs: dict[str, int] = {}
            for i, f in enumerate(files, 1):
                stem = _safe_stem(f)
                if stem in used_dirs:
                    used_dirs[stem] += 1
                    stem = f"{stem}-{used_dirs[stem]}"
                else:
                    used_dirs[stem] = 1
                sub = out_root / stem
                print(f"[docscan] ({i}/{len(files)}) {f.name} → {sub}")
                try:
                    info = _parse_one([f], sub, stem, fmts, args)
                    summary["done"] += 1
                    summary["items"].append({"file": str(f), "status": "done", "out_dir": str(sub),
                                             "pages": info.get("pages"), "parse_s": info.get("parse_s"),
                                             "exports": info["exports"]})
                except Exception as e:
                    summary["failed"] += 1
                    summary["items"].append({"file": str(f), "status": "failed", "error": str(e)[-500:]})
                    print(f"[docscan] ✗ 失败: {f.name}: {str(e)[:200]}", file=sys.stderr)
            (out_root / "batch_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"[docscan] 批量完成：成功 {summary['done']} / 失败 {summary['failed']}，汇总: {out_root / 'batch_summary.json'}")
            return 0 if summary["failed"] == 0 else 1

    # 单文档模式（单文件，或多文件合并为一个文档）
    name = args.name or (_safe_stem(files[0]) if len(files) == 1 else "document")
    info = _parse_one(files, out_root, name, fmts, args)
    print(f"[docscan] 输出目录: {out_root}")
    for k, v in info["exports"].items():
        print(f"  - {k}: {v}")
    return 0


def cmd_cleanup(args) -> int:
    jobs_dir = Path(args.jobs_dir) if args.jobs_dir else default_jobs_dir()
    days = args.days if args.days is not None else default_retention_days()
    max_jobs = args.max_jobs if args.max_jobs is not None else default_max_jobs()
    res = cleanup_jobs(jobs_dir, retention_days=days, max_jobs=max_jobs, dry_run=args.dry_run)
    mb = res["freed_bytes"] / 1024 / 1024
    print(f"[cleanup] 目录: {jobs_dir}  保留天数: {days:g}  最大任务数: {max_jobs}  dry_run={res['dry_run']}")
    for d in res["deleted"]:
        print(f"  - 删除 {d['id']} ({d['status']}, {d['size']/1024/1024:.1f}MB): {d['reason']}")
    print(f"[cleanup] 删除 {len(res['deleted'])} 个任务，释放 {mb:.1f}MB，剩余 {res['remaining']} 个")
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="docscan", description="PDF / 多张图片 → Markdown / DOCX / LaTeX（本地 MinerU）")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("parse", help="解析文档并导出（支持目录批量）")
    p.add_argument("inputs", nargs="+", help="PDF/图片文件、多个文件（默认合并为一个文档）或目录")
    p.add_argument("-o", "--output", required=True, help="输出目录")
    p.add_argument("--tier", default="standard", choices=TIERS, help="MinerU 解析档位（默认 standard）")
    p.add_argument("--formats", default="md", help="导出格式：md,docx,latex（逗号分隔）或 all（默认 md）")
    p.add_argument("--name", default="", help="导出文件名（默认取文件名）")
    p.add_argument("--pages", default=None, help="PDF 页码，如 '1-5,8' 或 'all'（默认全部）")
    p.add_argument("--ocr-mode", default="auto", choices=("auto", "ocr", "txt"), help="OCR 模式（默认 auto）")
    p.add_argument("--split", action="store_true", help="每个输入文件单独输出一个文档（--input 为目录时默认开启）")
    p.add_argument("--merge", action="store_true", help="把目录下所有文件合并为一个文档（覆盖默认逐文件）")
    p.add_argument("--recursive", action="store_true", help="目录输入时递归子目录")
    p.add_argument("--reference-docx", default=None, help="DOCX 样式模板（默认 templates/docx/reference.docx）")
    p.add_argument("-v", "--verbose", action="store_true", help="显示 MinerU 原始日志")
    p.set_defaults(func=cmd_parse)

    c = sub.add_parser("cleanup", help="清理历史任务输出（按保留天数与最大任务数）")
    c.add_argument("--jobs-dir", default=None, help="任务目录（默认 data/jobs）")
    c.add_argument("--days", type=float, default=None, help="保留天数（默认 env DOCSCAN_RETENTION_DAYS 或 7；0=不按时间清理）")
    c.add_argument("--max-jobs", type=int, default=None, help="最大任务数（默认 env DOCSCAN_MAX_JOBS 或 100；0=不限制）")
    c.add_argument("--dry-run", action="store_true", help="只显示会删除哪些，不实际删除")
    c.set_defaults(func=cmd_cleanup)
    return ap


def main(argv=None) -> int:
    ap = build_parser()
    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
