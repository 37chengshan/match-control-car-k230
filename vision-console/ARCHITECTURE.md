# K230 Agent-Native 可组合多画面视觉控制台架构

## 1. 架构原则

### 1.1 Parity：UI 与 Agent 对等

网页上的每个核心动作都必须调用统一后端命令，不允许页面直接访问隐藏接口完成 Agent 无法复现的操作。

| UI 动作 | Agent 工具 | 统一后端命令 |
|---|---|---|
| 查看实时状态 | `vision_get_status` | `status.read` |
| 查看某路最新帧 | `vision_get_latest_frame` | `frame.read` |
| 调整视频卡片组合 | `vision_set_dashboard_layout` | `dashboard.layout.update` |
| 读取任意画面 view | `vision_get_latest_frame` | `frame.read` |
| 保存关键帧 | `vision_capture_keyframe` | `keyframe.capture` |
| 查看关键帧 | `vision_list_keyframes` / `vision_get_keyframe` | `keyframe.list/read` |
| 查看事件 | `vision_tail_events` | `event.tail` |
| 修改低风险参数 | `vision_patch_config` | `config.patch` |
| 验证参数生效 | `vision_verify_config` | `config.read` |

### 1.2 Granularity：工具原子化

不要实现 `diagnose_camera_and_fix_everything` 之类的大工具。Agent 应组合：

```text
vision_get_status
→ vision_tail_events
→ vision_get_keyframe
→ vision_patch_config
→ vision_verify_config
```

### 1.3 Determinism：状态、错误与结果可验证

- 所有响应使用固定 JSON Schema。
- 所有帧带 `frame_id`。
- 写操作带 `request_id`，幂等键可防止重复执行。
- 所有错误使用稳定 `error.code`。
- 关键写操作后自动读取验证。

### 1.4 Agency：允许 Agent 规划和恢复，但限制权限

Agent 可自主完成低风险诊断和显示模式调整；摄像头底层参数、停止采集、重启服务和文件更新属于中高风险操作，必须人工确认。

## 2. 总体组件

```mermaid
flowchart LR
    CAM[GC2093 摄像头] --> CAP[K230 Capture Loop]
    CAP --> DET[OpenCV Detector + Tracker]
    CAP --> RAW[Raw Preview]
    DET --> ANN[Annotated Preview]
    DET --> PROC[Processed Preview]
    DET --> UART[K230 to MSPM0 UART]

    RAW --> STORE[MultiFrameStore]
    ANN --> STORE
    PROC --> STORE
    DET --> EVENTS[K230 Status/Event Store]

    STORE --> KAPI[K230 HTTP API]
    EVENTS --> KAPI

    KAPI -->|ADB forward or SSH tunnel| GW[PC FastAPI Gateway]
    GW --> WEB[Browser Console]
    GW --> TOOLS[Agent Tool Registry]
    GW --> DB[(SQLite Audit/Event Index)]
    GW --> KF[Keyframe Files]
```

## 3. 板端模块

### 3.1 Capture Loop

继续使用单一摄像头读取循环，避免多个消费者分别打开 `/dev/video1`。

每次成功读取后立即生成：

```json
{
  "frame_id": 18442,
  "captured_at_ns": 1784132456123456789,
  "source": 1,
  "capture_width": 640,
  "capture_height": 480
}
```

`frame_id` 在进程生命周期内单调递增。所有派生画面和检测结果继承同一 `frame_id`。

### 3.2 Detection Pipeline

保留现有：

- 黑框候选
- 透视归一化
- 红环/灰度圆环证据
- `TargetTracker`
- `draw_result`

第一轮只提取可观测中间产物，不改变识别判定。

为避免处理 view 重复执行 `cvtColor`、阈值和形态学操作，新增只读调试产物契约：

```python
@dataclass
class DetectionFrameResult:
    detection: TargetDetection | None
    detect_frame: np.ndarray
    black_mask: np.ndarray
    red_mask: np.ndarray
    frame_id: int
    captured_at_ns: int
```

兼容策略：

- 现有 `detect(frame)` 行为保持不变。
- 新增 `detect_with_artifacts(frame, frame_meta)`，与 `detect` 共用一个内部实现。
- 黑色/红色二值 view 直接复用检测器已经生成的 mask，不重复计算。
- 调试产物只在当前帧生命周期内只读使用，不进入无限历史缓存。
- 产物尺寸必须带元数据；如果是 detect-size 小图，页面不得误标为原始分辨率。
- `canonical_target` 只在存在有效四边形且有订阅时执行透视变换。

### 3.3 Processing Pipeline

处理画面采用策略注册表：

```python
PROCESSORS = {
    "gray": process_gray,
    "binary_black": process_black_mask,
    "binary_red": process_red_mask,
    "edges": process_edges,
    "canonical_target": process_canonical_target,
}
```

约束：

- 每个处理器只接收当前帧、检测结果和只读配置。
- 返回图像和结构化元数据。
- 处理失败不得影响检测主循环；回退占位图并发出事件。
- `canonical_target` 无有效四边形时返回明确 `available=false`。

### 3.4 MultiFrameStore 与 View Registry

系统不再只有一个全局 `processed` 通道，而是把所有可显示结果统一注册为 view：

```text
raw              -> jpeg/version/frame metadata/subscriber count
annotated        -> jpeg/version/frame metadata/subscriber count
binary_black     -> jpeg/version/frame metadata/subscriber count
binary_red       -> jpeg/version/frame metadata/subscriber count
gray             -> jpeg/version/frame metadata/subscriber count
edges            -> jpeg/version/frame metadata/subscriber count
canonical_target -> jpeg/version/frame metadata/subscriber count
```

关键设计：

- 不保存无限历史，生产者覆盖旧帧。
- 消费者等待版本变化，客户端慢时自动跳帧。
- JPEG 编码在生产侧按 view 统一执行，禁止每个 HTTP 客户端重复编码。
- 每个 view 维护订阅者计数；无订阅者时停止该处理 view 的生成和编码。
- `raw` 与 `annotated` 可按默认预览 FPS 保持热状态；高成本处理 view 必须按需计算。
- 两个网页卡片选择相同 view 时，Gateway 和 K230 都复用同一上游流与编码结果。
- View Registry 返回名称、说明、是否可用、默认 FPS、成本级别和依赖条件。

### 3.5 K230 HTTP API

板端 API 以观测为主。网页卡片选择只是订阅不同 view，不修改全局检测配置；写能力仅保留低风险预览参数。

板端不提供：

- 任意 shell
- 任意文件读写
- 模型上传
- 系统重启
- PWM/电机直接控制

## 4. PC Gateway 模块

### 4.1 K230Client

职责：

- 连接本地隧道端点。
- 获取健康、状态、事件、单帧和 MJPEG。
- 统一超时、重试和熔断。
- 记录最后成功时间和连接状态。

状态机：

```text
DISCONNECTED -> CONNECTING -> ONLINE
       ^             |          |
       |             v          v
       +--------- DEGRADED <- TIMEOUT
```

### 4.2 Command Service

网页和 Agent 的所有写操作都进入同一个命令服务：

```text
validate input
→ permission check
→ risk classification
→ idempotency check
→ execute
→ read-back verify
→ audit
→ return result
```

### 4.3 Event Service

事件来源：

- K230 状态变化
- Gateway 连接变化
- 识别锁定/丢失
- 置信度阈值穿越
- 处理失败
- 高延迟
- 关键帧保存
- UI/Agent 命令

事件只存结构化摘要，避免高频逐帧写 SQLite。

### 4.4 Keyframe Service

关键帧触发：

- `locked: false -> true`
- `locked: true -> false`
- `confidence` 在短时间内下降超过阈值
- `latency_ms` 超阈值
- 人工保存
- Agent 保存
- 定时抽样（可选，默认关闭）

每个关键帧默认保存原始和识别画面，并追加触发时页面活动的处理 views：

```text
keyframes/YYYY-MM-DD/<event_id>/
├── raw.jpg
├── annotated.jpg
├── binary_black.jpg       # 示例：当时活动 view
├── binary_red.jpg         # 示例：当时活动 view
└── metadata.json
```

元数据包含每个 view 的实际 `frame_id`、同步状态、检测结果、活动布局、配置版本和触发原因；无法完全同步时必须如实记录。

### 4.5 Tool Registry

工具描述由 Schema 生成，供 REST、MCP 或本地 Agent adapter 复用。MVP 先实现 Python 函数与 REST；MCP 只做薄适配，不在工具内部复制业务逻辑。

## 5. 数据流

### 5.1 人查看视频

```text
Browser card selects view
→ Gateway /api/v1/streams/{view}.mjpg
→ Gateway reuses or creates one upstream subscription for that view
→ K230Client streaming proxy
→ tunnel
→ K230 /api/v1/streams/{view}.mjpg
```

Gateway 不解码再编码 JPEG，只透传 multipart 数据，避免增加延迟和 CPU。多个卡片选择同一 view 时复用上游订阅。

### 5.2 Agent 查看异常

```text
vision_get_status
→ vision_tail_events(since=...)
→ vision_get_keyframe(event_id=...)
→ Agent 读取 metadata + 必要的 JPEG
```

### 5.3 调整仪表板组合

```text
UI or Agent
→ Command Service dashboard.layout.update
→ validate: 1-2 cards, max 2 columns, view keys allowed
→ Gateway persists local layout
→ Gateway updates upstream view subscriptions
→ read-back verify layout
→ audit success/failure
```

布局变化是 PC 端观测行为，不修改 K230 检测算法、阈值或控制链路。

## 6. 状态模型

```json
{
  "schema_version": "1.0",
  "connection": {
    "state": "online",
    "transport": "adb_forward",
    "last_seen_at": "2026-07-15T21:30:01.123+09:00"
  },
  "frame": {
    "frame_id": 18442,
    "captured_at_ns": 1784132456123456789,
    "published_at_ns": 1784132456193456789,
    "latency_ms": 70.0
  },
  "detection": {
    "ok": true,
    "locked": true,
    "cx": 988,
    "cy": 522,
    "error_x": 28,
    "error_y": -18,
    "confidence": 0.91,
    "red_bands": 4,
    "red_sectors": 27
  },
  "dashboard": {
    "layout_version": 12,
    "columns": 2,
    "cards": [
      {"id": "card-a", "view": "raw", "span": 1, "paused": false},
      {"id": "card-b", "view": "annotated", "span": 1, "paused": false}
    ]
  },
  "performance": {
    "capture_fps": 15.0,
    "detect_fps": 12.8,
    "view_fps": {
      "raw": 10.0,
      "annotated": 10.0,
      "binary_red": 5.0
    }
  }
}
```

## 7. 错误模型

```json
{
  "success": false,
  "error": {
    "code": "K230_STREAM_UNAVAILABLE",
    "message": "K230 annotated stream is unavailable",
    "retryable": true,
    "suggestion": "Check the ADB/SSH tunnel and K230 health endpoint"
  },
  "metadata": {
    "request_id": "req_01J...",
    "duration_ms": 502
  }
}
```

第一批稳定错误码：

- `K230_OFFLINE`
- `K230_TIMEOUT`
- `K230_STREAM_UNAVAILABLE`
- `CAMERA_NO_FRAME`
- `VIEW_UNAVAILABLE`
- `INVALID_VIEW`
- `LAYOUT_LIMIT_EXCEEDED`
- `LAYOUT_VERSION_CONFLICT`
- `FRAME_TOO_OLD`
- `KEYFRAME_NOT_FOUND`
- `CONFIG_VERSION_CONFLICT`
- `PERMISSION_DENIED`
- `CONFIRMATION_REQUIRED`

## 8. 安全边界

- K230 API 默认绑定 `127.0.0.1`；确需局域网直连时显式配置。
- Gateway 默认绑定 `127.0.0.1`。
- 写 API 使用短期本地 token 或会话 token。
- 日志不记录 SSH 密钥、系统密码或完整 token。
- Agent 工具不暴露任意路径参数。
- 所有文件输出限制在 `docs/vision-console/data/`。
- 严禁通过网页直接控制电机、云台或激光；相关动作由 MSPM0 安全状态机负责。

## 9. 兼容策略

- 旧 `/stream.mjpg` 映射到新 `annotated` 通道。
- 旧 `/snapshot.jpg` 映射到新 `annotated` 最新帧。
- 旧 `/stats.json` 映射到新状态中的检测摘要。
- 原 `FrameStreamer` 测试先保留，新增适配层后逐步迁移。
- 单文件启动模式继续可用；拆分模块只是内部组织方式。
