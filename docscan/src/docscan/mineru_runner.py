"""调用本地 MinerU 解析 PDF/图片，产出 markdown.md + images/ + json。"""
from __future__ import annotations

import io
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

from PIL import Image
from pypdf import PdfReader, PdfWriter

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff", ".avif"}


def _mineru_cli() -> str:
    exe = Path(sys.executable).parent / "mineru-kit"
    if exe.exists():
        return str(exe)
    side = shutil.which("mineru-kit")
    if side:
        return side
    raise RuntimeError("找不到 mineru-kit，请确认已安装 mineru（uv pip install 'mineru>=4.0,<5'）")


def merge_inputs_to_pdf(inputs: list[Path], out_pdf: Path, img_dpi: int = 200) -> Path:
    """按传入顺序把多个 PDF / 图片合并成一个 PDF（图片一页一张）。"""
    writer = PdfWriter()
    for p in inputs:
        ext = p.suffix.lower()
        if ext == ".pdf":
            for page in PdfReader(str(p)).pages:
                writer.add_page(page)
        elif ext in IMAGE_EXTS:
            img = Image.open(p).convert("RGB")
            buf = io.BytesIO()
            img.save(buf, format="PDF", resolution=img_dpi)
            buf.seek(0)
            for page in PdfReader(buf).pages:
                writer.add_page(page)
        else:
            raise ValueError(f"不支持的输入类型: {p}")
    out_pdf.parent.mkdir(parents=True, exist_ok=True)
    with open(out_pdf, "wb") as f:
        writer.write(f)
    return out_pdf


def _extract_zip(zip_path: Path, out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path) as z:
        z.extractall(out_dir)
    # 有些情况下 zip 里多一层目录，把内容提出来
    md = out_dir / "markdown.md"
    if not md.exists():
        sub = [p for p in out_dir.iterdir() if p.is_dir() and (p / "markdown.md").exists()]
        if sub:
            for child in sub[0].iterdir():
                target = out_dir / child.name
                if target.exists():
                    if target.is_dir():
                        shutil.rmtree(target)
                    else:
                        target.unlink()
                shutil.move(str(child), str(target))
            shutil.rmtree(sub[0], ignore_errors=True)
    if not (out_dir / "markdown.md").exists():
        raise RuntimeError("MinerU 输出中找不到 markdown.md")
    (out_dir / "images").mkdir(exist_ok=True)


def parse_to_dir(
    inputs: list[Path],
    out_dir: Path,
    *,
    tier: str = "standard",
    ocr_mode: str = "auto",
    pages: str | None = None,
    verbose: bool = False,
    log=print,
) -> dict:
    """解析输入（PDF/多图合并为一个文档），把结果解压到 out_dir。返回耗时信息。"""
    inputs = [Path(p).resolve() for p in inputs]
    for p in inputs:
        if not p.exists():
            raise FileNotFoundError(p)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    t0 = time.perf_counter()

    with tempfile.TemporaryDirectory(prefix="docscan_") as td:
        td_path = Path(td)
        if len(inputs) == 1:
            src = inputs[0]
            merged = False
        else:
            src = merge_inputs_to_pdf(inputs, td_path / "combined.pdf")
            merged = True
        log(f"[docscan] 解析 {len(inputs)} 个输入（{'合并为 PDF' if merged else '直接解析'}） tier={tier} ...")
        zip_path = td_path / "out.zip"
        cmd = [
            _mineru_cli(), "parse", str(src),
            "-o", str(zip_path), "--tier", tier, "-f", "zip", "--ocr-mode", ocr_mode,
        ]
        if pages:
            cmd += ["--pages", pages]
        t_parse0 = time.perf_counter()
        if verbose:
            proc = subprocess.Popen(cmd, stdout=sys.stdout, stderr=subprocess.STDOUT, text=True)
            rc = proc.wait()
            err = ""
        else:
            proc = subprocess.run(cmd, capture_output=True, text=True)
            rc = proc.returncode
            err = (proc.stderr or "") + (proc.stdout or "")
        t_parse = time.perf_counter() - t_parse0
        if rc != 0:
            tail = err[-2000:]
            raise RuntimeError(f"MinerU 解析失败 (rc={rc}):\n{tail}")
        _extract_zip(zip_path, out_dir)

    # 页数（从 middle_json 读）
    page_count = None
    try:
        import json
        mj = out_dir / "middle_json.json"
        if mj.exists():
            page_count = len(json.loads(mj.read_text(encoding="utf-8")).get("pages", []))
    except Exception:
        pass
    info = {
        "inputs": [str(p) for p in inputs],
        "merged_pdf": merged,
        "tier": tier,
        "ocr_mode": ocr_mode,
        "pages": page_count,
        "parse_s": round(t_parse, 2),
        "total_s": round(time.perf_counter() - t0, 2),
    }
    log(f"[docscan] 解析完成: {page_count} 页, 耗时 {info['parse_s']}s（总 {info['total_s']}s）")
    return info
