# 本地靶纸 YOLO 训练与测试报告

## 结论

本轮只使用 `D:\work\MATCH\control-car\k230\靶子图片` 中的用户自有图片，完成了
两类 YOLO11n 模型的训练、保留测试、ONNX 导出和 K230 kmodel 转换。最终模型能在本轮 6 张未参与训练或
选模的测试原图上同时找到黑色靶框与最内红圈；由于测试集仍很小，应把它视为可上板联调的
候选模型，而不是已经覆盖全部赛场环境的最终模型。

源图后来被整理到 `D:\work\MATCH\control-car\k230\opencv\靶子图片`；44 个文件的
43 个唯一 SHA-256 与训练清单全部一致，数据内容没有变化。验证脚本会在清单记录的来源目录中
按文件名重新定位已移动的源图，并继续执行哈希校验。

## 靶纸规格与标注口径

- 纸张：A4，`210 x 297 mm`。
- 黑边宽度：`20 mm`。
- 结合照片和“每圈内缩 4 cm 直至中点”，将 `20 cm` 按最外红圈直径解释；红圈直径依次为
  `200 / 160 / 120 / 80 / 40 mm`，最后是中心点。
- `target_paper`：黑色矩形外框的最小外接矩形。
- `target_center`：直径 `40 mm` 的最内红圈区域，不把中心小点单独当作目标。
- 最内圈框由物理尺寸计算：横向 `40/210`、纵向 `40/297`，再随黑框四边形做透视映射。

如果“最小圈直径 20 cm”是字面要求而不是“最大圈直径 20 cm”，则当前圈数与照片不一致，
需要先确认图纸后重新标注。

## 源图清点

| 项目 | 数量 |
|---|---:|
| 源目录文件 | 44 |
| SHA-256 唯一原图组 | 43 |
| 可用完整原图 | 35 |
| 排除组 | 8 |
| 数据集样本 | 155 |
| 两类标注框 | 310 |

- 唯一完全重复：`附件_01.jpg` 与 `IMG_20260714_222608.jpg`。
- 排除检测叠加截图：`附件_02.png`、`附件_03.png`。
- 排除黑框不完整照片：`202431`、`202440`、`202444`、`202446`、`202448`、`202452`。
- 新增的 Mac/大显示屏照片被纳入；屏幕图补充摩尔纹、反光和色温变化。
- 所有样本的源路径、源 SHA-256、拆分、增强种子和框坐标均记录在
  `data/local_target_v2/manifest.json`。
- `附件_05.jpg` 的黑框沿用已人工复核的 v1 框，最内圈仍按本轮物理规格重新计算；其余原图
  使用当前 OpenCV 黑框检测器生成初标并通过总览复核。

## 拆分与增强

按唯一原图哈希分组，派生图跟随原图，禁止跨拆分泄漏：

| 拆分 | 原图 | 派生图 | 最终样本 |
|---|---:|---:|---:|
| train | 24 | 120 | 144 |
| val | 5 | 0 | 5 |
| test | 6 | 0 | 6 |

每张训练原图生成 5 张可追溯派生图，包含轻微旋转、透视、缩放、平移、亮度、白平衡、
模糊和噪声。验证与测试只使用原图。新增屏幕图主要进入训练，`210458` 作为屏幕验证图；
`210541` 和 `210555` 两张新增实体纸靶进入最终测试。

校验结果：标签范围、空标签、缺失/孤立标签、两类齐全、源文件哈希、外部来源、原图跨拆分
泄漏均通过。人工复核图为 `data/local_target_v2/review/contact_sheet.jpg`。

## 环境与命令

- Windows / Python 3.12.10
- RTX 5060 8 GiB
- PyTorch `2.11.0+cu128`
- Ultralytics `8.3.180`
- ONNX `1.22.0`，ONNX Runtime `1.27.0`
- Docker Desktop `4.82.0`，nncase / nncase-kpu `2.9.0`

核心命令（工作目录为 `control-car/vision-yolo`）：

```powershell
rtk .venv\Scripts\python.exe scripts\build_local_dataset.py
rtk .venv\Scripts\python.exe scripts\validate_dataset.py
rtk .venv\Scripts\python.exe scripts\train_target.py --weights runs\detect\local_target_v1\weights\best.pt --epochs 3 --name local_target_v2_smoke --workers 4
rtk .venv\Scripts\python.exe scripts\train_target.py --weights runs\detect\local_target_v1\weights\best.pt --epochs 120 --name local_target_v2 --workers 4
rtk .venv\Scripts\python.exe scripts\train_target.py --weights runs\detect\local_target_v2\weights\best.pt --epochs 40 --name local_target_v2_physical --workers 4
rtk .venv\Scripts\python.exe scripts\evaluate_local_model.py --weights runs\detect\local_target_v2_physical\weights\best.pt
rtk .venv\Scripts\python.exe scripts\export_onnx.py --weights runs\detect\local_target_v2_physical\weights\best.pt
rtk .venv\Scripts\python.exe scripts\evaluate_local_model.py --weights runs\detect\local_target_v2_physical\weights\best.onnx --device cpu
rtk docker load -i "D:\work\参考文件-已实现案例\2025_10_k230运行yolov12\k230_model_converter.tar"
# kmodel 的完整转换与验证命令见 convert/README.md
rtk .venv\Scripts\python.exe -m pytest tests -q
```

最终 40 轮物理规格校准在第 37 轮早停，历史最佳为第 2 轮。最终验证集综合结果为
`P=0.978, R=0.800, mAP50=0.908, mAP50-95=0.566`；分类别验证结果：

| 类别 | Precision | Recall | mAP50 | mAP50-95 |
|---|---:|---:|---:|---:|
| target_paper | 0.978 | 1.000 | 0.995 | 0.727 |
| target_center | 0.978 | 0.600 | 0.820 | 0.405 |

## 保留测试结果

PyTorch `best.pt`，6 张原图 / 12 个框：

| 类别 | Precision | Recall | mAP50 | mAP50-95 |
|---|---:|---:|---:|---:|
| target_paper | 0.894 | 1.000 | 0.995 | 0.677 |
| target_center | 0.742 | 1.000 | 0.879 | 0.392 |

ONNX CPU 复测：

| 类别 | Precision | Recall | mAP50 | mAP50-95 |
|---|---:|---:|---:|---:|
| target_paper | 0.884 | 1.000 | 0.995 | 0.707 |
| target_center | 0.740 | 1.000 | 0.879 | 0.386 |

ONNX 与 PyTorch 的主要检测能力一致，没有有意义的转换退化。详细报告位于：

- `runs/detect/local_target_v2_test/test_metrics_pt.json`
- `runs/detect/local_target_v2_test/test_metrics_onnx.json`
- `runs/detect/local_target_v2_test_filtered/contact_sheet.jpg`

## 失败行为与部署筛选

为了观察漏检，逐图预测使用了较低的 `conf=0.05`。在 `202501` 和较远的 `210555` 上出现
多个重叠 `target_center` 候选；其中 `210555` 的正确中心置信度约为 `0.18`。部署端建议：

1. 置信度先设为 `0.10-0.15`，不要直接提高到 `0.25`，否则远靶可能漏掉。
2. 只保留最高置信度靶心及包含该靶心的最高置信度靶纸。
3. 若不能组成“靶纸包含靶心”的完整配对，则整帧拒绝，不给小车输出目标。
4. YOLO 负责候选定位，最终中心点继续交给透视归一化和圆环几何方法精修。

几何筛选后的 6 张测试图均人工确认正确。小测试集的高指标不能代表陌生赛场、强逆光或更远
距离下也会保持同样水平。

## 模型产物

| 产物 | 大小 | SHA-256 |
|---|---:|---|
| `runs/detect/local_target_v2_physical/weights/best.pt` | 5,439,322 B | `42ec18328ddc2e6898915f71e53e86dcbd7c2c6e3b6349f7bc2f485009c231ca` |
| `runs/detect/local_target_v2_physical/weights/best.onnx` | 10,468,297 B | `f656f70d4d68a0a52c210f07a4180bc1ea18d91101bc9e93ed0a186d78901a55` |
| `runs/detect/local_target_v2_physical/weights/best.kmodel` | 10,392,752 B | `fc472b2d42fd8d0b355322f209b686970c2dce14105fd5a6a9f6635b23db692b` |

ONNX 已通过 checker 和 Runtime 推理：opset 12，固定输入 `[1,3,416,416]`，输出
`[1,6,3549]`。验证记录为 `weights/onnx_validation.json`。

Docker 已从本地 `k230_model_converter.tar` 导入 `k230_model_converter:2.0`，并使用镜像内
nncase 2.9.0 真实生成 K230 目标模型。最终版本关闭 PTQ：镜像脚本的 PTQ 版本虽然能编译，
但多种 uint8/int16 组合在模拟器中都会严重压低 YOLO11 置信度，因此没有采用。

最终非 PTQ kmodel 已在 K230 模拟器上运行全部 6 张保留测试图：输入 `[1,3,416,416]`、输出
`[1,6,3549]`，所有输出有限，两类最高候选索引逐图与 ONNX 完全相同；最坏平均绝对误差
小于 `1.34e-5`，最大绝对误差小于 `5.80e-4`。转换与验证记录分别为：

- `weights/best.conversion.json`
- `weights/kmodel_validation.json`

该 kmodel 已适合进入真机联调，但非 PTQ 模型可能更慢，仍必须在 K230 上实测帧率、内存和
坐标还原，再决定是否继续做量化感知训练或升级 nncase 后重试 PTQ。

## 下一轮补拍

- 真实 K230 摄像头原生帧，而不只是手机照片。
- 2-5 米分档距离，尤其比 `210555` 更远的目标。
- 其他房间、赛场墙面、窗边日光、强逆光和冷暖混合光。
- 左右大侧视、上下俯仰、旋转、运动模糊和部分遮挡。
- 无靶纸的复杂背景负样本，用于进一步压低红色物体误报。
