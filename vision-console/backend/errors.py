from __future__ import annotations

from dataclasses import dataclass


@dataclass
class GatewayError(Exception):
    code: str
    message: str
    status_code: int = 500
    retryable: bool = False
    suggestion: str = ""

    def payload(self, request_id: str | None = None) -> dict:
        return {
            "success": False,
            "error": {
                "code": self.code,
                "message": self.message,
                "retryable": self.retryable,
                "suggestion": self.suggestion,
            },
            "metadata": {"request_id": request_id, "schema_version": "1.0"},
        }

