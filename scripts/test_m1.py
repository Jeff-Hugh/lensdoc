#!/usr/bin/env python
"""M1 自检：四角排序 / 检测矫正 / 增强 / 连拍状态机。用 `uv run python scripts/test_m1.py` 或 .venv/bin/python"""
import sys
import time
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from capture.auto_capture import AutoCapture  # noqa: E402
from preprocess.correct import enhance, order_points, warp_page  # noqa: E402
from preprocess.pipeline import FrameAnalysis, analyze_frame, correct_and_enhance  # noqa: E402


def test_order_points():
    pts = np.array([[100, 50], [10, 300], [400, 320], [380, 80]], np.float32)
    o = order_points(pts)
    assert o.tolist() == [[100, 50], [380, 80], [400, 320], [10, 300]], o


def test_detect_and_warp():
    page = cv2.imread(str(ROOT / "data/pages/synthetic_page.png"))
    assert page is not None, "先运行 scripts 生成 synthetic_page.png"
    H, W = 1080, 1920
    bg = np.full((H, W, 3), (90, 120, 150), np.uint8)
    src = np.float32([[0, 0], [page.shape[1], 0], [page.shape[1], page.shape[0]], [0, page.shape[0]]])
    dst = np.float32([[300, 80], [1200, 40], [1280, 1010], [260, 1000]])
    M = cv2.getPerspectiveTransform(src, dst)
    warped = cv2.warpPerspective(page, M, (W, H))
    mask = cv2.warpPerspective(np.full(page.shape[:2], 255, np.uint8), M, (W, H))
    frame = bg.copy()
    frame[mask > 128] = warped[mask > 128]
    frame = cv2.GaussianBlur(frame, (0, 0), 0.7)

    a = analyze_frame(frame)
    assert a.doc_present, a.reasons
    assert a.coverage > 0.25, a.coverage
    err = np.abs(a.quad - dst).max()
    assert err < 25, f"quad error {err}"

    out, info = correct_and_enhance(frame, a.quad, a.coverage)
    assert info["warped"] and info["size"][0] > 400
    assert out.mean() > 150 and out.std() > 20


def test_auto_capture_state_machine():
    def mk(ok, present=True, quad=None, cov=0.5):
        return FrameAnalysis(present, cov, quad, {"sharpness": 100, "brightness": 200,
                                                 "overexposed": 0.0, "underexposed": 0.0}, ok, [])
    quad = np.array([[100, 100], [900, 100], [900, 700], [100, 700]], np.float32)
    ac = AutoCapture(stable_frames=3, away_frames=2, min_interval=0.0)
    t = 0.0
    # 搜索阶段：连续 3 个好帧 → 触发一次
    assert not ac.update(mk(False), t)
    assert not ac.update(mk(True, quad=quad), t)
    assert not ac.update(mk(True, quad=quad), t)
    assert ac.update(mk(True, quad=quad), t)  # 第3帧触发
    # 已拍：页面保持不动 → 不再触发
    for _ in range(5):
        assert not ac.update(mk(True, quad=quad), t)
    # 翻页：quad 大幅变化连续 2 帧 → 重新武装
    quad2 = quad + 200
    assert not ac.update(mk(True, quad=quad2), t)
    assert not ac.update(mk(True, quad=quad2), t)
    assert ac.state.armed
    # 新页面稳定 3 帧 → 第二次触发
    for i in range(3):
        trig = ac.update(mk(True, quad=quad2), t)
    assert trig and ac.state.captures == 2, ac.state
    # 移走页面也能重新武装
    quad3 = quad2 + 300
    for i in range(3):
        assert not ac.update(mk(True, quad=quad3), t)
    assert ac.state.armed


if __name__ == "__main__":
    test_order_points(); print("✓ order_points")
    test_detect_and_warp(); print("✓ detect/warp/enhance")
    test_auto_capture_state_machine(); print("✓ auto_capture state machine")
    print("ALL M1 TESTS PASSED")
