from __future__ import annotations

import asyncio
import json
import time
import uuid
from copy import deepcopy
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from .config import Settings
from .errors import GatewayError
from .k230_client import K230Client
from .schemas import KeyframeRequest, LayoutUpdate, ToolInvocation, VIEW_REGISTRY
from .storage import Storage, utc_now
from .stream_hub import StreamHub


TOOLS = [
    {"name": "vision_get_status", "risk": "L1", "description": "读取连接、识别和性能状态"},
    {"name": "vision_list_views", "risk": "L1", "description": "读取可用画面类型"},
    {"name": "vision_get_latest_frame", "risk": "L1", "description": "取得受控画面的最新帧 URL"},
    {"name": "vision_tail_events", "risk": "L1", "description": "读取系统和操作事件"},
    {"name": "vision_list_keyframes", "risk": "L1", "description": "读取关键帧索引"},
    {"name": "vision_get_keyframe", "risk": "L1", "description": "读取一组关键帧及其画面引用"},
    {"name": "vision_get_dashboard_layout", "risk": "L1", "description": "读取仪表板布局"},
    {"name": "vision_set_dashboard_layout", "risk": "L2", "description": "更新本地仪表板布局"},
    {"name": "vision_capture_keyframe", "risk": "L2", "description": "保存诊断关键帧"},
]


def _encode_sse(event: dict[str, Any]) -> str:
    data = json.dumps(event, ensure_ascii=False, separators=(",", ":"))
    return f'id: {event["id"]}\nevent: {event["type"]}\ndata: {data}\n\n'


def create_app(
    settings: Settings | None = None,
    transport: httpx.BaseTransport | None = None,
) -> FastAPI:
    settings = settings or Settings.from_env()
    storage = Storage(settings.data_dir)
    k230 = K230Client(settings.k230_base_url, settings.request_timeout_s, transport)
    stream_hub = StreamHub(k230)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        yield
        stream_hub.close()
        k230.close()
        storage.close()

    app = FastAPI(title="K230 Vision Console", version="1.0.0", lifespan=lifespan)
    app.state.settings = settings
    app.state.storage = storage
    app.state.k230 = k230
    app.state.stream_hub = stream_hub

    frontend = Path(__file__).resolve().parent.parent / "frontend"
    app.mount("/static", StaticFiles(directory=frontend), name="static")

    def gateway_status() -> dict[str, Any]:
        data = deepcopy(k230.status())
        data["gateway"] = {
            "stream_hub": stream_hub.stats(),
            "upstream": "local-tunnel",
        }
        return data

    async def request_id_from(request: Request) -> str | None:
        if value := request.headers.get("x-request-id"):
            return value[:100]
        try:
            body = await request.json()
        except Exception:
            return None
        value = body.get("request_id") if isinstance(body, dict) else None
        return str(value)[:100] if value else None

    @app.exception_handler(GatewayError)
    async def gateway_error_handler(request: Request, exc: GatewayError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content=exc.payload(await request_id_from(request)),
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
        messages = " ".join(str(error.get("msg", "")) for error in exc.errors())
        code = "INVALID_VIEW" if "INVALID_VIEW" in messages else "INVALID_REQUEST"
        return JSONResponse(
            status_code=422,
            content=GatewayError(code, "请求参数不符合接口约束", 422).payload(
                await request_id_from(request)
            ),
        )

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(frontend / "index.html", media_type="text/html")

    @app.get("/api/v1/health")
    def health() -> dict:
        status = k230.status()
        return {
            "schema_version": "1.0",
            "service": "online",
            "camera": status["connection"].get("camera", "unknown"),
            "connection": status["connection"]["state"],
            "frame_age_ms": status["connection"].get("frame_age_ms"),
        }

    @app.get("/api/v1/status")
    def status() -> dict:
        return gateway_status()

    @app.post("/api/v1/reconnect")
    def reconnect() -> dict:
        stream_hub.reset()
        k230.reset_connections()
        return gateway_status()

    @app.get("/api/v1/views")
    def views() -> dict:
        return k230.views()

    @app.get("/api/v1/frames/{view}.jpg")
    def frame(view: str) -> Response:
        upstream = k230.frame(view)
        headers = {"Cache-Control": "no-store", "X-View-Key": view}
        for key in ("x-frame-id", "x-captured-at-ns", "x-published-at-ns"):
            if value := upstream.headers.get(key):
                headers[key] = value
        return Response(upstream.content, media_type=upstream.content_type, headers=headers)

    @app.get("/api/v1/streams/{view}.mjpg")
    def stream(view: str) -> StreamingResponse:
        if view not in VIEW_REGISTRY:
            raise GatewayError("INVALID_VIEW", "不支持这个画面", 404)
        available = {item["key"]: item for item in k230.views()["views"]}
        if not available[view]["available"]:
            raise GatewayError("VIEW_UNAVAILABLE", "这个画面暂不可用", 503, True)
        chunks = stream_hub.subscribe(view)
        return StreamingResponse(
            chunks,
            media_type=stream_hub.content_type(view),
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/api/v1/layout")
    def get_layout() -> dict:
        return storage.get_layout()

    @app.put("/api/v1/layout")
    def put_layout(command: LayoutUpdate) -> dict:
        return storage.update_layout(command.model_dump())

    @app.get("/api/v1/events")
    def events(
        limit: int = Query(100, ge=1, le=200),
        after_id: str | None = Query(None, alias="after"),
    ) -> dict:
        return {
            "schema_version": "1.0",
            "events": storage.list_events(limit, after_id),
        }

    @app.get("/api/v1/events/stream")
    async def events_stream(request: Request) -> StreamingResponse:
        cursor = request.headers.get("last-event-id") or storage.latest_event_id()

        async def generate():
            nonlocal cursor
            while not await request.is_disconnected():
                pending = storage.list_events(100, cursor)
                if pending:
                    for event in pending:
                        cursor = event["id"]
                        yield _encode_sse(event)
                else:
                    yield ": heartbeat\n\n"
                await asyncio.sleep(0.5)

        return StreamingResponse(
            generate(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    def capture_keyframe(command: KeyframeRequest) -> dict[str, Any]:
        keyframe_id = f"kf_{uuid.uuid4().hex}"
        target_dir = (storage.keyframe_dir / keyframe_id).resolve()
        if storage.keyframe_dir not in target_dir.parents:
            raise GatewayError("PERMISSION_DENIED", "关键帧路径越界", 403)
        target_dir.mkdir(parents=True, exist_ok=False)
        items: list[dict[str, Any]] = []
        try:
            for view in command.views:
                upstream = k230.frame(view)
                path = target_dir / f"{view}.jpg"
                path.write_bytes(upstream.content)
                frame_id = upstream.headers.get("x-frame-id")
                items.append(
                    {
                        "view": view,
                        "frame_id": int(frame_id) if frame_id and frame_id.isdigit() else None,
                        "url": f"/api/v1/keyframes/{keyframe_id}/{view}.jpg",
                    }
                )
        except Exception:
            for path in target_dir.glob("*.jpg"):
                path.unlink(missing_ok=True)
            target_dir.rmdir()
            raise
        frame_ids = {item["frame_id"] for item in items if item["frame_id"] is not None}
        synchronized = len(items) == 1 or (len(frame_ids) == 1 and all(item["frame_id"] is not None for item in items))
        metadata = {
            "schema_version": "1.0",
            "id": keyframe_id,
            "captured_at": utc_now(),
            "reason": command.reason,
            "synchronized": synchronized,
            "actor": command.actor.model_dump(),
            "views": items,
        }
        storage.save_keyframe(metadata)
        storage.add_event(
            "keyframe.captured",
            "info",
            command.actor.model_dump(),
            {"keyframe_id": keyframe_id, "reason": command.reason, "views": command.views},
        )
        return metadata

    @app.post("/api/v1/keyframes", status_code=201)
    def post_keyframe(command: KeyframeRequest) -> dict:
        return capture_keyframe(command)

    @app.get("/api/v1/keyframes")
    def list_keyframes(limit: int = Query(50, ge=1, le=100)) -> dict:
        return {"schema_version": "1.0", "keyframes": storage.list_keyframes(limit)}

    @app.get("/api/v1/keyframes/{keyframe_id}")
    def get_keyframe(keyframe_id: str) -> dict:
        metadata = storage.get_keyframe(keyframe_id)
        if metadata is None:
            raise GatewayError("KEYFRAME_NOT_FOUND", "找不到关键帧", 404)
        return metadata

    @app.get("/api/v1/keyframes/{keyframe_id}/{view}.jpg")
    def get_keyframe_image(keyframe_id: str, view: str) -> FileResponse:
        if view not in VIEW_REGISTRY or not keyframe_id.startswith("kf_"):
            raise GatewayError("KEYFRAME_NOT_FOUND", "找不到关键帧", 404)
        path = (storage.keyframe_dir / keyframe_id / f"{view}.jpg").resolve()
        if storage.keyframe_dir not in path.parents or not path.is_file():
            raise GatewayError("KEYFRAME_NOT_FOUND", "找不到关键帧", 404)
        return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=31536000"})

    @app.get("/api/v1/agent/tools")
    def agent_tools() -> dict:
        return {"schema_version": "1.0", "tools": TOOLS}

    @app.post("/api/v1/agent/tools/{tool_name}")
    def invoke_tool(tool_name: str, invocation: ToolInvocation) -> dict:
        started = time.perf_counter()
        verified = True
        if tool_name == "vision_get_status":
            data = gateway_status()
        elif tool_name == "vision_list_views":
            data = k230.views()
        elif tool_name == "vision_tail_events":
            data = {"events": storage.list_events(int(invocation.arguments.get("limit", 100)))}
        elif tool_name == "vision_list_keyframes":
            data = {"keyframes": storage.list_keyframes(int(invocation.arguments.get("limit", 50)))}
        elif tool_name == "vision_get_keyframe":
            keyframe_id = str(invocation.arguments.get("keyframe_id", ""))
            data = storage.get_keyframe(keyframe_id)
            if data is None:
                raise GatewayError("KEYFRAME_NOT_FOUND", "找不到关键帧", 404)
        elif tool_name == "vision_get_dashboard_layout":
            data = storage.get_layout()
        elif tool_name == "vision_get_latest_frame":
            view = invocation.arguments.get("view", "annotated")
            if view not in VIEW_REGISTRY:
                raise GatewayError("INVALID_VIEW", "不支持这个画面", 422)
            data = {"view": view, "url": f"/api/v1/frames/{view}.jpg"}
        elif tool_name == "vision_set_dashboard_layout":
            command = LayoutUpdate(
                request_id=invocation.request_id,
                actor={"type": "agent", "id": "agent-api"},
                **invocation.arguments,
            )
            data = storage.update_layout(command.model_dump())
            verified = storage.get_layout() == data
        elif tool_name == "vision_capture_keyframe":
            command = KeyframeRequest(
                request_id=invocation.request_id,
                actor={"type": "agent", "id": "agent-api"},
                **invocation.arguments,
            )
            data = capture_keyframe(command)
            verified = storage.get_keyframe(data["id"]) == data
        else:
            raise GatewayError("UNKNOWN_TOOL", "不支持这个 Agent 工具", 404)
        return {
            "success": True,
            "data": data,
            "metadata": {
                "request_id": invocation.request_id,
                "tool_version": "1.0.0",
                "duration_ms": round((time.perf_counter() - started) * 1000, 2),
                "verified": verified,
            },
        }

    return app


app = create_app()
