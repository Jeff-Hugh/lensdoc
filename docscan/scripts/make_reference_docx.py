#!/usr/bin/env python
"""生成 docscan 的 DOCX 参考样式模板：templates/docx/reference.docx
用法：.venv/bin/python scripts/make_reference_docx.py
（以 pandoc 默认 reference.docx 为基底，调整中文正文/标题字体、字号、行距与表格边框）
"""
from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor

ROOT = Path(__file__).resolve().parents[1]
TPL_DIR = ROOT / "templates" / "docx"
BASE = TPL_DIR / "base.docx"
OUT = TPL_DIR / "reference.docx"

LATIN = "Times New Roman"
CJK_BODY = "宋体"
CJK_HEAD = "黑体"


def set_font(style, latin: str, east: str, size: float | None = None,
             bold: bool | None = None, color: tuple[int, int, int] | None = None):
    f = style.font
    f.name = latin
    rpr = style.element.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = OxmlElement("w:rFonts")
        rpr.insert(0, rfonts)
    for attr in ("w:ascii", "w:hAnsi", "w:cs"):
        rfonts.set(qn(attr), latin)
    rfonts.set(qn("w:eastAsia"), east)
    if size is not None:
        f.size = Pt(size)
    if bold is not None:
        f.bold = bold
    if color is not None:
        f.color.rgb = RGBColor(*color)


def set_para(style, *, line_spacing=None, before=None, after=None, first_label=True):
    pf = style.paragraph_format
    if line_spacing is not None:
        pf.line_spacing = line_spacing
    if before is not None:
        pf.space_before = Pt(before)
    if after is not None:
        pf.space_after = Pt(after)


def add_table_borders(style):
    tbl_pr = style.element.find(qn("w:tblPr"))
    if tbl_pr is None:
        tbl_pr = OxmlElement("w:tblPr")
        style.element.append(tbl_pr)
    existing = tbl_pr.find(qn("w:tblBorders"))
    if existing is not None:
        tbl_pr.remove(existing)
    borders = OxmlElement("w:tblBorders")
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        el = OxmlElement(f"w:{edge}")
        el.set(qn("w:val"), "single")
        el.set(qn("w:sz"), "4")
        el.set(qn("w:space"), "0")
        el.set(qn("w:color"), "808080")
        borders.append(el)
    tbl_pr.append(borders)


def main():
    if not BASE.exists():
        raise SystemExit("缺少 templates/docx/base.docx；用 `bin/pandoc --print-default-data-file reference.docx > templates/docx/base.docx` 生成")
    doc = Document(str(BASE))
    st = doc.styles

    # 正文
    normal = st["Normal"]
    set_font(normal, LATIN, CJK_BODY, size=11)
    set_para(normal, line_spacing=1.45, before=0, after=6)

    for name in ("Body Text", "First Paragraph", "Compact", "List Paragraph"):
        try:
            s = st[name]
            set_font(s, LATIN, CJK_BODY, size=11)
            set_para(s, line_spacing=1.45, before=0, after=6)
        except KeyError:
            pass

    # 标题
    heads = {
        "Title": (22, 0, 14),
        "Heading 1": (18, 16, 8),
        "Heading 2": (15, 14, 6),
        "Heading 3": (13, 12, 4),
        "Heading 4": (12, 10, 4),
    }
    for name, (size, before, after) in heads.items():
        try:
            s = st[name]
        except KeyError:
            continue
        set_font(s, "Arial", CJK_HEAD, size=size, bold=True, color=(0x1F, 0x29, 0x37))
        set_para(s, line_spacing=1.25, before=before, after=after)
        s.font.italic = False
        try:
            s.paragraph_format.keep_with_next = True
        except Exception:
            pass

    # 表格 / 图注 / 代码
    for name in ("Table",):
        try:
            add_table_borders(st[name])
        except KeyError:
            pass
    for name in ("Table Caption", "Image Caption"):
        try:
            s = st[name]
            set_font(s, LATIN, CJK_BODY, size=10, color=(0x4B, 0x55, 0x63))
            s.font.italic = False
            set_para(s, before=4, after=8)
            s.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.CENTER
        except KeyError:
            pass
    try:
        s = st["Verbatim Char"]
        set_font(s, "Menlo", CJK_BODY, size=9.5)
    except KeyError:
        pass
    try:
        s = st["Hyperlink"]
        set_font(s, LATIN, CJK_BODY)
        s.font.color.rgb = RGBColor(0x25, 0x63, 0xEB)
    except KeyError:
        pass

    OUT.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(OUT))
    print("saved", OUT)


if __name__ == "__main__":
    main()
