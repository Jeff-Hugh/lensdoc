"""任务输出清理策略：按保留天数 + 最大任务数删除已完成/失败的旧任务。"""
from __future__ import annotations

import json
import os
import shutil
import time
from pathlib import Path


def default_retention_days() -> float:
    try:
        return float(os.environ.get("DOCSCAN_RETENTION_DAYS", "7"))
    except ValueError:
        return 7.0


def default_max_jobs() -> int:
    try:
        return int(os.environ.get("DOCSCAN_MAX_JOBS", "100"))
    except ValueError:
        return 100


def cleanup_interval_s() -> float:
    try:
        return float(os.environ.get("DOCSCAN_CLEAN_INTERVAL_H", "1")) * 3600.0
    except ValueError:
        return 3600.0


def default_jobs_dir() -> Path:
    return Path(__file__).resolve().parents[2] / "data" / "jobs"


def dir_size(path: Path) -> int:
    total = 0
    for root, _, files in os.walk(path):
        for fn in files:
            try:
                total += os.path.getsize(os.path.join(root, fn))
            except OSError:
                pass
    return total


def cleanup_jobs(
    jobs_dir: Path | None = None,
    *,
    retention_days: float | None = None,
    max_jobs: int | None = None,
    dry_run: bool = False,
    now: float | None = None,
    skip_ids: set[str] | None = None,
) -> dict:
    """执行清理。保留正在运行/排队的任务；按规则删除其余旧任务目录。

    规则：
    1) retention_days > 0：删除完成/失败时间早于 now - retention_days 天的任务
    2) max_jobs > 0：剩余任务数超过 max_jobs 时，按时间从旧到新删除（跳过运行中）
    """
    jobs_dir = Path(jobs_dir) if jobs_dir else default_jobs_dir()
    retention_days = default_retention_days() if retention_days is None else retention_days
    max_jobs = default_max_jobs() if max_jobs is None else max_jobs
    now = time.time() if now is None else now
    skip_ids = skip_ids or set()
    deleted: list[dict] = []
    freed = 0

    if not jobs_dir.exists():
        return {"deleted": [], "freed_bytes": 0, "remaining": 0, "dry_run": dry_run}

    entries = []
    for d in jobs_dir.iterdir():
        if not d.is_dir():
            continue
        jf = d / "job.json"
        try:
            data = json.loads(jf.read_text(encoding="utf-8")) if jf.exists() else {}
        except Exception:
            data = {}
        status = data.get("status", "unknown")
        ts = data.get("finished") or data.get("started") or data.get("created") or (jf.stat().st_mtime if jf.exists() else d.stat().st_mtime)
        entries.append({"id": d.name, "dir": d, "status": status, "ts": float(ts), "size": dir_size(d)})

    deletable = [e for e in entries if e["status"] not in ("queued", "running") and e["id"] not in skip_ids]
    to_delete: dict[str, dict] = {}

    if retention_days and retention_days > 0:
        cutoff = now - retention_days * 86400.0
        for e in deletable:
            if e["ts"] < cutoff:
                to_delete[e["id"]] = {**e, "reason": f"超过保留期 {retention_days:g} 天"}

    remaining = [e for e in entries if e["id"] not in to_delete]
    if max_jobs and max_jobs > 0 and len(remaining) > max_jobs:
        excess = len(remaining) - max_jobs
        # 优先删除可删的旧任务
        old_first = sorted([e for e in remaining if e["status"] not in ("queued", "running") and e["id"] not in skip_ids],
                           key=lambda e: e["ts"])
        for e in old_first[:excess]:
            to_delete[e["id"]] = {**e, "reason": f"超过最大任务数 {max_jobs}"}

    for e in to_delete.values():
        if not dry_run:
            shutil.rmtree(e["dir"], ignore_errors=True)
        freed += e["size"]
        deleted.append({"id": e["id"], "reason": e["reason"], "size": e["size"], "status": e["status"]})

    return {
        "deleted": deleted,
        "freed_bytes": freed,
        "remaining": len(entries) - len(deleted),
        "dry_run": dry_run,
        "retention_days": retention_days,
        "max_jobs": max_jobs,
    }
