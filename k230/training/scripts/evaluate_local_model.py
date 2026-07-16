"""Evaluate the final model on untouched local test originals and save predictions."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import cv2
from ultralytics import YOLO


WORKSPACE = Path(__file__).resolve().parents[1]


def select_geometry_consistent_pair(detections: list[dict]) -> list[dict]:
    centers = [item for item in detections if item["class_id"] == 1]
    papers = [item for item in detections if item["class_id"] == 0]
    if not centers:
        return []
    center = max(centers, key=lambda item: item["confidence"])
    cx = (center["xyxy"][0] + center["xyxy"][2]) / 2.0
    cy = (center["xyxy"][1] + center["xyxy"][3]) / 2.0
    containing = [
        paper
        for paper in papers
        if paper["xyxy"][0] <= cx <= paper["xyxy"][2]
        and paper["xyxy"][1] <= cy <= paper["xyxy"][3]
    ]
    if not containing:
        return []
    paper = max(containing, key=lambda item: item["confidence"])
    return [paper, center]


def write_filtered_prediction(path: Path, image, detections: list[dict]) -> None:
    output = image.copy()
    colors = {0: (0, 255, 0), 1: (0, 0, 255)}
    for item in detections:
        x1, y1, x2, y2 = (round(value) for value in item["xyxy"])
        color = colors[item["class_id"]]
        cv2.rectangle(output, (x1, y1), (x2, y2), color, max(2, output.shape[1] // 500))
        label = f"{item['class_name']} {item['confidence']:.2f}"
        cv2.putText(output, label, (x1, max(24, y1 - 7)), cv2.FONT_HERSHEY_SIMPLEX, 0.7, color, 2)
    path.parent.mkdir(parents=True, exist_ok=True)
    ok, encoded = cv2.imencode(path.suffix, output, [cv2.IMWRITE_JPEG_QUALITY, 92])
    if not ok:
        raise OSError(f"cannot encode prediction: {path}")
    encoded.tofile(path)


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate local_target_v2 on its held-out test split.")
    parser.add_argument(
        "--weights",
        type=Path,
        default=WORKSPACE / "runs" / "detect" / "local_target_v2" / "weights" / "best.pt",
    )
    parser.add_argument("--data", type=Path, default=WORKSPACE / "data" / "local_target_v2.yaml")
    parser.add_argument("--imgsz", type=int, default=416)
    parser.add_argument("--device", default="0")
    parser.add_argument("--conf", type=float, default=0.05)
    args = parser.parse_args()
    if not args.weights.is_file():
        raise SystemExit(f"missing weights: {args.weights}")

    model = YOLO(str(args.weights))
    metrics = model.val(
        data=str(args.data),
        split="test",
        imgsz=args.imgsz,
        device=args.device,
        plots=True,
        project=str(WORKSPACE / "runs" / "detect"),
        name="local_target_v2_test",
        exist_ok=True,
    )
    class_names = metrics.names
    per_class = {}
    for class_id, name in class_names.items():
        per_class[name] = {
            "precision": float(metrics.box.p[class_id]),
            "recall": float(metrics.box.r[class_id]),
            "mAP50": float(metrics.box.ap50[class_id]),
            "mAP50_95": float(metrics.box.maps[class_id]),
        }
    test_dir = WORKSPACE / "data" / args.data.stem / "images" / "test"
    test_images = sorted(path for path in test_dir.iterdir() if path.suffix.lower() in {".jpg", ".jpeg", ".png", ".bmp"})
    instance_count = 0
    for image_path in test_images:
        label_path = WORKSPACE / "data" / args.data.stem / "labels" / "test" / f"{image_path.stem}.txt"
        instance_count += len(label_path.read_text(encoding="ascii").splitlines())
    report = {
        "weights": str(args.weights.resolve()),
        "data": str(args.data.resolve()),
        "split": "test",
        "imgsz": args.imgsz,
        "images": len(test_images),
        "instances": instance_count,
        "aggregate": {key: float(value) for key, value in metrics.results_dict.items()},
        "per_class": per_class,
    }

    predictions = model.predict(
        source=str(test_dir),
        imgsz=args.imgsz,
        conf=args.conf,
        device=args.device,
        save=True,
        save_txt=True,
        save_conf=True,
        project=str(WORKSPACE / "runs" / "detect"),
        name="local_target_v2_test_predictions",
        exist_ok=True,
    )
    per_image = []
    filtered_dir = WORKSPACE / "runs" / "detect" / "local_target_v2_test_filtered"
    for result in predictions:
        detections = []
        for box in result.boxes:
            class_id = int(box.cls.item())
            detections.append(
                {
                    "class_id": class_id,
                    "class_name": result.names[class_id],
                    "confidence": float(box.conf.item()),
                    "xyxy": [float(value) for value in box.xyxy[0].tolist()],
                }
            )
        selected = select_geometry_consistent_pair(detections)
        write_filtered_prediction(filtered_dir / Path(result.path).name, result.orig_img, selected)
        per_image.append(
            {
                "image": Path(result.path).name,
                "raw_detections": detections,
                "geometry_filtered": selected,
            }
        )
    report["per_image_predictions_at_conf_%.2f" % args.conf] = per_image
    report["deployment_filter"] = (
        "Select the highest-confidence target_center, then the highest-confidence "
        "target_paper whose box contains that center."
    )
    report_path = WORKSPACE / "runs" / "detect" / "local_target_v2_test" / "test_metrics.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
