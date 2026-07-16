# Vision Console 计划审查与实施审计

更新：2026-07-16

## 1. 审查结论

原计划的产品方向正确，但把“未来板端多 view 架构”误写成“当前已存在的能力”。实施时已修成两层契约：Gateway 立即兼容已验证的旧三接口；板端以后提供 versioned view API 时，网页和 Agent 不改代码即可自动使用。

可以直接保留的设计：

- ADB/SSH 承载 HTTP/MJPEG，115200 UART 只传控制状态。
- PC 断开不能影响 K230 识别或 K230→MSPM0 控制。
- 网页每行最多两路，默认且最多两卡，单卡可占满整行。
- UI 与 Agent 共用服务、版本检查、幂等、审计和读回验证。
- 视频不落盘，关键帧按需保存；Gateway 不解码、不重编码 MJPEG。
- 正常未识别与摄像头故障必须分开表达，旧帧不能伪装实时。

必须修正的假设：

| 原计划假设 | 实机证据 | 修订 |
|---|---|---|
| OV5647、1920×1080@15 | 板载 GC2093；OpenCV 稳定输出 640×480 | 文档、UI 比例和性能基线全部以 GC2093 640×480 为准 |
| 可显式设置 width/height/FPS/buffer | 旧 vvcam 可能卡死/崩溃 ISP | 默认值必须为 0，禁止控制台自动改 scene/采集属性 |
| 板端已有 `/api/v1/*` 与多 view | 已验证只有 `/stats.json`、`/snapshot.jpg`、`/stream.mjpg` | `K230Client` 优先 v1，404 时回退旧接口；旧接口只开放 annotated |
| 一个 `fps` 可代表系统速度 | 纯采集 30.30 FPS，检测和 MJPEG 可不同 | 独立 `capture_fps` / `detect_fps` / `preview_fps`；视频卡只显示 preview |
| K230 双核等于 Debian 可用双核 | 芯片物理双核，但当前 Debian `os.cpu_count()==1` | 以 `/sys/devices/system/cpu`、affinity 和固件分核为准；CanMV `mpp.pm` 不混用到 Debian |
| 实现放在新顶层 `vision-console/` | 用户明确指定 `docs/vision-console` | 代码、测试和文档全部放在本目录 |

## 2. 修订后的架构

```text
K230 GC2093 / OpenCV
  legacy: stats + snapshot + annotated MJPEG
  future: versioned status/views/frames/streams
                    │
            ADB forward 或 SSH -L
                    ▼
PC Gateway
  K230Client 兼容层
  StreamHub（一 view 一上游、有界 fan-out）
  SQLite（layout/events/keyframes/audit）
  SSE（只推新事件）
  Command/Query Service
        ├─ Browser UI
        └─ Agent REST tools
```

Gateway 不承担第二套视觉算法。raw/二值/边缘/透视 view 如果板端未提供，就返回稳定 `VIEW_UNAVAILABLE` 和人类可读原因，不在 PC 上重复处理或伪造画面。

## 3. 已实施能力与证据

### Gateway / Agent

- 旧/新 K230 契约自动适配。
- 状态、view、单帧、MJPEG、布局、事件、SSE、关键帧和 Agent 工具 API。
- 布局 1–2 卡、最多两列、span/paused、ID 唯一、乐观锁和 request_id 幂等。
- Agent 可读状态/views/frame/events/keyframes/layout，可写布局与关键帧；写后读回 `verified=true`。
- 错误包含稳定 code、建议动作和 request_id。
- 路径/URL 白名单；不存在 shell、模型上传、固件更新、PWM/电机接口。
- StreamHub 保证相同 view 多客户端只开一条上游；慢客户端队列有界并丢旧 part。
- SSE 首连从当前最新事件开始，避免历史循环重放。

### 前端

- 按新增 Claude UI 指南完成紧凑应用栏、视频主工作区、诊断 Dialog、关键帧/事件区。
- 桌面最多两列，375/320px 单列且无横向滚动；移动图标按钮至少 44×44。
- pause 真正移除 `<img src>`；放大/排序不重建未变化卡片的 MJPEG。
- Agent 外部布局与事件自动同步；版本冲突不静默覆盖。
- degraded/stale/offline 会标记或移除旧流，不伪装实时。
- API 字段仅通过 `textContent`/DOM 节点渲染，不使用不受控 `innerHTML`。
- 关键帧详情使用 lazy 图片并保留每个 view 的 frame_id/同步状态。

### 实机链路

- ADB 设备 `0123456789ABCDEF` 已验证。
- `/dev/video1`、GC2093 XML 和 640×480 真实帧已验证。
- `camera_probe.py --warmup-frames 12` 读取成功，均值亮度 86.16。
- ADB `18081→8081` 的 stats/snapshot/MJPEG 已验证。
- 板端 sshd 已通过 ADB `10022→22` 加本机公钥并成功登录；有网络 IP 时可换成纯 SSH `-L`，Gateway 地址不变。
- 真实浏览器已显示 annotated 画面、在线/无目标状态和分离 FPS。最终板端：采集 30.33、检测 5.92、预览 30.33 FPS；真实 MJPEG 5 秒 151 帧（30.2 FPS）。板端自有图片保持 44/44。

## 4. 测试状态

当前 Gateway 测试覆盖：

- Fake K230 在线/离线和新旧契约。
- JPEG/MJPEG 字节透传、StreamHub 复用、慢消费者丢帧。
- SSE cursor、布局幂等/冲突、审计、Agent 对等。
- 关键帧落盘、路径越界、恶意 API 文本 XSS。
- 桌面/移动 Playwright、暂停释放流、Dialog、响应式和截图。

执行命令与最新数量见 `README.md` / `progress.md`。在线 E2E 默认跳过，设置 `VISION_E2E=1` 后执行。

## 5. 明确未伪装为已完成的项目

以下属于板端增强，不是 Gateway 缺陷：

- raw、binary_black、binary_red、gray、edges、canonical_target 的板端产物与 versioned view API。
- 真正同一 `frame_id` 的多 view snapshot。
- 板端预览参数写接口及 config patch/verify。
- 默认两路板端 view 的 60 分钟性能/内存门禁。
- 纯局域网 SSH 隧道（当前板卡无局域网 IPv4；已验证 SSH-over-ADB）。

这些能力没有被伪造。旧板端下页面明确标记为不可用；实施它们前必须证明不会让当前目标识别回归或 GC2093/vvcam 稳定性退化。

## 6. 回滚与完成判定

- 板端仍保留旧 `/stream.mjpg`、`/snapshot.jpg`、`/stats.json`，Gateway 兼容层可直接使用。
- Gateway 可独立停止；不会停止检测、UART 或 PWM 逻辑。
- 删除/暂停网页卡片只释放预览订阅，不修改检测配置。
- SQLite/关键帧异常不影响板端实时循环。

本次 Web 项目可在“旧板端 annotated 兼容控制台”范围内交付；整个原始多 view 愿景只有在第 5 节板端增强完成并实测后才可宣称全部完成。
