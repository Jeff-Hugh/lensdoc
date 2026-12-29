#!/usr/bin/env python
"""网络摄像头源自检：本地模拟手机 IP Webcam（MJPEG 流 + 快照）→ docscan 摄像头接口。"""
import io
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import cv2
import httpx
import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
PORT = 8793


def make_frame_jpeg() -> bytes:
    """1920x1080 画面：深色桌面 + 居中的文档页（模拟手机对着文档拍摄）"""
    page = Image.open(ROOT / "data/inputs/synthetic_page.png").convert("RGB")
    page = page.resize((int(page.width * 900 / page.height), 900))
    canvas = Image.new("RGB", (1920, 1080), (70, 80, 95))
    canvas.paste(page, ((1920 - page.width) // 2, 90))
    buf = io.BytesIO()
    canvas.save(buf, format="JPEG", quality=88)
    return buf.getvalue()


FRAME = make_frame_jpeg()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.path.startswith("/video"):
            self.send_response(200)
            self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
            self.end_headers()
            try:
                while True:
                    self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                                     + str(len(FRAME)).encode() + b"\r\n\r\n" + FRAME + b"\r\n")
                    self.wfile.flush()
                    time.sleep(0.08)
            except Exception:
                return
        elif self.path.startswith("/shot.jpg"):
            self.send_response(200)
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("Content-Length", str(len(FRAME)))
            self.end_headers()
            self.wfile.write(FRAME)
        else:
            self.send_response(404)
            self.end_headers()


def main():
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    mjpeg_port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()

    proc = subprocess.Popen([sys.executable, str(ROOT / "scripts/serve.py"), "--port", str(PORT)],
                            cwd=str(ROOT), stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    try:
        c = httpx.Client(timeout=30)
        base = f"http://127.0.0.1:{PORT}"
        for _ in range(80):
            try:
                if c.get(f"{base}/api/config").status_code == 200:
                    break
            except Exception:
                pass
            time.sleep(0.3)
        else:
            raise RuntimeError("服务未启动")

        c.post(f"{base}/api/camera/session/clear", json={})

        for name, path, expect_snapshot in (("MJPEG", "/video", False), ("快照", "/shot.jpg", True)):
            url = f"http://127.0.0.1:{mjpeg_port}{path}"
            st = c.post(f"{base}/api/camera/start", json={"source": "url", "url": url}).json()
            assert st["camera_running"] is True and st["source_type"] == "url" and st["source_url"] == url, st
            # 等实时分析
            for _ in range(40):
                st = c.get(f"{base}/api/camera/status").json()
                if st.get("analysis") and st["analysis"]["metrics"]["sharpness"] > 0:
                    break
                time.sleep(0.2)
            assert st["analysis"] is not None
            # 预览流可读
            with c.stream("GET", f"{base}/api/camera/stream", timeout=10) as resp:
                assert resp.status_code == 200
                chunk = b""
                for b in resp.iter_bytes():
                    chunk += b
                    if len(chunk) > 5000:
                        break
            assert b"--frame" in chunk and b"image/jpeg" in chunk
            # 抓拍
            rec = c.post(f"{base}/api/camera/capture", json={}).json()
            assert rec["id"] and rec["width"] > 0
            img = c.get(f"{base}/api/camera/session/{rec['id']}/image")
            assert img.status_code == 200 and img.content[:4] == b"\x89PNG"
            print(f"✓ 网络摄像头源（{name}）：启动 → 分析 doc_present={st['analysis']['doc_present']} → 预览 → 抓拍 {rec['width']}x{rec['height']}")
            c.post(f"{base}/api/camera/session/clear", json={})
            st = c.post(f"{base}/api/camera/stop", json={}).json()
            assert st["camera_running"] is False

        # 错误地址应返回清晰错误
        r = c.post(f"{base}/api/camera/start", json={"source": "url", "url": "http://127.0.0.1:9/video"})
        assert r.status_code == 500 and "无法连接摄像头 URL" in r.text, (r.status_code, r.text[:200])
        print("✓ 不可达 URL 返回明确错误提示")
        print("ALL URL CAMERA TESTS PASSED")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
        httpd.shutdown()


if __name__ == "__main__":
    main()
