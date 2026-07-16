from __future__ import annotations

import queue
import threading
from dataclasses import dataclass, field
from typing import Iterator, Protocol


class StreamClient(Protocol):
    def open_stream(self, view: str): ...


@dataclass
class _ViewState:
    subscribers: set[queue.Queue[bytes | None]] = field(default_factory=set)
    thread: threading.Thread | None = None
    stop: threading.Event = field(default_factory=threading.Event)
    dropped_parts: int = 0
    upstream_connections: int = 0
    content_type: str = "multipart/x-mixed-replace; boundary=frame"


def _multipart_parts(chunks: Iterator[bytes], boundary: bytes = b"--frame") -> Iterator[bytes]:
    buffer = b""
    for chunk in chunks:
        if not chunk:
            continue
        buffer += chunk
        while True:
            start = buffer.find(boundary)
            if start < 0:
                buffer = buffer[-len(boundary) :]
                break
            if start > 0:
                buffer = buffer[start:]
            next_start = buffer.find(boundary, len(boundary))
            if next_start < 0:
                break
            yield buffer[:next_start]
            buffer = buffer[next_start:]
    if buffer.startswith(boundary) and b"\r\n\r\n" in buffer:
        yield buffer


class StreamHub:
    """Fan out one K230 MJPEG connection per view with bounded latest-part queues."""

    def __init__(
        self,
        client: StreamClient,
        *,
        queue_size: int = 2,
        idle_timeout_s: float = 1.0,
    ) -> None:
        self.client = client
        self.queue_size = max(1, int(queue_size))
        self.idle_timeout_s = max(0.05, float(idle_timeout_s))
        self._states: dict[str, _ViewState] = {}
        self._lock = threading.RLock()
        self._closed = False

    def subscribe(self, view: str) -> Iterator[bytes]:
        subscriber: queue.Queue[bytes | None] = queue.Queue(self.queue_size)
        with self._lock:
            if self._closed:
                raise RuntimeError("stream hub is closed")
            state = self._states.get(view)
            if state is None or state.stop.is_set():
                # A last-subscriber close may leave the old pump alive for one
                # more multipart read.  A new subscriber must never attach to
                # that already-stopping state or it can receive HTTP 200 with
                # zero bytes.  The old state owns its thread and exits alone.
                state = _ViewState()
                self._states[view] = state
            state.subscribers.add(subscriber)
            if state.thread is None or not state.thread.is_alive():
                state.stop.clear()
                state.thread = threading.Thread(
                    target=self._pump,
                    args=(view, state),
                    name=f"mjpeg-{view}",
                    daemon=True,
                )
                state.thread.start()

        def generate() -> Iterator[bytes]:
            try:
                while True:
                    item = subscriber.get(timeout=max(2.0, self.idle_timeout_s * 4))
                    if item is None:
                        return
                    yield item
            except queue.Empty:
                return
            finally:
                self._unsubscribe(view, state, subscriber)

        return generate()

    def _pump(self, view: str, state: _ViewState) -> None:
        try:
            response, chunks = self.client.open_stream(view)
            state.upstream_connections += 1
            state.content_type = response.headers.get(
                "content-type", "multipart/x-mixed-replace; boundary=frame"
            )
            for part in _multipart_parts(chunks):
                if state.stop.is_set():
                    break
                with self._lock:
                    subscribers = tuple(state.subscribers)
                for subscriber in subscribers:
                    try:
                        subscriber.put_nowait(part)
                    except queue.Full:
                        try:
                            subscriber.get_nowait()
                        except queue.Empty:
                            pass
                        subscriber.put_nowait(part)
                        state.dropped_parts += 1
        except Exception:
            pass
        finally:
            with self._lock:
                subscribers = tuple(state.subscribers)
            for subscriber in subscribers:
                try:
                    subscriber.put_nowait(None)
                except queue.Full:
                    try:
                        subscriber.get_nowait()
                    except queue.Empty:
                        pass
                    subscriber.put_nowait(None)

    def _unsubscribe(
        self,
        view: str,
        state: _ViewState,
        subscriber: queue.Queue[bytes | None],
    ) -> None:
        with self._lock:
            state.subscribers.discard(subscriber)
            if not state.subscribers:
                state.stop.set()

    def content_type(self, view: str) -> str:
        with self._lock:
            state = self._states.get(view)
            return state.content_type if state else "multipart/x-mixed-replace; boundary=frame"

    def stats(self) -> dict[str, dict[str, int]]:
        with self._lock:
            return {
                view: {
                    "subscribers": len(state.subscribers),
                    "dropped_parts": state.dropped_parts,
                    "upstream_connections": state.upstream_connections,
                }
                for view, state in self._states.items()
            }

    def close(self) -> None:
        with self._lock:
            self._closed = True
            states = tuple(self._states.values())
        for state in states:
            state.stop.set()

    def reset(self) -> None:
        """Release subscribers and forget pumps tied to an old tunnel."""
        with self._lock:
            states = tuple(self._states.values())
            self._states = {}
        for state in states:
            state.stop.set()
            for subscriber in tuple(state.subscribers):
                try:
                    subscriber.put_nowait(None)
                except queue.Full:
                    try:
                        subscriber.get_nowait()
                    except queue.Empty:
                        pass
                    subscriber.put_nowait(None)
