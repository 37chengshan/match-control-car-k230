# YOLO Model Weights

Place the trained model files here:

| File | Size | Source |
|------|------|--------|
| `best.kmodel` | 10.4 MB | K230 KPU inference (required) |
| `best.onnx` | 10.5 MB | Universal inference (optional) |
| `best.pt` | 5.4 MB | PyTorch training/testing (optional) |

## Expected SHA-256

```
best.kmodel: fc472b2d42fd8d0b355322f209b686970c2dce14105fd5a6a9f6635b23db692b
```

## Model Spec

- **Architecture**: YOLO11n (nano), 416×416 input
- **Classes**: `target_paper` (class 0, black frame), `target_center` (class 1, 40mm red ring)
- **Output**: `[1, 6, 3549]` float32 — rows 0-3 = cx,cy,w,h; rows 4-5 = class confidence (post-sigmoid)
- **PTQ**: disabled (every nncase 2.9 PTQ mode degraded YOLO confidence)
- **Preprocessing**: baked into kmodel (uint8 NCHW, mean=[0,0,0], std=[255,255,255])

## Usage

```bash
# Hybrid YOLO + OpenCV refinement (recommended)
python opencv_target_detect.py --yolo-model yolo-model/best.kmodel

# With custom thresholds
python opencv_target_detect.py \
  --yolo-model yolo-model/best.kmodel \
  --yolo-conf 0.10 \
  --yolo-iou 0.5

# Pure OpenCV (no YOLO, existing behavior)
python opencv_target_detect.py
```
