import argparse
from pathlib import Path

from dataset_tools import collect_dataset_issues, collect_provenance_issues


def main():
    parser = argparse.ArgumentParser(description="Validate YOLO labels and provenance.")
    parser.add_argument(
        "--dataset",
        default=Path(__file__).resolve().parents[1] / "data" / "local_target_v2",
        type=Path,
        help="Dataset root containing images/ and labels/.",
    )
    parser.add_argument("--class-count", default=2, type=int)
    parser.add_argument("--skip-provenance", action="store_true")
    args = parser.parse_args()

    issues = collect_dataset_issues(args.dataset, class_count=args.class_count)
    if not args.skip_provenance:
        issues.extend(collect_provenance_issues(args.dataset))
    if issues:
        print("Dataset issues:")
        for issue in issues:
            print("  " + issue)
        raise SystemExit(1)

    print("OK: dataset labels passed validation")


if __name__ == "__main__":
    main()
