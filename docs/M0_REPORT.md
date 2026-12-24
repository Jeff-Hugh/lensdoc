# M0 可行性验证报告

日期：2026-06 | 机器：Apple M5 / 24GB / macOS 27.3

## 1. 摄像头

| 设备 | 结果 |
| --- | --- |
| `[1] Integrated Webcam` (USB) | ✅ ffmpeg avfoundation 抓帧成功，1920×1080，样例 `data/pages/cam1_test.jpg`（书封实拍，含倾斜/透视/反光） |
| `[0] MacBook Pro 相机`、`[2] 桌上视角相机` | 设备存在，未测抓帧 |

- 抓帧命令：`ffmpeg -f avfoundation -framerate 30 -i "1:none" -frames:v 1 out.jpg`（首次触发 macOS 摄像头授权）。
- 结论：采集路径可行；实拍样本验证了「必须先做透视矫正+取景约束」——整页 1080p 下正文单字高度仅约 10px，模型会退化重复。

## 2. 版面分析：PP-DocLayoutV3 (ONNX, CPU)

- 模型：`alex-dinh/PP-DocLayoutV3-ONNX`，130MB，`onnxruntime 1.32` CPU EP。
- 预处理：800×800 拉伸 resize + RGB + ImageNet 归一化；`scale_factor` 传 `[1,1]`，输出坐标(0~800)自行乘以 `(w/800, h/800)`。
- 耗时：**0.28~0.75s/页**。
- 精度：合成页 7 个区域（标题/正文×2/表格/题注/图片/脚注）与真实坐标完全一致（标注正确，顺序正确）。
- 输出：`label, score, bbox, read_order`，共 25 类，覆盖标题/段落/表格/公式/图片/页眉页脚/印章等。

## 3. OCR 识别：PaddleOCR-VL (MLX 4-bit)

模型来源 `mlx-community`，本地 `mlx-vlm 0.8.6` 加载（682MB）。

| 模型 | 输入 | 耗时 | 结果 |
| --- | --- | --- | --- |
| PaddleOCR-VL 0.9B-4bit | 合成页分区（5 区域） | **1.7s / 页**（区域 0.15~0.4s） | 标题/正文/题注正确；表格输出 Paddle 标记 `<fcel>...<nl>`，可转 HTML |
| PaddleOCR-VL 0.9B-4bit | 相机实拍裁剪页（5 区域，低清） | 5.6s / 页 | 首个区域基本正确，随后多个区域出现**重复退化**（打到 max_tokens 1024）且内容幻觉 |
| PaddleOCR-VL **1.5**-4bit | 合成页分区 | **2.2s / 页**（区域 0.15~0.28s） | 与 0.9B 等价，输出一致 |
| PaddleOCR-VL 1.5-4bit | 相机实拍裁剪页（5 区域，低清） | 3.4s / 页 | 仍有幻觉/编造，但无长串重复，更快 |

- 单区域生成速度：**260~400 tokens/s**（4-bit, MLX）；按区域 prompt 分别为 `OCR:` / `Table Recognition:` / `Formula Recognition:` / `Chart Recognition:`。
- 全页直接喂 `OCR:` 只得到纯文本、**不输出表格/标题结构** → 必须「版面模型分区 + 分区识别 + 自研拼装」。
- 公式测试：合成页上「公式：E = mc^2」被版面容器的 `text` 类吸收（未单独标 `display_formula`）；已用公式 cropped 区域简单验证接口可用，真实公式样本待测。
- 手写：暂无真实手写样本，未测。

## 4. 端到端原型（合成页）

`scripts/proto_ocr_page.py`：版面分析 → 按区域裁剪 → 按类别选择 prompt → PaddleOCR-VL → 拼装 Markdown。

- 总耗时：**~2s/页**（版面 0.4~0.7s + 5 个区域识别 1.0~1.5s）。
- 输出（`data/pages/out_synth/page.md`）：`## 第一章 项目概述`、两段正文、HTML 三列表格、图片 `assets/figure-1.png` 链接，版面还原正确。

## 5. 结论与决策

1. **主引擎定为 PaddleOCR-VL-1.5-4bit (MLX)**（同为 0.9B 级，速度相同、实拍页更稳）；保留 0.9B 作为备选。
2. **版面阶段定为 PP-DocLayoutV3 ONNX**（CPU 0.3~0.7s，轻量准确），自行拼装 Markdown / 表格 / 公式 / 图片。
3. 必须加的防护（M2 实现）：
   - 重复退化检测（输出 n-gram 重复率 / 重复句）→ 截断 + 重试（提高 repetition_penalty、换温度或跳过）；
   - 按区域面积限制 `max_tokens`；
   - 输入的清晰度门槛 + 透视矫正（M1）后识别，低清图直接提示重拍。
4. 采集端 M1 要保证：页面占满画面主要区域、矫正后短边 ≥1500px、对焦清晰。
5. 待补测：真实手写/公式/中英混排照片，以及 1080p vs 4K 捕获对识别率的影响。

## 6. 产出文件

```
src/ocr/engine.py            OCR 引擎接口
src/ocr/paddleocr_vl.py      MLX 引擎封装（warmup / recognize / meta）
src/layout/doclayout.py      PP-DocLayoutV3 ONNX 版面分析
src/layout/reconstruct.py    Paddle 表格标记 → HTML
scripts/run_ocr.py           单图/单区域识别
scripts/proto_ocr_page.py    端到端原型：图片 → Markdown + assets
data/models/                 本地模型（数据目录，不提交）
data/pages/                  抓帧样本与原型输出
```
