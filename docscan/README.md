# docscan

本地文档解析工具：**PDF / 多张图片 → Markdown / DOCX / LaTeX**（保留版面、表格、公式、插图）。
解析核心使用 [MinerU 4.x](https://github.com/opendatalab/MinerU)，导出由 pandoc 完成。

## 准备（一次性）

```bash
cd docscan
uv venv -p 3.12 .venv
uv pip install --python .venv/bin/python "mineru>=4.0,<5" pypandoc pypdf pillow
./scripts/setup_pandoc.sh          # 下载 arm64 macOS pandoc 到 bin/pandoc
```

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

参数：`--tier flash|basic|standard|advanced`（默认 standard）、`--formats md,docx,latex|all`、`--ocr-mode auto|ocr|txt`、`--name`、`-v`。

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

- 拖拽/多选上传 PDF 或图片（多图按顺序合并为一篇文档），选择档位与导出格式
- 任务队列自动解析并显示进度；完成后可「预览」（渲染效果 / Markdown 源码）并下载 Markdown 包、DOCX、LaTeX 包等
- 任务记录持久化在 `data/jobs/`，重启服务不丢历史

## 自检

```bash
.venv/bin/python scripts/test_n1.py    # 导出层
.venv/bin/python scripts/test_n2.py    # Web API 端到端（自动起停服务）
```
