#!/usr/bin/env python
"""生成 docscan 默认 DOCX 参考样式模板：templates/docx/reference.docx
用法：.venv/bin/python scripts/make_reference_docx.py
（A4 / 2.2cm 页边距 / 宋体+Times New Roman 11pt / 1.45 行距；实际文档的样式会按原 PDF 自动生成）
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from docscan.docx_style import BASE_DOCX, build_reference_docx  # noqa: E402

OUT = ROOT / "templates" / "docx" / "reference.docx"


def main():
    if not BASE_DOCX.exists():
        raise SystemExit("缺少 templates/docx/base.docx；用 `bin/pandoc --print-default-data-file reference.docx > templates/docx/base.docx` 生成")
    build_reference_docx(None, OUT)
    print("saved", OUT)


if __name__ == "__main__":
    main()
