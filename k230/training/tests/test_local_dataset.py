import json
import sys
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from build_local_dataset import (  # noqa: E402
    Annotation,
    A4_HEIGHT_MM,
    A4_WIDTH_MM,
    BLACK_BORDER_WIDTH_MM,
    DEFAULT_OUTPUT,
    EXPECTED_SPLIT_COUNTS,
    INNER_RED_DIAMETER_MM,
    OUTER_RED_DIAMETER_MM,
    RED_DIAMETER_STEP_MM,
    _center_unit_quad,
    _core_red_evidence,
    _usable_detection_quad,
    annotation_from_normalized_boxes,
    augment_sample,
    boxes_for_annotation,
    inventory_sources,
    read_image,
    split_for_name,
    write_image,
)
from dataset_tools import collect_provenance_issues  # noqa: E402
from evaluate_local_model import select_geometry_consistent_pair  # noqa: E402


def _image(width=160, height=120):
    image = np.full((height, width, 3), 230, dtype=np.uint8)
    cv2.rectangle(image, (30, 20), (130, 100), (10, 10, 10), 8)
    cv2.circle(image, (80, 60), 12, (20, 20, 180), 2)
    return image


def test_unicode_image_round_trip_and_hash_dedup(tmp_path):
    source = tmp_path / "靶子图片"
    source.mkdir()
    write_image(source / "原图.jpg", _image())
    (source / "副本.jpg").write_bytes((source / "原图.jpg").read_bytes())
    write_image(source / "附件_02.png", _image())

    decoded = read_image(source / "原图.jpg")
    inventory, usable = inventory_sources(source)

    assert decoded.shape == (120, 160, 3)
    assert len(inventory) == 2
    assert len(usable) == 1
    assert sorted(inventory[0]["all_names"] + inventory[1]["all_names"]) == [
        "副本.jpg",
        "原图.jpg",
        "附件_02.png",
    ]
    overlay = next(record for record in inventory if record["primary_name"] == "附件_02.png")
    assert overlay["excluded_reason"] == "detector_overlay"


def test_augmentation_is_deterministic_and_preserves_two_nested_boxes():
    image = _image(320, 240)
    annotation = Annotation(
        paper_quad=np.float32([[60, 40], [260, 40], [260, 200], [60, 200]]),
        center_quad=np.float32([[140, 105], [180, 105], [180, 135], [140, 135]]),
    )

    first_image, first_annotation = augment_sample(image, annotation, seed=3507)
    second_image, second_annotation = augment_sample(image, annotation, seed=3507)
    boxes = boxes_for_annotation(first_annotation, first_image)

    assert np.array_equal(first_image, second_image)
    assert np.allclose(first_annotation.paper_quad, second_annotation.paper_quad)
    assert [box[0] for box in boxes] == [0, 1]
    assert boxes[1][3] < boxes[0][3]
    assert boxes[1][4] < boxes[0][4]


def test_provenance_validator_detects_source_split_leak(tmp_path):
    source_dir = tmp_path / "source"
    dataset = tmp_path / "dataset"
    source_dir.mkdir()
    source = source_dir / "target.jpg"
    source.write_bytes(b"source")
    digest = __import__("hashlib").sha256(source.read_bytes()).hexdigest()
    samples = []
    for split in ("train", "test"):
        image = dataset / "images" / split / f"{split}.jpg"
        label = dataset / "labels" / split / f"{split}.txt"
        image.parent.mkdir(parents=True, exist_ok=True)
        label.parent.mkdir(parents=True, exist_ok=True)
        image.write_bytes(b"image-" + split.encode())
        label.write_text("0 0.5 0.5 0.8 0.8\n1 0.5 0.5 0.1 0.1\n", encoding="ascii")
        samples.append(
            {
                "image": image.relative_to(dataset).as_posix(),
                "label": label.relative_to(dataset).as_posix(),
                "split": split,
                "source_path": str(source),
                "source_sha256": digest,
            }
        )
    (dataset / "manifest.json").write_text(
        json.dumps({"source_dir": str(source_dir), "samples": samples}), encoding="utf-8"
    )

    issues = collect_provenance_issues(dataset)

    assert any(issue.startswith("source_split_leak:") for issue in issues)


def test_provenance_validator_follows_source_dir_after_relocation(tmp_path):
    source_dir = tmp_path / "moved-source"
    dataset = tmp_path / "dataset"
    source_dir.mkdir()
    source = source_dir / "target.jpg"
    source.write_bytes(b"source")
    digest = __import__("hashlib").sha256(source.read_bytes()).hexdigest()
    image = dataset / "images" / "test" / "test.jpg"
    label = dataset / "labels" / "test" / "test.txt"
    image.parent.mkdir(parents=True)
    label.parent.mkdir(parents=True)
    image.write_bytes(b"image")
    label.write_text("0 0.5 0.5 0.8 0.8\n1 0.5 0.5 0.1 0.1\n", encoding="ascii")
    manifest = {
        "source_dir": str(source_dir),
        "samples": [
            {
                "image": image.relative_to(dataset).as_posix(),
                "label": label.relative_to(dataset).as_posix(),
                "split": "test",
                "source_path": str(tmp_path / "old-source" / source.name),
                "source_sha256": digest,
            }
        ],
    }
    (dataset / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    assert collect_provenance_issues(dataset) == []


def test_geometry_filter_rejects_high_confidence_paper_not_containing_center():
    detections = [
        {"class_id": 1, "confidence": 0.8, "xyxy": [45, 45, 55, 55]},
        {"class_id": 0, "confidence": 0.9, "xyxy": [100, 100, 200, 200]},
        {"class_id": 0, "confidence": 0.7, "xyxy": [20, 20, 80, 80]},
    ]

    selected = select_geometry_consistent_pair(detections)

    assert selected == [detections[2], detections[0]]


def test_geometry_filter_rejects_center_without_containing_paper():
    detections = [
        {"class_id": 1, "confidence": 0.9, "xyxy": [45, 45, 55, 55]},
        {"class_id": 0, "confidence": 0.8, "xyxy": [100, 100, 200, 200]},
    ]

    assert select_geometry_consistent_pair(detections) == []


def test_v2_split_keeps_new_screen_and_paper_captures_grouped():
    assert DEFAULT_OUTPUT.name == "local_target_v2"
    assert EXPECTED_SPLIT_COUNTS == {"train": 24, "val": 5, "test": 6}
    assert split_for_name("IMG_20260715_210458.jpg") == "val"
    assert split_for_name("IMG_20260715_210541.jpg") == "test"
    assert split_for_name("IMG_20260715_210555.jpg") == "test"
    assert split_for_name("IMG_20260715_210535.jpg") == "train"


def test_red_evidence_adapter_accepts_old_and_new_detector_results():
    assert _core_red_evidence((True, 0.8, 3, 30)) == (True, 0.8, 3, 30)
    assert _core_red_evidence((True, 0.8, 3, 30, np.array([10, 20]))) == (True, 0.8, 3, 30)


def test_detection_quad_adapter_rejects_center_only_result():
    assert _usable_detection_quad(None) is None
    assert _usable_detection_quad(SimpleNamespace(ok=True, quad=None)) is None
    quad = np.float32([[1, 1], [9, 1], [9, 9], [1, 9]])
    assert np.array_equal(_usable_detection_quad(SimpleNamespace(ok=True, quad=quad)), quad)


def test_reviewed_normalized_boxes_can_restore_an_annotation():
    image = _image(400, 200)
    reviewed_boxes = [
        [0, 0.5, 0.5, 0.8, 0.6],
        [1, 0.5, 0.5, 0.2, 0.1],
    ]

    annotation = annotation_from_normalized_boxes(image, reviewed_boxes)

    restored = boxes_for_annotation(annotation, image)
    assert np.allclose(restored, reviewed_boxes)


def test_physical_target_spec_sets_the_innermost_ring_box():
    assert (A4_WIDTH_MM, A4_HEIGHT_MM) == (210.0, 297.0)
    assert BLACK_BORDER_WIDTH_MM == 20.0
    assert (OUTER_RED_DIAMETER_MM, RED_DIAMETER_STEP_MM, INNER_RED_DIAMETER_MM) == (200.0, 40.0, 40.0)
    quad = _center_unit_quad()
    assert np.isclose(quad[:, 0].max() - quad[:, 0].min(), 40.0 / 210.0)
    assert np.isclose(quad[:, 1].max() - quad[:, 1].min(), 40.0 / 297.0)
