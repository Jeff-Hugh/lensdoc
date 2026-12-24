"""帧 → 矫正页面的完整预处理流水线。"""
from __future__ import annotations

import time
from dataclasses import dataclass, field

import cv2
import numpy as np

from .correct import detect_document, enhance, warp_page
from .quality import document_region_metrics, quality_ok


@dataclass
class FrameAnalysis:
    doc_present: bool
    coverage: float
    quad: np.ndarray | None
    metrics: dict
    ok: bool
    reasons: list[str]
    ts: float = field(default_factory=time.time)


def analyze_frame(frame_bgr: np.ndarray) -> FrameAnalysis:
    """取景阶段检测：用于预览叠加与自动快门判定。"""
    quad, coverage = detect_document(frame_bgr)
    h, w = frame_bgr.shape[:2]
    if quad is not None:
        x0, y0 = np.floor(quad.min(axis=0)).astype(int).clip(0, [w, h])
        x1, y1 = np.ceil(quad.max(axis=0)).astype(int).clip(0, [w, h])
        gray = cv2.cvtColor(frame_bgr[y0:y1, x0:x1], cv2.COLOR_BGR2GRAY)
    else:
        gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
    if gray.size == 0:
        gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
    metrics = document_region_metrics(gray)
    ok, reasons = quality_ok(metrics)
    doc_present = quad is not None and coverage >= 0.12
    if not doc_present:
        reasons = ["no_document"] + reasons
    ok = ok and doc_present
    return FrameAnalysis(doc_present, round(coverage, 3), quad, metrics, ok, reasons)


def correct_and_enhance(frame_bgr: np.ndarray, quad: np.ndarray | None = None,
                        coverage: float | None = None) -> tuple[np.ndarray, dict]:
    """对抓拍帧做矫正 + 增强，返回 (页面图, 信息)。"""
    if quad is None:
        quad, coverage = detect_document(frame_bgr)
    elif coverage is None:
        coverage = 0.0
    page = warp_page(frame_bgr, quad)
    enhanced = enhance(page)
    gray = cv2.cvtColor(enhanced, cv2.COLOR_BGR2GRAY)
    info = {
        "warped": quad is not None,
        "coverage": round(float(coverage), 3),
        "size": [int(enhanced.shape[1]), int(enhanced.shape[0])],
        "metrics": document_region_metrics(gray),
    }
    return enhanced, info
