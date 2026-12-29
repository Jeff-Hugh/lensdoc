# docscan（lensdoc 主程序）

lensdoc 的文档解析与摄像头扫描主程序。本地文档解析工具：**PDF / 多张图片 → Markdown / DOCX / LaTeX**（保留版面、表格、公式、插图）。
解析核心使用 [MinerU 4.x](https://github.com/opendatalab/MinerU)，导出由 pandoc 完成。

## 准备（一次性）

```bash
cd docscan
uv venv -p 3.12 .venv
uv pip install --python .venv/bin/python "mineru>=4.0,<5" pypandoc pypdf pillow
./scripts/setup_pandoc.sh          # 下载 arm64 macOS pandoc 到 bin/pandoc（不入库）
```

- 仓库只包含核心代码与文档：`.venv/`、`bin/pandoc`、`data/`（输入/输出/任务/摄像头会话）、模型（`~/.mineru`）、生成的 DOCX 模板（`templates/docx/*.docx`）均已在 `.gitignore` 中排除。
- DOCX 模板是生成物：首次导出/生成样式时会自动用 pandoc 生成 `templates/docx/base.docx` 与 `reference.docx`，无需手工准备。

- 模型首次运行自动下载（约 1.5GB）。本网络下 HuggingFace 大文件可能卡住，建议：
  ```bash
  mkdir -p ~/.mineru && printf 'model:\n  source: modelscope\n' > ~/.mineru/config.yaml
  ```

## 使用

```bash
# 单个 PDF → Markdown（默认）
.venv/bin/python scripts/docscan.py parse data/inputs/paper_en.pdf -o out/paper

# 三格式全出（md+docx+latex）
.venv/bin/python scripts/docscan.py parse data/inputs/paper_en.pdf -o out/paper --formats all --name paper

# 多张图片按顺序合并为一个文档
.venv/bin/python scripts/docscan.py parse img1.png img2.png img3.png -o out/doc --formats all

# 指定页码 / 档位
.venv/bin/python scripts/docscan.py parse report.pdf -o out/r --pages 1-5 --tier basic
```

# 目录批量：每个文件单独输出到 out/batch/<文件名>/
.venv/bin/python scripts/docscan.py parse data/inputs/batch_dir -o out/batch --formats all

# 清理历史任务（按保留天数与最大任务数）
.venv/bin/python scripts/docscan.py cleanup --days 7 --max-jobs 100 [--dry-run]
```

参数：`--tier flash|basic|standard|advanced`（默认 standard）、`--formats md,docx,latex|all`、`--ocr-mode auto|ocr|txt`、`--name`、`--split/--merge/--recursive`、`--reference-docx`、`-v`。

## 输出结构

```
out/
├── markdown.md            # MinerU 原始 Markdown（图片引用 images/*.webp）
├── images/                # 插图/表格/公式裁切（webp）
├── middle_json.json       # 结构化结果（pages[].blocks[]: type/bbox/content）
├── structured_content.json
├── docscan_meta.json      # 解析信息（页数/耗时/导出文件）
└── exports/
    ├── <name>.md          # 图片链接改为 png
    ├── <name>.md_assets.zip   # md + images 打包，便于分发
    ├── <name>.docx        # 公式为 OMML，图片已内嵌
    ├── <name>.tex         # ctexart 模板，xelatex 可编译（图片在 exports/images/）
    └── images/            # 导出的 png 图片
```

## Web 界面

```bash
.venv/bin/python scripts/serve.py      # 打开 http://127.0.0.1:8766
```

页面顶部可切换「文档解析」与「摄像头扫描」：
- **摄像头扫描**（本机摄像头需权限；也可选择「网络 URL（手机）」输入手机 IP 摄像头 App 的 MJPEG/快照/RTSP 地址，例如 Android「IP Webcam」的 `http://手机IP:8080/video`；采集用 OpenCV，无需 ffmpeg）：实时预览带文档四角框与质量标签；支持手动拍照(C)、自动连拍（翻页自动拍）；拍摄页面列表可旋转/排序/删除/清空；点「开始解析」把待解析页合并成一篇文档；也可勾选「自动解析每页」让每张拍摄立刻提交独立任务。

- 拖拽/多选上传或「选择文件夹」；勾选「每个文件单独输出」则逐文件生成独立任务，否则多个文件合并为一篇文档
- 任务队列自动解析并显示进度；完成后可「预览」：渲染预览 / 编辑 Markdown（保存后无需重跑 OCR 直接重新导出 md/docx/tex，可一键还原）/ 原图对照（原页图 + 彩色版面区块，点击查看区块文本）
- DOCX：解析后自动从原 PDF 提取字体、字号、行距、首行缩进、对齐、页面大小与页边距，生成该文档专用的参考模板（`docscan_reference.docx`）；纯图片/扫描件使用默认中文模板 `templates/docx/reference.docx`（可用 `scripts/make_reference_docx.py` 重新生成）
- 历史任务按保留策略自动清理（默认保留 7 天、最多 100 个）：`DOCSCAN_RETENTION_DAYS`、`DOCSCAN_MAX_JOBS`、`DOCSCAN_CLEAN_INTERVAL_H`；页面「清理历史」可手动触发

### 局域网访问与访问令牌

```bash
# 仅本机
.venv/bin/python scripts/serve.py
# 局域网 + 令牌保护（也可用环境变量 DOCSCAN_TOKEN）
.venv/bin/python scripts/serve.py --host 0.0.0.0 --token 我的口令
```

- 不设令牌则无鉴权（本地默认）；设令牌后除 `/login` 外全部需要登录（Cookie 会话 30 天），API 也可用 `X-Auth-Token` 头。
- 监听非回环地址但未设令牌时启动会给出警告；无 HTTPS，请只在可信局域网使用。

## 自检

```bash
.venv/bin/python scripts/test_n1.py    # 导出层
.venv/bin/python scripts/test_n2.py    # Web API 端到端（自动起停服务）
.venv/bin/python scripts/test_n3.py    # DOCX 模板 / 清理策略 / 鉴权 / split 批量
.venv/bin/python scripts/test_c.py     # 摄像头输入源端到端（自动起停服务）
.venv/bin/python scripts/test_url.py   # 网络摄像头 URL 源（本地模拟 MJPEG/快照）
.venv/bin/python scripts/test_n4.py    # 校对编辑重导出 + DOCX 排版提取
```
