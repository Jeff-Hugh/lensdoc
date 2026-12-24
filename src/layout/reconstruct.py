"""把版面区域识别结果拼装成 Markdown。"""
from __future__ import annotations

import re

_TOK = re.compile(r"<(fcel|ecel|lcel|ucel|xcel|nl|bcel)>")


def paddle_table_to_html(raw: str) -> str:
    """把 PaddleOCR 表格标记 (<fcel> <ecel> <lcel> <ucel> <xcel> <nl>) 转成 HTML 表格。"""
    matches = list(_TOK.finditer(raw))
    rows: list[list[tuple[str, str]]] = [[]]
    for idx, m in enumerate(matches):
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(raw)
        content = raw[m.end():end].strip()
        kind = m.group(1)
        if kind == "nl":
            rows.append([])
        else:
            rows[-1].append((kind, content))
    rows = [r for r in rows if r]
    if not rows:
        return raw.strip()
    # 去掉每行尾部 PaddleOCR 补齐用的空 <ecel>
    cleaned = []
    for r in rows:
        while r and r[-1][0] == "ecel" and not r[-1][1]:
            r = r[:-1]
        cleaned.append(r)
    max_cols = max(len(r) for r in cleaned)

    out = ["<table>"]
    for r in cleaned:
        out.append("  <tr>")
        for kind, content in r:
            if kind in ("ecel", "lcel"):
                out.append("    <td></td>")
            elif kind == "ucel":
                continue  # 被上方合并单元格覆盖
            else:  # fcel / xcel(某些表格占位) / 其他有内容
                out.append(f"    <td>{content}</td>")
        if len(r) < max_cols:
            out.append("    <td></td>" * (max_cols - len(r)))
        out.append("  </tr>")
    out.append("</table>")
    return "\n".join(out)
