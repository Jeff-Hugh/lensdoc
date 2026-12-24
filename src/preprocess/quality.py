"""图像质量指标：清晰度、亮度、反光、文档覆盖率。"""
from __future__ import annotations

import cv2
import numpy as np


def sharpness(gray: np.ndarray) -> float:
    return float(cv2.Laplacian(gray, cv2.CV_64F).var())


def document_region_metrics(gray: np.ndarray) -> dict:
    h, w = gray.shape[:2]
    total = h * w
    mean = float(gray.mean())
    over = float((gray >= 250).sum()) / total
    under = float((gray <= 20).sum()) / total
    return {
        "sharpness": round(sharpness(gray), 1),
        "brightness": round(mean, 1),
        "overexposed": round(over, 4),
        "underexposed": round(under, 4),
    }


def quality_ok(metrics: dict, *, min_sharpness: float = 60.0,
               min_brightness: float = 45.0, max_brightness: float = 235.0,
               max_overexposed: float = 0.06) -> tuple[bool, list[str]]:
    reasons: list[str] = []
    if metrics.get("sharpness", 0) < min_sharpness:
        reasons.append("blurry")
    if metrics.get("brightness", 0) < min_brightness:
        reasons.append("too_dark")
    if metrics.get("brightness", 0) > max_brightness:
        reasons.append("too_bright")
    if metrics.get("overexposed", 0) > max_overexposed:
        reasons.append("glare")
    return (not reasons), reasons
