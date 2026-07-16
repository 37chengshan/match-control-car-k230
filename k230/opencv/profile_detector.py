"""Small stage profiler for one locally captured detector frame."""

from __future__ import annotations

import argparse
import time

import cv2

from opencv_target_detect import DetectorConfig, OpenCVTargetDetector


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("image")
    parser.add_argument("--iterations", type=int, default=8)
    args = parser.parse_args()
    frame = cv2.imread(args.image)
    if frame is None:
        raise SystemExit(f"cannot read: {args.image}")
    detector = OpenCVTargetDetector(DetectorConfig(detect_size=400))
    totals: dict[str, list[float | int]] = {}
    names = (
        "_resize",
        "_masks",
        "_frame_candidates",
        "_edge_contrast",
        "_red_evidence",
        "_grayscale_ring_evidence",
        "_ring_center_evidence",
    )
    for name in names:
        original = getattr(detector, name)

        def wrapper(*values, _name=name, _original=original, **kwargs):
            started = time.perf_counter()
            result = _original(*values, **kwargs)
            elapsed = time.perf_counter() - started
            bucket = totals.setdefault(_name, [0, 0.0])
            bucket[0] += 1
            bucket[1] += elapsed
            return result

        setattr(detector, name, wrapper)
    started = time.perf_counter()
    for _ in range(max(1, args.iterations)):
        detector.detect(frame)
    total = time.perf_counter() - started
    print(f"detect_avg_ms={total * 1000 / max(1, args.iterations):.2f}")
    for name in names:
        calls, seconds = totals.get(name, [0, 0.0])
        print(
            f"{name}: calls={calls} total_ms={seconds * 1000:.2f} "
            f"per_detect_ms={seconds * 1000 / max(1, args.iterations):.2f}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
