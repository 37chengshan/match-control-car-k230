# PC 后端与 Agent-Native 工具计划

## 1. 后端定位

PC Gateway 不是第二套视觉算法，也不是简单反向代理。它承担四项职责：

1. 管理 K230 的 ADB/SSH 隧道端点与连接状态。
2. 向网页提供统一流、状态、事件和命令 API。
3. 为 Agent 提供稳定、原子、可审计的工具能力。
4. 保存关键帧、事件索引和命令审计，但不保存连续视频。

推荐使用 FastAPI，原因是项目主体已经是 Python/OpenCV，便于共享 Schema、测试工具和类型模型。

## 2. 模块划分

```text
backend/
├── app.py                 FastAPI 入口、生命周期
├── config.py              环境配置与默认值
├── schemas.py             请求/响应模型
├── k230_client.py         板端 HTTP/MJPEG 客户端
├── connection_monitor.py  健康检查与状态机
├── stream_proxy.py        MJPEG 字节透传
├── event_service.py       事件归一化、SSE 广播
├── keyframes.py           多 view 抓取、落盘、索引
├── command_service.py     权限、幂等、执行、验证、审计
├── tool_registry.py       Agent 工具定义
├── audit.py               SQLite 审计记录
├── database.py            SQLite 初始化与事务
└── errors.py              稳定错误码
```

## 3. 后端状态机

### 3.1 Gateway 生命周期

```text
STARTING -> READY -> STOPPING -> STOPPED
                |
                v
              FAILED
```

### 3.2 K230 连接状态

```text
UNKNOWN
  ↓
CONNECTING
  ├── health ok -> ONLINE
  ├── partial -> DEGRADED
  └── timeout -> OFFLINE

ONLINE
  ├── intermittent timeout -> DEGRADED
  └── repeated failure -> OFFLINE

OFFLINE
  └── retry success -> ONLINE
```

健康检查建议每秒一次；连续 3 次失败判定 offline，单次失败先进入 degraded，避免抖动。

## 4. 数据存储

### 4.1 SQLite 表

`events`

```text
id, occurred_at, source, type, severity, frame_id,
payload_json, keyframe_id, created_at
```

`keyframes`

```text
id, captured_at, primary_frame_id, reason, views_json,
metadata_path, synchronized, actor_type, actor_id
```

`audit_log`

```text
id, request_id, occurred_at, actor_type, actor_id,
tool_name, risk_level, args_summary, result_status,
error_code, duration_ms, verification_status
```

`settings`

```text
key, value_json, version, updated_at, updated_by
```

### 4.2 保留策略

MVP 默认：

- 事件保留 7 天或 10000 条，先到者覆盖。
- 审计保留 30 天。
- 关键帧最多 2 GB 或 5000 组。
- 删除按最旧优先，删除前先完成数据库与文件一致性事务。
- 连续视频不落盘。

## 5. K230Client

### 5.1 超时

- health/status：连接 0.3 s，读取 0.7 s。
- snapshot：连接 0.5 s，读取 2 s。
- MJPEG：连接 1 s，持续流无总超时，但设空闲帧超时 3 s。
- 配置写入：总计 2 s。

### 5.2 重试

只重试临时错误：

- connect timeout
- connection reset
- 502/503

不重试：

- 400 参数错误
- 401/403
- 409 配置版本冲突
- 404 不存在的关键帧/view

默认最多 2 次，指数退避 100/300 ms。视频流由上层重连，不在同一请求内无限重试。

### 5.3 熔断

连续 5 次连接错误后打开熔断 3 秒，避免页面三个 MJPEG 和 Agent 状态查询同时轰炸离线板卡。

## 6. Command Service

统一输入：

```json
{
  "request_id": "req_01J...",
  "actor": {
    "type": "human",
    "id": "local-ui"
  },
  "command": "dashboard.layout.update",
  "parameters": {
    "columns": 2,
    "cards": [
      {"id": "card-a", "view": "raw", "span": 1, "paused": false},
      {"id": "card-b", "view": "binary_red", "span": 1, "paused": false}
    ]
  },
  "expected_layout_version": 12
}
```

执行流程：

1. 校验 Schema、view key、卡片数量、列数和 `span`。
2. 检查 actor 权限与风险级别。
3. 检查 `request_id` 幂等记录和 `expected_*_version` 乐观锁。
4. 根据命令归属读取 before state：仪表板布局读取 Gateway 本地状态；板端预览配置读取 K230 状态。
5. 执行命令：布局变更只更新 Gateway 与上游订阅；板端配置变更才调用 K230。
6. 读取对应 after state 并逐字段验证。
7. 写审计日志和命令结果事件。
8. 返回结构化结果；验证不一致时不得返回伪成功。

命令必须显式声明 `execution_target`：

```text
GATEWAY_LOCAL  dashboard.layout.update / keyframe.capture / event filters
K230_REMOTE    preview.config.patch / health.read / frame.read
```

不得为了调整网页卡片而修改 K230 的全局检测模式。

### 6.1 风险分级

| 级别 | 能力 | 策略 |
|---|---|---|
| L1 只读 | 状态、事件、帧、关键帧 | Agent 自动允许 |
| L2 低风险写 | 仪表板布局、预览质量/FPS、保存关键帧 | Agent 可在白名单内执行 |
| L3 中风险写 | 检测阈值、摄像头分辨率、重启采集 | 需要人工确认 |
| L4 高风险 | 任意 shell、固件更新、PWM/电机/激光 | 不暴露给该系统 |

## 7. Agent 工具定义

### 7.1 `vision_get_status`

用途：读取连接、最新帧、检测和性能摘要。

参数：

```json
{
  "include_performance": true
}
```

返回：状态对象，不返回图像二进制。

### 7.2 `vision_list_views`

用途：读取当前板端可用 view、可用性、成本等级、默认 FPS 和不可用原因。

返回示例：

```json
{
  "views": [
    {"key": "raw", "available": true, "cost": "low", "default_fps": 10},
    {"key": "canonical_target", "available": false, "reason": "target_quad_missing"}
  ]
}
```

### 7.3 `vision_get_latest_frame`

用途：按需获取某个 view 的最新 JPEG 或受控文件引用。

参数：

```json
{
  "view": "annotated",
  "max_age_ms": 1000,
  "roi": null,
  "response_mode": "artifact"
}
```

约束：

- `view` 必须来自 View Registry，不接受任意 URL 或路径。
- `max_age_ms` 防止 Agent 误读旧帧。
- ROI 必须位于图像边界内，并限制最大输出尺寸。
- 默认返回文件引用/URL，不返回 Base64。

### 7.4 `vision_list_keyframes`

参数：

```json
{
  "since": "2026-07-15T20:00:00+09:00",
  "reason": ["lock_lost", "confidence_drop"],
  "limit": 20
}
```

### 7.5 `vision_get_keyframe`

参数：

```json
{
  "keyframe_id": "kf_01J...",
  "views": ["raw", "annotated", "binary_red"]
}
```

返回 metadata、各 view 引用、各自 `frame_id` 和同步状态。

### 7.6 `vision_tail_events`

参数：

```json
{
  "after_event_id": "evt_01J...",
  "types": ["detection.lock_lost", "gateway.connection"],
  "limit": 100
}
```

### 7.7 `vision_get_dashboard_layout`

用途：读取当前视频卡片顺序、view、跨列状态和布局版本。

### 7.8 `vision_set_dashboard_layout`

参数：

```json
{
  "columns": 2,
  "cards": [
    {"id": "card-a", "view": "raw", "span": 1, "paused": false},
    {"id": "card-b", "view": "annotated", "span": 1, "paused": false}
  ],
  "expected_layout_version": 12
}
```

约束：

- `columns` 固定为 1 或 2，宽屏也不得超过 2。
- 活动卡片为 1–2 个，ID 唯一，view 必须有效。
- `span` 只能为 1 或 2；`span=2` 表示单卡占满一排。
- `paused` 为布尔值；暂停卡片保留布局但释放实时上游订阅。
- 执行后必须读回验证布局与上游订阅集合。
- 此工具只修改 Gateway 本地布局，不修改 K230 检测配置。

### 7.9 `vision_capture_keyframe`

参数：

```json
{
  "reason": "agent_diagnostic",
  "views": ["raw", "annotated", "binary_red"]
}
```

后端应优先使用板端“同一 frame_id 多 view 快照”接口；如果只能逐路抓取，必须返回每个 view 的实际 `frame_id` 和 `synchronized=false`，不能伪称同步。

### 7.10 `vision_get_config`

读取允许公开给 Agent 的预览配置子集，不含密钥、系统路径和底层设备控制参数。

### 7.11 `vision_patch_config`

只接受允许列表字段，例如：

- `preview.view_fps.raw`
- `preview.view_fps.annotated`
- `preview.view_fps.binary_black`
- `preview.view_fps.binary_red`
- `preview.jpeg_quality`
- `preview.max_width`

检测阈值、摄像头 scene、设备节点和控制参数默认不进入 L2 白名单。

### 7.12 `vision_verify_config`

参数：

```json
{
  "expected": {
    "preview.view_fps.binary_red": 5,
    "preview.jpeg_quality": 70
  }
}
```

返回逐字段比较结果、当前版本和不一致字段。

## 8. 工具统一返回格式

成功：

```json
{
  "success": true,
  "data": {},
  "metadata": {
    "request_id": "req_01J...",
    "tool_version": "1.0.0",
    "duration_ms": 48,
    "verified": true
  }
}
```

失败：

```json
{
  "success": false,
  "error": {
    "code": "CONFIG_VERSION_CONFLICT",
    "message": "The K230 configuration changed before this update",
    "retryable": false,
    "suggestion": "Read the latest config and retry with its version"
  },
  "metadata": {
    "request_id": "req_01J...",
    "tool_version": "1.0.0",
    "duration_ms": 19
  }
}
```

## 9. Agent 典型工作流

### 9.1 识别突然不稳定

```text
1. vision_get_status
2. vision_tail_events(types=[confidence_drop, lock_lost])
3. vision_get_keyframe(latest related event)
4. vision_list_views，确认诊断 view 可用
5. vision_get_latest_frame(view=binary_red or binary_black)
6. vision_capture_keyframe(reason=agent_diagnostic, views=[raw, annotated, selected diagnostic view])
7. 对比光照、遮挡、阈值证据与性能数据
```

### 9.2 某个诊断 view 不工作

```text
1. vision_list_views
2. vision_get_latest_frame(view=edges, max_age_ms=1000)
3. 若 view 不可用，读取返回原因和 processor.error 事件
4. 若为预览限频问题，vision_get_config
5. 必要时 vision_patch_config 调整该 view FPS
6. vision_verify_config 并重新读取单帧
```

### 9.3 Agent 调整页面组合

```text
1. vision_get_dashboard_layout
2. vision_list_views
3. vision_set_dashboard_layout(cards=[raw, annotated])
4. 自动读回布局和活动上游订阅
5. vision_get_latest_frame 验证每个 view 可读
```

## 10. Agent Runner 状态

对单次 Agent 任务，Gateway 可记录高层状态，不记录私有推理：

```text
IDLE -> PLANNING -> EXECUTING -> VERIFYING -> COMPLETED
                         |
                         v
                       FAILED
```

页面展示：目标、当前步骤、工具名、结果摘要和错误，不展示隐藏思维链。

## 11. 防止 Agent 影响实时性能

- 状态查询读取内存缓存，不每次请求 K230。
- Gateway 以 5 Hz 拉取/订阅状态，再供多个客户端共享。
- Agent 获取图像默认单帧，限制每秒请求次数。
- 关键帧并发抓取使用全局锁，避免多个 Agent 同时请求多 view 快照。
- Agent 不得改变检测主循环 FPS。
- Agent 工具限流：只读 10 req/s，单帧 2 req/s，写操作 1 req/s。

## 12. REST 与 MCP 适配

业务逻辑层次：

```text
Command/Query Service
     ├── REST adapter
     ├── Web UI adapter
     └── MCP adapter
```

MCP 工具仅调用 Python service，不直接发 HTTP 到 K230，也不自己写 SQLite，防止三套逻辑漂移。

## 13. 后端验收

- UI 与 Agent 执行同一命令得到相同审计结构。
- 重复相同 `request_id` 不会重复产生写操作。
- K230 返回成功但读回不一致时，结果必须标记失败或 `verified=false`。
- K230 离线时状态 API 在 100 ms 内返回缓存的 offline 状态，不等待长超时。
- 任意 view 的 MJPEG 代理不解码、不重编码；重复 view 只建立一条上游订阅。
- 关键帧数据库和文件无孤儿记录。
- Agent 工具不接受任意 URL、路径或 shell 参数。
