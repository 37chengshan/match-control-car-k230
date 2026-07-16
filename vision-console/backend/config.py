from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    k230_base_url: str = "http://127.0.0.1:18081"
    data_dir: Path = Path("data")
    host: str = "127.0.0.1"
    port: int = 8090
    monitor_interval_s: float = 1.0
    request_timeout_s: float = 1.0
    stream_connect_timeout_s: float = 2.0

    def __post_init__(self) -> None:
        object.__setattr__(self, "data_dir", Path(self.data_dir).resolve())
        if not self.k230_base_url.startswith(("http://127.0.0.1", "http://localhost", "http://k230.test")):
            raise ValueError("K230_BASE_URL must use a local tunnel endpoint")

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            k230_base_url=os.getenv("K230_BASE_URL", cls.k230_base_url),
            data_dir=Path(os.getenv("VISION_DATA_DIR", "data")),
            host=os.getenv("VISION_GATEWAY_HOST", cls.host),
            port=int(os.getenv("VISION_GATEWAY_PORT", str(cls.port))),
            monitor_interval_s=float(os.getenv("VISION_MONITOR_INTERVAL_S", str(cls.monitor_interval_s))),
        )

