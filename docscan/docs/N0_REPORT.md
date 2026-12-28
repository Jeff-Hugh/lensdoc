# docscan N0：MinerU 选型与实测报告

日期：2026-12 | 机器：Apple M5 / 24GB / macOS 27.3.1 | Python 3.12.13

## 1. 环境与安装

- `uv venv -p 3.12 .venv && uv pip install "mineru>=4.0,<5"` → **MinerU 4.5.6**（含 mineru-kit / mineru-api / mineru-webui / mineru-llama-cpp）
- 推理栈：torch 2.16.0 + **MPS**（小模型 ONNX/Torch，VLM 引擎 **llama.cpp**）
- `mineru-kit hardware detect`：M5 推荐上限 `advanced`，请求默认档位 `standard`
- 模型占用（下载一次）：
  - `~/.mineru/models/MinerU-4.5_models_torch`（小模型：版面/OCR/公式/表格）≈ **333MB**
  - `~/.mineru/models/MinerU2.5-Pro-2605-1.2B-GGUF`（VLM：Q8_0 1.2B + mmproj）≈ **1.2GB**
- ⚠️ 本网络下 HuggingFace（xet）下载大文件会卡住；把 `~/.mineru/config.yaml` 的 `model.source` 设为 `modelscope` 后，ModelScope 下载 ~10MB/s 正常。
- 依赖大头：torch + torchvision（首次安装耗时约 10 分钟）

## 2. 实测结果

| 输入 | 档位 | 热跑墙钟 | 推理耗时 | 结果 |
| --- | --- | --- | --- | --- |
| `scan_cn.pdf`（1 页中文扫描 PDF，含标题/段落/表格/图片，合成） | basic | 4.0s（含启动） | 0.80s / 页 | 标题、段落、Markdown 表格、图片全部正确抽取；图片在 `.md` 里输出为 base64 data URI |
| 同上 | standard | 6.4s（含启动） | 2.35s / 页 | 文字/表格一致，标点与图注排版更干净；图片同样 base64 |
| `synthetic_page.png`（单张图片输入） | standard | 5.1s（含启动） | 1.64s | 与 PDF 输入一致，证明纯图片输入可用 |
| `paper_en.pdf`（Attention论文，15 页 PDF，含公式/表格/插图） | standard | 25s（含启动） | **16.5s / 15 页 ≈ 1.1s/页** | 输出 44KB Markdown：标题层级、段落准确；行内 `$...$` 与独立 `$$...$$` LaTeX 公式；6 个 Markdown 表格；插图引用 `images/*.webp` |
| 同上第 1–3 页 | basic | 32s | 29.3s / 3 页 ≈ 10s/页 | 识别正确但公式 LaTeX 空格噪声多（`$h _ { t }$`）；慢在公式/表格子模型 |
| `cam_photo.jpg`（整机位实拍，书页横放且字极小） | basic | 5.0s | 2.34s | 差（整页旋转+字小+透视），符合预期——需先裁剪/矫正，后续由摄像头模块处理 |

**结论：standard 档又准又快（~1.1s/页），直接作为默认档；basic 仅在无 VLM 资源时兜底。**
（M0 自研 PaddleOCR-VL-0.9B MLX 路线：单页 ~2–3.4s 且仅能得到分区文本；MinerU standard 在同等甚至更快速度下给了完整版面、表格和公式。）

## 3. 输出文件格式（重要）

- `-f markdown`（默认）：只生成单个 `.md`，图片内嵌 base64（体积巨大，不适合交付）
- `-f zip`（推荐）：解压后得到
  - `markdown.md`：正文，图片引用 `images/page_X_image_N.webp`
  - `images/`：表格/公式/插图裁切（lossless webp）
  - `middle_json.json`：`pages[].blocks[]`，每个 block 有 `type / index / bbox / content`
  - `structured_content.json`：同结构更精简版
- `-f middle_json`：仅结构化 JSON
- 其他输出（docx / LaTeX）MinerU 不提供 → 由我们的导出层转换。

## 4. 对 docscan 架构的影响

1. **解析层**：直接调用 MinerU（优先 Python SDK `mineru.parse()` 或 CLI `mineru-kit parse -f zip`），默认 `tier=standard`，允许每任务切换 basic/flash。
2. **中间产物**：统一落盘为 `markdown.md + images/ + middle_json.json`（等价 zip 内容），后续导出与预览都基于它。
3. **导出层**（待 N1 实现）：
   - Markdown：直接交付 `markdown.md + images/` 打包 zip
   - DOCX：pandoc（公式→OMML、表格、图片），配中文 reference.docx
   - LaTeX：pandoc + `ctexart` 中文模板（输出 `.tex` 源码；公式/表格/图片直接沿用）
   - 需要新增系统依赖：pandoc（`brew install pandoc` 或 pypandoc-binary）
4. **PaddleOCR-VL MLX 的取舍**：docscan 内不需要它；是否保留在 `trumpetfish`（摄像头项目）由用户决定。

## 5. 下一步（N1 建议）

- `docscan/` 内建 CLI：`docscan parse <files...> -o <outdir> --tier standard --format md|docx|latex|all`
- 输入：PDF、单张/多张图片（多图按文件名排序合并为一篇文档，或各自独立解析）
- 导出器 + 样例验证（用 `paper_en.pdf`、`scan_cn.pdf` 生成 md/docx/tex）
- 简单日志与性能统计
