"""Compare K230 simulator output against ONNX Runtime on real images."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
from PIL import Image


IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".bmp"}


def compare_outputs(onnx_output: np.ndarray, kmodel_output: np.ndarray, class_count: int) -> dict:
    if onnx_output.shape != kmodel_output.shape:
        raise ValueError(f"output shape mismatch: {onnx_output.shape} != {kmodel_output.shape}")
    difference = np.abs(onnx_output - kmodel_output)
    candidates = []
    for class_id in range(class_count):
        channel = 4 + class_id
        onnx_index = int(onnx_output[0, channel].argmax())
        kmodel_index = int(kmodel_output[0, channel].argmax())
        candidates.append(
            {
                "class_id": class_id,
                "onnx_index": onnx_index,
                "kmodel_index": kmodel_index,
                "index_match": onnx_index == kmodel_index,
                "onnx_confidence": float(onnx_output[0, channel, onnx_index]),
                "kmodel_confidence": float(kmodel_output[0, channel, kmodel_index]),
                "confidence_abs_error": float(
                    abs(onnx_output[0, channel, onnx_index] - kmodel_output[0, channel, kmodel_index])
                ),
            }
        )
    return {
        "shape": list(onnx_output.shape),
        "all_finite": bool(np.isfinite(kmodel_output).all()),
        "mean_abs_error": float(difference.mean()),
        "max_abs_error": float(difference.max()),
        "top_candidates": candidates,
    }


def prepare_image(path: Path, width: int, height: int) -> np.ndarray:
    image = Image.open(path).convert("RGB").resize((width, height), Image.Resampling.BILINEAR)
    return np.transpose(np.asarray(image, dtype=np.uint8), (2, 0, 1))[None]


def validate(args: argparse.Namespace) -> dict:
    import nncase
    import onnxruntime as ort

    paths = sorted(
        path for path in args.images.iterdir() if path.is_file() and path.suffix.lower() in IMAGE_EXTENSIONS
    )
    if args.limit:
        paths = paths[: args.limit]
    if not paths:
        raise ValueError(f"no validation images in {args.images}")

    session = ort.InferenceSession(str(args.onnx))
    input_name = session.get_inputs()[0].name
    simulator = nncase.Simulator()
    simulator.load_model(args.kmodel.read_bytes())
    results = []
    for path in paths:
        uint8_input = prepare_image(path, args.input_width, args.input_height)
        onnx_output = session.run(None, {input_name: uint8_input.astype(np.float32) / 255.0})[0]
        simulator.set_input_tensor(0, nncase.RuntimeTensor.from_numpy(uint8_input))
        simulator.run()
        kmodel_output = simulator.get_output_tensor(0).to_numpy()
        results.append({"image": path.name, **compare_outputs(onnx_output, kmodel_output, args.class_count)})

    passed = all(
        item["all_finite"]
        and item["mean_abs_error"] <= args.max_mean_error
        and all(candidate["index_match"] for candidate in item["top_candidates"])
        for item in results
    )
    report = {
        "onnx": str(args.onnx.resolve()),
        "kmodel": str(args.kmodel.resolve()),
        "input_shape": list(simulator.get_input_shape(0)),
        "output_shape": list(simulator.get_output_shape(0)),
        "images": len(results),
        "max_mean_error_allowed": args.max_mean_error,
        "passed": passed,
        "results": results,
    }
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, indent=2), encoding="utf-8")
    if not passed:
        raise RuntimeError("kmodel validation did not meet the configured tolerance")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="Validate a kmodel against its ONNX source.")
    parser.add_argument("--onnx", type=Path, required=True)
    parser.add_argument("--kmodel", type=Path, required=True)
    parser.add_argument("--images", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--input-width", type=int, default=416)
    parser.add_argument("--input-height", type=int, default=416)
    parser.add_argument("--class-count", type=int, default=2)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--max-mean-error", type=float, default=0.001)
    args = parser.parse_args()
    print(json.dumps(validate(args), indent=2))


if __name__ == "__main__":
    main()
