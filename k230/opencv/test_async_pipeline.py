import importlib.util
import json
import sys
import threading
import time
import urllib.request
from pathlib import Path

import numpy as np
import pytest


MODULE_PATH = Path(__file__).with_name("opencv_target_detect.py")
SPEC = importlib.util.spec_from_file_location("opencv_target_detect_async", MODULE_PATH)
MODULE = importlib.util.module_from_spec(SPEC)
sys.modules["opencv_target_detect_async"] = MODULE
SPEC.loader.exec_module(MODULE)


class FakeCapture:
    def __init__(self, period_s=0.002):
        self.period_s = period_s
        self.reads = 0
        self.released = False

    def read(self):
        time.sleep(self.period_s)
        self.reads += 1
        frame = np.full((24, 32, 3), self.reads % 255, dtype=np.uint8)
        return True, frame

    def release(self):
        self.released = True

    def isOpened(self):
        return True


class OnePixelCapture(FakeCapture):
    def __init__(self, pixel):
        super().__init__(period_s=0.001)
        self.pixel = np.asarray(pixel, dtype=np.uint8)

    def read(self):
        time.sleep(self.period_s)
        self.reads += 1
        return True, self.pixel.reshape(1, 1, 3).copy()


class SlowRecordingStreamer:
    def __init__(self, delay_s=0.01):
        self.delay_s = delay_s
        self.calls = 0
        self.last_stats = None
        self.updated = threading.Event()

    def update(self, _frame, stats=None):
        time.sleep(self.delay_s)
        self.calls += 1
        self.last_stats = dict(stats or {})
        self.updated.set()
        return True


class MainRecordingStreamer(SlowRecordingStreamer):
    instances = []

    def __init__(self, port=0, preview_width=0):
        super().__init__(delay_s=0.0)
        self.port = port
        self.preview_width = preview_width
        self.started = False
        self.closed = False
        self.instances.append(self)

    def start(self):
        self.started = True

    def close(self):
        self.closed = True


class DisconnectingWriter:
    def write(self, _data):
        raise BrokenPipeError("client closed stream")


class SlowDetector:
    def __init__(self, delay_s=0.018):
        self.delay_s = delay_s
        self.calls = 0

    def detect(self, _frame):
        time.sleep(self.delay_s)
        self.calls += 1
        return None


def test_latest_frame_buffer_drops_stale_frames_for_each_consumer():
    frames = MODULE.LatestFrameBuffer()
    first = frames.publish(np.full((2, 2, 3), 1, np.uint8), captured_at=1.0)
    frames.publish(np.full((2, 2, 3), 2, np.uint8), captured_at=2.0)
    frames.publish(np.full((2, 2, 3), 3, np.uint8), captured_at=3.0)

    latest = frames.wait_next(first.sequence, timeout=0.01)

    assert latest is not None
    assert latest.sequence == 3
    assert latest.dropped == 1
    assert latest.captured_at == 3.0
    assert int(latest.frame[0, 0, 0]) == 3


def test_moving_rate_reports_events_per_second_from_a_time_window():
    rate = MODULE.MovingRate(window_seconds=2.0)

    rate.mark(10.0)
    rate.mark(10.1)
    rate.mark(10.2)

    assert rate.value() == pytest.approx(10.0)


def test_camera_capture_worker_keeps_reading_while_consumer_is_slow():
    capture = FakeCapture(period_s=0.002)
    frames = MODULE.LatestFrameBuffer()
    worker = MODULE.CameraCaptureWorker(capture, frames=frames)
    worker.start()
    try:
        first = frames.wait_next(0, timeout=0.5)
        assert first is not None
        time.sleep(0.03)
        latest = frames.wait_next(first.sequence, timeout=0.5)

        assert latest is not None
        assert latest.sequence >= first.sequence + 5
        assert latest.dropped >= 4
        assert worker.capture_fps > 100.0
    finally:
        worker.stop()


def test_numeric_camera_rgb_frame_is_converted_once_to_opencv_bgr():
    capture = OnePixelCapture([255, 0, 0])  # red in the K230 RGB array
    frames = MODULE.LatestFrameBuffer()
    worker = MODULE.CameraCaptureWorker(
        capture,
        frames=frames,
        max_frames=1,
        input_color="rgb",
    )

    worker.start()
    try:
        packet = frames.wait_next(0, timeout=0.5)
        assert packet is not None
        assert packet.frame[0, 0].tolist() == [0, 0, 255]
    finally:
        worker.stop()


def test_file_or_video_bgr_frame_is_not_converted_again():
    capture = OnePixelCapture([0, 0, 255])  # red in ordinary OpenCV BGR
    frames = MODULE.LatestFrameBuffer()
    worker = MODULE.CameraCaptureWorker(
        capture,
        frames=frames,
        max_frames=1,
        input_color="bgr",
    )

    worker.start()
    try:
        packet = frames.wait_next(0, timeout=0.5)
        assert packet is not None
        assert packet.frame[0, 0].tolist() == [0, 0, 255]
    finally:
        worker.stop()


def test_only_numeric_camera_sources_use_k230_rgb_input_order():
    assert MODULE._capture_input_color(1) == "rgb"
    assert MODULE._capture_input_color("recording.avi") == "bgr"


def test_preview_worker_is_independent_and_publishes_split_fps_stats():
    capture = FakeCapture(period_s=0.002)
    frames = MODULE.LatestFrameBuffer()
    capture_worker = MODULE.CameraCaptureWorker(capture, frames=frames)
    state = MODULE.LatestDetectionState()
    streamer = SlowRecordingStreamer(delay_s=0.012)
    preview = MODULE.PreviewWorker(
        frames,
        state,
        streamer,
        capture_fps=lambda: capture_worker.capture_fps,
    )

    capture_worker.start()
    preview.start()
    try:
        assert streamer.updated.wait(0.75)
        time.sleep(0.06)
        assert capture_worker.frames_captured > streamer.calls
        assert streamer.last_stats is not None
        assert {
            "capture_fps",
            "detect_fps",
            "preview_fps",
            "fps",
            "capture_frame_id",
            "detection_frame_id",
            "preview_dropped_frames",
        } <= streamer.last_stats.keys()
        assert streamer.last_stats["fps"] == streamer.last_stats["preview_fps"]
    finally:
        preview.stop()
        capture_worker.stop()


def test_detection_worker_consumes_latest_frame_without_throttling_capture():
    capture = FakeCapture(period_s=0.002)
    frames = MODULE.LatestFrameBuffer()
    capture_worker = MODULE.CameraCaptureWorker(capture, frames=frames)
    detector = SlowDetector(delay_s=0.018)
    state = MODULE.LatestDetectionState()
    detection_worker = MODULE.DetectionWorker(
        frames,
        detector,
        state,
        detect_every=1,
        full_scan_every=0,
    )

    capture_worker.start()
    detection_worker.start()
    try:
        time.sleep(0.12)
        snapshot = state.snapshot()

        assert detector.calls >= 3
        assert capture_worker.frames_captured > detector.calls * 3
        assert snapshot.frame_id > 0
        assert snapshot.detect_fps > 0
        assert snapshot.dropped_frames > 0
    finally:
        detection_worker.stop()
        capture_worker.stop()


def test_detection_rate_limit_leaves_time_for_single_core_capture_and_preview():
    capture = FakeCapture(period_s=0.002)
    frames = MODULE.LatestFrameBuffer()
    capture_worker = MODULE.CameraCaptureWorker(capture, frames=frames)
    detector = SlowDetector(delay_s=0.01)
    state = MODULE.LatestDetectionState()
    detection_worker = MODULE.DetectionWorker(
        frames,
        detector,
        state,
        max_detect_fps=20.0,
    )

    capture_worker.start()
    detection_worker.start()
    try:
        time.sleep(0.19)
        snapshot = state.snapshot()

        assert 2 <= detector.calls <= 5
        assert snapshot.detect_fps <= 22.0
        assert capture_worker.frames_captured >= 40
    finally:
        detection_worker.stop()
        capture_worker.stop()


def test_preview_reports_detection_rate_from_detection_state_not_capture_rate():
    frames = MODULE.LatestFrameBuffer()
    state = MODULE.LatestDetectionState()
    state.publish(
        detection=None,
        locked=None,
        frame_id=7,
        scan_mode="full",
        detect_fps=6.5,
        dropped_frames=4,
    )
    streamer = SlowRecordingStreamer(delay_s=0.005)
    preview = MODULE.PreviewWorker(
        frames,
        state,
        streamer,
        capture_fps=lambda: 30.25,
    )
    preview.start()
    try:
        frames.publish(np.zeros((24, 32, 3), np.uint8))
        assert streamer.updated.wait(0.5)

        assert streamer.last_stats["capture_fps"] == pytest.approx(30.25)
        assert streamer.last_stats["detect_fps"] == pytest.approx(6.5)
        assert streamer.last_stats["preview_fps"] != pytest.approx(30.25)
        assert streamer.last_stats["detection_dropped_frames"] == 4
        assert streamer.last_stats["detection_frame_id"] == 7
    finally:
        preview.stop()
        frames.close()


def test_frame_streamer_update_reports_success_for_preview_rate_accounting():
    streamer = MODULE.FrameStreamer(port=0)

    assert streamer.jpeg_quality == 70
    assert streamer.update(np.zeros((10, 10, 3), np.uint8), {"ok": False}) is True


def test_frame_streamer_downscales_mjpeg_without_upscaling_small_frames():
    streamer = MODULE.FrameStreamer(port=0)

    assert streamer.preview_interpolation == MODULE.cv2.INTER_LINEAR
    assert streamer.update(np.zeros((480, 640, 3), np.uint8), {}) is True
    large_jpeg = np.frombuffer(streamer.jpeg(), dtype=np.uint8)
    large = MODULE.cv2.imdecode(large_jpeg, MODULE.cv2.IMREAD_COLOR)
    assert large.shape[:2] == (360, 480)

    assert streamer.update(np.zeros((120, 160, 3), np.uint8), {}) is True
    small_jpeg = np.frombuffer(streamer.jpeg(), dtype=np.uint8)
    small = MODULE.cv2.imdecode(small_jpeg, MODULE.cv2.IMREAD_COLOR)
    assert small.shape[:2] == (120, 160)


def _decode_jpeg(payload):
    return MODULE.cv2.imdecode(np.frombuffer(payload, np.uint8), MODULE.cv2.IMREAD_COLOR)


def test_versioned_views_expose_true_raw_and_annotated_frames():
    streamer = MODULE.FrameStreamer(port=0, preview_width=0)
    raw = np.full((32, 48, 3), [0, 0, 255], np.uint8)
    annotated = np.full((32, 48, 3), [255, 0, 0], np.uint8)

    streamer.update_raw(raw, frame_id=7)
    streamer.update(annotated, {"capture_frame_id": 7})
    raw_image = _decode_jpeg(streamer.view_jpeg("raw")[0])
    annotated_image = _decode_jpeg(streamer.view_jpeg("annotated")[0])

    assert raw_image[..., 2].mean() > raw_image[..., 0].mean() + 150
    assert annotated_image[..., 0].mean() > annotated_image[..., 2].mean() + 150
    assert not np.array_equal(raw_image, annotated_image)


def test_versioned_binary_views_are_generated_from_bgr_raw_frame():
    streamer = MODULE.FrameStreamer(port=0, preview_width=0)
    raw = np.full((60, 90, 3), 255, np.uint8)
    raw[:, :30] = [0, 0, 0]
    raw[:, 60:] = [0, 0, 255]
    streamer.update_raw(raw, frame_id=1)

    black = MODULE.cv2.imdecode(
        np.frombuffer(streamer.view_jpeg("binary_black")[0], np.uint8),
        MODULE.cv2.IMREAD_GRAYSCALE,
    )
    red = MODULE.cv2.imdecode(
        np.frombuffer(streamer.view_jpeg("binary_red")[0], np.uint8),
        MODULE.cv2.IMREAD_GRAYSCALE,
    )

    assert black[:, :30].mean() > 240
    assert black[:, 45:55].mean() < 15
    assert red[:, 60:].mean() > 240
    assert red[:, :55].mean() < 15


def test_view_catalog_is_versioned_and_declares_low_cost_stream_rates():
    streamer = MODULE.FrameStreamer(port=0)

    payload = streamer.views_payload()

    assert payload["api_version"] == "v1"
    assert {"raw", "annotated", "binary_black", "binary_red", "gray", "edges"} == {
        item["id"] for item in payload["views"] if item["available"]
    }
    assert next(item for item in payload["views"] if item["id"] == "annotated")[
        "stream_fps"
    ] >= 25
    assert next(item for item in payload["views"] if item["id"] == "binary_red")[
        "stream_fps"
    ] <= 5


def test_storing_raw_frame_does_not_encode_an_unsubscribed_second_jpeg(monkeypatch):
    streamer = MODULE.FrameStreamer(port=0)
    calls = 0
    real_imencode = MODULE.cv2.imencode

    def recording_imencode(*args, **kwargs):
        nonlocal calls
        calls += 1
        return real_imencode(*args, **kwargs)

    monkeypatch.setattr(MODULE.cv2, "imencode", recording_imencode)
    streamer.update_raw(np.zeros((48, 64, 3), np.uint8), frame_id=1)
    streamer.update(np.zeros((48, 64, 3), np.uint8), {})

    assert calls == 1


def test_raw_and_annotated_jpeg_encoding_never_runs_concurrently(monkeypatch):
    streamer = MODULE.FrameStreamer(port=0, preview_width=0)
    streamer.update_raw(np.zeros((48, 64, 3), np.uint8), frame_id=1)
    start = threading.Barrier(3)
    overlap = threading.Barrier(2)
    state_lock = threading.Lock()
    active = 0
    max_active = 0

    def guarded_imencode(*_args, **_kwargs):
        nonlocal active, max_active
        with state_lock:
            active += 1
            max_active = max(max_active, active)
        try:
            try:
                overlap.wait(timeout=0.1)
            except threading.BrokenBarrierError:
                pass
            return True, np.array([0xFF, 0xD8, 0xFF, 0xD9], np.uint8)
        finally:
            with state_lock:
                active -= 1

    monkeypatch.setattr(MODULE.cv2, "imencode", guarded_imencode)

    def encode_annotated():
        start.wait()
        streamer.update(np.zeros((48, 64, 3), np.uint8), {})

    def encode_raw():
        start.wait()
        streamer.view_jpeg("raw")

    threads = [
        threading.Thread(target=encode_annotated),
        threading.Thread(target=encode_raw),
    ]
    for thread in threads:
        thread.start()
    start.wait()
    for thread in threads:
        thread.join(timeout=1)

    assert all(not thread.is_alive() for thread in threads)
    assert max_active == 1


def test_versioned_view_frame_endpoints_keep_legacy_snapshot_compatible():
    streamer = MODULE.FrameStreamer(port=0, preview_width=0)
    streamer.update_raw(np.full((24, 32, 3), [0, 0, 255], np.uint8), frame_id=1)
    streamer.update(np.full((24, 32, 3), [255, 0, 0], np.uint8), {})
    streamer.start()
    try:
        base = f"http://127.0.0.1:{streamer.port}"
        with urllib.request.urlopen(base + "/api/v1/views", timeout=2) as response:
            catalog = json.loads(response.read())
        with urllib.request.urlopen(base + "/api/v1/frames/raw.jpg", timeout=2) as response:
            raw_jpeg = response.read()
        with urllib.request.urlopen(base + "/snapshot.jpg", timeout=2) as response:
            legacy_jpeg = response.read()

        assert catalog["api_version"] == "v1"
        assert _decode_jpeg(raw_jpeg)[..., 2].mean() > 200
        assert _decode_jpeg(legacy_jpeg)[..., 0].mean() > 200
    finally:
        streamer.close()


def test_camera_main_never_calls_capture_set_on_old_vvcam_driver():
    import inspect

    source = inspect.getsource(MODULE.main)

    assert ".set(" not in source
    assert 'parser.add_argument("--detect-size", type=int, default=400)' in source


def test_mjpeg_client_disconnect_is_a_normal_clean_exit():
    handler = object.__new__(MODULE._StreamHandler)
    handler.path = "/stream.mjpg"
    handler.streamer = type(
        "FakeStreamer",
        (),
        {
            "view_jpeg": lambda self, _view: (b"jpeg", 1),
            "wait_for_version": lambda self, _version: None,
            "view_stream_fps": lambda self, _view: 30.0,
        },
    )()
    handler.wfile = DisconnectingWriter()
    handler.send_response = lambda _status: None
    handler.send_header = lambda _name, _value: None
    handler.end_headers = lambda: None

    handler.do_GET()


def test_main_runs_complete_async_pipeline_with_a_finite_video_source(monkeypatch):
    capture = FakeCapture(period_s=0.001)
    detector = SlowDetector(delay_s=0.001)
    MainRecordingStreamer.instances.clear()
    monkeypatch.setattr(MODULE.cv2, "VideoCapture", lambda _source: capture)
    monkeypatch.setattr(MODULE, "OpenCVTargetDetector", lambda _config: detector)
    monkeypatch.setattr(MODULE, "FrameStreamer", MainRecordingStreamer)
    monkeypatch.setattr(MODULE.cv2, "destroyAllWindows", lambda: None)

    result = MODULE.main(
        [
            "--source",
            "1",
            "--no-window",
            "--max-frames",
            "30",
            "--port",
            "0",
            "--detect-every",
            "1",
            "--max-detect-fps",
            "0",
        ]
    )

    streamer = MainRecordingStreamer.instances[-1]
    assert result == 0
    assert capture.released is True
    assert detector.calls > 0
    assert streamer.started is True
    assert streamer.closed is True
    assert streamer.calls > 0
    assert streamer.last_stats["fps"] == streamer.last_stats["preview_fps"]
