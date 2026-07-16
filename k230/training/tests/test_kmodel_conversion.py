import sys
from pathlib import Path

import numpy as np
from PIL import Image


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "convert"))

from convert_k230 import build_compile_settings, generate_calibration_data  # noqa: E402
from validate_kmodel import compare_outputs  # noqa: E402


def test_k230_preprocess_matches_yolo_uint8_input():
    settings = build_compile_settings(width=416, height=416)

    assert settings == {
        "input_shape": [1, 3, 416, 416],
        "input_type": "uint8",
        "input_range": [0, 255],
        "mean": [0, 0, 0],
        "std": [255, 255, 255],
        "input_layout": "NCHW",
    }


def test_calibration_data_is_a_sample_list_not_an_extra_ndarray(tmp_path):
    for index in range(2):
        pixels = np.full((20, 30, 3), 40 + index, dtype=np.uint8)
        Image.fromarray(pixels).save(tmp_path / f"sample_{index}.jpg")

    samples = generate_calibration_data(tmp_path, [1, 3, 32, 32], count=2)

    assert isinstance(samples, list)
    assert len(samples) == 2
    assert len(samples[0]) == 1
    assert samples[0][0].shape == (1, 3, 32, 32)
    assert samples[0][0].dtype == np.uint8


def test_output_comparison_tracks_top_candidate_and_numeric_error():
    onnx_output = np.zeros((1, 6, 4), dtype=np.float32)
    kmodel_output = np.zeros((1, 6, 4), dtype=np.float32)
    onnx_output[0, :4, 2] = [10, 20, 30, 40]
    kmodel_output[0, :4, 2] = [10.01, 20, 30, 40]
    onnx_output[0, 4, 2] = kmodel_output[0, 4, 2] = 0.9
    onnx_output[0, 5, 1] = kmodel_output[0, 5, 1] = 0.8

    result = compare_outputs(onnx_output, kmodel_output, class_count=2)

    assert result["all_finite"] is True
    assert result["top_candidates"][0]["index_match"] is True
    assert result["top_candidates"][1]["index_match"] is True
    assert result["max_abs_error"] < 0.011
