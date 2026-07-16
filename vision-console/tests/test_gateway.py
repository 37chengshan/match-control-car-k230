from __future__ import annotations

import httpx

from conftest import JPEG, MJPEG


def test_legacy_k230_is_normalized_to_versioned_status(client_factory, legacy_transport):
    client = client_factory(legacy_transport)

    response = client.get("/api/v1/status")

    assert response.status_code == 200
    body = response.json()
    assert body["schema_version"] == "1.0"
    assert body["connection"]["state"] == "online"
    assert body["connection"]["source_contract"] == "legacy"
    assert body["detection"]["locked"] is True
    assert body["detection"]["center"] == {"x": 321, "y": 239}
    assert body["performance"]["detect_fps"] == 18.7
    assert body["performance"]["preview_fps"] is None
    assert body["performance"]["fps_source"] == "legacy_loop_only"
    assert body["gateway"]["stream_hub"] == {}


def test_separate_capture_detection_and_preview_rates_are_preserved(client_factory):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.startswith("/api/v1/"):
            return httpx.Response(404)
        if request.url.path == "/stats.json":
            return httpx.Response(200, json={
                "ok": False,
                "fps": 9.1,
                "capture_fps": 30.29,
                "detect_fps": 11.74,
                "preview_fps": 29.85,
            })
        return httpx.Response(404)

    client = client_factory(httpx.MockTransport(handler))

    performance = client.get("/api/v1/status").json()["performance"]

    assert performance["capture_fps"] == 30.29
    assert performance["detect_fps"] == 11.74
    assert performance["preview_fps"] == 29.85
    assert performance["loop_fps"] == 9.1
    assert performance["fps_source"] == "separate_counters"


def test_views_expose_planned_registry_but_mark_unsupported_legacy_views(client_factory, legacy_transport):
    client = client_factory(legacy_transport)

    response = client.get("/api/v1/views")

    assert response.status_code == 200
    views = {item["key"]: item for item in response.json()["views"]}
    assert set(views) == {
        "raw",
        "annotated",
        "binary_black",
        "binary_red",
        "gray",
        "edges",
        "canonical_target",
    }
    assert views["annotated"]["available"] is True
    assert views["raw"]["available"] is False
    assert views["raw"]["reason"] == "legacy_k230_supports_annotated_only"


def test_v1_view_ids_are_normalized_to_frontend_keys(client_factory):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/views":
            return httpx.Response(200, json={
                "schema_version": "1.0",
                "views": [
                    {"id": "raw", "name": "原始画面", "available": True, "stream_fps": 10.0},
                    {"id": "annotated", "name": "识别画面", "available": True, "stream_fps": 30.0},
                ],
            })
        return httpx.Response(404)

    client = client_factory(httpx.MockTransport(handler))

    body = client.get("/api/v1/views").json()

    assert body["source_contract"] == "v1"
    assert [view["key"] for view in body["views"]] == ["raw", "annotated"]
    assert [view["stream_fps"] for view in body["views"]] == [10.0, 30.0]
    assert all("id" not in view for view in body["views"])


def test_frame_and_stream_are_byte_for_byte_proxies(client_factory, legacy_transport):
    client = client_factory(legacy_transport)

    frame = client.get("/api/v1/frames/annotated.jpg")
    stream = client.get("/api/v1/streams/annotated.mjpg")

    assert frame.status_code == 200
    assert frame.content == JPEG
    assert frame.headers["cache-control"] == "no-store"
    assert stream.status_code == 200
    assert stream.content == MJPEG
    assert stream.headers["content-type"].startswith("multipart/x-mixed-replace")


def test_unavailable_view_returns_stable_error(client_factory, legacy_transport):
    client = client_factory(legacy_transport)

    response = client.get("/api/v1/frames/raw.jpg")

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "VIEW_UNAVAILABLE"


def test_offline_k230_returns_fast_structured_state(client_factory):
    def fail(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("board disconnected")

    client = client_factory(httpx.MockTransport(fail))

    response = client.get("/api/v1/status")

    assert response.status_code == 200
    body = response.json()
    assert body["connection"]["state"] == "offline"
    assert body["detection"]["ok"] is False
    assert body["error"]["code"] == "K230_OFFLINE"


def test_reconnect_discards_stale_upstream_connection_pool(client_factory):
    attempts = {"count": 0}

    def reconnecting_transport(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/status":
            attempts["count"] += 1
            if attempts["count"] == 1:
                raise httpx.ReadTimeout("stale forwarded connection")
            return httpx.Response(200, json={
                "connection": {"state": "online", "camera": "online", "frame_age_ms": 0},
                "detection": {"ok": False, "locked": False},
                "performance": {"capture_fps": 30.0, "detect_fps": 6.0, "preview_fps": 30.0},
            })
        return httpx.Response(404)

    client = client_factory(httpx.MockTransport(reconnecting_transport))

    assert client.get("/api/v1/status").json()["connection"]["state"] == "offline"
    recovered = client.post("/api/v1/reconnect")

    assert recovered.status_code == 200
    assert recovered.json()["connection"]["state"] == "online"
    assert attempts["count"] == 2


def test_dashboard_html_is_served_with_human_readable_states(client_factory, legacy_transport):
    client = client_factory(legacy_transport)

    response = client.get("/")

    assert response.status_code == 200
    assert "K230 视觉控制台" in response.text
    assert "当前未识别到目标" in response.text
    assert "摄像头没有新画面" in response.text
