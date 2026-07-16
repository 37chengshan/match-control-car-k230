"""High-rate OpenCV target detector for the Debian K230 image.

The CanMV implementation remains in ``target_detect.py``.  This module ports
the same evidence chain to OpenCV: dark-frame geometry, perspective
normalisation, red-ring radial evidence, temporal tracking, and optional
preview/PWM outputs.
"""

from __future__ import annotations

import argparse
import json
import threading
import time
from collections import deque
from dataclasses import dataclass, replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Optional, Sequence

import cv2
import numpy as np


Point = tuple[int, int]


def _capture_input_color(source: Any) -> str:
    """K230 numeric camera indices emit RGB; OpenCV files/videos emit BGR."""

    return "rgb" if isinstance(source, int) else "bgr"


@dataclass
class DetectorConfig:
    paper_width_mm: float = 210.0
    paper_height_mm: float = 297.0
    black_border_mm: float = 20.0
    ring_diameters_mm: tuple[float, ...] = (200.0, 160.0, 120.0, 80.0, 40.0)
    detect_size: int = 400
    min_area_ratio: float = 0.015
    max_area_ratio: float = 0.999
    min_width: int = 35
    min_height: int = 45
    min_fill: float = 0.28
    min_frame_aspect: float = 1.06
    max_side_ratio: float = 14.0
    black_gray_max: int = 105
    black_sat_min: int = 0
    red_sat_min: int = 55
    red_value_min: int = 45
    ring_sector_count: int = 32
    ring_radius_count: int = 32
    ring_min_coverage: float = 0.16
    ring_min_bands: int = 2
    ring_min_sectors: int = 8
    gray_ring_min_bands: int = 3
    gray_ring_min_sectors: int = 24
    morph_kernel: int = 3


@dataclass
class TargetDetection:
    quad: Optional[np.ndarray]
    bbox: Optional[tuple[int, int, int, int]]
    center: Point
    frame_valid: bool
    center_source: str
    evidence_source: str
    red_valid: bool
    red_score: float
    red_bands: int
    red_sectors: int
    quad_area: float
    confidence: float

    @property
    def ok(self) -> bool:
        return self.red_valid

    def as_dict(self, image_size: tuple[int, int]) -> dict[str, Any]:
        width, height = image_size
        bbox = self.bbox or (None, None, None, None)
        return {
            "ok": self.ok,
            "frame_ok": self.frame_valid,
            "center_source": self.center_source,
            "evidence_source": self.evidence_source,
            "cx": int(self.center[0]),
            "cy": int(self.center[1]),
            "x": int(bbox[0]) if bbox[0] is not None else None,
            "y": int(bbox[1]) if bbox[1] is not None else None,
            "w": int(bbox[2]) if bbox[2] is not None else None,
            "h": int(bbox[3]) if bbox[3] is not None else None,
            "confidence": round(float(self.confidence), 4),
            "red_bands": int(self.red_bands),
            "red_sectors": int(self.red_sectors),
            "error_x": int(self.center[0] - width / 2),
            "error_y": int(self.center[1] - height / 2),
        }


def _detection_rank(
    detection: TargetDetection, image_area: float
) -> tuple[bool, float, float]:
    area_ratio = min(1.0, detection.quad_area / max(float(image_area), 1.0))
    compact_confidence = float(detection.confidence) - 0.06 * area_ratio
    return detection.red_valid, compact_confidence, -float(detection.quad_area)


def _padded_roi(
    detection: TargetDetection,
    frame_shape: Sequence[int],
    padding: float,
) -> Optional[tuple[int, int, int, int]]:
    if not detection.frame_valid or detection.bbox is None:
        return None
    frame_height, frame_width = int(frame_shape[0]), int(frame_shape[1])
    x, y, width, height = detection.bbox
    pad_x = int(round(width * max(0.0, padding)))
    pad_y = int(round(height * max(0.0, padding)))
    x0 = max(0, x - pad_x)
    y0 = max(0, y - pad_y)
    x1 = min(frame_width, x + width + pad_x)
    y1 = min(frame_height, y + height + pad_y)
    if x1 - x0 < 16 or y1 - y0 < 16:
        return None
    return x0, y0, x1, y1


def _offset_detection(
    detection: TargetDetection, offset_x: int, offset_y: int
) -> TargetDetection:
    offset = np.array([offset_x, offset_y], dtype=np.float32)
    quad = detection.quad + offset if detection.quad is not None else None
    bbox = detection.bbox
    if bbox is not None:
        bbox = (bbox[0] + offset_x, bbox[1] + offset_y, bbox[2], bbox[3])
    return replace(
        detection,
        quad=quad,
        bbox=bbox,
        center=(detection.center[0] + offset_x, detection.center[1] + offset_y),
    )


def _frame_boundary_touches(
    detection: TargetDetection, image_size: tuple[int, int]
) -> int:
    if detection.bbox is None:
        return 0
    image_width, image_height = image_size
    x, y, width, height = detection.bbox
    return sum(
        (
            x <= 0,
            y <= 0,
            x + width >= image_width,
            y + height >= image_height,
        )
    )


def _order_quad(points: np.ndarray) -> np.ndarray:
    points = np.asarray(points, dtype=np.float32).reshape(4, 2)
    center = points.mean(axis=0)
    angles = np.arctan2(points[:, 1] - center[1], points[:, 0] - center[0])
    ordered = points[np.argsort(angles)]
    # The perspective transform only needs a cyclic order.  Rotate the list
    # to a stable first corner without relying on sum/difference corner tests,
    # which duplicate points for diamond-shaped targets near 45 degrees.
    start = int(np.argmin(ordered.sum(axis=1)))
    ordered = np.roll(ordered, -start, axis=0)
    if len({tuple(p) for p in ordered}) != 4 or abs(cv2.contourArea(ordered)) < 1.0:
        raise ValueError("degenerate quadrilateral")
    return ordered


def _polygon_area(quad: np.ndarray) -> float:
    return float(abs(cv2.contourArea(np.asarray(quad, dtype=np.float32))))


def _angle_cosine(quad: np.ndarray, index: int) -> float:
    p0 = quad[(index - 1) % 4] - quad[index]
    p1 = quad[(index + 1) % 4] - quad[index]
    denom = float(np.linalg.norm(p0) * np.linalg.norm(p1))
    return abs(float(np.dot(p0, p1)) / max(denom, 1e-6))


def _sample_mask(mask: np.ndarray, xy: np.ndarray) -> np.ndarray:
    x = np.clip(np.rint(xy[..., 0]).astype(np.int32), 0, mask.shape[1] - 1)
    y = np.clip(np.rint(xy[..., 1]).astype(np.int32), 0, mask.shape[0] - 1)
    return mask[y, x] > 0


def _radial_sample_indices(
    canonical_size: int,
    radii: np.ndarray,
    angle_count: int,
    offsets: Sequence[float],
) -> tuple[np.ndarray, np.ndarray]:
    center = np.array([(canonical_size - 1) / 2.0] * 2, dtype=np.float32)
    angles = np.arange(angle_count, dtype=np.float32) * (2.0 * np.pi / angle_count)
    directions = np.stack([np.cos(angles), np.sin(angles)], axis=1)
    sample_radii = radii[:, None] + np.asarray(offsets, dtype=np.float32)[None, :]
    points = center[None, None, None, :] + sample_radii[:, :, None, None] * directions[None, None, :, :]
    x = np.clip(np.rint(points[..., 0]).astype(np.int32), 0, canonical_size - 1)
    y = np.clip(np.rint(points[..., 1]).astype(np.int32), 0, canonical_size - 1)
    return x, y


class OpenCVTargetDetector:
    """Detect a black target frame and validate its red concentric rings."""

    def __init__(self, config: Optional[DetectorConfig] = None):
        self.config = config or DetectorConfig()
        k = max(1, int(self.config.morph_kernel))
        self.kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
        self._canonical_size = 240
        self._red_radii = np.linspace(
            12.0, self._canonical_size * 0.44, self.config.ring_radius_count
        ).astype(np.float32)
        self._red_sample_x, self._red_sample_y = _radial_sample_indices(
            self._canonical_size,
            self._red_radii,
            self.config.ring_sector_count,
            (-2.0, 0.0, 2.0),
        )
        self._gray_radii = np.linspace(12.0, 105.0, 48).astype(np.float32)
        self._gray_sample_x, self._gray_sample_y = _radial_sample_indices(
            self._canonical_size,
            self._gray_radii,
            48,
            (-2.0, -1.0, 0.0, 1.0, 2.0),
        )

    def _resize(self, frame: np.ndarray) -> tuple[np.ndarray, float]:
        h, w = frame.shape[:2]
        limit = max(32, int(self.config.detect_size))
        scale = min(1.0, limit / float(max(h, w)))
        if abs(scale - 1.0) < 1e-3:
            return frame, 1.0
        size = (max(1, int(round(w * scale))), max(1, int(round(h * scale))))
        # INTER_AREA is visually excellent but disproportionately expensive on
        # the K230 CPU.  Bilinear filtering preserves the thin printed rings
        # while keeping live downscaling substantially cheaper.
        return cv2.resize(frame, size, interpolation=cv2.INTER_LINEAR), scale

    def _masks(self, frame: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
        black = cv2.inRange(gray, 0, self.config.black_gray_max)
        # Low value is the primary signal; a small close bridges tape seams.
        black = cv2.morphologyEx(black, cv2.MORPH_CLOSE, self.kernel)
        black = cv2.morphologyEx(black, cv2.MORPH_OPEN, self.kernel)

        red1 = cv2.inRange(
            hsv,
            np.array([0, self.config.red_sat_min, self.config.red_value_min], np.uint8),
            np.array([12, 255, 255], np.uint8),
        )
        red2 = cv2.inRange(
            hsv,
            np.array([168, self.config.red_sat_min, self.config.red_value_min], np.uint8),
            np.array([179, 255, 255], np.uint8),
        )
        red = cv2.bitwise_or(red1, red2)
        # Keep thin printed rings: only a light close, never an opening here.
        red = cv2.morphologyEx(red, cv2.MORPH_CLOSE, self.kernel)
        return black, red

    def _frame_candidates(self, black: np.ndarray) -> list[np.ndarray]:
        image_area = black.shape[0] * black.shape[1]
        contours, _ = cv2.findContours(black, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
        candidates: list[tuple[float, np.ndarray]] = []
        for contour in contours:
            area = cv2.contourArea(contour)
            if area < image_area * self.config.min_area_ratio:
                continue
            if area > image_area * self.config.max_area_ratio:
                continue
            perimeter = cv2.arcLength(contour, True)
            if perimeter <= 0:
                continue
            approx = cv2.approxPolyDP(contour, 0.035 * perimeter, True)
            if len(approx) == 4 and cv2.isContourConvex(approx):
                quad_points = approx.reshape(4, 2)
            else:
                # Dark red outer rings can touch the black tape in low light,
                # producing one non-convex contour.  minAreaRect recovers the
                # enclosing frame; red/concentric evidence still validates it.
                rect = cv2.minAreaRect(contour)
                if rect[1][0] < 8 or rect[1][1] < 8:
                    continue
                quad_points = cv2.boxPoints(rect)
            try:
                quad = _order_quad(quad_points)
            except ValueError:
                continue
            x, y, w, h = cv2.boundingRect(quad.astype(np.float32))
            if w < self.config.min_width or h < self.config.min_height:
                continue
            border_margin = 0
            border_touches = sum(
                (
                    x <= border_margin,
                    y <= border_margin,
                    x + w >= black.shape[1] - border_margin,
                    y + h >= black.shape[0] - border_margin,
                )
            )
            if border_touches >= 3 and _polygon_area(quad) >= image_area * 0.85:
                # A merged dark-background contour commonly collapses to the
                # full camera boundary.  It can contain circular texture, but
                # it is not a measured target frame.
                continue
            fill = area / float(max(w * h, 1))
            if fill < self.config.min_fill:
                continue
            sides = np.linalg.norm(np.roll(quad, -1, axis=0) - quad, axis=1)
            if sides.min() < 8 or sides.max() / max(sides.min(), 1e-6) > self.config.max_side_ratio:
                continue
            opposite_a = float((sides[0] + sides[2]) * 0.5)
            opposite_b = float((sides[1] + sides[3]) * 0.5)
            frame_aspect = max(opposite_a, opposite_b) / max(
                min(opposite_a, opposite_b), 1e-6
            )
            if (
                frame_aspect < self.config.min_frame_aspect
                and area < image_area * 0.35
            ):
                continue
            if max(_angle_cosine(quad, i) for i in range(4)) > 0.72:
                continue
            candidates.append((area, quad))
        candidates.sort(key=lambda item: item[0], reverse=True)
        return [quad for _, quad in candidates[:12]]

    def _edge_contrast(self, black: np.ndarray, quad: np.ndarray) -> tuple[float, float]:
        edge_t = np.linspace(0.08, 0.92, 12, dtype=np.float32)
        starts = quad[:, None, :]
        ends = np.roll(quad, -1, axis=0)[:, None, :]
        edge_points = np.rint(
            starts * (1.0 - edge_t[None, :, None])
            + ends * edge_t[None, :, None]
        ).astype(np.int32).reshape(-1, 2)
        edge_valid = (
            (edge_points[:, 0] >= 0)
            & (edge_points[:, 0] < black.shape[1])
            & (edge_points[:, 1] >= 0)
            & (edge_points[:, 1] < black.shape[0])
        )
        edge_hits = float(
            np.count_nonzero(
                black[edge_points[edge_valid, 1], edge_points[edge_valid, 0]]
            )
        ) / float(max(1, len(edge_points)))
        center = quad.mean(axis=0)
        offsets = np.linspace(-0.35, 0.35, 5, dtype=np.float32)
        u, v = np.meshgrid(offsets, offsets, indexing="ij")
        interior = np.rint(
            center
            + u[..., None] * (quad[1] - quad[0])
            + v[..., None] * (quad[3] - quad[0])
        ).astype(np.int32).reshape(-1, 2)
        interior_valid = (
            (interior[:, 0] >= 0)
            & (interior[:, 0] < black.shape[1])
            & (interior[:, 1] >= 0)
            & (interior[:, 1] < black.shape[0])
        )
        interior_hits = float(
            np.count_nonzero(
                black[interior[interior_valid, 1], interior[interior_valid, 0]]
            )
        ) / float(max(1, len(interior)))
        return edge_hits, interior_hits

    def _red_evidence(
        self, red: np.ndarray, quad: np.ndarray
    ) -> tuple[bool, float, int, int, Optional[np.ndarray]]:
        canonical_size = self._canonical_size
        dst = np.float32(
            [[0, 0], [canonical_size - 1, 0], [canonical_size - 1, canonical_size - 1], [0, canonical_size - 1]]
        )
        matrix = cv2.getPerspectiveTransform(quad.astype(np.float32), dst)
        canonical = cv2.warpPerspective(red, matrix, (canonical_size, canonical_size), flags=cv2.INTER_NEAREST)
        all_hits = (canonical[self._red_sample_y, self._red_sample_x] > 0).any(axis=1)
        accepted_indices = np.flatnonzero(
            all_hits.mean(axis=1) >= self.config.ring_min_coverage
        )
        accepted = self._red_radii[accepted_indices]
        sector_bits = (
            all_hits[accepted_indices].any(axis=0)
            if accepted_indices.size
            else np.zeros(self.config.ring_sector_count, dtype=bool)
        )
        bands = 0
        previous = -1000.0
        for radius in accepted.tolist():
            if radius - previous > (canonical_size * 0.055):
                bands += 1
            previous = radius
        sectors = int(sector_bits.sum())
        valid = bands >= self.config.ring_min_bands and sectors >= self.config.ring_min_sectors
        score = min(1.0, (bands / 4.0) * 0.62 + (sectors / self.config.ring_sector_count) * 0.38)
        measured_center: Optional[np.ndarray] = None
        if valid:
            moments = cv2.moments(canonical, binaryImage=True)
            if moments["m00"] > 0:
                canonical_center = np.float32(
                    [[[moments["m10"] / moments["m00"], moments["m01"] / moments["m00"]]]]
                )
                measured_center = cv2.perspectiveTransform(
                    canonical_center, np.linalg.inv(matrix)
                )[0, 0]
        return valid, score, bands, sectors, measured_center

    def _grayscale_ring_evidence(
        self, frame: np.ndarray, quad: np.ndarray
    ) -> tuple[bool, float, int, int]:
        """Validate low-saturation rings using radial edge coverage.

        The work stays on a 240x240 perspective-normalised crop.  Unlike
        HoughCircles, this vectorised sampling is fast enough for the K230 CPU
        and still checks the defining property: several separated circular
        edge bands covering many angles around the frame centre.
        """
        canonical_size = self._canonical_size
        dst = np.float32(
            [[0, 0], [canonical_size - 1, 0],
             [canonical_size - 1, canonical_size - 1], [0, canonical_size - 1]]
        )
        matrix = cv2.getPerspectiveTransform(quad.astype(np.float32), dst)
        canonical = cv2.warpPerspective(
            frame, matrix, (canonical_size, canonical_size), flags=cv2.INTER_LINEAR
        )
        gray = cv2.cvtColor(canonical, cv2.COLOR_BGR2GRAY)
        gray = cv2.GaussianBlur(gray, (3, 3), 0.8)
        edges = cv2.Canny(gray, 28, 84)
        angle_count = 48
        all_hits = (edges[self._gray_sample_y, self._gray_sample_x] > 0).any(axis=1)
        coverages = all_hits.mean(axis=1)
        samples = [
            (float(radius), float(coverages[index]), all_hits[index])
            for index, radius in enumerate(self._gray_radii)
        ]

        # Ring edges can make broad plateaus in the tolerance band.  Select
        # local coverage maxima, then suppress peaks that belong to the same
        # physical ring instead of treating the whole plateau as one band.
        peak_indices = []
        for index, (_, coverage, _) in enumerate(samples):
            if coverage < 0.18:
                continue
            left = max(0, index - 2)
            right = min(len(samples), index + 3)
            if coverage >= max(samples[i][1] for i in range(left, right)):
                peak_indices.append(index)
        peak_indices.sort(key=lambda index: samples[index][1], reverse=True)
        selected = []
        for index in peak_indices:
            radius = samples[index][0]
            if all(abs(radius - samples[other][0]) >= 9.0 for other in selected):
                selected.append(index)
            if len(selected) >= 8:
                break

        sector_hits = np.zeros(angle_count, dtype=bool)
        hit_total = 0
        for index in selected:
            sector_hits |= samples[index][2]
            hit_total += int(samples[index][2].sum())
        bands = len(selected)
        sectors = int(round(sector_hits.sum() * self.config.ring_sector_count / angle_count))
        valid = (
            bands >= self.config.gray_ring_min_bands
            and sectors >= self.config.gray_ring_min_sectors
        )
        score = min(1.0, bands * 0.14 + sectors * 0.012 + hit_total * 0.0008)
        return valid, score, bands, sectors

    def _ring_center_evidence(
        self, red: np.ndarray
    ) -> Optional[tuple[np.ndarray, float, int]]:
        """Find a shared center from several red ellipse contours.

        This is a cheap fallback for close views where part of the black frame
        lies outside the image.  Each printed ring normally contributes an
        inner and outer contour, so near-identical radii are collapsed before
        requiring at least three genuinely different concentric bands.
        """
        contours, _ = cv2.findContours(red, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
        height, width = red.shape[:2]
        min_dim = float(min(height, width))
        center_tolerance = max(7.0, min_dim * 0.04)
        radius_gap = max(3.5, min_dim * 0.012)
        ellipses: list[tuple[np.ndarray, float, float]] = []
        for contour in sorted(contours, key=cv2.contourArea, reverse=True)[:24]:
            contour_area = cv2.contourArea(contour)
            if len(contour) < 5 or contour_area < 12.0:
                continue
            _, _, box_width, box_height = cv2.boundingRect(contour)
            box_minor, box_major = sorted((box_width, box_height))
            if box_minor < 6 or box_minor / max(box_major, 1) < 0.24:
                continue
            (cx, cy), (axis_a, axis_b), _ = cv2.fitEllipse(contour)
            minor, major = sorted((float(axis_a), float(axis_b)))
            if minor < 8.0 or major > max(height, width) * 1.25:
                continue
            aspect = minor / max(major, 1e-6)
            if aspect < 0.30:
                continue
            if not (-0.2 * width <= cx <= 1.2 * width and -0.2 * height <= cy <= 1.2 * height):
                continue
            ellipses.append((np.array([cx, cy], dtype=np.float32), (minor + major) * 0.25, aspect))

        best: Optional[tuple[tuple[int, int, float], np.ndarray, float, int]] = None
        for seed, _, _ in ellipses:
            cluster = [item for item in ellipses if np.linalg.norm(item[0] - seed) <= center_tolerance]
            radii = sorted(item[1] for item in cluster)
            distinct_radii: list[float] = []
            for radius in radii:
                if not distinct_radii or radius - distinct_radii[-1] >= radius_gap:
                    distinct_radii.append(radius)
            bands = len(distinct_radii)
            if bands < 3:
                continue
            centers = np.stack([item[0] for item in cluster])
            center = np.median(centers, axis=0).astype(np.float32)
            spread = float(np.median(np.linalg.norm(centers - center, axis=1)))
            mean_aspect = float(np.mean([item[2] for item in cluster]))
            score = min(1.0, bands * 0.14 + mean_aspect * 0.24 + max(0.0, 0.12 - spread * 0.01))
            rank = (bands, len(cluster), -spread)
            if best is None or rank > best[0]:
                best = (rank, center, score, bands)
        if best is None:
            return None
        return best[1], best[2], best[3]

    @staticmethod
    def _ring_only_detection(
        ring_center: tuple[np.ndarray, float, int], scale: float
    ) -> TargetDetection:
        center_small, ring_score, ring_bands = ring_center
        return TargetDetection(
            quad=None,
            bbox=None,
            center=(int(round(center_small[0] / scale)), int(round(center_small[1] / scale))),
            frame_valid=False,
            center_source="rings",
            evidence_source="ellipse",
            red_valid=True,
            red_score=ring_score,
            red_bands=ring_bands,
            red_sectors=0,
            quad_area=0.0,
            confidence=min(0.92, 0.48 + ring_bands * 0.08),
        )

    def detect(self, frame: np.ndarray) -> Optional[TargetDetection]:
        if frame is None or frame.size == 0:
            return None
        image, scale = self._resize(frame)
        black, red = self._masks(image)
        image_area = image.shape[0] * image.shape[1]
        best: Optional[TargetDetection] = None
        detections: list[TargetDetection] = []
        ring_anchors: list[np.ndarray] = []
        grayscale_fallbacks = 0
        for quad_small in self._frame_candidates(black):
            edge_ratio, interior_ratio = self._edge_contrast(black, quad_small)
            if edge_ratio < 0.22 or interior_ratio > 0.58:
                continue
            area = _polygon_area(quad_small)
            red_valid, red_score, bands, sectors, measured_center = self._red_evidence(red, quad_small)
            evidence_source = "red" if red_valid else "none"
            if (
                not red_valid
                and grayscale_fallbacks < 2
                and edge_ratio >= 0.35
                and interior_ratio <= 0.58
                and area <= image_area * 0.98
            ):
                grayscale_fallbacks += 1
                gray_valid, gray_score, gray_bands, gray_sectors = self._grayscale_ring_evidence(
                    image, quad_small
                )
                if gray_valid:
                    red_valid = True
                    evidence_source = "gray"
                    red_score = max(red_score, gray_score)
                    bands = gray_bands
                    sectors = gray_sectors
            center_small = quad_small.mean(axis=0)
            center_source = "frame"
            if red_valid and measured_center is not None:
                if cv2.pointPolygonTest(
                    quad_small.astype(np.float32),
                    (float(measured_center[0]), float(measured_center[1])),
                    False,
                ) >= 0:
                    center_small = measured_center
                    center_source = "rings"
            bbox_small = cv2.boundingRect(quad_small.astype(np.float32))
            confidence = min(
                1.0,
                0.30 * min(1.0, edge_ratio / 0.65)
                + 0.20 * max(0.0, 1.0 - interior_ratio)
                + 0.50 * red_score,
            )
            if not red_valid:
                confidence *= 0.55
            detection = TargetDetection(
                quad=(quad_small / scale).astype(np.float32),
                bbox=tuple(int(round(value / scale)) for value in bbox_small),
                center=(int(round(center_small[0] / scale)), int(round(center_small[1] / scale))),
                frame_valid=True,
                center_source=center_source,
                evidence_source=evidence_source,
                red_valid=red_valid,
                red_score=red_score,
                red_bands=bands,
                red_sectors=sectors,
                quad_area=area / max(scale * scale, 1e-6),
                confidence=confidence,
            )
            detections.append(detection)
            if (
                evidence_source == "red"
                and measured_center is not None
                and sectors >= max(16, self.config.ring_min_sectors * 2)
            ):
                ring_anchors.append(measured_center / scale)
        if detections:
            selection_pool = detections
            if ring_anchors:
                anchored = [
                    detection
                    for detection in detections
                    if detection.quad is not None
                    and any(
                        cv2.pointPolygonTest(
                            detection.quad.astype(np.float32),
                            (float(anchor[0]), float(anchor[1])),
                            False,
                        ) >= 0
                        for anchor in ring_anchors
                    )
                ]
                if anchored:
                    selection_pool = anchored
            best = max(
                selection_pool,
                key=lambda detection: _detection_rank(
                    detection, image_area / max(scale * scale, 1e-6)
                ),
            )
        if best is not None and best.red_valid:
            if _frame_boundary_touches(best, (frame.shape[1], frame.shape[0])) < 2:
                return best
            clipped_center = self._ring_center_evidence(red)
            if clipped_center is not None:
                return self._ring_only_detection(clipped_center, scale)
            return replace(
                best,
                quad=None,
                bbox=None,
                frame_valid=False,
                confidence=best.confidence * 0.75,
            )
        ring_center = self._ring_center_evidence(red)
        if ring_center is not None:
            return self._ring_only_detection(ring_center, scale)
        return best


class TargetTracker:
    def __init__(self, confirm_frames: int = 2, max_missed: int = 3, max_jump: int = 45, history_size: int = 5):
        self.confirm_frames = max(1, confirm_frames)
        self.max_missed = max(0, max_missed)
        self.max_jump = max(1, max_jump)
        self.history_size = max(1, history_size)
        self.pending: Optional[Point] = None
        self.pending_count = 0
        self.history: list[Point] = []
        self.missed = 0

    def clear(self) -> None:
        self.pending = None
        self.pending_count = 0
        self.history.clear()
        self.missed = 0

    def _filtered(self) -> Point:
        values = sorted(self.history)
        return (
            int(round(float(np.median([point[0] for point in values])))),
            int(round(float(np.median([point[1] for point in values])))),
        )

    def update(self, center: Optional[Sequence[int]]) -> Optional[Point]:
        if center is None:
            if self.history and self.missed < self.max_missed:
                self.missed += 1
                return self._filtered()
            self.clear()
            return None
        point = (int(center[0]), int(center[1]))
        self.missed = 0
        if self.history:
            last = self.history[-1]
            if (point[0] - last[0]) ** 2 + (point[1] - last[1]) ** 2 > self.max_jump ** 2:
                self.history.clear()
                self.pending = point
                self.pending_count = 1
                return None
            self.history.append(point)
            self.history = self.history[-self.history_size :]
            return self._filtered()
        if self.pending is not None:
            if (point[0] - self.pending[0]) ** 2 + (point[1] - self.pending[1]) ** 2 <= self.max_jump ** 2:
                first = self.pending
                self.pending = point
                self.pending_count += 1
                if self.pending_count >= self.confirm_frames:
                    self.history = [first, point]
                    return self._filtered()
            else:
                self.pending = point
                self.pending_count = 1
            return None
        self.pending, self.pending_count = point, 1
        return None


class MovingRate:
    """Thread-safe event rate measured over a short rolling time window."""

    def __init__(self, window_seconds: float = 2.0):
        self.window_seconds = max(0.1, float(window_seconds))
        self._timestamps: deque[float] = deque()
        self._lock = threading.Lock()

    def mark(self, timestamp: Optional[float] = None) -> float:
        timestamp = time.perf_counter() if timestamp is None else float(timestamp)
        with self._lock:
            self._timestamps.append(timestamp)
            cutoff = timestamp - self.window_seconds
            while len(self._timestamps) > 2 and self._timestamps[0] < cutoff:
                self._timestamps.popleft()
            return self._value_locked()

    def _value_locked(self) -> float:
        if len(self._timestamps) < 2:
            return 0.0
        elapsed = self._timestamps[-1] - self._timestamps[0]
        return (len(self._timestamps) - 1) / max(elapsed, 1e-9)

    def value(self) -> float:
        with self._lock:
            return self._value_locked()


@dataclass(frozen=True)
class FramePacket:
    frame: np.ndarray
    sequence: int
    captured_at: float
    dropped: int = 0


class LatestFrameBuffer:
    """One-slot fan-out buffer; every consumer independently skips old frames."""

    def __init__(self):
        self._condition = threading.Condition()
        self._latest: Optional[FramePacket] = None
        self._sequence = 0
        self._closed = False
        self._error: Optional[BaseException] = None

    def publish(
        self, frame: np.ndarray, captured_at: Optional[float] = None
    ) -> FramePacket:
        packet_time = time.perf_counter() if captured_at is None else float(captured_at)
        with self._condition:
            if self._closed:
                raise RuntimeError("cannot publish to a closed frame buffer")
            self._sequence += 1
            packet = FramePacket(frame, self._sequence, packet_time)
            self._latest = packet
            self._condition.notify_all()
            return packet

    def wait_next(
        self, after_sequence: int, timeout: Optional[float] = None
    ) -> Optional[FramePacket]:
        with self._condition:
            self._condition.wait_for(
                lambda: (
                    self._latest is not None
                    and self._latest.sequence > after_sequence
                )
                or self._closed,
                timeout=timeout,
            )
            if self._latest is None or self._latest.sequence <= after_sequence:
                return None
            packet = self._latest
            return replace(
                packet,
                dropped=max(0, packet.sequence - int(after_sequence) - 1),
            )

    def close(self, error: Optional[BaseException] = None) -> None:
        with self._condition:
            self._closed = True
            self._error = error
            self._condition.notify_all()

    @property
    def closed(self) -> bool:
        with self._condition:
            return self._closed

    @property
    def error(self) -> Optional[BaseException]:
        with self._condition:
            return self._error


class CameraCaptureWorker:
    """Continuously read the camera and overwrite a one-frame buffer.

    No VideoCapture properties are changed here.  In particular, the K230
    vvcam driver remains in its proven automatic negotiation mode.
    """

    def __init__(
        self,
        capture: Any,
        frames: Optional[LatestFrameBuffer] = None,
        max_failures: int = 500,
        max_frames: int = 0,
        input_color: str = "bgr",
    ):
        self.capture = capture
        self.frames = frames or LatestFrameBuffer()
        self.max_failures = max(1, int(max_failures))
        self.max_frames = max(0, int(max_frames))
        self.input_color = str(input_color).lower()
        if self.input_color not in ("bgr", "rgb"):
            raise ValueError("input_color must be 'bgr' or 'rgb'")
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._rate = MovingRate()
        self.frames_captured = 0
        self.read_failures = 0
        self.error: Optional[BaseException] = None

    @property
    def capture_fps(self) -> float:
        return self._rate.value()

    @property
    def is_alive(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self.is_alive:
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run, name="k230-camera-capture", daemon=True
        )
        self._thread.start()

    def _run(self) -> None:
        try:
            while not self._stop.is_set():
                ok, frame = self.capture.read()
                captured_at = time.perf_counter()
                if not ok or frame is None:
                    self.read_failures += 1
                    if self.read_failures >= self.max_failures:
                        raise RuntimeError(
                            "camera produced no frames; verify vvcam.service, /dev/video1, "
                            "the selected sensor scene, and automatic capture mode"
                        )
                    time.sleep(0.02)
                    continue
                self.read_failures = 0
                if self.input_color == "rgb":
                    frame = cv2.cvtColor(frame, cv2.COLOR_RGB2BGR)
                self.frames_captured += 1
                self._rate.mark(captured_at)
                self.frames.publish(frame, captured_at)
                if self.max_frames and self.frames_captured >= self.max_frames:
                    break
        except BaseException as exc:  # propagate worker failures to main
            self.error = exc
        finally:
            self.frames.close(self.error)

    def stop(self, timeout: float = 2.0) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=max(0.0, float(timeout)))
        if not self.frames.closed:
            self.frames.close(self.error)


@dataclass(frozen=True)
class DetectionSnapshot:
    detection: Optional[TargetDetection] = None
    locked: Optional[Point] = None
    frame_id: int = 0
    scan_mode: str = "startup"
    detect_fps: float = 0.0
    dropped_frames: int = 0
    detected_at: float = 0.0


class LatestDetectionState:
    """Small thread-safe handoff from the detector to preview/HTTP clients."""

    def __init__(self):
        self._lock = threading.Lock()
        self._snapshot = DetectionSnapshot()

    def publish(
        self,
        detection: Optional[TargetDetection],
        locked: Optional[Point],
        frame_id: int,
        scan_mode: str,
        detect_fps: float,
        dropped_frames: int = 0,
        detected_at: Optional[float] = None,
    ) -> DetectionSnapshot:
        snapshot = DetectionSnapshot(
            detection=detection,
            locked=locked,
            frame_id=int(frame_id),
            scan_mode=str(scan_mode),
            detect_fps=float(detect_fps),
            dropped_frames=max(0, int(dropped_frames)),
            detected_at=(
                time.perf_counter() if detected_at is None else float(detected_at)
            ),
        )
        with self._lock:
            self._snapshot = snapshot
        return snapshot

    def snapshot(self) -> DetectionSnapshot:
        with self._lock:
            return self._snapshot


class DetectionWorker:
    """Run target recognition on fresh frames without blocking camera capture."""

    def __init__(
        self,
        frames: LatestFrameBuffer,
        detector: Any,
        state: LatestDetectionState,
        tracker: Optional[TargetTracker] = None,
        gimbal: Optional["PwmGimbal"] = None,
        detect_every: int = 1,
        full_scan_every: int = 12,
        roi_padding: float = 0.35,
        max_detect_fps: float = 0.0,
    ):
        self.frames = frames
        self.detector = detector
        self.state = state
        self.tracker = tracker or TargetTracker()
        self.gimbal = gimbal
        self.detect_every = max(1, int(detect_every))
        self.full_scan_every = int(full_scan_every)
        self.roi_padding = max(0.0, float(roi_padding))
        self.max_detect_fps = max(0.0, float(max_detect_fps))
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._rate = MovingRate()
        self.frames_processed = 0
        self.dropped_frames = 0
        self.error: Optional[BaseException] = None

    @property
    def detect_fps(self) -> float:
        return self._rate.value()

    @property
    def is_alive(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self.is_alive:
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run, name="k230-target-detection", daemon=True
        )
        self._thread.start()

    def _run(self) -> None:
        last_seen_sequence = 0
        last_processed_sequence = 0
        last_detection: Optional[TargetDetection] = None
        last_full_scan = -1_000_000
        try:
            while not self._stop.is_set():
                packet = self.frames.wait_next(last_seen_sequence, timeout=0.2)
                if packet is None:
                    if self.frames.closed:
                        break
                    continue
                last_seen_sequence = packet.sequence

                # If capture is faster than requested cadence, wait for the
                # minimum sequence gap.  If detection is already behind, use
                # the newest frame immediately instead of adding more delay.
                if (
                    last_processed_sequence > 0
                    and packet.sequence - last_processed_sequence
                    < self.detect_every
                ):
                    continue

                self.dropped_frames += max(
                    0, packet.sequence - last_processed_sequence - 1
                )
                last_processed_sequence = packet.sequence
                started_at = time.perf_counter()
                force_full = (
                    last_detection is None
                    or self.full_scan_every <= 0
                    or packet.sequence - last_full_scan >= self.full_scan_every
                )
                detection: Optional[TargetDetection] = None
                scan_mode = "full"
                roi = None if force_full else _padded_roi(
                    last_detection, packet.frame.shape, self.roi_padding
                )
                if roi is not None:
                    x0, y0, x1, y1 = roi
                    roi_detection = self.detector.detect(
                        packet.frame[y0:y1, x0:x1]
                    )
                    detection = (
                        _offset_detection(roi_detection, x0, y0)
                        if roi_detection is not None and roi_detection.ok
                        else None
                    )
                    scan_mode = "roi"
                if detection is None:
                    detection = self.detector.detect(packet.frame)
                    last_full_scan = packet.sequence
                    scan_mode = "full"

                last_detection = (
                    detection
                    if detection is not None and detection.ok
                    else None
                )
                locked = self.tracker.update(
                    detection.center
                    if detection is not None and detection.red_valid
                    else None
                )
                if locked is not None and self.gimbal is not None:
                    height, width = packet.frame.shape[:2]
                    self.gimbal.update(
                        locked[0] - width // 2,
                        locked[1] - height // 2,
                    )
                completed_at = time.perf_counter()
                self.frames_processed += 1
                detect_fps = self._rate.mark(completed_at)
                self.state.publish(
                    detection=detection,
                    locked=locked,
                    frame_id=packet.sequence,
                    scan_mode=scan_mode,
                    detect_fps=detect_fps,
                    dropped_frames=self.dropped_frames,
                    detected_at=completed_at,
                )
                if self.max_detect_fps > 0:
                    target_period = 1.0 / self.max_detect_fps
                    remaining = target_period - (completed_at - started_at)
                    if remaining > 0:
                        self._stop.wait(remaining)
        except BaseException as exc:  # surfaced by main after worker shutdown
            self.error = exc

    def stop(self, timeout: float = 2.0) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=max(0.0, float(timeout)))


class PreviewWorker:
    """Annotate and publish the newest frame at a rate independent of detection."""

    def __init__(
        self,
        frames: LatestFrameBuffer,
        detection_state: LatestDetectionState,
        streamer: Any,
        capture_fps: Callable[[], float],
        show_window: bool = False,
        jsonl: bool = False,
    ):
        self.frames = frames
        self.detection_state = detection_state
        self.streamer = streamer
        self.capture_fps = capture_fps
        self.show_window = bool(show_window)
        self.jsonl = bool(jsonl)
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._rate = MovingRate()
        self.frames_published = 0
        self.dropped_frames = 0
        self.error: Optional[BaseException] = None
        self.quit_requested = False

    @property
    def preview_fps(self) -> float:
        return self._rate.value()

    @property
    def is_alive(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self.is_alive:
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run, name="k230-preview-publisher", daemon=True
        )
        self._thread.start()

    def _run(self) -> None:
        last_sequence = 0
        try:
            while not self._stop.is_set():
                packet = self.frames.wait_next(last_sequence, timeout=0.2)
                if packet is None:
                    if self.frames.closed:
                        break
                    continue
                last_sequence = packet.sequence
                self.dropped_frames += packet.dropped
                state = self.detection_state.snapshot()
                # Mark at publication start.  Consecutive marks therefore
                # include JPEG/drawing cost and reflect the actual MJPEG pace.
                preview_fps = self._rate.mark(time.perf_counter())
                annotated = draw_result(
                    packet.frame,
                    state.detection,
                    state.locked,
                    preview_fps,
                )
                if state.detection is not None:
                    stats = state.detection.as_dict(
                        (packet.frame.shape[1], packet.frame.shape[0])
                    )
                else:
                    stats = {
                        "ok": False,
                        "frame_ok": False,
                        "center_source": None,
                        "evidence_source": None,
                    }
                rounded_preview = round(preview_fps, 2)
                stats.update(
                    {
                        "locked": state.locked is not None,
                        "scan_mode": state.scan_mode,
                        "capture_fps": round(float(self.capture_fps()), 2),
                        "detect_fps": round(float(state.detect_fps), 2),
                        "preview_fps": rounded_preview,
                        # Backward-compatible alias.  It intentionally means
                        # preview publication rate, never detector-loop rate.
                        "fps": rounded_preview,
                        "capture_frame_id": packet.sequence,
                        "detection_frame_id": state.frame_id,
                        "detection_age_frames": max(
                            0, packet.sequence - state.frame_id
                        ),
                        "preview_dropped_frames": self.dropped_frames,
                        "detection_dropped_frames": state.dropped_frames,
                    }
                )
                update_raw = getattr(self.streamer, "update_raw", None)
                if update_raw is not None:
                    update_raw(packet.frame, frame_id=packet.sequence)
                published = self.streamer.update(annotated, stats)
                if published is not False:
                    self.frames_published += 1
                if self.jsonl:
                    print(json.dumps(stats, ensure_ascii=False), flush=True)
                if self.show_window:
                    cv2.imshow("K230 target", annotated)
                    if cv2.waitKey(1) & 0xFF in (27, ord("q")):
                        self.quit_requested = True
                        break
        except BaseException as exc:
            self.error = exc

    def stop(self, timeout: float = 2.0) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=max(0.0, float(timeout)))


class _StreamHandler(BaseHTTPRequestHandler):
    streamer: "FrameStreamer"

    def log_message(self, *_args: Any) -> None:
        return

    def _serve_mjpeg(self, view: str) -> None:
        self.send_response(200)
        self.send_header("Age", "0")
        self.send_header("Cache-Control", "no-cache, private")
        self.send_header("Pragma", "no-cache")
        self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
        self.end_headers()
        try:
            while True:
                jpeg, version = self.streamer.view_jpeg(view)
                if not jpeg:
                    time.sleep(0.05)
                    continue
                self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: " + str(len(jpeg)).encode() + b"\r\nX-Frame-ID: " + str(version).encode() + b"\r\n\r\n" + jpeg + b"\r\n")
                if view == "annotated":
                    self.streamer.wait_for_version(version)
                else:
                    # Raw is capped at 10 FPS and derived masks at 5 FPS.
                    # They consume no encoding CPU when nobody subscribes.
                    time.sleep(1.0 / self.streamer.view_stream_fps(view))
        except (BrokenPipeError, ConnectionResetError):
            return

    def do_GET(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0]
        if path in ("/", "/index.html"):
            body = self.streamer.html().encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if path == "/stats.json":
            body = json.dumps(self.streamer.stats_payload()).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if path == "/api/v1/views":
            body = json.dumps(self.streamer.views_payload()).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if path.startswith("/api/v1/frames/"):
            view = path.rsplit("/", 1)[-1]
            if view.endswith(".jpg"):
                view = view[:-4]
            if not self.streamer.has_view(view):
                self.send_error(404)
                return
            jpeg, version = self.streamer.view_jpeg(view)
            self.send_response(200 if jpeg else 503)
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("X-Frame-ID", str(version))
            self.send_header("Content-Length", str(len(jpeg)))
            self.end_headers()
            if jpeg:
                self.wfile.write(jpeg)
            return
        if path.startswith("/api/v1/streams/"):
            view = path.rsplit("/", 1)[-1]
            if view.endswith(".mjpg"):
                view = view[:-5]
            if not self.streamer.has_view(view):
                self.send_error(404)
                return
            self._serve_mjpeg(view)
            return
        if path == "/snapshot.jpg":
            jpeg = self.streamer.jpeg()
            self.send_response(200 if jpeg else 503)
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("Content-Length", str(len(jpeg)))
            self.end_headers()
            if jpeg:
                self.wfile.write(jpeg)
            return
        if path == "/stream.mjpg":
            self._serve_mjpeg("annotated")
            return
        # Static files (vision-console frontend).
        static_dir = getattr(self.streamer, "static_dir", None)
        if static_dir and path.startswith("/static/"):
            rel = path[len("/static/"):]
            safe = Path(static_dir) / rel
            if safe.is_file() and safe.resolve().is_relative_to(Path(static_dir).resolve()):
                content_type = {
                    ".html": "text/html; charset=utf-8",
                    ".css": "text/css; charset=utf-8",
                    ".js": "application/javascript; charset=utf-8",
                    ".json": "application/json",
                    ".png": "image/png",
                    ".jpg": "image/jpeg",
                    ".svg": "image/svg+xml",
                }.get(safe.suffix.lower(), "application/octet-stream")
                body = safe.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
        self.send_error(404)


class FrameStreamer:
    """Thread-safe latest-frame MJPEG server; old frames are intentionally dropped."""

    VIEW_RATES = {
        "annotated": 30.0,
        "raw": 10.0,
        "binary_black": 5.0,
        "binary_red": 5.0,
        "gray": 5.0,
        "edges": 5.0,
    }

    def __init__(
        self,
        port: int = 8081,
        jpeg_quality: int = 70,
        preview_width: int = 480,
        static_dir: Optional[str] = None,
    ):
        self.port = int(port)
        self.jpeg_quality = int(np.clip(jpeg_quality, 30, 95))
        self.preview_width = max(0, int(preview_width))
        self.static_dir = static_dir
        # INTER_AREA is unusually slow in the board's RISC-V OpenCV build
        # (measured below 640x480 native JPEG throughput).  Linear scaling is
        # over 3x faster there while remaining clear enough for diagnostics.
        self.preview_interpolation = cv2.INTER_LINEAR
        self._jpeg = b""
        self._stats: dict[str, Any] = {}
        self._version = 0
        self._raw_frame: Optional[np.ndarray] = None
        self._raw_version = 0
        self._view_cache: dict[str, tuple[float, int, bytes]] = {}
        self._view_render_lock = threading.Lock()
        self._view_config = DetectorConfig()
        self._view_kernel = np.ones(
            (self._view_config.morph_kernel, self._view_config.morph_kernel),
            np.uint8,
        )
        self._condition = threading.Condition()
        self._server: Optional[ThreadingHTTPServer] = None
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        if self._server is not None:
            return
        handler = type("StreamHandler", (_StreamHandler,), {})
        handler.streamer = self
        self._server = ThreadingHTTPServer(("0.0.0.0", self.port), handler)
        self.port = self._server.server_address[1]
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    def close(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None

    def update(
        self, frame: np.ndarray, stats: Optional[dict[str, Any]] = None
    ) -> bool:
        encode_frame = self._prepare_preview(frame)
        # The K230 OpenCV build can reset the whole board when two threads
        # enter JPEG encoding at once.  Diagnostic views share this lock with
        # the always-hot annotated stream while capture/detection stay async.
        with self._view_render_lock:
            ok, encoded = cv2.imencode(
                ".jpg",
                encode_frame,
                [cv2.IMWRITE_JPEG_QUALITY, self.jpeg_quality],
            )
        if not ok:
            return False
        with self._condition:
            self._jpeg = encoded.tobytes()
            self._stats = dict(stats or {})
            self._version += 1
            self._condition.notify_all()
        return True

    def _prepare_preview(self, frame: np.ndarray) -> np.ndarray:
        encode_frame = frame
        if self.preview_width > 0 and frame.shape[1] > self.preview_width:
            scale = self.preview_width / float(frame.shape[1])
            encode_frame = cv2.resize(
                frame,
                (self.preview_width, max(1, int(round(frame.shape[0] * scale)))),
                interpolation=self.preview_interpolation,
            )
        return encode_frame

    def update_raw(self, frame: np.ndarray, frame_id: int = 0) -> None:
        """Store an unannotated BGR frame without spending JPEG CPU."""

        with self._condition:
            self._raw_frame = frame
            self._raw_version = (
                int(frame_id) if int(frame_id) > 0 else self._raw_version + 1
            )
            self._condition.notify_all()

    def has_view(self, view: str) -> bool:
        return view in self.VIEW_RATES

    def view_stream_fps(self, view: str) -> float:
        return self.VIEW_RATES.get(view, 1.0)

    def views_payload(self) -> dict[str, Any]:
        labels = {
            "raw": "Raw camera (BGR-normalized)",
            "annotated": "Annotated detection",
            "binary_black": "Black-frame mask",
            "binary_red": "Red-ring mask",
            "gray": "Grayscale",
            "edges": "Canny edges",
        }
        return {
            "api_version": "v1",
            "views": [
                {
                    "id": view,
                    "label": labels[view],
                    "available": True,
                    "stream_fps": rate,
                    "frame": f"/api/v1/frames/{view}.jpg",
                    "stream": f"/api/v1/streams/{view}.mjpg",
                }
                for view, rate in self.VIEW_RATES.items()
            ],
        }

    def _render_view(self, view: str, raw: np.ndarray) -> np.ndarray:
        raw = self._prepare_preview(raw)
        if view == "raw":
            return raw
        gray = cv2.cvtColor(raw, cv2.COLOR_BGR2GRAY)
        if view == "gray":
            return gray
        if view == "edges":
            return cv2.Canny(gray, 50, 150)
        if view == "binary_black":
            black = cv2.inRange(gray, 0, self._view_config.black_gray_max)
            black = cv2.morphologyEx(black, cv2.MORPH_CLOSE, self._view_kernel)
            return cv2.morphologyEx(black, cv2.MORPH_OPEN, self._view_kernel)
        if view == "binary_red":
            hsv = cv2.cvtColor(raw, cv2.COLOR_BGR2HSV)
            red1 = cv2.inRange(
                hsv,
                np.array(
                    [0, self._view_config.red_sat_min, self._view_config.red_value_min],
                    np.uint8,
                ),
                np.array([12, 255, 255], np.uint8),
            )
            red2 = cv2.inRange(
                hsv,
                np.array(
                    [168, self._view_config.red_sat_min, self._view_config.red_value_min],
                    np.uint8,
                ),
                np.array([179, 255, 255], np.uint8),
            )
            red = cv2.bitwise_or(red1, red2)
            return cv2.morphologyEx(red, cv2.MORPH_CLOSE, self._view_kernel)
        raise KeyError(view)

    def view_jpeg(self, view: str) -> tuple[bytes, int]:
        if view == "annotated":
            with self._condition:
                return self._jpeg, self._version
        if not self.has_view(view):
            return b"", 0
        with self._condition:
            raw = self._raw_frame
            raw_version = self._raw_version
        if raw is None:
            return b"", raw_version
        now = time.perf_counter()
        cached = self._view_cache.get(view)
        minimum_interval = 1.0 / self.view_stream_fps(view)
        if cached is not None and (
            cached[1] == raw_version or now - cached[0] < minimum_interval
        ):
            return cached[2], cached[1]
        with self._view_render_lock:
            # Another HTTP worker may have filled the shared low-FPS cache.
            cached = self._view_cache.get(view)
            now = time.perf_counter()
            if cached is not None and (
                cached[1] == raw_version or now - cached[0] < minimum_interval
            ):
                return cached[2], cached[1]
            image = self._render_view(view, raw)
            ok, encoded = cv2.imencode(
                ".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, self.jpeg_quality]
            )
            if not ok:
                return b"", raw_version
            payload = encoded.tobytes()
            self._view_cache[view] = (now, raw_version, payload)
            return payload, raw_version

    def jpeg(self) -> bytes:
        with self._condition:
            return self._jpeg

    def stats_payload(self) -> dict[str, Any]:
        with self._condition:
            return dict(self._stats)

    def wait_jpeg(self) -> tuple[bytes, int]:
        with self._condition:
            self._condition.wait_for(lambda: bool(self._jpeg), timeout=1.0)
            return self._jpeg, self._version

    def wait_for_version(self, version: int) -> None:
        with self._condition:
            self._condition.wait_for(lambda: self._version > version, timeout=1.0)

    def html(self) -> str:
        if self.static_dir:
            index = Path(self.static_dir) / "index.html"
            if index.is_file():
                return index.read_text(encoding="utf-8")
        return """<!doctype html><meta charset='utf-8'><title>K230 target</title>
<style>body{background:#111;color:#ddd;font:14px sans-serif;margin:16px}img{max-width:95vw;max-height:85vh;border:1px solid #555}pre{white-space:pre-wrap}</style>
<h3>K230 OpenCV target detector</h3><img src='/stream.mjpg'><pre id='stats'>waiting...</pre>
<script>setInterval(()=>fetch('/stats.json').then(r=>r.json()).then(x=>stats.textContent=JSON.stringify(x,null,2)),250)</script>"""


@dataclass
class PwmGimbal:
    """Optional Linux sysfs PWM adapter; safe no-op until explicitly enabled."""

    pan_path: Optional[Path] = None
    tilt_path: Optional[Path] = None
    pan_center_ns: int = 1_500_000
    tilt_center_ns: int = 1_500_000
    gain_ns_per_pixel: float = 800.0
    deadband: int = 3
    period_ns: int = 20_000_000
    min_pulse_ns: int = 500_000
    max_pulse_ns: int = 2_500_000

    def _write(self, path: Optional[Path], pulse_ns: float) -> None:
        if path is None:
            return
        upper = min(self.max_pulse_ns, self.period_ns - 1)
        pulse = int(round(float(np.clip(pulse_ns, self.min_pulse_ns, upper))))
        path.write_text(str(pulse), encoding="ascii")

    def update(self, error_x: int, error_y: int) -> None:
        if abs(error_x) <= self.deadband:
            error_x = 0
        if abs(error_y) <= self.deadband:
            error_y = 0
        self._write(
            self.pan_path,
            self.pan_center_ns + error_x * self.gain_ns_per_pixel,
        )
        self._write(
            self.tilt_path,
            self.tilt_center_ns + error_y * self.gain_ns_per_pixel,
        )


def draw_result(frame: np.ndarray, detection: Optional[TargetDetection], locked: Optional[Point], fps: float) -> np.ndarray:
    output = frame.copy()
    h, w = output.shape[:2]
    cv2.drawMarker(output, (w // 2, h // 2), (255, 255, 0), cv2.MARKER_CROSS, 24, 2)
    if detection is not None:
        if detection.quad is not None:
            quad = np.round(detection.quad).astype(np.int32).reshape(-1, 1, 2)
            cv2.polylines(output, [quad], True, (0, 255, 0) if detection.red_valid else (0, 180, 255), 3)
        cv2.drawMarker(output, detection.center, (255, 0, 255), cv2.MARKER_CROSS, 22, 2)
        label = "target" if detection.frame_valid else "center-only"
        cv2.putText(output, f"{label} {detection.confidence:.2f} bands={detection.red_bands}", (12, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 255, 0), 2)
    if locked is not None:
        cv2.drawMarker(output, locked, (0, 0, 255), cv2.MARKER_CROSS, 26, 3)
        cv2.line(output, (w // 2, h // 2), locked, (255, 255, 0), 2)
    cv2.putText(output, f"PREVIEW {fps:.1f} FPS", (12, h - 14), cv2.FONT_HERSHEY_SIMPLEX, 0.65, (0, 255, 255), 2)
    return output


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="OpenCV K230 target detector")
    parser.add_argument("--source", default="1", help="camera index or video path")
    parser.add_argument("--width", type=int, default=0, help="0 keeps the K230 driver default")
    parser.add_argument("--height", type=int, default=0, help="0 keeps the K230 driver default")
    parser.add_argument("--fps", type=float, default=0.0, help="0 keeps the K230 driver default")
    parser.add_argument("--buffer-size", type=int, default=0, help="0 avoids unsupported vvcam property writes")
    parser.add_argument("--detect-size", type=int, default=400)
    parser.add_argument("--detect-every", type=int, default=2, help="run detection every N captured frames")
    parser.add_argument(
        "--max-detect-fps",
        type=float,
        default=6.0,
        help="cap detector CPU usage so single-core K230 capture/preview stay responsive; 0 disables",
    )
    parser.add_argument("--full-scan-every", type=int, default=12, help="force periodic full-frame reacquisition")
    parser.add_argument("--roi-padding", type=float, default=0.35, help="padding around the last valid frame")
    parser.add_argument("--port", type=int, default=8081)
    parser.add_argument("--static-dir", type=Path, default=None, help="vision-console frontend directory")
    parser.add_argument(
        "--preview-width",
        type=int,
        default=480,
        help="MJPEG width; detection keeps the full camera frame, 0 disables scaling",
    )
    parser.add_argument("--no-window", action="store_true")
    parser.add_argument("--jsonl", action="store_true")
    parser.add_argument("--max-frames", type=int, default=0)
    parser.add_argument(
        "--yolo-model",
        type=Path,
        default=None,
        help="path to YOLO11n .kmodel for hybrid detection (YOLO + OpenCV refinement)",
    )
    parser.add_argument("--yolo-conf", type=float, default=0.10, help="YOLO confidence threshold")
    parser.add_argument("--yolo-iou", type=float, default=0.5, help="YOLO NMS IoU threshold")
    parser.add_argument(
        "--yolo-fallback-opencv",
        action="store_true",
        default=True,
        help="fall back to full-frame OpenCV when YOLO finds nothing (default: True)",
    )
    parser.add_argument(
        "--no-yolo-fallback-opencv",
        dest="yolo_fallback_opencv",
        action="store_false",
        help="disable OpenCV fallback — return nothing when YOLO misses",
    )
    parser.add_argument("--pan-duty-path", type=Path)
    parser.add_argument("--tilt-duty-path", type=Path)
    parser.add_argument("--pan-center-ns", type=int, default=1_500_000)
    parser.add_argument("--tilt-center-ns", type=int, default=1_500_000)
    parser.add_argument("--gimbal-gain-ns", type=float, default=800.0)
    args = parser.parse_args(argv)
    source: Any = int(args.source) if str(args.source).isdigit() else args.source
    # K230's OpenCV package has a vendor capture path behind VideoCapture(1).
    # Passing CAP_V4L2 explicitly can leave the old vvcam driver in a bad state,
    # so use the same default-backend call as the official python-k230 demos.
    cap = cv2.VideoCapture(source)
    if args.width > 0 or args.height > 0 or args.fps > 0 or args.buffer_size > 0:
        print(
            "warning: width/height/fps/buffer-size are ignored because the old "
            "K230 vvcam driver must stay in automatic negotiation mode",
            flush=True,
        )
    if not cap.isOpened():
        raise SystemExit(f"cannot open camera/source: {args.source}")
    opencv_detector = OpenCVTargetDetector(DetectorConfig(detect_size=args.detect_size))
    if args.yolo_model:
        from yolo_opencv_detect import YOLOCVHybridDetector

        detector = YOLOCVHybridDetector(
            kmodel_path=str(args.yolo_model),
            opencv_detector=opencv_detector,
            conf_threshold=args.yolo_conf,
            iou_threshold=args.yolo_iou,
            fallback_to_opencv_full=args.yolo_fallback_opencv,
        )
        print(f"YOLO+OpenCV hybrid detector: kmodel={args.yolo_model}")
    else:
        detector = opencv_detector
    tracker = TargetTracker()
    streamer = FrameStreamer(args.port, preview_width=args.preview_width)
    streamer.start()
    print(f"preview: http://0.0.0.0:{streamer.port}")
    gimbal = PwmGimbal(
        pan_path=args.pan_duty_path,
        tilt_path=args.tilt_duty_path,
        pan_center_ns=args.pan_center_ns,
        tilt_center_ns=args.tilt_center_ns,
        gain_ns_per_pixel=args.gimbal_gain_ns,
    )
    frame_buffer = LatestFrameBuffer()
    detection_state = LatestDetectionState()
    capture_worker = CameraCaptureWorker(
        cap,
        frames=frame_buffer,
        max_frames=args.max_frames,
        input_color=_capture_input_color(source),
    )
    detection_worker = DetectionWorker(
        frame_buffer,
        detector,
        detection_state,
        tracker=tracker,
        gimbal=gimbal,
        detect_every=args.detect_every,
        full_scan_every=args.full_scan_every,
        roi_padding=args.roi_padding,
        max_detect_fps=args.max_detect_fps,
    )
    preview_worker = PreviewWorker(
        frame_buffer,
        detection_state,
        streamer,
        capture_fps=lambda: capture_worker.capture_fps,
        show_window=not args.no_window,
        jsonl=args.jsonl,
    )
    try:
        capture_worker.start()
        detection_worker.start()
        preview_worker.start()
        while capture_worker.is_alive and not preview_worker.quit_requested:
            if capture_worker.error is not None:
                raise capture_worker.error
            if detection_worker.error is not None:
                raise detection_worker.error
            if preview_worker.error is not None:
                raise preview_worker.error
            time.sleep(0.05)
        if capture_worker.error is not None:
            raise capture_worker.error
        if detection_worker.error is not None:
            raise detection_worker.error
        if preview_worker.error is not None:
            raise preview_worker.error
    except KeyboardInterrupt:
        pass
    finally:
        capture_worker.stop()
        detection_worker.stop()
        preview_worker.stop()
        cap.release()
        streamer.close()
        cv2.destroyAllWindows()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
