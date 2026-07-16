# Findings

## 2026-07-15 Initial Audit

- Authoritative source contains 16 files; `附件_01.jpg` has the same byte size as
  `IMG_20260714_222608.jpg` and the handoff says at least one duplicate group exists.
  Exact hashes still need to be recorded.
- Existing `data/target_v1` contains many external shooting and archery images. It is
  out of scope and must not be referenced by the new YAML or manifests.
- New scripts created on 2026-07-15 include `generate_target_v2.py` plus tests. Their
  behavior has not yet been verified.
- Existing `runs/detect/target_v1_smoke2` is associated with the old external dataset
  and is not completion evidence for this task.
- Hardware: NVIDIA GeForce RTX 5060, 8 GiB VRAM.
- Default Python 3.12.10 has Ultralytics 8.3.180, OpenCV 4.13.0, and CPU-only
  PyTorch 2.12.1. A CUDA-capable local runtime has not yet been found.
- Exact SHA-256 confirms one duplicate: `附件_01.jpg` equals
  `IMG_20260714_222608.jpg` (`5ffed220...39635e9c`). The other 14 hashes seen so
  far are distinct, giving 15 unique originals if all files decode.
- `cv2.imread()` fails for all files under the Chinese source path on this Windows
  runtime. Dataset code must use `numpy.fromfile()` plus `cv2.imdecode()`.
- Visual review of the first four unique phone photos shows the same paper target
  in varied indoor backgrounds, warm/cool light, mild rotation, and mild perspective.
  The full black frame is visible and the innermost red ring is centered in it.
- Existing OpenCV detector provides black-frame quadrilateral and center estimates.
  It is a suitable initial-label source, but generated overlays still require visual review.
- Current `generate_target_v2.py` uses one canonical crop in every split and draws
  procedural backgrounds. This does not meet the source-group split requirement and
  would inflate held-out metrics, so it must be replaced or substantially redesigned.
- Existing unit tests pass (`5 passed`), but they only validate the inadequate old
  generator and basic label ranges; they do not prove provenance or leakage safety.
- Visual review of all 15 unique files found 13 clean target photos and two rendered
  detector screenshots (`附件_02.png`, `附件_03.png`) containing green boxes and colored
  crosshairs. The screenshots will be inventoried but excluded from model data to
  prevent overlay leakage.
- Clean photos include close, medium, and far targets; warm and cool indoor light;
  cluttered monitor/window/laundry backgrounds; rotations; and strong perspective.
- The user added 18 new filenames (34 files total; 33 unique hashes). After excluding
  two overlay screenshots and three photos whose black frame is cut by the image edge,
  28 complete clean originals remain.
- The revised split is 17 train / 4 validation / 4 test originals. Test deliberately
  holds out motion blur (`202354`), hard shadow/rotation (`202412`), far clutter
  (`202501`), and strong perspective (`附件_06`). Validation holds another far,
  landscape-shadow, 45-degree, and low-resolution perspective example.
- Incomplete-frame exclusions are `202431`, `202440`, `202444`, `202446`, `202448`,
  and `202452`; they remain in the inventory with reasons because class `target_paper`
  is defined as the complete frame.
- Official CUDA 12.8 wheel index offers PyTorch 2.11.0 + cu128 and torchvision
  0.26.0 + cu128. A local `.venv` is being created so system Python remains untouched.
- Final dataset has 110 images: 102 training images (17 originals plus five tracked
  derivatives per original), four untouched validation originals, and four untouched
  test originals. Every image has both classes, for 220 total boxes.
- CUDA runtime is proven usable on RTX 5060 with PyTorch 2.11.0+cu128. Ultralytics
  8.3.180, ONNX 1.22.0, and ONNX Runtime 1.27.0 are installed in `.venv`.
- Latest source state is 44 files / 43 unique groups. The 10 newest images are all usable;
  screen-display images cover moire/reflection, while two new physical-paper images are held out.
- User-supplied dimensions imply five red circles at 200/160/120/80/40 mm when 20 cm is
  interpreted as the outer circle. `target_center` is the 40 mm innermost ring.
- Final dataset has 155 images and 310 boxes with 24/5/6 original groups in train/val/test.
- Final deployable candidate is `runs/detect/local_target_v2_physical/weights/best.pt` plus ONNX.
- Low-threshold duplicates occur on two test images; requiring a paper-center containment pair
  removes the invalid candidates while preserving all six correct test detections.
- The local converter image is usable, but its bundled PTQ defaults are not reliable for this
  YOLO11 graph. PTQ outputs showed paper confidence around 0.12-0.15 and center confidence below
  0.002 on an image where ONNX produced 0.90/0.77.
- A non-PTQ `target=k230` build runs correctly in the K230 simulator. Across six held-out images,
  its outputs match ONNX to about 1e-5 mean absolute error with identical top candidate indices.
