# lensdoc · 本地文档扫描与解析

**lensdoc** 是一个本地文档扫描与解析工具：用摄像头或文件作为扫描仪，把 **PDF / 图片** 解析成 **Markdown / DOCX / LaTeX**，尽量保留原文档的版面、段落、表格、公式与图片。
全部推理在本地完成（支持 Apple Silicon GPU），**文档不上传云端**。

> 项目名 **lensdoc**，主程序目录为 [`docscan/`](docscan/)（命令行入口仍为 `scripts/docscan.py`、Python 包名为 `docscan`）。仓库根目录的 `src/`、`web/`、`docs/M0_REPORT.md`、`docs/M1_REPORT.md` 是早期「摄像头扫描」原型（trumpetfish），其能力已整合进 docscan。

---

## 功能特性

- **多输入**：单个/多个 PDF、单张/多张图片（按顺序合并为一篇文档）、上传整个文件夹批量解析（可「每个文件单独输出」）、**摄像头实时拍摄/翻页连拍**
- **三种导出**：Markdown（`.md` + 图片包）、DOCX、LaTeX（`ctexart` 模板，`xelatex` 可编译）
- **版面还原**：标题层级、段落、列表、表格（Markdown/HTML）、公式（`$...$` / `$$...$$` LaTeX，DOCX 转 OMML）、插图裁切
- **DOCX 贴近原格式**：自动从原 PDF 提取正文字体/字号、标题字号、行距、首行缩进、对齐、页面大小与页边距，生成该文档专用模板；并按版面数据后处理标题居中、段落居右、段前间距
- **校对与再导出**：预览弹窗内提供「渲染预览 / 编辑 Markdown / 原图对照」；原图叠加彩色版面区块；手工修改 Markdown 后**无需重跑 OCR** 即可重新导出 md/docx/tex，一键还原原始识别
- **摄像头扫描**：实时预览 + 文档四角引导框 + 清晰度/亮度/过曝/覆盖率指标；手动拍照（快捷键 `C`）、自动连拍（翻页自动拍）、拍后旋转/排序/删除、合并解析；可开启「自动解析每页」
- **本地 Web UI**：任务队列与进度、拖拽/文件夹上传、预览与下载、历史清理（保留天数/最大任务数，支持自动与手动）
- **局域网访问 + 令牌保护**：`--host 0.0.0.0 --token 口令`，Cookie 登录 + `X-Auth-Token` API 头
- **CLI**：适合脚本化与批量处理

解析核心使用开源项目 [MinerU 4.x](https://github.com/opendatalab/MinerU)，导出使用 [pandoc](https://pandoc.org/)。

---

## 环境要求

- macOS（Apple Silicon / arm64 实测；Intel/Linux 理论可行但未验证）
- Python 3.12（用 [uv](https://github.com/astral-sh/uv) 创建环境）、系统已装 `uv`
- 磁盘：代码 <1MB；依赖环境约 1.4GB；pandoc 约 174MB；模型按需下载（见下）
- 摄像头功能需要摄像头权限（macOS 首次使用会弹授权）
- 无需安装 ffmpeg（摄像头采集使用 OpenCV AVFoundation 后端）

---

## 快速开始

```bash
git clone https://github.com/Jeff-Hugh/lensdoc.git
cd lensdoc/docscan

# 1) 创建 Python 3.12 虚拟环境并安装依赖（依赖清单见 docscan/pyproject.toml）
uv venv -p 3.12 .venv
uv pip install --python .venv/bin/python -r pyproject.toml
# 若 PyPI 较慢：加 --index-url https://pypi.tuna.tsinghua.edu.cn/simple

# 2) 下载 pandoc（arm64 macOS）到 docscan/bin/pandoc（该二进制不入库）
#    注意当前目录应是 docscan/；若在仓库根目录执行：bash docscan/scripts/setup_pandoc.sh
bash scripts/setup_pandoc.sh

# 3) 模型源建议改为 ModelScope（下载更快；模型不进仓库）
mkdir -p ~/.mineru && printf 'model:\n  source: modelscope\n' > ~/.mineru/config.yaml

# 4) 启动本地 Web 服务，浏览器打开 http://127.0.0.1:8766
.venv/bin/python scripts/serve.py
```

**双击启动（macOS）**：完成上面 1、2 步后，在访达中双击仓库根目录的 **`lensdoc.command`** 即可——会自动启动服务并打开浏览器（若 8766 被占用会自动换端口；首次双击若被系统拦截，右键 → 打开；若提示无权限，先 `chmod +x lensdoc.command`）。若缺少 pandoc，脚本会自动调用 `docscan/scripts/setup_pandoc.sh`（脚本缺失时内联下载）。关闭终端窗口或按 `Ctrl+C` 停止服务。

首次解析会自动下载所需模型到 `~/.mineru/models`（约 1.5GB，见「模型与档位」）。
DOCX 模板（`templates/docx/*.docx`）是生成物，首次导出时自动用 pandoc 生成，无需手工准备。

> 仓库只提交核心代码与文档；`.venv/`、`bin/pandoc`、`data/`、模型、生成的 docx 模板均已 `.gitignore` 排除。

---

## 使用方法

### 1. Web 界面（推荐）

启动 `scripts/serve.py` 后打开 http://127.0.0.1:8766 ，顶部可在「文档解析」与「摄像头扫描」之间切换。

#### 文档解析
1. **上传**：拖拽 / 选择文件（PDF 或图片，可多选）/ 选择文件夹
   - 多个文件默认按顺序合并为一篇文档；勾选「每个文件单独输出」则逐文件生成独立任务
   - 选择档位（见下表）、导出格式（Markdown / DOCX / LaTeX）、可选自定义名称
2. **解析**：点「开始解析」，任务在后台队列中串行执行，卡片显示进度与阶段
3. **预览**（任务完成后点「预览」）：
   - **渲染预览**：HTML 渲染结果（MathML 公式、表格、图片）
   - **编辑 Markdown**：修改文本 →「保存并重新导出」（不重跑 OCR，直接更新 md/docx/tex）；「还原为原始识别」丢弃修改
   - **原图对照**：原页图 + 彩色版面区块（蓝=正文、绿=表格、橙=图片、红=标题、紫=公式），点击区块查看该区块识别文本；已按输入方向/EXIF 自动旋转对齐
4. **下载**：Markdown 包（zip 含图片）、`.md`、DOCX、LaTeX 包（`.tex` + images）、`.tex`、全部 (zip)
5. **清理**：任务卡片支持删除/重试；标题栏「清理历史」按保留策略删除旧任务（默认保留 7 天、最多 100 个）

#### 摄像头扫描
1. 进入「摄像头扫描」→ 选择摄像头来源：
   - **本机摄像头**：选择设备（`摄像头 0/1`，macOS 上索引以 OpenCV 枚举为准）
   - **网络 URL（手机当作无线摄像头）**：选择「网络 URL（手机）」，填入手机 IP 摄像头 App 提供的地址，例如：
     - Android 推荐 **IP Webcam** App：手机与 Mac 连同一 Wi-Fi → 打开 App → 启动服务 → 填入 `http://手机IP:8080/video`（MJPEG 流；`http://手机IP:8080/shot.jpg` 也可，自动识别为快照模式；App 里把分辨率设为 1920×1080、关闭电池优化、保持屏幕常亮）
     - iPhone：可用支持 MJPEG/HTTP 的 IP 摄像头 App，或用 **Larix Broadcaster**（免费）推 RTSP 流，填入 `rtsp://...` 地址（也支持 `http://` 快照）
     - 其他支持 MJPEG/RTSP 的 App 同理（RTSP 地址也支持）
   → 点击「开启摄像头」
2. 预览叠加绿色四角引导框与状态标签（已检测到文档 / 覆盖率 / 对焦·清晰度 / 亮度 / 过曝 / 可拍摄）
   - 模糊、过曝、偏暗时下方会给出对应提示；模糊状态下手动拍照会二次确认
3. **拍照**：点「拍照」或按 `C`；**自动连拍**：文档稳定且质量合格自动抓拍，翻页/移走后自动重新武装
4. 右侧「待解析页面」：点击看大图、`↻` 旋转 90°、`↑↓` 排序、`✕` 删除、「清空」
5. 底部选择名称/档位/格式后点「开始解析（N 页）」→ 合并为一篇文档提交解析
6. 勾选「自动解析每页（开关）」：每拍一张立即按当前档位/格式提交一个独立任务；缩略图显示任务状态徽标
7. 拍摄的页面暂存在 `data/camera/`，不参与任务清理策略，需在页面中手动清理

> 提示：很多 USB 摄像头为**固定焦距**、不支持软件自动对焦；文字发虚时请把文档放到距镜头约 40–60cm 或换用带自动对焦的摄像头。目标文档请尽量占满取景框、避开灯光直射。

#### 局域网访问与令牌

```bash
# 仅本机（默认，无鉴权）
.venv/bin/python scripts/serve.py

# 局域网访问 + 访问令牌（也可用环境变量 DOCSCAN_TOKEN）
.venv/bin/python scripts/serve.py --host 0.0.0.0 --token 你的口令
```

- 设置令牌后：除 `/login` 外全部需要登录；浏览器登录后 30 天 Cookie 会话，API 也可用 `X-Auth-Token` 头；`/logout` 退出。
- 不设令牌则无鉴权；监听非回环地址且未设令牌时启动会打印警告。
- 无 HTTPS，请只在可信局域网使用。

### 2. 命令行（CLI）

```bash
cd docscan

# 单个 PDF → Markdown（默认）
.venv/bin/python scripts/docscan.py parse report.pdf -o out/report

# 导出全部三种格式
.venv/bin/python scripts/docscan.py parse report.pdf -o out/report --formats all --name report

# 多张图片按顺序合并为一篇文档
.venv/bin/python scripts/docscan.py parse p1.png p2.png p3.jpg -o out/notes --formats all

# 指定页码范围 / 档位 / OCR 模式
.venv/bin/python scripts/docscan.py parse book.pdf -o out/book --pages 1-20 --tier standard --ocr-mode auto

# 目录批量：每个文件单独输出到 out/batch/<文件名>/，并写 batch_summary.json
.venv/bin/python scripts/docscan.py parse ./pdfs -o out/batch --formats all

# 目录合并为一篇文档 / 递归子目录
.venv/bin/python scripts/docscan.py parse ./imgs -o out/one --merge --recursive

# 清理历史任务
.venv/bin/python scripts/docscan.py cleanup --days 7 --max-jobs 100 --dry-run
```

`parse` 参数：

| 参数 | 说明 |
| --- | --- |
| `-o, --output` | 输出目录（必填） |
| `--tier` | `flash` / `basic` / `standard`（默认）/ `advanced` |
| `--formats` | `md`（默认）、`docx`、`latex` 逗号分隔，或 `all` |
| `--pages` | PDF 页码，如 `1-5,8` 或 `all` |
| `--ocr-mode` | `auto`（默认）/ `ocr` / `txt` |
| `--name` | 导出文件名（默认取输入文件名） |
| `--split / --merge / --recursive` | 逐文件输出 / 强制合并 / 目录递归（目录输入默认逐文件） |
| `--reference-docx` | 自定义 DOCX 样式模板（默认按原 PDF 自动提取样式） |
| `-v` | 显示 MinerU 原始日志 |

`cleanup` 参数：`--jobs-dir`、`--days`、`--max-jobs`、`--dry-run`（默认值取环境变量，见下）。

### 3. 输出结构

```text
<out>/
├── markdown.md            # MinerU 原始 Markdown（图片引用 images/*.webp）
├── images/                # 插图/表格/公式裁切（webp）
├── middle_json.json       # 结构化结果：pages[].blocks[]（type / bbox / content）
├── structured_content.json
├── docscan_meta.json      # 解析信息（页数、耗时、导出文件）
├── docscan_style.json     # （来自原生 PDF 时）提取的排版样式
├── docscan_reference.docx # （来自原生 PDF 时）按原排版生成的 DOCX 参考模板（生成物）
└── exports/
    ├── <name>.md          # 图片链接为 png，编辑后的内容保存在这里
    ├── <name>.md_assets.zip   # md + images 打包
    ├── <name>.docx        # 公式为 OMML、图片内嵌、套用参考模板
    ├── <name>.tex / <name>.tex_assets.zip   # ctexart 模板 + images（xelatex 编译）
    └── images/            # 导出的 png 图片
```

---

## 模型与档位

模型统一放在 `~/.mineru/models`（跨任务/升级复用），**不随仓库分发**，首次解析时自动下载，也可手动：

```bash
# 查看/校验
.venv/bin/mineru-kit models show
.venv/bin/mineru-kit models verify
# 按档位下载（basic ≈377MB；standard 追加 VLM ≈1.2GB）
.venv/bin/mineru-kit models download --tier basic    --source modelscope
.venv/bin/mineru-kit models download --tier standard --source modelscope
```

| 档位 | 说明 | 模型 | 适用 |
| --- | --- | --- | --- |
| `standard`（默认） | 小模型 + 1.2B VLM（llama.cpp），质量最高 | 约 1.5GB | 含公式/表格/复杂版面的正式文档（实测 15 页论文约 16s 解析） |
| `basic` | 仅小模型（版面/OCR/表格/公式），无 VLM | 约 377MB | 纯文本、速度/体积敏感 |
| `flash` | 原生 PDF 文本直接解析（扫描件/图片走轻量 OCR） | 小模型 | 原生电子 PDF 最快 |
| `advanced` | standard 的更高计算档 | 同 standard | 质量要求更高 |

模型源切换：`~/.mineru/config.yaml` 中 `model.source: modelscope`（推荐国内）或 `huggingface`；也可用环境变量 `MINERU_MODEL_SOURCE`。

---

## 数据目录与环境变量

- 任务与数据：`docscan/data/jobs/<job_id>/`（`job.json` + `inputs/` + `out/`）、`docscan/data/camera/`（摄像头会话页面）、`~/.mineru/models/`（模型）
- 运行环境变量：

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `DOCSCAN_TOKEN` | 空 | 访问令牌；设置后开启登录鉴权（等价 `--token`） |
| `DOCSCAN_RETENTION_DAYS` | `7` | 任务输出保留天数（`0` 关闭按时间清理） |
| `DOCSCAN_MAX_JOBS` | `100` | 最大任务数（`0` 不限制） |
| `DOCSCAN_CLEAN_INTERVAL_H` | `1` | 服务自动清理间隔（小时） |

---

## 自检

```bash
cd docscan
.venv/bin/python scripts/test_n1.py    # 导出层（md/docx/tex）
.venv/bin/python scripts/test_n2.py    # Web API 端到端（自动起停服务）
.venv/bin/python scripts/test_n3.py    # DOCX 模板 / 清理策略 / 鉴权 / split 批量
.venv/bin/python scripts/test_n4.py    # 校对编辑重导出 / 原图方向 / DOCX 排版提取
.venv/bin/python scripts/test_c.py     # 摄像头输入源端到端
.venv/bin/python scripts/test_url.py   # 网络摄像头 URL 源（MJPEG / 快照，本地模拟手机）
```

部分测试需要 `data/inputs/` 下的样例文件（`paper_en.pdf`、`scan_cn.pdf`、`synthetic_page.png` 等，未入库，可自行放入或调整测试数据路径）。

---

## 常见问题

- **模型下载卡住**：把模型源切到 `modelscope`（见上），或在 `~/.mineru/config.yaml` 中设置后重试。
- **首次导出 DOCX 报缺少模板 / 找不到 pandoc**：先运行 `./scripts/setup_pandoc.sh`；模板会自动生成。
- **摄像头列表只有「摄像头 0/1」**：macOS 上不同后端的设备名称顺序不一致，统一以 OpenCV 索引为准；可逐个切换确认。
- **手机摄像头连不上（网络 URL）**：确认手机与 Mac 在同一 Wi-Fi/局域网、IP 与端口正确、手机 App 服务已启动、Mac 防火墙允许；先用浏览器打开 `http://手机IP:8080/` 看能否访问；MJPEG 流地址通常是 `/video` 而不是主页；快照地址可用 `/shot.jpg`。若手机端 App 只给 HTTPS 先试 `https://`。
- **摄像头画面模糊**：本机外接摄像头为固定焦距，请把文档放到约 40–60cm 并保证光照均匀（见页面提示条）。
- **LaTeX 无法编译**：项目只生成 `.tex` 源码，不含 TeX 发行版；中文模板为 `ctexart`，需用 `xelatex` 编译（图片在 `exports/images/`）。
- **DOCX 与原文档仍有差异**：字体/字号/页边距/行距/首行缩进/对齐会按原 PDF 原生文本提取；扫描件与图片无字体信息，使用默认中文模板；同一段落内的混排字体和复杂表格样式无法逐字还原。
- **页面没有预览/按钮点了没反应**：确认服务进程仍在、浏览器控制台是否 401（开启令牌时需先登录）；页面底部有刷新间隔提示。

---

## 项目结构

```text
.
├── README.md                     # 本文件
├── LICENSE                       # MIT + No-Claude 附加条款
├── lensdoc.command               # macOS 双击启动脚本
├── docscan/                      # 主程序（文档解析 + 摄像头扫描）
│   ├── src/docscan/              # cli / server / exports / docx_style / docx_layout / cleanup / capture/*
│   ├── web/                      # index.html（文档解析）/ camera.html（摄像头扫描）
│   ├── scripts/                  # docscan.py CLI、serve.py Web、setup_pandoc.sh、test_*.py
│   ├── templates/docx/           # 生成物目录（base/reference.docx 自动生成，不入库）
│   ├── docs/                     # N0–N4、C 阶段报告
│   ├── TODO.md                   # 改进待办清单（15 项）与打包方案/待确认项
│   └── README.md                 # docscan 专项说明
├── src/ web/ docs/ scripts/      # 早期 trumpetfish 摄像头原型（M0 实验 + M1 采集矫正）
└── pyproject.toml .gitignore
```

- `docscan/docs/`：N0 MinerU 选型、N1 CLI 与导出、N2 Web、N3 批量/模板/清理/鉴权、N4 校对编辑与 DOCX 排版、C 摄像头接入、以及 `TODO.md` 中的打包方案。
## 许可证

lensdoc 采用 **MIT 许可证 + No-Claude 附加条款**，全文见 [`LICENSE`](LICENSE)。

- 基础部分为标准 MIT 许可证（允许使用、复制、修改、合并、发布、分发、再许可和销售）。
- 附加条款：不得将本软件或其衍生作品用于训练、微调、评测、运行 Claude 或 Anthropic 提供的任何 AI 模型/服务；也不得使用 Claude 或 Anthropic 的任何 AI 服务编写、生成、修改或复现本软件或其衍生作品。
- 说明：因包含附加条款，该许可证并非严格意义上的 OSI 标准 MIT（GitHub 可能显示为自定义许可证）；如需完全 OSI MIT，删除 `LICENSE` 中「Additional term: No Claude」一段即可。

---

## 致谢

- 文档解析：[MinerU](https://github.com/opendatalab/MinerU)（PaddleOCR / PP-DocLayout / MinerU VLM 等模型）
- 文档转换：[pandoc](https://pandoc.org/)、[python-docx](https://python-docx.readthedocs.io/)、[pypdf](https://pypdf.readthedocs.io/)、[PyMuPDF](https://pymupdf.readthedocs.io/)
- 界面与采集：FastAPI、Uvicorn、OpenCV（AVFoundation 采集）
