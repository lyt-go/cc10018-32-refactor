"""通用接口契约；模块字段由领域服务持有，不再为每个模块复制一份模型类。"""
from __future__ import annotations

from typing import Any, Generic, TypeVar

from pydantic import BaseModel, Field

T = TypeVar("T")


class PageResult(BaseModel, Generic[T]):
    items: list[T]
    total: int
    page: int = 1
    size: int = 20


class ActionResult(BaseModel):
    ok: bool
    message: str
    entry: dict[str, Any] | None = None


class EntryPayload(BaseModel):
    values: dict[str, Any] = Field(default_factory=dict)
    remark: str | None = None


class UpdatePayload(BaseModel):
    """更正已有记录的业务字段（例如迟到的营养盐读数更正）。"""

    values: dict[str, Any] = Field(default_factory=dict)


class ActionPayload(BaseModel):
    action: str
    remark: str | None = None
    # 跨模块动作（如赤潮「发起复查」）可携带本轮营养盐证据与幂等键。
    round_id: str | None = None
    request_id: str | None = None
    reviewer: str | None = None
    team: str | None = None
    evidence: dict[str, Any] | None = None
