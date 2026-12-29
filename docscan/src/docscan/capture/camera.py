"""摄像头采集：支持
1) 本机摄像头（OpenCV AVFoundation 后端，1080p 实时帧）
2) 网络摄像头 URL（手机 IP 摄像头 App 的 MJPEG 流 / 单帧快照 / RTSP）

两种源统一为后台线程只保留最新一帧，供预览、质量分析与自动抓拍使用。
"""
from __future__ import annotations

import os
import threading
import time
import urllib.request
from dataclasses import dataclass

import cv2
import numpy as np


@dataclass(frozen=True)
class VideoDevice:
    index: int
    name: str


# OpenCV 枚举到的本机索引缓存；注意：ffmpeg/AVFoundation 的设备名称顺序与 OpenCV 索引
# 在 macOS 上并不一致（且会变化），因此统一以 OpenCV 索引为准，显示通用名称。
_DEVICE_CACHE: list[VideoDevice] | None = None


def list_devices(force: bool = False) -> list[VideoDevice]:
    """探测 OpenCV AVFoundation 可打开的本机摄像头索引（结果缓存）。"""
    global _DEVICE_CACHE
    if _DEVICE_CACHE is not None and not force:
        return list(_DEVICE_CACHE)
    devices: list[VideoDevice] = []
    for idx in range(5):
        cap = cv2.VideoCapture(idx, cv2.CAP_AVFOUNDATION)
        if cap.isOpened():
            devices.append(VideoDevice(idx, f"摄像头 {idx}"))
        cap.release()
    if not devices:
        devices = [VideoDevice(0, "摄像头 0")]
    _DEVICE_CACHE = devices
    return list(devices)


class CameraError(RuntimeError):
    pass


def _is_snapshot_url(url: str) -> bool:
    u = url.lower().split("?")[0]
    return u.endswith((".jpg", ".jpeg", ".png", ".bmp")) or "shot.jpg" in url.lower() or "snapshot" in u


class Camera:
    """摄像头采集：本机设备或网络 URL；后台线程持续读帧，只保留最新一帧。"""

    FALLBACK_SIZES = ((1920, 1080), (1280, 720), (640, 480))

    def __init__(self, device_index: int = 0, width: int = 1920, height: int = 1080,
                 fps: int = 30, url: str | None = None):
        self.device_index = device_index
        self.width = width
        self.height = height
        self.fps = fps
        self.url = url.strip() if url else None
        self._cap: cv2.VideoCapture | None = None
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._frame: np.ndarray | None = None
        self._ts: float = 0.0
        self._stop = threading.Event()
        self._err = ""
        self._started = False
        self._live_count = 0

    # ---------------- 本机摄像头 ----------------
    def _open_local(self, width: int, height: int) -> cv2.VideoCapture | None:
        cap = cv2.VideoCapture(self.device_index, cv2.CAP_AVFOUNDATION)
        if not cap.isOpened():
            cap.release()
            return None
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, width)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
        cap.set(cv2.CAP_PROP_FPS, self.fps)
        try:
            cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        except Exception:
            pass
        ok, frame = cap.read()
        if not ok or frame is None:
            cap.release()
            return None
        with self._lock:
            self._frame = frame
            self._ts = time.time()
            self.height, self.width = int(frame.shape[0]), int(frame.shape[1])
        return cap

    # ---------------- 网络摄像头 URL ----------------
    def _open_url_capture(self, timeout: float = 10.0):
        """用 OpenCV/FFmpeg 打开网络流（MJPEG/RTSP/HTTP）。成功返回 cap。"""
        url = self.url or ""
        # 给 ffmpeg 的网络读取加超时，避免连不通的地址卡很久
        os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS", "rw_timeout;5000000|timeout;5000000")
        cap = None
        for backend in (cv2.CAP_FFMPEG, cv2.CAP_ANY):
            try:
                c = cv2.VideoCapture(url, backend)
            except Exception:
                c = None
            if c is not None and c.isOpened():
                try:
                    c.set(cv2.CAP_PROP_BUFFERSIZE, 1)
                except Exception:
                    pass
                ok, frame = c.read()
                if ok and frame is not None:
                    with self._lock:
                        self._frame = frame
                        self._ts = time.time()
                        self.height, self.width = int(frame.shape[0]), int(frame.shape[1])
                    cap = c
                    break
            if c is not None:
                c.release()
        return cap

    def _snapshot_open(self, timeout: float = 8.0) -> bool:
        """单帧快照 URL（如 /shot.jpg）模式：先试抓一帧。"""
        try:
            req = urllib.request.Request(self.url or "", headers={"User-Agent": "docscan"})
            with urllib.request.urlopen(req, timeout=min(timeout, 5)) as r:
                data = r.read()
            frame = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
            if frame is None:
                return False
            with self._lock:
                self._frame = frame
                self._ts = time.time()
                self.height, self.width = int(frame.shape[0]), int(frame.shape[1])
            return True
        except Exception as e:
            self._err = str(e)
            return False

    def _url_reader(self) -> None:
        """网络 URL 采集线程：MJPEG 用 cap.read()，快照模式定时抓图。"""
        if self._is_snapshot:
            while not self._stop.is_set():
                try:
                    req = urllib.request.Request(self.url or "", headers={"User-Agent": "docscan"})
                    with urllib.request.urlopen(req, timeout=4) as r:
                        data = r.read()
                    frame = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
                    if frame is not None:
                        with self._lock:
                            self._frame = frame
                            self._ts = time.time()
                            self._live_count += 1
                    else:
                        self._err = "快照解码失败"
                except Exception as e:
                    self._err = f"network: {e}"
                self._stop.wait(0.15)  # 约 6fps
            return
        cap = self._cap
        if cap is None:
            return
        try:
            while not self._stop.is_set():
                ok, frame = cap.read()
                if not ok or frame is None:
                    self._err = "stream ended"
                    break
                with self._lock:
                    self._frame = frame
                    self._ts = time.time()
                    self._live_count += 1
        except Exception as e:
            self._err = str(e)
        finally:
            try:
                cap.release()
            except Exception:
                pass

    # ---------------- 启动 / 停止 ----------------
    def start(self, timeout: float = 10.0) -> None:
        if self._started:
            return
        self._stop.clear()
        self._frame = None
        self._ts = 0.0
        self._err = ""
        self._is_snapshot = False

        if self.url:
            if not self.url.lower().startswith(("http://", "https://", "rtsp://")):
                raise CameraError("摄像头 URL 需以 http://、https:// 或 rtsp:// 开头")
            if _is_snapshot_url(self.url):
                self._is_snapshot = True
                if not self._snapshot_open(timeout):
                    raise CameraError(
                        f"无法访问摄像头快照 URL：{self.url}（{self._err or '超时'}）\n"
                        "请确认手机与电脑在同一局域网、手机端 App 已开启服务、地址与端口正确"
                    )
            else:
                cap = self._open_url_capture(timeout)
                if cap is None:
                    raise CameraError(
                        f"无法连接摄像头 URL：{self.url}\n"
                        "请确认手机与电脑在同一局域网、手机端 App 已开启服务、地址正确（如 http://192.168.x.x:8080/video）"
                    )
                self._cap = cap
            self._started = True
            self._thread = threading.Thread(target=self._url_reader, daemon=True)
            self._thread.start()
            return

        # 本机摄像头：按分辨率从高到低回退
        cap = None
        sizes = [(self.width, self.height)] + [s for s in self.FALLBACK_SIZES if s != (self.width, self.height)]
        last_err = ""
        for w, h in sizes:
            try:
                cap = self._open_local(w, h)
            except Exception as e:
                last_err = str(e)
                cap = None
            if cap is not None:
                break
        if cap is None:
            raise CameraError(f"摄像头启动失败（设备 {self.device_index}）: {last_err or '无法打开或读取画面（请检查摄像头权限/设备占用）'}")
        self._cap = cap
        self._started = True
        self._thread = threading.Thread(target=self._reader, daemon=True)
        self._thread.start()
        t0 = time.time()
        while time.time() - t0 < timeout:
            if self._frame is not None:
                return
            if self._err:
                break
            time.sleep(0.02)
        err = self._err
        self.stop()
        raise CameraError(f"摄像头启动失败: {err or 'timeout'}")

    def _reader(self) -> None:
        cap = self._cap
        if cap is None:
            return
        try:
            while not self._stop.is_set():
                ok, frame = cap.read()
                if not ok or frame is None:
                    self._err = "stream ended"
                    break
                with self._lock:
                    self._frame = frame
                    self._ts = time.time()
                    self._live_count += 1
        except Exception as e:
            self._err = str(e)
        finally:
            try:
                cap.release()
            except Exception:
                pass

    def latest(self) -> np.ndarray | None:
        with self._lock:
            return None if self._frame is None else self._frame.copy()

    def frame_age(self) -> float:
        with self._lock:
            return (time.time() - self._ts) if self._ts else 1e9

    @property
    def running(self) -> bool:
        return (self._started and not self._stop.is_set()
                and self._thread is not None and self._thread.is_alive())

    def stop(self) -> None:
        self._stop.set()
        self._started = False
        cap = self._cap
        self._cap = None
        if self._thread is not None:
            self._thread.join(timeout=2.0)
        if cap is not None:
            try:
                cap.release()
            except Exception:
                pass
        self._frame = None
