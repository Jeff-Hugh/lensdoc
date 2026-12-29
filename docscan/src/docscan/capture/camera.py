"""摄像头采集：使用 OpenCV AVFoundation 后端直接取流（1080p 实时帧）。

说明：曾用 ffmpeg avfoundation 管道，但在 ffmpeg 9.0.2 + 本机摄像头 1920x1080 下
画面帧会重复（预览停在第一帧）；OpenCV 的 AVFoundation 后端 1080p 正常，
且无需 ffmpeg 依赖。设备索引以 OpenCV 枚举为准（显示为「摄像头 N」）。
"""
from __future__ import annotations

import re
import subprocess
import threading
import time
from dataclasses import dataclass

import cv2
import numpy as np


@dataclass(frozen=True)
class VideoDevice:
    index: int
    name: str


# OpenCV 枚举到的索引缓存；注意：ffmpeg/AVFoundation 的设备名称顺序与 OpenCV 索引
# 在 macOS 上并不一致（且会变化），因此统一以 OpenCV 索引为准，显示通用名称。
_DEVICE_CACHE: list[VideoDevice] | None = None


def list_devices(force: bool = False) -> list[VideoDevice]:
    """探测 OpenCV AVFoundation 可打开的摄像头索引（结果缓存）。"""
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


class Camera:
    """OpenCV AVFoundation 采集，后台线程持续读帧，只保留最新一帧。"""

    FALLBACK_SIZES = ((1920, 1080), (1280, 720), (640, 480))

    def __init__(self, device_index: int = 0, width: int = 1920, height: int = 1080, fps: int = 30):
        self.device_index = device_index
        self.width = width
        self.height = height
        self.fps = fps
        self._cap: cv2.VideoCapture | None = None
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._frame: np.ndarray | None = None
        self._ts: float = 0.0
        self._stop = threading.Event()
        self._err = ""
        self._live_count = 0

    def _open(self, width: int, height: int) -> cv2.VideoCapture | None:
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

    def start(self, timeout: float = 10.0) -> None:
        if self._cap is not None:
            return
        self._stop.clear()
        self._frame = None
        self._err = ""
        cap = None
        sizes = [(self.width, self.height)] + [s for s in self.FALLBACK_SIZES if s != (self.width, self.height)]
        last_err = ""
        for w, h in sizes:
            try:
                cap = self._open(w, h)
            except Exception as e:
                last_err = str(e)
                cap = None
            if cap is not None:
                break
        if cap is None:
            raise CameraError(f"摄像头启动失败（设备 {self.device_index}）: {last_err or '无法打开或读取画面（请检查摄像头权限/设备占用）'}")
        self._cap = cap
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
        return self._cap is not None and self._thread is not None and self._thread.is_alive() and not self._stop.is_set()

    def stop(self) -> None:
        self._stop.set()
        cap = self._cap
        self._cap = None
        if self._thread is not None:
            self._thread.join(timeout=1.5)
        if cap is not None:
            try:
                cap.release()
            except Exception:
                pass
        self._frame = None
