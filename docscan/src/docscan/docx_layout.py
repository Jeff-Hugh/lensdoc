"""基于版面数据（middle_json / structured_content）校正导出 DOCX 的段落排版。

解决 Markdown 无法表达的版式信息：
- 标题/段落居中、段落居右（如落款、签名、日期、短标题）
- 正文首行缩进（中文默认 2 字符）
- 段落段前间距（按原版面块间距估算）
"""
from __future__ import annotations

import difflib
import json
import re
from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Pt

_ALIGN_MAP = {
    "left": WD_ALIGN_PARAGRAPH.LEFT,
    "center": WD_ALIGN_PARAGRAPH.CENTER,
    "right": WD_ALIGN_PARAGRAPH.RIGHT,
    "justify": WD_ALIGN_PARAGRAPH.JUSTIFY,
}

_HEADING_TYPES = {"doc_title", "paragraph_title", "title", "section_header", "chapter_title"}
_CAPTION_TYPES = {"table_caption", "figure_caption", "image_caption", "caption", "table_title", "figure_title"}
_SKIP_TYPES = {"table", "image", "chart", "header", "footer", "page_number", "aside_text", "page_footnote"}
_BODY_TYPES = {"text", "list", "code", "algorithm", "ref_text", "abstract", "content", "equation"}


def _block_text(block: dict) -> str:
    c = block.get("content")
    if isinstance(c, str):
        return c.strip()
    if isinstance(c, list):
        parts = []
        for item in c:
            if isinstance(item, dict):
                parts.append(str(item.get("content") or item.get("text") or ""))
            elif isinstance(item, str):
                parts.append(item)
        return "".join(parts).strip()
    return ""


def _load_pages(doc_dir: Path) -> tuple[list[dict], dict[int, tuple[float, float]]]:
    """读取结构化版面数据，返回 (pages, {page_idx: (width_pt, height_pt)})。"""
    doc_dir = Path(doc_dir)
    dims: dict[int, tuple[float, float]] = {}
    sc = doc_dir / "structured_content.json"
    mj = doc_dir / "middle_json.json"
    if sc.exists():
        try:
            data = json.loads(sc.read_text(encoding="utf-8"))
        except Exception:
            data = None
        if isinstance(data, dict) and data.get("pages"):
            layout = ((data.get("extensions") or {}).get("docvortex_layout") or {}).get("pages") or []
            for pg in layout:
                dims[int(pg.get("page_idx", 0))] = (
                    float(pg.get("width_pt") or 595.0),
                    float(pg.get("height_pt") or 842.0),
                )
            return list(data["pages"]), dims
    if mj.exists():
        try:
            data = json.loads(mj.read_text(encoding="utf-8"))
        except Exception:
            data = None
        if isinstance(data, dict) and data.get("pages"):
            ext = data.get("extensions") or {}
            layout = (ext.get("docvortex_layout") or {}).get("pages") or []
            for pg in layout:
                dims[int(pg.get("page_idx", 0))] = (
                    float(pg.get("width_pt") or 595.0),
                    float(pg.get("height_pt") or 842.0),
                )
            return list(data["pages"]), dims
    return [], dims


def _kind_of(block: dict) -> str:
    t = str(block.get("type") or "").lower()
    if t in _HEADING_TYPES:
        return "heading"
    if t in _CAPTION_TYPES:
        return "caption"
    if t in _BODY_TYPES:
        return "body"
    return ""


def _heading_level(block: dict) -> int:
    t = str(block.get("type") or "").lower()
    if t == "doc_title":
        return 1
    try:
        lvl = int(block.get("level") or 0)
    except Exception:
        lvl = 0
    if lvl <= 0:
        lvl = 2 if t == "paragraph_title" else 1
    return max(1, min(4, lvl))


def extract_layout_hints(doc_dir: Path) -> list[dict] | None:
    """从版面数据提取段落级排版提示（按阅读顺序）。无版面数据返回 None。"""
    pages, dims = _load_pages(doc_dir)
    if not pages:
        return None
    hints: list[dict] = []
    for pi, page in enumerate(pages):
        page_idx = int(page.get("page_idx", pi))
        pw, ph = dims.get(page_idx, (595.0, 842.0))
        blocks = page.get("blocks") or []
        items: list[dict] = []
        for bi, b in enumerate(blocks):
            if not isinstance(b, dict):
                continue
            btype = str(b.get("type") or "").lower()
            if btype in _SKIP_TYPES:
                continue
            kind = _kind_of(b)
            bbox = b.get("bbox") or b.get("poly")
            text = _block_text(b)
            if not text:
                # 图片/表格下的题注单独收集
                for cap in (b.get("captions") or []):
                    if isinstance(cap, dict) and _block_text(cap):
                        items.append({
                            "bbox": cap.get("bbox") or bbox, "text": _block_text(cap),
                            "kind": "caption", "level": 0, "order": (bi, 1),
                        })
                continue
            if not kind:
                continue
            items.append({
                "bbox": bbox, "text": text, "kind": kind,
                "level": _heading_level(b) if kind == "heading" else 0,
                "order": (bi, 0),
            })
        if not items:
            continue
        rects = []
        for it in items:
            bb = it.get("bbox")
            if isinstance(bb, (list, tuple)) and len(bb) >= 4:
                x0, y0, x1, y1 = (float(bb[0]), float(bb[1]), float(bb[2]), float(bb[3]))
                if x0 > x1:
                    x0, x1 = x1, x0
                if y0 > y1:
                    y0, y1 = y1, y0
                it["rect"] = (x0, y0, x1, y1)
                rects.append(it["rect"])
        if not rects:
            continue
        content_left = min(r[0] for r in rects)
        content_right = max(r[2] for r in rects)
        content_w = max(0.05, content_right - content_left)

        # 按纵向位置排序以估算段前间距
        items.sort(key=lambda it: (it.get("rect", (0, 0, 0, 0))[1], it["order"]))

        def _has_row_peer(idx: int) -> bool:
            """同一水平带内是否还有其他并列块（多栏/并排作者等）。"""
            r = items[idx].get("rect")
            if not r:
                return False
            x0, y0, x1, y1 = r
            h = max(1e-4, y1 - y0)
            for j, other in enumerate(items):
                if j == idx:
                    continue
                o = other.get("rect")
                if not o:
                    continue
                ox0, oy0, ox1, oy1 = o
                ov = min(y1, oy1) - max(y0, oy0)
                if ov <= 0.4 * min(h, max(1e-4, oy1 - oy0)):
                    continue
                if ox1 <= x0 + 0.01 or ox0 >= x1 - 0.01:
                    return True
            return False

        prev_y1: float | None = None
        prev_kind: str | None = None
        for ii, it in enumerate(items):
            rect = it.get("rect")
            if not rect:
                continue
            x0, y0, x1, y1 = rect
            w = x1 - x0
            cx = (x0 + x1) / 2
            align = "left"
            # 居中：块中心接近页面中线，左右两侧都有明显留白
            both_margins = (x0 - content_left) >= 0.06 and (content_right - x1) >= 0.06
            peer = _has_row_peer(ii)
            if (not peer and abs(cx - 0.5) <= 0.035 and both_margins
                    and w <= 0.88 * max(content_w, 0.5)):
                align = "center"
            # 居右：右边缘贴近内容右边界，左边缘明显偏右，且不与其它块并排
            elif (not peer and (content_right - x1) <= 0.04
                  and (x0 - content_left) >= 0.42 * content_w and w <= 0.62 * content_w):
                align = "right"
            # 题注默认居中（若没有明显左/右对齐）
            elif it["kind"] == "caption" and w <= 0.85 * content_w:
                align = "center"

            space_before = 0.0
            if prev_y1 is not None:
                gap_pt = max(0.0, (y0 - prev_y1) * ph)
                # 只对正文段落记录显著段前间距，标题间距交给标题样式
                if it["kind"] == "body" and prev_kind == "body" and gap_pt > 1.25 * 11.0:
                    space_before = round(min(gap_pt * 0.55, 24.0), 1)
            prev_y1 = y1
            prev_kind = it["kind"]
            hints.append({
                "text": it["text"],
                "kind": it["kind"],
                "level": it["level"],
                "alignment": align,
                "space_before_pt": space_before,
                "page_idx": page_idx,
            })
    return hints or None


def _norm(text: str) -> str:
    s = re.sub(r"[\s\u3000]+", "", text or "")
    s = re.sub(r"[*_`#>\\]+", "", s)
    s = s.replace("：", ":").replace("，", ",").replace("（", "(").replace("）", ")")
    return s.casefold()


def _has_cjk(text: str) -> bool:
    return any("\u4e00" <= ch <= "\u9fff" for ch in text or "")


def _match_hint(paras: list, hints: list[dict]) -> list[dict | None]:
    """把 DOCX 段落与版面块按文本相似度顺序对齐。"""
    used = [False] * len(hints)
    norm_hints = [_norm(h["text"]) for h in hints]
    result: list[dict | None] = []
    cursor = 0
    for para in paras:
        t = _norm(para.text)
        if not t or len(t) < 2:
            result.append(None)
            continue
        best_idx = -1
        # 优先从游标向后找，保持阅读顺序
        order = list(range(cursor, len(hints))) + list(range(0, cursor))
        # 1) 精确/包含匹配
        for i in order:
            if used[i]:
                continue
            ht = norm_hints[i]
            if not ht:
                continue
            if t == ht or (len(t) >= 6 and (t in ht or ht in t)):
                best_idx = i
                break
        # 2) 相似度匹配（应对标点/空格/公式转换差异）
        if best_idx < 0:
            probe = t[:120]
            best_ratio = 0.0
            for i in order:
                if used[i]:
                    continue
                ht = norm_hints[i]
                if not ht:
                    continue
                a, b = (probe, ht[:120]) if len(probe) <= len(ht) else (ht[:120], probe)
                sm = difflib.SequenceMatcher(None, probe[:100], ht[:100])
                if sm.real_quick_ratio() < 0.72:
                    continue
                ratio = sm.ratio()
                if ratio > best_ratio and ratio >= 0.78:
                    best_ratio = ratio
                    best_idx = i
        if best_idx >= 0:
            used[best_idx] = True
            cursor = best_idx + 1
            result.append(hints[best_idx])
        else:
            result.append(None)
    return result


def _set_alignment(para, align: str) -> None:
    para.paragraph_format.alignment = _ALIGN_MAP.get(align, WD_ALIGN_PARAGRAPH.LEFT)


def apply_docx_layout(docx_path: Path, doc_dir: Path, body_size_pt: float = 11.0,
                      default_indent_pt: float | None = None) -> bool:
    """按原版面提示校正导出的 DOCX（对齐/首行缩进/段前间距）。返回是否做了调整。

    default_indent_pt: 原文档的正文首行缩进（pt）；为 None（扫描件等无排版元数据）时
    对中文正文使用 2 字符缩进。
    """
    hints = extract_layout_hints(doc_dir)
    cjk_indent_pt = round(body_size_pt * 2, 1) if default_indent_pt is None else float(default_indent_pt)
    if not hints:
        return False
    try:
        doc = Document(str(docx_path))
    except Exception:
        return False

    paras = list(doc.paragraphs)
    matched = _match_hint(paras, hints)
    changed = 0

    for para, hint in zip(paras, matched):
        text = para.text.strip()
        if not text:
            continue
        pstyle = ""
        try:
            pstyle = (para.style.name or "").lower()
        except Exception:
            pstyle = ""
        style_id = ""
        try:
            style_id = (para.style.style_id or "").lower()
        except Exception:
            style_id = ""
        is_heading = pstyle.startswith("heading") or style_id.startswith("heading") or pstyle in ("title",)
        is_caption = pstyle in ("image caption", "table caption", "caption") or (hint or {}).get("kind") == "caption"
        is_code = "sourcecode" in style_id or pstyle in ("source code", "verbatim")
        # 列表项：有编号属性，或 pandoc 紧列表 Compact 样式
        is_list = False
        try:
            ppr = para._p.pPr
            is_list = bool(ppr is not None and ppr.numPr is not None)
        except Exception:
            is_list = False
        if not is_list and style_id in ("compact",):
            is_list = True

        align = (hint or {}).get("alignment") or "left"
        if hint is None:
            # 没有匹配到版面块：居中/居右无法判断，只给中文正文补默认首行缩进
            if not (is_heading or is_caption or is_code or is_list) and cjk_indent_pt > 0 and _has_cjk(text) and len(text) >= 12:
                para.paragraph_format.first_line_indent = Pt(cjk_indent_pt)
                changed += 1
            continue

        # 1) 对齐
        if is_heading:
            _set_alignment(para, align)
            changed += 1
        elif is_caption:
            if align in ("center", "right"):
                _set_alignment(para, align)
                changed += 1
        else:
            if align in ("center", "right"):
                _set_alignment(para, align)
                changed += 1

        # 2) 首行缩进
        fmt = para.paragraph_format
        if is_heading or is_caption or is_code or is_list:
            if is_heading or is_caption:
                fmt.first_line_indent = Pt(0)
        elif align in ("center", "right"):
            fmt.first_line_indent = Pt(0)
        else:
            if cjk_indent_pt > 0 and _has_cjk(text) and len(text) >= 12:
                # 中文正文 2 字符首行缩进（模板里可能已设，这里显式写出以覆盖默认/重置）
                fmt.first_line_indent = Pt(cjk_indent_pt)
                changed += 1

        # 3) 段前间距
        sb = float((hint or {}).get("space_before_pt") or 0.0)
        if sb > 0 and not is_heading and not is_caption and not is_list:
            fmt.space_before = Pt(sb)
            changed += 1

    if changed:
        doc.save(str(docx_path))
    return changed > 0
