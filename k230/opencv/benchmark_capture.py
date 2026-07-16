"""Measure automatic vvcam capture throughput without detection or JPEG encoding."""

from __future__ import annotations

import argparse
import json
import time

import cv2


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=int, default=1)
    parser.add_argument("--warmup", type=int, default=12)
    parser.add_argument("--frames", type=int, default=120)
    parser.add_argument("--rgb-to-bgr", action="store_true")
    args = parser.parse_args()
    cap = cv2.VideoCapture(args.source)
    if not cap.isOpened():
        print(json.dumps({"opened": False}))
        return 2
    try:
        for _ in range(max(1, args.warmup)):
            cap.read()
        start = time.perf_counter()
        ok_count = 0
        shape = None
        for _ in range(max(1, args.frames)):
            ok, frame = cap.read()
            if ok and frame is not None and args.rgb_to_bgr:
                frame = cv2.cvtColor(frame, cv2.COLOR_RGB2BGR)
            ok_count += int(ok)
            if ok and frame is not None:
                shape = list(frame.shape)
        elapsed = time.perf_counter() - start
        print(json.dumps({
            "opened": True,
            "frames": args.frames,
            "ok": ok_count,
            "elapsed_s": round(elapsed, 3),
            "capture_fps": round(ok_count / max(elapsed, 1e-6), 2),
            "shape": shape,
        }), flush=True)
        return 0 if ok_count else 2
    finally:
        cap.release()


if __name__ == "__main__":
    raise SystemExit(main())
