import argparse
import csv
import hashlib
import random
import shutil
from pathlib import Path


IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}
DEFAULT_AGENT_NAMES = ("agent_a", "agent_b", "agent_c")


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def find_agent_samples(dataset_root, agent_names):
    samples = []
    for agent_name in agent_names:
        agent_root = dataset_root / agent_name
        image_root = agent_root / "images_raw"
        label_root = agent_root / "labels_raw"
        if not image_root.exists():
            continue
        for image_path in sorted(image_root.iterdir()):
            if not image_path.is_file() or image_path.suffix.lower() not in IMAGE_EXTENSIONS:
                continue
            label_path = label_root / (image_path.stem + ".txt")
            if not label_path.exists():
                continue
            if not label_path.read_text(encoding="utf-8").strip():
                continue
            samples.append(
                {
                    "agent": agent_name,
                    "image": image_path,
                    "label": label_path,
                    "hash": sha256_file(image_path),
                }
            )
    return samples


def split_samples(samples, seed=20260630):
    rng = random.Random(seed)
    deduped = {}
    for sample in samples:
        deduped.setdefault(sample["hash"], sample)
    unique = list(deduped.values())
    rng.shuffle(unique)

    total = len(unique)
    train_count = int(total * 0.7)
    val_count = int(total * 0.2)

    split_rows = []
    for index, sample in enumerate(unique):
        if index < train_count:
            split = "train"
        elif index < train_count + val_count:
            split = "val"
        else:
            split = "test"
        split_rows.append((split, sample))
    return split_rows


def clear_split_outputs(dataset_root):
    for kind in ("images", "labels"):
        for split in ("train", "val", "test"):
            split_dir = dataset_root / kind / split
            split_dir.mkdir(parents=True, exist_ok=True)
            for path in split_dir.iterdir():
                if path.name == ".gitkeep":
                    continue
                if path.is_file():
                    path.unlink()


def copy_split_outputs(dataset_root, split_rows):
    rows = []
    counters = {"train": 0, "val": 0, "test": 0}
    for split, sample in split_rows:
        counters[split] += 1
        name = "%s_%03d%s" % (split, counters[split], sample["image"].suffix.lower())
        label_name = Path(name).with_suffix(".txt").name
        image_dest = dataset_root / "images" / split / name
        label_dest = dataset_root / "labels" / split / label_name
        shutil.copy2(sample["image"], image_dest)
        shutil.copy2(sample["label"], label_dest)
        rows.append(
            {
                "split": split,
                "image": image_dest.relative_to(dataset_root).as_posix(),
                "label": label_dest.relative_to(dataset_root).as_posix(),
                "source_agent": sample["agent"],
                "source_file": sample["image"].name,
                "sha256": sample["hash"],
            }
        )
    return rows


def write_manifest(dataset_root, rows):
    manifest = dataset_root / "agent_merge_manifest.csv"
    with open(manifest, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=("split", "image", "label", "source_agent", "source_file", "sha256"),
        )
        writer.writeheader()
        writer.writerows(rows)
    return manifest


def main():
    parser = argparse.ArgumentParser(description="Merge agent-labeled raw images into YOLO splits.")
    parser.add_argument(
        "--dataset",
        default=Path(__file__).resolve().parents[1] / "data" / "target_v1",
        type=Path,
    )
    parser.add_argument("--agents", nargs="*", default=list(DEFAULT_AGENT_NAMES))
    parser.add_argument("--seed", type=int, default=20260630)
    parser.add_argument("--min-images", type=int, default=50)
    args = parser.parse_args()

    samples = find_agent_samples(args.dataset, args.agents)
    split_rows = split_samples(samples, seed=args.seed)
    if len(split_rows) < args.min_images:
        raise SystemExit(
            "Only %d labeled unique images found; need at least %d."
            % (len(split_rows), args.min_images)
        )

    clear_split_outputs(args.dataset)
    manifest_rows = copy_split_outputs(args.dataset, split_rows)
    manifest = write_manifest(args.dataset, manifest_rows)
    print("OK: merged %d images" % len(manifest_rows))
    print("Manifest:", manifest)


if __name__ == "__main__":
    main()
