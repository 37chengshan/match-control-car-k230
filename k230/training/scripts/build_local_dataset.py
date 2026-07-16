"""Build the provenance-tracked local competition-target YOLO dataset."""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np


WORKSPACE = Path(__file__).resolve().parents[1]
CONTROL_CAR = WORKSPACE.parent
DEFAULT_SOURCE = CONTROL_CAR / "k230" / "靶子图片"
DEFAULT_OUTPUT = WORKSPACE / "data" / "local_target_v2"
DEFAULT_REVIEWED_MANIFEST = WORKSPACE / "data" / "local_target_v1" / "manifest.json"
EXCLUDED_SOURCES = {
    "附件_02.png": "detector_overlay",
    "附件_03.png": "detector_overlay",
    "IMG_20260715_202446.jpg": "incomplete_black_frame",
    "IMG_20260715_202448.jpg": "incomplete_black_frame",
    "IMG_20260715_202452.jpg": "incomplete_black_frame",
    "IMG_20260715_202431.jpg": "incomplete_black_frame",
    "IMG_20260715_202440.jpg": "incomplete_black_frame",
    "IMG_20260715_202444.jpg": "incomplete_black_frame",
}
VAL_NAMES = {
    "IMG_20260715_193438.jpg",
    "IMG_20260715_202408.jpg",
    "IMG_20260715_202437.jpg",
    "IMG_20260715_210458.jpg",
    "附件_05.jpg",
}
TEST_NAMES = {
    "IMG_20260715_202354.jpg",
    "IMG_20260715_202412.jpg",
    "IMG_20260715_202501.jpg",
    "IMG_20260715_210541.jpg",
    "IMG_20260715_210555.jpg",
    "附件_06.jpg",
}
EXPECTED_SPLIT_COUNTS = {"train": 24, "val": 5, "test": 6}
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".bmp"}
A4_WIDTH_MM = 210.0
A4_HEIGHT_MM = 297.0
BLACK_BORDER_WIDTH_MM = 20.0
OUTER_RED_DIAMETER_MM = 200.0
RED_DIAMETER_STEP_MM = 40.0
INNER_RED_DIAMETER_MM = 40.0


@dataclass(frozen=True)
class Annotation:
    paper_quad: np.ndarray
    center_quad: np.ndarray


def read_image(path: Path) -> np.ndarray:
    """Decode an image without relying on OpenCV's Windows Unicode path support."""
    data = np.fromfile(path, dtype=np.uint8)
    image = cv2.imdecode(data, cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError(f"cannot decode image: {path}")
    return image


def write_image(path: Path, image: np.ndarray, quality: int = 92) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    suffix = path.suffix.lower() or ".jpg"
    params = [cv2.IMWRITE_JPEG_QUALITY, quality] if suffix in {".jpg", ".jpeg"} else []
    ok, encoded = cv2.imencode(suffix, image, params)
    if not ok:
        raise OSError(f"cannot encode image: {path}")
    encoded.tofile(path)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def inventory_sources(source_dir: Path) -> tuple[list[dict], list[dict]]:
    files = sorted(
        (path for path in source_dir.iterdir() if path.is_file() and path.suffix.lower() in IMAGE_EXTENSIONS),
        key=lambda path: path.name.casefold(),
    )
    by_hash: dict[str, list[Path]] = {}
    metadata: dict[Path, tuple[int, int]] = {}
    for path in files:
        image = read_image(path)
        metadata[path] = (image.shape[1], image.shape[0])
        by_hash.setdefault(sha256_file(path), []).append(path)

    inventory = []
    usable = []
    for digest, paths in by_hash.items():
        primary = paths[0]
        names = [path.name for path in paths]
        excluded_reason = EXCLUDED_SOURCES.get(primary.name)
        width, height = metadata[primary]
        record = {
            "sha256": digest,
            "primary_name": primary.name,
            "duplicate_names": names[1:],
            "all_names": names,
            "width": width,
            "height": height,
            "excluded_reason": excluded_reason,
        }
        inventory.append(record)
        if excluded_reason is None:
            usable.append({**record, "path": primary})
    inventory.sort(key=lambda item: item["primary_name"].casefold())
    usable.sort(key=lambda item: item["primary_name"].casefold())
    return inventory, usable


def split_for_name(name: str) -> str:
    if name in VAL_NAMES:
        return "val"
    if name in TEST_NAMES:
        return "test"
    return "train"


def _load_detector():
    k230_dir = CONTROL_CAR / "k230"
    sys.path.insert(0, str(k230_dir))
    try:
        from opencv_target_detect import DetectorConfig, OpenCVTargetDetector
    finally:
        sys.path.pop(0)
    config = DetectorConfig(detect_size=900, min_area_ratio=0.006, min_width=24, min_height=32)
    return OpenCVTargetDetector(config)


def _order_quad(points: np.ndarray) -> np.ndarray:
    points = np.asarray(points, dtype=np.float32).reshape(4, 2)
    sums = points.sum(axis=1)
    differences = points[:, 0] - points[:, 1]
    return np.float32(
        [
            points[np.argmin(sums)],
            points[np.argmax(differences)],
            points[np.argmax(sums)],
            points[np.argmin(differences)],
        ]
    )


def _core_red_evidence(result: tuple) -> tuple[bool, float, int, int]:
    """Normalize detector results across K230 revisions with optional diagnostics."""
    if len(result) < 4:
        raise ValueError(f"unexpected red-evidence result length: {len(result)}")
    return result[0], result[1], result[2], result[3]


def _usable_detection_quad(detection) -> np.ndarray | None:
    if detection is None or not detection.ok or detection.quad is None:
        return None
    return detection.quad.astype(np.float32)


def _center_unit_quad() -> np.ndarray:
    width = INNER_RED_DIAMETER_MM / A4_WIDTH_MM
    height = INNER_RED_DIAMETER_MM / A4_HEIGHT_MM
    return np.float32(
        [
            [0.5 - width / 2, 0.5 - height / 2],
            [0.5 + width / 2, 0.5 - height / 2],
            [0.5 + width / 2, 0.5 + height / 2],
            [0.5 - width / 2, 0.5 + height / 2],
        ]
    )


def _center_quad_for_paper(paper: np.ndarray) -> np.ndarray:
    unit = np.float32([[0, 0], [1, 0], [1, 1], [0, 1]])
    transform = cv2.getPerspectiveTransform(unit, paper)
    return cv2.perspectiveTransform(_center_unit_quad().reshape(1, -1, 2), transform).reshape(-1, 2)


def _fallback_frame_quad(image: np.ndarray, detector) -> np.ndarray | None:
    resized, scale = detector._resize(image)
    black, red = detector._masks(resized)
    contours, _ = cv2.findContours(black, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    image_area = resized.shape[0] * resized.shape[1]
    candidates = []
    for contour in contours:
        area = float(cv2.contourArea(contour))
        if not image_area * 0.025 <= area <= image_area * 0.70:
            continue
        quad = _order_quad(cv2.boxPoints(cv2.minAreaRect(contour)))
        margin = max(2.0, min(resized.shape[:2]) * 0.003)
        if (
            quad[:, 0].min() <= margin
            or quad[:, 1].min() <= margin
            or quad[:, 0].max() >= resized.shape[1] - 1 - margin
            or quad[:, 1].max() >= resized.shape[0] - 1 - margin
        ):
            continue
        edge_ratio, interior_ratio = detector._edge_contrast(black, quad)
        red_valid, red_score, bands, sectors = _core_red_evidence(detector._red_evidence(red, quad))
        ring_supported = red_valid or (red_score >= 0.45 and bands >= 1 and sectors >= 24)
        if edge_ratio < 0.50 or interior_ratio > 0.40 or not ring_supported:
            continue
        score = red_score + edge_ratio - interior_ratio + min(0.25, area / image_area)
        candidates.append((score, area, quad / scale))
    if not candidates:
        return None
    candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return candidates[0][2].astype(np.float32)


def annotation_from_detector(image: np.ndarray, detector) -> Annotation:
    detection = detector.detect(image)
    paper = None
    candidate = _usable_detection_quad(detection)
    if candidate is not None:
        margin = max(3.0, min(image.shape[:2]) * 0.003)
        if (
            candidate[:, 0].min() > margin
            and candidate[:, 1].min() > margin
            and candidate[:, 0].max() < image.shape[1] - 1 - margin
            and candidate[:, 1].max() < image.shape[0] - 1 - margin
        ):
            paper = candidate
    if paper is None:
        paper = _fallback_frame_quad(image, detector)
    if paper is None:
        raise ValueError("OpenCV detector did not produce a validated target")
    center = _center_quad_for_paper(paper)
    return Annotation(paper_quad=paper, center_quad=center)


def annotation_from_normalized_boxes(image: np.ndarray, boxes: list[list[float]]) -> Annotation:
    """Restore a conservative axis-aligned annotation from reviewed YOLO boxes."""
    by_class = {int(box[0]): box for box in boxes}
    if set(by_class) != {0, 1}:
        raise ValueError(f"reviewed boxes must contain classes 0 and 1, got {sorted(by_class)}")
    height, width = image.shape[:2]

    def box_quad(box: list[float]) -> np.ndarray:
        _, cx, cy, bw, bh = box
        x1, x2 = (cx - bw / 2) * width, (cx + bw / 2) * width
        y1, y2 = (cy - bh / 2) * height, (cy + bh / 2) * height
        return np.float32([[x1, y1], [x2, y1], [x2, y2], [x1, y2]])

    return Annotation(paper_quad=box_quad(by_class[0]), center_quad=box_quad(by_class[1]))


def load_reviewed_annotations(manifest_path: Path = DEFAULT_REVIEWED_MANIFEST) -> dict[str, list[list[float]]]:
    if not manifest_path.is_file():
        return {}
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    return {
        sample["source_sha256"]: sample["boxes"]
        for sample in manifest.get("samples", [])
        if sample.get("kind") == "original"
    }


def _resize_for_dataset(image: np.ndarray, annotation: Annotation, max_side: int = 1280):
    height, width = image.shape[:2]
    scale = min(1.0, max_side / float(max(width, height)))
    if scale == 1.0:
        return image, annotation
    resized = cv2.resize(image, (round(width * scale), round(height * scale)), interpolation=cv2.INTER_AREA)
    return resized, Annotation(annotation.paper_quad * scale, annotation.center_quad * scale)


def _transform_points(points: np.ndarray, matrix: np.ndarray) -> np.ndarray:
    return cv2.perspectiveTransform(points.astype(np.float32).reshape(1, -1, 2), matrix).reshape(-1, 2)


def augment_sample(image: np.ndarray, annotation: Annotation, seed: int):
    rng = np.random.default_rng(seed)
    height, width = image.shape[:2]
    center = (width / 2.0, height / 2.0)
    affine = cv2.getRotationMatrix2D(center, float(rng.uniform(-12, 12)), float(rng.uniform(0.86, 1.08)))
    affine[:, 2] += [rng.uniform(-0.035, 0.035) * width, rng.uniform(-0.035, 0.035) * height]
    affine3 = np.vstack([affine, [0.0, 0.0, 1.0]]).astype(np.float32)
    source_corners = np.float32([[0, 0], [width - 1, 0], [width - 1, height - 1], [0, height - 1]])
    jitter = np.column_stack(
        [rng.uniform(-0.018, 0.018, 4) * width, rng.uniform(-0.018, 0.018, 4) * height]
    ).astype(np.float32)
    perspective = cv2.getPerspectiveTransform(source_corners, source_corners + jitter)
    matrix = perspective @ affine3
    output = cv2.warpPerspective(image, matrix, (width, height), borderMode=cv2.BORDER_REFLECT_101)

    channel_gain = rng.uniform(0.84, 1.16, 3) * rng.uniform(0.68, 1.28)
    output = np.clip(output.astype(np.float32) * channel_gain + rng.uniform(-24, 24), 0, 255)
    if rng.random() < 0.55:
        kernel = int(rng.choice([3, 5]))
        output = cv2.GaussianBlur(output, (kernel, kernel), float(rng.uniform(0.25, 1.25)))
    if rng.random() < 0.55:
        output += rng.normal(0.0, rng.uniform(1.0, 6.0), output.shape)
    output = np.clip(output, 0, 255).astype(np.uint8)
    transformed = Annotation(
        _transform_points(annotation.paper_quad, matrix),
        _transform_points(annotation.center_quad, matrix),
    )
    return output, transformed


def _box_from_quad(quad: np.ndarray, width: int, height: int, class_id: int) -> tuple:
    x1 = float(np.clip(quad[:, 0].min(), 0, width - 1))
    y1 = float(np.clip(quad[:, 1].min(), 0, height - 1))
    x2 = float(np.clip(quad[:, 0].max(), 0, width - 1))
    y2 = float(np.clip(quad[:, 1].max(), 0, height - 1))
    if x2 - x1 < 2 or y2 - y1 < 2:
        raise ValueError("transformed annotation became too small")
    return (
        class_id,
        (x1 + x2) / (2 * width),
        (y1 + y2) / (2 * height),
        (x2 - x1) / width,
        (y2 - y1) / height,
    )


def boxes_for_annotation(annotation: Annotation, image: np.ndarray) -> list[tuple]:
    height, width = image.shape[:2]
    return [
        _box_from_quad(annotation.paper_quad, width, height, 0),
        _box_from_quad(annotation.center_quad, width, height, 1),
    ]


def _write_label(path: Path, boxes: list[tuple]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "\n".join("%d %.6f %.6f %.6f %.6f" % box for box in boxes) + "\n",
        encoding="ascii",
    )


def _draw_review(image: np.ndarray, boxes: list[tuple], title: str) -> np.ndarray:
    output = image.copy()
    height, width = output.shape[:2]
    colors = [(0, 255, 0), (0, 0, 255)]
    for box, color in zip(boxes, colors):
        class_id, cx, cy, bw, bh = box
        x1, y1 = int((cx - bw / 2) * width), int((cy - bh / 2) * height)
        x2, y2 = int((cx + bw / 2) * width), int((cy + bh / 2) * height)
        cv2.rectangle(output, (x1, y1), (x2, y2), color, max(2, width // 500))
        cv2.putText(output, str(class_id), (x1, max(24, y1 - 6)), cv2.FONT_HERSHEY_SIMPLEX, 0.8, color, 2)
    cv2.putText(output, title, (16, 34), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (255, 255, 0), 2)
    return output


def write_review_sheet(review_dir: Path, columns: int = 5) -> Path:
    paths = sorted(path for path in review_dir.glob("*.jpg") if path.name != "contact_sheet.jpg")
    if not paths:
        raise ValueError(f"no review images in {review_dir}")
    tile_width, tile_height = 360, 300
    rows = (len(paths) + columns - 1) // columns
    sheet = np.full((rows * tile_height, columns * tile_width, 3), 28, dtype=np.uint8)
    for index, path in enumerate(paths):
        image = read_image(path)
        scale = min(tile_width / image.shape[1], tile_height / image.shape[0])
        resized = cv2.resize(
            image,
            (max(1, round(image.shape[1] * scale)), max(1, round(image.shape[0] * scale))),
            interpolation=cv2.INTER_AREA,
        )
        row, column = divmod(index, columns)
        x = column * tile_width + (tile_width - resized.shape[1]) // 2
        y = row * tile_height + (tile_height - resized.shape[0]) // 2
        sheet[y : y + resized.shape[0], x : x + resized.shape[1]] = resized
    output = review_dir / "contact_sheet.jpg"
    write_image(output, sheet, quality=94)
    return output


def build_dataset(source_dir: Path, output_root: Path, augmentations_per_train: int = 5, seed: int = 3507):
    source_dir = source_dir.resolve()
    output_root = output_root.resolve()
    if output_root.exists() and any(output_root.iterdir()):
        raise FileExistsError(f"output is not empty: {output_root}")
    output_root.mkdir(parents=True, exist_ok=True)
    inventory, usable = inventory_sources(source_dir)
    split_counts = {split: 0 for split in ("train", "val", "test")}
    for item in usable:
        split_counts[split_for_name(item["primary_name"])] += 1
    if split_counts != EXPECTED_SPLIT_COUNTS:
        raise ValueError(f"unexpected clean-source split counts: {split_counts}")

    detector = _load_detector()
    reviewed_annotations = load_reviewed_annotations()
    samples = []
    for source_index, item in enumerate(usable, start=1):
        source_path = item["path"]
        split = split_for_name(item["primary_name"])
        original = read_image(source_path)
        annotation_method = "opencv_detector"
        try:
            annotation = annotation_from_detector(original, detector)
        except ValueError as exc:
            reviewed_boxes = reviewed_annotations.get(item["sha256"])
            if reviewed_boxes is None:
                raise ValueError(f"initial annotation failed for {source_path.name}: {exc}") from exc
            reviewed = annotation_from_normalized_boxes(original, reviewed_boxes)
            annotation = Annotation(reviewed.paper_quad, _center_quad_for_paper(reviewed.paper_quad))
            annotation_method = "reviewed_v1_boxes"
        image, annotation = _resize_for_dataset(original, annotation)
        stem = f"src_{source_index:02d}_{source_path.stem}"
        variants = [("original", None, image, annotation)]
        if split == "train":
            for aug_index in range(1, augmentations_per_train + 1):
                aug_seed = seed + source_index * 1000 + aug_index
                aug_image, aug_annotation = augment_sample(image, annotation, aug_seed)
                variants.append((f"aug_{aug_index:02d}", aug_seed, aug_image, aug_annotation))

        for kind, aug_seed, sample_image, sample_annotation in variants:
            sample_stem = stem if kind == "original" else f"{stem}_{kind}"
            relative_image = Path("images") / split / f"{sample_stem}.jpg"
            relative_label = Path("labels") / split / f"{sample_stem}.txt"
            boxes = boxes_for_annotation(sample_annotation, sample_image)
            write_image(output_root / relative_image, sample_image)
            _write_label(output_root / relative_label, boxes)
            samples.append(
                {
                    "image": relative_image.as_posix(),
                    "label": relative_label.as_posix(),
                    "split": split,
                    "kind": kind,
                    "augmentation_seed": aug_seed,
                    "source_name": item["primary_name"],
                    "source_sha256": item["sha256"],
                    "source_path": str(source_path.resolve()),
                    "annotation_method": annotation_method,
                    "boxes": [list(box) for box in boxes],
                }
            )
        original_boxes = boxes_for_annotation(annotation, image)
        write_image(output_root / "review" / f"{split}_{stem}.jpg", _draw_review(image, original_boxes, f"{split}: {source_path.name}"))

    write_review_sheet(output_root / "review")

    manifest = {
        "schema_version": 2,
        "source_dir": str(source_dir),
        "output_root": str(output_root),
        "classes": {"0": "target_paper", "1": "target_center"},
        "physical_spec_mm": {
            "paper": [A4_WIDTH_MM, A4_HEIGHT_MM],
            "black_border_width": BLACK_BORDER_WIDTH_MM,
            "outer_red_diameter": OUTER_RED_DIAMETER_MM,
            "red_diameter_step": RED_DIAMETER_STEP_MM,
            "innermost_red_diameter": INNER_RED_DIAMETER_MM,
        },
        "seed": seed,
        "augmentations_per_train": augmentations_per_train,
        "inventory": inventory,
        "unique_source_count": len(inventory),
        "usable_source_count": len(usable),
        "split_original_counts": split_counts,
        "samples": samples,
    }
    (output_root / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    yaml_path = output_root.parent / f"{output_root.name}.yaml"
    yaml_path.write_text(
        "\n".join(
            [
                f"path: {output_root.as_posix()}",
                "train: images/train",
                "val: images/val",
                "test: images/test",
                "",
                "names:",
                "  0: target_paper",
                "  1: target_center",
                "",
            ]
        ),
        encoding="utf-8",
    )
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description="Build the provenance-tracked local target YOLO dataset.")
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--augmentations", type=int, default=5)
    parser.add_argument("--seed", type=int, default=3507)
    args = parser.parse_args()
    manifest = build_dataset(args.source, args.output, args.augmentations, args.seed)
    print(json.dumps({key: manifest[key] for key in ("unique_source_count", "usable_source_count", "split_original_counts")}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
