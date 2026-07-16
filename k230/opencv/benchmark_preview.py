"""Benchmark JPEG preview options on the K230 without opening the camera."""

from __future__ import annotations

import argparse
import json
import time

import cv2


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("image")
    parser.add_argument("--iterations", type=int, default=60)
    parser.add_argument("--quality", type=int, default=70)
    args = parser.parse_args()
    image = cv2.imread(args.image)
    if image is None:
        raise SystemExit(f"cannot read image: {args.image}")
    image = cv2.resize(image, (640, 480), interpolation=cv2.INTER_LINEAR)
    variants = [
        ("640-native", 640, None),
        ("480-nearest", 480, cv2.INTER_NEAREST),
        ("480-linear", 480, cv2.INTER_LINEAR),
        ("320-nearest", 320, cv2.INTER_NEAREST),
        ("320-linear", 320, cv2.INTER_LINEAR),
    ]
    results = []
    for name, width, interpolation in variants:
        started = time.perf_counter()
        encoded_bytes = 0
        for _ in range(max(1, args.iterations)):
            frame = image
            if width != image.shape[1]:
                height = int(round(image.shape[0] * width / image.shape[1]))
                frame = cv2.resize(image, (width, height), interpolation=interpolation)
            ok, encoded = cv2.imencode(
                ".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, args.quality]
            )
            if not ok:
                raise RuntimeError("JPEG encoding failed")
            encoded_bytes += len(encoded)
        elapsed = time.perf_counter() - started
        results.append(
            {
                "variant": name,
                "fps": round(max(1, args.iterations) / elapsed, 2),
                "average_ms": round(elapsed * 1000 / max(1, args.iterations), 2),
                "average_bytes": round(encoded_bytes / max(1, args.iterations)),
            }
        )
    print(json.dumps(results), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
