import importlib.util
import json
import sys
from pathlib import Path

import numpy as np


MODULE_PATH = Path(__file__).with_name("evaluate_images.py")
SPEC = importlib.util.spec_from_file_location("evaluate_images", MODULE_PATH)
MODULE = importlib.util.module_from_spec(SPEC)
sys.modules["evaluate_images"] = MODULE
SPEC.loader.exec_module(MODULE)


def test_unicode_image_path_round_trip(tmp_path):
    source = np.zeros((24, 32, 3), dtype=np.uint8)
    source[:, :, 1] = 173
    path = tmp_path / "靶子回归图.jpg"

    assert MODULE._write_image(path, source)
    decoded = MODULE._read_image(path)

    assert decoded is not None
    assert decoded.shape == source.shape
    assert float(decoded[:, :, 1].mean()) > 160


def test_red_debug_evidence_is_json_serializable():
    evidence = (True, 0.75, 4, 24, np.array([12.5, 30.25], dtype=np.float32))

    payload = MODULE._red_debug_payload(evidence)

    assert json.loads(json.dumps(payload))[-1] == [12.5, 30.25]


def test_json_report_supports_unicode_path(tmp_path):
    path = tmp_path / "靶标回归.json"
    payload = {"summary": {"images": 44, "hits": 44}}

    MODULE._write_json_report(path, payload)

    assert json.loads(path.read_text(encoding="utf-8")) == payload
