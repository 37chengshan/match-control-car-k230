import hashlib
import json
from pathlib import Path


IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".bmp"}
DEFAULT_CLASS_COUNT = 2


def yolo_label_path_for_image(image_path):
    image_path = Path(image_path)
    parts = list(image_path.parts)
    try:
        images_index = parts.index("images")
    except ValueError as exc:
        raise ValueError("image path must include an images/<split> segment") from exc

    parts[images_index] = "labels"
    return Path(*parts).with_suffix(".txt")


def iter_dataset_images(dataset_root):
    dataset_root = Path(dataset_root)
    images_root = dataset_root / "images"
    if not images_root.exists():
        return
    for image_path in images_root.rglob("*"):
        if image_path.is_file() and image_path.suffix.lower() in IMAGE_EXTENSIONS:
            yield image_path


def _label_issue_for_line(label_path, line_number, line, class_count):
    parts = line.split()
    if len(parts) != 5:
        return "bad_label_fields:%s:%d" % (_relative_label(label_path), line_number)

    try:
        class_id = int(parts[0])
    except ValueError:
        return "bad_class:%s:%d:%s" % (_relative_label(label_path), line_number, parts[0])

    if class_id < 0 or class_id >= class_count:
        return "bad_class:%s:%d:%d" % (_relative_label(label_path), line_number, class_id)

    try:
        values = [float(v) for v in parts[1:]]
    except ValueError:
        return "bad_box_number:%s:%d" % (_relative_label(label_path), line_number)

    if any(value < 0.0 or value > 1.0 for value in values):
        return "bad_box_range:%s:%d" % (_relative_label(label_path), line_number)

    if values[2] <= 0.0 or values[3] <= 0.0:
        return "bad_box_size:%s:%d" % (_relative_label(label_path), line_number)

    return None


def _relative_label(path):
    path = Path(path)
    parts = list(path.parts)
    if "labels" in parts:
        return Path(*parts[parts.index("labels") :]).as_posix()
    if "images" in parts:
        return Path(*parts[parts.index("images") :]).as_posix()
    return path.as_posix()


def collect_dataset_issues(dataset_root, class_count=DEFAULT_CLASS_COUNT):
    issues = []
    seen_images = set()
    for image_path in iter_dataset_images(dataset_root):
        seen_images.add(image_path.relative_to(Path(dataset_root)).as_posix())
        label_path = yolo_label_path_for_image(image_path)
        if not label_path.exists():
            issues.append("missing_label:%s" % _relative_label(image_path))
            continue

        text = label_path.read_text(encoding="utf-8").strip()
        if not text:
            issues.append("empty_label:%s" % _relative_label(label_path))
            continue

        for line_number, line in enumerate(text.splitlines(), start=1):
            line = line.strip()
            if not line:
                continue
            issue = _label_issue_for_line(label_path, line_number, line, class_count)
            if issue:
                issues.append(issue)
        class_ids = []
        for line in text.splitlines():
            try:
                class_ids.append(int(line.split()[0]))
            except (ValueError, IndexError):
                pass
        if sorted(class_ids) != list(range(class_count)):
            issues.append("class_set:%s:%s" % (_relative_label(label_path), sorted(class_ids)))

    labels_root = Path(dataset_root) / "labels"
    if labels_root.exists():
        for label_path in labels_root.rglob("*.txt"):
            relative = label_path.relative_to(Path(dataset_root)).as_posix()
            matching = relative.replace("labels/", "images/", 1)[:-4]
            if not any((Path(dataset_root) / (matching + ext)).exists() for ext in IMAGE_EXTENSIONS):
                issues.append("orphan_label:%s" % relative)
    return issues


def collect_provenance_issues(dataset_root, manifest_path=None):
    dataset_root = Path(dataset_root).resolve()
    manifest_path = Path(manifest_path or dataset_root / "manifest.json")
    if not manifest_path.exists():
        return ["missing_manifest:%s" % manifest_path.as_posix()]
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return ["bad_manifest:%s" % exc]

    issues = []
    source_dir = Path(manifest.get("source_dir", "")).resolve()
    records = manifest.get("samples", [])
    image_records = {}
    source_splits = {}
    for record in records:
        relative_image = record.get("image", "")
        if relative_image in image_records:
            issues.append("duplicate_manifest_image:%s" % relative_image)
        image_records[relative_image] = record
        image_path = dataset_root / relative_image
        label_path = dataset_root / record.get("label", "")
        if not image_path.is_file():
            issues.append("manifest_missing_image:%s" % relative_image)
        if not label_path.is_file():
            issues.append("manifest_missing_label:%s" % record.get("label", ""))
        recorded_source_path = Path(record.get("source_path", "")).resolve()
        source_path = recorded_source_path
        if not source_path.is_file():
            relocated_source_path = source_dir / recorded_source_path.name
            if relocated_source_path.is_file():
                source_path = relocated_source_path.resolve()
        try:
            source_path.relative_to(source_dir)
        except ValueError:
            issues.append("external_source:%s" % source_path.as_posix())
        if not source_path.is_file():
            issues.append("missing_source:%s" % source_path.as_posix())
        elif hashlib.sha256(source_path.read_bytes()).hexdigest() != record.get("source_sha256"):
            issues.append("source_hash_mismatch:%s" % source_path.name)
        source_splits.setdefault(record.get("source_sha256"), set()).add(record.get("split"))

    for source_hash, splits in source_splits.items():
        if len(splits) != 1:
            issues.append("source_split_leak:%s:%s" % (source_hash, sorted(splits)))
    actual_images = {path.relative_to(dataset_root).as_posix() for path in iter_dataset_images(dataset_root)}
    expected_images = set(image_records)
    for relative in sorted(actual_images - expected_images):
        issues.append("untracked_image:%s" % relative)
    for relative in sorted(expected_images - actual_images):
        issues.append("manifest_only_image:%s" % relative)
    return issues
