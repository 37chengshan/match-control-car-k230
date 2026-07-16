from __future__ import annotations

import time
from types import SimpleNamespace


def mjpeg_part(index: int) -> bytes:
    jpeg = b"\xff\xd8" + bytes([index]) + b"\xff\xd9"
    return (
        b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
        + str(len(jpeg)).encode()
        + b"\r\n\r\n"
        + jpeg
        + b"\r\n"
    )


class FakeK230:
    def __init__(self) -> None:
        self.calls = 0

    def open_stream(self, view: str):
        self.calls += 1
        response = SimpleNamespace(headers={"content-type": "multipart/x-mixed-replace; boundary=frame"})

        def chunks():
            for index in range(8):
                time.sleep(0.015)
                yield mjpeg_part(index)

        return response, chunks()


def test_two_subscribers_share_one_upstream_and_receive_complete_parts():
    from backend.stream_hub import StreamHub

    upstream = FakeK230()
    hub = StreamHub(upstream, idle_timeout_s=0.2)
    first = hub.subscribe("annotated")
    second = hub.subscribe("annotated")
    try:
        part_a = next(first)
        part_b = next(second)

        assert upstream.calls == 1
        assert part_a.startswith(b"--frame\r\nContent-Type: image/jpeg")
        assert part_b.startswith(b"--frame\r\nContent-Type: image/jpeg")
        assert hub.stats()["annotated"]["subscribers"] == 2
    finally:
        first.close()
        second.close()
        hub.close()


def test_slow_subscriber_queue_is_bounded_and_drops_old_parts():
    from backend.stream_hub import StreamHub

    upstream = FakeK230()
    hub = StreamHub(upstream, queue_size=1, idle_timeout_s=0.2)
    subscriber = hub.subscribe("annotated")
    try:
        first = next(subscriber)
        time.sleep(0.09)
        latest = next(subscriber)

        assert first != latest
        assert hub.stats()["annotated"]["dropped_parts"] > 0
    finally:
        subscriber.close()
        hub.close()


def test_immediate_resubscribe_after_last_close_starts_fresh_upstream():
    from backend.stream_hub import StreamHub

    upstream = FakeK230()
    hub = StreamHub(upstream, idle_timeout_s=0.2)
    first = hub.subscribe("annotated")
    try:
        assert next(first).startswith(b"--frame")
    finally:
        first.close()

    second = hub.subscribe("annotated")
    try:
        assert next(second).startswith(b"--frame")
        assert upstream.calls == 2
    finally:
        second.close()
        hub.close()
