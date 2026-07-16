import sys
from pathlib import Path

import cv2
import numpy as np


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from generate_target_v2 import (  # noqa: E402
    SampleConfig,
    generate_dataset,
    render_sample,
)


def _canonical_target():
    image = np.full((300, 220, 3), 245, dtype=np.uint8)
    cv2.rectangle(image, (12, 12), (207, 287), (15, 15, 15), 22)
    center = (110, 150)
    for radius in (34, 58, 82):
        cv2.circle(image, center, radius, (30, 30, 170), 3)
    return image


def test_render_sample_is_deterministic_and_emits_nested_boxes():
    target = _canonical_target()
    config = SampleConfig(width=320, height=320, min_target_fraction=0.25, max_target_fraction=0.7)

    first_image, first_labels = render_sample(target, seed=101, config=config)
    second_image, second_labels = render_sample(target, seed=101, config=config)

    assert np.array_equal(first_image, second_image)
    assert first_labels == second_labels
    assert first_image.shape == (320, 320, 3)
    assert [label[0] for label in first_labels] == [0, 1]

    _, paper_x, paper_y, paper_w, paper_h = first_labels[0]
    _, center_x, center_y, center_w, center_h = first_labels[1]
    assert 0.0 < paper_w <= 1.0
    assert 0.0 < paper_h <= 1.0
    assert center_w < paper_w
    assert center_h < paper_h
    assert abs(center_x - paper_x) < paper_w / 2
    assert abs(center_y - paper_y) < paper_h / 2
    assert all(0.0 <= value <= 1.0 for label in first_labels for value in label[1:])


def test_generate_dataset_writes_reproducible_split_counts(tmp_path):
    canonical_path = tmp_path / "canonical.jpg"
    assert cv2.imwrite(str(canonical_path), _canonical_target())
    output = tmp_path / "target_v2"

    manifest = generate_dataset(
        canonical_path=canonical_path,
        output_root=output,
        split_counts={"train": 4, "val": 2, "test": 1},
        base_seed=700,
        image_size=192,
    )

    assert manifest["split_counts"] == {"train": 4, "val": 2, "test": 1}
    assert manifest["seeds"] == {
        "train": [700, 701, 702, 703],
        "val": [100700, 100701],
        "test": [200700],
    }
    for split, count in manifest["split_counts"].items():
        assert len(list((output / "images" / split).glob("*.jpg"))) == count
        assert len(list((output / "labels" / split).glob("*.txt"))) == count
        label_lines = (output / "labels" / split / f"{split}_0001.txt").read_text(encoding="utf-8").splitlines()
        assert len(label_lines) == 2
        assert label_lines[0].startswith("0 ")
        assert label_lines[1].startswith("1 ")

