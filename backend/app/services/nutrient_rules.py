"""营养盐超标判断的共同口径。

跨模块分析链（报告问题）和站点健康度（健康扣分）原先各自写了一份
0.5 / 0.03 的阈值判断，两份判断必须永远一致。这里把阈值、比较方向和
扣分规则收敛到唯一入口，两个消费者都只从这里读取：

* 边界沿用 0.5（硝酸盐）与 0.03（磷酸盐）；
* 只有严格大于阈值才判超标（``0.030`` 不超标，``0.031`` 超标）；
* 同一份读数既给出“报告问题”视图，也给出“健康扣分”视图；
* 扣分粒度保持原有行为：硝酸盐、磷酸盐各扣 25 分。

氨氮阈值原先只出现在分析链里，这里一并收敛，但不进入健康扣分，
以免改变已返回的健康度结果。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

# 分析链与健康度共享的边界。
NITRATE_LIMIT = 0.5
PHOSPHATE_LIMIT = 0.03

# 共享阈值表：跨模块分析与健康度都从这里取。
SHARED_THRESHOLDS: dict[str, float] = {
    "硝酸盐浓度": NITRATE_LIMIT,
    "磷酸盐浓度": PHOSPHATE_LIMIT,
}

# 氨氮只用于报告问题，不属于共享的超标/扣分口径。
AMMONIA_LIMIT = 0.1
NUTRIENT_THRESHOLDS: dict[str, float] = {
    **SHARED_THRESHOLDS,
    "氨氮浓度": AMMONIA_LIMIT,
}

# 兼容旧代码/外部引用的别名。
THRESHOLDS = SHARED_THRESHOLDS
NITRATE_THRESHOLD = NITRATE_LIMIT
PHOSPHATE_THRESHOLD = PHOSPHATE_LIMIT

REPORT_FIELDS = ("硝酸盐浓度", "磷酸盐浓度", "氨氮浓度")
ALERT_FIELDS = ("硝酸盐浓度", "磷酸盐浓度")
HEALTH_FIELDS = ("硝酸盐浓度", "磷酸盐浓度")
HEALTH_DEDUCTION_PER_FIELD = 25


def safe_float(value: Any) -> float:
    """把任意读数转成 float，解析失败按 0 处理（沿用原有行为）。"""
    try:
        return float(value)
    except (ValueError, TypeError):
        return 0.0


def threshold_for(field: str) -> float | None:
    return NUTRIENT_THRESHOLDS.get(field)


def exceeds(field: str, value: Any) -> bool:
    """严格大于阈值才判超标；等于阈值不超标。"""
    threshold = NUTRIENT_THRESHOLDS.get(field)
    if threshold is None:
        return False
    return safe_float(value) > threshold


# 语义别名，便于不同消费者按自己的语境调用同一条规则。
def is_exceeded(field: str, value: Any) -> bool:
    return exceeds(field, value)


def _issue_text(field: str, value: float) -> str:
    if field == "硝酸盐浓度":
        return f"硝酸盐{value}mg/L超过{NITRATE_LIMIT}mg/L富营养化阈值"
    if field == "磷酸盐浓度":
        return f"磷酸盐{value}mg/L超过{PHOSPHATE_LIMIT}mg/L阈值"
    return f"氨氮{value}mg/L超过{AMMONIA_LIMIT}mg/L阈值"


def _alert_text(field: str, value: float) -> str:
    short = "硝酸盐" if field == "硝酸盐浓度" else "磷酸盐"
    return f"营养盐超标({short}={value})"


@dataclass(frozen=True)
class NutrientAssessment:
    """单条营养盐记录的共同口径评估结果。

    报告问题和健康扣分来自同一次读数与同一份阈值，但保留各自用途，
    由分析链和健康度分别取用，互不改变对方的响应形状。
    """

    record_id: int | None
    raw: dict[str, Any]
    readings: dict[str, float]
    thresholds: dict[str, float]
    exceeded: dict[str, bool]
    issues: list[str]
    alerts: list[str]
    report_issues: list[str]
    health_deduction: int
    health_by_field: dict[str, int]
    eutrophication_risk: str

    @property
    def exceeded_any(self) -> bool:
        return any(self.exceeded.get(field) for field in SHARED_THRESHOLDS)

    @property
    def nutrient_exceeded(self) -> bool:
        return self.exceeded_any

    def purposes(self) -> dict[str, Any]:
        """同一次更新分别给“报告问题”和“健康扣分”两个用途。"""
        return {
            "report_issues": list(self.report_issues),
            "health_deduction": self.health_deduction,
            "health_by_field": dict(self.health_by_field),
        }

    def judgement(self) -> dict[str, Any]:
        """可由任何消费者用共享阈值复算的判断。"""
        return {
            "thresholds": dict(self.thresholds),
            "exceeded": dict(self.exceeded),
            "exceeded_any": self.exceeded_any,
            "eutrophication_risk": self.eutrophication_risk,
            "health_deduction": self.health_deduction,
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "record_id": self.record_id,
            "raw": dict(self.raw),
            "readings": dict(self.readings),
            "thresholds": dict(self.thresholds),
            "exceeded": dict(self.exceeded),
            "exceeded_any": self.exceeded_any,
            "issues": list(self.issues),
            "alerts": list(self.alerts),
            "report_issues": list(self.report_issues),
            "health_deduction": self.health_deduction,
            "health_by_field": dict(self.health_by_field),
            "eutrophication_risk": self.eutrophication_risk,
            "purposes": self.purposes(),
            "judgement": self.judgement(),
        }


def assess_nutrient(record: Mapping[str, Any]) -> NutrientAssessment:
    """按共同口径评估一条营养盐记录。"""
    readings = {
        field: safe_float(record.get(field))
        for field in NUTRIENT_THRESHOLDS
    }
    # 硅酸盐、采样深度不参与超标判断，但随读数一起留存，便于复算与追溯。
    readings["硅酸盐浓度"] = safe_float(record.get("硅酸盐浓度"))
    readings["采样深度"] = safe_float(record.get("采样深度"))

    exceeded = {
        field: exceeds(field, record.get(field))
        for field in NUTRIENT_THRESHOLDS
    }

    issues: list[str] = []
    alerts: list[str] = []
    for field in REPORT_FIELDS:
        if exceeded.get(field):
            value = readings[field]
            issues.append(_issue_text(field, value))
            if field in ALERT_FIELDS:
                alerts.append(_alert_text(field, value))

    health_by_field = {
        field: HEALTH_DEDUCTION_PER_FIELD if exceeded.get(field) else 0
        for field in HEALTH_FIELDS
    }
    health_deduction = sum(health_by_field.values())

    nutrient_exceeded = any(exceeded.get(field) for field in SHARED_THRESHOLDS)

    return NutrientAssessment(
        record_id=record.get("id"),
        raw={field: record.get(field) for field in (
            "硝酸盐浓度", "磷酸盐浓度", "硅酸盐浓度", "氨氮浓度", "采样深度")},
        readings=readings,
        thresholds=dict(SHARED_THRESHOLDS),
        exceeded=exceeded,
        issues=issues,
        alerts=alerts,
        report_issues=list(issues),
        health_deduction=health_deduction,
        health_by_field=health_by_field,
        eutrophication_risk="高" if nutrient_exceeded else "低",
    )


def recompute(raw: Mapping[str, Any]) -> NutrientAssessment:
    """只凭留存的读数和共享阈值复算判断，不读取实时数据。"""
    return assess_nutrient(raw)
