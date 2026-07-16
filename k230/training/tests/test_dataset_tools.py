import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from dataset_tools import collect_dataset_issues, yolo_label_path_for_image  # noqa: E402


def test_yolo_label_path_for_image_uses_matching_split_and_stem():
    image = ROOT / "data" / "target_v1" / "images" / "train" / "frame_001.jpg"

    label = yolo_label_path_for_image(image)

    assert label == ROOT / "data" / "target_v1" / "labels" / "train" / "frame_001.txt"


def test_collect_dataset_issues_accepts_valid_two_class_label(tmp_path):
    dataset = tmp_path / "target_v1"
    image_dir = dataset / "images" / "train"
    label_dir = dataset / "labels" / "train"
    image_dir.mkdir(parents=True)
    label_dir.mkdir(parents=True)
    (image_dir / "target.jpg").write_bytes(b"not-a-real-image")
    (label_dir / "target.txt").write_text("0 0.5 0.5 0.8 0.8\n1 0.5 0.5 0.1 0.1\n", encoding="utf-8")

    issues = collect_dataset_issues(dataset)

    assert issues == []


def test_collect_dataset_issues_reports_missing_empty_and_bad_labels(tmp_path):
    dataset = tmp_path / "target_v1"
    image_dir = dataset / "images" / "train"
    label_dir = dataset / "labels" / "train"
    image_dir.mkdir(parents=True)
    label_dir.mkdir(parents=True)
    (image_dir / "missing.jpg").write_bytes(b"x")
    (image_dir / "empty.jpg").write_bytes(b"x")
    (label_dir / "empty.txt").write_text("", encoding="utf-8")
    (image_dir / "bad_class.jpg").write_bytes(b"x")
    (label_dir / "bad_class.txt").write_text("2 0.5 0.5 0.1 0.1\n", encoding="utf-8")

    issues = collect_dataset_issues(dataset)

    assert "missing_label:images/train/missing.jpg" in issues
    assert "empty_label:labels/train/empty.txt" in issues
    assert "bad_class:labels/train/bad_class.txt:1:2" in issues
