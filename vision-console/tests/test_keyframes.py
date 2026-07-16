from __future__ import annotations

from pathlib import Path

from conftest import JPEG


def test_capture_and_read_keyframe_uses_real_upstream_bytes(client_factory, legacy_transport, tmp_path: Path):
    client = client_factory(legacy_transport)

    captured = client.post(
        "/api/v1/keyframes",
        json={
            "request_id": "req-keyframe-1",
            "actor": {"type": "agent", "id": "diagnostic-agent"},
            "reason": "agent_diagnostic",
            "views": ["annotated"],
        },
    )
    listed = client.get("/api/v1/keyframes")

    assert captured.status_code == 201
    body = captured.json()
    assert body["synchronized"] is True
    assert body["views"][0]["view"] == "annotated"
    assert listed.json()["keyframes"][0]["id"] == body["id"]
    artifact = client.get(body["views"][0]["url"])
    assert artifact.content == JPEG
    files = list((tmp_path / "keyframes").rglob("*.jpg"))
    assert len(files) == 1
    assert files[0].read_bytes() == JPEG


def test_keyframe_rejects_paths_disguised_as_views(client_factory, legacy_transport):
    client = client_factory(legacy_transport)

    response = client.post(
        "/api/v1/keyframes",
        json={
            "request_id": "req-keyframe-path",
            "actor": {"type": "human", "id": "local-ui"},
            "reason": "human_capture",
            "views": ["../../outside"],
        },
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "INVALID_VIEW"
