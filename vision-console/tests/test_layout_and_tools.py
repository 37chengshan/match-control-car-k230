from __future__ import annotations


def test_default_layout_has_two_freely_selectable_cards(client_factory, legacy_transport):
    client = client_factory(legacy_transport)

    response = client.get("/api/v1/layout")

    assert response.status_code == 200
    layout = response.json()
    assert layout["columns"] == 2
    assert [card["view"] for card in layout["cards"]] == ["raw", "annotated"]
    assert layout["version"] == 1


def test_layout_update_is_persistent_versioned_and_audited(client_factory, legacy_transport):
    client = client_factory(legacy_transport)
    payload = {
        "request_id": "req-layout-1",
        "actor": {"type": "agent", "id": "test-agent"},
        "expected_layout_version": 1,
        "columns": 2,
        "cards": [
            {"id": "a", "view": "annotated", "span": 2, "paused": False},
            {"id": "b", "view": "binary_red", "span": 1, "paused": True},
        ],
    }

    updated = client.put("/api/v1/layout", json=payload)
    reread = client.get("/api/v1/layout")
    events = client.get("/api/v1/events")

    assert updated.status_code == 200
    assert updated.json()["version"] == 2
    assert reread.json()["cards"] == updated.json()["cards"]
    assert events.json()["events"][0]["actor_type"] == "agent"
    assert events.json()["events"][0]["type"] == "dashboard.layout.updated"


def test_stale_layout_version_is_rejected(client_factory, legacy_transport):
    client = client_factory(legacy_transport)
    payload = {
        "request_id": "req-layout-stale",
        "actor": {"type": "human", "id": "local-ui"},
        "expected_layout_version": 99,
        "columns": 2,
        "cards": [{"id": "a", "view": "annotated", "span": 1, "paused": False}],
    }

    response = client.put("/api/v1/layout", json=payload)

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "LAYOUT_VERSION_CONFLICT"
    assert response.json()["metadata"]["request_id"] == "req-layout-stale"


def test_layout_rejects_more_than_two_cards(client_factory, legacy_transport):
    client = client_factory(legacy_transport)
    payload = {
        "request_id": "req-too-many",
        "actor": {"type": "human", "id": "local-ui"},
        "expected_layout_version": 1,
        "columns": 2,
        "cards": [
            {"id": str(index), "view": "annotated", "span": 1, "paused": False}
            for index in range(3)
        ],
    }

    response = client.put("/api/v1/layout", json=payload)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "LAYOUT_LIMIT_EXCEEDED"


def test_agent_tool_registry_and_status_tool_share_gateway_service(client_factory, legacy_transport):
    client = client_factory(legacy_transport)

    registry = client.get("/api/v1/agent/tools")
    invoked = client.post(
        "/api/v1/agent/tools/vision_get_status",
        json={"request_id": "req-agent-status", "arguments": {"include_performance": True}},
    )

    assert registry.status_code == 200
    assert "vision_get_status" in {tool["name"] for tool in registry.json()["tools"]}
    assert invoked.status_code == 200
    assert invoked.json()["success"] is True
    assert invoked.json()["data"] == client.get("/api/v1/status").json()


def test_agent_layout_tool_uses_same_versioned_audited_service(client_factory, legacy_transport):
    client = client_factory(legacy_transport)

    response = client.post(
        "/api/v1/agent/tools/vision_set_dashboard_layout",
        json={
            "request_id": "req-agent-layout",
            "arguments": {
                "expected_layout_version": 1,
                "columns": 2,
                "cards": [
                    {"id": "agent-a", "view": "annotated", "span": 2, "paused": False}
                ],
            },
        },
    )

    assert response.status_code == 200
    assert response.json()["success"] is True
    assert response.json()["data"]["version"] == 2
    assert client.get("/api/v1/layout").json()["cards"][0]["id"] == "agent-a"
    event = client.get("/api/v1/events").json()["events"][0]
    assert event["actor_type"] == "agent"


def test_agent_keyframe_tool_uses_same_capture_and_verification_service(client_factory, legacy_transport):
    client = client_factory(legacy_transport)

    response = client.post(
        "/api/v1/agent/tools/vision_capture_keyframe",
        json={
            "request_id": "req-agent-keyframe",
            "arguments": {"reason": "agent_diagnostic", "views": ["annotated"]},
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["success"] is True
    assert body["metadata"]["verified"] is True
    assert client.get(f'/api/v1/keyframes/{body["data"]["id"]}').status_code == 200

    read = client.post(
        "/api/v1/agent/tools/vision_get_keyframe",
        json={
            "request_id": "req-agent-keyframe-read",
            "arguments": {"keyframe_id": body["data"]["id"]},
        },
    )
    assert read.status_code == 200
    assert read.json()["data"]["id"] == body["data"]["id"]


def test_events_support_cursor_and_sse_encoding(client_factory, legacy_transport):
    from backend.app import _encode_sse

    client = client_factory(legacy_transport)
    first_layout = {
        "request_id": "req-event-one",
        "actor": {"type": "human", "id": "local-ui"},
        "expected_layout_version": 1,
        "columns": 2,
        "cards": [{"id": "a", "view": "annotated", "span": 1, "paused": False}],
    }
    first = client.put("/api/v1/layout", json=first_layout)
    first_event = client.get("/api/v1/events").json()["events"][0]
    second_layout = {**first_layout, "request_id": "req-event-two", "expected_layout_version": first.json()["version"]}
    client.put("/api/v1/layout", json=second_layout)

    after = client.get(f'/api/v1/events?after={first_event["id"]}').json()["events"]
    encoded = _encode_sse(after[0])

    assert len(after) == 1
    assert encoded.startswith(f'id: {after[0]["id"]}\n')
    assert "event: dashboard.layout.updated\n" in encoded
    assert "data: {" in encoded


def test_sse_initial_cursor_starts_after_existing_history(client_factory, legacy_transport):
    client = client_factory(legacy_transport)
    storage = client.app.state.storage
    storage.add_event("history.one", "info", None, {})
    storage.add_event("history.two", "info", None, {})

    cursor = storage.latest_event_id()
    assert storage.list_events(100, cursor) == []

    created = storage.add_event("future.one", "info", None, {})
    pending = storage.list_events(100, cursor)
    assert [event["id"] for event in pending] == [created["id"]]
    assert storage.list_events(100, created["id"]) == []
