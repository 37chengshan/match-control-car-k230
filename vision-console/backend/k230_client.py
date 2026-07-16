from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Iterator

import httpx

from .errors import GatewayError
from .schemas import VIEW_REGISTRY


@dataclass
class UpstreamBytes:
    content: bytes
    content_type: str
    headers: dict[str, str]


class K230Client:
    """Compatibility client for both the proven legacy API and versioned APIs."""

    def __init__(
        self,
        base_url: str,
        timeout_s: float = 1.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self._timeout_s = timeout_s
        self._transport = transport
        self._client = self._build_client()
        self.last_success_monotonic: float | None = None
        self._status_cache: dict | None = None
        self._status_cache_at = 0.0

    def _build_client(self) -> httpx.Client:
        return httpx.Client(
            base_url=self.base_url,
            timeout=httpx.Timeout(self._timeout_s, connect=min(self._timeout_s, 0.5)),
            transport=self._transport,
            follow_redirects=False,
        )

    def close(self) -> None:
        self._client.close()

    def reset_connections(self) -> None:
        """Discard stale sockets after an ADB/SSH tunnel is recreated."""
        self._client.close()
        self._client = self._build_client()
        self.last_success_monotonic = None
        self._status_cache = None
        self._status_cache_at = 0.0

    def _mark_success(self) -> None:
        self.last_success_monotonic = time.monotonic()

    def status(self) -> dict:
        now = time.monotonic()
        if self._status_cache is not None and now - self._status_cache_at < 0.2:
            return self._status_cache
        started = time.perf_counter()
        try:
            response = self._client.get("/api/v1/status")
            if response.status_code == 200:
                self._mark_success()
                data = response.json()
                data.setdefault("schema_version", "1.0")
                data.setdefault("connection", {})["source_contract"] = "v1"
                self._status_cache, self._status_cache_at = data, now
                return data

            legacy = self._client.get("/stats.json")
            legacy.raise_for_status()
            self._mark_success()
            stats = legacy.json()
            center = None
            if isinstance(stats.get("cx"), (int, float)) and isinstance(stats.get("cy"), (int, float)):
                center = {"x": stats["cx"], "y": stats["cy"]}
            data = {
                "schema_version": "1.0",
                "connection": {
                    "state": "online",
                    "source_contract": "legacy",
                    "camera": "online",
                    "frame_age_ms": 0,
                    "request_ms": round((time.perf_counter() - started) * 1000, 2),
                },
                "detection": {
                    "ok": bool(stats.get("ok", False)),
                    "frame_ok": bool(stats.get("frame_ok", False)),
                    "locked": bool(stats.get("locked", False)),
                    "center": center,
                    "error": {"x": stats.get("error_x"), "y": stats.get("error_y")},
                    "confidence": float(stats.get("confidence", 0.0) or 0.0),
                    "center_source": stats.get("center_source"),
                    "evidence_source": stats.get("evidence_source"),
                },
                "performance": {
                    "capture_fps": (
                        float(stats["capture_fps"]) if stats.get("capture_fps") is not None else None
                    ),
                    "detect_fps": float(
                        stats.get("detect_fps", stats.get("fps", 0.0)) or 0.0
                    ),
                    "preview_fps": (
                        float(stats["preview_fps"]) if stats.get("preview_fps") is not None else None
                    ),
                    "loop_fps": float(stats.get("fps", 0.0) or 0.0),
                    "fps_source": (
                        "separate_counters"
                        if any(stats.get(key) is not None for key in ("capture_fps", "detect_fps", "preview_fps"))
                        else "legacy_loop_only"
                    ),
                    "scan_mode": stats.get("scan_mode"),
                },
                "raw": stats,
            }
            self._status_cache, self._status_cache_at = data, now
            return data
        except (httpx.HTTPError, ValueError) as exc:
            data = {
                "schema_version": "1.0",
                "connection": {
                    "state": "offline",
                    "source_contract": "unknown",
                    "camera": "unknown",
                    "frame_age_ms": None,
                    "request_ms": round((time.perf_counter() - started) * 1000, 2),
                },
                "detection": {"ok": False, "frame_ok": False, "locked": False, "center": None},
                "performance": {
                    "capture_fps": None,
                    "detect_fps": 0.0,
                    "preview_fps": None,
                    "loop_fps": 0.0,
                    "fps_source": "unavailable",
                    "scan_mode": None,
                },
                "error": {
                    "code": "K230_OFFLINE",
                    "message": "无法连接 K230",
                    "retryable": True,
                    "suggestion": "检查 ADB/SSH 隧道和板端服务状态",
                    "detail": type(exc).__name__,
                },
            }
            self._status_cache, self._status_cache_at = data, now
            return data

    def views(self) -> dict:
        try:
            response = self._client.get("/api/v1/views")
            if response.status_code == 200:
                self._mark_success()
                data = response.json()
                data.setdefault("schema_version", "1.0")
                data.setdefault("source_contract", "v1")
                normalized_views = []
                for upstream in data.get("views", []):
                    if not isinstance(upstream, dict):
                        continue
                    key = upstream.get("key") or upstream.get("id")
                    if key not in VIEW_REGISTRY:
                        continue
                    normalized_views.append({
                        "key": key,
                        **VIEW_REGISTRY[key],
                        **{
                            field: value
                            for field, value in upstream.items()
                            if field not in {"id", "key"}
                        },
                        "available": bool(upstream.get("available", True)),
                        "reason": upstream.get("reason"),
                    })
                data["views"] = normalized_views
                return data
            legacy = self._client.get("/stats.json")
            legacy.raise_for_status()
            self._mark_success()
            return {
                "schema_version": "1.0",
                "source_contract": "legacy",
                "views": [
                    {
                        "key": key,
                        **definition,
                        "available": key == "annotated",
                        "reason": None if key == "annotated" else "legacy_k230_supports_annotated_only",
                    }
                    for key, definition in VIEW_REGISTRY.items()
                ],
            }
        except (httpx.HTTPError, ValueError):
            return {
                "schema_version": "1.0",
                "source_contract": "offline",
                "views": [
                    {"key": key, **definition, "available": False, "reason": "k230_offline"}
                    for key, definition in VIEW_REGISTRY.items()
                ],
            }

    def frame(self, view: str) -> UpstreamBytes:
        if view not in VIEW_REGISTRY:
            raise GatewayError("INVALID_VIEW", "不支持这个画面", 404)
        try:
            response = self._client.get(f"/api/v1/frames/{view}.jpg")
            if response.status_code == 200:
                self._mark_success()
                return UpstreamBytes(
                    response.content,
                    response.headers.get("content-type", "image/jpeg"),
                    dict(response.headers),
                )
            if view != "annotated":
                raise GatewayError(
                    "VIEW_UNAVAILABLE",
                    "这个画面暂不可用",
                    503,
                    True,
                    "板端升级到多画面 API 后会自动可用",
                )
            response = self._client.get("/snapshot.jpg")
            response.raise_for_status()
            self._mark_success()
            return UpstreamBytes(response.content, response.headers.get("content-type", "image/jpeg"), dict(response.headers))
        except GatewayError:
            raise
        except httpx.HTTPError as exc:
            raise GatewayError("K230_OFFLINE", "无法连接 K230", 503, True, str(exc)) from exc

    def open_stream(self, view: str) -> tuple[httpx.Response, Iterator[bytes]]:
        if view not in VIEW_REGISTRY:
            raise GatewayError("INVALID_VIEW", "不支持这个画面", 404)
        paths = [f"/api/v1/streams/{view}.mjpg"]
        if view == "annotated":
            paths.append("/stream.mjpg")
        try:
            for path in paths:
                request = self._client.build_request("GET", path)
                response = self._client.send(request, stream=True)
                if response.status_code == 200:
                    self._mark_success()

                    def chunks() -> Iterator[bytes]:
                        try:
                            if response.is_stream_consumed:
                                yield response.content
                            else:
                                yield from response.iter_raw()
                        finally:
                            response.close()

                    return response, chunks()
                response.close()
            if view != "annotated":
                raise GatewayError("VIEW_UNAVAILABLE", "这个画面暂不可用", 503, True)
            raise GatewayError("K230_STREAM_UNAVAILABLE", "视频流不可用", 503, True)
        except GatewayError:
            raise
        except httpx.HTTPError as exc:
            raise GatewayError("K230_OFFLINE", "无法连接 K230", 503, True, str(exc)) from exc
