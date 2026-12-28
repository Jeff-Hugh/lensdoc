#!/usr/bin/env python
"""N1 回归自检：对已解析结果验证导出层（不重新跑 MinerU，秒级）。
用法：.venv/bin/python scripts/test_n1.py
前提：已跑过 scripts/docscan.py parse 生成 data/outputs/n1_paper（或先自行解析）。
"""
import re
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from docscan.exports import export_docx, export_latex, export_markdown  # noqa: E402

DOC = ROOT / "data/outputs/n1_paper"
CN = ROOT / "data/outputs/n1_cn"


def check_common(doc_dir: Path, name: str):
    out = doc_dir / "exports"
    md_path = out / f"{name}.md"
    docx = out / f"{name}.docx"
    tex = out / f"{name}.tex"
    zpath = out / f"{name}.md_assets.zip"
    assert md_path.exists() and docx.exists() and tex.exists() and zpath.exists(), "exports missing"
    assert not re.search(r"\.webp", md_path.read_text(encoding="utf-8")), "md still has webp link"
    assert (out / "images").is_dir()
    # docx
    with zipfile.ZipFile(docx) as z:
        names = z.namelist()
        assert "word/document.xml" in names
        if (doc_dir / "images").exists() and any((doc_dir / "images").iterdir()):
            assert any(n.startswith("word/media/") for n in names), "docx missing images"
    # tex
    t = tex.read_text(encoding="utf-8")
    assert "\\documentclass" in t and "ctexart" in t, "not ctexart"
    for m in re.finditer(r"\\includegraphics\[[^\]]*\]\{([^}]+)\}", t):
        assert (out / m.group(1)).exists(), f"missing tex image {m.group(1)}"
    # md zip
    with zipfile.ZipFile(zpath) as z:
        names = z.namelist()
        assert md_path.name in names
        assert any(n.startswith("images/") for n in names) or not any((doc_dir / "images").iterdir())


if __name__ == "__main__":
    if not DOC.exists():
        print("跳过：缺少", DOC, "请先运行 scripts/docscan.py parse data/inputs/paper_en.pdf -o data/outputs/n1_paper --formats all")
        sys.exit(1)
    # 重新跑一遍导出，确保代码当前可用
    export_markdown(DOC, DOC / "exports/paper.md")
    export_docx(DOC, DOC / "exports/paper.docx")
    export_latex(DOC, DOC / "exports/paper.tex")
    check_common(DOC, "paper")
    print("✓ paper (en, 15p) md/docx/latex 导出校验通过")
    if CN.exists():
        export_markdown(CN, CN / "exports/scan_cn.md")
        export_docx(CN, CN / "exports/scan_cn.docx")
        export_latex(CN, CN / "exports/scan_cn.tex")
        check_common(CN, "scan_cn")
        print("✓ scan_cn (zh 扫描件) 导出校验通过")
    print("ALL N1 TESTS PASSED")
