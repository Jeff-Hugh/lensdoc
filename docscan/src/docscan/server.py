"""docscan 本地 Web 服务：上传 → 解析队列 → 预览 → 导出下载 + 清理策略 + 可选简单鉴权。"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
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

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, StreamingResponse
from pydantic import BaseModel

from .docx_style import save_style_for_doc
from .cleanup import (
    cleanup_interval_s,
    cleanup_jobs,
    default_max_jobs,
    default_retention_days,
)
import cv2
import numpy as np

from .capture.camera import CameraError
from .capture.session import CameraSessionManager, FORMATS as CAM_FORMATS, TIERS as CAM_TIERS
from .exports import export_docx, export_latex, export_markdown, ensure_markdown
from .mineru_runner import IMAGE_EXTS, parse_to_dir

ROOT = Path(__file__).resolve().parents[2]
WEB_DIR = ROOT / "web"
JOBS_DIR = ROOT / "data" / "jobs"
TIERS = ("flash", "basic", "standard", "advanced")
FORMATS = ("md", "docx", "latex")
ALLOWED_EXTS = {".pdf"} | IMAGE_EXTS
MAX_UPLOAD_MB = 500


# ---------------- auth ----------------
def auth_token() -> str:
    return os.environ.get("DOCSCAN_TOKEN", "").strip()


def _cookie_value(token: str) -> str:
    return hashlib.sha256(("docscan-auth:" + token).encode("utf-8")).hexdigest()


def _login_page(error: str = "") -> str:
    err = f'<div class="err">{error}</div>' if error else ""
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>docscan 登录</title>
<style>body{{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;background:#f4f6f9;
font:14px/1.6 -apple-system,"PingFang SC",sans-serif;color:#1f2937}}
.box{{background:#fff;border:1px solid #e3e8ef;border-radius:14px;padding:28px 30px;width:340px;
box-shadow:0 8px 30px rgba(16,24,40,.08)}}h1{{font-size:17px;margin:0 0 4px}}
p{{margin:0 0 18px;color:#6b7280;font-size:12px}}
input{{width:100%;box-sizing:border-box;border:1px solid #e3e8ef;border-radius:8px;padding:9px 12px;font-size:14px;outline:none}}
input:focus{{border-color:#2563eb}}
button{{margin-top:14px;width:100%;background:#2563eb;color:#fff;border:none;border-radius:8px;padding:10px;font-size:14px;
font-weight:600;cursor:pointer}}button:hover{{background:#1d4ed8}}
.err{{background:#fef2f2;color:#b91c1c;border:1px solid #fecaca;border-radius:8px;padding:8px 10px;font-size:12px;margin-bottom:12px}}
</style></head><body><form class="box" method="post" action="/login">
<h1>📄 docscan</h1><p>该服务已开启访问令牌保护，请输入令牌</p>{err}
<input type="password" name="token" placeholder="访问令牌" autofocus autocomplete="current-password">
<button type="submit">进入</button></form></body></html>"""


def _now() -> float:
    return time.time()


def _safe_name(name: str) -> str:
    base = Path(name).name
    base = re.sub(r"[^\w.\-\u4e00-\u9fff]+", "_", base).strip("._") or "file"
    return base[:120]


def _safe_stem(name: str) -> str:
    stem = Path(name).stem
    stem = re.sub(r"[^\w.\-\u4e00-\u9fff]+", "_", stem).strip("._") or "document"
    return stem[:80]


def _truthy(v: str) -> bool:
    return str(v).strip().lower() in ("1", "true", "on", "yes")


class Job:
    def __init__(self, jid: str, name: str, files: list[str], tier: str, formats: list[str]):
        self.id = jid
        self.name = name
        self.files = files
        self.tier = tier
        self.formats = formats
        self.status = "queued"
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
        self.edited = False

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
            "edited": self.edited,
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
        self._cleanup_thread = threading.Thread(target=self._cleanup_loop, daemon=True)
        self._cleanup_thread.start()

    def _load_existing(self) -> None:
        for d in sorted(JOBS_DIR.iterdir()):
            jf = d / "job.json"
            if not d.is_dir() or not jf.exists():
                continue
            try:
                data = json.loads(jf.read_text(encoding="utf-8"))
                job = Job(data["id"], data["name"], data.get("files", []), data.get("tier", "standard"), data.get("formats", ["md"]))
                for k in ("status", "progress", "stage", "message", "error", "pages", "created",
                          "started", "finished", "parse_s", "outputs", "edited"):
                    setattr(job, k, data.get(k, getattr(job, k)))
                if job.status in ("queued", "running"):
                    job.status = "failed"
                    job.error = "服务重启，任务被中断，请重试"
                    job.stage = "已中断"
                    job.save()
                self.jobs[job.id] = job
            except Exception:
                continue

    # ---- submit ----
    def _create_job(self, name: str, files: list[tuple[str, bytes]], tier: str, fmts: list[str]) -> Job:
        jid = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
        job = Job(jid, name, [], tier, fmts)
        job.dir.mkdir(parents=True, exist_ok=True)
        in_dir = job.dir / "inputs"
        in_dir.mkdir(exist_ok=True)
        saved = []
        for i, (fn, data) in enumerate(files):
            out_name = f"{i:02d}_{_safe_name(fn)}"
            (in_dir / out_name).write_bytes(data)
            saved.append(out_name)
        job.files = saved
        with self.lock:
            self.jobs[jid] = job
            job.save()
        self.q.put(jid)
        return job

    def submit(self, files: list[tuple[str, bytes]], tier: str, formats: list[str],
               name: str = "", split: bool = False) -> list[Job]:
        if not files:
            raise ValueError("至少需要上传一个文件")
        if tier not in TIERS:
            raise ValueError(f"未知档位: {tier}")
        fmts = [f for f in formats if f in FORMATS]
        if not fmts:
            raise ValueError("至少选择一种导出格式")
        for fn, data in files:
            ext = Path(fn).suffix.lower()
            if ext not in ALLOWED_EXTS:
                raise ValueError(f"不支持的文件类型: {fn}（支持 PDF 与常见图片格式）")
        if split:
            jobs = []
            used: dict[str, int] = {}
            for fn, data in files:
                nm = _safe_stem(fn)
                if nm in used:
                    used[nm] += 1
                    nm = f"{nm}-{used[nm]}"
                else:
                    used[nm] = 1
                jobs.append(self._create_job(nm, [(fn, data)], tier, fmts))
            return jobs
        if not name:
            name = _safe_stem(files[0][0]) if len(files) == 1 else "document"
        name = re.sub(r"[\\/:*?\"<>|\s]+", "_", name).strip("._") or "document"
        return [self._create_job(name, files, tier, fmts)]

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

    # ---- cleanup ----
    def cleanup(self, retention_days: float | None = None, max_jobs: int | None = None, dry_run: bool = False) -> dict:
        with self.lock:
            busy = {j.id for j in self.jobs.values() if j.status in ("queued", "running")}
            res = cleanup_jobs(JOBS_DIR, retention_days=retention_days, max_jobs=max_jobs,
                               dry_run=dry_run, skip_ids=busy)
            for d in res["deleted"]:
                self.jobs.pop(d["id"], None)
            return res

    def _cleanup_loop(self) -> None:
        # 启动后先清理一次（延迟几秒避免阻塞启动）
        time.sleep(5)
        while True:
            try:
                self.cleanup()
            except Exception:
                pass
            time.sleep(max(60.0, cleanup_interval_s()))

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
            try:
                save_style_for_doc(out_dir, inputs)
            except Exception:
                pass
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
camera = CameraSessionManager(ROOT / "data" / "camera")


def _auto_submit_page(rec: dict) -> None:
    """auto_parse 开启时：拍摄的页面立即提交一个解析任务。"""
    p = camera.page_path(rec["id"])
    st = camera.settings
    name = "scan-" + time.strftime("%Y%m%d-%H%M%S")
    jobs = manager.submit([(p.name, p.read_bytes())], st["tier"], list(st["formats"]), name)
    job = jobs[0]
    camera.mark_submitted(rec["id"], job.id, job.name)


camera.on_auto_page = _auto_submit_page

@asynccontextmanager
async def lifespan(app):
    yield
    camera.stop()


app = FastAPI(title="docscan", lifespan=lifespan)


# ---------------- auth middleware ----------------
@app.middleware("http")
async def auth_middleware(request: Request, call_next):
    token = auth_token()
    if not token:
        return await call_next(request)
    path = request.url.path
    if path in ("/login", "/favicon.ico"):
        return await call_next(request)
    hdr = request.headers.get("x-auth-token", "")
    cookie = request.cookies.get("docscan_auth", "")
    ok = False
    if hdr and hmac.compare_digest(hdr, token):
        ok = True
    if not ok and cookie and hmac.compare_digest(cookie, _cookie_value(token)):
        ok = True
    if ok:
        return await call_next(request)
    if path.startswith("/api/"):
        return JSONResponse({"detail": "unauthorized"}, status_code=401)
    return RedirectResponse(url="/login", status_code=302)


@app.get("/login", response_class=HTMLResponse)
def login_get():
    if not auth_token():
        return RedirectResponse(url="/", status_code=302)
    return _login_page()


@app.post("/login")
async def login_post(request: Request, token: str = Form("")):
    expected = auth_token()
    if expected and hmac.compare_digest(token.strip(), expected):
        resp = RedirectResponse(url="/", status_code=303)
        resp.set_cookie("docscan_auth", _cookie_value(expected), httponly=True, samesite="lax",
                        max_age=30 * 24 * 3600, path="/")
        return resp
    return _login_page("令牌错误，请重试")


@app.get("/logout")
def logout():
    resp = RedirectResponse(url="/login" if auth_token() else "/", status_code=302)
    resp.delete_cookie("docscan_auth", path="/")
    return resp


# ---------------- pages ----------------
@app.get("/", response_class=HTMLResponse)
def index():
    return FileResponse(WEB_DIR / "index.html")


@app.get("/api/config")
def config():
    return {
        "tiers": TIERS, "formats": FORMATS, "default_tier": "standard",
        "auth_enabled": bool(auth_token()),
        "retention_days": default_retention_days(),
        "max_jobs": default_max_jobs(),
    }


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
    split: str = Form("false"),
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
        jobs = manager.submit(data, tier, fmt_list, name, split=_truthy(split))
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"jobs": [j.to_dict() for j in jobs]}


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


class CleanupReq(BaseModel):
    days: float | None = None
    max_jobs: int | None = None
    dry_run: bool = False


@app.post("/api/cleanup")
def run_cleanup(req: CleanupReq | None = None):
    req = req or CleanupReq()
    res = manager.cleanup(retention_days=req.days, max_jobs=req.max_jobs, dry_run=req.dry_run)
    res["deleted"] = [{k: v for k, v in d.items()} for d in res["deleted"]]
    return res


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


# ---------------- edit / re-export / proofreading ----------------
def _reexport_job(job: Job) -> dict:
    """用当前 markdown（可能已编辑）重新生成 md/docx/tex 导出文件。"""
    out_dir = job.out_dir
    exports_dir = out_dir / "exports"
    exports_dir.mkdir(exist_ok=True)
    name = job.name
    outputs: dict[str, str] = {}
    if "md" in job.formats:
        export_markdown(out_dir, exports_dir / f"{name}.md")
        outputs["md"] = f"exports/{name}.md_assets.zip"
    if "docx" in job.formats:
        export_docx(out_dir, exports_dir / f"{name}.docx")
        outputs["docx"] = f"exports/{name}.docx"
    if "latex" in job.formats:
        export_latex(out_dir, exports_dir / f"{name}.tex")
        outputs["tex"] = f"exports/{name}.tex"
        outputs["tex_zip"] = f"exports/{name}.tex_assets.zip"
    for z in (f"{name}.tex_assets.zip", f"{name}_all.zip"):
        zp = exports_dir / z
        if zp.exists():
            try:
                zp.unlink()
            except Exception:
                pass
    job.outputs = outputs
    return outputs


class MarkdownReq(BaseModel):
    markdown: str


@app.put("/api/jobs/{jid}/markdown")
def update_job_markdown(jid: str, req: MarkdownReq):
    try:
        job = manager.get(jid)
    except KeyError:
        raise HTTPException(404, "job not found")
    if job.status != "done" or not (job.out_dir / "markdown.md").exists():
        raise HTTPException(409, "任务尚未完成，无法编辑")
    if not req.markdown.strip():
        raise HTTPException(400, "Markdown 内容不能为空")
    with manager.lock:
        md_path = job.out_dir / "exports" / f"{job.name}.md"
        ensure_markdown(job.out_dir, md_path)
        md_path.write_text(req.markdown, encoding="utf-8")
        job.edited = True
        _reexport_job(job)
        job.save()
    return {"ok": True, "job": job.to_dict()}


@app.post("/api/jobs/{jid}/reset_markdown")
def reset_job_markdown(jid: str):
    try:
        job = manager.get(jid)
    except KeyError:
        raise HTTPException(404, "job not found")
    if not (job.out_dir / "markdown.md").exists():
        raise HTTPException(409, "任务尚未完成")
    with manager.lock:
        md_path = job.out_dir / "exports" / f"{job.name}.md"
        ensure_markdown(job.out_dir, md_path, regenerate=True)
        job.edited = False
        _reexport_job(job)
        job.save()
    return {"ok": True, "job": job.to_dict()}


def _apply_source_transform(img, m):
    """按 MinerU 的 mineru_source_transforms 归一化仿射矩阵旋转/翻转原页图，使其与 blocks 坐标一致。"""
    import numpy as np

    if m is None:
        return img
    arr = np.asarray(m, dtype=np.float64)
    if arr.ndim != 2 or arr.shape[0] < 2 or arr.shape[1] < 3:
        return img
    # MinerU 的 mineru_source_transforms 是「输出坐标 → 源坐标」的归一化映射，取逆得到源→输出
    M3 = np.eye(3, dtype=np.float64)
    M3[:2, :3] = arr[:2, :3]
    try:
        N3 = np.linalg.inv(M3)
    except Exception:
        return img
    m00, m01, m02 = N3[0, 0], N3[0, 1], N3[0, 2]
    m10, m11, m12 = N3[1, 0], N3[1, 1], N3[1, 2]
    # 单位矩阵 / 近乎不旋转则跳过
    if abs(m00 - 1) < 1e-3 and abs(m11 - 1) < 1e-3 and abs(m01) < 1e-3 and abs(m10) < 1e-3:
        return img
    h, w = img.shape[:2]
    # 判断是否交换横纵（90°/270° 旋转）
    swap = abs(m00) < 0.5 and abs(m11) < 0.5 and (abs(m01) > 0.5 or abs(m10) > 0.5)
    wd, hd = (h, w) if swap else (w, h)
    A = np.array([
        [m00 * wd / w, m01 * wd / h, m02 * wd],
        [m10 * hd / w, m11 * hd / h, m12 * hd],
    ], dtype=np.float32)
    return cv2.warpAffine(img, A, (wd, hd), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_CONSTANT,
                          borderValue=(255, 255, 255))


def _ensure_preview_pages(job: Job) -> tuple[Path, int]:
    """把原始输入（PDF/多图）合成 PDF 并渲染成页面 JPG（缓存），用于原图对照。

    需要与 MinerU 输出的区块坐标方向一致：
    - 图片：合并 PDF 时应用 EXIF 方向（ImageOps.exif_transpose）
    - 任意页：应用 middle_json 中的 mineru_source_transforms（MinerU 自动纠偏/旋转后的坐标变换）
    """
    import pymupdf
    from .mineru_runner import merge_inputs_to_pdf

    prev = job.dir / "preview"
    prev.mkdir(parents=True, exist_ok=True)
    inputs = [job.dir / "inputs" / fn for fn in job.files]
    # 输入签名（缓存失效判断）
    sig_parts = []
    for fp in inputs:
        try:
            stt = fp.stat()
            sig_parts.append(f"{fp.name}:{stt.st_size}:{int(stt.st_mtime)}")
        except OSError:
            sig_parts.append(fp.name)
    inputs_sig = "|".join(sig_parts)

    # 读取 MinerU 的坐标变换表（每页一个归一化仿射矩阵）
    transforms: dict = {}
    try:
        mj = job.out_dir / "middle_json.json"
        if mj.exists():
            mj_data = json.loads(mj.read_text(encoding="utf-8"))
            transforms = (mj_data.get("extensions") or {}).get("mineru_source_transforms") or {}
    except Exception:
        transforms = {}

    meta_path = prev / "meta.json"
    meta = {}
    if meta_path.exists():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except Exception:
            meta = {}
    cache_ok = (meta.get("version") == 3 and meta.get("inputs_sig") == inputs_sig
                and meta.get("transforms") == transforms)
    pdf_path = prev / "input.pdf"
    if not cache_ok or not pdf_path.exists():
        for f in prev.glob("page_*.jpg"):
            try:
                f.unlink()
            except Exception:
                pass
        if pdf_path.exists():
            try:
                pdf_path.unlink()
            except Exception:
                pass
        merge_inputs_to_pdf(inputs, pdf_path)

    doc = pymupdf.open(str(pdf_path))
    n = doc.page_count
    for i in range(n):
        imgp = prev / f"page_{i}.jpg"
        if imgp.exists():
            continue
        page = doc[i]
        scale = max(1.2, min(4.0, 1100.0 / max(1.0, page.rect.width)))
        pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False)
        img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)[:, :, :3].copy()
        img = cv2.cvtColor(img, cv2.COLOR_RGB2BGR)
        m = transforms.get(str(i)) or transforms.get(i)
        if m is not None:
            img = _apply_source_transform(img, m)
        cv2.imwrite(str(imgp), img, [int(cv2.IMWRITE_JPEG_QUALITY), 85])
    doc.close()
    try:
        meta_path.write_text(json.dumps({"version": 3, "inputs_sig": inputs_sig,
                                         "transforms": transforms, "count": n}, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass
    return prev, n


@app.get("/api/jobs/{jid}/pages")
def job_pages(jid: str):
    try:
        job = manager.get(jid)
    except KeyError:
        raise HTTPException(404, "job not found")
    if not job.out_dir.exists():
        raise HTTPException(409, "任务尚未完成")
    try:
        _, n = _ensure_preview_pages(job)
    except Exception as e:
        raise HTTPException(500, f"渲染原页失败: {e}")
    return {"count": n}


@app.get("/api/jobs/{jid}/pages/{page}/image")
def job_page_image(jid: str, page: int):
    try:
        job = manager.get(jid)
    except KeyError:
        raise HTTPException(404, "job not found")
    try:
        prev, n = _ensure_preview_pages(job)
    except Exception as e:
        raise HTTPException(500, f"渲染原页失败: {e}")
    if page < 0 or page >= n:
        raise HTTPException(404, "page out of range")
    return FileResponse(prev / f"page_{page}.jpg")


def _block_text(content) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, dict):
        if content.get("image_path") or content.get("img_path"):
            return "[图片] " + str(content.get("image_path") or content.get("img_path"))
        return _block_text(content.get("content", ""))
    if isinstance(content, list):
        return " ".join(x for x in (_block_text(i) for i in content) if x)
    return str(content)


@app.get("/api/jobs/{jid}/blocks")
def job_blocks(jid: str):
    try:
        job = manager.get(jid)
    except KeyError:
        raise HTTPException(404, "job not found")
    mj = job.out_dir / "middle_json.json"
    if not mj.exists():
        raise HTTPException(404, "blocks not ready")
    try:
        data = json.loads(mj.read_text(encoding="utf-8"))
    except Exception:
        raise HTTPException(500, "无法读取 middle_json.json")
    pages = []
    for i, pg in enumerate(data.get("pages", [])):
        blocks = []
        for b in pg.get("blocks", []):
            bbox = b.get("bbox") or [0, 0, 0, 0]
            try:
                bb = [float(x) for x in bbox[:4]]
            except Exception:
                bb = [0, 0, 0, 0]
            txt = " ".join(_block_text(b.get("content", "")).split())[:500]
            blocks.append({"type": b.get("type", "text"), "bbox": bb, "text": txt})
        pages.append({"page": i, "blocks": blocks})
    return {"pages": pages}


# ---------------- camera (input source) ----------------
class CameraStartReq(BaseModel):
    device_index: int | None = None
    source: str | None = None   # local | url
    url: str | None = None


class CameraAutoReq(BaseModel):
    enabled: bool


class CameraSettingsReq(BaseModel):
    auto_parse: bool | None = None
    tier: str | None = None
    formats: list[str] | None = None


class CameraRotateReq(BaseModel):
    angle: int = 90


class CameraReorderReq(BaseModel):
    ids: list[str]


class CameraClearReq(BaseModel):
    pending_only: bool = False


class CameraParseReq(BaseModel):
    name: str = ""
    tier: str | None = None
    formats: list[str] | None = None


@app.get("/camera", response_class=HTMLResponse)
def camera_page():
    return FileResponse(WEB_DIR / "camera.html")


@app.get("/api/camera/devices")
def camera_devices():
    return camera.devices()


@app.get("/api/camera/status")
def camera_status():
    return camera.status()


@app.post("/api/camera/start")
def camera_start(req: CameraStartReq | None = None):
    try:
        if req is not None and (req.source == "url" or (req.url and req.url.strip() and req.source != "local")):
            camera.start(url=req.url, source="url")
        else:
            camera.start(None if req is None else req.device_index)
    except CameraError as e:
        raise HTTPException(500, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))
    return camera.status()


@app.post("/api/camera/stop")
def camera_stop():
    camera.stop()
    return camera.status()


@app.post("/api/camera/auto")
def camera_auto(req: CameraAutoReq):
    camera.set_auto(req.enabled)
    return camera.status()


@app.post("/api/camera/settings")
def camera_settings(req: CameraSettingsReq):
    try:
        camera.set_settings(auto_parse=req.auto_parse, tier=req.tier, formats=req.formats)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return camera.status()


@app.get("/api/camera/stream")
def camera_stream():
    boundary = b"--frame"

    def gen():
        while True:
            vis = camera.annotated_frame()
            if vis is None:
                time.sleep(0.08)
                continue
            ok, jpg = cv2.imencode(".jpg", vis, [cv2.IMWRITE_JPEG_QUALITY, 72])
            if ok:
                yield boundary + b"\r\nContent-Type: image/jpeg\r\n\r\n" + jpg.tobytes() + b"\r\n"
            time.sleep(0.06)

    return StreamingResponse(gen(), media_type="multipart/x-mixed-replace; boundary=frame")


@app.post("/api/camera/capture")
def camera_capture():
    try:
        rec = camera.capture(auto=False)
    except Exception as e:
        raise HTTPException(500, str(e))
    return rec


@app.get("/api/camera/session")
def camera_session():
    return camera.list_pages()


@app.get("/api/camera/session/{pid}/image")
def camera_page_image(pid: str):
    try:
        fp = camera.page_path(pid)
    except KeyError:
        raise HTTPException(404, "page not found")
    return FileResponse(fp)


@app.post("/api/camera/session/{pid}/rotate")
def camera_page_rotate(pid: str, req: CameraRotateReq):
    try:
        return camera.rotate(pid, req.angle)
    except KeyError:
        raise HTTPException(404, "page not found")
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.delete("/api/camera/session/{pid}")
def camera_page_delete(pid: str):
    if not camera.delete(pid):
        raise HTTPException(404, "page not found")
    return {"ok": True}


@app.post("/api/camera/session/reorder")
def camera_session_reorder(req: CameraReorderReq):
    return camera.reorder(req.ids)


@app.post("/api/camera/session/clear")
def camera_session_clear(req: CameraClearReq | None = None):
    n = camera.clear(pending_only=bool(req and req.pending_only))
    return {"removed": n, "pages": camera.list_pages()}


@app.post("/api/camera/parse")
def camera_parse(req: CameraParseReq):
    pending = camera.pending_pages()
    if not pending:
        raise HTTPException(400, "没有待解析的页面（请先拍照，或已有页面都已提交解析）")
    tier = req.tier or camera.settings.get("tier", "standard")
    formats = req.formats or list(camera.settings.get("formats", ["md", "docx", "latex"]))
    if tier not in TIERS:
        raise HTTPException(400, f"未知档位: {tier}")
    fmts = [f for f in formats if f in FORMATS]
    if not fmts:
        raise HTTPException(400, "至少选择一种导出格式")
    name = req.name.strip() or ("scan-" + time.strftime("%Y%m%d-%H%M%S"))
    data: list[tuple[str, bytes]] = []
    for p in pending:
        fp = camera.page_path(p["id"])
        data.append((fp.name, fp.read_bytes()))
    try:
        jobs = manager.submit(data, tier, fmts, name)
    except ValueError as e:
        raise HTTPException(400, str(e))
    job = jobs[0]
    for p in pending:
        camera.mark_submitted(p["id"], job.id, job.name)
    return {"job": job.to_dict(), "pages": len(pending), "name": job.name}
