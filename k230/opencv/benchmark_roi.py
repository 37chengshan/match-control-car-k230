"""Benchmark full-frame detection against the locked-target ROI path."""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import cv2

from evaluate_images import _read_image
from opencv_target_detect import (
    DetectorConfig,
    OpenCVTargetDetector,
    _offset_detection,
    _padded_roi,
)


def _average_ms(iterations, operation):
    started = time.perf_counter()
    result = None
    for _ in range(iterations):
        result = operation()
    return (time.perf_counter() - started) * 1000.0 / iterations, result


def main() -> int:
    parser = argparse.ArgumentParser(description="Benchmark K230 target ROI scanning")
    parser.add_argument("images", nargs="+", type=Path)
    parser.add_argument("--detect-size", type=int, default=400)
    parser.add_argument("--input-max-size", type=int, default=1920)
    parser.add_argument("--iterations", type=int, default=3)
    parser.add_argument("--roi-padding", type=float, default=0.35)
    args = parser.parse_args()

    detector = OpenCVTargetDetector(DetectorConfig(detect_size=args.detect_size))
    for path in args.images:
        frame = _read_image(path)
        if frame is None:
            print(json.dumps({"file": path.name, "ok": False, "error": "decode"}))
            continue
        if args.input_max_size > 0 and max(frame.shape[:2]) > args.input_max_size:
            scale = args.input_max_size / float(max(frame.shape[:2]))
            frame = cv2.resize(
                frame,
                (int(round(frame.shape[1] * scale)), int(round(frame.shape[0] * scale))),
                interpolation=cv2.INTER_AREA,
            )
        initial = detector.detect(frame)
        roi = _padded_roi(initial, frame.shape, args.roi_padding) if initial else None
        if initial is None or not initial.ok or roi is None:
            print(json.dumps({"file": path.name, "ok": False, "error": "no_frame_roi"}))
            continue
        x0, y0, x1, y1 = roi
        crop = frame[y0:y1, x0:x1]
        iterations = max(1, args.iterations)
        full_ms, full_result = _average_ms(iterations, lambda: detector.detect(frame))
        roi_ms, roi_result = _average_ms(iterations, lambda: detector.detect(crop))
        roi_result = _offset_detection(roi_result, x0, y0) if roi_result and roi_result.ok else None
        center_delta = None
        if full_result and roi_result:
            center_delta = [
                roi_result.center[0] - full_result.center[0],
                roi_result.center[1] - full_result.center[1],
            ]
        print(
            json.dumps(
                {
                    "file": path.name,
                    "ok": bool(roi_result and roi_result.ok),
                    "full_ms": round(full_ms, 2),
                    "roi_ms": round(roi_ms, 2),
                    "speedup": round(full_ms / max(roi_ms, 1e-6), 2),
                    "roi": [x0, y0, x1, y1],
                    "center_delta": center_delta,
                },
                ensure_ascii=False,
            ),
            flush=True,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

