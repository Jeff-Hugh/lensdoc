# docscan N1 报告：CLI 与导出层

## 已交付

| 文件 | 说明 |
| --- | --- |
| `src/docscan/mineru_runner.py` | 输入归一化（多 PDF/图片按顺序合并为一个 PDF，图片按 200dpi 一页一张）+ 调用 `mineru-kit parse -f zip` + 解压得到 `markdown.md / images/ / middle_json.json / structured_content.json` |
| `src/docscan/exports.py` | Markdown（png 链接 + 打包 zip）、DOCX（pandoc，公式→OMML、图片内嵌）、LaTeX（pandoc，`ctexart` 模板、longtable、\includegraphics）；webp→png 自动转换并保证图片可被引用 |
| `src/docscan/cli.py` | `parse` 子命令：输入文件/多图、`-o`、`--tier`、`--formats md,docx,latex|all`、`--pages`、`--ocr-mode`、`--name`、`--reference-docx`、`-v` |
| `scripts/docscan.py` | 开发期入口（无需安装包） |
| `scripts/setup_pandoc.sh` | 下载 arm64 macOS pandoc 到 `bin/pandoc`（GitHub 慢时回退 gh-proxy） |
| `scripts/test_n1.py` | 导出层回归自检 |
| `README.md` | 安装、用法、输出结构说明 |

## 端到端实测

| 场景 | 输入 | 档位 | 总耗时 | 产物 |
| --- | --- | --- | --- | --- |
| 英文论文，15 页 PDF | `paper_en.pdf` | standard | **21.2s**（解析 20.4s） | md + md_assets.zip + docx (1.6MB, 39 个 OMML 公式, 6 张图) + tex (ctexart, 6 张图, 2 个 longtable) |
| 中文扫描件 1 页 | `scan_cn.pdf` | standard | 5.9s | md/docx/tex 全部生成，中文标题/段落/表格/图正确 |
| 多图合并 2 页 | `synthetic_page.png` + `page2.png` | basic | 9.9s | 自动合并 PDF → 第一篇与第二页在同一 md 中按序输出，列表还原为有序列表 |
| 导出层自检 | — | — | < 2s | `scripts/test_n1.py` 全过（md 链接 png 化、zip 含 images、docx 含 media/OMML、tex 引用图片存在、ctexart） |

## 当前行为与注意点

1. **标准档建议**：`standard` 15 页 20s（~1.3s/页含启动）；`basic` 在多图测试里快但中文标点/空格略差。
2. **图片格式**：MinerU 原始 outputs 为 lossless webp；导出层统一转 PNG 供 DOCX/LaTeX/Markdown 使用。
3. **图片 base64**：`parse` 始终走 zip 模式，不会出现 base64；直接使用 MinerU 的 `-f markdown` 才会。
4. **LaTeX 只生成 .tex 源码**，未在本机编译（机器无 TeX 发行版）；模板为 `ctexart`，需 `xelatex` 编译。中文公式/表格/图片引用已就绪。
5. **DOCX** 由 pandoc 默认样式生成，暂未定制 `reference.docx`（CLI 已留 `--reference-docx` 参数）。
6. **多图合并**：按命令行顺序合并为一篇文档；目前所有输入合并为一份文档，未提供“每个文件单独输出”的模式。

## 下一步（N2 建议）

- 本地 Web UI：上传（PDF/多图拖拽）、任务队列与进度、结果预览（Markdown 渲染 + 原始页面/图片对照）、导出下载（zip/docx/tex）
- 多文件分别输出模式、批量目录输入
