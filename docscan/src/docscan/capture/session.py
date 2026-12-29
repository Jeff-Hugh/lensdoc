"""摄像头采集会话：设备管理、实时分析、连拍、待解析页面列表（持久化到 data/camera/）。"""
from __future__ import annotations

import json
import shutil
import threading
import time
import uuid
from pathlib import Path
from typing import Callable

import cv2
import numpy as np

from .auto_capture import AutoCapture
from .camera import Camera, CameraError, list_devices
from .preprocess import FrameAnalysis, analyze_frame, correct_and_enhance, draw_quad

TIERS = ("flash", "basic", "standard", "advanced")
FORMATS = ("md", "docx", "latex")


class CameraSessionManager:
    def __init__(self, base_dir: Path):
        self.base_dir = Path(base_dir)
        self.pages_dir = self.base_dir / "pages"
        self.pages_dir.mkdir(parents=True, exist_ok=True)
        self.session_file = self.base_dir / "session.json"
        self.lock = threading.RLock()
        self.camera: Camera | None = None
        self.device_index: int | None = None
        self.device_name: str = ""
        self.analysis: FrameAnalysis | None = None
        self.analysis_ts: float = 0.0
        self.auto_enabled = False
        self.auto = AutoCapture()
        self.source_type = "local"
        self.source_url = ""
        self.settings = {"auto_parse": False, "tier": "standard", "formats": ["md", "docx", "latex"],
                         "camera_source": "local", "camera_url": ""}
        self.pages: list[dict] = []
        self.error = ""
        self.on_auto_page: Callable[[dict], None] | None = None
        self._load()
        self._worker = threading.Thread(target=self._loop, daemon=True)
        self._worker.start()

    # ---------------- persistence ----------------
    def _load(self) -> None:
        if not self.session_file.exists():
            return
        try:
            data = json.loads(self.session_file.read_text(encoding="utf-8"))
            self.pages = [p for p in data.get("pages", []) if (self.pages_dir / p.get("file", "")).exists()]
            st = data.get("settings", {})
            if isinstance(st, dict):
                self.settings.update({k: st[k] for k in ("auto_parse", "tier", "formats",
                                                         "camera_source", "camera_url") if k in st})
                if self.settings.get("camera_source") == "url":
                    self.source_type = "url"
                    self.source_url = str(self.settings.get("camera_url") or "")
        except Exception:
            self.pages = []

    def _save(self) -> None:
        data = {"pages": self.pages, "settings": self.settings}
        self.session_file.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")

    # ---------------- camera lifecycle ----------------
    def devices(self) -> list[dict]:
        return [{"index": d.index, "name": d.name} for d in list_devices()]

    def default_device(self) -> int | None:
        devs = list_devices()
        return devs[0].index if devs else None

    def start(self, device_index: int | None = None, url: str | None = None, source: str | None = None) -> None:
        """启动摄像头：本机设备（默认）或网络 URL（手机 IP 摄像头 App 的 MJPEG/快照/RTSP 地址）。"""
        with self.lock:
            if url is not None or source == "url":
                url = (url or "").strip()
                if not url:
                    raise CameraError("请填写摄像头 URL（例如 http://192.168.x.x:8080/video）")
                if self.source_type == "url" and self.source_url == url and self.camera is not None and self.camera.running:
                    return
                if self.camera is not None:
                    self.camera.stop()
                    self.camera = None
                cam = Camera(url=url)
                cam.start()
                self.camera = cam
                self.device_index = None
                self.device_name = url
                self.source_type = "url"
                self.source_url = url
                self.error = ""
                self.analysis = None
                self.auto.reset()
                self.settings["camera_source"] = "url"
                self.settings["camera_url"] = url
                self._save()
                return
            if device_index is None:
                device_index = self.device_index if self.device_index is not None else self.default_device()
            if device_index is None:
                raise CameraError("未找到可用摄像头设备")
            if (self.source_type == "local" and self.camera is not None
                    and self.device_index == device_index and self.camera.running):
                return
            if self.camera is not None:
                self.camera.stop()
                self.camera = None
            cam = Camera(device_index=device_index)
            cam.start()
            self.camera = cam
            self.device_index = device_index
            self.device_name = next((d["name"] for d in self.devices() if d["index"] == device_index), str(device_index))
            self.source_type = "local"
            self.source_url = ""
            self.error = ""
            self.analysis = None
            self.auto.reset()
            self.settings["camera_source"] = "local"
            self.settings["camera_url"] = ""
            self._save()

    def stop(self) -> None:
        with self.lock:
            if self.camera is not None:
                self.camera.stop()
            self.camera = None
            self.analysis = None
            self.auto_enabled = False

    def set_auto(self, enabled: bool) -> None:
        with self.lock:
            self.auto_enabled = bool(enabled)
            self.auto.reset()

    def set_settings(self, *, auto_parse: bool | None = None, tier: str | None = None,
                     formats: list[str] | None = None) -> dict:
        with self.lock:
            if auto_parse is not None:
                self.settings["auto_parse"] = bool(auto_parse)
            if tier is not None:
                if tier not in TIERS:
                    raise ValueError(f"未知档位: {tier}")
                self.settings["tier"] = tier
            if formats is not None:
                fmts = [f for f in formats if f in FORMATS]
                if not fmts:
                    raise ValueError("至少选择一种导出格式")
                self.settings["formats"] = fmts
            self._save()
            return dict(self.settings)

    # ---------------- background analysis / auto capture ----------------
    def _loop(self) -> None:
        while True:
            try:
                cam = self.camera
                if cam is None or not cam.running:
                    time.sleep(0.1)
                    continue
                frame = cam.latest()
                if frame is None:
                    time.sleep(0.05)
                    continue
                a = analyze_frame(frame)
                with self.lock:
                    self.analysis = a
                    self.analysis_ts = time.time()
                    auto_on = self.auto_enabled
                if auto_on and self.auto.update(a):
                    try:
                        self.capture(auto=True)
                    except Exception as e:
                        with self.lock:
                            self.error = f"自动抓拍失败: {e}"
                time.sleep(0.04)
            except Exception as e:
                with self.lock:
                    self.error = f"采集线程异常: {e}"
                time.sleep(0.2)

    def latest_frame(self) -> np.ndarray | None:
        cam = self.camera
        return cam.latest() if cam is not None else None

    def annotated_frame(self) -> np.ndarray | None:
        """预览用：原帧 + 四角引导框 + 指标文字。"""
        frame = self.latest_frame()
        if frame is None:
            return None
        with self.lock:
            a = self.analysis
            auto_on = self.auto_enabled
        vis = frame
        if a is not None:
            vis = draw_quad(frame, a.quad, ok=a.ok)
            lines = [
                f"doc={'yes' if a.doc_present else 'no'} cov={a.coverage:.2f} "
                f"sharp={a.metrics['sharpness']:.0f} bright={a.metrics['brightness']:.0f}",
                f"ok={'YES' if a.ok else 'NO'} {' '.join(a.reasons)}  auto={'ON' if auto_on else 'off'}",
            ]
            for i, text in enumerate(lines):
                cv2.putText(vis, text, (18, 36 + i * 30), cv2.FONT_HERSHEY_SIMPLEX, 0.7,
                            (0, 220, 0) if a.ok else (0, 160, 255), 2, cv2.LINE_AA)
        return vis

    # ---------------- pages ----------------
    def capture(self, auto: bool = False) -> dict:
        with self.lock:
            cam = self.camera
            if cam is None or not cam.running:
                raise RuntimeError(self.error or "摄像头未开启")
            frame = cam.latest()
            if frame is None:
                raise RuntimeError("摄像头尚未输出画面")
            a = self.analysis or analyze_frame(frame)
            quad = a.quad if a.doc_present else None
            page, info = correct_and_enhance(frame, quad, a.coverage if a.doc_present else 0.0)
            info["auto"] = auto
            info["analysis"] = {
                "doc_present": a.doc_present, "coverage": a.coverage,
                "metrics": a.metrics, "ok": a.ok, "reasons": a.reasons,
            }
            pid = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
            fname = f"{pid}.png"
            cv2.imwrite(str(self.pages_dir / fname), page)
            h, w = page.shape[:2]
            rec = {
                "id": pid, "file": fname, "width": int(w), "height": int(h),
                "created": time.time(), "source": "auto" if auto else "manual",
                "info": info, "job_id": None, "job_name": None,
            }
            self.pages.append(rec)
            self._save()
            need_auto = bool(self.settings.get("auto_parse")) and self.on_auto_page is not None
            rec_copy = dict(rec)
        if need_auto:
            try:
                self.on_auto_page(rec_copy)
            except Exception as e:
                with self.lock:
                    self.error = f"自动提交解析失败: {e}"
            with self.lock:
                rec = next((p for p in self.pages if p["id"] == pid), None)
                return dict(rec) if rec else rec_copy
        return rec_copy

    def list_pages(self) -> list[dict]:
        with self.lock:
            return [dict(p) for p in self.pages]

    def pending_pages(self) -> list[dict]:
        with self.lock:
            return [dict(p) for p in self.pages if not p.get("job_id")]

    def page_path(self, pid: str) -> Path:
        with self.lock:
            rec = next((p for p in self.pages if p["id"] == pid), None)
        if rec is None:
            raise KeyError(pid)
        fp = self.pages_dir / rec["file"]
        if not fp.exists():
            raise KeyError(pid)
        return fp

    def rotate(self, pid: str, angle: int) -> dict:
        with self.lock:
            rec = next((p for p in self.pages if p["id"] == pid), None)
            if rec is None:
                raise KeyError(pid)
            fp = self.pages_dir / rec["file"]
            img = cv2.imread(str(fp))
            if img is None:
                raise KeyError(pid)
            if angle == 90:
                img = cv2.rotate(img, cv2.ROTATE_90_CLOCKWISE)
            elif angle == -90:
                img = cv2.rotate(img, cv2.ROTATE_90_COUNTERCLOCKWISE)
            elif angle == 180:
                img = cv2.rotate(img, cv2.ROTATE_180)
            else:
                raise ValueError("angle must be 90, -90 or 180")
            cv2.imwrite(str(fp), img)
            h, w = img.shape[:2]
            rec["width"], rec["height"] = int(w), int(h)
            self._save()
            return dict(rec)

    def delete(self, pid: str) -> bool:
        with self.lock:
            rec = next((p for p in self.pages if p["id"] == pid), None)
            if rec is None:
                return False
            self.pages = [p for p in self.pages if p["id"] != pid]
            try:
                (self.pages_dir / rec["file"]).unlink(missing_ok=True)
            except Exception:
                pass
            self._save()
            return True

    def reorder(self, ids: list[str]) -> list[dict]:
        with self.lock:
            pos = {pid: i for i, pid in enumerate(ids)}
            self.pages.sort(key=lambda p: pos.get(p["id"], 10 ** 6))
            self._save()
            return [dict(p) for p in self.pages]

    def clear(self, pending_only: bool = False) -> int:
        with self.lock:
            removed = []
            keep = []
            for p in self.pages:
                if pending_only and p.get("job_id"):
                    keep.append(p)
                    continue
                removed.append(p)
            for p in removed:
                try:
                    (self.pages_dir / p["file"]).unlink(missing_ok=True)
                except Exception:
                    pass
            self.pages = keep
            self._save()
            return len(removed)

    def mark_submitted(self, pid: str, job_id: str, job_name: str) -> None:
        with self.lock:
            for p in self.pages:
                if p["id"] == pid:
                    p["job_id"] = job_id
                    p["job_name"] = job_name
            self._save()

    # ---------------- status ----------------
    def status(self) -> dict:
        with self.lock:
            a = self.analysis
            running = bool(self.camera and self.camera.running)
            return {
                "camera_running": running,
                "device_index": self.device_index,
                "device_name": self.device_name,
                "source_type": self.source_type,
                "source_url": self.source_url,
                "auto_enabled": self.auto_enabled,
                "auto_armed": self.auto.state.armed,
                "auto_captures": self.auto.state.captures,
                "auto_parse": bool(self.settings.get("auto_parse")),
                "tier": self.settings.get("tier", "standard"),
                "formats": list(self.settings.get("formats", [])),
                "analysis": None if a is None else {
                    "doc_present": a.doc_present,
                    "coverage": a.coverage,
                    "metrics": a.metrics,
                    "ok": a.ok,
                    "reasons": a.reasons,
                    "age_ms": int((time.time() - self.analysis_ts) * 1000),
                },
                "pages_total": len(self.pages),
                "pages_pending": sum(1 for p in self.pages if not p.get("job_id")),
                "error": self.error,
            }
