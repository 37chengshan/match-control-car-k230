"""Compile a fixed-shape YOLO ONNX model into a K230 kmodel with nncase."""

from __future__ import annotations

import argparse
import hashlib
import json
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image


IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".bmp"}


def build_compile_settings(width: int, height: int) -> dict:
    return {
        "input_shape": [1, 3, height, width],
        "input_type": "uint8",
        "input_range": [0, 255],
        "mean": [0, 0, 0],
        "std": [255, 255, 255],
        "input_layout": "NCHW",
    }


def generate_calibration_data(dataset: Path, shape: list[int], count: int) -> list[list[np.ndarray]]:
    paths = sorted(
        path for path in Path(dataset).iterdir() if path.is_file() and path.suffix.lower() in IMAGE_EXTENSIONS
    )
    if len(paths) < count:
        raise ValueError(f"need {count} calibration images, found {len(paths)} in {dataset}")
    samples = []
    for path in paths[:count]:
        image = Image.open(path).convert("RGB").resize((shape[3], shape[2]), Image.Resampling.BILINEAR)
        tensor = np.transpose(np.asarray(image, dtype=np.uint8), (2, 0, 1))[None]
        # nncase expects samples -> model inputs -> tensor, not one stacked ndarray.
        samples.append([tensor])
    return samples


def simplify_onnx(model_path: Path, output_path: Path, input_shape: list[int]) -> None:
    import onnx
    import onnxsim

    model = onnx.load(str(model_path))
    initializer_names = {node.name for node in model.graph.initializer}
    inputs = [node for node in model.graph.input if node.name not in initializer_names]
    if len(inputs) != 1:
        raise ValueError(f"expected one model input, found {len(inputs)}")
    model = onnx.shape_inference.infer_shapes(model)
    simplified, valid = onnxsim.simplify(model, input_shapes={inputs[0].name: input_shape})
    if not valid:
        raise RuntimeError("onnxsim validation failed")
    onnx.save_model(simplified, str(output_path))


def _configure_ptq(nncase, compiler, option: str, samples: list[list[np.ndarray]]) -> None:
    methods = {
        "0": ("NoClip", "uint8", "uint8"),
        "1": ("NoClip", "uint8", "int16"),
        "2": ("NoClip", "int16", "uint8"),
        "3": ("Kld", "uint8", "uint8"),
        "4": ("Kld", "uint8", "int16"),
        "5": ("Kld", "int16", "uint8"),
    }
    method, activation_type, weight_type = methods[option]
    ptq = nncase.PTQTensorOptions()
    ptq.samples_count = len(samples)
    ptq.calibrate_method = method
    ptq.quant_type = activation_type
    ptq.w_quant_type = weight_type
    ptq.set_tensor_data(samples)
    compiler.use_ptq(ptq)


def compile_model(args: argparse.Namespace) -> dict:
    import nncase

    width = ((args.input_width + 31) // 32) * 32
    height = ((args.input_height + 31) // 32) * 32
    settings = build_compile_settings(width, height)
    with tempfile.TemporaryDirectory(prefix="k230-convert-") as temp_dir:
        simplified_path = Path(temp_dir) / "simplified.onnx"
        simplify_onnx(args.model, simplified_path, settings["input_shape"])

        options = nncase.CompileOptions()
        options.target = args.target
        options.preprocess = True
        options.swapRB = False
        options.input_shape = settings["input_shape"]
        options.input_type = settings["input_type"]
        options.input_range = settings["input_range"]
        options.mean = settings["mean"]
        options.std = settings["std"]
        options.input_layout = settings["input_layout"]

        compiler = nncase.Compiler(options)
        compiler.import_onnx(simplified_path.read_bytes(), nncase.ImportOptions())
        if args.ptq_option != "none":
            if args.dataset is None:
                raise ValueError("--dataset is required when PTQ is enabled")
            samples = generate_calibration_data(args.dataset, settings["input_shape"], args.samples)
            _configure_ptq(nncase, compiler, args.ptq_option, samples)
        compiler.compile()
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_bytes(compiler.gencode_tobytes())

    digest = hashlib.sha256(args.output.read_bytes()).hexdigest()
    report = {
        "model": str(args.model.resolve()),
        "output": str(args.output.resolve()),
        "target": args.target,
        "ptq_option": args.ptq_option,
        "calibration_samples": args.samples if args.ptq_option != "none" else 0,
        "compile_settings": settings,
        "bytes": args.output.stat().st_size,
        "sha256": digest,
    }
    report_path = args.output.with_suffix(".conversion.json")
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="Compile ONNX into a K230 kmodel using nncase.")
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--dataset", type=Path)
    parser.add_argument("--target", default="k230")
    parser.add_argument("--input-width", type=int, default=416)
    parser.add_argument("--input-height", type=int, default=416)
    parser.add_argument("--samples", type=int, default=10)
    parser.add_argument("--ptq-option", choices=["none", "0", "1", "2", "3", "4", "5"], default="none")
    args = parser.parse_args()
    print(json.dumps(compile_model(args), indent=2))


if __name__ == "__main__":
    main()
