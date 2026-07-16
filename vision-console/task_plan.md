# Vision Console 实施计划

## 目标

审查本目录现有产品/架构计划，修正不可执行或与 K230 实机不符的部分，完成控制台前后端、Agent 接口、测试，并接入 `control-car/k230/opencv/opencv_target_detect.py` 的实时画面与状态。

## 阶段

- [x] 完整阅读并审查现有八份计划文档
- [x] 确认实现栈、目录边界和 K230 接口契约
- [x] 测试先行实现后端、前端与代理接口
- [x] 接入 K230 ADB/SSH 转发的 MJPEG、快照和状态
- [ ] 完成桌面 E2E、接口测试和真实固件画面验证（最终性能版在线终验中）
- [ ] 更新文档、记录实测性能与已知限制

## 约束

- 只修改 `control-car/docs/vision-console` 及必要的 `control-car/k230` 集成接口。
- 不删除或改动仓库其他模块。
- 靶标素材只来自 `control-car/k230/opencv/靶子图片`。
- 不宣称通过尚未真实执行的固件画面测试。

## 错误记录

| 错误 | 处理 |
|---|---|
| codebase-memory CLI 对已列出的 `D-work-MATCH` 连续返回 project not found | 三种参数字段均失败后停止重试，回退到精确目录文件检查 |
| `rtk ls` / `rtk grep` 在 PowerShell 中找不到 Unix 二进制 | 改用 `rtk proxy powershell.exe` 与 `rtk proxy rg`，不重复失败命令 |
| 内层 PowerShell 命令中的 `$p` 被外层展开，且 Windows `rg` 不接受裸 `test_*.py` | 改用无变量的 `Get-Content | Select-Object` 与 `rg --glob 'test_*.py'` |
| `adb devices` 当前无设备 | 先完成 Fake K230 的 TDD；真机阶段重新探测，不把未连接误报为摄像头故障 |
| `rtk pytest` 第二次仍报告 `backend` 不存在，但当前目录直接 `python import backend` 成功 | 判定为 RTK pytest 包装器改变导入路径；改用 `rtk proxy python -m pytest` 保留 cwd 语义 |
| SSH 启动命令使用 `pkill -f /root/opencv_target_detect.py`，匹配了包含该字符串的远端会话并导致连接关闭 | 禁止重复；后续只使用 PID 文件或 `[o]pencv_target_detect.py` 模式，并先检查再停止 |
| SSH 会话关闭后 ADB 设备暂未重新枚举 | 停止发板端写命令，保留桌面实现进度；周期性只读探测，设备恢复后再继续实机链路 |
| SSE 首连从倒序历史开始导致旧事件循环重放 | 首连 cursor 改为当前最新 event id；只推后续事件，前端合并刷新并保留 5 秒兜底轮询 |
| `Start-Process` 的嵌套 `ArgumentList` 引号被外层 PowerShell 吃掉 | 使用已有 `python -m backend` 入口和单字符串参数，不再嵌套数组 |
