"""Tests for yolo_decode.py — YOLO11n output decoder."""

from __future__ import annotations

import numpy as np
import pytest

from yolo_decode import (
    YOLODetection,
    decode_yolo11n,
    scale_detections,
    select_geometry_consistent_pair,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_output(
    boxes: list[tuple[float, float, float, float]],
    paper_scores: list[float],
    center_scores: list[float],
) -> np.ndarray:
    """Build a ``[1, 6, N]`` tensor from explicit box/score data."""
    n = len(boxes)
    out = np.zeros((1, 6, n), dtype=np.float32)
    for i, (cx, cy, w, h) in enumerate(boxes):
        out[0, 0, i] = cx
        out[0, 1, i] = cy
        out[0, 2, i] = w
        out[0, 3, i] = h
        out[0, 4, i] = paper_scores[i]
        out[0, 5, i] = center_scores[i]
    return out


# ---------------------------------------------------------------------------
# decode_yolo11n
# ---------------------------------------------------------------------------


class TestDecodeYOLO11n:
    def test_single_high_conf_center(self):
        output = _make_output(
            boxes=[(200.0, 200.0, 40.0, 40.0)],
            paper_scores=[0.0],
            center_scores=[0.95],
        )
        dets = decode_yolo11n(output, conf_threshold=0.10)
        assert len(dets) == 1
        assert dets[0].class_id == 1
        assert dets[0].class_name == "target_center"
        assert dets[0].confidence == pytest.approx(0.95, abs=1e-5)

    def test_filters_low_confidence(self):
        output = _make_output(
            boxes=[(200.0, 200.0, 40.0, 40.0), (100.0, 100.0, 50.0, 50.0)],
            paper_scores=[0.0, 0.05],
            center_scores=[0.05, 0.90],
        )
        dets = decode_yolo11n(output, conf_threshold=0.10)
        assert len(dets) == 1
        assert dets[0].confidence == pytest.approx(0.90, abs=1e-5)

    def test_both_classes_detected(self):
        output = _make_output(
            boxes=[(200.0, 200.0, 200.0, 280.0), (200.0, 200.0, 40.0, 40.0)],
            paper_scores=[0.92, 0.0],
            center_scores=[0.0, 0.88],
        )
        dets = decode_yolo11n(output, conf_threshold=0.10)
        assert len(dets) == 2
        class_ids = {d.class_id for d in dets}
        assert class_ids == {0, 1}

    def test_nms_suppresses_overlapping(self):
        # Two nearly identical paper boxes — NMS should keep one.
        output = _make_output(
            boxes=[
                (200.0, 200.0, 200.0, 280.0),
                (202.0, 201.0, 200.0, 280.0),
            ],
            paper_scores=[0.90, 0.85],
            center_scores=[0.0, 0.0],
        )
        dets = decode_yolo11n(output, conf_threshold=0.10, iou_threshold=0.5)
        assert len(dets) == 1
        assert dets[0].confidence == pytest.approx(0.90, abs=1e-5)

    def test_empty_output(self):
        output = np.zeros((1, 6, 10), dtype=np.float32)
        dets = decode_yolo11n(output, conf_threshold=0.10)
        assert dets == []

    def test_2d_input_accepted(self):
        data = np.zeros((6, 5), dtype=np.float32)
        data[5, 0] = 0.95  # center score
        dets = decode_yolo11n(data, conf_threshold=0.10)
        assert len(dets) == 1

    def test_xywh_to_xyxy(self):
        output = _make_output(
            boxes=[(100.0, 100.0, 40.0, 20.0)],
            paper_scores=[0.0],
            center_scores=[0.90],
        )
        dets = decode_yolo11n(output, conf_threshold=0.10)
        x1, y1, x2, y2 = dets[0].xyxy
        assert x1 == pytest.approx(80.0)
        assert y1 == pytest.approx(90.0)
        assert x2 == pytest.approx(120.0)
        assert y2 == pytest.approx(110.0)

    def test_sorted_by_confidence(self):
        output = _make_output(
            boxes=[
                (100.0, 100.0, 50.0, 50.0),
                (200.0, 200.0, 50.0, 50.0),
            ],
            paper_scores=[0.70, 0.90],
            center_scores=[0.0, 0.0],
        )
        dets = decode_yolo11n(output, conf_threshold=0.10)
        assert len(dets) == 2
        assert dets[0].confidence >= dets[1].confidence


# ---------------------------------------------------------------------------
# select_geometry_consistent_pair
# ---------------------------------------------------------------------------


class TestGeometryPair:
    def test_paper_contains_centre(self):
        paper = YOLODetection(
            class_id=0, class_name="target_paper",
            confidence=0.90, xyxy=(50.0, 50.0, 350.0, 400.0),
        )
        center = YOLODetection(
            class_id=1, class_name="target_center",
            confidence=0.85, xyxy=(170.0, 190.0, 230.0, 250.0),
        )
        p, c = select_geometry_consistent_pair([paper, center])
        assert p is paper
        assert c is center

    def test_centre_outside_paper(self):
        paper = YOLODetection(
            class_id=0, class_name="target_paper",
            confidence=0.90, xyxy=(50.0, 50.0, 150.0, 150.0),
        )
        center = YOLODetection(
            class_id=1, class_name="target_center",
            confidence=0.85, xyxy=(200.0, 200.0, 250.0, 250.0),
        )
        p, c = select_geometry_consistent_pair([paper, center])
        assert p is None
        assert c is center

    def test_no_centre(self):
        paper = YOLODetection(
            class_id=0, class_name="target_paper",
            confidence=0.90, xyxy=(50.0, 50.0, 350.0, 400.0),
        )
        p, c = select_geometry_consistent_pair([paper])
        assert p is None
        assert c is None

    def test_highest_confidence_selected(self):
        c1 = YOLODetection(
            class_id=1, class_name="target_center",
            confidence=0.60, xyxy=(170.0, 190.0, 230.0, 250.0),
        )
        c2 = YOLODetection(
            class_id=1, class_name="target_center",
            confidence=0.85, xyxy=(180.0, 200.0, 220.0, 240.0),
        )
        paper = YOLODetection(
            class_id=0, class_name="target_paper",
            confidence=0.90, xyxy=(50.0, 50.0, 350.0, 400.0),
        )
        p, c = select_geometry_consistent_pair([paper, c1, c2])
        assert c is c2

    def test_empty_list(self):
        p, c = select_geometry_consistent_pair([])
        assert p is None
        assert c is None


# ---------------------------------------------------------------------------
# scale_detections
# ---------------------------------------------------------------------------


class TestScaleDetections:
    def test_scales_coordinates(self):
        det = YOLODetection(
            class_id=1, class_name="target_center",
            confidence=0.85, xyxy=(100.0, 100.0, 200.0, 200.0),
        )
        scaled = scale_detections([det], scale_x=2.0, scale_y=1.5)
        assert len(scaled) == 1
        assert scaled[0].xyxy == pytest.approx((200.0, 150.0, 400.0, 300.0))
        assert scaled[0].confidence == 0.85

    def test_empty_list(self):
        assert scale_detections([], 2.0, 2.0) == []


# ---------------------------------------------------------------------------
# contains_point
# ---------------------------------------------------------------------------


class TestContainsPoint:
    def test_inside(self):
        det = YOLODetection(0, "p", 0.9, (10.0, 20.0, 30.0, 40.0))
        assert det.contains_point(15.0, 25.0)

    def test_outside(self):
        det = YOLODetection(0, "p", 0.9, (10.0, 20.0, 30.0, 40.0))
        assert not det.contains_point(5.0, 25.0)

    def test_on_edge(self):
        det = YOLODetection(0, "p", 0.9, (10.0, 20.0, 30.0, 40.0))
        assert det.contains_point(10.0, 20.0)
        assert det.contains_point(30.0, 40.0)
