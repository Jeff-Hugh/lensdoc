"""OCR 引擎抽象：后续可替换/并存 VLM 与流水线引擎。"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol


@dataclass
class OCRResult:
    markdown: str
    images: list[Path] = field(default_factory=list)
    meta: dict = field(default_factory=dict)


class OCREngine(Protocol):
    name: str

    def warmup(self) -> None: ...

    def recognize(self, image_path: str | Path, prompt: str = "OCR:") -> OCRResult: ...
