#!/usr/bin/env python
"""N4 自检：原图/区块对照接口 + 预览校对编辑重导出 + DOCX 按原 PDF 排版提取样式。"""
import subprocess
import sys
import time
import zipfile
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from docscan.docx_style import build_reference_docx, extract_style, save_style_for_doc  # noqa: E402
from docscan.exports import export_docx  # noqa: E402

PORT = 8794
BASE = f"http://127.0.0.1:{PORT}"


def test_style():
    pdf = ROOT / "data/inputs/paper_en.pdf"
    st = extract_style([pdf])
    assert st is not None
    body = st["body"]
    assert abs(body["size_pt"] - 10.0) <= 0.5, body
    assert body["latin_font"] == "Times New Roman", body
    assert body["alignment"] == "justify"
    assert body["line_spacing"] > 0.9
    assert st["page"]["width_cm"] > 20 and st["page"]["height_cm"] > 27
    assert 1.5 <= st["margins_cm"]["left"] <= 4.5
    assert st["headings"]["1"]["size_pt"] >= 16
    assert st["headings"]["2"]["size_pt"] >= 11
    assert extract_style([ROOT / "data/inputs/scan_cn.pdf"]) is None  # 扫描件无原生文本
    print("✓ 原 PDF 排版提取：", {k: body[k] for k in ("latin_font", "east_font", "size_pt", "line_spacing", "alignment")})

    out = ROOT / "data/outputs/n4_test"
    out.mkdir(parents=True, exist_ok=True)
    ref = build_reference_docx(st, out / "ref.docx")
    with zipfile.ZipFile(ref) as z:
        styles = z.read("word/styles.xml").decode("utf-8")
    assert "宋体" in styles and "Times New Roman" in styles
    assert '<w:sz w:val="20"/>' in styles or '<w:sz w:val="20" />' in styles
    assert "Line" not in styles[:0]  # noop
    # 应用到实际 docx
    src = ROOT / "data/outputs/n1_paper"
    if src.exists():
        save_style_for_doc(src, [pdf])
        export_docx(src, out / "paper_styled.docx")
        with zipfile.ZipFile(out / "paper_styled.docx") as z:
            stxml = z.read("word/styles.xml").decode()
            doci = z.read("word/document.xml").decode()
        assert "宋体" in stxml and "黑体" in stxml
        assert "pgSz" in doci and "pgMar" in doci
        print("✓ 按原 PDF 风格生成并应用 DOCX 模板（字体/字号/页面/页边距）")


def test_server_edit():
    proc = subprocess.Popen(
        [sys.executable, str(ROOT / "scripts/serve.py"), "--port", str(PORT)],
        cwd=str(ROOT), stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT,
    )
    try:
        c = httpx.Client(timeout=60)
        for _ in range(80):
            try:
                if c.get(f"{BASE}/api/config").status_code == 200:
                    break
            except Exception:
                pass
            time.sleep(0.3)
        else:
            raise RuntimeError("服务未启动")

        pdf = ROOT / "data/inputs/scan_cn.pdf"
        with open(pdf, "rb") as f:
            r = c.post(f"{BASE}/api/jobs",
                       files=[("files", (pdf.name, f.read(), "application/pdf"))],
                       data={"tier": "standard", "formats": "md,docx,latex", "name": "edit_test"})
        assert r.status_code == 200, r.text
        jid = r.json()["jobs"][0]["id"]
        deadline = time.time() + 180
        while time.time() < deadline:
            j = c.get(f"{BASE}/api/jobs/{jid}").json()
            if j["status"] in ("done", "failed"):
                break
            time.sleep(0.5)
        assert j["status"] == "done", j.get("error")
        print("✓ 任务完成（供校对测试）")

        # 原图对照
        pgs = c.get(f"{BASE}/api/jobs/{jid}/pages").json()
        assert pgs["count"] == 1, pgs
        im = c.get(f"{BASE}/api/jobs/{jid}/pages/0/image")
        assert im.status_code == 200 and im.content[:2] == b"\xff\xd8", im.status_code
        bl = c.get(f"{BASE}/api/jobs/{jid}/blocks").json()
        assert len(bl["pages"]) == 1 and len(bl["pages"][0]["blocks"]) >= 1
        for b in bl["pages"][0]["blocks"]:
            x0, y0, x1, y1 = b["bbox"]
            assert 0 <= x0 <= x1 <= 1.01 and 0 <= y0 <= y1 <= 1.01, b
        print(f"✓ 原图对照接口：pages=1，blocks={len(bl['pages'][0]['blocks'])}（归一化坐标）")

        # 编辑 → 保存 → 重新导出
        md0 = c.get(f"{BASE}/api/jobs/{jid}/markdown").text
        assert "第一章" in md0
        edited = md0.rstrip() + "\n\n## 手工补充\n\n这是校对新增的段落。\n"
        r = c.put(f"{BASE}/api/jobs/{jid}/markdown", json={"markdown": edited})
        assert r.status_code == 200, r.text
        assert r.json()["job"]["edited"] is True
        pv = c.get(f"{BASE}/api/jobs/{jid}/preview").json()["html"]
        assert "手工补充" in pv and "这是校对新增的段落" in pv
        assert "这是校对新增的段落" in c.get(f"{BASE}/api/jobs/{jid}/markdown").text
        # zip 与 docx / tex 都应包含修改
        md_zip = c.get(f"{BASE}/api/jobs/{jid}/download/md")
        assert md_zip.status_code == 200
        with zipfile.ZipFile(__import__("io").BytesIO(md_zip.content)) as zf:
            assert "手工补充" in zf.read("edit_test.md").decode("utf-8")
        with zipfile.ZipFile(__import__("io").BytesIO(c.get(f"{BASE}/api/jobs/{jid}/download/docx").content)) as zf:
            assert "手工补充" in zf.read("word/document.xml").decode("utf-8")
        assert "手工补充" in c.get(f"{BASE}/api/jobs/{jid}/download/tex_src").text
        print("✓ 编辑 Markdown 保存 → 预览/md 包/docx/tex 全部重新导出且含修改")

        # 还原原始识别
        r = c.post(f"{BASE}/api/jobs/{jid}/reset_markdown")
        assert r.status_code == 200 and r.json()["job"]["edited"] is False
        assert "手工补充" not in c.get(f"{BASE}/api/jobs/{jid}/preview").json()["html"]
        assert "手工补充" not in c.get(f"{BASE}/api/jobs/{jid}/markdown").text
        print("✓ 还原为原始识别结果")

        # 原图对照方向：旋转 90° 的图片 + 带 EXIF 旋转的图片，预览应与区块方向一致
        from PIL import Image, ImageOps
        import numpy as np, cv2
        tmp = ROOT / "data/outputs/n4_test"; tmp.mkdir(parents=True, exist_ok=True)
        upright = Image.open(ROOT / "data/inputs/synthetic_page.png").convert("RGB")
        rot_plain = tmp / "rot_plain.png"
        upright.rotate(90, expand=True).save(rot_plain)
        rot_exif = tmp / "rot_exif.jpg"
        exif = Image.Exif(); exif[274] = 6
        upright.rotate(90, expand=True).save(rot_exif, quality=90, exif=exif)
        for img_path in (rot_plain, rot_exif):
            with open(img_path, "rb") as f:
                rr = c.post(f"{BASE}/api/jobs",
                            files=[("files", (img_path.name, f.read(), "image/png"))],
                            data={"tier": "basic", "formats": "md", "name": "orient"})
            oj = rr.json()["jobs"][0]["id"]
            dl = time.time() + 120
            while time.time() < dl:
                stj = c.get(f"{BASE}/api/jobs/{oj}").json()
                if stj["status"] in ("done", "failed"):
                    break
                time.sleep(0.4)
            assert stj["status"] == "done", stj.get("error")
            arr = cv2.imdecode(np.frombuffer(c.get(f"{BASE}/api/jobs/{oj}/pages/0/image").content, np.uint8), cv2.IMREAD_COLOR)
            h, w = arr.shape[:2]
            assert h > w, f"预览未自动旋转为竖向: {w}x{h}"
            bl = c.get(f"{BASE}/api/jobs/{oj}/blocks").json()["pages"][0]["blocks"]
            b0 = next(b for b in bl if b["type"] in ("paragraph_title", "doc_title"))
            x0, y0, x1, y1 = b0["bbox"]
            crop = cv2.cvtColor(arr[int(y0 * h):int(y1 * h) + 1, int(x0 * w):int(x1 * w) + 1], cv2.COLOR_BGR2GRAY)
            dark = float((crop < 160).mean()) if crop.size else 0.0
            assert dark > 0.08, f"{img_path.name} 区块与底图不匹配 dark={dark:.3f}"
            print(f"✓ 原图对照自动旋转匹配：{img_path.name} → {w}x{h} 标题区块 dark={dark:.2f}")
            c.delete(f"{BASE}/api/jobs/{oj}")

        c.delete(f"{BASE}/api/jobs/{jid}")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()


def test_layout_formatting():
    """版面提示后处理：标题居中、段落居右、首行缩进、段前间距。"""
    import json, re, shutil
    from docscan.exports import export_docx

    d = Path("/tmp/docscan_layout_test")
    shutil.rmtree(d, ignore_errors=True)
    d.mkdir(parents=True)
    (d / "markdown.md").write_text(
        "# 项目报告\n\n本系统使用摄像头作为文档扫描仪，将拍摄到的纸质文档自动识别为文本并保持原有排版。\n\n"
        "这是第二段正文内容，用来验证首行缩进以及段落间距设置。\n\n二〇二六年十二月\n", encoding="utf-8")
    sc = {"pages": [{"page_idx": 0, "blocks": [
        {"type": "doc_title", "bbox": [0.34, 0.05, 0.66, 0.08], "content": "项目报告"},
        {"type": "text", "bbox": [0.08, 0.12, 0.92, 0.18],
         "content": "本系统使用摄像头作为文档扫描仪，将拍摄到的纸质文档自动识别为文本并保持原有排版。"},
        {"type": "text", "bbox": [0.08, 0.24, 0.92, 0.30],
         "content": "这是第二段正文内容，用来验证首行缩进以及段落间距设置。"},
        {"type": "text", "bbox": [0.72, 0.40, 0.92, 0.43], "content": "二〇二六年十二月"},
    ]}], "extensions": {"docvortex_layout": {"pages": [
        {"page_idx": 0, "width_pt": 595, "height_pt": 842}]}}}
    (d / "structured_content.json").write_text(json.dumps(sc, ensure_ascii=False), encoding="utf-8")
    out = d / "out.docx"
    export_docx(d, out)
    with zipfile.ZipFile(out) as z:
        doc = z.read("word/document.xml").decode()
    paras = [p for p in re.findall(r'<w:p>.*?</w:p>', doc, re.S) if re.search(r'<w:t', p)]
    assert len(paras) == 4, len(paras)
    assert 'w:pStyle w:val="Heading1"' in paras[0] and '<w:jc w:val="center"/>' in paras[0]
    assert '<w:ind w:firstLine="440"/>' in paras[1]
    assert '<w:ind w:firstLine="440"/>' in paras[2] and '<w:spacing w:before=' in paras[2]
    assert '<w:jc w:val="right"/>' in paras[3] and '<w:ind w:firstLine="0"/>' in paras[3]
    print("✓ 版面后处理：标题居中 / 段落居右 / 中文首行缩进 / 段前间距")


if __name__ == "__main__":
    test_style()
    test_layout_formatting()
    test_server_edit()
    print("ALL N4 TESTS PASSED")
