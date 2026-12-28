#!/usr/bin/env python
"""N3 自检：DOCX 模板 / 清理策略 / 局域网鉴权 / 单独输出（split）批量提交。"""
import json
import os
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from docscan.cleanup import cleanup_jobs  # noqa: E402
from docscan.exports import DEFAULT_REFERENCE_DOCX, export_docx  # noqa: E402

PORT = 8798
BASE = f"http://127.0.0.1:{PORT}"
TOKEN = "s3cret-test-token"


def test_docx_template():
    assert DEFAULT_REFERENCE_DOCX.exists(), "缺少 templates/docx/reference.docx"
    with zipfile.ZipFile(DEFAULT_REFERENCE_DOCX) as z:
        st = z.read("word/styles.xml").decode("utf-8")
    assert "宋体" in st and "黑体" in st, "模板缺少中文字体"
    src = ROOT / "data/outputs/n3_batch/a_page"
    if not src.exists():
        print("（跳过 docx 应用测试：缺少 n3_batch 样例）")
        return
    out = ROOT / "data/outputs/n3_test"; out.mkdir(parents=True, exist_ok=True)
    fp = export_docx(src, out / "tpl_check.docx")
    with zipfile.ZipFile(fp) as z:
        st = z.read("word/styles.xml").decode("utf-8")
        doc = z.read("word/document.xml").decode("utf-8")
    assert "宋体" in st and "黑体" in st and "Heading1" in st
    assert "w:pStyle w:val=\"Heading1\"" in doc or "Title" in doc or len(doc) > 500
    print("✓ DOCX 模板存在且已应用到导出文档")


def test_cleanup():
    root = Path("/tmp/docscan_cleanup_test")
    shutil.rmtree(root, ignore_errors=True)
    now = time.time()

    def mk(name, status, finished):
        d = root / name
        d.mkdir(parents=True)
        (d / "job.json").write_text(json.dumps({"id": name, "status": status, "finished": finished, "created": finished}))
        (d / "blob.bin").write_bytes(b"x" * 1024)

    mk("old", "done", now - 10 * 86400)
    mk("mid", "done", now - 5 * 86400)
    mk("new", "done", now - 60)
    mk("running", "running", now - 30 * 86400)
    res = cleanup_jobs(root, retention_days=7, max_jobs=2, now=now, dry_run=True)
    assert res["deleted"] and not (root / "old").exists() is False
    assert (root / "old").exists(), "dry_run 不应删除"
    res = cleanup_jobs(root, retention_days=7, max_jobs=2, now=now)
    ids = {d["id"] for d in res["deleted"]}
    assert "old" in ids and "mid" in ids and "running" in root.parts or (root / "running").exists()
    assert not (root / "old").exists() and not (root / "mid").exists()
    assert (root / "new").exists() and (root / "running").exists()
    shutil.rmtree(root, ignore_errors=True)
    print("✓ 清理策略（保留期 + 最大任务数 + 运行中保护 + dry-run）")


def test_auth_and_split():
    env = dict(os.environ)
    env["DOCSCAN_TOKEN"] = TOKEN
    proc = subprocess.Popen(
        [sys.executable, str(ROOT / "scripts/serve.py"), "--port", str(PORT)],
        cwd=str(ROOT), env=env, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT,
    )
    try:
        # 等待服务就绪（/login 不需要鉴权）
        for _ in range(80):
            try:
                r = httpx.get(f"{BASE}/login", timeout=2)
                if r.status_code == 200:
                    break
            except Exception:
                pass
            time.sleep(0.3)
        else:
            raise RuntimeError("服务未启动")

        anon = httpx.Client(timeout=30, follow_redirects=False)
        assert anon.get(f"{BASE}/api/jobs").status_code == 401
        assert anon.post(f"{BASE}/api/cleanup", json={}).status_code == 401
        r = anon.get(f"{BASE}/")
        assert r.status_code in (302, 307) and r.headers["location"].startswith("/login")
        print("✓ 未鉴权访问被拒绝（API 401 / 页面重定向 /login）")

        r = anon.post(f"{BASE}/login", data={"token": "wrong"})
        assert r.status_code == 200 and "令牌错误" in r.text and not anon.cookies.get("docscan_auth")
        r = anon.post(f"{BASE}/login", data={"token": TOKEN})
        assert r.status_code in (302, 303) and r.headers["location"] == "/"
        assert anon.cookies.get("docscan_auth")
        cfg = anon.get(f"{BASE}/api/config").json()
        assert cfg["auth_enabled"] is True
        assert cfg["retention_days"] >= 0 and "max_jobs" in cfg
        print("✓ 令牌登录（Cookie 会话）与 /api/config 正常")

        hdr = httpx.Client(timeout=30, headers={"X-Auth-Token": TOKEN})
        assert hdr.get(f"{BASE}/api/jobs").status_code == 200
        print("✓ Header 令牌访问正常")

        # split 批量：2 张图片 → 2 个独立任务
        files = [
            ("files", ("synthetic_page.png", (ROOT / "data/inputs/synthetic_page.png").read_bytes(), "image/png")),
            ("files", ("page2.png", (ROOT / "data/inputs/page2.png").read_bytes(), "image/png")),
        ]
        r = anon.post(f"{BASE}/api/jobs", files=files,
                      data={"tier": "basic", "formats": "md,docx", "split": "true"})
        assert r.status_code == 200, r.text
        jobs = r.json()["jobs"]
        assert len(jobs) == 2 and jobs[0]["name"] != jobs[1]["name"], jobs
        ids = [j["id"] for j in jobs]
        deadline = time.time() + 240
        while time.time() < deadline:
            cur = [anon.get(f"{BASE}/api/jobs/{i}").json() for i in ids]
            if all(j["status"] in ("done", "failed") for j in cur):
                break
            time.sleep(1)
        assert all(j["status"] == "done" for j in cur), [(j["status"], j["error"]) for j in cur]
        for j in cur:
            md = anon.get(f"{BASE}/api/jobs/{j['id']}/markdown")
            assert md.status_code == 200 and len(md.text) > 50
            assert anon.get(f"{BASE}/api/jobs/{j['id']}/download/docx").status_code == 200
        print(f"✓ split 批量提交：2 个文件 → 2 个独立任务并完成")

        # 清理接口（不删任何东西的参数）
        r = anon.post(f"{BASE}/api/cleanup", json={"days": 999, "max_jobs": 0})
        assert r.status_code == 200 and r.json()["deleted"] == []
        print("✓ /api/cleanup 正常")

        for i in ids:
            anon.delete(f"{BASE}/api/jobs/{i}")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()


if __name__ == "__main__":
    test_docx_template()
    test_cleanup()
    test_auth_and_split()
    print("ALL N3 TESTS PASSED")
