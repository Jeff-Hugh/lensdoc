# docscan N4 报告：预览校对编辑重导出 + DOCX 原格式贴近

## 1. 预览校对 + 就地编辑后重新导出（TODO #1）

### 后端
- `PUT /api/jobs/{id}/markdown` `{markdown}`：保存编辑后的 Markdown 到 `exports/<name>.md`，**不重新跑 OCR**，直接重新生成 md 包 / DOCX / LaTeX（`_reexport_job`），清除 `tex_assets.zip / _all.zip` 缓存；任务标记 `edited=true`。
- `POST /api/jobs/{id}/reset_markdown`：丢弃修改，从 MinerU 原始 `markdown.md` 重新生成并导出。
- 导出层 `ensure_markdown(..., regenerate=False)`：默认保留已编辑内容，不再被覆盖；预览接口自动读取编辑后的 Markdown。
- 原图对照接口：
  - `GET /api/jobs/{id}/pages` → 原页数量
  - `GET /api/jobs/{id}/pages/{n}/image` → 原页渲染图（输入 PDF/多图合并为 PDF 后用 pymupdf 渲染，缓存于 `data/jobs/<id>/preview/`）
  - `GET /api/jobs/{id}/blocks` → 来自 `middle_json.json` 的区块（type、归一化 bbox、文本摘要）
- `Job.to_dict()` 增加 `edited` 字段（持久化到 job.json）。

### 前端 `web/index.html` 预览弹窗
- 三个 Tab：**渲染预览**（MathML 公式、表格、图片） / **编辑 Markdown**（等宽 textarea，「保存并重新导出」「还原为原始识别」按钮，提示状态） / **原图对照**。
- 原图对照：上一页/下一页翻页；原页图上按 `middle_json` 叠加彩色区块框（蓝=正文、绿=表格、橙=图片、红=标题、紫=公式）；点击区块高亮并在底部显示类型与识别文本。
- 任务卡片对已编辑任务显示「已编辑」标签；保存/还原后自动刷新任务列表与下载产物。

### 自检（`scripts/test_n4.py` 全过）
- 原图对照：pages=1、页面图 JPEG 可读、blocks=5 坐标均在 0~1。
- 编辑保存：追加「## 手工补充…」→ 预览 HTML / markdown 接口 / md_assets.zip / docx（document.xml）/ tex 全部包含新增内容。
- 还原：一键恢复原始识别结果。
- 浏览器实测（Orca 内置浏览器）：编辑 tab 正常显示可编辑内容与按钮；原图对照 tab 正常显示原页与彩色区块框（标题红、正文蓝、表格绿、图片橙）。

## 2. DOCX 输出贴近原文件格式（追加 #16）

新增 `src/docscan/docx_style.py`：
- `extract_style(inputs)`：用 pymupdf 读取原 PDF 前 8 页的原生文本，提取：
  - 页面尺寸（保持原 PDF 实际页面大小，如 Letter/A4，pt→cm）
  - 页边距（按正文块外接框中位估计，剔除页眉/页脚/脚注，夹在 1.5–4.5cm）
  - 正文字体族（PDF 字体名 → Word 字体：Times/NimbusRom→Times New Roman，宋体/SimSun→宋体，黑体/SimHei/PingFang→黑体，楷体、仿宋、微软雅黑等；中英文分别映射）
  - 正文字号（前 4 页字符数最多的字号簇，0.5pt 精度）、正文颜色
  - 标题字号/字体/对齐（最大字号为 H1；剩余中出现最多的是 H2；更小层级为 H3/H4，缺省按正文比例推算）
  - 行距（行基线间距/字号 中位数 → Word 行距倍数）
  - 首行缩进（多行段落首行缩进中位数 → 字符数×字号，支持中文 2 字符缩进）
  - 正文对齐（两端对齐）
  - 纯扫描件/图片无原生文本 → 返回 None，使用默认模板
- `build_reference_docx(style, out)`：以 pandoc base.docx 为底，按提取的样式设置页面/页边距、Normal/Body Text/First Paragraph/Compact、Heading 1–4、Title、表格边框、图表注、代码/超链接样式，保存为该文档专用 `docscan_reference.docx`（缓存）。
- 集成：CLI 与 Web 解析完成后自动执行 `save_style_for_doc`，保存 `docscan_style.json`；`export_docx` 自动优先使用 `docscan_reference.docx`，没有则回退默认模板 `templates/docx/reference.docx`（A4、2.2cm 页边距、宋体+Times 11pt、1.45 行距、黑体标题等默认改进；`scripts/make_reference_docx.py` 已改为使用同一 builder）。
- 实测（paper_en.pdf）：提取结果 → Times New Roman/宋体、正文 10.0pt、行距倍数 0.95、两端对齐、页面 21.59×27.94cm、左右页边距约 3.8cm、H1 20pt / H2 12pt；生成的 docx `styles.xml` 含宋体/黑体/10pt（sz=20），`sectPr` 页边距与页面尺寸与原 PDF 一致。
- 限制：只能保留原 PDF 的可提取排版特征（正文/标题级字体字号、段落设置、页面与页边距）；无法逐字还原同段落内混排字体/颜色或表格内部复杂样式；扫描件与图片无字体元数据，使用默认模板。

## 2.1 修复：原图对照未自动旋转导致区块与底图不匹配

- 原因：MinerU 解析时会自动纠正页面方向（PDF 的 `/Rotate`、图片 EXIF 方向、内容本身侧放都会转正），`middle_json` 的区块坐标是**纠正后方向**的归一化坐标；而预览按原始方向渲染（PDF `/Rotate` 生效后的画面 / 未应用 EXIF 的图片像素），两者方向不一致。
- 修复：
  1. `merge_inputs_to_pdf` 写入图片 PDF 前先 `ImageOps.exif_transpose` 应用 EXIF 方向（同时修复了多图合并解析时丢失 EXIF 的问题）。
  2. `_ensure_preview_pages` 读取 `middle_json.extensions.mineru_source_transforms`（MinerU 给出的每页「输出坐标 → 源坐标」归一化仿射矩阵），求逆后用 `cv2.warpAffine` 对渲染出的原页图做旋转/翻转，使其与区块坐标系完全一致；同时提升预览缓存版本（meta.json version=3），旧缓存自动失效重建。
  3. 实测三类场景（PDF `/Rotate 90`、像素侧放图片、带 EXIF Orientation=6 的 JPG）：预览均为竖向正立，标题区块暗像素比例约 0.22（与未旋转场景一致，修复前为 0）；`scripts/test_n4.py` 已加入回归用例。

## 3. 其他
- TODO 清单：`docscan/TODO.md`（15 项 + 追加 #16，已完成 #1、#16）。
- 新增依赖：`pymupdf`（已写入 pyproject）。
- 回归：`test_n2.py`、`test_n4.py` 通过。

## 2.2 修复：DOCX 标题居中、段落居右、首行缩进与段前间距缺失

- 原因：Markdown 本身不携带段落对齐/缩进信息，pandoc 生成的 DOCX 段落只继承样式；默认模板正文首行缩进为 0、H1 默认左对齐；且原版面中各段落的居中/居右（落款、日期、标题、题注等）没有映射到 DOCX。
- 新增 `src/docscan/docx_layout.py`：读取 `structured_content.json` / `middle_json.json` 的版面块（bbox + 文本 + 类型），提取段落级排版提示并按文本顺序与 DOCX 段落对齐（精确/包含 + 相似度匹配）：
  - 标题/题注/正文块的居中（块中心接近页面中线且两侧留白）与居右（右边缘贴内容右边界、左边缘明显偏右），排除多栏/并排行块误判；
  - 多栏或并排块（作者行等）不会误判为居中/居右；
  - 中文正文默认 2 字符首行缩进（无排版元数据的扫描件），有排版元数据时沿用原文档首行缩进；居中/居右、标题、题注、列表项不缩进；
  - 按原版面块间距估算段前间距（显著大于正文行距时设置，上限 24pt）。
- 集成：`exports.export_docx` 在 pandoc 转换后自动应用版面后处理（编辑重新导出同样生效）；默认模板 `templates/docx/reference.docx` 已重新生成：正文首行缩进 22pt、H1 居中、正文两端对齐。
- 验证：`scripts/test_n4.py` 新增 `test_layout_formatting`（标题居中/段落居右/首行缩进/段前间距），全部测试通过；`paper_en` 标题为居中，`scan_cn` 中文段落首行缩进 440 twips（22pt）。
