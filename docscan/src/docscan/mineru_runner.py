"""调用本地 MinerU 解析 PDF/图片，产出 markdown.md + images/ + json。"""
from __future__ import annotations

import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path
from typing import Callable

from PIL import Image, ImageOps
from pypdf import PdfReader, PdfWriter

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff", ".avif", ".heic"}

_RE_WINDOW = re.compile(rb"pages (\d+)-(\d+)/(\d+)")
_RE_TQDM = re.compile(rb"(\d+)/(\d+)\s*\[")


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
            # 应用 EXIF 方向（手机/相机照片常见），否则合并成 PDF 后方向会丢
            img = ImageOps.exif_transpose(Image.open(p)).convert("RGB")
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


def _stream_output(proc: subprocess.Popen, progress_cb: Callable | None, verbose: bool) -> tuple[str, float]:
    """读取子进程输出，解析进度；返回 (日志尾部, 最大进度 0~1)。"""
    tail_parts: list[str] = []
    buf = b""
    best = 0.0
    fd = proc.stdout.fileno()
    while True:
        chunk = os.read(fd, 4096)
        if not chunk:
            break
        buf += chunk
        while True:
            idx = -1
            for sep in (b"\r", b"\n"):
                i = buf.find(sep)
                if i != -1 and (idx == -1 or i < idx):
                    idx = i
            if idx == -1:
                break
            raw, buf = buf[:idx], buf[idx + 1:]
            if not raw:
                continue
            if verbose:
                try:
                    print(raw.decode(errors="replace"), flush=True)
                except Exception:
                    pass
            tail_parts.append(raw.decode(errors="replace"))
            if len(tail_parts) > 200:
                tail_parts = tail_parts[-100:]
            ratio = None
            m = _RE_WINDOW.search(raw)
            if m:
                try:
                    ratio = min(1.0, int(m.group(2)) / max(1, int(m.group(3))))
                except Exception:
                    ratio = None
            if ratio is None:
                m = _RE_TQDM.search(raw)
                if m:
                    try:
                        ratio = min(1.0, int(m.group(1)) / max(1, int(m.group(2))))
                    except Exception:
                        ratio = None
            if ratio is not None and ratio > best:
                best = ratio
                if progress_cb:
                    progress_cb(10 + ratio * 72, f"解析中 {int(ratio * 100)}%")
    if buf:
        tail_parts.append(buf.decode(errors="replace"))
    return "\n".join(tail_parts), best


def parse_to_dir(
    inputs: list[Path],
    out_dir: Path,
    *,
    tier: str = "standard",
    ocr_mode: str = "auto",
    pages: str | None = None,
    verbose: bool = False,
    log=print,
    progress_cb: Callable[[float, str], None] | None = None,
) -> dict:
    """解析输入（PDF/多图合并为一个文档），把结果解压到 out_dir。

    progress_cb(percent, stage_text)：解析阶段 10~82，解压/收尾 82~85。
    """
    inputs = [Path(p).resolve() for p in inputs]
    for p in inputs:
        if not p.exists():
            raise FileNotFoundError(p)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    t0 = time.perf_counter()
    if progress_cb:
        progress_cb(2, "准备输入")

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
        if progress_cb:
            progress_cb(8, "加载 MinerU 模型")
        t_parse0 = time.perf_counter()
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, bufsize=0)
        err, _ = _stream_output(proc, progress_cb, verbose)
        rc = proc.wait()
        t_parse = time.perf_counter() - t_parse0
        if rc != 0:
            raise RuntimeError(f"MinerU 解析失败 (rc={rc}):\n{err[-2000:]}")
        if progress_cb:
            progress_cb(84, "解压解析结果")
        _extract_zip(zip_path, out_dir)

    page_count = None
    try:
        mj = out_dir / "middle_json.json"
        if mj.exists():
            page_count = len(json.loads(mj.read_text(encoding="utf-8")).get("pages", []))
    except Exception:
        pass
    if progress_cb:
        progress_cb(86, "解析完成")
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
