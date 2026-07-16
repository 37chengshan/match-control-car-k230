# 传输链路与协议计划

## 1. 结论

视频不能通过 115200 UART 实用传输。系统采用三条明确分工的链路：

| 链路 | 承载内容 | 是否核心 |
|---|---|---|
| USB + ADB 端口转发 | K230 HTTP、MJPEG、JSON、关键帧 | 开发阶段主链路 |
| TCP/IP + SSH 本地隧道 | 与 ADB 等价的 HTTP/MJPEG 转发 | 有网络时的备选链路 |
| K230 ↔ MSPM0 UART | 坐标、偏差、置信度、锁定和控制状态 | 车辆实时控制链路 |

PC Gateway 断开时，K230 识别和 K230→MSPM0 UART 必须继续独立运行。

## 2. 端口规划

| 位置 | 端口 | 用途 |
|---|---:|---|
| K230 | 8081 | 板端观测 API 与 MJPEG |
| PC 本地隧道 | 18081 | 转发到 K230:8081 |
| PC Gateway | 8090 | 网页、Agent API、SSE、流代理 |

默认绑定：

- K230 服务优先绑定 `127.0.0.1:8081`；如果 ADB forward 无法访问 loopback，再显式绑定 `0.0.0.0`，并限制网络暴露。
- PC 隧道绑定 `127.0.0.1:18081`。
- Gateway 绑定 `127.0.0.1:8090`。

## 3. ADB 主链路

### 3.1 启动顺序

```powershell
adb devices
adb push .\k230\opencv_target_detect.py /root/
adb shell python3 /root/opencv_target_detect.py --source 1 --no-window --jsonl --port 8081
adb forward tcp:18081 tcp:8081
```

Gateway 配置：

```text
K230_BASE_URL=http://127.0.0.1:18081
VISION_GATEWAY_HOST=127.0.0.1
VISION_GATEWAY_PORT=8090
VISION_TRANSPORT=adb_forward
```

### 3.2 健康验证

按顺序验证：

```text
GET http://127.0.0.1:18081/api/v1/health
GET http://127.0.0.1:18081/api/v1/status
GET http://127.0.0.1:18081/api/v1/views
GET http://127.0.0.1:18081/api/v1/frames/annotated.jpg
```

不能只以 `adb devices` 在线判断服务可用；必须完成 HTTP 健康检查和新帧检查。

### 3.3 ADB 故障分类

| 现象 | 分类 | 检查 |
|---|---|---|
| `adb devices` 无设备 | USB/ADB 故障 | 数据线、驱动、供电、设备模式 |
| 有设备但 18081 拒绝连接 | 端口转发或板端服务未启动 | `adb forward --list`、板端进程 |
| health 正常但无帧 | 摄像头采集故障 | `/dev/video1`、scene、分辨率 |
| 状态正常但 MJPEG 中断 | view/编码/客户端故障 | view 可用性、订阅者、BrokenPipe |

## 4. SSH 备选链路

前提：K230 已具有可达 IP 和 SSH 服务。

```bash
ssh -N -L 18081:127.0.0.1:8081 root@<K230-IP>
```

Gateway 仍然连接：

```text
http://127.0.0.1:18081
```

因此 ADB 和 SSH 只替换底层隧道，Gateway、网页和 Agent API 不需要改变。

### SSH 要求

- 使用本地端口转发，不把 K230 8081 暴露到公网。
- 开发机使用主机密钥校验；不要在日志记录密码或私钥路径。
- 隧道断开时 Gateway 进入 degraded/offline，不自动执行无限重启命令。
- 自动重连程序如后续引入，必须有指数退避和最大重试频率。

## 5. UART 边界

UART 继续采用 115200 8N1，只传结构化控制数据：

```text
VISION,SEQ=18442,OK=1,LOCKED=1,CX=988,CY=522,EX=28,EY=-18,CONF=91
```

建议字段：

| 字段 | 含义 |
|---|---|
| `SEQ` | 对应 K230 `frame_id` 的低位或独立递增序号 |
| `OK` | 当前帧是否有有效目标 |
| `LOCKED` | 时序跟踪是否已锁定 |
| `CX/CY` | 目标中心 |
| `EX/EY` | 相对画面中心误差 |
| `CONF` | 0–100 置信度 |

UART 不传：

- JPEG/PNG
- Base64 图像
- 网页数据
- Agent 日志
- 大块模型或文件

原因：115200 bps 按 8N1 计算，理论有效数据约 11.5 KB/s，远低于实用视频所需吞吐。

## 6. K230 HTTP API

### 6.1 健康与状态

```text
GET /api/v1/health
GET /api/v1/status
GET /api/v1/views
GET /api/v1/events?after=<event_id>&limit=100
```

`health` 必须区分：

```json
{
  "service": "online",
  "camera": "online",
  "frame_age_ms": 63,
  "uptime_s": 412,
  "schema_version": "1.0"
}
```

不能仅返回固定 `ok=true`。

### 6.2 单帧

```text
GET /api/v1/frames/{view}.jpg
GET /api/v1/frames/{view}.json
```

建议响应头：

```text
Content-Type: image/jpeg
Cache-Control: no-store
X-Frame-Id: 18442
X-Captured-At-Ns: 1784132456123456789
X-Published-At-Ns: 1784132456193456789
X-View-Key: binary_red
X-View-Version: 831
```

`frames/{view}.json` 返回图像元数据和可用性，不返回图像 Base64。

### 6.3 MJPEG

```text
GET /api/v1/streams/{view}.mjpg
```

每个 part 建议包含：

```text
--frame
Content-Type: image/jpeg
Content-Length: <bytes>
X-Frame-Id: <id>
X-Captured-At-Ns: <ns>
X-View-Key: <view>

<jpeg>
```

行为约束：

- 慢客户端跳过旧帧。
- 客户端断开时捕获 `BrokenPipeError`、`ConnectionResetError` 并释放订阅者。
- 不在客户端线程里重复 `cv2.imencode`。
- 无新帧超过 3 秒时主动结束流，让 Gateway 进入重连流程。

### 6.4 同步多 view 快照

为了关键帧和 Agent 对比，优先实现：

```text
POST /api/v1/snapshots
```

请求：

```json
{
  "views": ["raw", "annotated", "binary_red"],
  "max_wait_ms": 300
}
```

响应：

```json
{
  "snapshot_id": "snap_01J...",
  "primary_frame_id": 18442,
  "synchronized": true,
  "items": [
    {"view": "raw", "frame_id": 18442, "url": "/api/v1/snapshots/snap_01J.../raw.jpg"},
    {"view": "annotated", "frame_id": 18442, "url": "/api/v1/snapshots/snap_01J.../annotated.jpg"},
    {"view": "binary_red", "frame_id": 18442, "url": "/api/v1/snapshots/snap_01J.../binary_red.jpg"}
  ]
}
```

若无法同帧：

- 返回 `synchronized=false`。
- 每项写明实际 `frame_id`。
- 不因部分 view 不可用而伪造空白图；返回该 view 的错误对象。

## 7. Gateway API

网页和 Agent 只访问 Gateway：

```text
GET  /api/v1/status
GET  /api/v1/views
GET  /api/v1/streams/{view}.mjpg
GET  /api/v1/frames/{view}.jpg
GET  /api/v1/events
GET  /api/v1/events/stream
GET  /api/v1/layout
PUT  /api/v1/layout
GET  /api/v1/keyframes
POST /api/v1/keyframes
```

Gateway 规则：

- 状态与事件可缓存，视频不落盘、不重编码。
- 相同 view 的多个浏览器卡片共享一条 K230 上游流；Gateway 可做 fan-out。
- 最后一个下游订阅者离开后，关闭对应上游处理 view。
- `raw`/`annotated` 是否保持常驻由板端性能实测决定，不在计划中假定。

## 8. 协议版本

所有 JSON 响应包含：

```json
{
  "schema_version": "1.0"
}
```

版本规则：

- 增加可选字段：保持次版本兼容。
- 删除字段、改变类型或语义：提升主版本。
- Gateway 启动时检查板端主版本；不兼容时进入 degraded，并明确提示。

## 9. 时钟与延迟

K230 和 PC 时钟可能未同步，因此延迟分两类：

1. 板端内部延迟：使用 `time.monotonic_ns()` 计算 capture→publish。
2. PC 观察帧龄：Gateway 收到帧时记录本地单调时钟，计算 receive→browser。

只有在确认 NTP 或时间同步可用时，才使用 wall clock 计算跨设备绝对延迟。计划不得直接用两个设备的系统时间相减得出可信延迟。

## 10. 带宽预算

初始目标：

- 原始/识别 view：640×360，JPEG 质量 70，10 FPS。
- 处理 view：640×360 或更低，JPEG 质量 65，5 FPS。
- 默认两卡：raw + annotated；每卡可自由切换为任意可用 view。

必须实测单帧平均大小后计算：

```text
bandwidth_mbps = average_jpeg_bytes × fps × 8 / 1_000_000
```

Gateway 页面显示总估算带宽。若活动 view 超过预算，只提示并建议关闭 view；第一版不自动改变识别参数。

## 11. 传输验收

- ADB 与 SSH 两种隧道都能让 Gateway 使用同一 `K230_BASE_URL` 接口。
- UART 拔掉或 PC 断开不影响 K230 网页识别；PC 断开不影响 K230→MSPM0 控制输出。
- 两个卡片选择相同 view 时，K230 订阅者计数只增加一次或 Gateway 明确完成 fan-out。
- 慢浏览器不会导致板端帧队列增长。
- 流断开 3 秒内释放板端订阅者。
- 所有单帧和关键帧都能追溯到实际 `frame_id`。
- 跨设备延迟指标不依赖未同步的系统时钟。
