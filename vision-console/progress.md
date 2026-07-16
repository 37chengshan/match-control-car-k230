# Vision Console 进度

## 2026-07-15

- 已建立独立持久化计划。
- 已完整阅读八份现有计划文档，并与已验证的 K230 实机行为对照。
- 已确认原计划对板端接口、传感器和采集分辨率存在超前假设，开始修订为兼容旧接口的可执行 MVP。
- YOLO 已由用户确认完成，相关子线停止；本任务仅继续 OpenCV/console/实机链路。
- 下一步：核对本机依赖与板端进程，先写 Gateway 契约测试并验证 RED。
- TDD RED 已验证：13 个用户流程测试均被执行，并因缺少 `backend` 实现按预期失败；不是环境或测试语法错误。
- RED 覆盖：旧 K230 兼容、规范状态、view 可用性、JPEG/MJPEG 原字节透传、离线状态、两列布局、乐观锁、审计、关键帧、路径限制和 Agent 工具。
- 下一步：实现最小 Gateway 使同一组测试转绿，再补浏览器 E2E 和覆盖率。
- 已实现 Gateway 初版、SQLite 持久化、旧/新 K230 兼容客户端、关键帧、Agent 工具和无构建链前端。
- 测试复跑发现 `rtk pytest` 包装器未把当前项目根加入导入路径；直接 Python 导入已证明实现存在，测试命令切换为 `rtk proxy python -m pytest`。
- Gateway 同一组测试已 GREEN：13 passed。
- 真机 `camera_probe.py` 已读取并保存 640×480 真实帧，证明摄像头/ISP 可用。
- SSH 公钥接入已完成并实测登录；一次不安全的 `pkill -f` 模式导致会话和随后 USB 枚举波动，已记录且不再使用。
- 已读取用户新增 Claude UI 指南，下一步按项目映射重构首屏结构和状态完整性，并补 Playwright E2E。

## 2026-07-16

- 完成 FastAPI Gateway、SQLite 布局/事件/关键帧、旧/新 K230 契约适配、Agent 工具、SSE 与 MJPEG StreamHub。
- 真实浏览器验证：桌面最多两列、375px 单列、暂停释放流、诊断 Dialog、Agent 外部布局 1 秒内同步、旧帧/离线不伪装实时。
- 修复 Agent 写工具注册但不可调用、错误缺 request_id、API 文本 innerHTML 注入、SSE 历史事件循环重放、未变卡片布局更新导致 MJPEG 重连。
- 子代理 Playwright 复测：Agent 工具 8/8（随后新增 `vision_get_keyframe`）、44×44 移动触控、键盘 skip-link/dialog 焦点、320px 无横向滚动均通过。
- Gateway 全量测试当前 27 passed、1 个需在线服务的 E2E 默认跳过；此前覆盖率 87%，新增 StreamHub/SSE 后待最终重跑。
- 真机纯采集基线 640×480 为 30.30 FPS。最终异步版常驻实测：`capture_fps=30.33`、`detect_fps=5.92`、`preview_fps=30.33`；真实 MJPEG 5 秒 151 帧（30.2 FPS）。
- 板端自有图片回归：detect_size=400 保持 44/44；320 和 360 均为 43/44，因此拒绝以召回率换检测数字。K230 测试 42 passed，核心文件覆盖率 85%。
- 板端三线程采用 latest-frame 覆盖：采集/预览不等检测，检测约 6 Hz 处理最新帧且不形成积压；`fps` 仅保留为 preview_fps 同值兼容别名。
- Linux 只暴露 CPU0：possible/present/online 都只有 0，无法用 taskset 安全启用物理第二核；未在 Debian 误用 CanMV `mpp.pm`。
- 最终板端进程通过 start-stop-daemon 常驻（PID 1959）；ADB 转发 10022→SSH、18081→HTTP 已恢复。
