from __future__ import annotations

from pathlib import Path
from typing import Callable

import httpx
import pytest
from fastapi.testclient import TestClient


JPEG = b"\xff\xd8own-target-frame\xff\xd9"
MJPEG = (
    b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
    + str(len(JPEG)).encode()
    + b"\r\n\r\n"
    + JPEG
    + b"\r\n"
)


@pytest.fixture
def legacy_transport() -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.startswith("/api/v1/"):
            return httpx.Response(404, json={"detail": "not implemented"})
        if path == "/stats.json":
            return httpx.Response(
                200,
                json={
                    "ok": True,
                    "frame_ok": True,
                    "locked": True,
                    "cx": 321,
                    "cy": 239,
                    "error_x": 1,
                    "error_y": -1,
                    "confidence": 0.92,
                    "fps": 18.7,
                    "scan_mode": "roi",
                },
            )
        if path == "/snapshot.jpg":
            return httpx.Response(200, content=JPEG, headers={"content-type": "image/jpeg"})
        if path == "/stream.mjpg":
            return httpx.Response(
                200,
                content=MJPEG,
                headers={"content-type": "multipart/x-mixed-replace; boundary=frame"},
            )
        return httpx.Response(404)

    return httpx.MockTransport(handler)


@pytest.fixture
def client_factory(tmp_path: Path) -> Callable[..., TestClient]:
    clients: list[TestClient] = []

    def make(transport: httpx.BaseTransport, **overrides: object) -> TestClient:
        from backend.app import create_app
        from backend.config import Settings

        settings = Settings(
            k230_base_url="http://k230.test",
            data_dir=tmp_path,
            monitor_interval_s=0,
            **overrides,
        )
        client = TestClient(create_app(settings=settings, transport=transport))
        clients.append(client)
        return client

    yield make
    for client in clients:
        client.close()
