"""Open one K230 Debian camera frame and save it for driver diagnosis."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import cv2


def main() -> int:
    parser = argparse.ArgumentParser(description="Probe one K230 OpenCV camera frame")
    parser.add_argument("--source", type=int, default=1)
    parser.add_argument("--output", type=Path, default=Path("/root/camera_probe.jpg"))
    parser.add_argument("--warmup-frames", type=int, default=12)
    args = parser.parse_args()

    capture = cv2.VideoCapture(args.source)
    payload = {"source": args.source, "opened": bool(capture.isOpened()), "read": False}
    try:
        ok, frame = False, None
        for _ in range(max(1, args.warmup_frames)):
            ok, frame = capture.read()
            if not ok:
                break
        payload["read"] = bool(ok)
        if ok and frame is not None:
            payload["shape"] = list(frame.shape)
            payload["mean_brightness"] = round(float(frame.mean()), 2)
            payload["saved"] = bool(cv2.imwrite(str(args.output), frame))
            payload["output"] = str(args.output)
    finally:
        capture.release()
    print(json.dumps(payload), flush=True)
    return 0 if payload["read"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
