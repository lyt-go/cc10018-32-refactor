"""赤潮复查（复采）流程。

赤潮值班员在赤潮工作台依据“本轮营养盐分析证据”发起复查。复查是否可以用
于现场复采，只看本轮快照里的读数与共享阈值（严格大于才判超标），不会再
去读取一个已经发生迟到更正的实时值：

* 复查绑定某一轮证据（``round_id``），不能把两个周期的读数拼在一起；
* 本轮证据与实时读数已经不一致时，返回“须重新核验”，不生成复采；
* 复查受理后登记负责班组，重新查询或续办都能看到当前负责班组；
* 以 ``request_id`` 幂等：值班员提交后断线、接班者重试，不会重复受理，
  能直接看到现场复采是否已被领取，或是否须重新核验两路读数。

赤潮活跃状态仍然取自赤潮记录自身的事件状态，关联规则不变。
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from app.services import nutrient_evidence
from app.services import nutrient_rules
from app.store import store

STATUS_ACCEPTED = "已受理"
STATUS_CLAIMED = "已领取"
STATUS_REVERIFY = "须重新核验"
STATUS_NO_RESAMPLE = "无需复采"

ACTIVE_STATUSES = ("持续中", "已上报")

REVIEW_ACTION = "发起复查"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _default_team(area: str) -> str:
    return f"{area}现场采样班"


class RedTideReviewService:
    MODULE = "red_tide_alert"
    ENTITY = "赤潮复查"

    def __init__(self) -> None:
        self._reviews: dict[str, dict[str, Any]] = {}
        self._by_request: dict[tuple[int, str], str] = {}

    # ------------------------------------------------------------------ 查询
    def get(self, review_id: str) -> dict[str, Any] | None:
        return self._reviews.get(review_id)

    def list_for_alert(self, alert_id: int) -> list[dict[str, Any]]:
        return [
            self._public(review)
            for review in self._reviews.values()
            if review["alert_id"] == alert_id
        ]

    def _public(self, review: dict[str, Any]) -> dict[str, Any]:
        """对外的复查视图；当前负责班组随领取状态变化。"""
        view = dict(review)
        view["current_team"] = review.get("claimed_team") or review.get("assigned_team")
        view["can_resume"] = review["status"] in (STATUS_ACCEPTED, STATUS_NO_RESAMPLE)
        view["message"] = self._message(review)
        return view

    def _message(self, review: dict[str, Any]) -> str:
        if review["status"] == STATUS_REVERIFY:
            reason = review.get("reverification_reason")
            if reason == "no_nutrient_evidence":
                return "本轮营养盐证据缺失，须重新核验两路读数才可以办理"
            if reason == "round_mismatch":
                return "所给轮次不属于本赤潮事件的海域，须重新核验两路读数才可以办理"
            return "本轮营养盐证据与实时读数不一致，须重新核验两路读数才可以办理"
        if review["status"] == STATUS_NO_RESAMPLE:
            return "本轮营养盐证据未超过共享阈值，无需现场复采"
        if review["status"] == STATUS_CLAIMED:
            return f"现场复采已领取，当前负责班组：{review.get('current_team')}"
        return f"复查已受理，现场复采待领取，负责班组：{review.get('assigned_team')}"

    # ------------------------------------------------------------------ 发起
    def initiate(
        self,
        alert_id: int,
        *,
        round_id: str | None = None,
        request_id: str | None = None,
        reviewer: str | None = None,
        team: str | None = None,
    ) -> tuple[dict[str, Any] | None, str, bool]:
        """发起复查。

        返回 ``(review, message, already_handled)``；``already_handled`` 表示
        命中了同一 ``request_id`` 的既有受理结果（断线重试）。
        """
        alert = store.find(self.MODULE, alert_id)
        if alert is None:
            return None, f"赤潮记录 {alert_id} 不存在或已归档", False

        request_id = (request_id or "").strip() or None
        if request_id:
            existing_id = self._by_request.get((alert_id, request_id))
            if existing_id:
                existing = self._reviews[existing_id]
                # 断线重试沿用了原来那一笔：不重新评估，也不改绑到别的轮次。
                existing["retry_count"] = int(existing.get("retry_count", 0)) + 1
                return self._public(existing), self._message(existing), True

        area = str(alert.get("发生海域", ""))
        nutrient_rows = store.rows("nutrient_monitor")
        round_, reused, mismatch = nutrient_evidence.resolve_area_round(
            area=area,
            rows=nutrient_rows,
            requested_round_id=round_id,
            consumer=nutrient_evidence.REVIEW_CONSUMER,
        )

        record: dict[str, Any] = {
            "review_id": "RV-" + uuid.uuid4().hex[:12],
            "alert_id": alert_id,
            "area": area,
            "request_id": request_id,
            "reviewer": reviewer,
            "round_id": None,
            "requested_round_id": round_id,
            "round_reused": reused,
            "round_mismatch": mismatch,
            "red_tide_event_id": alert_id,
            "red_tide_status": alert.get("status"),
            "red_tide_active": alert.get("status") in ACTIVE_STATUSES,
            "created_at": _now(),
            "updated_at": _now(),
            "assigned_team": team or _default_team(area),
            "claimed_team": None,
            "resample_claimed": False,
            "resample_required": False,
            "resample_eligible": False,
            "requires_reverification": False,
            "accepted": False,
            "status": STATUS_REVERIFY,
            "divergence": [],
        }
        record["current_team"] = record["assigned_team"]

        evidence_view: dict[str, Any] | None = None
        if round_ is None:
            record["requires_reverification"] = True
            record["reverification_reason"] = "no_nutrient_evidence"
        else:
            # 复查只使用本轮实际采用的读数：站点轮次取该站点记录，
            # 按海域捕获的轮次才按海域取子集；不能把别的记录拼进来。
            if round_.match_kind == "station":
                relevant = round_.records_for_station(round_.station)
            else:
                relevant = round_.records_for_area(area)
            evidence_view = self._evidence_view(round_, relevant)
            record["round_id"] = round_.round_id
            record["readings"] = evidence_view["readings"]
            record["thresholds"] = evidence_view["thresholds"]
            record["exceeded"] = evidence_view["exceeded"]
            record["evidence"] = evidence_view

            divergence = nutrient_evidence.live_divergence(round_, nutrient_rows)
            # 只关心本轮实际用于复查的记录发生的更正。
            used_ids = {r["record_id"] for r in relevant}
            divergence = [d for d in divergence if d["record_id"] in used_ids]
            record["divergence"] = divergence

            if mismatch:
                record["requires_reverification"] = True
                record["reverification_reason"] = "round_mismatch"
            elif divergence:
                record["requires_reverification"] = True
                record["reverification_reason"] = "reading_changed"
            elif not relevant:
                record["requires_reverification"] = True
                record["reverification_reason"] = "no_nutrient_evidence"
            else:
                exceeded_any = any(r["exceeded_any"] for r in relevant)
                record["resample_eligible"] = exceeded_any
                record["resample_required"] = exceeded_any
                if exceeded_any:
                    record["accepted"] = True
                    record["status"] = STATUS_ACCEPTED
                else:
                    # 未超过共享阈值：证据可用，但不需要现场复采。
                    record["accepted"] = True
                    record["status"] = STATUS_NO_RESAMPLE

        self._reviews[record["review_id"]] = record
        if request_id:
            self._by_request[(alert_id, request_id)] = record["review_id"]
        return self._public(record), self._message(record), False

    def _evidence_view(
        self, round_: nutrient_evidence.NutrientRound, relevant: list[dict[str, Any]]
    ) -> dict[str, Any]:
        """本轮证据中与该赤潮事件相关的读数，附共享阈值判断。"""
        return {
            "round_id": round_.round_id,
            "captured_at": round_.captured_at,
            "thresholds": dict(nutrient_rules.SHARED_THRESHOLDS),
            "readings": [
                {
                    "record_id": r["record_id"],
                    "station": r.get("station"),
                    "raw": dict(r["raw"]),
                    "exceeded": dict(r["exceeded"]),
                    "exceeded_any": r["exceeded_any"],
                    "health_deduction": r["health_deduction"],
                    "report_issues": list(r["report_issues"]),
                }
                for r in relevant
            ],
            "exceeded": {
                str(r["record_id"]): dict(r["exceeded"]) for r in relevant
            },
            "exceeded_any": any(r["exceeded_any"] for r in relevant),
            # 同轮读数可在任意消费者处复算，判断应与冻结结果一致。
            "recomputed": [
                nutrient_rules.recompute(r["raw"]).judgement() for r in relevant
            ],
        }

    # ------------------------------------------------------------------ 领取
    def claim(self, review_id: str, *, team: str | None = None) -> tuple[dict[str, Any] | None, str]:
        review = self._reviews.get(review_id)
        if review is None:
            return None, f"复查 {review_id} 不存在"
        if review["status"] == STATUS_REVERIFY:
            return self._public(review), self._message(review)
        if not review["resample_required"]:
            return self._public(review), self._message(review)
        if not review["resample_claimed"]:
            review["resample_claimed"] = True
            review["claimed_team"] = team or review.get("assigned_team")
            review["status"] = STATUS_CLAIMED
            review["updated_at"] = _now()
        return self._public(review), self._message(review)

    # ------------------------------------------------------------------ 续办
    def resume(self, review_id: str, *, team: str | None = None) -> tuple[dict[str, Any] | None, str, bool]:
        """接班者续办：返回现场复采是否已领取，或是否须重新核验。

        返回 ``(review, message, handled)``；``handled`` 为 False 表示
        还不能办理（须重新核验或复查不存在）。
        """
        review = self._reviews.get(review_id)
        if review is None:
            return None, f"复查 {review_id} 不存在", False
        if review["status"] == STATUS_REVERIFY:
            return self._public(review), self._message(review), False
        if review["status"] == STATUS_NO_RESAMPLE:
            return self._public(review), self._message(review), True
        if review["status"] == STATUS_ACCEPTED:
            # 续办即领取现场复采。
            public, message = self.claim(review_id, team=team)
            return public, message, True
        return self._public(review), self._message(review), True

    def reset(self) -> None:
        self._reviews.clear()
        self._by_request.clear()


review_service = RedTideReviewService()
