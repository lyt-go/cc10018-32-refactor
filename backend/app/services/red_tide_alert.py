"""__NAME__领域服务：字段、状态和动作来自业务配置，数据处理骨架由基类复用。

赤潮工作台在通用动作之外增加「发起复查」：依据本轮营养盐分析证据开启
复查/复采流程，但不改变赤潮记录自身的状态与事件关联。
"""
from __future__ import annotations

from typing import Any

from app.services import nutrient_evidence
from app.services.base import BaseModuleService
from app.services.red_tide_review import REVIEW_ACTION, review_service
from app.store import store


class RedTideAlertService(BaseModuleService):
    MODULE = "red_tide_alert"
    ENTITY = "赤潮记录"
    OPERATION_TERM = "上报赤潮"
    LIST_FIELDS = ["发生海域", "优势藻种", "藻密度", "影响面积", "持续天数", "记录人", "发现日期", "备注说明"]
    REQUIRED_FIELDS = ["发生海域", "优势藻种", "藻密度"]
    STATUS_ORDER = ["已发现", "已上报", "持续中", "已消散"]
    ACTION_RULES = {"上报赤潮": "已上报", "更新状态": "持续中", "确认消散": "已消散"}
    NEGATIVE_ACTIONS = []
    # 允许在通用动作接口上携带本轮营养盐证据的轮次与幂等键。
    EXTRA_ACTIONS = [REVIEW_ACTION, "发起复采复查"]

    def run_action(
        self, entry_id: int, action: str, payload: dict[str, Any] | None = None
    ) -> tuple[dict[str, Any] | None, str]:
        if action in self.EXTRA_ACTIONS:
            return self.initiate_review(entry_id, payload or {})
        return super().run_action(entry_id, action, payload)

    def initiate_review(
        self, entry_id: int, payload: dict[str, Any]
    ) -> tuple[dict[str, Any] | None, str]:
        """依据本轮营养盐证据发起复查；赤潮记录状态保持不变。"""
        alert = store.find(self.MODULE, entry_id)
        if alert is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"

        evidence = payload.get("evidence") or {}
        round_id = (
            payload.get("round_id")
            or payload.get("roundId")
            or (evidence.get("round_id") if isinstance(evidence, dict) else None)
            # 未显式给轮次时，尽量沿用最近一次分析链捕获的本轮证据。
            or getattr(nutrient_evidence.evidence_registry.find_latest(
                area=str(alert.get("发生海域", ""))), "round_id", None)
        )
        request_id = payload.get("request_id") or payload.get("requestId")
        if not request_id:
            # 同一次工作台操作在断线重试时靠该键复用受理结果。
            request_id = f"alert-{entry_id}-{round_id or 'latest'}"

        review, message, _ = review_service.initiate(
            entry_id,
            round_id=round_id,
            request_id=str(request_id),
            reviewer=payload.get("reviewer") or payload.get("operator"),
            team=payload.get("team"),
        )
        if review is None:
            return None, message
        # 复查不改变赤潮状态；把复查结果挂到返回消息里供工作台展示。
        return alert, f"{message}（复查 {review['review_id']}）"
