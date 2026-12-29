"""从原 PDF 提取排版风格（字体/字号/页面/页边距/行距/首行缩进/对齐），生成贴近原文档的 DOCX 参考模板。"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from collections import Counter, defaultdict
from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

ROOT = Path(__file__).resolve().parents[2]
TPL_DIR = ROOT / "templates" / "docx"
BASE_DOCX = TPL_DIR / "base.docx"
DEFAULT_REFERENCE_DOCX = TPL_DIR / "reference.docx"


def _find_pandoc() -> str | None:
    """查找 pandoc：优先 docscan/bin/pandoc，其次 PATH 中的 pandoc。"""
    for cand in (ROOT / "bin" / "pandoc", shutil.which("pandoc")):
        if cand and Path(cand).exists() and os.access(cand, os.X_OK):
            return str(cand)
    return None


def ensure_base_docx() -> Path:
    """确保 templates/docx/base.docx 存在（模板是生成物，不入库）；缺失时用 pandoc 生成。"""
    if BASE_DOCX.exists() and BASE_DOCX.stat().st_size > 0:
        return BASE_DOCX
    pandoc = _find_pandoc()
    if not pandoc:
        raise RuntimeError(
            "缺少 docscan/bin/pandoc。请先运行 scripts/setup_pandoc.sh 安装 pandoc，"
            "或把 pandoc 加入 PATH 后重试"
        )
    TPL_DIR.mkdir(parents=True, exist_ok=True)
    with open(BASE_DOCX, "wb") as f:
        subprocess.run([pandoc, "--print-default-data-file", "reference.docx"],
                       stdout=f, check=True)
    return BASE_DOCX


def ensure_default_reference() -> Path:
    """确保默认中文样式模板 templates/docx/reference.docx 存在（缺失时自动生成）。"""
    if DEFAULT_REFERENCE_DOCX.exists() and DEFAULT_REFERENCE_DOCX.stat().st_size > 0:
        return DEFAULT_REFERENCE_DOCX
    build_reference_docx(None, DEFAULT_REFERENCE_DOCX)
    return DEFAULT_REFERENCE_DOCX

DEFAULTS = {
    "page": {"width_cm": 21.0, "height_cm": 29.7},
    "margins_cm": {"left": 2.2, "right": 2.2, "top": 2.2, "bottom": 2.2},
    "body": {
        "latin_font": "Times New Roman", "east_font": "宋体", "size_pt": 11.0,
        "color": "#1F2937", "line_spacing": 1.45, "space_after_pt": 6.0,
        "first_line_indent_pt": 22.0, "alignment": "justify",
    },
    "headings": {
        "1": {"size_pt": 18.0, "latin_font": "Arial", "east_font": "黑体", "bold": True, "alignment": "center"},
        "2": {"size_pt": 15.0, "latin_font": "Arial", "east_font": "黑体", "bold": True, "alignment": "left"},
        "3": {"size_pt": 13.0, "latin_font": "Arial", "east_font": "黑体", "bold": True, "alignment": "left"},
        "4": {"size_pt": 12.0, "latin_font": "Arial", "east_font": "黑体", "bold": True, "alignment": "left"},
    },
}

_ALIGN = {"left": WD_ALIGN_PARAGRAPH.LEFT, "center": WD_ALIGN_PARAGRAPH.CENTER,
          "right": WD_ALIGN_PARAGRAPH.RIGHT, "justify": WD_ALIGN_PARAGRAPH.JUSTIFY}


# ---------------- python-docx helpers ----------------
def set_style_font(style, latin: str, east: str, size: float | None = None,
                   bold: bool | None = None, color: str | tuple[int, int, int] | None = None):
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
    if color:
        if isinstance(color, str):
            color = color.lstrip("#")
            color = tuple(int(color[i:i + 2], 16) for i in (0, 2, 4))
        f.color.rgb = RGBColor(*color)


def set_style_para(style, *, line_spacing=None, before=None, after=None,
                   first_line_indent=None, alignment=None):
    pf = style.paragraph_format
    if line_spacing is not None:
        pf.line_spacing = line_spacing
    if before is not None:
        pf.space_before = Pt(before)
    if after is not None:
        pf.space_after = Pt(after)
    if first_line_indent is not None:
        pf.first_line_indent = Pt(first_line_indent)
    if alignment is not None:
        pf.alignment = _ALIGN.get(alignment, WD_ALIGN_PARAGRAPH.LEFT)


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


def build_reference_docx(style: dict | None, out_path: Path, base: Path | None = None) -> Path:
    """按排版风格生成 pandoc reference.docx（style=None 时用默认 A4/中文样式）。"""
    base = Path(base) if base else ensure_base_docx()
    if not base.exists():
        base = ensure_base_docx()
    st = copy_style(DEFAULTS)
    if style:
        _deep_merge(st, style)

    doc = Document(str(base))
    # 页面尺寸与页边距
    for sec in doc.sections:
        sec.page_width = Cm(float(st["page"]["width_cm"]))
        sec.page_height = Cm(float(st["page"]["height_cm"]))
        m = st["margins_cm"]
        sec.left_margin = Cm(float(m["left"]))
        sec.right_margin = Cm(float(m["right"]))
        sec.top_margin = Cm(float(m["top"]))
        sec.bottom_margin = Cm(float(m["bottom"]))

    body = st["body"]
    styles = doc.styles

    def body_font(s):
        set_style_font(s, body["latin_font"], body["east_font"], body["size_pt"], color=body["color"])

    for name in ("Normal", "Body Text", "First Paragraph", "Compact", "List Paragraph"):
        try:
            s = styles[name]
        except KeyError:
            continue
        body_font(s)
        if name != "Compact":
            set_style_para(s, line_spacing=body["line_spacing"], before=0, after=body["space_after_pt"],
                           first_line_indent=body["first_line_indent_pt"], alignment=body["alignment"])
        else:
            # Compact：列表/表格单元格，不缩进、左对齐、行距紧凑
            set_style_para(s, line_spacing=1.15, before=0, after=2, first_line_indent=0, alignment="left")

    hd = st["headings"]
    for i in (1, 2, 3, 4):
        cfg = hd.get(str(i), DEFAULTS["headings"][str(i)])
        try:
            s = styles[f"Heading {i}"]
        except KeyError:
            continue
        set_style_font(s, cfg["latin_font"], cfg["east_font"], cfg["size_pt"],
                       bold=bool(cfg.get("bold", True)), color=body["color"])
        s.font.italic = False
        set_style_para(s, line_spacing=1.25, before=14 if i == 1 else (12 if i == 2 else 8),
                       after=8 if i <= 2 else 4, first_line_indent=0,
                       alignment=cfg.get("alignment", "left"))
        try:
            s.paragraph_format.keep_with_next = True
        except Exception:
            pass
    try:
        title = styles["Title"]
        set_style_font(title, hd["1"]["latin_font"], hd["1"]["east_font"], hd["1"]["size_pt"], bold=True, color=body["color"])
        set_style_para(title, line_spacing=1.2, before=0, after=10, first_line_indent=0, alignment=hd["1"].get("alignment", "left"))
    except KeyError:
        pass

    try:
        add_table_borders(styles["Table"])
    except KeyError:
        pass
    for name in ("Table Caption", "Image Caption"):
        try:
            s = styles[name]
            set_style_font(s, body["latin_font"], body["east_font"], max(8.0, body["size_pt"] - 1.0), color="#4B5563")
            s.font.italic = False
            set_style_para(s, before=4, after=8, alignment="center")
        except KeyError:
            pass
    try:
        set_style_font(styles["Verbatim Char"], "Menlo", body["east_font"], size=max(8.5, body["size_pt"] - 1.5))
    except KeyError:
        pass
    try:
        hl = styles["Hyperlink"]
        set_style_font(hl, body["latin_font"], body["east_font"])
        hl.font.color.rgb = RGBColor(0x25, 0x63, 0xEB)
    except KeyError:
        pass

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(out_path))
    return out_path


def copy_style(d: dict) -> dict:
    out = {}
    for k, v in d.items():
        out[k] = copy_style(v) if isinstance(v, dict) else v
    return out


def _deep_merge(base: dict, override: dict) -> None:
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _deep_merge(base[k], v)
        else:
            base[k] = v


# ---------------- 从 PDF 提取排版风格 ----------------
def _strip_subset(font: str) -> str:
    return re.sub(r"^[A-Z]{6}\+", "", font or "").strip()


def map_fonts(raw: str) -> tuple[str, str]:
    """把 PDF 内部字体名映射为 (拉丁字体, 中日韩字体)。"""
    name = _strip_subset(raw)
    r = name.lower()
    # 常见西文字体直接保留
    if "times" in r or "nimbusrom" in r or "termes" in r or "roman" in r and "sans" not in r:
        latin = "Times New Roman"
    elif "courier" in r or "mono" in r or "consola" in r or "menlo" in r:
        latin = "Courier New"
    elif any(k in r for k in ("helv", "arial", "calibri", "verdana", "segoe", "sans")):
        latin = "Arial"
    elif re.fullmatch(r"[A-Za-z0-9 \-]+", name) and name:
        latin = name
    else:
        latin = "Times New Roman"
    # 中日韩字体
    if any(k in r for k in ("song", "simsun", "宋", "stsong", "ming", "mincho")):
        east = "宋体"
    elif any(k in r for k in ("kai", "楷")):
        east = "楷体"
    elif any(k in r for k in ("fang", "仿宋")):
        east = "仿宋"
    elif any(k in r for k in ("yahei", "微软雅黑")):
        east = "微软雅黑"
    elif any(k in r for k in ("hei", "simhei", "黑", "pingfang", "stheiti", "hiragino")):
        east = "黑体"
    elif any("\u4e00" <= ch <= "\u9fff" for ch in name):
        east = name
    else:
        east = "黑体" if latin == "Arial" and any(k in r for k in ("bold", "medi", "demi", "sans")) else ("宋体" if latin == "Times New Roman" else "宋体")
    return latin, east


def _hex_color(color_int: int) -> str:
    return "#{:06X}".format(int(color_int) & 0xFFFFFF)


def extract_style(inputs: list[Path]) -> dict | None:
    """从输入中的 PDF 提取排版风格；没有可提取的原生文本（扫描件/纯图片）返回 None。"""
    import pymupdf

    pdf_path = next((Path(p) for p in inputs if Path(p).suffix.lower() == ".pdf" and Path(p).exists()), None)
    if pdf_path is None:
        return None
    try:
        doc = pymupdf.open(str(pdf_path))
    except Exception:
        return None
    n = doc.page_count
    if n == 0:
        return None
    try:
        W, H = doc[0].rect.width, doc[0].rect.height
        sample_n = min(8, n)
        body_bucket_chars: Counter = Counter()      # round(size) -> chars（前 4 页）
        size_chars_all: Counter = Counter()          # 0.1pt 精度，全部采样页
        font_chars_by_size: dict[float, Counter] = defaultdict(Counter)
        color_by_size: dict[float, Counter] = defaultdict(Counter)
        line_size_counts: Counter = Counter()
        blocks_info = []                             # {page, W, H, bbox, lines:[{x0,x1,y0,y1,size,centered}]}
        total_text_chars = 0

        for pi in range(sample_n):
            page = doc[pi]
            pw, ph = page.rect.width, page.rect.height
            data = page.get_text("dict")
            for b in data.get("blocks", []):
                if b.get("type") != 0:
                    continue
                lines_raw = b.get("lines", [])
                lines = []
                for l in lines_raw:
                    spans = [s for s in l.get("spans", []) if s.get("text", "").strip()]
                    if not spans:
                        continue
                    txt_len = sum(len(s["text"].strip()) for s in spans)
                    sz = sum(s["size"] * len(s["text"].strip()) for s in spans) / max(1, txt_len)
                    sz_r = round(sz, 1)
                    if pi < 4:
                        body_bucket_chars[round(sz)] += txt_len
                    size_chars_all[sz_r] += txt_len
                    line_size_counts[sz_r] += 1
                    for s in spans:
                        tl = len(s["text"].strip())
                        font_chars_by_size[sz_r][s["font"]] += tl
                        color_by_size[sz_r][s.get("color", 0)] += tl
                        total_text_chars += tl
                    x0, y0, x1, y1 = l["bbox"]
                    lines.append({"x0": x0, "x1": x1, "y0": y0, "y1": y1, "size": sz})
                if not lines:
                    continue
                bx0 = min(l["x0"] for l in lines); bx1 = max(l["x1"] for l in lines)
                by0 = min(l["y0"] for l in lines); by1 = max(l["y1"] for l in lines)
                blocks_info.append({"page": pi, "pw": pw, "ph": ph,
                                    "bbox": [bx0, by0, bx1, by1], "lines": lines})
        if total_text_chars < 20:
            return None  # 扫描件/纯图片

        # ---- 正文字号：前 4 页字符数最多的整数桶 ----
        body_bucket = body_bucket_chars.most_common(1)[0][0]
        cluster_sizes = [sz for sz in size_chars_all if abs(sz - body_bucket) <= 0.45]
        body_size_chars: Counter = Counter()
        for sz in cluster_sizes:
            body_size_chars[sz] = size_chars_all[sz]
        body_size = round(sum(sz * c for sz, c in body_size_chars.items()) / max(1, sum(body_size_chars.values())) * 2) / 2
        body_size = max(6.0, min(body_size, 24.0))

        # ---- 正文字体 / 颜色 ----
        body_fonts: Counter = Counter()
        body_colors: Counter = Counter()
        for sz in cluster_sizes:
            body_fonts.update(font_chars_by_size[sz])
            body_colors.update(color_by_size[sz])
        raw_body_font = body_fonts.most_common(1)[0][0] if body_fonts else "Times"
        latin, east = map_fonts(raw_body_font)
        # 文档里若已有中文字体，优先保留其东亚字体
        for fnt, cnt in body_fonts.most_common(6):
            _, e2 = map_fonts(fnt)
            if e2 in ("宋体", "黑体", "楷体", "仿宋", "微软雅黑") and any("\u4e00" <= ch <= "\u9fff" for ch in _strip_subset(fnt)):
                east = e2
                break
        body_color = _hex_color(body_colors.most_common(1)[0][0]) if body_colors else DEFAULTS["body"]["color"]

        # ---- 标题字号：比正文大 >8% 的聚类 ----
        big_sizes = sorted([sz for sz in size_chars_all if sz > body_size * 1.08], reverse=True)
        clusters: list[dict] = []
        for sz in big_sizes:
            if clusters and abs(clusters[-1]["size"] - sz) <= 0.4:
                c = clusters[-1]
                c["chars"][sz] = size_chars_all[sz]
                c["lines"][sz] = line_size_counts[sz]
                c["size"] = round(sum(s * n_ for s, n_ in c["chars"].items()) / max(1, sum(c["chars"].values())) * 2) / 2
            else:
                clusters.append({"size": sz, "chars": {sz: size_chars_all[sz]}, "lines": {sz: line_size_counts[sz]}})
        # 每个 cluster 的字体与对齐
        for c in clusters:
            fnts: Counter = Counter()
            for sz in c["chars"]:
                fnts.update(font_chars_by_size[sz])
            c["font"] = fnts.most_common(1)[0][0] if fnts else raw_body_font
            c["line_count"] = sum(c["lines"].values())
            # 居中判断
            centered = total_h = 0
            for bi in blocks_info:
                first = bi["lines"][0]
                if abs(first["size"] - c["size"]) <= 0.6:
                    total_h += 1
                    cx = (bi["bbox"][0] + bi["bbox"][2]) / 2
                    width = bi["bbox"][2] - bi["bbox"][0]
                    if abs(cx - bi["pw"] / 2) < 0.06 * bi["pw"] and width < 0.8 * bi["pw"]:
                        centered += 1
            c["alignment"] = "center" if total_h and centered / total_h > 0.5 else "left"

        headings: dict[str, dict] = {}
        if clusters:
            def _hd(c):
                l1, e1 = map_fonts(c["font"])
                if e1 == "宋体":
                    e1 = "黑体"
                return {
                    "size_pt": round(float(c["size"]), 1), "latin_font": l1, "east_font": e1,
                    "bold": True, "alignment": c["alignment"],
                }
            # H1 = 最大字号；H2 = 剩余里出现最多的字号（章节标题）；H3/H4 = 更小字号里出现最多的
            h1 = clusters[0]
            headings["1"] = _hd(h1)
            rest = sorted(clusters[1:], key=lambda c: -c["line_count"])
            h2 = rest[0] if rest else None
            if h2 is not None:
                headings["2"] = _hd(h2)
            lower = [c for c in rest[1:] if h2 is not None and c["size"] <= h2["size"] * 1.02]
            if lower:
                headings["3"] = _hd(lower[0])
            if len(lower) > 1:
                headings["4"] = _hd(lower[1])
        # 补全缺失标题层级（按正文字号推算合理层级）
        fallback_sizes = {"1": body_size * 1.6, "2": body_size * 1.3, "3": body_size * 1.15, "4": body_size * 1.05}
        ref_h = headings.get("2") or headings.get("1") or DEFAULTS["headings"]["2"]
        for i in ("1", "2", "3", "4"):
            if i not in headings:
                cfg = copy_style(DEFAULTS["headings"][i])
                cfg["size_pt"] = round(fallback_sizes[i], 1)
                cfg["latin_font"] = ref_h.get("latin_font", cfg["latin_font"])
                cfg["east_font"] = ref_h.get("east_font", cfg["east_font"])
                headings[i] = cfg
        for i in (1, 2, 3, 4):
            if headings[str(i)]["size_pt"] < body_size * 1.02:
                headings[str(i)]["size_pt"] = round(max(body_size * 1.05, fallback_sizes[str(i)]), 1)

        # ---- 行距 / 首行缩进 / 对齐（基于正文块）----
        line_ratios = []
        indents = []
        multi_body_blocks = 0
        centered_body = 0
        body_blocks = 0
        for bi in blocks_info:
            blines = [l for l in bi["lines"] if abs(l["size"] - body_size) <= 0.6]
            if len(blines) < 1:
                continue
            body_blocks += 1
            # 居中正文块判断
            cx = (bi["bbox"][0] + bi["bbox"][2]) / 2
            if abs(cx - bi["pw"] / 2) < 0.05 * bi["pw"] and (bi["bbox"][2] - bi["bbox"][0]) < 0.7 * bi["pw"]:
                centered_body += 1
            if len(blines) >= 2:
                multi_body_blocks += 1
                for a, b in zip(blines[:-1], blines[1:]):
                    dy = b["y0"] - a["y0"]
                    if dy > 0:
                        r = dy / max(a["size"], 1.0)
                        if 0.85 <= r <= 2.6:
                            line_ratios.append(r)
                first_x = blines[0]["x0"]
                others_x = min(l["x0"] for l in blines[1:])
                diff = first_x - others_x
                if diff > 0.6 * body_size:
                    indents.append(diff / body_size)
        line_spacing = 1.45
        if line_ratios:
            line_ratios.sort()
            med = line_ratios[len(line_ratios) // 2]
            line_spacing = round(max(0.95, min(med / 1.17, 2.5)), 2)
        first_line_indent_pt = 0.0
        if indents and len(indents) >= max(2, int(0.12 * max(1, multi_body_blocks))):
            indents.sort()
            chars = indents[len(indents) // 2]
            chars = round(max(1.0, min(chars, 4.0)) * 2) / 2
            first_line_indent_pt = round(chars * body_size, 1)
        body_alignment = "justify"

        # ---- 页边距（按页取正文块外接框，剔除页眉页脚）----
        margins = {"left": [], "right": [], "top": [], "bottom": []}
        by_page: dict[int, list] = defaultdict(list)
        for bi in blocks_info:
            by_page[bi["page"]].append(bi)
        for pi, bis in by_page.items():
            pw, ph = bis[0]["pw"], bis[0]["ph"]
            content = [bi for bi in bis if bi["bbox"][1] > 0.045 * ph and bi["bbox"][3] < 0.955 * ph]
            # 去掉脚注/小字号块（中位字号明显小于正文）
            no_small = []
            for bi in content:
                sizes_ = sorted(l["size"] for l in bi["lines"])
                if sizes_[len(sizes_) // 2] >= body_size * 0.9:
                    no_small.append(bi)
            if no_small:
                content = no_small
            if not content:
                content = bis
            x0 = min(bi["bbox"][0] for bi in content); x1 = max(bi["bbox"][2] for bi in content)
            y0 = min(bi["bbox"][1] for bi in content); y1 = max(bi["bbox"][3] for bi in content)
            margins["left"].append(max(0.0, x0))
            margins["right"].append(max(0.0, pw - x1))
            margins["top"].append(max(0.0, y0))
            margins["bottom"].append(max(0.0, ph - y1))

        def _med(vals, default_cm, lo=1.5, hi=4.5):
            if not vals:
                return default_cm
            vals = sorted(vals)
            pt = vals[len(vals) // 2]
            cm = pt * 2.54 / 72.0
            return round(max(lo, min(cm, hi)), 2)

        margins_cm = {
            "left": _med(margins["left"], 2.2), "right": _med(margins["right"], 2.2),
            "top": _med(margins["top"], 2.2),
            "bottom": _med(margins["bottom"], 2.2, lo=1.8),
        }

        style = {
            "source": pdf_path.name,
            "sampled_pages": sample_n,
            "page": {"width_cm": round(W * 2.54 / 72.0, 2), "height_cm": round(H * 2.54 / 72.0, 2)},
            "margins_cm": margins_cm,
            "body": {
                "latin_font": latin, "east_font": east, "size_pt": body_size,
                "color": body_color, "line_spacing": line_spacing,
                "space_after_pt": 6.0,
                "first_line_indent_pt": first_line_indent_pt,
                "alignment": body_alignment,
                "source_font": _strip_subset(raw_body_font),
            },
            "headings": headings,
            "fonts_seen": sorted({_strip_subset(f) for c in font_chars_by_size.values() for f in c}),
        }
        return style
    finally:
        doc.close()


def save_style_for_doc(doc_dir: Path, inputs: list[Path]) -> dict | None:
    """提取并保存 docscan_style.json；同时清除旧 reference 缓存。"""
    doc_dir = Path(doc_dir)
    try:
        style = extract_style(inputs)
    except Exception:
        style = None
    ref = doc_dir / "docscan_reference.docx"
    if ref.exists():
        try:
            ref.unlink()
        except Exception:
            pass
    if style is not None:
        (doc_dir / "docscan_style.json").write_text(json.dumps(style, ensure_ascii=False, indent=2), encoding="utf-8")
    else:
        sf = doc_dir / "docscan_style.json"
        if sf.exists():
            sf.unlink()
    return style


def reference_for_docdir(doc_dir: Path) -> Path | None:
    """返回该文档对应的 reference.docx（带缓存），没有排版信息时返回 None。"""
    doc_dir = Path(doc_dir)
    ref = doc_dir / "docscan_reference.docx"
    if ref.exists():
        return ref
    sf = doc_dir / "docscan_style.json"
    if not sf.exists():
        return None
    try:
        style = json.loads(sf.read_text(encoding="utf-8"))
        return build_reference_docx(style, ref)
    except Exception:
        return None
