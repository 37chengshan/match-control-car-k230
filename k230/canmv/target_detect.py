"""庐山派 K230：黑框四边形确认后，在框内寻找红色同心圆靶心。"""

from media.sensor import *
from media.display import *
from media.media import *
from machine import UART
import cv_lite
import gc
import math
import os
import time


# 通道 0 只负责全屏原彩预览；通道 1 用低分辨率完成识别。
PREVIEW_W = 800
PREVIEW_H = 480
DETECT_W = 400
DETECT_H = 240
DISPLAY_SCALE_X = PREVIEW_W // DETECT_W
DISPLAY_SCALE_Y = PREVIEW_H // DETECT_H
DETECT_CENTER_X = DETECT_W // 2
DETECT_CENTER_Y = DETECT_H // 2
SCRIPT_VERSION = "TARGET-DETECT-V19-20260715"

# 用户在阈值编辑器中标定的 LAB 阈值。
BLACK_FRAME_THRESHOLD = (0, 35, -57, 127, -128, 127)
RED_RING_THRESHOLD = (0, 100, 10, 127, -128, 127)

# cv_lite 内部完成高斯滤波、Canny 和四边形拟合。
CV_CANNY_LOW = 50
CV_CANNY_HIGH = 150
CV_APPROX_EPSILON = 0.04
CV_AREA_MIN_RATIO = 0.001
CV_MAX_ANGLE_COS = 0.3
CV_GAUSSIAN_SIZE = 3

# 黑框几何过滤。保留范围稍宽，真正的目标还必须通过红环验证。
FRAME_AREA_MIN = 1800
FRAME_AREA_MAX = 94000
FRAME_W_MIN = 45
FRAME_H_MIN = 55
FRAME_ASPECT_MIN = 0.25
FRAME_ASPECT_MAX = 1.80
FRAME_FILL_MIN = 0.45
FRAME_SIDE_RATIO_SQ_MAX = 12.0
FRAME_ANGLE_COS_MAX = 0.60
FRAME_EDGE_HIT_MIN = 0.30
FRAME_INTERIOR_HIT_MAX = 0.38

# 红环在黑框归一化坐标中的采样参数。
ANGLE_VECTORS = (
    (1000, 0), (924, 383), (707, 707), (383, 924),
    (0, 1000), (-383, 924), (-707, 707), (-924, 383),
    (-1000, 0), (-924, -383), (-707, -707), (-383, -924),
    (0, -1000), (383, -924), (707, -707), (924, -383),
)
RADIAL_SCALES = (
    120, 160, 200, 240, 280, 320, 360, 400, 440,
    480, 520, 560, 600, 640, 680, 720, 760, 800, 840,
)
RADIAL_TOLERANCE = 18
RADIUS_HITS_MIN = 5
BLOB_RADIUS_HITS_MIN = 2
RADIAL_BAND_GAP = 60
RED_BANDS_MIN = 2
RED_SECTORS_MIN = 8
RED_CENTER_OFFSET_RATIO = 0.15

TRACK_CONFIRM_FRAMES = 2
TRACK_MAX_JUMP = 14
TRACK_HISTORY = 3
TRACK_MISSED_FRAMES = 2
DETECT_EVERY_N_FRAMES = 2
UART_INTERVAL = 3
UART_ID = 2
UART_BAUD = 115200


def safe_int(value, default=0):
    try:
        return int(value)
    except Exception:
        return default


def object_value(obj, method_name, default=0):
    try:
        return safe_int(getattr(obj, method_name)(), default)
    except Exception:
        return default


def median_int(values):
    ordered = sorted(values)
    count = len(ordered)
    if not count:
        return 0
    if count % 2:
        return ordered[count // 2]
    return (ordered[count // 2 - 1] + ordered[count // 2]) // 2


def order_quad(points):
    """把四点固定为左上、右上、右下、左下，避免角点顺序差异。"""
    if not points or len(points) != 4:
        return None
    points = [(safe_int(p[0]), safe_int(p[1])) for p in points]
    top_left = min(points, key=lambda p: p[0] + p[1])
    bottom_right = max(points, key=lambda p: p[0] + p[1])
    top_right = max(points, key=lambda p: p[0] - p[1])
    bottom_left = min(points, key=lambda p: p[0] - p[1])
    ordered = [top_left, top_right, bottom_right, bottom_left]
    if len(set(ordered)) != 4:
        return None
    return ordered


def bbox_from_quad(quad):
    xs = [point[0] for point in quad]
    ys = [point[1] for point in quad]
    x0 = min(xs)
    y0 = min(ys)
    return x0, y0, max(xs) - x0, max(ys) - y0


def cv_record_to_quad(record):
    """解析官方 cv_lite 的 12 数值记录，也兼容四点嵌套格式。"""
    if record is None:
        return None, None
    try:
        count = len(record)
    except Exception:
        return None, None

    points = None
    bbox = None
    if count >= 12:
        bbox = tuple(safe_int(record[index]) for index in range(4))
        points = [
            (record[4], record[5]), (record[6], record[7]),
            (record[8], record[9]), (record[10], record[11]),
        ]
    elif count == 4 and all(hasattr(value, "__len__") for value in record):
        points = [(value[0], value[1]) for value in record]
    elif count >= 8:
        points = [
            (record[0], record[1]), (record[2], record[3]),
            (record[4], record[5]), (record[6], record[7]),
        ]
    else:
        return None, None

    quad = order_quad(points)
    if quad is None:
        return None, None
    if bbox is None:
        bbox = bbox_from_quad(quad)
    return quad, bbox


def polygon_area(quad):
    total = 0
    for index in range(4):
        x1, y1 = quad[index]
        x2, y2 = quad[(index + 1) % 4]
        total += x1 * y2 - y1 * x2
    return abs(total) // 2


def cross_value(first, second, third):
    return (
        (second[0] - first[0]) * (third[1] - second[1]) -
        (second[1] - first[1]) * (third[0] - second[0])
    )


def is_quad_geometry_valid(quad, bbox):
    if quad is None or bbox is None:
        return False
    x, y, width, height = bbox
    area = polygon_area(quad)
    if (
        width < FRAME_W_MIN or height < FRAME_H_MIN or
        area < FRAME_AREA_MIN or area > FRAME_AREA_MAX or
        x < 0 or y < 0 or x + width > DETECT_W or y + height > DETECT_H
    ):
        return False
    aspect = width / float(height)
    if not FRAME_ASPECT_MIN <= aspect <= FRAME_ASPECT_MAX:
        return False
    if area / float(max(1, width * height)) < FRAME_FILL_MIN:
        return False

    crosses = [cross_value(quad[i], quad[(i + 1) % 4], quad[(i + 2) % 4]) for i in range(4)]
    if not (all(value > 0 for value in crosses) or all(value < 0 for value in crosses)):
        return False

    side_sq = []
    for index in range(4):
        first = quad[index]
        second = quad[(index + 1) % 4]
        dx = second[0] - first[0]
        dy = second[1] - first[1]
        side_sq.append(dx * dx + dy * dy)
    if min(side_sq) < 400 or max(side_sq) / float(min(side_sq)) > FRAME_SIDE_RATIO_SQ_MAX:
        return False

    for index in range(4):
        previous = quad[(index - 1) % 4]
        point = quad[index]
        following = quad[(index + 1) % 4]
        ax, ay = previous[0] - point[0], previous[1] - point[1]
        bx, by = following[0] - point[0], following[1] - point[1]
        dot = ax * bx + ay * by
        length_product_sq = (ax * ax + ay * ay) * (bx * bx + by * by)
        if dot * dot > FRAME_ANGLE_COS_MAX * FRAME_ANGLE_COS_MAX * length_product_sq:
            return False
    return True


def pixel_is_set(mask, x, y):
    if x < 0 or y < 0 or x >= DETECT_W or y >= DETECT_H:
        return False
    try:
        value = mask.get_pixel(safe_int(x), safe_int(y))
    except Exception:
        return False
    if isinstance(value, (tuple, list)):
        value = value[0]
    return safe_int(value) > 127


def quad_basis(quad):
    top_left, top_right, bottom_right, bottom_left = quad
    center_x = sum(point[0] for point in quad) // 4
    center_y = sum(point[1] for point in quad) // 4
    horizontal_x = ((top_right[0] - top_left[0]) + (bottom_right[0] - bottom_left[0])) // 4
    horizontal_y = ((top_right[1] - top_left[1]) + (bottom_right[1] - bottom_left[1])) // 4
    vertical_x = ((bottom_left[0] - top_left[0]) + (bottom_right[0] - top_right[0])) // 4
    vertical_y = ((bottom_left[1] - top_left[1]) + (bottom_right[1] - top_right[1])) // 4
    return center_x, center_y, horizontal_x, horizontal_y, vertical_x, vertical_y


def has_frame_border_contrast(black_mask, quad):
    edge_hits = 0
    edge_total = 0
    for index in range(4):
        first = quad[index]
        second = quad[(index + 1) % 4]
        for step in range(1, 10):
            x = first[0] + (second[0] - first[0]) * step // 10
            y = first[1] + (second[1] - first[1]) * step // 10
            edge_total += 1
            if pixel_is_set(black_mask, x, y):
                edge_hits += 1

    center_x, center_y, ux, uy, vx, vy = quad_basis(quad)
    interior_hits = 0
    interior_total = 0
    for horizontal_scale in (-500, -250, 0, 250, 500):
        for vertical_scale in (-500, -250, 0, 250, 500):
            x = center_x + (ux * horizontal_scale + vx * vertical_scale) // 1000
            y = center_y + (uy * horizontal_scale + vy * vertical_scale) // 1000
            interior_total += 1
            if pixel_is_set(black_mask, x, y):
                interior_hits += 1

    edge_ratio = edge_hits / float(max(1, edge_total))
    interior_ratio = interior_hits / float(max(1, interior_total))
    return edge_ratio >= FRAME_EDGE_HIT_MIN and interior_ratio <= FRAME_INTERIOR_HIT_MAX


def make_lab_mask(source_img, threshold, close_first=False, preserve_thin=False):
    """LAB 二值化；用腐蚀/膨胀组合实现 OpenCV 的开闭运算。"""
    mask = source_img.copy()
    mask.binary([threshold])
    if preserve_thin:
        # 400x240 识别图中的红圈常只有 1 个像素宽，不能做腐蚀。
        # 轻微膨胀连接断点，后面的径向/角度证据负责去除杂点。
        mask.dilate(1)
    elif close_first:
        # 黑边只闭运算一次，连接断点但不连续腐蚀远处的细边。
        mask.dilate(1)
        mask.erode(1)
    else:
        mask.erode(1)
        mask.dilate(1)
        mask.dilate(1)
        mask.erode(1)
    return mask.to_grayscale()


def count_bits(value):
    count = 0
    while value:
        count += value & 1
        value >>= 1
    return count


def normalized_sample_point(center, basis, radial_scale, direction):
    center_x, center_y = center
    ux, uy, vx, vy = basis
    direction_x, direction_y = direction
    x_offset = radial_scale * (ux * direction_x + vx * direction_y) // 1000000
    y_offset = radial_scale * (uy * direction_x + vy * direction_y) // 1000000
    return center_x + x_offset, center_y + y_offset


def measure_red_symmetry(red_mask, quad, center):
    """不依赖完整轮廓，按角度覆盖和分离半径带判断断开的同心圆弧。"""
    _, _, ux, uy, vx, vy = quad_basis(quad)
    basis = (ux, uy, vx, vy)
    accepted_radii = []
    all_sector_bits = 0
    hit_total = 0

    for radial_scale in RADIAL_SCALES:
        radius_hits = 0
        for sector, direction in enumerate(ANGLE_VECTORS):
            matched = False
            for adjusted_scale in (
                radial_scale - RADIAL_TOLERANCE,
                radial_scale,
                radial_scale + RADIAL_TOLERANCE,
            ):
                x, y = normalized_sample_point(center, basis, adjusted_scale, direction)
                if pixel_is_set(red_mask, x, y):
                    matched = True
                    break
            if matched:
                radius_hits += 1
                all_sector_bits |= 1 << sector
        if radius_hits >= RADIUS_HITS_MIN:
            accepted_radii.append(radial_scale)
            hit_total += radius_hits

    radial_bands = 0
    previous_radius = -1000
    for radial_scale in accepted_radii:
        if radial_scale - previous_radius > RADIAL_BAND_GAP:
            radial_bands += 1
        previous_radius = radial_scale

    sectors = count_bits(all_sector_bits)
    valid = radial_bands >= RED_BANDS_MIN and sectors >= RED_SECTORS_MIN
    score = radial_bands * 100 + sectors * 5 + hit_total
    return valid, score, radial_bands, sectors


def measure_red_blob_symmetry(red_mask, quad, center):
    """用 CanMV C 层 find_blobs 统计圆弧，避免逐像素采样拖慢主循环。"""
    roi = inner_roi_from_bbox(bbox_from_quad(quad))
    try:
        blobs = red_mask.find_blobs(
            [(128, 255)], roi=roi,
            pixels_threshold=3, area_threshold=4, merge=False,
        )
    except Exception:
        return False, -1, 0, 0
    if not blobs:
        return False, -1, 0, 0

    _, _, ux, uy, vx, vy = quad_basis(quad)
    horizontal_length_sq = ux * ux + uy * uy
    vertical_length_sq = vx * vx + vy * vy
    if horizontal_length_sq <= 0 or vertical_length_sq <= 0:
        return False, -1, 0, 0

    radial_sector_bits = [0] * len(RADIAL_SCALES)
    roi_area = roi[2] * roi[3]
    for blob in blobs:
        x = object_value(blob, "x", -1)
        y = object_value(blob, "y", -1)
        width = object_value(blob, "w", 0)
        height = object_value(blob, "h", 0)
        pixels = object_value(blob, "pixels", 0)
        if x < 0 or y < 0 or width <= 0 or height <= 0:
            continue
        blob_area = width * height
        density = pixels / float(max(1, blob_area))
        if blob_area > roi_area * 0.10 and density > 0.65:
            continue

        blob_center_x = x + width // 2
        blob_center_y = y + height // 2
        delta_x = blob_center_x - center[0]
        delta_y = blob_center_y - center[1]
        normalized_x = (delta_x * ux + delta_y * uy) * 1000 // horizontal_length_sq
        normalized_y = (delta_x * vx + delta_y * vy) * 1000 // vertical_length_sq
        radial_scale = safe_int(math.sqrt(normalized_x * normalized_x + normalized_y * normalized_y))
        if radial_scale < RADIAL_SCALES[0] - RADIAL_BAND_GAP:
            continue

        radial_index = min(
            range(len(RADIAL_SCALES)),
            key=lambda index: abs(RADIAL_SCALES[index] - radial_scale),
        )
        if abs(RADIAL_SCALES[radial_index] - radial_scale) > RADIAL_BAND_GAP:
            continue

        sector = 0
        best_dot = None
        for index, direction in enumerate(ANGLE_VECTORS):
            dot = normalized_x * direction[0] + normalized_y * direction[1]
            if best_dot is None or dot > best_dot:
                best_dot = dot
                sector = index
        radial_sector_bits[radial_index] |= 1 << sector

    accepted_indices = [
        index for index, bits in enumerate(radial_sector_bits)
        if count_bits(bits) >= BLOB_RADIUS_HITS_MIN
    ]
    radial_bands = 0
    previous_scale = -1000
    for index in accepted_indices:
        radial_scale = RADIAL_SCALES[index]
        if radial_scale - previous_scale > RADIAL_BAND_GAP:
            radial_bands += 1
        previous_scale = radial_scale
    all_sector_bits = 0
    hit_total = 0
    for bits in radial_sector_bits:
        all_sector_bits |= bits
        hit_total += count_bits(bits)
    sectors = count_bits(all_sector_bits)
    valid = radial_bands >= RED_BANDS_MIN and sectors >= RED_SECTORS_MIN
    score = radial_bands * 100 + sectors * 5 + hit_total
    return valid, score, radial_bands, sectors


def inner_roi_from_bbox(bbox):
    x, y, width, height = bbox
    inset_x = max(4, width // 12)
    inset_y = max(4, height // 12)
    roi_x = max(0, x + inset_x)
    roi_y = max(0, y + inset_y)
    roi_w = max(1, min(DETECT_W - roi_x, width - inset_x * 2))
    roi_h = max(1, min(DETECT_H - roi_y, height - inset_y * 2))
    return roi_x, roi_y, roi_w, roi_h


def red_extent_center(red_mask, bbox):
    roi = inner_roi_from_bbox(bbox)
    try:
        blobs = red_mask.find_blobs(
            [(128, 255)], roi=roi,
            pixels_threshold=4, area_threshold=6, merge=False
        )
    except Exception:
        return None
    if not blobs:
        return None

    min_x = DETECT_W
    min_y = DETECT_H
    max_x = 0
    max_y = 0
    accepted = 0
    roi_area = roi[2] * roi[3]
    for blob in blobs:
        x = object_value(blob, "x", -1)
        y = object_value(blob, "y", -1)
        width = object_value(blob, "w", 0)
        height = object_value(blob, "h", 0)
        pixels = object_value(blob, "pixels", 0)
        area = width * height
        if x < 0 or width <= 0 or height <= 0:
            continue
        density = pixels / float(max(1, area))
        if area > roi_area * 0.08 and density > 0.65:
            continue
        min_x = min(min_x, x)
        min_y = min(min_y, y)
        max_x = max(max_x, x + width)
        max_y = max(max_y, y + height)
        accepted += 1
    if not accepted:
        return None
    return (min_x + max_x) // 2, (min_y + max_y) // 2


def best_red_center(red_mask, quad, bbox):
    basis_values = quad_basis(quad)
    frame_center = (basis_values[0], basis_values[1])
    # 先走 C 层 blob 统计，正常帧不再进入逐像素采样。
    blob_evidence = measure_red_blob_symmetry(red_mask, quad, frame_center)
    if blob_evidence[0]:
        return frame_center, blob_evidence

    # 黑框对角线交点通常就是靶心；仅在 blob 证据不足时做备用采样。
    frame_evidence = measure_red_symmetry(red_mask, quad, frame_center)
    if frame_evidence[0]:
        return frame_center, frame_evidence

    candidates = []
    extent_center = red_extent_center(red_mask, bbox)
    if extent_center is not None:
        max_offset = max(8, safe_int(min(bbox[2], bbox[3]) * RED_CENTER_OFFSET_RATIO))
        dx = extent_center[0] - frame_center[0]
        dy = extent_center[1] - frame_center[1]
        if dx * dx + dy * dy <= max_offset * max_offset:
            candidates.append(extent_center)
            candidates.append(
                ((frame_center[0] + extent_center[0]) // 2,
                 (frame_center[1] + extent_center[1]) // 2)
            )

    best_center = None
    best_evidence = (False, -1, 0, 0)
    seen = set()
    for center in candidates:
        if center in seen:
            continue
        seen.add(center)
        evidence = measure_red_symmetry(red_mask, quad, center)
        if evidence[0] and evidence[1] > best_evidence[1]:
            best_center = center
            best_evidence = evidence
    return best_center, best_evidence


def select_best_detection(candidates):
    valid_candidates = [candidate for candidate in candidates if candidate.get("red_valid", False)]
    if not valid_candidates:
        return None
    return max(valid_candidates, key=lambda candidate: (candidate["red_score"], candidate["quad_area"]))


def detect_target(source_img):
    black_mask = make_lab_mask(source_img, BLACK_FRAME_THRESHOLD, close_first=True)
    red_mask = make_lab_mask(source_img, RED_RING_THRESHOLD, preserve_thin=True)
    try:
        records = cv_lite.grayscale_find_rectangles_with_corners(
            [DETECT_H, DETECT_W], black_mask.to_numpy_ref(),
            CV_CANNY_LOW, CV_CANNY_HIGH,
            CV_APPROX_EPSILON, CV_AREA_MIN_RATIO,
            CV_MAX_ANGLE_COS, CV_GAUSSIAN_SIZE,
        )
    except Exception as exc:
        print("cv_lite rectangle error:", exc)
        records = []

    candidates = []
    geometry_quads = []
    for record in records or []:
        quad, bbox = cv_record_to_quad(record)
        if not is_quad_geometry_valid(quad, bbox):
            continue
        if not has_frame_border_contrast(black_mask, quad):
            continue
        geometry_quads.append(quad)
        center, evidence = best_red_center(red_mask, quad, bbox)
        candidates.append({
            "quad": quad,
            "bbox": bbox,
            "center": center,
            "red_valid": evidence[0],
            "red_score": evidence[1],
            "red_bands": evidence[2],
            "red_sectors": evidence[3],
            "quad_area": polygon_area(quad),
        })

    best = select_best_detection(candidates)
    debug_quad = None
    if best is not None:
        debug_quad = best["quad"]
    elif geometry_quads:
        debug_quad = max(geometry_quads, key=polygon_area)
    red_valid_count = sum(1 for candidate in candidates if candidate["red_valid"])
    stats = (len(records or []), len(geometry_quads), red_valid_count)
    return best, debug_quad, stats


class TargetTracker:
    def __init__(self):
        self.pending = None
        self.pending_count = 0
        self.locked = False
        self.history = []
        self.missed_frames = 0

    def clear(self):
        self.pending = None
        self.pending_count = 0
        self.locked = False
        self.history = []
        self.missed_frames = 0

    def is_close(self, first, second):
        dx = first[0] - second[0]
        dy = first[1] - second[1]
        return dx * dx + dy * dy <= TRACK_MAX_JUMP * TRACK_MAX_JUMP

    def filtered_center(self):
        return (
            median_int([point[0] for point in self.history]),
            median_int([point[1] for point in self.history]),
        )

    def update(self, center):
        if center is None:
            if self.locked and self.missed_frames < TRACK_MISSED_FRAMES:
                self.missed_frames += 1
                return self.filtered_center()
            self.clear()
            return None

        center = (safe_int(center[0]), safe_int(center[1]))
        self.missed_frames = 0
        if self.locked:
            if not self.is_close(center, self.history[-1]):
                self.clear()
                self.pending = center
                self.pending_count = 1
                return None
            self.history.append(center)
            if len(self.history) > TRACK_HISTORY:
                self.history.pop(0)
            return self.filtered_center()

        if self.pending is not None and self.is_close(center, self.pending):
            first = self.pending
            self.pending_count += 1
            self.pending = center
            if self.pending_count >= TRACK_CONFIRM_FRAMES:
                self.locked = True
                self.history = [first, center]
                return self.filtered_center()
            return None

        self.pending = center
        self.pending_count = 1
        return None


def send_uart(uart, ok, cx=0, cy=0, err=""):
    if uart is None:
        return
    if ok:
        error_x = cx - DETECT_CENTER_X
        error_y = cy - DETECT_CENTER_Y
        uart.write(
            "VISION,MODE=TARGET,OK=1,CX={},CY={},ERR_X={:+d},ERR_Y={:+d}\r\n".format(
                cx, cy, error_x, error_y
            )
        )
    else:
        uart.write("VISION,MODE=TARGET,OK=0,ERR={}\r\n".format(err))


def preview_point(point):
    return point[0] * DISPLAY_SCALE_X, point[1] * DISPLAY_SCALE_Y


def draw_quad(preview_img, quad, color, thickness=2):
    if quad is None:
        return
    for index in range(4):
        first = preview_point(quad[index])
        second = preview_point(quad[(index + 1) % 4])
        preview_img.draw_line(
            first[0], first[1], second[0], second[1],
            color=color, thickness=thickness,
        )


def draw_preview_result(preview_img, detection, debug_quad, locked_center):
    preview_img.draw_cross(
        PREVIEW_W // 2, PREVIEW_H // 2,
        color=(0, 0, 255), size=14, thickness=2,
    )
    if debug_quad is not None:
        draw_quad(preview_img, debug_quad, (255, 255, 0), 2)
    if detection is not None:
        draw_quad(preview_img, detection["quad"], (0, 255, 0), 3)
    if locked_center is not None:
        target = preview_point(locked_center)
        preview_img.draw_cross(
            target[0], target[1],
            color=(255, 0, 0), size=16, thickness=3,
        )
        preview_img.draw_line(
            PREVIEW_W // 2, PREVIEW_H // 2, target[0], target[1],
            color=(255, 255, 0), thickness=2,
        )


def main():
    sensor = None
    uart = None
    try:
        print(SCRIPT_VERSION)
        print("BLACK LAB:", BLACK_FRAME_THRESHOLD)
        print("RED LAB:", RED_RING_THRESHOLD)
        print("PREVIEW: %dx%d DETECT: %dx%d" % (PREVIEW_W, PREVIEW_H, DETECT_W, DETECT_H))

        sensor = Sensor(id=2, fps=60)
        sensor.reset()
        sensor.set_framesize(width=PREVIEW_W, height=PREVIEW_H, chn=CAM_CHN_ID_0)
        sensor.set_pixformat(Sensor.RGB565, chn=CAM_CHN_ID_0)
        sensor.set_framesize(width=DETECT_W, height=DETECT_H, chn=CAM_CHN_ID_1)
        sensor.set_pixformat(Sensor.RGB565, chn=CAM_CHN_ID_1)

        Display.init(
            Display.ST7701, width=PREVIEW_W, height=PREVIEW_H,
            fps=60, to_ide=True, quality=50,
        )
        MediaManager.init()
        sensor.run()

        try:
            uart = UART(UART_ID, baudrate=UART_BAUD, bits=8, parity=None, stop=1)
        except Exception as exc:
            print("uart disabled:", exc)
            uart = None

        tracker = TargetTracker()
        clock = time.clock()
        frame_count = 0
        process_count = 0
        last_uart_state = None
        detection = None
        debug_quad = None
        locked_center = None
        stats = (0, 0, 0)

        while True:
            os.exitpoint()
            clock.tick()
            frame_count += 1
            preview_img = sensor.snapshot(chn=CAM_CHN_ID_0)

            if frame_count % DETECT_EVERY_N_FRAMES == 0:
                process_count += 1
                detect_img = sensor.snapshot(chn=CAM_CHN_ID_1)
                detection, debug_quad, stats = detect_target(detect_img)
                raw_center = detection["center"] if detection is not None else None
                locked_center = tracker.update(raw_center)
                uart_state = locked_center is not None
                if uart_state != last_uart_state or process_count % UART_INTERVAL == 0:
                    if uart_state:
                        send_uart(uart, True, locked_center[0], locked_center[1])
                    else:
                        reason = "NO_FRAME" if debug_quad is None else "NO_RED_RINGS"
                        send_uart(uart, False, err=reason)
                    last_uart_state = uart_state
                detect_img = None

            draw_preview_result(preview_img, detection, debug_quad, locked_center)
            Display.show_image(preview_img, x=0, y=0)

            if frame_count % 60 == 0:
                red_bands = detection["red_bands"] if detection is not None else 0
                red_sectors = detection["red_sectors"] if detection is not None else 0
                print(
                    "fps=%.1f raw=%d quad=%d red=%d bands=%d sectors=%d lock=%d" % (
                        clock.fps(), stats[0], stats[1], stats[2],
                        red_bands, red_sectors, 1 if locked_center is not None else 0,
                    )
                )
                gc.collect()

    except KeyboardInterrupt:
        print("user stop")
    except BaseException as exc:
        print("target detect error:", exc)
        try:
            import sys
            sys.print_exception(exc)
        except Exception:
            pass
    finally:
        if sensor is not None:
            try:
                sensor.stop()
            except Exception:
                pass
        try:
            Display.deinit()
        except Exception:
            pass
        os.exitpoint(os.EXITPOINT_ENABLE_SLEEP)
        time.sleep_ms(100)
        try:
            MediaManager.deinit()
        except Exception:
            pass


if __name__ == "__main__":
    main()
