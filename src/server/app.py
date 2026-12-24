"""FastAPI 服务：预览 MJPEG、抓拍矫正、连拍翻页、页面管理。"""
from __future__ import annotations

import threading
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse, StreamingResponse
from pydantic import BaseModel

from capture.auto_capture import AutoCapture
from capture.camera import Camera, CameraError, get_camera, list_devices, release_all
from preprocess.correct import draw_quad
from preprocess.pipeline import analyze_frame, correct_and_enhance
from storage.store import PageStore

ROOT = Path(__file__).resolve().parents[2]
WEB_DIR = ROOT / "web"


class AppState:
    def __init__(self):
        self.store = PageStore(ROOT / "data" / "pages")
        self.camera: Camera | None = None
        self.device_index: int | None = None
        self.device_name: str = ""
        self.analysis = None
        self.analysis_ts = 0.0
        self.auto_enabled = False
        self.auto = AutoCapture()
        self.lock = threading.RLock()
        self.running = False
        self.worker: threading.Thread | None = None
        self.error: str = ""

    # ---- camera lifecycle ----
    def pick_default_device(self) -> int:
        import os
        env = os.environ.get("TRUMPETFISH_DEVICE")
        if env is not None and env.strip().isdigit():
            return int(env)
        devs = list_devices()
        for d in devs:
            if "Integrated" in d.name:
                return d.index
        return devs[0].index if devs else 1

    def start_camera(self, device_index: int | None = None) -> None:
        with self.lock:
            if device_index is None:
                device_index = self.device_index if self.device_index is not None else self.pick_default_device()
            if self.camera is not None and self.device_index == device_index and self.camera.running:
                return
            if self.camera is not None:
                self.camera.stop()
            cam = get_camera(device_index)
            cam.start()
            self.camera = cam
            self.device_index = device_index
            self.device_name = next((d.name for d in list_devices() if d.index == device_index), str(device_index))
            self.error = ""

    def start(self) -> None:
        self.running = True
        try:
            self.start_camera()
        except Exception as e:  # 摄像头失败时服务仍可启动
            self.error = str(e)
        self.worker = threading.Thread(target=self._loop, daemon=True)
        self.worker.start()

    def stop(self) -> None:
        self.running = False
        release_all()

    # ---- background analysis + auto capture ----
    def _loop(self) -> None:
        while self.running:
            try:
                cam = self.camera
                frame = cam.latest() if cam is not None else None
                if frame is None:
                    time.sleep(0.1)
                    continue
                a = analyze_frame(frame)
                with self.lock:
                    self.analysis = a
                    self.analysis_ts = time.time()
                if self.auto_enabled and self.auto.update(a):
                    self.capture(auto=True)
            except Exception as e:
                self.error = f"worker: {e}"
            time.sleep(0.1)

    # ---- capture ----
    def capture(self, auto: bool = False) -> dict:
        with self.lock:
            if self.camera is None:
                raise RuntimeError(self.error or "camera not started")
            frame = self.camera.latest()
            if frame is None:
                raise RuntimeError("no frame from camera")
            a = self.analysis or analyze_frame(frame)
            quad = a.quad if a.doc_present else None
            page, info = correct_and_enhance(frame, quad, a.coverage if a.doc_present else 0.0)
            info["auto"] = auto
            info["analysis"] = {
                "doc_present": a.doc_present,
                "coverage": a.coverage,
                "metrics": a.metrics,
                "ok": a.ok,
                "reasons": a.reasons,
            }
            name = f"{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}.png"
            out = self.store.pages_dir / name
            cv2.imwrite(str(out), page)
            h, w = page.shape[:2]
            rec = self.store.add(out, int(w), int(h), info=info)
            return _rec_dict(rec)

    def status(self) -> dict:
        with self.lock:
            a = self.analysis
            return {
                "camera_running": bool(self.camera and self.camera.running),
                "device_index": self.device_index,
                "device_name": self.device_name,
                "auto_enabled": self.auto_enabled,
                "auto_armed": self.auto.state.armed,
                "auto_captures": self.auto.state.captures,
                "pages": len(self.store.list()),
                "auto_tuning": {
                    "stable_frames": self.auto.stable_frames,
                    "away_frames": self.auto.away_frames,
                    "min_interval": self.auto.min_interval,
                },
                "analysis": None if a is None else {
                    "doc_present": a.doc_present,
                    "coverage": a.coverage,
                    "metrics": a.metrics,
                    "ok": a.ok,
                    "reasons": a.reasons,
                    "age_ms": int((time.time() - self.analysis_ts) * 1000),
                },
                "error": self.error,
            }


def _rec_dict(rec) -> dict:
    return {
        "id": rec.id, "created": rec.created, "image": rec.image,
        "width": rec.width, "height": rec.height, "order": rec.order,
        "session": rec.session, "info": rec.info,
    }


state = AppState()


@asynccontextmanager
async def lifespan(app: FastAPI):
    state.start()
    yield
    state.stop()


app = FastAPI(title="Trumpetfish Scanner", lifespan=lifespan)


# ---------------- pages ----------------
class AutoReq(BaseModel):
    enabled: bool


class DeviceReq(BaseModel):
    index: int


class ReorderReq(BaseModel):
    ids: list[str]


class RotateReq(BaseModel):
    angle: int = 90  # 90 = 顺时针, -90 = 逆时针


@app.get("/", response_class=HTMLResponse)
def index():
    return FileResponse(WEB_DIR / "index.html")


@app.get("/api/devices")
def devices():
    return [{"index": d.index, "name": d.name} for d in list_devices()]


@app.post("/api/device")
def set_device(req: DeviceReq):
    try:
        state.start_camera(req.index)
    except CameraError as e:
        raise HTTPException(500, str(e))
    return state.status()


@app.get("/api/status")
def status():
    return state.status()


@app.post("/api/auto")
def set_auto(req: AutoReq):
    with state.lock:
        state.auto_enabled = req.enabled
        state.auto.reset()
    return state.status()


@app.get("/api/stream")
def stream():
    boundary = b"--frame"

    def gen():
        while True:
            cam = state.camera
            frame = cam.latest() if cam is not None else None
            if frame is None:
                time.sleep(0.05)
                continue
            with state.lock:
                a = state.analysis
            vis = frame
            if a is not None:
                vis = draw_quad(frame, a.quad, ok=a.ok)
                lines = [
                    f"doc={'yes' if a.doc_present else 'no'} cov={a.coverage:.2f} "
                    f"sharp={a.metrics['sharpness']:.0f} bright={a.metrics['brightness']:.0f}",
                    f"ok={'YES' if a.ok else 'NO'} {' '.join(a.reasons)}  auto={'ON' if state.auto_enabled else 'off'}",
                ]
                for i, text in enumerate(lines):
                    cv2.putText(vis, text, (18, 36 + i * 30), cv2.FONT_HERSHEY_SIMPLEX, 0.7,
                                (0, 220, 0) if a.ok else (0, 160, 255), 2, cv2.LINE_AA)
            ok, jpg = cv2.imencode(".jpg", vis, [cv2.IMWRITE_JPEG_QUALITY, 72])
            if ok:
                yield boundary + b"\r\nContent-Type: image/jpeg\r\n\r\n" + jpg.tobytes() + b"\r\n"
            time.sleep(0.05)

    return StreamingResponse(gen(), media_type="multipart/x-mixed-replace; boundary=frame")


@app.post("/api/capture")
def capture():
    try:
        rec = state.capture(auto=False)
    except Exception as e:
        raise HTTPException(500, str(e))
    return rec


@app.get("/api/pages")
def pages():
    return [_rec_dict(p) for p in state.store.list()]


@app.get("/api/pages/{pid}/image")
def page_image(pid: str):
    rec = state.store.get(pid)
    if rec is None:
        raise HTTPException(404, "page not found")
    fp = state.store.pages_dir / rec.image
    if not fp.exists():
        raise HTTPException(404, "image missing")
    return FileResponse(fp)


@app.post("/api/pages/{pid}/rotate")
def rotate_page(pid: str, req: RotateReq):
    rec = state.store.get(pid)
    if rec is None:
        raise HTTPException(404, "page not found")
    fp = state.store.pages_dir / rec.image
    img = cv2.imread(str(fp))
    if img is None:
        raise HTTPException(404, "image missing")
    if req.angle == 90:
        img = cv2.rotate(img, cv2.ROTATE_90_CLOCKWISE)
    elif req.angle == -90:
        img = cv2.rotate(img, cv2.ROTATE_90_COUNTERCLOCKWISE)
    elif req.angle == 180:
        img = cv2.rotate(img, cv2.ROTATE_180)
    else:
        raise HTTPException(400, "angle must be 90, -90 or 180")
    cv2.imwrite(str(fp), img)
    h, w = img.shape[:2]
    state.store.update_size(pid, w, h)
    return _rec_dict(state.store.get(pid))


@app.delete("/api/pages/{pid}")
def delete_page(pid: str):
    if not state.store.delete(pid):
        raise HTTPException(404, "page not found")
    return {"ok": True}


@app.post("/api/pages/reorder")
def reorder(req: ReorderReq):
    state.store.reorder(req.ids)
    return [_rec_dict(p) for p in state.store.list()]
