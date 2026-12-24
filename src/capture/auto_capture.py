"""连拍翻页状态机：稳定好页 → 抓拍 → 等翻页/移走 → 重新武装。"""
from __future__ import annotations

import time
from dataclasses import dataclass, field

import numpy as np


def _quad_diff(q1: np.ndarray | None, q2: np.ndarray | None) -> float:
    """四角点平均位移 / 文档对角线长度（0~1）。"""
    if q1 is None or q2 is None:
        return 1.0
    q1 = np.asarray(q1, dtype=np.float32).reshape(-1, 2)
    q2 = np.asarray(q2, dtype=np.float32).reshape(-1, 2)
    diag = float(np.linalg.norm(q1.mean(axis=0) - q1[0]) + np.linalg.norm(q1.mean(axis=0) - q1[2]))
    diag = max(diag, 1.0)
    return float(np.mean(np.linalg.norm(q1 - q2, axis=1)) / diag)


@dataclass
class AutoState:
    armed: bool = True
    stable: int = 0
    away: int = 0
    last_capture_ts: float = 0.0
    captures: int = 0
    events: list[dict] = field(default_factory=list)


class AutoCapture:
    def __init__(self, stable_frames: int = 6, away_frames: int = 4,
                 min_interval: float = 1.5, quad_change_ratio: float = 0.18,
                 coverage_change: float = 0.15):
        self.stable_frames = stable_frames
        self.away_frames = away_frames
        self.min_interval = min_interval
        self.quad_change_ratio = quad_change_ratio
        self.coverage_change = coverage_change
        self.state = AutoState()
        self._last_quad: np.ndarray | None = None
        self._last_cov: float = 0.0

    def reset(self) -> None:
        self.state.armed = True
        self.state.stable = 0
        self.state.away = 0
        self._last_quad = None
        self._last_cov = 0.0

    def update(self, analysis, now: float | None = None) -> bool:
        """喂入每帧分析结果，返回 True 表示此刻应抓拍。"""
        now = time.time() if now is None else now
        st = self.state
        if not st.armed:
            # 已拍过：等待页面被取走或被翻到新页
            changed = False
            if not analysis.doc_present:
                changed = True
            else:
                qdiff = _quad_diff(analysis.quad, self._last_quad)
                cdiff = abs(analysis.coverage - self._last_cov)
                if qdiff > self.quad_change_ratio or cdiff > self.coverage_change:
                    changed = True
            st.away = st.away + 1 if changed else 0
            if st.away >= self.away_frames:
                st.armed = True
                st.stable = 0
                st.away = 0
                self._last_quad = None
                self._last_cov = 0.0
            return False

        # 搜索新的一页：需要连续稳定且质量合格
        if analysis.ok:
            st.stable += 1
        else:
            st.stable = 0
        if st.stable >= self.stable_frames and now - st.last_capture_ts >= self.min_interval:
            st.armed = False
            st.stable = 0
            st.away = 0
            st.last_capture_ts = now
            st.captures += 1
            self._last_quad = None if analysis.quad is None else analysis.quad.copy()
            self._last_cov = analysis.coverage
            st.events.append({"ts": now, "kind": "capture", "captures": st.captures})
            return True
        return False
