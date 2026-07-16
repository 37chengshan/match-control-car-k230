from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .errors import GatewayError


DEFAULT_LAYOUT = {
    "schema_version": "1.0",
    "version": 1,
    "columns": 2,
    "cards": [
        {"id": "card-a", "view": "raw", "span": 1, "paused": False},
        {"id": "card-b", "view": "annotated", "span": 1, "paused": False},
    ],
}


def utc_now() -> str:
    return datetime.now(UTC).isoformat()


class Storage:
    def __init__(self, data_dir: Path):
        self.data_dir = data_dir.resolve()
        self.keyframe_dir = self.data_dir / "keyframes"
        self.keyframe_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(self.data_dir / "vision.db", check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._initialize()

    def _initialize(self) -> None:
        with self._db:
            self._db.executescript(
                """
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY, value_json TEXT NOT NULL, version INTEGER NOT NULL,
                    updated_at TEXT NOT NULL, updated_by TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS events (
                    id TEXT PRIMARY KEY, occurred_at TEXT NOT NULL, source TEXT NOT NULL,
                    type TEXT NOT NULL, severity TEXT NOT NULL, actor_type TEXT,
                    actor_id TEXT, payload_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS keyframes (
                    id TEXT PRIMARY KEY, captured_at TEXT NOT NULL, reason TEXT NOT NULL,
                    synchronized INTEGER NOT NULL, actor_type TEXT NOT NULL,
                    actor_id TEXT NOT NULL, metadata_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS command_results (
                    request_id TEXT PRIMARY KEY, result_json TEXT NOT NULL
                );
                """
            )
            exists = self._db.execute("SELECT 1 FROM settings WHERE key='layout'").fetchone()
            if not exists:
                self._db.execute(
                    "INSERT INTO settings VALUES (?, ?, ?, ?, ?)",
                    ("layout", json.dumps(DEFAULT_LAYOUT), 1, utc_now(), "system"),
                )
            else:
                row = self._db.execute(
                    "SELECT value_json, version FROM settings WHERE key='layout'"
                ).fetchone()
                layout = json.loads(row["value_json"])
                if len(layout.get("cards", [])) > 2:
                    layout["cards"] = layout["cards"][:2]
                    layout["version"] = max(int(layout.get("version", 1)), int(row["version"])) + 1
                    self._db.execute(
                        "UPDATE settings SET value_json=?, version=?, updated_at=?, updated_by=? "
                        "WHERE key='layout'",
                        (json.dumps(layout), layout["version"], utc_now(), "system:migrate-two-cards"),
                    )

    def close(self) -> None:
        self._db.close()

    def get_layout(self) -> dict[str, Any]:
        with self._lock:
            row = self._db.execute("SELECT value_json FROM settings WHERE key='layout'").fetchone()
            return json.loads(row["value_json"])

    def update_layout(self, payload: dict[str, Any]) -> dict[str, Any]:
        request_id = payload["request_id"]
        with self._lock, self._db:
            cached = self._db.execute(
                "SELECT result_json FROM command_results WHERE request_id=?", (request_id,)
            ).fetchone()
            if cached:
                return json.loads(cached["result_json"])
            current = self.get_layout()
            if payload["expected_layout_version"] != current["version"]:
                raise GatewayError(
                    "LAYOUT_VERSION_CONFLICT",
                    "布局已被其他操作更新",
                    409,
                    False,
                    "读取最新布局后重试",
                )
            cards = payload["cards"]
            if not 1 <= len(cards) <= 2:
                raise GatewayError("LAYOUT_LIMIT_EXCEEDED", "同时只能显示 1–2 个画面", 422)
            ids = [card["id"] for card in cards]
            if len(ids) != len(set(ids)):
                raise GatewayError("INVALID_LAYOUT", "视频卡 ID 必须唯一", 422)
            result = {
                "schema_version": "1.0",
                "version": current["version"] + 1,
                "columns": payload["columns"],
                "cards": cards,
            }
            self._db.execute(
                "UPDATE settings SET value_json=?, version=?, updated_at=?, updated_by=? WHERE key='layout'",
                (json.dumps(result), result["version"], utc_now(), payload["actor"]["id"]),
            )
            self._db.execute(
                "INSERT INTO command_results VALUES (?, ?)", (request_id, json.dumps(result))
            )
            self.add_event(
                "dashboard.layout.updated",
                "info",
                payload["actor"],
                {"version": result["version"], "cards": cards},
                commit=False,
            )
            return result

    def add_event(
        self,
        event_type: str,
        severity: str,
        actor: dict[str, str] | None,
        payload: dict[str, Any],
        *,
        source: str = "gateway",
        commit: bool = True,
    ) -> dict[str, Any]:
        event = {
            "id": f"evt_{uuid.uuid4().hex}",
            "occurred_at": utc_now(),
            "source": source,
            "type": event_type,
            "severity": severity,
            "actor_type": actor["type"] if actor else None,
            "actor_id": actor["id"] if actor else None,
            "payload": payload,
        }
        self._db.execute(
            "INSERT INTO events VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                event["id"], event["occurred_at"], source, event_type, severity,
                event["actor_type"], event["actor_id"], json.dumps(payload),
            ),
        )
        if commit:
            self._db.commit()
        return event

    def list_events(self, limit: int = 100, after_id: str | None = None) -> list[dict[str, Any]]:
        bounded = min(max(limit, 1), 200)
        if after_id:
            cursor = self._db.execute(
                "SELECT rowid FROM events WHERE id=?", (after_id,)
            ).fetchone()
            rows = self._db.execute(
                "SELECT * FROM events WHERE rowid > ? ORDER BY rowid ASC LIMIT ?",
                (cursor["rowid"] if cursor else 0, bounded),
            ).fetchall()
        else:
            rows = self._db.execute(
                "SELECT * FROM events ORDER BY rowid DESC LIMIT ?", (bounded,)
            ).fetchall()
        return [
            {
                **dict(row),
                "payload": json.loads(row["payload_json"]),
            }
            for row in rows
        ]

    def latest_event_id(self) -> str | None:
        row = self._db.execute(
            "SELECT id FROM events ORDER BY rowid DESC LIMIT 1"
        ).fetchone()
        return str(row["id"]) if row else None

    def save_keyframe(self, metadata: dict[str, Any]) -> None:
        with self._db:
            self._db.execute(
                "INSERT INTO keyframes VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    metadata["id"], metadata["captured_at"], metadata["reason"],
                    int(metadata["synchronized"]), metadata["actor"]["type"],
                    metadata["actor"]["id"], json.dumps(metadata),
                ),
            )

    def list_keyframes(self, limit: int = 50) -> list[dict[str, Any]]:
        rows = self._db.execute(
            "SELECT metadata_json FROM keyframes ORDER BY captured_at DESC LIMIT ?",
            (min(max(limit, 1), 100),),
        ).fetchall()
        return [json.loads(row["metadata_json"]) for row in rows]

    def get_keyframe(self, keyframe_id: str) -> dict[str, Any] | None:
        row = self._db.execute(
            "SELECT metadata_json FROM keyframes WHERE id=?", (keyframe_id,)
        ).fetchone()
        return json.loads(row["metadata_json"]) if row else None
