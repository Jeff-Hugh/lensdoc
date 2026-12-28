# docscan N2 报告：本地 Web UI

## 已交付

| 文件 | 说明 |
| --- | --- |
| `src/docscan/server.py` | FastAPI 服务：任务管理（内存 + `data/jobs/<id>/job.json` 持久化）、后台单线程解析队列、上传接口、进度回调、Markdown→HTML 预览（pandoc + MathML，离线可用）、图片服务、导出下载（md 包 / .md / docx / LaTeX 包 / .tex / 全部 zip）、删除、失败重试 |
| `src/docscan/mineru_runner.py` | 增加输出流式读取与进度解析（`pages X-Y/N` 与 tqdm 进度 → 10%~82%），支持 `progress_cb(percent, stage)`；其余同 N1 |
| `web/index.html` | 单页前端（无外部 CDN）：拖拽/多选上传、文件排序与移除、档位/导出格式/名称设置、任务列表轮询（状态徽标、进度条、阶段文字）、预览弹窗（渲染预览 / Markdown 源码双 Tab）、各种下载按钮、失败重试与任务删除 |
| `scripts/serve.py` | Web 服务入口（默认 `http://127.0.0.1:8766`） |
| `scripts/test_n2.py` | 端到端回归自检（启动服务→上传→轮询→预览→下载→删除） |

## API

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/` | Web 页面 |
| GET | `/api/config` | tiers / formats / default_tier |
| GET | `/api/jobs` | 任务列表（按提交时间倒序） |
| POST | `/api/jobs` | multipart：`files[]`、`tier`、`formats`(逗号分隔或 all)、`name` → 创建并入队 |
| GET | `/api/jobs/{id}` | 任务状态（status/progress/stage/pages/outputs/error） |
| DELETE | `/api/jobs/{id}` | 删除任务及文件 |
| POST | `/api/jobs/{id}/retry` | 重新入队（失败或已完成任务） |
| GET | `/api/jobs/{id}/preview` | `{html}`：pandoc 渲染片段（MathML 公式、表格、图片指向图片接口） |
| GET | `/api/jobs/{id}/markdown` | 导出用 Markdown 原文（图片链接为 png） |
| GET | `/api/jobs/{id}/images/{path}` | 预览图片（路径穿越防护） |
| GET | `/api/jobs/{id}/download/{kind}` | kind: `md`(zip) / `md_src` / `docx` / `tex`(zip 含 images) / `tex_src` / `all` |

## 实测

- **后端 API**（`scripts/test_n2.py` 全过）：上传中文扫描 PDF → 任务 ~6s 完成（pages=1）→ 预览含 `<h2>` 与 `<table>` → Markdown 接口正常 → 6 种下载均 200 且非空 → 删除返回 404。
- **进度**：上传后状态 `运行中 8% 加载 MinerU 模型 → 82% 解析中 100% → 完成 100%`，前端进度条自动刷新。
- **多图任务**：`synthetic_page.png + page2.png`（basic）→ 2 页合并，md 含两页内容且无 base64。
- **失败处理**：上传伪造 PDF → 任务 `failed`，错误信息在卡片中显示，可重试/删除；删除后列表移除。
- **前端实测（Orca 内置浏览器）**：页面正常加载；上传 scan_cn.pdf → 点击「开始解析」→ 列表出现新任务并自动完成；点击「预览」正常弹出模态框，渲染出标题/段落/表格/图片（图片经 API 加载），切换「Markdown 源码」可用。修复了导出链接按钮样式。

## 使用

```bash
cd docscan
.venv/bin/python scripts/serve.py            # http://127.0.0.1:8766
.venv/bin/python scripts/test_n2.py          # 自检
```

## 已知限制 / 后续（N3 建议）

1. 队列为单线程串行（MinerU 推理吃满 GPU，并行意义不大）；大批量时可后续加并行进程选项。
2. 进度依赖 MinerU 日志文本，按窗口/分块粗粒度估计（解析开始阶段可能停在 8%~10% 数秒）。
3. 无用户系统 / 登录（本地使用；如需局域网共享需加简单访问控制，可放后续）。
4. 所有输入文件合并为一个文档（与 N1 一致）；未做“每个文件单独输出”。
5. 未做 DOCX 样式模板与 LaTeX 编译为 PDF；预览中 MathML 在 Chrome/Safari 原生渲染。
6. `data/jobs/` 会累积历史任务；需手动删除或后续加清理策略。
