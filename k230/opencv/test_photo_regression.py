from pathlib import Path

import cv2
import pytest

from evaluate_images import _read_image
from opencv_target_detect import DetectorConfig, OpenCVTargetDetector


PHOTO_DIR = Path(__file__).with_name("靶子图片")


@pytest.mark.parametrize(
    "name",
    [
        "IMG_20260715_202412.jpg",
        "IMG_20260715_202440.jpg",
        "IMG_20260715_202442.jpg",
        "IMG_20260715_202444.jpg",
        "IMG_20260715_202501.jpg",
        "IMG_20260715_202504.jpg",
    ],
)
def test_complete_black_frame_is_not_replaced_by_image_boundary(name):
    frame = _read_image(PHOTO_DIR / name)
    detector = OpenCVTargetDetector(DetectorConfig(detect_size=400))

    result = detector.detect(frame)

    assert result is not None
    assert result.ok
    assert result.bbox[2] < frame.shape[1] * 0.9
    assert result.bbox[3] < frame.shape[0] * 0.9


@pytest.mark.parametrize(
    ("name", "expected_center_ratio"),
    [
        ("IMG_20260715_202446.jpg", (0.215, 0.285)),
        ("IMG_20260715_202448.jpg", (0.524, 0.115)),
        ("IMG_20260715_202452.jpg", (0.272, 0.780)),
    ],
)
def test_cropped_frame_still_reports_concentric_ring_center(name, expected_center_ratio):
    frame = _read_image(PHOTO_DIR / name)
    detector = OpenCVTargetDetector(DetectorConfig(detect_size=400))

    result = detector.detect(frame)

    assert result is not None
    assert result.ok
    assert not result.frame_valid
    assert result.center[0] / frame.shape[1] == pytest.approx(expected_center_ratio[0], abs=0.02)
    assert result.center[1] / frame.shape[0] == pytest.approx(expected_center_ratio[1], abs=0.02)


def test_red_ring_frame_outweighs_grayscale_clutter():
    frame = _read_image(PHOTO_DIR / "IMG_20260715_193444.jpg")
    detector = OpenCVTargetDetector(DetectorConfig(detect_size=400))

    result = detector.detect(frame)

    assert result is not None
    assert result.ok
    assert result.frame_valid
    assert result.center[1] > frame.shape[0] * 0.45


def test_ring_anchor_prefers_tight_frame_over_large_boundary_candidate():
    frame = _read_image(PHOTO_DIR / "IMG_20260715_193407.jpg")
    scale = 1920.0 / max(frame.shape[:2])
    frame = cv2.resize(
        frame,
        (int(round(frame.shape[1] * scale)), int(round(frame.shape[0] * scale))),
        interpolation=cv2.INTER_AREA,
    )
    detector = OpenCVTargetDetector(DetectorConfig(detect_size=400))

    result = detector.detect(frame)

    assert result is not None
    assert result.ok
    assert result.frame_valid
    assert result.bbox[2] < frame.shape[1] * 0.5


def test_weak_partial_red_evidence_does_not_anchor_background_candidate():
    frame = _read_image(PHOTO_DIR / "IMG_20260715_193416.jpg")
    scale = 1920.0 / max(frame.shape[:2])
    frame = cv2.resize(
        frame,
        (int(round(frame.shape[1] * scale)), int(round(frame.shape[0] * scale))),
        interpolation=cv2.INTER_AREA,
    )
    detector = OpenCVTargetDetector(DetectorConfig(detect_size=400))

    result = detector.detect(frame)

    assert result is not None
    assert result.ok
    assert result.center[1] < frame.shape[0] * 0.65
