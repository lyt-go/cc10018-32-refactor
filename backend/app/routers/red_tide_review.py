"""赤潮工作台的复查接口。

赤潮工作台（``red_tide_alert`` 模块页）可以依据本轮营养盐分析证据发起复查，
值班员提交后断线、接班者重试时靠 ``request_id`` 幂等，不会重复受理。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.services.red_tide_review import review_service

router = APIRouter(prefix="/api/red_tide_alert", tags=["赤潮复查"])


class ReviewRequest(BaseModel):
    round_id: str | None = None
    request_id: str | None = None
    reviewer: str | None = None
    team: str | None = None


class ResumeRequest(BaseModel):
    team: str | None = None
    reviewer: str | None = None


class ClaimRequest(BaseModel):
    team: str | None = None
    reviewer: str | None = None


class ReviewResult(BaseModel):
    ok: bool
    message: str
    review: dict[str, Any] | None = None
    already_handled: bool = False
    handled: bool = True


@router.post("/{alert_id}/reviews", response_model=ReviewResult)
def initiate_review(alert_id: int, payload: ReviewRequest) -> ReviewResult:
    """依据本轮营养盐证据发起赤潮复查。"""
    review, message, already_handled = review_service.initiate(
        alert_id,
        round_id=payload.round_id,
        request_id=payload.request_id,
        reviewer=payload.reviewer,
        team=payload.team,
    )
    if review is None:
        return ReviewResult(ok=False, message=message)
    return ReviewResult(
        ok=True, message=message, review=review, already_handled=already_handled)


@router.get("/{alert_id}/reviews", response_model=dict)
def list_reviews(alert_id: int) -> dict[str, Any]:
    """重开赤潮台时查询该事件的原复查件。"""
    return {"items": review_service.list_for_alert(alert_id), "alert_id": alert_id}


@router.get("/reviews/{review_id}", response_model=dict)
def get_review(review_id: str) -> dict[str, Any]:
    review = review_service.get(review_id)
    if review is None:
        raise HTTPException(status_code=404, detail=f"复查 {review_id} 不存在")
    return review_service._public(review)


@router.post("/reviews/{review_id}/claim", response_model=ReviewResult)
def claim_review(review_id: str, payload: ClaimRequest) -> ReviewResult:
    """领取现场复采，登记当前负责班组。"""
    review, message = review_service.claim(review_id, team=payload.team)
    if review is None:
        return ReviewResult(ok=False, message=message, handled=False)
    return ReviewResult(ok=True, message=message, review=review)


@router.post("/reviews/{review_id}/resume", response_model=ReviewResult)
def resume_review(review_id: str, payload: ResumeRequest) -> ReviewResult:
    """接班者续办：查看现场复采是否已领取，或是否须重新核验两路读数。"""
    review, message, handled = review_service.resume(review_id, team=payload.team)
    if review is None:
        return ReviewResult(ok=False, message=message, handled=False)
    return ReviewResult(ok=True, message=message, review=review, handled=handled)
