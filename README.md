# MATCH：K230 视觉、小车训练与视觉控制台

这个仓库整理了电赛自动寻迹小车与二维云台项目的完整开发资料：K230 端视觉代码、YOLO 训练与转换代码及数据、PC 端视觉控制台、小车平台资料，以及对应的 E 题题目原文。

## 目录

```text
k230/
├── canmv/                 # CanMV / MicroPython 运行代码
├── opencv/                # K230 Debian/OpenCV 运行代码与回归测试
├── yolo-model/            # K230 侧使用的模型
└── training/              # YOLO 训练、转换、数据、实验模型

vision-console/            # PC 端视觉控制台
small-car/                 # MSPM0G3507 小车平台的硬件、文档和展示页
problem/                   # 小车与云台题目原文
```

## 大文件

训练图片、标注数组和 YOLO 模型使用 Git LFS 保存。克隆后执行：

```powershell
git lfs install
git lfs pull
```

## 常用入口

- K230 运行说明：`k230/README.md`
- 小车平台说明：`small-car/README.md`
- 视觉控制台说明：`vision-console/README.md`
- 题目原文：`problem/简易自行瞄准装置_E题.md`

## 约定

K230 负责视觉识别和结果输出，MSPM0G3507 负责小车运动控制与云台控制。K230 代码应以目标板实际固件、摄像头和接口配置为准；仓库中的硬件经验不能替代上电前的引脚和电压核对。
