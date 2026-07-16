"""Generate a deterministic, competition-target-specific YOLO dataset.

The source is one rectified photograph of the real black-frame/red-ring target.
Each sample projects that source onto a procedurally varied background with
scale, perspective, rotation, lighting, blur and sensor-noise variation.
"""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np


@dataclass(frozen=True)
class SampleConfig:
    width: int = 320
    height: int = 320
    min_target_fraction: float = 0.14
    max_target_fraction: float = 0.92
    max_rotation_degrees: float = 35.0
    perspective_jitter: float = 0.22


def _make_background(rng: np.random.Generator, width: int, height: int) -> np.ndarray:
    base = rng.integers(25, 225, size=3, dtype=np.uint8).astype(np.float32)
    other = rng.integers(20, 235, size=3, dtype=np.uint8).astype(np.float32)
    horizontal = np.linspace(0.0, 1.0, width, dtype=np.float32)[None, :, None]
    canvas = base[None, None, :] * (1.0 - horizontal) + other[None, None, :] * horizontal
    canvas = np.repeat(canvas, height, axis=0)

    noise = rng.normal(0.0, rng.uniform(3.0, 16.0), canvas.shape).astype(np.float32)
    canvas = np.clip(canvas + noise, 0, 255).astype(np.uint8)

    for _ in range(int(rng.integers(2, 8))):
        color = tuple(int(v) for v in rng.integers(0, 256, size=3))
        if rng.random() < 0.55:
            p1 = (int(rng.integers(0, width)), int(rng.integers(0, height)))
            p2 = (int(rng.integers(0, width)), int(rng.integers(0, height)))
            cv2.line(canvas, p1, p2, color, int(rng.integers(1, max(2, width // 20))))
        else:
            x1 = int(rng.integers(0, width))
            y1 = int(rng.integers(0, height))
            x2 = int(rng.integers(x1, width + 1))
            y2 = int(rng.integers(y1, height + 1))
            cv2.rectangle(canvas, (x1, y1), (x2, y2), color, -1)

    if rng.random() < 0.6:
        kernel = int(rng.choice([3, 5, 7]))
        canvas = cv2.GaussianBlur(canvas, (kernel, kernel), 0)
    return canvas


def _destination_quad(rng: np.random.Generator, config: SampleConfig, aspect_ratio: float) -> np.ndarray:
    min_side = min(config.width, config.height)
    target_height = rng.uniform(config.min_target_fraction, config.max_target_fraction) * min_side
    target_width = min(target_height * aspect_ratio, config.width * 0.92)
    target_height = min(target_height, config.height * 0.92)

    quad = np.array(
        [
            [-target_width / 2, -target_height / 2],
            [target_width / 2, -target_height / 2],
            [target_width / 2, target_height / 2],
            [-target_width / 2, target_height / 2],
        ],
        dtype=np.float32,
    )
    angle = np.deg2rad(rng.uniform(-config.max_rotation_degrees, config.max_rotation_degrees))
    rotation = np.array([[np.cos(angle), -np.sin(angle)], [np.sin(angle), np.cos(angle)]], dtype=np.float32)
    quad = quad @ rotation.T
    jitter_scale = config.perspective_jitter * min(target_width, target_height)
    quad += rng.uniform(-jitter_scale, jitter_scale, quad.shape).astype(np.float32)

    qmin = quad.min(axis=0)
    qmax = quad.max(axis=0)
    margin = 3.0
    span = qmax - qmin
    fit_scale = min(
        1.0,
        (config.width - 2.0 * margin) / max(float(span[0]), 1.0),
        (config.height - 2.0 * margin) / max(float(span[1]), 1.0),
    )
    quad *= fit_scale
    qmin = quad.min(axis=0)
    qmax = quad.max(axis=0)
    center_x = rng.uniform(margin - qmin[0], config.width - margin - qmax[0])
    center_y = rng.uniform(margin - qmin[1], config.height - margin - qmax[1])
    quad += np.array([center_x, center_y], dtype=np.float32)
    return quad


def _box_from_points(points: np.ndarray, width: int, height: int, class_id: int):
    x1 = float(np.clip(points[:, 0].min(), 0, width - 1))
    y1 = float(np.clip(points[:, 1].min(), 0, height - 1))
    x2 = float(np.clip(points[:, 0].max(), 0, width - 1))
    y2 = float(np.clip(points[:, 1].max(), 0, height - 1))
    return (
        class_id,
        ((x1 + x2) / 2.0) / width,
        ((y1 + y2) / 2.0) / height,
        max(1.0, x2 - x1) / width,
        max(1.0, y2 - y1) / height,
    )


def render_sample(canonical_target: np.ndarray, seed: int, config: SampleConfig | None = None):
    config = config or SampleConfig()
    if canonical_target is None or canonical_target.ndim != 3:
        raise ValueError("canonical_target must be a BGR image")
    rng = np.random.default_rng(seed)
    src_height, src_width = canonical_target.shape[:2]
    src_quad = np.array(
        [[0, 0], [src_width - 1, 0], [src_width - 1, src_height - 1], [0, src_height - 1]],
        dtype=np.float32,
    )
    dst_quad = _destination_quad(rng, config, src_width / src_height)
    homography = cv2.getPerspectiveTransform(src_quad, dst_quad)

    target = canonical_target.astype(np.float32)
    gain = rng.uniform(0.55, 1.35)
    bias = rng.uniform(-35.0, 35.0)
    target = np.clip(target * gain + bias, 0, 255).astype(np.uint8)
    if rng.random() < 0.45:
        target = cv2.GaussianBlur(target, (3, 3), rng.uniform(0.3, 1.2))

    canvas = _make_background(rng, config.width, config.height)
    warped = cv2.warpPerspective(target, homography, (config.width, config.height), flags=cv2.INTER_LINEAR)
    source_mask = np.full((src_height, src_width), 255, dtype=np.uint8)
    mask = cv2.warpPerspective(source_mask, homography, (config.width, config.height), flags=cv2.INTER_LINEAR)
    alpha = (mask.astype(np.float32) / 255.0)[:, :, None]
    canvas = np.clip(warped.astype(np.float32) * alpha + canvas.astype(np.float32) * (1.0 - alpha), 0, 255).astype(np.uint8)

    if rng.random() < 0.25:
        x1 = int(rng.uniform(dst_quad[:, 0].min(), dst_quad[:, 0].max()))
        y1 = int(rng.uniform(dst_quad[:, 1].min(), dst_quad[:, 1].max()))
        length = max(3, int(rng.uniform(0.05, 0.18) * min(config.width, config.height)))
        color = tuple(int(v) for v in rng.integers(0, 256, size=3))
        cv2.line(canvas, (x1, y1), (min(config.width - 1, x1 + length), y1), color, int(rng.integers(1, 5)))

    if rng.random() < 0.55:
        sigma = rng.uniform(0.2, 1.4)
        canvas = cv2.GaussianBlur(canvas, (3, 3), sigma)
    if rng.random() < 0.5:
        sensor_noise = rng.normal(0.0, rng.uniform(1.0, 7.0), canvas.shape)
        canvas = np.clip(canvas.astype(np.float32) + sensor_noise, 0, 255).astype(np.uint8)

    center_half_w = src_width * 0.09
    center_half_h = src_height * 0.065
    center_src = np.array(
        [
            [src_width / 2 - center_half_w, src_height / 2 - center_half_h],
            [src_width / 2 + center_half_w, src_height / 2 - center_half_h],
            [src_width / 2 + center_half_w, src_height / 2 + center_half_h],
            [src_width / 2 - center_half_w, src_height / 2 + center_half_h],
        ],
        dtype=np.float32,
    ).reshape(1, -1, 2)
    center_dst = cv2.perspectiveTransform(center_src, homography).reshape(-1, 2)
    labels = [
        _box_from_points(dst_quad, config.width, config.height, 0),
        _box_from_points(center_dst, config.width, config.height, 1),
    ]
    return canvas, labels


def _write_label(path: Path, labels) -> None:
    path.write_text(
        "\n".join("%d %.6f %.6f %.6f %.6f" % label for label in labels) + "\n",
        encoding="utf-8",
    )


def generate_dataset(
    canonical_path: Path,
    output_root: Path,
    split_counts: dict[str, int],
    base_seed: int = 2300,
    image_size: int = 320,
):
    canonical_path = Path(canonical_path)
    output_root = Path(output_root)
    canonical = cv2.imread(str(canonical_path), cv2.IMREAD_COLOR)
    if canonical is None:
        raise ValueError(f"cannot read canonical target: {canonical_path}")

    split_offsets = {"train": 0, "val": 100000, "test": 200000}
    manifest = {
        "canonical": str(canonical_path.resolve()),
        "image_size": image_size,
        "base_seed": base_seed,
        "split_counts": dict(split_counts),
        "seeds": {},
        "classes": {"0": "target_paper", "1": "target_center"},
    }
    config = SampleConfig(width=image_size, height=image_size)
    for split, count in split_counts.items():
        if split not in split_offsets:
            raise ValueError(f"unsupported split: {split}")
        image_dir = output_root / "images" / split
        label_dir = output_root / "labels" / split
        image_dir.mkdir(parents=True, exist_ok=True)
        label_dir.mkdir(parents=True, exist_ok=True)
        seeds = [base_seed + split_offsets[split] + index for index in range(count)]
        manifest["seeds"][split] = seeds
        for index, seed in enumerate(seeds, start=1):
            image, labels = render_sample(canonical, seed, config)
            stem = f"{split}_{index:04d}"
            if not cv2.imwrite(str(image_dir / f"{stem}.jpg"), image, [cv2.IMWRITE_JPEG_QUALITY, 90]):
                raise OSError(f"failed to write image: {image_dir / stem}")
            _write_label(label_dir / f"{stem}.txt", labels)

    output_root.mkdir(parents=True, exist_ok=True)
    (output_root / "generation_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate the target_v2 synthetic YOLO dataset.")
    parser.add_argument("--canonical", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--train", default=180, type=int)
    parser.add_argument("--val", default=36, type=int)
    parser.add_argument("--test", default=36, type=int)
    parser.add_argument("--seed", default=2300, type=int)
    parser.add_argument("--imgsz", default=320, type=int)
    args = parser.parse_args()
    manifest = generate_dataset(
        canonical_path=args.canonical,
        output_root=args.output,
        split_counts={"train": args.train, "val": args.val, "test": args.test},
        base_seed=args.seed,
        image_size=args.imgsz,
    )
    print(json.dumps(manifest, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
