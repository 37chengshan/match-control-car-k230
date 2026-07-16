from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator


VIEW_REGISTRY = {
    "raw": {"name": "原始画面", "description": "查看真实曝光、模糊、遮挡和视角", "cost": "low", "default_fps": 10},
    "annotated": {"name": "识别画面", "description": "查看目标框、靶心、锁定与误差", "cost": "low", "default_fps": 10},
    "binary_black": {"name": "黑色二值图", "description": "检查黑框阈值和形态学结果", "cost": "medium", "default_fps": 5},
    "binary_red": {"name": "红色掩膜", "description": "检查红环阈值与覆盖范围", "cost": "medium", "default_fps": 5},
    "gray": {"name": "灰度画面", "description": "检查亮度与低饱和结构", "cost": "low", "default_fps": 5},
    "edges": {"name": "边缘画面", "description": "检查轮廓、圆环与噪声", "cost": "medium", "default_fps": 5},
    "canonical_target": {"name": "透视校正目标", "description": "查看拉正后的靶面证据", "cost": "high", "default_fps": 3},
}


class Actor(BaseModel):
    type: Literal["human", "agent"] = "human"
    id: str = Field(default="local-ui", min_length=1, max_length=80)


class LayoutCard(BaseModel):
    id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    view: str
    span: Literal[1, 2] = 1
    paused: bool = False

    @field_validator("view")
    @classmethod
    def validate_view(cls, value: str) -> str:
        if value not in VIEW_REGISTRY:
            raise ValueError("INVALID_VIEW")
        return value


class LayoutUpdate(BaseModel):
    request_id: str = Field(min_length=1, max_length=100)
    actor: Actor = Field(default_factory=Actor)
    expected_layout_version: int = Field(ge=1)
    columns: Literal[1, 2]
    cards: list[LayoutCard]


class KeyframeRequest(BaseModel):
    request_id: str = Field(min_length=1, max_length=100)
    actor: Actor = Field(default_factory=Actor)
    reason: Literal[
        "lock_acquired",
        "lock_lost",
        "confidence_drop",
        "high_latency",
        "human_capture",
        "agent_diagnostic",
    ]
    views: list[str] = Field(min_length=1, max_length=7)

    @field_validator("views")
    @classmethod
    def validate_views(cls, values: list[str]) -> list[str]:
        if len(values) != len(set(values)) or any(value not in VIEW_REGISTRY for value in values):
            raise ValueError("INVALID_VIEW")
        return values


class ToolInvocation(BaseModel):
    request_id: str = Field(min_length=1, max_length=100)
    arguments: dict = Field(default_factory=dict)

