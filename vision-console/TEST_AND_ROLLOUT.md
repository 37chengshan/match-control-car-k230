# 测试、性能与上线计划

## 1. 验收原则

本项目必须以硬件和真实链路证据验收，不能以“代码已完成”代替：

- 测试结果必须区分 PC 模拟、K230 板端、ADB 链路、SSH 链路。
- 所有性能结论记录分辨率、FPS、JPEG 质量、活动 views、客户端数量和板端环境。
- 不具备真实板端证据的项目明确标记 `not_verified_on_device`。
- 新功能不得降低现有目标识别回归结果或破坏旧接口。

## 2. 测试层次

### 2.1 现有算法回归

先运行现有测试，建立不可退化基线：

```powershell
python -m pytest -q k230
```

记录：

- 通过/失败数。
- 单元测试耗时。
- `靶子图片/` 回归结果。
- 检测性能基线。

新流服务代码不得修改检测判定，若测试变化必须说明原因并单独审核。

### 2.2 View Processor 单元测试

每个 view 测试：

- 输入彩色帧、灰度帧、空帧和异常尺寸。
- 输出格式、尺寸、dtype 和可编码性。
- `binary_black`、`binary_red` 只包含预期值域。
- 黑色/红色 view 复用 `detect_with_artifacts` 产物；用 spy/mock 验证单帧不会重复调用检测预处理。
- `detect(frame)` 与 `detect_with_artifacts(frame).detection` 结果一致。
- `canonical_target` 在无四边形时返回 `available=false`，不抛出到主循环。
- 处理器异常产生稳定错误事件，不影响其他 view。

### 2.3 MultiFrameStore 单元测试

覆盖：

- 每个 view 独立版本递增。
- 同一源帧派生 view 的 `frame_id` 一致。
- 新帧覆盖旧帧，不形成无限队列。
- 慢消费者跳帧。
- 订阅者计数增减正确。
- 相同 view 多消费者复用编码结果。
- 最后一个订阅者离开后停止高成本 view 计算。
- 并发 update/read 无数据竞争和死锁。

### 2.4 K230 HTTP API 测试

覆盖：

- `/api/v1/health` 能区分 service、camera 和 frame freshness。
- `/api/v1/views` 返回注册表、可用性和原因。
- 单帧响应头包含 `X-Frame-Id`、时间戳和 view key。
- MJPEG multipart 格式可被浏览器和 Python 客户端解析。
- 旧 `/stream.mjpg`、`/snapshot.jpg`、`/stats.json` 保持兼容。
- 非法 view 返回 `INVALID_VIEW`。
- 无目标时 `canonical_target` 返回 `VIEW_UNAVAILABLE`，不是 500。
- BrokenPipe、ConnectionReset 后订阅者被释放。
- 3 秒无新帧时流结束并允许客户端重连。

### 2.5 Gateway 单元与集成测试

使用 Fake K230 Server 覆盖：

- ONLINE/DEGRADED/OFFLINE 状态转换。
- 单次超时、连续超时和恢复。
- 熔断开启、半开和关闭。
- 相同 view 的下游客户端共享一条上游流。
- 最后一个客户端断开后关闭上游流。
- Gateway 不修改 JPEG 字节，不重新编码。
- 状态缓存和离线快速响应。
- SQLite 事件、审计与关键帧事务一致性。
- 保留策略不会产生孤儿文件或孤儿记录。

### 2.6 Command 与 Agent 工具测试

覆盖：

- UI 与 Agent 调用相同 service，结果结构一致。
- `request_id` 幂等。
- `expected_layout_version` 冲突返回 409。
- 布局固定最多两列、1–2 卡片、view 合法、ID 唯一。
- `span=2` 正确表示整行。
- 布局写入只修改 Gateway，不调用 K230 配置写接口。
- 预览配置写入会调用 K230 并读回验证。
- 返回成功但读回不一致时 `verified=false`。
- 工具拒绝任意 URL、路径、shell 和未授权字段。
- L3 操作返回 `CONFIRMATION_REQUIRED`。

### 2.7 前端组件与 E2E

文案测试先于视觉测试：

- 每种连接、识别、空状态和错误状态都有 `COPY_SPEC.md` 对应文案。
- 按钮点击 100 ms 内出现处理中状态。
- 正常未识别与摄像头故障明确区分。

布局与交互：

- 默认两卡：第一排并排显示两个。
- 所有宽屏都不出现三列视频。
- 任意卡片可切换任意可用 view，其他卡片不变。
- 单卡可占满整行并恢复。
- 最多两卡限制有明确反馈。
- 重复 view 复用流。
- 关闭/暂停卡片释放订阅。
- 页面刷新后恢复 Gateway 保存的布局。
- K230 断线后 1 秒内显示旧帧时间，不把旧帧伪装成实时。
- K230 恢复后无需整页刷新。
- 键盘可操作，320 px 宽度核心信息可读。

## 3. 真实板端性能矩阵

### 3.1 基线

先测现有单路 annotated：

| 项目 | 记录 |
|---|---|
| 采集模式 | GC2093 自动协商 640×480；纯采集实测约 30 FPS |
| detect_size | 400 |
| 预览 view | annotated |
| 预览尺寸 | 实测 |
| JPEG 质量 | 78 |
| 板端 CPU | 平均/P95 |
| 板端 RSS | 初始/30 分钟后 |
| 检测 FPS | 平均/P5 |
| JPEG 字节 | 平均/P95 |
| capture→publish | 平均/P95 |

### 3.2 组合矩阵

至少测试：

| 场景 | 活动 views | 目标预览 |
|---|---|---|
| A | annotated | 10 FPS |
| B | raw + annotated | 10 + 10 FPS |
| C | binary_black + binary_red | 5 + 5 FPS |
| D | annotated + binary_black | 10 + 5 FPS |
| E | 两个客户端选择同一 annotated | 复用上游 |
| G | 一个快客户端 + 一个慢客户端 | 不积压 |

每个场景至少运行 10 分钟；默认组合运行 60 分钟。

### 3.3 参数矩阵

- 预览尺寸：480×270、640×360、960×540。
- JPEG 质量：60、70、80。
- raw/annotated FPS：5、10、15。
- 处理 view FPS：2、5、10。

不需要全笛卡尔积。先固定默认组合，对单变量测试，找到瓶颈后再细化。

## 4. 性能门槛

### 4.1 硬门槛

- 新观测系统不得让检测 FPS 相对单路基线下降超过 20%。
- 默认双卡下 K230 RSS 60 分钟无持续单向增长；结束值相对稳定段增量不超过 `max(10%, 32 MB)`。
- 慢客户端不得导致队列长度随时间增长。
- 客户端断开后 3 秒内订阅者计数归零或恢复到真实值。
- PC Gateway 不解码、不重编码 MJPEG。
- PC 断线不影响识别循环和 UART 输出。

### 4.2 目标门槛

在 640×360、raw 10 FPS、annotated 10 FPS、binary_black 5 FPS、单浏览器、ADB forward 下：

- capture→publish P95 ≤ 250 ms。
- Gateway receive→browser 额外延迟 P95 ≤ 100 ms。
- 页面状态更新延迟 ≤ 500 ms。
- 布局本地更新响应 ≤ 150 ms。
- 单帧 Agent 读取 P95 ≤ 500 ms。

如果硬件达不到目标门槛，先降低处理 view FPS 或预览尺寸，不降低检测主循环质量和控制安全性。

## 5. 带宽验证

每个 view 记录：

```text
average_jpeg_bytes
p95_jpeg_bytes
actual_fps
estimated_mbps
```

验证：

- 页面估算值与抓包/实际字节统计误差不超过 15%。
- 重复 view 不重复消耗 K230→Gateway 带宽。
- 关闭处理 view 后带宽和板端编码 CPU 明显下降。

## 6. 故障注入

至少执行：

1. 拔掉 USB/终止 ADB forward。
2. 关闭 SSH 隧道。
3. 停止板端 HTTP 服务。
4. 摄像头持续返回空帧。
5. 处理器主动抛异常。
6. JPEG 编码失败。
7. 浏览器快速开关四个卡片。
8. 两个浏览器同时打开相同/不同 views。
9. Agent 高频读取状态和单帧。
10. SQLite 只读或磁盘空间接近上限。
11. 关键帧部分保存失败。
12. Gateway 重启后恢复布局和索引。

每个故障验证：状态是否正确、用户文案是否明确、是否自动恢复、资源是否释放、是否有审计证据。

## 7. 安全测试

- Gateway/K230 默认不监听公网地址。
- 路径遍历：keyframe/view 参数不能读取数据目录外文件。
- SSRF：Agent 工具不能传入任意 URL。
- 命令注入：无 shell 字符串拼接能力。
- Token 不出现在日志、错误或前端 HTML。
- 上传、固件更新、PWM、电机和激光控制接口不存在。
- L3 配置必须人工确认。
- 审计日志参数需脱敏并限制长度。

## 8. 分阶段上线

### Gate 0：文档与契约

完成：

- `COPY_SPEC.md`
- View Registry Schema
- 状态/错误 Schema
- API 契约
- 性能基线表模板

未完成不得开始视觉 UI 精修。

### Gate 1：板端只读 views

完成 raw、annotated、一个处理 view、health/status/views、单元测试和旧接口兼容。

回滚：保留原 `FrameStreamer` 适配路径，可启动旧单路模式。

### Gate 2：Gateway 只读代理

完成状态缓存、单 view 代理、重复 view fan-out、断线恢复。此阶段不提供写 API。

### Gate 3：文案版低保真网页

只实现已审核文案、两列卡片、view 切换和状态反馈，不做最终视觉精修。

### Gate 4：Agent 只读工具

开放 status、views、frame、events、keyframes；验证限流和审计。

### Gate 5：低风险写能力

开放布局更新、关键帧、预览参数；全部读回验证。

### Gate 6：Claude 风格视觉精修

在信息架构和文案稳定后，加入暖白纸张感、细边框、留白和低饱和橙棕重点。不得改变能力边界。

### Gate 7：板端长稳与交付

完成 60 分钟默认组合、故障注入、ADB/SSH 双链路和回滚演练。

## 9. 回滚策略

- 板端保留 `--legacy-stream` 或等价开关，只启动旧 annotated 流。
- 新模块失败时不修改检测器与 UART 输出。
- Gateway 可只读启动，禁用所有写命令。
- 网页布局异常时恢复默认 raw + annotated。
- SQLite 损坏时备份文件、重建索引；不影响 K230 实时运行。
- 每个 Gate 单独提交，禁止把检测算法、流服务、Gateway 和最终 UI 混成一个不可回滚提交。

## 10. 交付证据

最终必须提供：

- 测试命令与完整结果摘要。
- 板端基线和默认组合性能表。
- ADB/SSH 链路验证记录。
- 60 分钟内存和 FPS 记录。
- 故障注入结果。
- UI 文案与 E2E 截图。
- Agent 工具调用与审计示例。
- 未验证项目清单。
