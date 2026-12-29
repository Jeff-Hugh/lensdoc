"""导出层：Markdown / DOCX / LaTeX（基于 pandoc）。"""
from __future__ import annotations

import os
import re
import shutil
import tempfile
import zipfile
from pathlib import Path

from PIL import Image

_ROOT = Path(__file__).resolve().parents[2]
_BUNDLED_PANDOC = _ROOT / "bin" / "pandoc"
if _BUNDLED_PANDOC.exists() and os.access(_BUNDLED_PANDOC, os.X_OK):
    os.environ.setdefault("PYPANDOC_PANDOC", str(_BUNDLED_PANDOC))

_MD_IMG_RE = re.compile(r"(images/[^)\s\"']+)\.webp")
DEFAULT_REFERENCE_DOCX = _ROOT / "templates" / "docx" / "reference.docx"


def _md_with_png_links(doc_dir: Path) -> str:
    text = (doc_dir / "markdown.md").read_text(encoding="utf-8")
    return _MD_IMG_RE.sub(r"\1.png", text)


def ensure_export_images(doc_dir: Path, images_dir: Path) -> None:
    """把 MinerU 的 images/ 转存到导出目录（webp → png，其余原样复制）。"""
    src = doc_dir / "images"
    images_dir.mkdir(parents=True, exist_ok=True)
    if not src.exists():
        return
    for f in src.iterdir():
        if not f.is_file():
            continue
        if f.suffix.lower() == ".webp":
            png = images_dir / (f.stem + ".png")
            if not png.exists():
                Image.open(f).convert("RGBA").save(png)
        else:
            target = images_dir / f.name
            if not target.exists():
                shutil.copy2(f, target)


def ensure_markdown(doc_dir: Path, md_path: Path, regenerate: bool = False) -> Path:
    """确保 markdown 存在并带 png 图片链接（默认保留已编辑内容；regenerate=True 从原始 markdown.md 重新生成）。"""
    md_path = Path(md_path)
    md_path.parent.mkdir(parents=True, exist_ok=True)
    ensure_export_images(doc_dir, md_path.parent / "images")
    if regenerate or not md_path.exists():
        md_path.write_text(_md_with_png_links(doc_dir), encoding="utf-8")
    return md_path


def export_markdown(doc_dir: Path, out_file: Path) -> Path:
    """导出 Markdown（图片为 png，位于同级 images/）+ 打包 zip。返回 zip 路径。"""
    out_file = Path(out_file)
    md = ensure_markdown(doc_dir, out_file)
    zip_path = out_file.with_suffix(".md_assets.zip")
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
        z.write(md, md.name)
        images = md.parent / "images"
        if images.exists():
            for f in images.rglob("*"):
                if f.is_file():
                    z.write(f, f.relative_to(md.parent))
    return zip_path


def export_docx(doc_dir: Path, out_file: Path, reference_doc: Path | None = None) -> Path:
    import pypandoc

    out_file = Path(out_file)
    out_file.parent.mkdir(parents=True, exist_ok=True)
    md = ensure_markdown(doc_dir, out_file.with_suffix(".md"))
    extra = [
        "-f", "markdown+tex_math_dollars+pipe_tables+raw_html+implicit_figures",
        "--resource-path", str(md.parent),
    ]
    if reference_doc is None:
        # 优先使用按原 PDF 排版生成的参考模板（docscan_reference.docx），否则用默认模板
        try:
            from .docx_style import reference_for_docdir
            reference_doc = reference_for_docdir(doc_dir)
        except Exception:
            reference_doc = None
        if reference_doc is None:
            try:
                from .docx_style import ensure_default_reference
                reference_doc = ensure_default_reference()
            except Exception:
                reference_doc = DEFAULT_REFERENCE_DOCX if DEFAULT_REFERENCE_DOCX.exists() else None
    if reference_doc and Path(reference_doc).exists():
        extra += ["--reference-doc", str(Path(reference_doc))]
    pypandoc.convert_file(str(md), "docx", outputfile=str(out_file), extra_args=extra)
    # 用版面数据校正对齐/首行缩进/段前间距（Markdown 无法表达的部分）
    try:
        from .docx_layout import apply_docx_layout
        body_size = 11.0
        default_indent: float | None = None
        sf = Path(doc_dir) / "docscan_style.json"
        if sf.exists():
            import json as _json
            try:
                st = _json.loads(sf.read_text(encoding="utf-8"))
                body = st.get("body") or {}
                body_size = float(body.get("size_pt") or 11.0)
                if body.get("first_line_indent_pt") is not None:
                    default_indent = float(body["first_line_indent_pt"])
            except Exception:
                pass
        apply_docx_layout(out_file, Path(doc_dir), body_size_pt=body_size,
                          default_indent_pt=default_indent)
    except Exception:
        pass
    return out_file


def export_latex(doc_dir: Path, out_file: Path) -> Path:
    import pypandoc

    out_file = Path(out_file)
    out_file.parent.mkdir(parents=True, exist_ok=True)
    md = ensure_markdown(doc_dir, out_file.with_suffix(".md"))
    extra = [
        "-s",
        "-f", "markdown+tex_math_dollars+pipe_tables+raw_html+implicit_figures",
        "-t", "latex",
        "-V", "documentclass=ctexart",
        "-V", "geometry:margin=2cm",
        "-V", "fontsize=11pt",
        "-V", "colorlinks=true",
        "--resource-path", str(md.parent),
    ]
    pypandoc.convert_file(str(md), "latex", outputfile=str(out_file), extra_args=extra)
    return out_file
