"""摄像头采集：通过 ffmpeg avfoundation 管道读取全分辨率帧。"""
from __future__ import annotations

import re
import subprocess
import threading
import time
from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class VideoDevice:
    index: int
    name: str


def list_devices() -> list[VideoDevice]:
    """列出 macOS AVFoundation 视频设备（不含 screen capture）。"""
    p = subprocess.run(
        ["ffmpeg", "-hide_banner", "-f", "avfoundation", "-list_devices", "true", "-i", ""],
        capture_output=True, text=True, timeout=20,
    )
    out = p.stderr
    devices: list[VideoDevice] = []
    in_video = False
    for line in out.splitlines():
        if "AVFoundation video devices" in line:
            in_video = True
            continue
        if "AVFoundation audio devices" in line:
            in_video = False
            continue
        if not in_video:
            continue
        m = re.search(r"\[(\d+)\]\s+(.+?)\s*$", line)
        if m:
            name = m.group(2)
            if "Capture screen" in name:
                continue
            devices.append(VideoDevice(int(m.group(1)), name))
    return devices


class CameraError(RuntimeError):
    pass


class Camera:
    """后台线程持续读帧，只保留最新一帧。"""

    def __init__(self, device_index: int = 1, width: int = 1920, height: int = 1080, fps: int = 30):
        self.device_index = device_index
        self.width = width
        self.height = height
        self.fps = fps
        self._proc: subprocess.Popen | None = None
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._frame: np.ndarray | None = None
        self._ts: float = 0.0
        self._stop = threading.Event()
        self._err = ""

    def start(self, timeout: float = 8.0) -> None:
        if self._proc is not None:
            return
        self._stop.clear()
        self._frame = None
        self._err = ""
        cmd = [
            "ffmpeg", "-hide_banner", "-loglevel", "error",
            "-f", "avfoundation", "-framerate", str(self.fps),
            "-video_size", f"{self.width}x{self.height}",
            "-i", f"{self.device_index}:none",
            "-f", "rawvideo", "-pix_fmt", "bgr24", "-",
        ]
        self._proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self._thread = threading.Thread(target=self._reader, daemon=True)
        self._thread.start()
        t0 = time.time()
        while time.time() - t0 < timeout:
            if self.latest() is not None:
                return
            if self._proc.poll() is not None:
                break
            time.sleep(0.05)
        err = ""
        if self._proc and self._proc.poll() is not None:
            try:
                err = self._proc.stderr.read().decode(errors="ignore")[-400:]
            except Exception:
                pass
        self.stop()
        raise CameraError(f"camera start failed: {err or self._err or 'timeout'}")

    def _reader(self) -> None:
        assert self._proc and self._proc.stdout
        n = self.width * self.height * 3
        stream = self._proc.stdout
        while not self._stop.is_set():
            data = stream.read(n)
            if not data or len(data) < n:
                self._err = "stream ended"
                break
            frame = np.frombuffer(data, np.uint8).reshape(self.height, self.width, 3).copy()
            with self._lock:
                self._frame = frame
                self._ts = time.time()

    def latest(self) -> np.ndarray | None:
        with self._lock:
            return None if self._frame is None else self._frame.copy()

    @property
    def running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def stop(self) -> None:
        self._stop.set()
        if self._proc is not None:
            try:
                self._proc.terminate()
                self._proc.wait(timeout=2)
            except Exception:
                try:
                    self._proc.kill()
                except Exception:
                    pass
        self._proc = None
        self._frame = None


_cameras: dict[int, Camera] = {}
_cam_lock = threading.Lock()


def get_camera(device_index: int) -> Camera:
    with _cam_lock:
        cam = _cameras.get(device_index)
        if cam is None:
            cam = Camera(device_index=device_index)
            _cameras[device_index] = cam
        return cam


def release_all() -> None:
    with _cam_lock:
        for cam in _cameras.values():
            cam.stop()
        _cameras.clear()
