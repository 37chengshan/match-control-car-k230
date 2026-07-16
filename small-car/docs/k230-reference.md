# K230 庐山派官方文档资源索引

> 来源：`https://github.com/kendryte/k230_docs`（官方文档仓库）
> 在线文档：`https://developer.canaan-creative.com/k230/dev_guide/`

## 资源链接

| 资源 | 地址 |
|------|------|
| K230 SDK | https://github.com/kendryte/k230_sdk |
| K230 文档 | https://github.com/kendryte/k230_docs |
| 训练脚本 | https://github.com/kendryte/K230_training_scripts |
| SDK 下载 | https://kendryte-download.canaan-creative.com/k230/release/sdk/k230_sdk.tar.gz |
| 文档下载 | https://kendryte-download.canaan-creative.com/k230/release/docs/k230_docs.tar.gz |
| 开发者论坛 | https://developer.canaan-creative.com/ |
| CanMV 文档 | https://developer.canaan-creative.com/k230/canmv/ |

## K230 庐山派硬件

- SoC: K230-USIP（双核 RISC-V 64bit + KPU NPU 6TOPS）
- 内存: LPDDR3 512MB
- 摄像头: 2-lane MIPI CSI（OV5647 排线摄像头）
- 无板载屏幕（需通过 CanMV IDE 帧查看器 或 HDMI 外接）

## CanMV K230 关键 API

### 摄像头管道（必须用 PipeLine）

```python
from libs.PipeLine import PipeLine
# display_mode: "lcd"（庐山派即使无屏也用这个，IDE 帧查看器抓画面）
pl = PipeLine(rgb888p_size=[320, 240], display_mode="lcd")
pl.create()
img = pl.get_frame()   # 获取一帧 RGB888 图像
pl.show_image()        # 推到 IDE 帧查看器
```

### 图像处理（image 模块——关键）

```python
# 颜色阈值格式: (L_min, L_max, A_min, A_max, B_min, B_max)
# LAB 色彩空间，对光照变化比 RGB 更鲁棒

# 红色阈值（示例，需实测调参）
red_threshold = (0, 80, 20, 127, -128, -20)

# 找色块
blobs = img.find_blobs([red_threshold], pixels_threshold=100, area_threshold=100, merge=True)
for b in blobs:
    cx, cy = b.cx(), b.cy()    # 中心坐标
    w, h = b.w(), b.h()        # 宽高
    # 画框
    img.draw_rectangle(b.rect(), color=(255,0,0))
    img.draw_cross(b.cx(), b.cy(), color=(0,255,0))

# 找圆（Hough 变换）
circles = img.find_circles(threshold=3500, x_margin=10, y_margin=10, r_margin=10)
for c in circles:
    img.draw_circle(c.x(), c.y(), c.r(), color=(255,0,0))

# 找线段
lines = img.find_lines(threshold=1000, theta_margin=25, rho_margin=25)
for l in lines:
    img.draw_line(l.line(), color=(0,255,0))
```

### UART 通信

```python
from machine import UART
uart = UART(1, baudrate=115200, bits=8, parity=None, stop=1)
uart.write("X:{} Y:{} R:{}\n".format(cx, cy, r))
```

## 无屏调试方案（对照参考案例 xbhdcc_tools.py）

步骤：
1. K230 连电脑 USB → CanMV IDE 打开帧查看器
2. 或者用 `xbhdcc_tools.py` 推流到浏览器 `http://<K230_IP>:8080`

## 常见问题

| 问题 | 解决 |
|------|------|
| `init panel failed` | display_mode 必须是 `"lcd"`（不能是 "hdmi"） |
| `no module named 'sensor'` | K230 必须用 PipeLine，不能用 OpenMV 的 sensor API |
| 帧查看器无画面 | 确认 CanMV IDE 已连接 + `pl.show_image()` 在循环里 |
| 找不到 kmodel | 检查 `/sdcard/examples/kmodel/` 是否有对应文件 |
