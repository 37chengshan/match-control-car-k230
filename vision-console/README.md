# K230 视觉控制台

这是已经可运行的本地视觉工作台：浏览器通过 PC Gateway 查看 K230 实时画面、识别状态、关键帧与审计事件；Agent 使用同一组 `/api/v1` 服务，不直接访问板端，也不具备 shell、固件更新、PWM 或电机控制权限。

## 当前真实链路

```text
GC2093 → K230 Debian/OpenCV :8081
                   │
          ADB forward / SSH -L
                   ▼
          PC 127.0.0.1:18081
                   │
          FastAPI Gateway :8090
             ├─ Browser UI
             ├─ Agent REST tools
             ├─ SQLite layout/events
             └─ keyframes/*.jpg
```

已验证硬件是立创开发板“庐山派 K230 CanMV 开发板”，主控 Kendryte K230、板载 GC2093、1 GB LPDDR4。当前 Debian 的可靠摄像头输出由旧 vvcam 自动协商为 640×480；不要调用 `cap.set(width/height/fps/buffer)`。

页面默认并排显示 `raw` 与 `annotated` 两个画面，最多保留两个活动画面；每张卡都可自由切换为板端提供的任意可用 view。

## 目录

```text
backend/                 Gateway、K230 兼容客户端、SQLite、SSE、MJPEG fan-out
frontend/                无构建链 HTML/CSS/JavaScript 控制台
tests/                   单元、集成、契约和 Playwright E2E
data/                    运行时数据库与关键帧（不保存连续视频）
CLAUDE_UI_GENERAL_GUIDE.md
PROJECT_UI_REFERENCE.md
```

实现按用户指定放在 `control-car/docs/vision-console`；没有在仓库另建重复顶层应用。

## 启动

### 1. 建立板端通道

ADB 直接转发：

```powershell
adb forward tcp:18081 tcp:8081
```

板端没有局域网 IP 时，也可先用 ADB 转发 SSH，再由 SSH 管理长驻进程：

```powershell
adb forward tcp:10022 tcp:22
ssh -p 10022 root@127.0.0.1
```

有可达 IP 时，使用纯 SSH 隧道：

```text
ssh -N -L 18081:127.0.0.1:8081 root@<K230-IP>
```

### 2. 启动 Gateway

```powershell
cd D:\work\MATCH\control-car\docs\vision-console
$env:K230_BASE_URL = "http://127.0.0.1:18081"
python -m backend
```

打开 <http://127.0.0.1:8090>。

可选环境变量：

| 变量 | 默认值 | 说明 |
|---|---|---|
| `K230_BASE_URL` | `http://127.0.0.1:18081` | 只接受本地隧道地址，防止 SSRF |
| `VISION_GATEWAY_HOST` | `127.0.0.1` | 默认不暴露到局域网 |
| `VISION_GATEWAY_PORT` | `8090` | Gateway 端口 |
| `VISION_DATA_DIR` | `data` | SQLite 与关键帧目录 |

## API

主要页面/Agent 共用接口：

| 方法 | 地址 | 用途 |
|---|---|---|
| GET | `/api/v1/status` | 连接、识别和三种 FPS |
| GET | `/api/v1/views` | view 注册表与不可用原因 |
| GET | `/api/v1/frames/{view}.jpg` | 最新单帧，不返回 Base64 |
| GET | `/api/v1/streams/{view}.mjpg` | MJPEG；同 view 复用一条上游 |
| GET | `/api/v1/layout` | 当前两列布局 |
| PUT | `/api/v1/layout` | 带版本号和 request_id 更新布局 |
| GET | `/api/v1/events` | 分页/游标事件 |
| GET | `/api/v1/events/stream` | SSE 新事件流 |
| GET/POST | `/api/v1/keyframes` | 列表/保存关键帧 |
| GET | `/api/v1/agent/tools` | Agent 工具注册表 |
| POST | `/api/v1/agent/tools/{name}` | 调用同一业务服务 |

板端新旧协议自动适配：优先尝试 `/api/v1/*`；旧固件回退到 `/stats.json`、`/snapshot.jpg`、`/stream.mjpg`。旧协议只有 `annotated`，其他 view 会明确显示“当前板端旧接口仅提供识别画面”，不会伪造空图。

## FPS 字段

三个字段不得混用：

- `capture_fps`：摄像头真实取帧率。
- `detect_fps`：算法实际完成识别的次数/秒。
- `preview_fps`：MJPEG 实际发布画面的帧率，视频卡只显示这个值。
- `fps`：板端旧接口兼容字段；Gateway 不把它冒充 `preview_fps`。

旧固件没有独立计数时，页面显示“旧版未提供”，不显示虚假的画面帧率。

## 测试

```powershell
python -m pytest -q
python -m coverage run -m pytest -q
python -m coverage report -m

$env:VISION_E2E = "1"
python -m pytest -q tests\test_e2e_browser.py
```

E2E 需要 8090 已启动。测试覆盖旧固件兼容、离线降级、JPEG/MJPEG 原字节代理、同 view fan-out、慢客户端丢帧、SSE cursor、布局乐观锁/幂等/审计、Agent 对等、关键帧路径安全、320px 响应式和暂停释放流。

## 安全边界

- Gateway 与 K230 通道默认只绑定 loopback。
- 不接受任意 URL、任意文件路径或 shell 参数。
- API 文本只用 `textContent` 渲染，防止事件/关键帧字段注入 HTML。
- 所有错误返回稳定错误码、建议动作和 `request_id`。
- 连续视频不落盘；只保存人工或 Agent 请求的关键帧。

## 当前能力边界

Gateway、页面和 Agent 接口已经能直接使用板端旧三接口。原计划中的 raw/二值/边缘/透视 view 只有在板端提供 versioned view API 后才会标记可用；为了保护当前已验证的 GC2093/vvcam 和识别帧率，控制台不会在 PC 端重复跑视觉算法或伪造处理图。

真实性能、板端回归和仍未验证项记录在 `progress.md`、`findings.md` 与 `PLAN_AUDIT.md`。
