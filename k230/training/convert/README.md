# ONNX to K230 kmodel conversion

The training scripts produce `best.pt` and `best.onnx`. K230 runs a `.kmodel`,
so convert the ONNX output before deploying to `/sdcard/best.kmodel`.

## Preferred Local Reference

This repo already references a local K230 conversion bundle:

```text
D:\work\参考文件-已实现案例\2025_10_k230运行yolov12\k230_model_converter.tar
```

Use that bundle only inside a trusted local K230 conversion environment. The final
model uses a fixed `416x416` input and the `local_target_v2.yaml` class order:

```text
0: target_paper
1: target_center
```

The converter must preserve ONNX opset 12 input `images` with shape
`[1, 3, 416, 416]` and output shape `[1, 6, 3549]`.

## Installed Local Environment

- Docker Desktop `4.82.0`, Linux engine `29.6.1`, WSL2 backend.
- Local image `k230_model_converter:2.0` loaded from the tar archive above.
- The image contains nncase and nncase-kpu `2.9.0`.

Load the image again only if Docker's image store is cleared:

```powershell
rtk docker load -i "D:\work\参考文件-已实现案例\2025_10_k230运行yolov12\k230_model_converter.tar"
```

## Expected Artifact Flow

```text
runs/detect/local_target_v2_physical/weights/best.pt
  -> export_onnx.py
runs/detect/local_target_v2_physical/weights/best.onnx
  -> k230_model_converter
best.kmodel
  -> /sdcard/best.kmodel
```

The project-local converter fixes two problems in the image's bundled script:

- YOLO preprocessing uses `input_range=[0,255]` and `std=[255,255,255]`.
- Calibration data stays a nested sample list instead of gaining an extra ndarray axis.

The final artifact deliberately disables PTQ. Every tested PTQ mode in nncase 2.9
severely reduced the YOLO11 detection confidence, while the non-PTQ K230 model matches
ONNX output. Rebuild it from the `vision-yolo` directory with:

```powershell
rtk docker run --rm --network none `
  -v "D:\work\MATCH\control-car\vision-yolo:/workspace" `
  -w /workspace k230_model_converter:2.0 `
  python3 convert/convert_k230.py `
  --model runs/detect/local_target_v2_physical/weights/best.onnx `
  --output runs/detect/local_target_v2_physical/weights/best.kmodel `
  --dataset convert/calibration_v2 `
  --target k230 --input-width 416 --input-height 416 --ptq-option none
```

Validate all six held-out images in the K230 simulator:

```powershell
rtk docker run --rm --network none `
  -e PATH=/home/user/.local/lib/python3.8/site-packages:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin `
  -e LD_LIBRARY_PATH=/home/user/.local/lib/python3.8/site-packages `
  -v "D:\work\MATCH\control-car\vision-yolo:/workspace" `
  -w /workspace k230_model_converter:2.0 `
  python3 convert/validate_kmodel.py `
  --onnx runs/detect/local_target_v2_physical/weights/best.onnx `
  --kmodel runs/detect/local_target_v2_physical/weights/best.kmodel `
  --images data/local_target_v2/images/test `
  --report runs/detect/local_target_v2_physical/weights/kmodel_validation.json
```

## Deployment Check

After copying `best.kmodel` to the TF card:

1. Update the K230 inference script for a `416x416` model input and the two-class output.
2. Run it with the K230 camera pointed at the real A4 target.
3. Accept a target only when the selected `target_paper` contains the selected
   `target_center`; start with confidence `0.10-0.15`.
4. Confirm the IDE frame viewer shows the black frame and the 40 mm innermost red ring.
5. Measure real FPS and memory use. The non-PTQ model prioritizes correctness and may
   be slower than a good quantized model.
6. Verify coordinate restoration before connecting steering.
