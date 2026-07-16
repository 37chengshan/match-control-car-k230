"""Batch-evaluate the OpenCV target detector on local target photographs."""

from __future__ import annotations

import argparse
import gc
import json
import time
from pathlib import Path

import cv2
import numpy as np

from opencv_target_detect import DetectorConfig, OpenCVTargetDetector, draw_result


IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".bmp"}


def _read_image(path: Path):
    """Decode an image without relying on OpenCV's Windows Unicode paths."""
    try:
        encoded = np.fromfile(str(path), dtype=np.uint8)
    except OSError:
        return None
    if encoded.size == 0:
        return None
    return cv2.imdecode(encoded, cv2.IMREAD_COLOR)


def _write_image(path: Path, image) -> bool:
    """Encode an image and write it to a Unicode-safe filesystem path."""
    extension = path.suffix.lower() or ".jpg"
    ok, encoded = cv2.imencode(extension, image)
    if not ok:
        return False
    try:
        encoded.tofile(str(path))
    except OSError:
        return False
    return True


def _red_debug_payload(evidence):
    valid, score, bands, sectors, center = evidence
    return [
        bool(valid),
        float(score),
        int(bands),
        int(sectors),
        center.tolist() if center is not None else None,
    ]


def _write_json_report(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Evaluate target photos")
    parser.add_argument("image_dir", type=Path)
    parser.add_argument("--detect-size", type=int, default=480)
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument("--report", type=Path, help="write all results and the summary as JSON")
    parser.add_argument("--debug", action="store_true")
    parser.add_argument(
        "--input-max-size", type=int, default=0,
        help="optionally resize each source so its longest side matches this value",
    )
    args = parser.parse_args()

    detector = OpenCVTargetDetector(DetectorConfig(detect_size=args.detect_size))
    if args.image_dir.is_file():
        images = [args.image_dir]
    else:
        images = sorted(
            path for path in args.image_dir.iterdir()
            if path.is_file() and path.suffix.lower() in IMAGE_SUFFIXES
        )
    if not images:
        raise SystemExit("no images found in %s" % args.image_dir)
    if args.output_dir:
        args.output_dir.mkdir(parents=True, exist_ok=True)

    hits = 0
    elapsed_total = 0.0
    results = []
    for path in images:
        frame = _read_image(path)
        if frame is None:
            result = {"file": path.name, "ok": False, "error": "decode"}
            results.append(result)
            print(json.dumps(result, ensure_ascii=False))
            continue
        if args.input_max_size > 0 and max(frame.shape[:2]) > args.input_max_size:
            input_scale = args.input_max_size / float(max(frame.shape[:2]))
            frame = cv2.resize(
                frame,
                (int(round(frame.shape[1] * input_scale)), int(round(frame.shape[0] * input_scale))),
                interpolation=cv2.INTER_AREA,
            )
        started = time.perf_counter()
        detection = detector.detect(frame)
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        elapsed_total += elapsed_ms
        ok = bool(detection and detection.ok)
        hits += int(ok)
        result = {"file": path.name, "ok": ok, "elapsed_ms": round(elapsed_ms, 2)}
        if detection:
            result.update(detection.as_dict((frame.shape[1], frame.shape[0])))
        results.append(result)
        print(json.dumps(result, ensure_ascii=False), flush=True)
        if args.debug:
            detect_image, scale = detector._resize(frame)
            black, red = detector._masks(detect_image)
            contours, _ = cv2.findContours(black, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
            contour_debug = []
            for contour in sorted(contours, key=cv2.contourArea, reverse=True)[:12]:
                area = cv2.contourArea(contour)
                perimeter = cv2.arcLength(contour, True)
                approx = cv2.approxPolyDP(contour, 0.035 * perimeter, True)
                contour_debug.append(
                    {
                        "area": round(area, 1),
                        "vertices": len(approx),
                        "convex": bool(cv2.isContourConvex(approx)),
                        "bbox": cv2.boundingRect(approx),
                    }
                )
            print(json.dumps({"contours": contour_debug}), flush=True)
            for index, quad in enumerate(detector._frame_candidates(black)):
                print(
                    json.dumps(
                        {
                            "candidate": index,
                            "scale": round(scale, 5),
                            "quad": quad.astype(int).tolist(),
                            "edge": detector._edge_contrast(black, quad),
                            "red": _red_debug_payload(detector._red_evidence(red, quad)),
                            "gray": detector._grayscale_ring_evidence(detect_image, quad),
                        },
                        ensure_ascii=False,
                    ),
                    flush=True,
                )
        if args.output_dir:
            annotated = draw_result(frame, detection, detection.center if ok else None, 0.0)
            _write_image(args.output_dir / path.name, annotated)
            del annotated
        del frame, detection
        gc.collect()

    summary = {
        "summary": True,
        "images": len(images),
        "hits": hits,
        "hit_rate": round(hits / len(images), 4),
        "average_ms": round(elapsed_total / len(images), 2),
    }
    print(json.dumps(summary, ensure_ascii=False), flush=True)
    if args.report:
        _write_json_report(
            args.report,
            {
                "config": {
                    "detect_size": args.detect_size,
                    "input_max_size": args.input_max_size,
                    "opencv": cv2.__version__,
                },
                "results": results,
                "summary": summary,
            },
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
