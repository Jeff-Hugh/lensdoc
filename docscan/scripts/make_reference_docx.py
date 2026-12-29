#!/usr/bin/env python
"""生成 docscan 默认 DOCX 参考样式模板：templates/docx/reference.docx
用法：.venv/bin/python scripts/make_reference_docx.py
（A4 / 2.2cm 页边距 / 宋体+Times New Roman 11pt / 1.45 行距；实际文档的样式会按原 PDF 自动生成）
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from docscan.docx_style import build_reference_docx, ensure_base_docx  # noqa: E402

OUT = ROOT / "templates" / "docx" / "reference.docx"


def main():
    ensure_base_docx()  # 缺失时自动用 pandoc 生成 base.docx（模板为生成物，不入库）
    build_reference_docx(None, OUT)
    print("saved", OUT)


if __name__ == "__main__":
    main()
