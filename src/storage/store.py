"""页面元数据存储（JSON 索引 + 本地图片文件）。多用户预留：带 session 字段。"""
from __future__ import annotations

import json
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path


@dataclass
class PageRecord:
    id: str
    created: float
    image: str                 # 相对 data/pages/pages 的路径
    width: int
    height: int
    session: str = "local"
    order: int = 0
    info: dict = field(default_factory=dict)


class PageStore:
    def __init__(self, root: str | Path = "data/pages"):
        self.root = Path(root)
        self.pages_dir = self.root / "pages"
        self.pages_dir.mkdir(parents=True, exist_ok=True)
        self.index_path = self.root / "index.json"
        self._lock = threading.Lock()
        self._pages: list[PageRecord] = []
        self._load()

    def _load(self) -> None:
        if self.index_path.exists():
            try:
                data = json.loads(self.index_path.read_text())
                self._pages = [PageRecord(**p) for p in data]
            except Exception:
                self._pages = []

    def _save(self) -> None:
        self.index_path.write_text(json.dumps([asdict(p) for p in self._pages], ensure_ascii=False, indent=1))

    def add(self, image_path: Path, width: int, height: int, info: dict | None = None, session: str = "local") -> PageRecord:
        with self._lock:
            pid = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
            order = (max((p.order for p in self._pages), default=0) + 1)
            rec = PageRecord(id=pid, created=time.time(), image=str(image_path.relative_to(self.pages_dir)),
                             width=width, height=height, session=session, order=order, info=info or {})
            self._pages.append(rec)
            self._save()
            return rec

    def list(self, session: str | None = None) -> list[PageRecord]:
        with self._lock:
            pages = [p for p in self._pages if session is None or p.session == session]
            return sorted(pages, key=lambda p: p.order)

    def get(self, pid: str) -> PageRecord | None:
        return next((p for p in self._pages if p.id == pid), None)

    def delete(self, pid: str) -> bool:
        with self._lock:
            rec = self.get(pid)
            if rec is None:
                return False
            self._pages = [p for p in self._pages if p.id != pid]
            fp = self.pages_dir / rec.image
            if fp.exists():
                fp.unlink()
            self._save()
            return True

    def update_size(self, pid: str, width: int, height: int) -> None:
        with self._lock:
            rec = self.get(pid)
            if rec is not None:
                rec.width, rec.height = int(width), int(height)
                self._save()

    def reorder(self, ids: list[str]) -> None:
        with self._lock:
            pos = {pid: i for i, pid in enumerate(ids)}
            for p in self._pages:
                if p.id in pos:
                    p.order = pos[p.id]
            self._save()
