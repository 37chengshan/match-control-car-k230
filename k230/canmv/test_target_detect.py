import math
import sys
import types
import unittest
from pathlib import Path


def load_module():
    machine = types.ModuleType("machine")
    machine.UART = object
    cv_lite = types.ModuleType("cv_lite")
    cv_lite.grayscale_find_rectangles_with_corners = lambda *args: []
    sys.modules.setdefault("machine", machine)
    sys.modules.setdefault("cv_lite", cv_lite)
    for name in ("media", "media.sensor", "media.display", "media.media"):
        sys.modules.setdefault(name, types.ModuleType(name))
    path = Path(__file__).with_name("target_detect.py")
    module = types.ModuleType("target_detect")
    exec(compile(path.read_text(encoding="utf-8"), str(path), "exec"), module.__dict__)
    return module


class RecordingImage:
    def __init__(self, operations=None):
        self.operations = operations if operations is not None else []

    def copy(self): return RecordingImage(self.operations)
    def binary(self, thresholds): self.operations.append(("binary", thresholds))
    def erode(self, size): self.operations.append(("erode", size))
    def dilate(self, size): self.operations.append(("dilate", size))
    def to_grayscale(self):
        self.operations.append(("grayscale",))
        return self


class FragmentBlob:
    def __init__(self, x, y, w=8, h=8, pixels=12):
        self._x, self._y, self._w, self._h, self._pixels = x, y, w, h, pixels

    def x(self): return self._x
    def y(self): return self._y
    def w(self): return self._w
    def h(self): return self._h
    def pixels(self): return self._pixels


class FragmentMask:
    def __init__(self, blobs): self.blobs = blobs
    def find_blobs(self, *args, **kwargs): return self.blobs


class EllipseMask:
    def get_pixel(self, x, y):
        dx = (x - 120) / 60.0
        dy = (y - 120) / 100.0
        radius = math.sqrt(dx * dx + dy * dy)
        angle = math.atan2(dy, dx)
        if -0.22 <= angle <= 0.22 or 2.20 <= angle <= 2.52:
            return 0
        return 255 if abs(radius - 0.36) <= 0.025 or abs(radius - 0.68) <= 0.025 else 0


class PatchMask:
    def get_pixel(self, x, y):
        return 255 if 132 <= x <= 175 and 75 <= y <= 165 else 0


class TargetDetectTests(unittest.TestCase):
    def test_threshold_roles_are_black_frame_then_red_rings(self):
        module = load_module()
        self.assertEqual(module.BLACK_FRAME_THRESHOLD, (0, 35, -57, 127, -128, 127))
        self.assertEqual(module.RED_RING_THRESHOLD, (0, 100, 10, 127, -128, 127))

    def test_red_mask_preserves_thin_lines(self):
        module = load_module()
        image = RecordingImage()
        module.make_lab_mask(image, module.RED_RING_THRESHOLD, preserve_thin=True)
        self.assertEqual(
            [item[0] for item in image.operations],
            ["binary", "dilate", "grayscale"],
        )

    def test_native_blob_ring_evidence_avoids_pixel_sampling_hot_path(self):
        module = load_module()
        quad = [(60, 20), (180, 20), (180, 220), (60, 220)]
        center = (120, 120)
        blobs = []
        for radial_scale, sectors in ((220, (0, 2, 4, 6)), (620, (1, 3, 5, 7))):
            for sector in sectors:
                dx, dy = module.ANGLE_VECTORS[sector]
                x = center[0] + radial_scale * 60 * dx // 1000000
                y = center[1] + radial_scale * 100 * dy // 1000000
                blobs.append(FragmentBlob(x - 4, y - 4))
        evidence = module.measure_red_blob_symmetry(FragmentMask(blobs), quad, center)
        self.assertTrue(evidence[0])
        self.assertGreaterEqual(evidence[2], 2)
        self.assertGreaterEqual(evidence[3], 8)

    def test_pixel_fallback_accepts_broken_rings_and_rejects_patch(self):
        module = load_module()
        quad = [(60, 20), (180, 20), (180, 220), (60, 220)]
        self.assertTrue(module.measure_red_symmetry(EllipseMask(), quad, (120, 120))[0])
        self.assertFalse(module.measure_red_symmetry(PatchMask(), quad, (120, 120))[0])

    def test_cv_lite_record_and_frame_geometry(self):
        module = load_module()
        quad, bbox = module.cv_record_to_quad(
            [60, 20, 120, 200, 60, 20, 180, 20, 180, 220, 60, 220]
        )
        self.assertEqual(quad, [(60, 20), (180, 20), (180, 220), (60, 220)])
        self.assertTrue(module.is_quad_geometry_valid(quad, bbox))

    def test_frame_filter_supports_far_target_and_edge_clipping(self):
        module = load_module()
        self.assertLessEqual(module.FRAME_W_MIN, 45)
        self.assertLessEqual(module.FRAME_H_MIN, 55)
        self.assertLessEqual(module.FRAME_AREA_MIN, 2200)
        self.assertLessEqual(module.FRAME_EDGE_HIT_MIN, 0.35)

    def test_tracker_confirms_and_holds_two_misses(self):
        module = load_module()
        tracker = module.TargetTracker()
        self.assertIsNone(tracker.update((120, 120)))
        self.assertEqual(tracker.update((123, 118)), (121, 119))
        self.assertEqual(tracker.update((124, 119)), (123, 119))
        self.assertEqual(tracker.update(None), (123, 119))
        self.assertEqual(tracker.update(None), (123, 119))
        self.assertIsNone(tracker.update(None))

    def test_source_has_dual_channels_and_no_deprecated_text_or_hough(self):
        source = Path(__file__).with_name("target_detect.py").read_text(encoding="utf-8")
        self.assertIn("import cv_lite", source)
        self.assertIn("CAM_CHN_ID_1", source)
        self.assertIn("quality=50", source)
        self.assertNotIn("draw_string_advanced", source)
        self.assertNotIn("find_circles", source)


if __name__ == "__main__":
    unittest.main()
