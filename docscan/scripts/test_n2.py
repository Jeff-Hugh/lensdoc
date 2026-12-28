#!/usr/bin/env python
"""N2 自检：启动本地服务 → 上传 scan_cn.pdf → 轮询完成 → 校验预览/下载 → 删除任务 → 关闭。"""
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
PORT = 8799
BASE = f"http://127.0.0.1:{PORT}"


def main():
    proc = subprocess.Popen(
        [sys.executable, str(ROOT / "scripts/serve.py"), "--port", str(PORT)],
        cwd=str(ROOT), stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT,
    )
    try:
        client = httpx.Client(timeout=60)
        for _ in range(60):
            try:
                r = client.get(f"{BASE}/api/config")
                if r.status_code == 200:
                    break
            except Exception:
                pass
            time.sleep(0.3)
        else:
            raise RuntimeError("服务未启动")
        print("✓ 服务启动与 /api/config")
        cfg = client.get(f"{BASE}/api/config").json()
        assert "standard" in cfg["tiers"]

        pdf = ROOT / "data/inputs/scan_cn.pdf"
        with open(pdf, "rb") as f:
            r = client.post(
                f"{BASE}/api/jobs",
                files=[("files", (pdf.name, f.read(), "application/pdf"))],
                data={"tier": "standard", "formats": "md,docx,latex", "name": "n2test"},
            )
        assert r.status_code == 200, r.text
        job_id = r.json()["jobs"][0]["id"]
        print("✓ 提交任务", job_id)

        deadline = time.time() + 180
        last = None
        while time.time() < deadline:
            j = client.get(f"{BASE}/api/jobs/{job_id}").json()
            if (j["status"], j["stage"]) != last:
                last = (j["status"], j["stage"])
            if j["status"] in ("done", "failed"):
                break
            time.sleep(0.5)
        assert j["status"] == "done", j.get("error")
        assert j["progress"] == 100.0 and j["pages"] == 1
        print("✓ 任务完成 pages=%s parse_s=%s" % (j["pages"], j["parse_s"]))

        pv = client.get(f"{BASE}/api/jobs/{job_id}/preview").json()
        html = pv["html"]
        assert "<table" in html and "<h2" in html
        print("✓ 预览 HTML 正常（标题/表格）")

        md = client.get(f"{BASE}/api/jobs/{job_id}/markdown").text
        assert "第一章" in md
        print("✓ Markdown 文本接口正常")

        for kind in ("md", "md_src", "docx", "tex", "tex_src", "all"):
            d = client.get(f"{BASE}/api/jobs/{job_id}/download/{kind}")
            assert d.status_code == 200 and len(d.content) > 100, (kind, d.status_code)
        print("✓ 下载接口 md / md_src / docx / tex / tex_src / all 均可用")

        r = client.delete(f"{BASE}/api/jobs/{job_id}")
        assert r.status_code == 200 and r.json()["ok"] is True
        assert client.get(f"{BASE}/api/jobs/{job_id}").status_code == 404
        print("✓ 删除任务")
        print("ALL N2 TESTS PASSED")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()


if __name__ == "__main__":
    main()
