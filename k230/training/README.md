# YOLO target training workspace

This workspace trains the target detector used by the K230 aiming module.

## Goal

Use YOLO to find the A4 target paper and the target-center region, then let
K230-side geometry refine the final center point before sending:

```text
VISION,MODE=YOLO,OK=1,ID=TARGET,CX=130,CY=76,W=42,H=30,CONF=88,FPS=18
```

MSPM0 still owns the gimbal and car control. K230 only reports vision results.

## Dataset Layout

```text
data/target_v1/
  images/train/
  images/val/
  images/test/
  labels/train/
  labels/val/
  labels/test/
```

YOLO label format is one line per box:

```text
class_id x_center y_center width height
```

All coordinates are normalized to `0.0~1.0`.

Classes:

| id | name | Labeling rule |
|---:|---|---|
| 0 | target_paper | Whole A4 paper or the black tape outer rectangle. |
| 1 | target_center | Center red target region; for v1 include the visible 2 cm inner ring area instead of only the tiny red dot. |

First dataset target: 400 to 800 images, split roughly 70/20/10 into train,
val, and test.

## Workflow

1. Put images and labels under `data/target_v1/`.
2. Validate labels:

   ```powershell
   python .\control-car\vision-yolo\scripts\validate_dataset.py
   ```

3. Smoke train with a small subset first:

   ```powershell
   python .\control-car\vision-yolo\scripts\train_target.py --epochs 1 --batch 4 --workers 0
   ```

4. Full train:

   ```powershell
   python .\control-car\vision-yolo\scripts\train_target.py
   ```

5. Export ONNX:

   ```powershell
   python .\control-car\vision-yolo\scripts\export_onnx.py --weights runs\detect\target_v1\weights\best.pt
   ```

6. Convert ONNX to `best.kmodel` using `convert/README.md`, then copy the
   model to K230 as `/sdcard/best.kmodel`.

## Acceptance

- `target_paper` mAP50 should reach at least `0.90`.
- `target_center` mAP50 should reach at least `0.75`.
- K230 should output at least 10 `VISION,MODE=YOLO` frames per second in the
  real aiming scene.
