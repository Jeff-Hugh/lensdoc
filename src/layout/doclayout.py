"""PP-DocLayoutV3 (ONNX) 版面分析：输出带类型与阅读顺序的区域框。"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
import onnxruntime as ort

LABELS = [
    "abstract", "algorithm", "aside_text", "chart", "content", "display_formula",
    "doc_title", "figure_title", "footer", "footer_image", "footnote",
    "formula_number", "header", "header_image", "image", "inline_formula",
    "number", "paragraph_title", "reference", "reference_content", "seal",
    "table", "text", "vertical_text", "vision_footnote",
]


@dataclass
class LayoutBox:
    label: str
    score: float
    bbox: tuple[float, float, float, float]  # xmin, ymin, xmax, ymax (原图坐标)
    order: int


class DocLayoutONNX:
    def __init__(self, model_dir: str = "data/models/pp-doclayoutv3-onnx", size: int = 800,
                 imagenet_norm: bool = True):
        self.session = ort.InferenceSession(
            str(Path(model_dir) / "PP-DocLayoutV3.onnx"),
            providers=["CPUExecutionProvider"],
        )
        self.input_names = [i.name for i in self.session.get_inputs()]
        self.size = size
        self.imagenet_norm = imagenet_norm
        cfg = Path(model_dir) / "config.json"
        self.labels = LABELS
        if cfg.exists():
            self.labels = json.loads(cfg.read_text()).get("label_list", LABELS)

    def detect(self, image_path: str | Path, score_thr: float = 0.5) -> list[LayoutBox]:
        img = cv2.imread(str(image_path))
        h, w = img.shape[:2]
        resized = cv2.resize(img, (self.size, self.size), interpolation=cv2.INTER_LINEAR)
        rgb = cv2.cvtColor(resized, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
        if self.imagenet_norm:
            mean = np.array([0.485, 0.456, 0.406], dtype=np.float32)
            std = np.array([0.229, 0.224, 0.225], dtype=np.float32)
            rgb = (rgb - mean) / std
        blob = rgb.transpose(2, 0, 1)[np.newaxis, ...]
        feed = {
            self.input_names[0]: np.array([[self.size, self.size]], dtype=np.float32),
            self.input_names[1]: blob,
            self.input_names[2]: np.array([[1.0, 1.0]], dtype=np.float32),
        }
        out = self.session.run(None, feed)[0]
        boxes = out[out[:, 1] > score_thr]
        sx, sy = w / self.size, h / self.size
        result = [
            LayoutBox(
                label=self.labels[int(b[0])],
                score=float(b[1]),
                bbox=(float(b[2]) * sx, float(b[3]) * sy, float(b[4]) * sx, float(b[5]) * sy),
                order=int(b[6]),
            )
            for b in boxes
        ]
        result.sort(key=lambda b: b.order)
        return result
