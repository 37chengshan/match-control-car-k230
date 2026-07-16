import importlib.util
import sys
from pathlib import Path

import cv2
import numpy as np
import pytest


MODULE_PATH = Path(__file__).with_name("opencv_target_detect.py")
SPEC = importlib.util.spec_from_file_location("opencv_target_detect", MODULE_PATH)
MODULE = importlib.util.module_from_spec(SPEC)
sys.modules["opencv_target_detect"] = MODULE
SPEC.loader.exec_module(MODULE)


def make_target(size=420, rings=(55, 105, 155, 205), border=24):
    image = np.full((size, size, 3), 235, dtype=np.uint8)
    cv2.rectangle(image, (12, 12), (size - 12, size - 12), (10, 10, 10), border)
    center = (size // 2, size // 2)
    for radius in rings:
        cv2.circle(image, center, radius, (30, 45, 170), 4, cv2.LINE_AA)
    cv2.circle(image, center, 7, (30, 45, 170), -1, cv2.LINE_AA)
    return image


def make_low_saturation_target(size=420):
    image = np.full((size, size, 3), 168, dtype=np.uint8)
    cv2.rectangle(image, (12, 12), (size - 12, size - 12), (25, 25, 25), 24)
    center = (size // 2, size // 2)
    # Deliberately below the normal HSV saturation threshold.
    for radius in (50, 90, 130, 170):
        cv2.circle(image, center, radius, (118, 112, 121), 4, cv2.LINE_AA)
    return image


def test_detects_front_target_and_center():
    detector = MODULE.OpenCVTargetDetector(MODULE.DetectorConfig(detect_size=420))
    result = detector.detect(make_target())
    assert result is not None
    assert result.red_valid
    assert result.center[0] == pytest.approx(210, abs=8)
    assert result.center[1] == pytest.approx(210, abs=8)
    assert result.red_bands >= 2


def test_detects_perspective_target():
    detector = MODULE.OpenCVTargetDetector(MODULE.DetectorConfig(detect_size=420))
    source = make_target()
    src = np.float32([[0, 0], [419, 0], [419, 419], [0, 419]])
    dst = np.float32([[55, 15], [385, 42], [365, 405], [30, 375]])
    warped = cv2.warpPerspective(source, cv2.getPerspectiveTransform(src, dst), (420, 420))
    result = detector.detect(warped)
    assert result is not None
    assert result.red_valid
    assert 0.45 <= result.confidence <= 1.0


def test_order_quad_handles_diamond_without_duplicate_corners():
    points = np.float32([[143, 136], [210, 213], [114, 331], [26, 225]])

    ordered = MODULE._order_quad(points)

    assert len({tuple(point) for point in ordered}) == 4
    assert abs(cv2.contourArea(ordered)) > 15_000


def test_detects_rotated_target():
    target = make_target(size=320, rings=(42, 78, 114, 148), border=20)
    canvas = np.full((520, 520, 3), 210, dtype=np.uint8)
    canvas[100:420, 100:420] = target
    matrix = cv2.getRotationMatrix2D((260, 260), 43, 1.0)
    rotated = cv2.warpAffine(canvas, matrix, (520, 520), borderValue=(210, 210, 210))
    detector = MODULE.OpenCVTargetDetector(MODULE.DetectorConfig(detect_size=520))

    result = detector.detect(rotated)

    assert result is not None
    assert result.red_valid
    assert result.center[0] == pytest.approx(260, abs=10)
    assert result.center[1] == pytest.approx(260, abs=10)


def test_grayscale_fallback_accepts_low_saturation_rings():
    detector = MODULE.OpenCVTargetDetector(MODULE.DetectorConfig(detect_size=420))
    result = detector.detect(make_low_saturation_target())
    assert result is not None
    assert result.red_valid
    assert result.red_bands >= 3


def test_grayscale_fallback_rejects_empty_black_frame():
    image = np.full((420, 420, 3), 210, dtype=np.uint8)
    cv2.rectangle(image, (12, 12), (408, 408), (12, 12, 12), 24)
    detector = MODULE.OpenCVTargetDetector(MODULE.DetectorConfig(detect_size=420))
    result = detector.detect(image)
    assert result is None or not result.red_valid


def test_frame_candidates_reject_square_clutter_but_keep_a4_geometry():
    detector = MODULE.OpenCVTargetDetector()
    square = np.zeros((300, 300), np.uint8)
    cv2.rectangle(square, (80, 80), (220, 220), 255, -1)
    a4 = np.zeros((300, 300), np.uint8)
    cv2.rectangle(a4, (100, 55), (200, 245), 255, -1)

    assert detector._frame_candidates(square) == []
    assert len(detector._frame_candidates(a4)) >= 1


def test_ring_only_fallback_rejects_non_concentric_red_objects():
    image = np.full((420, 420, 3), 210, dtype=np.uint8)
    cv2.circle(image, (70, 70), 35, (20, 30, 180), 5, cv2.LINE_AA)
    cv2.circle(image, (210, 160), 55, (20, 30, 180), 5, cv2.LINE_AA)
    cv2.circle(image, (330, 300), 75, (20, 30, 180), 5, cv2.LINE_AA)
    detector = MODULE.OpenCVTargetDetector(MODULE.DetectorConfig(detect_size=420))

    result = detector.detect(image)

    assert result is None or not result.ok


def test_ring_center_fallback_caps_expensive_ellipse_fits_in_clutter(monkeypatch):
    red = np.zeros((400, 400), np.uint8)
    for index in range(48):
        x = 15 + (index % 8) * 48
        y = 15 + (index // 8) * 62
        cv2.circle(red, (x, y), 8, 255, 2)
    calls = 0
    real_fit_ellipse = MODULE.cv2.fitEllipse

    def recording_fit_ellipse(contour):
        nonlocal calls
        calls += 1
        return real_fit_ellipse(contour)

    monkeypatch.setattr(MODULE.cv2, "fitEllipse", recording_fit_ellipse)
    MODULE.OpenCVTargetDetector()._ring_center_evidence(red)

    assert calls <= 24


def test_complete_frame_skips_global_ellipse_fallback():
    detector = MODULE.OpenCVTargetDetector(MODULE.DetectorConfig(detect_size=420))

    def fail_if_called(_red):
        raise AssertionError("global ellipse fallback must stay off the normal frame path")

    detector._ring_center_evidence = fail_if_called

    result = detector.detect(make_target())

    assert result is not None
    assert result.frame_valid
    assert result.ok


def test_detection_rank_prefers_tight_frame_when_confidence_is_nearly_equal():
    def detection(area, confidence):
        return MODULE.TargetDetection(
            quad=np.float32([[0, 0], [1, 0], [1, 1], [0, 1]]),
            bbox=(0, 0, 1, 1),
            center=(0, 0),
            frame_valid=True,
            center_source="frame",
            evidence_source="gray",
            red_valid=True,
            red_score=1.0,
            red_bands=6,
            red_sectors=31,
            quad_area=area,
            confidence=confidence,
        )

    large = detection(area=57_000, confidence=0.984)
    tight = detection(area=19_000, confidence=0.976)

    assert MODULE._detection_rank(tight, 120_000) > MODULE._detection_rank(large, 120_000)


def test_roi_padding_clamps_to_image_and_offsets_detection():
    detection = MODULE.TargetDetection(
        quad=np.float32([[10, 20], [110, 20], [110, 100], [10, 100]]),
        bbox=(10, 20, 100, 80),
        center=(60, 60),
        frame_valid=True,
        center_source="frame",
        evidence_source="gray",
        red_valid=True,
        red_score=1.0,
        red_bands=5,
        red_sectors=30,
        quad_area=8_000,
        confidence=0.9,
    )

    roi = MODULE._padded_roi(detection, (160, 200, 3), 0.25)
    moved = MODULE._offset_detection(detection, 7, 11)

    assert roi == (0, 0, 135, 120)
    assert moved.center == (67, 71)
    assert moved.bbox == (17, 31, 100, 80)
    assert moved.quad[0].tolist() == [17.0, 31.0]


def test_physical_target_defaults_match_a4_specification():
    config = MODULE.DetectorConfig()

    assert config.paper_width_mm == 210.0
    assert config.paper_height_mm == 297.0
    assert config.black_border_mm == 20.0
    assert config.ring_diameters_mm == (200.0, 160.0, 120.0, 80.0, 40.0)
    assert config.gray_ring_min_sectors == 24


def test_frame_boundary_touch_count_marks_clipped_candidate():
    detection = MODULE.TargetDetection(
        quad=np.float32([[272, 0], [639, 0], [639, 479], [272, 479]]),
        bbox=(272, 0, 368, 480),
        center=(455, 239),
        frame_valid=True,
        center_source="frame",
        evidence_source="gray",
        red_valid=True,
        red_score=0.9,
        red_bands=7,
        red_sectors=25,
        quad_area=175_000,
        confidence=0.9,
    )

    assert MODULE._frame_boundary_touches(detection, (640, 480)) == 3


def test_pwm_gimbal_writes_servo_pulse_widths_and_clamps(tmp_path):
    pan = tmp_path / "pan_duty"
    tilt = tmp_path / "tilt_duty"
    pan.write_text("0", encoding="ascii")
    tilt.write_text("0", encoding="ascii")
    gimbal = MODULE.PwmGimbal(
        pan_path=pan,
        tilt_path=tilt,
        gain_ns_per_pixel=1_000.0,
    )

    gimbal.update(100, -100)

    assert pan.read_text(encoding="ascii") == "1600000"
    assert tilt.read_text(encoding="ascii") == "1400000"

    gimbal.update(10_000, -10_000)

    assert pan.read_text(encoding="ascii") == "2500000"
    assert tilt.read_text(encoding="ascii") == "500000"


def test_tracker_confirms_and_holds_short_miss():
    tracker = MODULE.TargetTracker(confirm_frames=2, max_missed=2)
    assert tracker.update(None) is None
    assert tracker.update((100, 100)) is None
    assert tracker.update((103, 101)) == (102, 100)
    assert tracker.update(None) == (102, 100)
    assert tracker.update(None) == (102, 100)
    assert tracker.update(None) is None


def test_streamer_stats_are_json_serializable():
    streamer = MODULE.FrameStreamer(port=0)
    streamer.update(np.zeros((10, 10, 3), dtype=np.uint8), {"ok": True, "fps": 30.0})
    payload = streamer.stats_payload()
    assert payload["ok"] is True
    assert payload["fps"] == 30.0
