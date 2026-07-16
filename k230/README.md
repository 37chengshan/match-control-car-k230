# 庐山派 K230 视觉使用说明

## 当前运行方式

当前连接的板子运行的是 **k230_linux Debian**（Python 3.13、OpenCV 4.10）。
因此 Debian/OpenCV 主程序是 `opencv/opencv_target_detect.py`；原来的
`canmv/target_detect.py` 保留为 CanMV/MicroPython 版本，切回 CanMV 固件时仍可使用。

## 目录速览

```text
k230/
├── README.md                 # 总入口、运行说明
├── progress.md               # 当前进度
├── findings.md               # 实测结论与注意事项
├── task_plan.md              # 任务记录
├── yolo-model/               # YOLO 模型文件（当前为 yolo11n.pt）
├── opencv/                   # K230 Debian/OpenCV 程序、测试、样本和回归结果
└── canmv/                    # CanMV/MicroPython 程序和测试
```

平时只需按当前系统进入对应目录：Debian 系统使用 `opencv/`，CanMV 固件使用
`canmv/`；YOLO 模型统一从 `yolo-model/` 取用。

硬件：立创庐山派 K230、当前实机识别为 **GC2093**、TF 卡。板上
`/dev/video1` 到 `/dev/video4` 是 vvcam capture 节点；不要自动扫描所有
`/dev/video*`，优先固定使用已经确认的 `/dev/video1`。

当前 `/proc/vsi/isp_subdev0` 已确认使用：

```text
sensor: gc2093
xml: /etc/vvcam/gc2093-1920x1080.xml
```

`vvcam_scene.c` 只用于确认实际传感器后做一次场景切换，不要按旧文档盲目切到
OV5647。错误场景会产生 I²C 121 或让 ISP 无帧。

## 上传和运行

```powershell
adb devices
adb push .\control-car\k230\opencv\opencv_target_detect.py /root/
adb shell python3 /root/opencv_target_detect.py --source 1 --no-window --jsonl
```

常用参数：

```text
--source 1       K230 官方 OpenCV 摄像头索引；也可填写视频文件路径
--width/--height/--fps  默认 0，不调用 cap.set，保持旧 vvcam 自动模式
--detect-size 400  识别小图边长，320 更快，480 对远距离更友好
--detect-every 2  默认隔帧检测；中间帧保持稳定坐标
--full-scan-every 12  ROI 锁定后每 12 帧强制全图重获
--roi-padding 0.35  锁定框四周的 ROI 余量
--port 8081      网页服务端口
--no-window      无本地桌面时使用
--jsonl          每帧输出一行结构化 JSON
```

## 画面查看和 Agent 接口

程序只保留最新一帧，慢客户端不会把旧帧堆在内存里。启动后提供：

| 地址 | 作用 |
|---|---|
| `/` | 浏览器实时标注画面和状态 |
| `/stream.mjpg` | MJPEG 视频流 |
| `/snapshot.jpg` | 最新单帧 |
| `/stats.json` | 最新检测 JSON |

ADB 转发（当前最方便，不需要 K230 连 Wi-Fi）：

```powershell
adb forward tcp:8081 tcp:8081
# 浏览器访问 http://127.0.0.1:8081
```

如果 K230 已连 Wi-Fi，也可使用 SSH 隧道：

```bash
ssh -L 8081:127.0.0.1:8081 root@<K230-IP>
```

`/stats.json` 至少包含 `ok`、`frame_ok`、`center_source`、`evidence_source`、
`cx/cy`、`error_x/error_y`、`confidence`、`red_bands`、`red_sectors`、
`locked`、`scan_mode` 和 `fps`，可以直接被脚本或 Agent 读取。

- `ok=true, frame_ok=true`：靶心和完整黑框都有效；
- `ok=true, frame_ok=false`：圆环中心有效，但黑框被裁切，`x/y/w/h` 为 `null`；
- `scan_mode=full/roi/hold`：全图重获、锁定 ROI 或隔帧保持。

## 识别算法

OpenCV 版沿用了 CanMV 版的判定思路，但把高成本操作限制在 400×400 左右的小图
和黑框内部：

1. 灰度低值掩膜和轻度形态学操作，找黑色外框候选四边形；
2. 四点透视变换，把外框拉到统一坐标，适应轻微侧视；
3. HSV 红色掩膜按多角度、多半径采样，统计红环半径带和角度覆盖率；采样
   坐标在初始化时预计算，避免每帧 Python 循环；
4. 低饱和时使用透视小图的灰度圆环边缘后备，至少覆盖 24/32 个方向；
5. 黑框裁切时用多个同心椭圆估计靶心，并明确输出 `frame_ok=false`；
6. 两帧确认、短时丢帧保持、跳变抑制、锁定 ROI 和周期全图重获。

物理先验按当前规格保存于 `DetectorConfig`：A4 210×297 mm、黑边 20 mm、
红圈直径暂按 200/160/120/80/40 mm 理解。算法仍保留透视和打印误差容忍，
不会因毫米级偏差直接拒绝。

`cx/cy` 是原图坐标；`error_x/error_y` 是相对画面中心的像素误差，可直接送给
云台控制器。

## 云台 PWM 接口

`opencv/opencv_target_detect.py` 内置 `PwmGimbal`，默认是安全空操作，不会触碰硬件。
确认 K230 的 PWM 通道和引脚后，在主循环中传入对应的 Linux sysfs duty 文件：

```python
gimbal = PwmGimbal(
    pan_path=Path("/sys/class/pwm/pwmchipX/pwm0/duty_cycle"),
    tilt_path=Path("/sys/class/pwm/pwmchipY/pwm0/duty_cycle"),
    pan_center_ns=1_500_000,
    tilt_center_ns=1_500_000,
    gain_ns_per_pixel=800,
)
```

默认周期为 20 ms，舵机脉宽限制在 0.5–2.5 ms，中心 1.5 ms。代码仅完成
逻辑与文件写入测试；实际 PWM 芯片、导出通道、周期、方向、机械限位尚未上电验证。

无需改源码也可传路径：

```bash
python3 /root/opencv_target_detect.py --source 1 --no-window \
  --pan-duty-path /sys/class/pwm/pwmchipX/pwm0/duty_cycle \
  --tilt-duty-path /sys/class/pwm/pwmchipY/pwm0/duty_cycle
```

如果云台实际由 MSPM0 产生 PWM，建议 K230 只发送误差和置信度，由 MSPM0 做
死区、限速、软限位和丢帧保护；这样不会让图像线程直接控制电机。

## 文件说明

| 文件 | 作用 |
|---|---|
| `canmv/target_detect.py` | CanMV/MicroPython 版本，使用 `cv_lite` 和双通道传感器 |
| `opencv/opencv_target_detect.py` | Debian/OpenCV 版本，含识别、跟踪、MJPEG/JSON 和 PWM 适配器 |
| `opencv/camera_probe.py` | 自动模式热身并保存一张真实摄像头帧 |
| `opencv/evaluate_images.py` | 自有图片批量回归、调试图和 JSON 报告 |
| `opencv/benchmark_roi.py` | 板端全图与锁定 ROI 耗时对比 |
| `opencv/vvcam_scene.c` | K230 vvcam sensor scene 初始化辅助程序 |
| `canmv/test_target_detect.py` | CanMV 算法单元测试 |
| `opencv/test_opencv_target_detect.py` | OpenCV 正视、透视、跟踪和接口测试 |
| `yolo-model/yolo11n.pt` | YOLO 基础模型文件 |

## 测试

在电脑上运行：

```powershell
python -m pytest -q control-car\k230\opencv control-car\k230\canmv
```

当前共有 38 项测试，覆盖正视、透视、约 45° 旋转、低饱和、中文路径、裁切
圆环中心、ROI、网页接口、物理规格和舵机脉宽。

只使用 `opencv/靶子图片/` 内的自有照片生成回归报告：

```powershell
py -3.12 .\control-car\k230\opencv\evaluate_images.py `
  .\control-car\k230\opencv\靶子图片 --detect-size 400 --input-max-size 1920 `
  --report .\control-car\k230\opencv\photo_regression.json
```

2026-07-15 实测：桌面 44/44；K230 Debian/OpenCV 4.10 分块回归 44/44，
完整检测平均 85.16 ms（约 11.74 FPS）。真实 640×480 采集 + 检测 + 标注 +
MJPEG 编码的无靶场景稳定约 13.8–14.0 FPS，ISP 保持运行。640×480 自有靶图
重复视频上，每帧检测为 7.50 FPS，默认隔帧检测为 18.72 FPS，输出坐标一致且
`locked=true`。ROI 单独基准约 0.90–1.05×，当前主要加速来自隔帧检测。

## 常见问题

**ADB 识别不到设备？** 确认 Type-C 线支持数据传输，并重新执行 `adb devices`。

**Wi-Fi 连不上？** 当前板子优先用 ADB；联网时确认使用 2.4GHz 热点。

**为什么不覆盖 `canmv/target_detect.py`？** 它是当前 CanMV 固件可运行的基线，直接覆盖
会破坏 MicroPython 方案。两套脚本共存，方便在 Debian/OpenCV 和 CanMV 之间切换。

**摄像头打开但一直没有帧？** 这版旧 vvcam 后端必须自动协商。不要默认调用
`cap.set(1920×1080/FPS/buffer)`；它可能让 `isp_media_server_debian` signal 11。
先运行 `python3 /root/camera_probe.py --warmup-frames 12`。若 ISP 进程已消失且
内核流状态卡住，重启当前 Debian 卡后再试，不代表摄像头硬件损坏。
