"""文档检测（四角点）、透视矫正与增强。"""
from __future__ import annotations

import cv2
import numpy as np


def order_points(pts: np.ndarray) -> np.ndarray:
    """按 左上/右上/右下/左下 排序（按 y 分上下两排再按 x 排，适合普通横竖构图）。"""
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
    # 1) Canny 边缘
    edges = cv2.Canny(gray, 40, 120)
    edges = cv2.dilate(edges, np.ones((5, 5), np.uint8), iterations=1)
    # 2) 亮/低饱和区域（白纸）作为兜底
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
    return cv2.warpPerspective(frame_bgr, M, (W, H), flags=cv2.INTER_CUBIC,
                               borderMode=cv2.BORDER_REPLICATE)


def enhance(page_bgr: np.ndarray) -> np.ndarray:
    """去阴影/白平衡 + 轻度锐化，保留彩色不过度二值化。"""
    img = page_bgr.astype(np.float32)
    h, w = img.shape[:2]
    # 通道级背景估计（大核高斯）→ 平场校正，去阴影与偏色
    k = max(31, (min(h, w) // 12) | 1)
    bg = cv2.GaussianBlur(img, (k, k), 0)
    bg = np.maximum(bg, 1.0)
    target = float(np.percentile(bg, 92))
    target = max(target, 200.0)
    norm = np.clip(img / bg * (255.0 * 0.94), 0, 255).astype(np.uint8)
    # 轻度 CLAHE 提升对比（在 L 通道）
    lab = cv2.cvtColor(norm, cv2.COLOR_BGR2LAB)
    l, a, b = cv2.split(lab)
    l = cv2.createCLAHE(clipLimit=1.4, tileGridSize=(8, 8)).apply(l)
    norm = cv2.cvtColor(cv2.merge([l, a, b]), cv2.COLOR_LAB2BGR)
    # 反锐化
    blur = cv2.GaussianBlur(norm, (0, 0), 1.2)
    out = cv2.addWeighted(norm, 1.35, blur, -0.35, 0)
    return out


def draw_quad(frame_bgr: np.ndarray, quad: np.ndarray | None, ok: bool = True) -> np.ndarray:
    out = frame_bgr.copy()
    if quad is not None:
        pts = order_points(quad).astype(np.int32).reshape(-1, 1, 2)
        color = (0, 200, 0) if ok else (0, 165, 255)
        cv2.polylines(out, [pts], True, color, 4, cv2.LINE_AA)
    return out
