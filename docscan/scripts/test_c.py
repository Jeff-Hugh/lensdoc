#!/usr/bin/env python
"""C 阶段自检：摄像头采集接入 docscan（设备/开启/流/手动拍照/会话管理/解析提交/自动解析/自动连拍）。"""
import subprocess
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
PORT = 8796
BASE = f"http://127.0.0.1:{PORT}"


def wait_job(client, jid, timeout=120):
    deadline = time.time() + timeout
    j = None
    while time.time() < deadline:
        j = client.get(f"{BASE}/api/jobs/{jid}").json()
        if j["status"] in ("done", "failed"):
            return j
        time.sleep(0.5)
    return j


def main():
    proc = subprocess.Popen(
        [sys.executable, str(ROOT / "scripts/serve.py"), "--port", str(PORT)],
        cwd=str(ROOT), stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT,
    )
    try:
        c = httpx.Client(timeout=30)
        for _ in range(80):
            try:
                if c.get(f"{BASE}/api/config").status_code == 200:
                    break
            except Exception:
                pass
            time.sleep(0.3)
        else:
            raise RuntimeError("服务未启动")

        r = c.get(f"{BASE}/camera")
        assert r.status_code == 200 and "摄像头扫描" in r.text
        print("✓ /camera 页面可访问")

        devs = c.get(f"{BASE}/api/camera/devices").json()
        assert isinstance(devs, list) and len(devs) >= 1, devs
        print(f"✓ 设备列表: {[(d['index'], d['name']) for d in devs]}")

        # 先清空历史会话，避免干扰
        c.post(f"{BASE}/api/camera/session/clear", json={})

        st = c.post(f"{BASE}/api/camera/start", json={}).json()
        assert st["camera_running"] is True, st
        print("✓ 摄像头开启")

        # 等分析结果（跳过启动瞬间可能出现的黑帧）
        for _ in range(60):
            st = c.get(f"{BASE}/api/camera/status").json()
            a = st.get("analysis")
            if a and a["metrics"]["sharpness"] > 0:
                break
            time.sleep(0.25)
        assert st["analysis"] is not None
        print("✓ 实时分析就绪:", {k: st["analysis"][k] for k in ("doc_present", "coverage", "ok")})

        # MJPEG 流
        with c.stream("GET", f"{BASE}/api/camera/stream", timeout=10) as resp:
            assert resp.status_code == 200
            chunk = b""
            for b in resp.iter_bytes():
                chunk += b
                if len(chunk) > 5000:
                    break
        assert b"--frame" in chunk and b"image/jpeg" in chunk
        print("✓ MJPEG 预览流可读")

        # 手动拍照
        p1 = c.post(f"{BASE}/api/camera/capture", json={}).json()
        assert p1["id"] and p1["width"] > 0 and p1["height"] > 0
        img = c.get(f"{BASE}/api/camera/session/{p1['id']}/image")
        assert img.status_code == 200 and img.content[:4] == b"\x89PNG"
        print(f"✓ 手动拍照 → 会话页面 {p1['width']}x{p1['height']}")

        # 旋转
        r = c.post(f"{BASE}/api/camera/session/{p1['id']}/rotate", json={"angle": 90}).json()
        assert (r["width"], r["height"]) == (p1["height"], p1["width"]), (r, p1)
        print("✓ 页面旋转 90°")

        # 再拍一张 + 排序 + 删除
        p2 = c.post(f"{BASE}/api/camera/capture", json={}).json()
        pages = c.get(f"{BASE}/api/camera/session").json()
        assert [p["id"] for p in pages][-2:] == [p1["id"], p2["id"]]
        order = [p2["id"], p1["id"]]
        pages = c.post(f"{BASE}/api/camera/session/reorder", json={"ids": order}).json()
        assert [p["id"] for p in pages[:2]] == order
        print("✓ 页面排序")

        # 合并解析提交（pending pages）
        res = c.post(f"{BASE}/api/camera/parse", json={"name": "camera_test", "tier": "basic", "formats": ["md"]}).json()
        assert res["pages"] == 2
        job = wait_job(c, res["job"]["id"])
        assert job["status"] == "done", job.get("error")
        assert job["pages"] == 2
        print(f"✓ 会话页面提交解析：2 页合并 → 任务完成（{job['parse_s']}s）")
        pages = c.get(f"{BASE}/api/camera/session").json()
        assert all(p["job_id"] for p in pages), "提交后页面应标记 job_id"
        assert c.post(f"{BASE}/api/camera/parse", json={}).status_code == 400, "无待解析页应 400"
        print("✓ 已提交页面标记正确，无待解析页时返回 400")
        c.delete(f"{BASE}/api/jobs/{job['id']}")

        # 清空会话
        c.post(f"{BASE}/api/camera/session/clear", json={})
        assert c.get(f"{BASE}/api/camera/session").json() == []

        # 自动解析开关：开启后拍照自动建任务
        st = c.post(f"{BASE}/api/camera/settings", json={"auto_parse": True, "tier": "basic", "formats": ["md"]}).json()
        assert st["auto_parse"] is True and st["tier"] == "basic"
        p3 = c.post(f"{BASE}/api/camera/capture", json={}).json()
        assert p3.get("job_id"), f"auto_parse 开启后应自动提交任务: {p3}"
        job3 = wait_job(c, p3["job_id"])
        assert job3["status"] == "done", job3.get("error")
        print("✓ 自动解析开关：拍照即提交任务并完成")
        c.delete(f"{BASE}/api/jobs/{job3['id']}")
        c.post(f"{BASE}/api/camera/settings", json={"auto_parse": False})
        c.post(f"{BASE}/api/camera/session/clear", json={})

        # 自动连拍（先确认当前画面为可拍摄状态）
        for _ in range(40):
            st = c.get(f"{BASE}/api/camera/status").json()
            if st.get("analysis") and st["analysis"]["ok"]:
                break
            time.sleep(0.25)
        st = c.post(f"{BASE}/api/camera/auto", json={"enabled": True}).json()
        assert st["auto_enabled"] is True
        n0 = len(c.get(f"{BASE}/api/camera/session").json())
        captured = False
        for _ in range(100):  # 最多等 ~15s
            pages = c.get(f"{BASE}/api/camera/session").json()
            if len(pages) > n0:
                captured = True
                break
            time.sleep(0.15)
        c.post(f"{BASE}/api/camera/auto", json={"enabled": False})
        assert captured, "自动连拍在 12 秒内未触发（取决于当前画面是否出现质量合格的文档）"
        print(f"✓ 自动连拍触发：抓到 {len(pages)-n0} 页")
        c.post(f"{BASE}/api/camera/session/clear", json={})

        st = c.post(f"{BASE}/api/camera/stop", json={}).json()
        assert st["camera_running"] is False
        print("✓ 摄像头关闭")
        print("ALL CAMERA TESTS PASSED")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()


if __name__ == "__main__":
    main()
