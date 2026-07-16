# Progress

## 2026-07-15

- Read `YOLO_SUBAGENT_PROMPT.md` and derived the explicit acceptance evidence.
- Confirmed worktree is dirty outside this task and established a strict write boundary.
- Listed the 16 authoritative source files and confirmed RTX 5060 availability.
- Found old external `target_v1` data and excluded it from the planned workflow.
- Found candidate local-dataset generation scripts and tests for detailed review.
- Found that the default PyTorch build is CPU-only; runtime audit is in progress.
- Verified one exact duplicate by SHA-256, leaving 15 expected unique originals.
- Visually reviewed the first four unique originals and selected OpenCV-assisted
  initial labeling with human overlay review.
- Ran the current tests: `5 passed in 0.48s`; coverage does not yet include the new
  provenance and group-leakage requirements.
- Completed visual review of every unique source and identified two overlay screenshots
  for exclusion, leaving 13 clean originals.
- Created `.venv` under `vision-yolo` and started installing official CUDA 12.8 wheels.
- Re-audited the source directory after the user added images: 34 files, 33 unique.
- Visually reviewed all newly added photos and revised the final source split to
  17/4/4 with eight explicit exclusions beyond the exact duplicate.
- Installed and verified the GPU runtime: PyTorch 2.11.0+cu128 sees RTX 5060 and
  completed a CUDA matrix multiplication.
- Built `data/local_target_v1`: 33 unique source groups inventoried, 25 usable
  originals, 110 samples total (102 train / 4 val / 4 test), and 220 labels.
- Generated and visually checked `review/contact_sheet.jpg`; paper and center boxes
  align with the target on all 25 included originals.
- Dataset validator passed provenance, source-hash, split-leakage, label-range,
  class-set, missing-label, and orphan-label checks.
- New and existing unit tests pass: `8 passed in 3.95s`.
- Smoke training completed for 3 epochs on CUDA. Validation mAP50 was 0.995 for
  `target_paper` but only 0.002 for `target_center`, confirming that formal training
  is required and that smoke metrics are not deployment evidence.
- Re-audited after the latest additions: 44 source files, 43 unique hashes, 35 usable originals.
- Built physical-spec `local_target_v2`: 144 train / 5 val / 6 test samples, 310 boxes total.
- Recorded A4 210 x 297 mm, 20 mm black border, and red diameters 200/160/120/80/40 mm.
- Formal 120-epoch transfer training completed, followed by physical-spec calibration; the latter
  stopped at epoch 37 and selected epoch 2.
- Final PT test: paper mAP50 0.995 / mAP50-95 0.677; center 0.879 / 0.392, both recalls 1.0.
- Geometry-filtered predictions are visually correct on all six held-out test images.
- Exported opset-12 ONNX at fixed 416 input; checker, Runtime inference, and ONNX test passed.
- Wrote `LOCAL_DATA_REPORT.md` and updated K230 conversion instructions; no kmodel was claimed.
- Confirmed Docker Desktop 4.82.0 was already installed and loaded the local
  `k230_model_converter:2.0` image containing nncase 2.9.0.
- Found that the bundled PTQ script produced invalid low-confidence YOLO11 outputs across
  uint8 and int16 variants; preserved none of those experimental artifacts.
- Added reproducible `convert_k230.py` and `validate_kmodel.py` tools.
- Generated a non-PTQ K230 `best.kmodel` and validated it against ONNX on all six held-out
  images; every class top-candidate index matched and numeric error stayed below tolerance.
- Revalidated the relocated source directory under `k230/opencv/靶子图片`: all 43 unique
  source hashes match the manifest, with no missing or extra content.
- Final verification passed: dataset provenance/labels are valid, all 19 tests pass, and
  Python compilation succeeds for `scripts`, `tests`, and `convert`.
