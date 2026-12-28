"""docscan 本地 Web 服务：上传 → 解析队列 → 预览 → 导出下载。"""
from __future__ import annotations

import json
import queue
import re
import shutil
import threading
import time
import uuid
import zipfile
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse
from pydantic import BaseModel

from .exports import export_docx, export_latex, export_markdown, ensure_markdown
from .mineru_runner import IMAGE_EXTS, parse_to_dir

ROOT = Path(__file__).resolve().parents[2]
WEB_DIR = ROOT / "web"
JOBS_DIR = ROOT / "data" / "jobs"
TIERS = ("flash", "basic", "standard", "advanced")
FORMATS = ("md", "docx", "latex")
ALLOWED_EXTS = {".pdf"} | IMAGE_EXTS
MAX_UPLOAD_MB = 500


def _now() -> float:
    return time.time()


def _safe_name(name: str) -> str:
    base = Path(name).name
    base = re.sub(r"[^\w.\-\u4e00-\u9fff]+", "_", base).strip("._") or "file"
    return base[:120]


class Job:
    def __init__(self, jid: str, name: str, files: list[str], tier: str, formats: list[str]):
        self.id = jid
        self.name = name
        self.files = files  # 原始文件名列表（顺序）
        self.tier = tier
        self.formats = formats
        self.status = "queued"  # queued | running | done | failed
        self.progress = 0.0
        self.stage = "排队中"
        self.message = ""
        self.error = ""
        self.pages: int | None = None
        self.created = _now()
        self.started: float | None = None
        self.finished: float | None = None
        self.parse_s: float | None = None
        self.outputs: dict[str, str] = {}

    @property
    def dir(self) -> Path:
        return JOBS_DIR / self.id

    @property
    def out_dir(self) -> Path:
        return self.dir / "out"

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id, "name": self.name, "files": self.files,
            "tier": self.tier, "formats": self.formats,
            "status": self.status, "progress": round(self.progress, 1),
            "stage": self.stage, "message": self.message, "error": self.error,
            "pages": self.pages, "created": self.created, "started": self.started,
            "finished": self.finished, "parse_s": self.parse_s,
            "outputs": self.outputs,
            "has_preview": (self.out_dir / "exports" / f"{self.name}.md").exists(),
        }

    def save(self) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        data = self.to_dict()
        data["inputs"] = self.files
        (self.dir / "job.json").write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


class JobManager:
    def __init__(self):
        self.lock = threading.RLock()
        self.jobs: dict[str, Job] = {}
        self.q: "queue.Queue[str]" = queue.Queue()
        JOBS_DIR.mkdir(parents=True, exist_ok=True)
        self._load_existing()
        self.worker = threading.Thread(target=self._worker_loop, daemon=True)
        self.worker.start()

    def _load_existing(self) -> None:
        for d in sorted(JOBS_DIR.iterdir()):
            jf = d / "job.json"
            if not d.is_dir() or not jf.exists():
                continue
            try:
                data = json.loads(jf.read_text(encoding="utf-8"))
                job = Job(data["id"], data["name"], data.get("files", []), data.get("tier", "standard"), data.get("formats", ["md"]))
                for k in ("status", "progress", "stage", "message", "error", "pages", "created",
                          "started", "finished", "parse_s", "outputs"):
                    setattr(job, k, data.get(k, getattr(job, k)))
                if job.status in ("queued", "running"):
                    job.status = "failed"
                    job.error = "服务重启，任务被中断，请重试"
                    job.stage = "已中断"
                    job.save()
                self.jobs[job.id] = job
            except Exception:
                continue

    def submit(self, files: list[tuple[str, bytes]], tier: str, formats: list[str], name: str = "") -> Job:
        if not files:
            raise ValueError("至少需要上传一个文件")
        if tier not in TIERS:
            raise ValueError(f"未知档位: {tier}")
        fmts = [f for f in formats if f in FORMATS]
        if not fmts:
            raise ValueError("至少选择一种导出格式")
        jid = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
        names = [_safe_name(fn) for fn, _ in files]
        if not name:
            name = Path(names[0]).stem if len(names) == 1 else "document"
        name = re.sub(r"[\\/:*?\"<>|\s]+", "_", name).strip("._") or "document"
        job = Job(jid, name, names, tier, fmts)
        job.dir.mkdir(parents=True, exist_ok=True)
        in_dir = job.dir / "inputs"
        in_dir.mkdir(exist_ok=True)
        saved = []
        for i, ((fn, data), safe) in enumerate(zip(files, names)):
            ext = Path(fn).suffix.lower()
            if ext not in ALLOWED_EXTS:
                raise ValueError(f"不支持的文件类型: {fn}（支持 PDF 与常见图片格式）")
            out_name = f"{i:02d}_{safe}"
            (in_dir / out_name).write_bytes(data)
            saved.append(out_name)
        job.files = saved
        with self.lock:
            self.jobs[jid] = job
            job.save()
        self.q.put(jid)
        return job

    def get(self, jid: str) -> Job:
        with self.lock:
            job = self.jobs.get(jid)
        if job is None:
            raise KeyError(jid)
        return job

    def delete(self, jid: str) -> bool:
        with self.lock:
            job = self.jobs.pop(jid, None)
        if job is None:
            return False
        shutil.rmtree(job.dir, ignore_errors=True)
        return True

    def retry(self, jid: str) -> Job:
        with self.lock:
            job = self.get(jid)
            if job.status in ("queued", "running"):
                raise RuntimeError("任务正在进行中")
            job.status = "queued"
            job.progress = 0.0
            job.stage = "排队中"
            job.error = ""
            job.message = ""
            job.finished = None
            job.save()
        self.q.put(jid)
        return job

    def _worker_loop(self) -> None:
        while True:
            jid = self.q.get()
            try:
                job = self.get(jid)
                self._run(job)
            except Exception:
                pass

    def _run(self, job: Job) -> None:
        with self.lock:
            job.status = "running"
            job.started = _now()
            job.progress = 1.0
            job.stage = "启动解析"
            job.save()
        try:
            in_dir = job.dir / "inputs"
            inputs = [in_dir / fn for fn in job.files]
            out_dir = job.out_dir
            if out_dir.exists():
                shutil.rmtree(out_dir)
            out_dir.mkdir(parents=True, exist_ok=True)

            def progress_cb(percent: float, stage: str):
                with self.lock:
                    job.progress = max(job.progress, min(99.0, percent))
                    job.stage = stage
                job.save()

            info = parse_to_dir(
                inputs, out_dir, tier=job.tier,
                progress_cb=progress_cb,
                log=lambda *a, **k: None,
            )
            job.pages = info.get("pages")
            job.parse_s = info.get("parse_s")
            progress_cb(88, "导出文件")

            exports_dir = out_dir / "exports"
            exports_dir.mkdir(exist_ok=True)
            outputs: dict[str, str] = {}
            if "md" in job.formats:
                progress_cb(90, "导出 Markdown")
                export_markdown(out_dir, exports_dir / f"{job.name}.md")
                outputs["md"] = f"exports/{job.name}.md_assets.zip"
            if "docx" in job.formats:
                progress_cb(94, "导出 DOCX")
                export_docx(out_dir, exports_dir / f"{job.name}.docx")
                outputs["docx"] = f"exports/{job.name}.docx"
            if "latex" in job.formats:
                progress_cb(97, "导出 LaTeX")
                export_latex(out_dir, exports_dir / f"{job.name}.tex")
                outputs["tex"] = f"exports/{job.name}.tex"
                outputs["tex_zip"] = f"exports/{job.name}.tex_assets.zip"
            with self.lock:
                job.outputs = outputs
                job.progress = 100.0
                job.stage = "完成"
                job.status = "done"
                job.finished = _now()
                job.save()
        except Exception as e:
            with self.lock:
                job.status = "failed"
                job.stage = "失败"
                job.error = str(e)[-2000:]
                job.finished = _now()
                job.save()


manager = JobManager()


@asynccontextmanager
async def lifespan(app: FastAPI):
    yield


app = FastAPI(title="docscan", lifespan=lifespan)


# ---------------- pages ----------------
@app.get("/", response_class=HTMLResponse)
def index():
    return FileResponse(WEB_DIR / "index.html")


@app.get("/api/config")
def config():
    return {"tiers": TIERS, "formats": FORMATS, "default_tier": "standard"}


@app.get("/api/jobs")
def list_jobs():
    with manager.lock:
        jobs = sorted(manager.jobs.values(), key=lambda j: j.created, reverse=True)
        return [j.to_dict() for j in jobs]


@app.post("/api/jobs")
async def create_job(
    files: list[UploadFile] = File(...),
    tier: str = Form("standard"),
    formats: str = Form("md,docx,latex"),
    name: str = Form(""),
):
    data: list[tuple[str, bytes]] = []
    total = 0
    for f in files:
        content = await f.read()
        total += len(content)
        if total > MAX_UPLOAD_MB * 1024 * 1024:
            raise HTTPException(413, f"上传文件总大小超过 {MAX_UPLOAD_MB}MB")
        data.append((f.filename or "file", content))
    fmt_list = [x.strip().lower() for x in formats.split(",") if x.strip()]
    if "all" in fmt_list:
        fmt_list = list(FORMATS)
    try:
        job = manager.submit(data, tier, fmt_list, name)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return job.to_dict()


@app.get("/api/jobs/{jid}")
def get_job(jid: str):
    try:
        return manager.get(jid).to_dict()
    except KeyError:
        raise HTTPException(404, "job not found")


@app.delete("/api/jobs/{jid}")
def delete_job(jid: str):
    if not manager.delete(jid):
        raise HTTPException(404, "job not found")
    return {"ok": True}


@app.post("/api/jobs/{jid}/retry")
def retry_job(jid: str):
    try:
        return manager.retry(jid).to_dict()
    except KeyError:
        raise HTTPException(404, "job not found")
    except RuntimeError as e:
        raise HTTPException(409, str(e))


def _job_export_path(job: Job, rel: str) -> Path:
    """安全解析 job out 目录下的文件路径。"""
    base = (job.out_dir / "exports").resolve()
    target = (job.out_dir / rel).resolve()
    if not str(target).startswith(str(job.out_dir.resolve())) or not target.exists():
        raise HTTPException(404, "file not found")
    return target


@app.get("/api/jobs/{jid}/markdown", response_class=PlainTextResponse)
def job_markdown(jid: str):
    try:
        job = manager.get(jid)
    except KeyError:
        raise HTTPException(404, "job not found")
    md = job.out_dir / "exports" / f"{job.name}.md"
    if not md.exists():
        raise HTTPException(404, "markdown not ready")
    return md.read_text(encoding="utf-8")


@app.get("/api/jobs/{jid}/preview")
def job_preview(jid: str):
    import pypandoc

    try:
        job = manager.get(jid)
    except KeyError:
        raise HTTPException(404, "job not found")
    out_dir = job.out_dir
    if not (out_dir / "markdown.md").exists():
        raise HTTPException(409, "解析尚未完成")
    exports_dir = out_dir / "exports"
    md = ensure_markdown(out_dir, exports_dir / f"{job.name}.md")
    html = pypandoc.convert_file(
        str(md), "html5",
        format="markdown+tex_math_dollars+pipe_tables+raw_html+implicit_figures",
        extra_args=["--mathml", "--resource-path", str(md.parent)],
    )
    html = html.replace('src="images/', f'src="/api/jobs/{jid}/images/')
    return {"html": html, "html_with_header": True}


@app.get("/api/jobs/{jid}/images/{path:path}")
def job_image(jid: str, path: str):
    try:
        job = manager.get(jid)
    except KeyError:
        raise HTTPException(404, "job not found")
    images_dir = (job.out_dir / "exports" / "images").resolve()
    target = (images_dir / path).resolve()
    if not str(target).startswith(str(images_dir)) or not target.exists():
        raise HTTPException(404, "image not found")
    return FileResponse(target)


def _make_tex_zip(job: Job) -> Path:
    exports_dir = job.out_dir / "exports"
    zip_path = exports_dir / f"{job.name}.tex_assets.zip"
    if not zip_path.exists():
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
            z.write(exports_dir / f"{job.name}.tex", f"{job.name}.tex")
            images = exports_dir / "images"
            if images.exists():
                for f in images.rglob("*"):
                    if f.is_file():
                        z.write(f, f"images/{f.name}")
    return zip_path


def _make_all_zip(job: Job) -> Path:
    exports_dir = job.out_dir / "exports"
    zip_path = exports_dir / f"{job.name}_all.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
        for f in exports_dir.rglob("*"):
            if f.is_file() and f != zip_path and not f.name.endswith((".zip",)):
                z.write(f, f.relative_to(exports_dir))
    return zip_path


@app.get("/api/jobs/{jid}/download/{kind}")
def job_download(jid: str, kind: str):
    try:
        job = manager.get(jid)
    except KeyError:
        raise HTTPException(404, "job not found")
    exports_dir = job.out_dir / "exports"
    name = job.name
    if kind == "md":
        fp = exports_dir / f"{name}.md_assets.zip"
    elif kind == "md_src":
        fp = exports_dir / f"{name}.md"
    elif kind == "docx":
        fp = exports_dir / f"{name}.docx"
    elif kind == "tex":
        fp = _make_tex_zip(job)
    elif kind == "tex_src":
        fp = exports_dir / f"{name}.tex"
    elif kind == "all":
        fp = _make_all_zip(job)
    else:
        raise HTTPException(400, f"未知下载类型: {kind}")
    if not fp.exists():
        raise HTTPException(404, f"{kind} 尚未生成（请确认该格式已在任务中勾选）")
    return FileResponse(fp, filename=fp.name)
