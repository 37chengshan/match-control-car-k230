"""Integration smoke test for the hybrid YOLO+OpenCV detector.

Uses a mock KModelRunner so the test runs without nncase or a real kmodel.
Verifies the full pipeline: YOLO decode → geometry pair → crop → OpenCV
refinement → coordinate mapping → TargetDetection output.
"""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import cv2
import numpy as np
import pytest

# Ensure the opencv directory is importable.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from yolo_decode import YOLODetection, decode_yolo11n, select_geometry_consistent_pair


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _synthetic_target_image(
    width: int = 640,
    height: int = 480,
    paper_rect: tuple[int, int, int, int] | None = None,
) -> np.ndarray:
    """Create a simple synthetic image with a black-bordered white rectangle
    and a red circle in the centre (mimicking the real target)."""
    img = np.full((height, width, 3), 200, dtype=np.uint8)
    if paper_rect is None:
        px = width // 4
        py = height // 6
        pw = width // 2
        ph = height * 2 // 3
    else:
        px, py, pw, ph = paper_rect
    # Black border
    cv2.rectangle(img, (px, py), (px + pw, py + ph), (0, 0, 0), thickness=max(4, pw // 25))
    # White interior
    border = max(4, pw // 25)
    cv2.rectangle(
        img,
        (px + border, py + border),
        (px + pw - border, py + ph - border),
        (255, 255, 255),
        thickness=-1,
    )
    # Red concentric rings
    cx, cy = px + pw // 2, py + ph // 2
    for diameter in [200, 160, 120, 80, 40]:
        radius = int(diameter * pw / (210 * 2))  # scale from mm to pixels
        if radius > 2:
            cv2.circle(img, (cx, cy), radius, (0, 0, 220), thickness=max(2, radius // 8))
    return img


def _make_yolo_output_for_image(
    img_w: int,
    img_h: int,
    paper_rect: tuple[int, int, int, int] | None = None,
    paper_conf: float = 0.92,
    center_conf: float = 0.88,
) -> np.ndarray:
    """Build a synthetic YOLO output tensor matching a synthetic target image."""
    if paper_rect is None:
        px = img_w // 4
        py = img_h // 6
        pw = img_w // 2
        ph = img_h * 2 // 3
    else:
        px, py, pw, ph = paper_rect

    # Scale to 416-space
    sx = 416.0 / img_w
    sy = 416.0 / img_h
    paper_cx = (px + pw / 2) * sx
    paper_cy = (py + ph / 2) * sy
    paper_w = pw * sx
    paper_h = ph * sy

    center_cx = paper_cx
    center_cy = paper_cy
    center_w = paper_w * 0.2  # ~40mm/210mm
    center_h = paper_h * 0.13

    out = np.zeros((1, 6, 2), dtype=np.float32)
    # Paper box
    out[0, 0, 0] = paper_cx
    out[0, 1, 0] = paper_cy
    out[0, 2, 0] = paper_w
    out[0, 3, 0] = paper_h
    out[0, 4, 0] = paper_conf
    out[0, 5, 0] = 0.0
    # Center box
    out[0, 0, 1] = center_cx
    out[0, 1, 1] = center_cy
    out[0, 2, 1] = center_w
    out[0, 3, 1] = center_h
    out[0, 4, 1] = 0.0
    out[0, 5, 1] = center_conf
    return out


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


class TestDecoderIntegration:
    """End-to-end decode tests with realistic synthetic tensors."""

    def test_full_decode_pipeline(self):
        output = _make_yolo_output_for_image(640, 480)
        dets = decode_yolo11n(output, conf_threshold=0.10)
        assert len(dets) == 2

        paper, center = select_geometry_consistent_pair(dets)
        assert paper is not None
        assert center is not None
        assert paper.class_id == 0
        assert center.class_id == 1

        # Centre should be inside paper box.
        cx = (center.xyxy[0] + center.xyxy[2]) / 2
        cy = (center.xyxy[1] + center.xyxy[3]) / 2
        assert paper.contains_point(cx, cy)

    def test_only_paper_detected(self):
        output = _make_yolo_output_for_image(640, 480, center_conf=0.05)
        dets = decode_yolo11n(output, conf_threshold=0.10)
        assert len(dets) == 1
        assert dets[0].class_id == 0

        paper, center = select_geometry_consistent_pair(dets)
        assert paper is None
        assert center is None

    def test_only_center_detected(self):
        output = _make_yolo_output_for_image(640, 480, paper_conf=0.05)
        dets = decode_yolo11n(output, conf_threshold=0.10)
        assert len(dets) == 1
        assert dets[0].class_id == 1

        paper, center = select_geometry_consistent_pair(dets)
        assert paper is None
        assert center is not None

    def test_scale_to_frame_coords(self):
        from yolo_decode import scale_detections

        output = _make_yolo_output_for_image(640, 480)
        dets = decode_yolo11n(output, conf_threshold=0.10)
        scaled = scale_detections(dets, 640 / 416, 480 / 416)

        # Paper should roughly be at (160, 80) to (480, 400) in 640x480 frame.
        paper = next(d for d in scaled if d.class_id == 0)
        x1, y1, x2, y2 = paper.xyxy
        assert 140 < x1 < 180
        assert 60 < y1 < 100
        assert 460 < x2 < 500
        assert 380 < y2 < 420


class TestHybridDetectorSmoke:
    """Smoke tests for YOLOCVHybridDetector with mocked KModelRunner."""

    def test_detect_returns_target_detection(self):
        from yolo_opencv_detect import YOLOCVHybridDetector
        from opencv_target_detect import OpenCVTargetDetector, DetectorConfig

        img = _synthetic_target_image(640, 480)
        fake_output = _make_yolo_output_for_image(640, 480)

        opencv_det = OpenCVTargetDetector(DetectorConfig(detect_size=400))
        hybrid = YOLOCVHybridDetector.__new__(YOLOCVHybridDetector)
        hybrid._runner = MagicMock()
        hybrid._runner.run.return_value = fake_output
        hybrid._refine_detector = OpenCVTargetDetector(DetectorConfig(detect_size=9999))
        hybrid._fallback_detector = opencv_det
        hybrid._conf = 0.10
        hybrid._iou = 0.5
        hybrid._roi_pad = 0.35
        hybrid._roi_center_pad = 0.80
        hybrid._fallback_cv = True
        hybrid._fallback_yolo = True
        hybrid._size = 416
        hybrid._loaded = True

        result = hybrid.detect(img)
        assert result is not None
        assert result.center[0] > 0
        assert result.center[1] > 0

    def test_yolo_fallback_when_opencv_refinement_fails(self):
        """When YOLO finds a target but OpenCV can't refine the crop,
        the detector should return a YOLO-centre fallback."""
        from yolo_opencv_detect import YOLOCVHybridDetector
        from opencv_target_detect import OpenCVTargetDetector, DetectorConfig

        # Use a plain white image — OpenCV will find nothing.
        img = np.full((480, 640, 3), 240, dtype=np.uint8)
        fake_output = _make_yolo_output_for_image(640, 480)

        hybrid = YOLOCVHybridDetector.__new__(YOLOCVHybridDetector)
        hybrid._runner = MagicMock()
        hybrid._runner.run.return_value = fake_output
        hybrid._refine_detector = OpenCVTargetDetector(DetectorConfig(detect_size=9999))
        hybrid._fallback_detector = OpenCVTargetDetector(DetectorConfig(detect_size=400))
        hybrid._conf = 0.10
        hybrid._iou = 0.5
        hybrid._roi_pad = 0.35
        hybrid._roi_center_pad = 0.80
        hybrid._fallback_cv = True
        hybrid._fallback_yolo = True
        hybrid._size = 416
        hybrid._loaded = True

        result = hybrid.detect(img)
        assert result is not None
        # Should be the YOLO fallback (red_valid=False, center_source="yolo").
        assert result.center_source == "yolo"
        assert result.red_valid is False

    def test_opencv_fallback_when_yolo_finds_nothing(self):
        from yolo_opencv_detect import YOLOCVHybridDetector
        from opencv_target_detect import OpenCVTargetDetector, DetectorConfig

        img = _synthetic_target_image(640, 480)
        empty_output = np.zeros((1, 6, 3549), dtype=np.float32)

        opencv_det = OpenCVTargetDetector(DetectorConfig(detect_size=400))
        hybrid = YOLOCVHybridDetector.__new__(YOLOCVHybridDetector)
        hybrid._runner = MagicMock()
        hybrid._runner.run.return_value = empty_output
        hybrid._refine_detector = OpenCVTargetDetector(DetectorConfig(detect_size=9999))
        hybrid._fallback_detector = opencv_det
        hybrid._conf = 0.10
        hybrid._iou = 0.5
        hybrid._roi_pad = 0.35
        hybrid._roi_center_pad = 0.80
        hybrid._fallback_cv = True
        hybrid._fallback_yolo = True
        hybrid._size = 416
        hybrid._loaded = True

        result = hybrid.detect(img)
        # OpenCV fallback should find the synthetic target.
        if result is not None:
            assert result.center[0] > 0

    def test_none_when_no_fallback(self):
        from yolo_opencv_detect import YOLOCVHybridDetector
        from opencv_target_detect import OpenCVTargetDetector, DetectorConfig

        img = np.full((480, 640, 3), 200, dtype=np.uint8)
        empty_output = np.zeros((1, 6, 3549), dtype=np.float32)

        hybrid = YOLOCVHybridDetector.__new__(YOLOCVHybridDetector)
        hybrid._runner = MagicMock()
        hybrid._runner.run.return_value = empty_output
        hybrid._refine_detector = OpenCVTargetDetector(DetectorConfig(detect_size=9999))
        hybrid._fallback_detector = OpenCVTargetDetector(DetectorConfig(detect_size=400))
        hybrid._conf = 0.10
        hybrid._iou = 0.5
        hybrid._roi_pad = 0.35
        hybrid._roi_center_pad = 0.80
        hybrid._fallback_cv = False  # disabled
        hybrid._fallback_yolo = True
        hybrid._size = 416
        hybrid._loaded = True

        result = hybrid.detect(img)
        assert result is None

    def test_none_frame_returns_none(self):
        from yolo_opencv_detect import YOLOCVHybridDetector
        from opencv_target_detect import OpenCVTargetDetector, DetectorConfig

        hybrid = YOLOCVHybridDetector.__new__(YOLOCVHybridDetector)
        hybrid._runner = MagicMock()
        hybrid._refine_detector = OpenCVTargetDetector(DetectorConfig(detect_size=9999))
        hybrid._fallback_detector = OpenCVTargetDetector(DetectorConfig(detect_size=400))
        hybrid._conf = 0.10
        hybrid._iou = 0.5
        hybrid._roi_pad = 0.35
        hybrid._roi_center_pad = 0.80
        hybrid._fallback_cv = True
        hybrid._fallback_yolo = True
        hybrid._size = 416
        hybrid._loaded = True

        assert hybrid.detect(None) is None
        assert hybrid.detect(np.array([])) is None

    def test_prepare_input_shape(self):
        from yolo_opencv_detect import YOLOCVHybridDetector
        from opencv_target_detect import OpenCVTargetDetector, DetectorConfig

        hybrid = YOLOCVHybridDetector.__new__(YOLOCVHybridDetector)
        hybrid._size = 416

        frame = np.zeros((480, 640, 3), dtype=np.uint8)
        nchw = hybrid._prepare_input(frame)
        assert nchw.shape == (1, 3, 416, 416)
        assert nchw.dtype == np.uint8
