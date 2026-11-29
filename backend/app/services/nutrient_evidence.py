"""同轮营养盐证据快照与共享阈值判断。

分析链和站点健康度是同一笔分析的两路消费者：前端先取分析链，再取健康度，
中途若被中断重试，第二路必须沿用第一路捕获的本轮读数，不能把两个监测周期
的营养盐值拼在一起。这里用“轮次”（round）把某一时刻的营养盐记录冻结成快照：

* 同一 ``round_id`` 只捕获一次，后续读取都返回同一份快照；
* 快照保留原始读数与共享阈值，任何消费者都能用
  :func:`app.services.nutrient_rules.recompute` 复算判断；
* 迟到的更正只会改变实时数据，不会改动已经冻结的轮次；
* 每个消费者使用轮次时登记在案，便于查明第二路是否沿用了本轮结果。

一轮快照会冻结全部营养盐记录，各消费者再按自己的口径（站点 / 海域）取子集：
分析链与健康度按站点，赤潮分析按海域，但都来自同一轮读数与同一份阈值。
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Iterable, Mapping

from app.services import nutrient_rules

# 参与超标/扣分判断、需要随快照冻结的读数。
CAPTURE_FIELDS = (
    "硝酸盐浓度",
    "磷酸盐浓度",
    "硅酸盐浓度",
    "氨氮浓度",
    "采样深度",
)

ANALYSIS_CHAIN_CONSUMER = "analysis_chain"
STATION_HEALTH_CONSUMER = "station_health"
REVIEW_CONSUMER = "red_tide_review"

# 赤潮分析关联的海域名（沿用原有海域关联规则）。
SEA_NAMES = ("黄海", "东海", "南海", "渤海", "北部湾")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _record_id(row: Mapping[str, Any]) -> int | None:
    value = row.get("id")
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _fingerprint(row: Mapping[str, Any]) -> dict[str, Any]:
    """用于发现迟到更正的实时读数指纹。"""
    return {field: row.get(field) for field in CAPTURE_FIELDS}


def area_keywords(area: str) -> set[str]:
    """从赤潮发生海域生成匹配关键词，沿用分析链的海域关联规则。"""
    keywords = {area}
    for suffix in ("监测站", "站", "观测站", "测量站"):
        if area.endswith(suffix):
            keywords.add(area[: -len(suffix)])
            break
    for sea in SEA_NAMES:
        if sea in area:
            keywords.add(sea)
    return keywords


def match_rows_by_station(rows: Iterable[Mapping[str, Any]], station: str) -> list[Mapping[str, Any]]:
    """与分析链、健康度相同的站点匹配口径。"""
    return [row for row in rows if station in str(row.get("监测站点", ""))]


def match_rows_by_area(rows: Iterable[Mapping[str, Any]], area: str) -> list[Mapping[str, Any]]:
    """营养盐记录按海域关联，口径与赤潮事件关联一致。"""
    keywords = area_keywords(area)
    return [
        row for row in rows
        if any(keyword in str(row.get("监测站点", "")) for keyword in keywords)
    ]


@dataclass
class NutrientRound:
    """某一轮分析冻结下来的营养盐证据。"""

    round_id: str
    station: str
    match_kind: str
    match_value: str
    captured_at: str
    records: list[dict[str, Any]] = field(default_factory=list)
    consumers: list[str] = field(default_factory=list)
    requested_round_id: str | None = None

    def mark_consumer(self, consumer: str) -> bool:
        """登记使用方，返回本次是否为首次登记。"""
        if consumer in self.consumers:
            return False
        self.consumers.append(consumer)
        return True

    def fingerprint(self) -> dict[int, dict[str, Any]]:
        return {
            int(record["record_id"]): dict(record["fingerprint"])
            for record in self.records
            if record.get("record_id") is not None
        }

    def records_for_station(self, station: str) -> list[dict[str, Any]]:
        return [
            record for record in self.records
            if station in str(record.get("station", ""))
        ]

    def records_for_area(self, area: str) -> list[dict[str, Any]]:
        keywords = area_keywords(area)
        return [
            record for record in self.records
            if any(keyword in str(record.get("station", "")) for keyword in keywords)
        ]

    def _payload_for(self, record: Mapping[str, Any]) -> dict[str, Any]:
        recomputed = nutrient_rules.recompute(record["raw"])
        return {
            "record_id": record["record_id"],
            "station": record.get("station"),
            "status": record.get("status"),
            "raw": dict(record["raw"]),
            "readings": dict(record["readings"]),
            "thresholds": dict(record["thresholds"]),
            "exceeded": dict(record["exceeded"]),
            "exceeded_any": record["exceeded_any"],
            "eutrophication_risk": record["eutrophication_risk"],
            "health_deduction": record["health_deduction"],
            "report_issues": list(record["report_issues"]),
            # 同一次更新分别给报告问题和健康扣分两个用途。
            "purposes": recomputed.purposes(),
            "fingerprint": dict(record["fingerprint"]),
            # 由任意消费者用共享阈值重新计算，应始终与冻结判断一致。
            "recomputed": recomputed.to_dict(),
        }

    def records_payload(self) -> list[dict[str, Any]]:
        """返回可用于复算的记录视图：原始读数 + 共享阈值 + 复算判断。"""
        return [self._payload_for(record) for record in self.records]

    def summary(self) -> dict[str, Any]:
        return {
            "round_id": self.round_id,
            "requested_round_id": self.requested_round_id,
            "station": self.station,
            "match": {"kind": self.match_kind, "value": self.match_value},
            "captured_at": self.captured_at,
            "consumer_count": len(self.consumers),
            "consumers": list(self.consumers),
            "thresholds": dict(nutrient_rules.SHARED_THRESHOLDS),
            "records": self.records_payload(),
            "record_count": len(self.records),
            "exceeded_any": any(r["exceeded_any"] for r in self.records),
            "health_deduction": sum(r["health_deduction"] for r in self.records),
        }

    def consumer_view(
        self, consumer: str, records: list[dict[str, Any]] | None = None
    ) -> dict[str, Any]:
        """某个消费者看到的本轮证据，附上是否沿用本轮的标记。

        ``records`` 限定该消费者实际采用的那部分读数，避免把别的站点/海域
        的读数混进它对外的响应；完整轮次仍可通过证据接口复算。
        """
        selected = self.records if records is None else records
        summary = self.summary()
        summary["records"] = [self._payload_for(record) for record in selected]
        summary["record_count"] = len(selected)
        summary["exceeded_any"] = any(r["exceeded_any"] for r in selected)
        summary["health_deduction"] = sum(r["health_deduction"] for r in selected)
        summary["consumer"] = consumer
        summary["reused"] = consumer in self.consumers
        return summary


class NutrientEvidenceRegistry:
    """进程内的轮次仓库；不进入 store 的业务表，避免改变模块数量。"""

    def __init__(self) -> None:
        self._rounds: dict[str, NutrientRound] = {}

    def get(self, round_id: str | None) -> NutrientRound | None:
        if not round_id:
            return None
        return self._rounds.get(round_id)

    def find_latest(self, *, station: str | None = None, area: str | None = None) -> NutrientRound | None:
        """找最近一轮：站点精确匹配，或海域关联能取到读数。"""
        for round_ in reversed(list(self._rounds.values())):
            if station is not None:
                if round_.station == station:
                    return round_
                continue
            if area is not None:
                if round_.match_value == area or round_.records_for_area(area):
                    return round_
        return None

    def capture(
        self,
        *,
        rows: Iterable[Mapping[str, Any]],
        station: str,
        match_kind: str = "station",
        match_value: str | None = None,
        round_id: str | None = None,
        requested_round_id: str | None = None,
    ) -> tuple[NutrientRound, bool]:
        """捕获（或复用）一轮证据。

        返回 ``(round, reused)``；``reused`` 为 True 表示命中了已冻结的快照。
        """
        if round_id and round_id in self._rounds:
            return self._rounds[round_id], True

        actual_id = round_id or uuid.uuid4().hex[:16]
        records: list[dict[str, Any]] = []
        for row in rows:
            assessment = nutrient_rules.assess_nutrient(row)
            records.append({
                "record_id": _record_id(row),
                "station": row.get("监测站点"),
                "status": row.get("status"),
                "raw": {
                    **{key: row.get(key) for key in CAPTURE_FIELDS},
                    "id": _record_id(row),
                    "监测站点": row.get("监测站点"),
                },
                "readings": dict(assessment.readings),
                "thresholds": dict(nutrient_rules.SHARED_THRESHOLDS),
                "exceeded": dict(assessment.exceeded),
                "exceeded_any": assessment.exceeded_any,
                "eutrophication_risk": assessment.eutrophication_risk,
                "health_deduction": assessment.health_deduction,
                "report_issues": list(assessment.report_issues),
                "fingerprint": _fingerprint(row),
            })

        round_ = NutrientRound(
            round_id=actual_id,
            station=station,
            match_kind=match_kind,
            match_value=match_value or station,
            captured_at=_now(),
            records=records,
            requested_round_id=requested_round_id,
        )
        self._rounds[actual_id] = round_
        return round_, False

    def reset(self) -> None:
        self._rounds.clear()


evidence_registry = NutrientEvidenceRegistry()


def resolve_round(
    *,
    station: str,
    rows: Iterable[Mapping[str, Any]],
    requested_round_id: str | None,
    consumer: str,
) -> tuple[NutrientRound, bool, bool]:
    """解析本轮证据并登记消费者。

    返回 ``(round, reused, mismatch)``：

    * ``reused``：是否复用了已存在的同轮快照；
    * ``mismatch``：请求的轮次不存在或不属于该站点，第二路需要知道
      自己并没有沿用本轮结果。
    """
    existing = evidence_registry.get(requested_round_id)
    mismatch = False
    if existing is not None and existing.station == station:
        existing.mark_consumer(consumer)
        return existing, True, False
    if existing is not None:
        # 轮次存在但属于别的站点，不能拼接，另起一轮并标记不匹配。
        mismatch = True
    elif requested_round_id:
        # 请求了一个未知轮次（例如跨进程重试），同样如实告知未沿用。
        mismatch = True

    captured, _ = evidence_registry.capture(
        # 一轮冻结同一时刻的全部营养盐记录；各消费者再按站点/海域取子集，
        # 但读数与阈值来源始终是这一轮，不能掺入另一个周期的值。
        rows=list(rows),
        station=station,
        match_kind="station",
        match_value=station,
        requested_round_id=requested_round_id if mismatch else None,
    )
    captured.mark_consumer(consumer)
    return captured, False, mismatch


def resolve_area_round(
    *,
    area: str,
    rows: Iterable[Mapping[str, Any]],
    requested_round_id: str | None,
    consumer: str = REVIEW_CONSUMER,
) -> tuple[NutrientRound | None, bool, bool]:
    """赤潮复查用的证据解析：优先复用给定轮次，否则按海域捕获一轮。

    给定的轮次必须与该海域关联，否则视为不匹配，不能用它替代本轮证据。
    """
    existing = evidence_registry.get(requested_round_id)
    mismatch = bool(requested_round_id)
    if existing is not None:
        if existing.match_kind == "area" and existing.match_value == area:
            existing.mark_consumer(consumer)
            return existing, True, False
        if existing.match_kind == "station" and any(
            keyword in existing.station for keyword in area_keywords(area)
        ):
            # 站点轮次只有落在该海域时才能用于这个赤潮事件。
            existing.mark_consumer(consumer)
            return existing, True, False

    if not match_rows_by_area(rows, area):
        return None, False, mismatch
    captured, _ = evidence_registry.capture(
        rows=list(rows),
        station=area,
        match_kind="area",
        match_value=area,
        requested_round_id=requested_round_id if mismatch else None,
    )
    captured.mark_consumer(consumer)
    return captured, False, mismatch


def live_divergence(round_: NutrientRound, live_rows: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """比较冻结读数与实时读数，找出迟到的更正。

    “不能拼接两个周期的阈值来源”要求复查一旦发现本轮证据对应的实时读数
    已变化，就必须先重新核验，而不能拿新值悄悄替换旧值。
    """
    current: dict[int, dict[str, Any]] = {}
    for row in live_rows:
        rid = _record_id(row)
        if rid is not None:
            current[rid] = _fingerprint(row)

    diverged: list[dict[str, Any]] = []
    for rid, captured in round_.fingerprint().items():
        if rid not in current:
            diverged.append({
                "record_id": rid,
                "reason": "record_missing",
                "captured": captured,
                "current": None,
            })
            continue
        if current[rid] != captured:
            diverged.append({
                "record_id": rid,
                "reason": "reading_changed",
                "captured": captured,
                "current": current[rid],
            })
    return diverged
