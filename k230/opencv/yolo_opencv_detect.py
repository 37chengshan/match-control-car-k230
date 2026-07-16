"""Hybrid YOLO + OpenCV target detector for K230.

YOLO provides fast, robust candidate localization.  OpenCV refines the
bullseye center to sub-pixel accuracy via perspective normalisation and
radial ring evidence.  Two fallback layers ensure no detection is lost:

  1. YOLO detects but OpenCV refinement fails on the crop → use YOLO bbox
     centre (``red_valid=False``, lower confidence).
  2. YOLO finds nothing → fall back to full-frame OpenCV detector.

The class implements the same ``.detect(frame) → Optional[TargetDetection]``
interface as ``OpenCVTargetDetector`` so it plugs directly into
``DetectionWorker`` without any other code changes.
"""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Any, Optional

import cv2
import numpy as np

from opencv_target_detect import (
    DetectorConfig,
    OpenCVTargetDetector,
    TargetDetection,
    _offset_detection,
)
from yolo_decode import (
    YOLODetection,
    decode_yolo11n,
    scale_detections,
    select_geometry_consistent_pair,
)

log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# kmodel runner abstraction (nncase Simulator for local testing, Interpreter
# for K230 on-device)
# ---------------------------------------------------------------------------

class KModelRunner:
    """Load and run a kmodel via nncaseruntime (K230) or nncase (desktop)."""

    def __init__(self, kmodel_path: str | Path, target: str = "k230"):
        self._path = Path(kmodel_path)
        self._target = target
        self._backend: Any = None

    # -- public API ---------------------------------------------------------

    def load(self) -> None:
        kmodel_path_str = str(self._path)

        # Primary: K230 on-device runtime.
        try:
            import nncaseruntime as nrt

            interp = nrt.Interpreter()
            interp.load_model(kmodel_path_str)
            self._backend = ("runtime", interp)
            log.info("kmodel loaded via nncaseruntime")
            return
        except ImportError:
            pass
        except Exception as exc:
            log.warning("nncaseruntime failed: %s", exc)

        # Fallback: desktop nncase (Simulator for local testing).
        import nncase

        kmodel_bytes = self._path.read_bytes()
        try:
            config = nncase.InterpreterConfig(targets=[self._target])
            interp = nncase.Interpreter(kmodel_bytes, config)
            self._backend = ("nncase", interp)
            log.info("kmodel loaded via nncase Interpreter")
        except Exception:
            sim = nncase.Simulator()
            sim.load_model(kmodel_bytes)
            self._backend = ("nncase", sim)
            log.info("kmodel loaded via nncase Simulator")

    def run(self, input_tensor: np.ndarray) -> np.ndarray:
        if self._backend is None:
            raise RuntimeError("call load() first")
        kind, backend = self._backend
        if kind == "runtime":
            import nncaseruntime as nrt

            tensor = nrt.RuntimeTensor.from_numpy(input_tensor)
            backend.set_input_tensor(0, tensor)
            backend.run()
            return backend.get_output_tensor(0).to_numpy()
        else:
            import nncase

            tensor = nncase.RuntimeTensor.from_numpy(input_tensor)
            backend.set_input_tensor(0, tensor)
            backend.run()
            return backend.get_output_tensor(0).to_numpy()


# ---------------------------------------------------------------------------
# Hybrid detector
# ---------------------------------------------------------------------------

class YOLOCVHybridDetector:
    """YOLO detection + OpenCV refinement for sub-pixel bullseye centre.

    Parameters
    ----------
    kmodel_path : str or Path
        Path to the YOLO11n ``.kmodel`` compiled by nncase.
    opencv_detector : OpenCVTargetDetector
        The existing OpenCV detector used for refinement on YOLO crops and
        as the full-frame fallback.
    conf_threshold : float
        YOLO confidence threshold (passed to ``decode_yolo11n``).
    iou_threshold : float
        YOLO NMS IoU threshold.
    roi_padding : float
        Extra padding around the YOLO bounding box when creating the
        crop for OpenCV refinement.  0.35 means 35 % extra on each side.
    roi_center_extra_padding : float
        Additional padding ratio when only ``target_center`` is available
        (no ``target_paper``).  The 40 mm ring occupies only ~15 % of the
        paper area, so the crop needs a larger margin.
    fallback_to_opencv_full : bool
        When YOLO finds nothing, run the full-frame OpenCV detector.
    fallback_to_yolo_centre : bool
        When OpenCV refinement fails on the crop, return a detection
        using the YOLO bbox centre (``red_valid=False``).
    input_size : int
        YOLO model spatial input size (default 416).
    """

    def __init__(
        self,
        kmodel_path: str | Path,
        opencv_detector: OpenCVTargetDetector,
        conf_threshold: float = 0.10,
        iou_threshold: float = 0.5,
        roi_padding: float = 0.35,
        roi_center_extra_padding: float = 0.80,
        fallback_to_opencv_full: bool = True,
        fallback_to_yolo_centre: bool = True,
        input_size: int = 416,
        kmodel_target: str = "k230",
    ):
        self._runner = KModelRunner(kmodel_path, target=kmodel_target)
        self._refine_detector = OpenCVTargetDetector(
            DetectorConfig(detect_size=9999),
        )
        self._fallback_detector = opencv_detector
        self._conf = max(0.01, float(conf_threshold))
        self._iou = max(0.01, min(1.0, float(iou_threshold)))
        self._roi_pad = max(0.0, float(roi_padding))
        self._roi_center_pad = max(0.0, float(roi_center_extra_padding))
        self._fallback_cv = bool(fallback_to_opencv_full)
        self._fallback_yolo = bool(fallback_to_yolo_centre)
        self._size = int(input_size)
        self._loaded = False

    # -- lifecycle ----------------------------------------------------------

    def load(self) -> None:
        self._runner.load()
        self._loaded = True

    # -- public entry point -------------------------------------------------

    def detect(self, frame: np.ndarray) -> Optional[TargetDetection]:
        if not self._loaded:
            self.load()
        if frame is None or frame.size == 0:
            return None

        t0 = time.perf_counter()

        # Step 1: prepare uint8 NCHW input (BGR→RGB, resize, transpose).
        nchw = self._prepare_input(frame)

        # Step 2: kmodel inference.
        raw_output = self._runner.run(nchw)
        t_infer = time.perf_counter()

        # Step 3: decode YOLO output.
        detections = decode_yolo11n(
            raw_output,
            conf_threshold=self._conf,
            iou_threshold=self._iou,
            input_size=self._size,
        )
        if not detections:
            log.debug("YOLO found nothing (%.1f ms infer)", (t_infer - t0) * 1000)
            return self._opencv_fallback(frame)

        # Step 4: geometry-consistent pair.
        paper, center = select_geometry_consistent_pair(detections)
        if center is None:
            log.debug("YOLO: no target_center found")
            return self._opencv_fallback(frame)

        h, w = frame.shape[:2]
        sx = w / float(self._size)
        sy = h / float(self._size)

        # Step 5: compute crop region with padding.
        if paper is not None:
            crop_box = self._padded_crop(paper.xyxy, sx, sy, w, h, self._roi_pad)
        else:
            crop_box = self._padded_crop(
                center.xyxy, sx, sy, w, h, self._roi_pad + self._roi_center_pad
            )

        x0, y0, x1, y1 = crop_box
        crop = frame[y0:y1, x0:x1]
        if crop.size == 0 or crop.shape[0] < 16 or crop.shape[1] < 16:
            log.debug("YOLO crop too small: %dx%d", crop.shape[1], crop.shape[0])
            return self._yolo_centre_fallback(center, sx, sy, w, h)

        # Step 6: OpenCV refinement on the crop.
        refined = self._refine_detector.detect(crop)

        t_total = time.perf_counter()
        log.debug(
            "YOLO+CV: infer=%.1f ms, total=%.1f ms, crop=%dx%d",
            (t_infer - t0) * 1000,
            (t_total - t0) * 1000,
            crop.shape[1],
            crop.shape[0],
        )

        # Step 7: map back to full-frame coordinates.
        if refined is not None and refined.ok:
            return _offset_detection(refined, x0, y0)

        # Step 8: fallbacks.
        if self._fallback_yolo:
            return self._yolo_centre_fallback(center, sx, sy, w, h)
        return None

    # -- internals ----------------------------------------------------------

    def _prepare_input(self, frame: np.ndarray) -> np.ndarray:
        """BGR frame → uint8 NCHW RGB tensor for the kmodel."""
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        resized = cv2.resize(rgb, (self._size, self._size), interpolation=cv2.INTER_LINEAR)
        return np.transpose(resized, (2, 0, 1))[None].astype(np.uint8)

    @staticmethod
    def _padded_crop(
        xyxy: tuple[float, float, float, float],
        sx: float,
        sy: float,
        frame_w: int,
        frame_h: int,
        padding: float,
    ) -> tuple[int, int, int, int]:
        """Scale a 416-space bbox to frame coords and add padding."""
        x1, y1, x2, y2 = xyxy
        x1_f, x2_f = x1 * sx, x2 * sx
        y1_f, y2_f = y1 * sy, y2 * sy
        bw = x2_f - x1_f
        bh = y2_f - y1_f
        px = bw * padding
        py = bh * padding
        cx0 = max(0, int(round(x1_f - px)))
        cy0 = max(0, int(round(y1_f - py)))
        cx1 = min(frame_w, int(round(x2_f + px)))
        cy1 = min(frame_h, int(round(y2_f + py)))
        return cx0, cy0, cx1, cy1

    def _yolo_centre_fallback(
        self,
        center: YOLODetection,
        sx: float,
        sy: float,
        frame_w: int,
        frame_h: int,
    ) -> TargetDetection:
        """Build a TargetDetection from the YOLO bbox centre (no OpenCV refinement)."""
        x1, y1, x2, y2 = center.xyxy
        cx = int(round((x1 + x2) / 2.0 * sx))
        cy = int(round((y1 + y2) / 2.0 * sy))
        bx = int(round(x1 * sx))
        by = int(round(y1 * sy))
        bw = int(round((x2 - x1) * sx))
        bh = int(round((y2 - y1) * sy))
        return TargetDetection(
            quad=None,
            bbox=(bx, by, bw, bh),
            center=(cx, cy),
            frame_valid=False,
            center_source="yolo",
            evidence_source="yolo",
            red_valid=False,
            red_score=0.0,
            red_bands=0,
            red_sectors=0,
            quad_area=0.0,
            confidence=min(0.55, float(center.confidence) * 0.7),
        )

    def _opencv_fallback(self, frame: np.ndarray) -> Optional[TargetDetection]:
        """Fall back to the full-frame OpenCV detector."""
        if not self._fallback_cv:
            return None
        return self._fallback_detector.detect(frame)
