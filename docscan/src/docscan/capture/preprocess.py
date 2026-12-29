"""拍摄页预处理：质量指标、四角检测、透视矫正、增强（由 trumpetfish M1 合并移植）。"""
from __future__ import annotations

import time
from dataclasses import dataclass, field

import cv2
import numpy as np


# ---------------- 质量指标 ----------------
def sharpness(gray: np.ndarray) -> float:
    return float(cv2.Laplacian(gray, cv2.CV_64F).var())


def document_region_metrics(gray: np.ndarray) -> dict:
    h, w = gray.shape[:2]
    total = h * w
    return {
        "sharpness": round(sharpness(gray), 1),
        "brightness": round(float(gray.mean()), 1),
        # 真正的过曝是像素被削顶到 255；白纸正常约 240~252，不能算过曝
        "overexposed": round(float((gray >= 254).sum()) / total, 4),
        "underexposed": round(float((gray <= 20).sum()) / total, 4),
    }


def quality_ok(metrics: dict, *, min_sharpness: float = 60.0,
               min_brightness: float = 45.0, max_brightness: float = 248.0,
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


# ---------------- 四角检测 / 矫正 / 增强 ----------------
def order_points(pts: np.ndarray) -> np.ndarray:
    """按 左上/右上/右下/左下 排序。"""
    pts = np.asarray(pts, dtype=np.float32).reshape(-1, 2)
    if len(pts) != 4:
        raise ValueError("need 4 points")
    idx = np.argsort(pts[:, 1])
    top = pts[idx[:2]]
    bottom = pts[idx[2:]]
    tl, tr = top[np.argsort(top[:, 0])]
    bl, br = bottom[np.argsort(bottom[:, 0])]
    return np.array([tl, tr, br, bl], dtype=np.float32)


def _quad_from_contour(c: np.ndarray, area: float) -> np.ndarray | None:
    peri = cv2.arcLength(c, True)
    for eps in (0.02, 0.03, 0.05):
        approx = cv2.approxPolyDP(c, eps * peri, True)
        if len(approx) == 4 and cv2.isContourConvex(approx) and cv2.contourArea(approx) >= area:
            return approx.reshape(4, 2).astype(np.float32)
    return None


def detect_document(frame_bgr: np.ndarray, min_area_ratio: float = 0.12,
                    work_size: int = 900) -> tuple[np.ndarray | None, float]:
    """返回 (四角点(原图坐标) 或 None, 覆盖率 0~1)。"""
    h, w = frame_bgr.shape[:2]
    scale = work_size / max(h, w)
    small = cv2.resize(frame_bgr, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)
    sh, sw = small.shape[:2]
    small_area = sh * sw
    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
    gray = cv2.GaussianBlur(gray, (5, 5), 0)

    cands: list[np.ndarray] = []
    edges = cv2.Canny(gray, 40, 120)
    edges = cv2.dilate(edges, np.ones((5, 5), np.uint8), iterations=1)
    hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
    paper = ((hsv[:, :, 2] > 150) & (hsv[:, :, 1] < 70)).astype(np.uint8) * 255
    paper = cv2.morphologyEx(paper, cv2.MORPH_CLOSE, np.ones((15, 15), np.uint8))
    paper = cv2.morphologyEx(paper, cv2.MORPH_OPEN, np.ones((7, 7), np.uint8))

    for mask in (edges, paper):
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        contours = sorted(contours, key=cv2.contourArea, reverse=True)[:5]
        for c in contours:
            a = cv2.contourArea(c)
            if a / small_area < min_area_ratio or a / small_area > 0.93:
                continue
            quad = _quad_from_contour(c, min_area_ratio * small_area)
            if quad is not None:
                cands.append(quad)
        if cands:
            break
    if not cands:
        return None, 0.0
    quad = max(cands, key=cv2.contourArea)
    coverage = float(cv2.contourArea(quad) / small_area)
    return order_points(quad / scale), coverage


def warp_page(frame_bgr: np.ndarray, quad: np.ndarray | None, max_side: int = 2400) -> np.ndarray:
    """透视矫正；quad=None 时返回原图副本。"""
    if quad is None:
        return frame_bgr.copy()
    tl, tr, br, bl = order_points(quad)
    w1 = np.linalg.norm(tr - tl); w2 = np.linalg.norm(br - bl)
    h1 = np.linalg.norm(bl - tl); h2 = np.linalg.norm(br - tr)
    W = max(1.0, max(w1, w2)); H = max(1.0, max(h1, h2))
    s = min(1.0, max_side / max(W, H))
    W, H = int(W * s), int(H * s)
    dst = np.array([[0, 0], [W - 1, 0], [W - 1, H - 1], [0, H - 1]], dtype=np.float32)
    M = cv2.getPerspectiveTransform(np.array([tl, tr, br, bl], dtype=np.float32), dst)
    return cv2.warpPerspective(frame_bgr, M, (W, H), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)


def enhance(page_bgr: np.ndarray) -> np.ndarray:
    """去阴影/白平衡 + 轻度锐化，保留彩色不过度二值化。"""
    img = page_bgr.astype(np.float32)
    h, w = img.shape[:2]
    k = max(31, (min(h, w) // 12) | 1)
    bg = cv2.GaussianBlur(img, (k, k), 0)
    bg = np.maximum(bg, 1.0)
    target = float(np.percentile(bg, 92))
    target = max(target, 200.0)
    norm = np.clip(img / bg * (255.0 * 0.94), 0, 255).astype(np.uint8)
    lab = cv2.cvtColor(norm, cv2.COLOR_BGR2LAB)
    l, a, b = cv2.split(lab)
    l = cv2.createCLAHE(clipLimit=1.5, tileGridSize=(8, 8)).apply(l)
    norm = cv2.cvtColor(cv2.merge([l, a, b]), cv2.COLOR_LAB2BGR)
    # 略强的反锐化，弥补固定焦距摄像头的轻微失焦
    blur = cv2.GaussianBlur(norm, (0, 0), 1.0)
    return cv2.addWeighted(norm, 1.5, blur, -0.5, 0)


def draw_quad(frame_bgr: np.ndarray, quad: np.ndarray | None, ok: bool = True) -> np.ndarray:
    out = frame_bgr.copy()
    if quad is not None:
        pts = order_points(quad).astype(np.int32).reshape(-1, 1, 2)
        color = (0, 200, 0) if ok else (0, 165, 255)
        cv2.polylines(out, [pts], True, color, 4, cv2.LINE_AA)
    return out


# ---------------- 分析 & 整页矫正 ----------------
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
