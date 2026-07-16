# Local Target YOLO Training Plan

## Goal

Train and test a lightweight two-class YOLO model using only images traceable to
`D:\work\MATCH\control-car\k230\靶子图片`, then export ONNX and document all evidence.

## Phases

- [x] Phase 1: Audit source images, existing scripts, artifacts, and local runtime.
- [x] Phase 2: Build `local_target_v1`, review labels, and pass provenance/leakage validation.
- [x] Phase 3: Run smoke training, formal training, physical-spec fine-tuning, and held-out evaluation.
- [x] Phase 4: Export and validate ONNX; generate per-image prediction artifacts.
- [x] Phase 5: Complete `LOCAL_DATA_REPORT.md` and requirement-by-requirement audit.

## Constraints

- Modify only `control-car/vision-yolo`.
- Read but never modify `control-car/k230`.
- Do not use any external target image, including existing `target_v1` content.
- Split by unique original source; derivatives must follow their original split.
- Do not commit, push, or install untrusted conversion tools.

## Errors Encountered

| Error | Attempt | Resolution |
|---|---:|---|
| `rtk ls` cannot resolve Unix `ls` on Windows | 1 | Use `rtk powershell ...` or `rtk rg` for subsequent inspection. |
| PowerShell `$_.Name` expanded away in nested quoting | 1 | Avoid nested interpolation or escape `$` in any retry. |
| Default PyTorch is CPU-only despite RTX 5060 | 1 | Audit for an existing CUDA environment before choosing training runtime. |
| `cv2.imread` cannot decode source files beneath a Chinese path | 1 | Use `numpy.fromfile` + `cv2.imdecode` in the new data pipeline. |
| One-line image metadata probe referenced a comprehension-local variable | 1 | Rewrote the probe without relying on leaked comprehension scope. |
| First full build stopped on rotated `202437` | 1 | Reject border-touching false candidates and add a red-supported rotated-rectangle fallback. |
| First cleanup command lost nested PowerShell quotes | 1 | Used a literal-only PowerShell command with resolved-path containment checks. |
| RAM cache warned that training may be nondeterministic | 1 | Changed formal training to `cache="disk"`. |
