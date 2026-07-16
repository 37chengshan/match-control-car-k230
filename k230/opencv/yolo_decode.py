"""YOLO11n output decoder for K230 kmodel inference.

Handles the raw ``[1, 6, N]`` tensor from the nncase-compiled kmodel and
produces clean detections with confidence filtering and NMS.

Model output layout (per anchor):
  rows 0-3 : cx, cy, w, h   (416-scale pixels, center format)
  row  4   : target_paper  confidence  (already post-sigmoid)
  row  5   : target_center confidence  (already post-sigmoid)
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import cv2
import numpy as np


@dataclass
class YOLODetection:
    """Single YOLO detection in 416x416 coordinate space."""

    class_id: int
    class_name: str
    confidence: float
    xyxy: tuple[float, float, float, float]

    def contains_point(self, x: float, y: float) -> bool:
        x1, y1, x2, y2 = self.xyxy
        return x1 <= x <= x2 and y1 <= y <= y2


CLASS_NAMES: dict[int, str] = {0: "target_paper", 1: "target_center"}


def _xywh_to_xyxy(boxes: np.ndarray) -> np.ndarray:
    """Convert center-format (cx, cy, w, h) to corner-format (x1, y1, x2, y2)."""
    out = np.empty_like(boxes)
    out[:, 0] = boxes[:, 0] - boxes[:, 2] / 2.0
    out[:, 1] = boxes[:, 1] - boxes[:, 3] / 2.0
    out[:, 2] = boxes[:, 0] + boxes[:, 2] / 2.0
    out[:, 3] = boxes[:, 1] + boxes[:, 3] / 2.0
    return out


def decode_yolo11n(
    output: np.ndarray,
    conf_threshold: float = 0.10,
    iou_threshold: float = 0.5,
    class_names: dict[int, str] | None = None,
    input_size: int = 416,
) -> list[YOLODetection]:
    """Decode raw YOLO11n kmodel output into filtered detections.

    Parameters
    ----------
    output : np.ndarray
        Raw kmodel output, shape ``[1, 6, N]`` or ``[6, N]``.
    conf_threshold : float
        Minimum class confidence to keep.
    iou_threshold : float
        NMS IoU threshold.
    class_names : dict, optional
        Mapping from class id to name.  Defaults to ``CLASS_NAMES``.

    Returns
    -------
    list[YOLODetection]
        Detections sorted by confidence (descending).
    """
    if class_names is None:
        class_names = CLASS_NAMES

    data = np.asarray(output, dtype=np.float32)
    if data.ndim == 3:
        data = data[0]  # [1, 6, N] -> [6, N]
    if data.shape[0] < 6:
        raise ValueError(f"expected >= 6 rows, got shape {data.shape}")

    boxes_xywh = data[:4].T  # [N, 4]
    class_scores = data[4 : 4 + len(class_names)].T  # [N, C]
    num_classes = class_scores.shape[1]

    boxes_xyxy = _xywh_to_xyxy(boxes_xywh)

    all_detections: list[YOLODetection] = []
    for class_id in range(num_classes):
        scores = class_scores[:, class_id]
        mask = scores > conf_threshold
        if not mask.any():
            continue
        class_boxes = boxes_xyxy[mask]
        class_scores_filtered = scores[mask]

        # cv2.dnn.NMSBoxes expects [x, y, w, h] format, not [x1, y1, x2, y2].
        nms_boxes = np.empty_like(class_boxes)
        nms_boxes[:, 0] = class_boxes[:, 0]
        nms_boxes[:, 1] = class_boxes[:, 1]
        nms_boxes[:, 2] = class_boxes[:, 2] - class_boxes[:, 0]
        nms_boxes[:, 3] = class_boxes[:, 3] - class_boxes[:, 1]
        indices = cv2.dnn.NMSBoxes(
            bboxes=nms_boxes.tolist(),
            scores=class_scores_filtered.tolist(),
            score_threshold=conf_threshold,
            nms_threshold=iou_threshold,
        )
        if len(indices) == 0:
            continue
        if isinstance(indices, np.ndarray):
            indices = indices.flatten().tolist()

        for idx in indices:
            all_detections.append(
                YOLODetection(
                    class_id=class_id,
                    class_name=class_names.get(class_id, f"class_{class_id}"),
                    confidence=float(class_scores_filtered[idx]),
                    xyxy=tuple(float(v) for v in class_boxes[idx]),
                )
            )

    all_detections.sort(key=lambda d: d.confidence, reverse=True)
    return all_detections


def select_geometry_consistent_pair(
    detections: list[YOLODetection],
) -> tuple[Optional[YOLODetection], Optional[YOLODetection]]:
    """Select the best target_paper + target_center pair.

    Strategy (from evaluate_local_model.py):
      1. Pick the highest-confidence ``target_center`` (class 1).
      2. Find the highest-confidence ``target_paper`` (class 0) whose
         bounding box contains that center point.

    Returns ``(paper, center)`` or ``(None, None)`` if no valid pair.
    """
    centers = [d for d in detections if d.class_id == 1]
    papers = [d for d in detections if d.class_id == 0]

    if not centers:
        return None, None

    center = max(centers, key=lambda d: d.confidence)
    cx = (center.xyxy[0] + center.xyxy[2]) / 2.0
    cy = (center.xyxy[1] + center.xyxy[3]) / 2.0

    containing = [p for p in papers if p.contains_point(cx, cy)]
    if not containing:
        return None, center

    paper = max(containing, key=lambda d: d.confidence)
    return paper, center


def scale_detections(
    detections: list[YOLODetection],
    scale_x: float,
    scale_y: float,
) -> list[YOLODetection]:
    """Scale detection coordinates from model space to frame space."""
    scaled = []
    for det in detections:
        x1, y1, x2, y2 = det.xyxy
        scaled.append(
            YOLODetection(
                class_id=det.class_id,
                class_name=det.class_name,
                confidence=det.confidence,
                xyxy=(x1 * scale_x, y1 * scale_y, x2 * scale_x, y2 * scale_y),
            )
        )
    return scaled
