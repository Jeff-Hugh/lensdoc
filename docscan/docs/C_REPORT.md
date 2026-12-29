# docscan 摄像头输入源（C 阶段）报告

按确认的方案 A 实现：摄像头采集融合进 docscan（顶部导航「文档解析 / 摄像头扫描」切换），默认「先拍完检查再解析」，自动解析做成开关，保留我们自己的矫正+增强预处理，页面旋转先手动。

## 1. 新增模块

| 文件 | 说明 |
| --- | --- |
| `src/docscan/capture/camera.py` | ffmpeg avfoundation 采集（1920×1080@30，后台线程保留最新帧）、设备枚举、启动失败提示 |
| `src/docscan/capture/auto_capture.py` | 自动连拍翻页状态机（稳定好页→抓拍→等待翻页/移走→重新武装） |
| `src/docscan/capture/preprocess.py` | 质量指标（清晰度/亮度/过曝/覆盖率）、四角检测（Canny+白纸掩码）、透视矫正、阴影/偏色平场校正+CLAHE+反锐化、预览叠加 |
| `src/docscan/capture/session.py` | 摄像头会话管理：按需启停、实时分析线程、自动连拍、待解析页面列表（`data/camera/session.json` + `pages/*.png` 持久化）、旋转/排序/删除/清空/标记已提交、自动解析回调 |
| `web/camera.html` | 摄像头扫描页面：MJPEG 预览 + 质量标签、设备选择、开启/关闭、拍照(C)、自动连拍、自动解析开关、档位与导出格式、待解析页面缩略图（预览大图/旋转/上下移/删除）、名称 + 开始解析 + 清空 |
| `scripts/test_c.py` | 端到端自检（起服务 → 开摄像头 → MJPEG → 拍照 → 旋转/排序 → 合并解析 → 自动解析 → 自动连拍 → 关闭） |

## 2. 服务端接口（全部受现有令牌鉴权保护）

`GET /camera`、`GET /api/camera/devices`、`GET /api/camera/status`、`POST /api/camera/start`、`POST /api/camera/stop`、`POST /api/camera/auto`、`POST /api/camera/settings`、`GET /api/camera/stream`（MJPEG）、`POST /api/camera/capture`、`GET /api/camera/session`、`GET /api/camera/session/{id}/image`、`POST /api/camera/session/{id}/rotate`、`DELETE /api/camera/session/{id}`、`POST /api/camera/session/reorder`、`POST /api/camera/session/clear`、`POST /api/camera/parse`。

- **自动解析开关**（`/api/camera/settings` 的 `auto_parse`，持久化在 session.json）：
  - 关闭（默认）：拍摄页面进入右侧待解析列表，检查/旋转/排序后点「开始解析」→ 全部待解析页按顺序合并为一个 docscan 任务（复用 MinerU + 导出）；已提交页保留在列表并显示任务状态徽标。
  - 开启：每拍一张立即以当前档位/格式提交一个独立解析任务（名称 `scan-时间`），页面记录 `job_id`，徽标实时显示 排队/解析中/已解析/失败。
- 摄像头按需启动：只在点击「开启摄像头」时占用设备；服务关闭时自动停止摄像头。
- 复用既有任务队列、预览、下载、清理与令牌鉴权；`/camera` 页面同样需要登录（开启令牌时）。

## 3. 实测

- **`scripts/test_c.py` 全过**：
  - `/camera` 页面可访问；设备列表 `[0] Integrated Webcam`、`[1] MacBook Pro 相机`、`[2] 桌上视角相机`
  - 开启摄像头 → 实时分析（实测画面：doc_present=true, coverage=0.545, ok=true）→ MJPEG 流可读
  - 手动拍照生成 PNG（带四角检测时的矫正页 1290×903）；旋转 90° 宽高互换；排序生效；导出接口正常
  - 2 页合并提交 → 任务完成（basic 档 6.7s），页面标记 job_id；无待解析页时返回 400
  - 自动解析开关开启 → 拍照即得到 job_id 并完成
  - 自动连拍开启 → 稳定后自动抓 1 页，然后等待翻页/移走
- **浏览器实测（Orca 内置浏览器）**：打开 `/camera` → 点击开启摄像头 → 预览实时显示桌面文档，绿色四角框贴合页面，状态标签「摄像头运行中 / 已检测到文档 / 覆盖率 54% / 清晰度 186 / 亮度 184 / 过曝 0.0% / 可拍摄 ✓」；点击拍照后右侧出现页面缩略图（#1），「开始解析（1 页）」可用。
- **回归**：`test_n2.py`、`test_n3.py` 全部通过。

## 4. 修复：预览停在第一帧（已解决）

- 现象：打开摄像头后预览只显示一帧，画面不更新。
- 原因：原采集走 `ffmpeg -f avfoundation -video_size 1920x1080 -f rawvideo` 管道；在本机 ffmpeg 9.0.2 + 该摄像头 1920x1080 模式下，ffmpeg 会把同一帧高速重复输出（实测 4s 内 59 帧字节完全相同；1280x720 下正常），导致画面冻结。
- 修复：采集改用 **OpenCV AVFoundation 后端**（`cv2.VideoCapture(idx, CAP_AVFOUNDATION)` + 后台线程读帧），1080p 下帧持续更新；实测 3s 流内 41 帧全部不同（约 13fps 预览）。
- 设备枚举同时改为 OpenCV 索引探测（显示为「摄像头 0 / 摄像头 1」）：macOS 上 ffmpeg/AVFoundation 的名称顺序与 OpenCV 索引不一致且会变化（曾出现选「Integrated Webcam」实际打开笔记本自带相机），改后不再错配。
- 附带：启动支持分辨率回退（1920×1080 → 1280×720 → 640×480），不再依赖 ffmpeg。

## 5. 依赖与启动

- docscan 新增依赖：`opencv-python-headless`（已写入 pyproject）；无需 ffmpeg；macOS 摄像头权限对当前终端已授权。
- 启动方式不变：`.venv/bin/python scripts/serve.py [--host 0.0.0.0 --token xxx]`，页面顶部切换「文档解析 / 摄像头扫描」。
- 自检：`.venv/bin/python scripts/test_c.py`。

## 5.1 网络摄像头源（手机当作无线摄像头）

- 摄像头来源新增「本机摄像头 / 网络 URL（手机）」：
  - `Camera(url=...)` 支持网络源：MJPEG/RTSP 用 OpenCV(FFmpeg) 读取；URL 以 `.jpg/.png` 或包含 `shot.jpg/snapshot` 时自动切换为**快照轮询模式**（urllib 抓帧约 6fps）；后台线程仍只保留最新帧，预览/质量分析/自动连拍/抓拍/会话全部复用。
  - 接口：`POST /api/camera/start` 接受 `{"source":"url","url":"http://..."}`；状态新增 `source_type`、`source_url`；选择持久化在 `data/camera/session.json`。
  - 页面：「摄像头扫描」右上角新增来源下拉与 URL 输入框（运行中锁定）；显示对应手机端 App 地址提示；状态标签显示「来源：网络 URL」。
- 实测（`scripts/test_url.py` 全过）：本地模拟手机 MJPEG 流与快照接口 → 启动、实时分析（doc_present=true）、预览流、抓拍 PNG；不可达 URL 返回明确错误。浏览器实测选择「网络 URL（手机）」填入 `http://127.0.0.1:8899/video` → 预览/引导框/状态标签正常。
- 手机端 App 建议：Android 用 **IP Webcam**（`http://手机IP:8080/video`，快照 `/shot.jpg`）；iPhone 可用支持 MJPEG/HTTP 的 IP 摄像头 App 或 **Larix Broadcaster**（RTSP）。手机与电脑须在同一局域网。

## 6. 对焦问题排查与改进

- 排查结论：默认的「摄像头 0」在系统里是 USB 模组 **UNIQUESKY_CAR_CAMERA**（系统名 Integrated Webcam）。
  macOS AVFoundation 报告它 **不支持任何对焦模式**（locked/auto/continuous 均为 false，也没有对焦点支持）；
  OpenCV 也不支持设置它的曝光（`set(CAP_PROP_EXPOSURE)` 返回 False）。属于**固定焦距**模组，
  软件层无法驱动自动对焦；文档离镜头太近（占满画面）或光线不足时文字会发虚。
- 顺带修复的误判：
  - 过曝判定从 `像素 ≥250` 改为 `≥254`（真正削顶才算），白纸正常亮度 240–252 不再被判成 glare；
    亮度上限 235 → 248。此前在台灯下白纸会被判「过曝/过亮」而显示「不可拍摄」，容易误以为对焦失败。
  - 增强：CLAHE 1.4→1.5、反锐化 1.35/-0.35 → 1.5/-0.5（sigma 1.0），对轻微失焦略有补偿。
- UI 改进（`web/camera.html`）：
  - 质量标签「清晰度」改为「对焦/清晰度」，阈值 60 以下红、60–120 黄、≥120 绿；
  - 预览下方新增对焦/曝光提示条：blurry → 提示「固定焦距摄像头请把文档放远（约 40–60cm）或换用支持自动对焦的摄像头」；
    glare/too_bright → 提示避开直射光；too_dark → 提示补光；未检测到文档 → 提示放入取景框；
  - 手动拍照时若判定为 blurry，会弹确认框提示可能未对上焦，确认后才拍。
- 使用建议：文档距镜头约 40–60cm、均匀光照；或切换到支持自动对焦的摄像头（右上角设备下拉）。
  如需更强对焦能力需更换带 AF 马达的摄像头（当前模组大概率无马达/未暴露 UVC 对焦控制）。

## 7. 已知限制 / 后续

- 页面方向仍为手动旋转 90°（自动方向判定未做）。
- 四角检测在杂乱背景下可能失败 → 失败时保存整帧（不裁切）并在结果中标记 `warped=false`；后续可加学习模型或更强的几何校验。
- 自动连拍依赖画面出现质量合格且可检测到的文档；光线差/无文档时不会触发（预览标签会提示原因）。
- 单摄像头单会话；局域网多用户同时访问时后开启者会抢占设备，后续可做占用提示与排队。
- 自动解析按每页独立建任务；若想「连拍多页再自动合并」可后续增加自动分组逻辑。
- 摄像头会话页面保存在 `data/camera/pages/`，目前需手动清空（未纳入 7 天清理策略）。
