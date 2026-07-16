import argparse
import json
from pathlib import Path

import numpy as np
import onnx
import onnxruntime as ort
import torch


WORKSPACE = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description="Export trained target YOLO weights to ONNX.")
    parser.add_argument(
        "--weights",
        default=WORKSPACE / "runs" / "detect" / "local_target_v2" / "weights" / "best.pt",
        type=Path,
    )
    parser.add_argument("--imgsz", default=416, type=int)
    parser.add_argument("--opset", default=12, type=int)
    parser.add_argument("--simplify", action="store_true")
    args = parser.parse_args()

    if not args.weights.exists():
        raise SystemExit("Missing weights: %s" % args.weights)

    try:
        from ultralytics import YOLO
    except ImportError as exc:
        raise SystemExit("Install ultralytics before exporting: pip install ultralytics") from exc

    model = YOLO(str(args.weights))
    original_torch_export = torch.onnx.export

    def legacy_torch_export(*export_args, **export_kwargs):
        export_kwargs["dynamo"] = False
        return original_torch_export(*export_args, **export_kwargs)

    torch.onnx.export = legacy_torch_export
    try:
        exported = Path(
            model.export(
                format="onnx",
                imgsz=args.imgsz,
                opset=args.opset,
                simplify=args.simplify,
                dynamic=False,
                batch=1,
            )
        )
    finally:
        torch.onnx.export = original_torch_export
    onnx_model = onnx.load(str(exported))
    onnx.checker.check_model(onnx_model)
    actual_opsets = {item.domain or "ai.onnx": int(item.version) for item in onnx_model.opset_import}
    if actual_opsets.get("ai.onnx") != args.opset:
        raise RuntimeError(f"requested opset {args.opset}, exported {actual_opsets}")
    session = ort.InferenceSession(str(exported), providers=["CPUExecutionProvider"])
    input_meta = session.get_inputs()[0]
    outputs = session.run(None, {input_meta.name: np.zeros((1, 3, args.imgsz, args.imgsz), np.float32)})
    report = {
        "onnx": str(exported.resolve()),
        "bytes": exported.stat().st_size,
        "requested_opset": args.opset,
        "actual_opsets": actual_opsets,
        "legacy_torch_exporter": True,
        "input_name": input_meta.name,
        "input_shape": list(input_meta.shape),
        "input_type": input_meta.type,
        "output_shapes": [list(output.shape) for output in outputs],
        "onnx_checker": "passed",
        "onnxruntime_inference": "passed",
    }
    report_path = exported.with_name("onnx_validation.json")
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
