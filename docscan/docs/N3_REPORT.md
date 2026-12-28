# docscan N3 报告：批量与单独输出 / DOCX 模板 / 清理策略 / 局域网与鉴权

## 1. 批量目录与每文件单独输出

**CLI**
- 输入为目录时**默认逐文件单独输出**到 `out/<文件名>/`，生成 `out/batch_summary.json`（总数/成功/失败/每文件页数耗时与导出文件）；单个失败不中断，最终返回码非 0。
- 多个显式文件仍默认合并为一个文档；`--split` 强制逐文件，`--merge` 强制合并，`--recursive` 递归子目录。
- 支持 `.pdf` 与图片（`.png/.jpg/.jpeg/.webp/.bmp/.tif/.tiff/.avif/.heic`），顺序按文件名排序；同名 stem 自动加后缀。
- 实测：目录含 2 张图片（basic、三格式）→ 两个子目录各自产出 md/docx/tex，总耗时 8.0s，`batch_summary.json` 记录完整。

**Web**
- 上传区新增「选择文件 / 选择文件夹」按钮（文件夹用 `webkitdirectory`），文件列表沿用排序/删除。
- 新增「每个文件单独输出」勾选框：`POST /api/jobs` 新增 `split=true|false`；`split=true` 时每个文件创建一个独立任务（各自名称取文件名 stem，重名自动加后缀），返回 `{"jobs":[...]}`；不勾选时保持合并行为。
- 实测（test_n3）：2 张图片 split 提交 → 2 个独立任务全部完成，各自 md/docx 可下载。

## 2. DOCX 样式模板

- 新增 `scripts/make_reference_docx.py`：以 pandoc 默认 `reference.docx` 为基底（`templates/docx/base.docx`）生成 `templates/docx/reference.docx`：
  - 正文 Normal：Times New Roman + 宋体，11pt，行距 1.45，段后 6pt
  - 标题：Arial + 黑体，加粗深色；Title 22pt / H1 18pt / H2 15pt / H3 13pt / H4 12pt，标题段前段后间距与 keep-with-next
  - 表格 Table 样式加灰色细边框；图表注居中 10pt 灰色；代码 Menlo 9.5pt；超链接蓝色
- `export_docx()` 默认自动使用该模板；`--reference-docx` 可覆盖。
- 实测：导出 docx 的 `word/styles.xml` 含 宋体/黑体，`Heading1` 为黑体 18pt（sz=36）。

## 3. 清理策略

- 新模块 `src/docscan/cleanup.py`：`cleanup_jobs(jobs_dir, retention_days, max_jobs, dry_run, skip_ids)`
  - 规则 1：完成/失败时间超过 `retention_days` 天 → 删除
  - 规则 2：剩余任务数超过 `max_jobs` → 从最旧的可删任务开始删除
  - 保护：`queued/running` 任务永不删除；返回删除列表、释放字节数、剩余数量
- 配置（环境变量）：`DOCSCAN_RETENTION_DAYS`（默认 7，0=不按时间清理）、`DOCSCAN_MAX_JOBS`（默认 100，0=不限制）、`DOCSCAN_CLEAN_INTERVAL_H`（默认 1）。
- 生效途径：
  - Web 服务启动后 5s 自动清理一次，之后按间隔周期清理；
  - 任务列表右上「清理历史」按钮 → `POST /api/cleanup`（可带 days/max_jobs/dry_run），并显示当前保留策略；
  - CLI：`docscan cleanup [--days N] [--max-jobs N] [--dry-run] [--jobs-dir PATH]`
- 实测：假目录 4 个任务（超期完成 / 5 天前完成 / 新完成 / 运行中且超期）--days 7 --max-jobs 2 → 删除超期与超数量的 2 个，保留运行中与最新；dry-run 不实际删除。

## 4. 局域网访问与简单鉴权

- `scripts/serve.py --host 0.0.0.0 --token <口令>`（或环境变量 `DOCSCAN_TOKEN`），启动时打印本地/局域网访问地址；监听非回环地址且未设令牌时给出明文警告。
- 鉴权（FastAPI 中间件）：
  - 未设置令牌：与之前完全一致，无鉴权（本地默认）。
  - 设置令牌后：除 `/login` 外全部受保护；API 未授权返回 401，页面 3xx 重定向到 `/login`。
  - 登录页输入令牌 → `POST /login` 校验（`hmac.compare_digest`）→ 设置 30 天 HttpOnly Cookie（值为 `sha256("docscan-auth:"+token)`，更换令牌即失效）→ 跳转首页。
  - API 客户端可用 Header `X-Auth-Token: <token>` 直接访问；`/logout` 清除 Cookie。
  - 前端检测到 401 自动跳转登录页；页面右上显示「已开启令牌保护 · 退出」。
- 实测（test_n3）：无令牌 401 / 页面重定向；错误令牌提示；正确令牌 Cookie 登录；Header 令牌 200；浏览器实测登录页输入令牌后进入主界面并显示新控件。

## 5. 自检

```bash
.venv/bin/python scripts/test_n2.py   # Web 基础流程（已适配 {"jobs":[...]}）
.venv/bin/python scripts/test_n3.py   # 模板/清理/鉴权/split 批量
```

## 6. 仍未做 / 后续可选

- Web 端无“一个任务内多文档聚合预览”；批量会生成多个任务卡片（可用搜索/筛选后续再加）。
- 文件夹上传只取文件名（`webkitdirectory` 的路径在服务端被扁平化保存，重名已用序号避免冲突）。
- 无 HTTPS（局域网内令牌为明文传输，建议仅在可信网络使用）。
- DOCX 模板未包含页码/页眉页脚；LaTeX 仍未在本机编译 PDF。
