import argparse
from pathlib import Path
import tempfile

from dataset_tools import collect_dataset_issues


WORKSPACE = Path(__file__).resolve().parents[1]
ROOT_WEIGHTS = WORKSPACE.parents[1] / "yolo11n.pt"


def default_weights():
    if ROOT_WEIGHTS.exists():
        return ROOT_WEIGHTS
    return Path("yolo11n.pt")


def main():
    parser = argparse.ArgumentParser(description="Train the control-car target YOLO model.")
    parser.add_argument("--data", default=WORKSPACE / "data" / "local_target_v2.yaml", type=Path)
    parser.add_argument("--weights", default=default_weights(), type=Path)
    parser.add_argument("--imgsz", default=416, type=int)
    parser.add_argument("--epochs", default=120, type=int)
    parser.add_argument("--batch", default=8, type=int)
    parser.add_argument("--workers", default=4, type=int)
    parser.add_argument("--project", default=WORKSPACE / "runs" / "detect", type=Path)
    parser.add_argument("--name", default="local_target_v2")
    parser.add_argument("--device", default="0")
    parser.add_argument("--seed", default=3507, type=int)
    parser.add_argument("--skip-data-check", action="store_true")
    args = parser.parse_args()

    if not args.skip_data_check:
        dataset_root = WORKSPACE / "data" / args.data.stem
        issues = collect_dataset_issues(dataset_root)
        if issues:
            print("Dataset issues:")
            for issue in issues:
                print("  " + issue)
            raise SystemExit(1)
    try:
        from ultralytics import YOLO
    except ImportError as exc:
        raise SystemExit("Install ultralytics before training: pip install ultralytics") from exc

    model = YOLO(str(args.weights))
    model.train(
        data=str(args.data),
        imgsz=args.imgsz,
        epochs=args.epochs,
        batch=args.batch,
        workers=args.workers,
        project=str(args.project),
        name=args.name,
        device=args.device,
        seed=args.seed,
        deterministic=True,
        patience=35,
        cache="disk",
        degrees=8.0,
        translate=0.08,
        scale=0.30,
        shear=2.0,
        perspective=0.0005,
        hsv_h=0.03,
        hsv_s=0.40,
        hsv_v=0.40,
        mosaic=0.35,
        close_mosaic=10,
    )


if __name__ == "__main__":
    main()
