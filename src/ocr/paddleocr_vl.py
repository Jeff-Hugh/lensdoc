"""PaddleOCR-VL (MLX) 引擎封装。"""
from __future__ import annotations

import time
from pathlib import Path

import mlx.core as mx
from mlx_vlm import load
from mlx_vlm.prompt_utils import apply_chat_template
from mlx_vlm.utils import load_config

from .engine import OCRResult


class PaddleOCRVL:
    name = "paddleocr-vl-mlx"

    def __init__(self, model_path: str = "data/models/paddleocr-vl-4bit"):
        self.model_path = model_path
        self.model = None
        self.processor = None
        self.config = None

    def warmup(self) -> None:
        if self.model is None:
            self.model, self.processor = load(self.model_path)
            self.config = load_config(self.model_path)

    def recognize(
        self,
        image_path: str | Path,
        prompt: str = "OCR:",
        *,
        max_tokens: int = 2048,
        repetition_penalty: float = 1.0,
        temperature: float = 0.0,
    ) -> OCRResult:
        from mlx_vlm.generate import generate

        self.warmup()
        image_path = str(image_path)
        formatted = apply_chat_template(
            self.processor, self.config, prompt, num_images=1
        )
        t0 = time.perf_counter()
        out = generate(
            self.model,
            self.processor,
            formatted,
            image=[image_path],
            max_tokens=max_tokens,
            temperature=temperature,
            repetition_penalty=repetition_penalty,
        )
        wall = time.perf_counter() - t0
        text = getattr(out, "text", None) or str(out)
        meta = {
            "wall_s": round(wall, 2),
            "prompt_tokens": getattr(out, "prompt_tokens", None),
            "generation_tokens": getattr(out, "generation_tokens", None),
            "generation_tps": getattr(out, "generation_tps", None),
            "prompt_tps": getattr(out, "prompt_tps", None),
        }
        return OCRResult(markdown=text, meta=meta)
