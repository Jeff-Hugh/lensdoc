# M1 报告：采集与矫正

## 已交付

| 模块 | 文件 | 说明 |
| --- | --- | --- |
| 摄像头采集 | `src/capture/camera.py` | ffmpeg avfoundation 管道，1920×1080@30 原始帧，后台线程只保留最新帧；设备枚举；多设备切换 |
| 翻页状态机 | `src/capture/auto_capture.py` | 稳定好页 N 帧→抓拍→等页面移走或四角大幅变化→重新武装；`min_interval` 防抖 |
| 质量指标 | `src/preprocess/quality.py` | 清晰度(Laplacian 方差)、亮度、过曝/反光比例、文档覆盖率；阈值判定 + 原因 |
| 文档检测/矫正/增强 | `src/preprocess/correct.py` | Canny + 白纸掩码双路四角检测、稳健角点排序、透视矫正（最长边 2400）、阴影/偏色平场校正 + CLAHE + 反锐化 |
| 预处理流水线 | `src/preprocess/pipeline.py` | `analyze_frame`（预览/快门用）与 `correct_and_enhance`（抓拍用） |
| 存储 | `src/storage/store.py` | JSON 索引 + PNG 文件，支持 session 字段（多用户预留）、增删排序 |
| Web 服务 | `src/server/app.py` | MJPEG 预览（叠加引导框+指标）、抓拍、自动连拍开关、设备切换、页面列表/删除/排序/旋转 |
| 前端页面 | `web/index.html` | 预览 + 质量状态标签 + 拍照(C)/自动连拍 + 缩略图管理（旋转/上移/下移/删除） |
| 启动/测试 | `scripts/serve.py`、`scripts/test_m1.py` | `python scripts/serve.py --port 8765`；`python scripts/test_m1.py` |

## 实测

- 摄像头启动与 MJPEG 流：✅（`/api/stream` 持续输出 JPEG 帧，实时叠加四角框、覆盖率、清晰度、亮度、是否可拍）
- `POST /api/capture`：✅ 生成矫正+增强后的 PNG 并写入 `data/pages/pages/` 与 `index.json`
- 自动连拍：✅ 打开后约 1 秒内自动拍 1 页并转为“已拍，等待翻页/移走”，场景不变时不会重复拍
- `scripts/test_m1.py`：✅ 三项自检全过（角点排序；合成实拍图检测四角误差 <25px、矫正+增强；连拍状态机包含翻页重新武装）
- 增强效果（合成实拍图 `data/pages/sim_camera_corrected.png`）：阴影被拉平、文字对比度提升，版面完整

## 已知限制 / 待后续处理

1. **页面方向**：实拍样本中书页是横放的，矫正后仍横着（OCR 会失败）。当前 UI 提供逐页「↻ 旋转 90°」手动纠正；M2 加自动方向判定（检测到文本方向或 OCR 预处理）。
2. **经典四角检测**：白纸放桌面场景准确（合成测试误差 <25px），但杂乱场景（白家电+深色门+斜放书）会误检或框成部分画面。后续可换/叠加学习模型（DocTr / 快速分割）或加更强的几何/内容校验。
3. **自动快门判定** 未做单帧内容级防重复；靠状态机的页面变化检测（四角位移 > 对角线 18% 或覆盖率变化 > 0.15 或文档消失）触发翻页。
4. 线缆/多页 OCR 队列尚未接入（M2 接 OCR，M4 接多页合并）。

## 启动方式

```bash
cd /Users/jeffhugh/orca/workspaces/Scanner/trumpetfish
.venv/bin/python scripts/serve.py --port 8765   # 浏览器打开 http://127.0.0.1:8765
.venv/bin/python scripts/test_m1.py             # M1 自检
```
