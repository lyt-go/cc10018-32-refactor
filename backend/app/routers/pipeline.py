"""跨模块数据流分析管道：水质监测→营养盐→赤潮预警→生物多样性→评价报告。

提供跨模块数据关联分析，支持从监测站点逐级追溯至最终评估报告。

营养盐超标判断不再在本文件里各写一份，统一走
:mod:`app.services.nutrient_rules`；分析与健康度共享同一轮证据快照，
避免两路消费者各自读取不同周期的读数。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query, Request

from app.services import service_for
from app.services import nutrient_evidence, nutrient_rules

router = APIRouter(prefix="/api/pipeline", tags=["跨模块数据流"])


def _safe_float(val: Any) -> float:
    return nutrient_rules.safe_float(val)


def _all_rows(module_key: str) -> list[dict[str, Any]]:
    svc = service_for(module_key)
    if svc is None:
        return []
    rows, _ = svc.list_entries(size=10000)
    return rows


def _round_field(*candidates: str | None) -> str | None:
    """接受几种常见的轮次参数名，统一成一个轮次标识。"""
    for candidate in candidates:
        value = (candidate or "").strip()
        if value:
            return value
    return None


def _records_for_area(records: list[dict[str, Any]], area: str) -> list[dict[str, Any]]:
    """赤潮事件关联的营养盐证据：沿用原有“海域关键字命中站点名”的规则。"""
    return [
        record for record in records
        if any(keyword in str(record.get("station", "")) for keyword in nutrient_evidence.area_keywords(area))
    ]


def _evidence_item(record: dict[str, Any], round_id: str) -> dict[str, Any]:
    """一条营养盐记录进入赤潮分析结果的证据视图。"""
    assessment = nutrient_rules.recompute(record["raw"])
    return {
        "round_id": round_id,
        "record_id": record.get("record_id"),
        "station": record.get("station"),
        "readings": dict(assessment.readings),
        "thresholds": dict(assessment.thresholds),
        "exceeded": dict(assessment.exceeded),
        "exceeded_any": assessment.exceeded_any,
        "eutrophication_risk": assessment.eutrophication_risk,
        "report_issues": list(assessment.report_issues),
        "health_deduction": assessment.health_deduction,
    }


def _round_meta(
    round_: nutrient_evidence.NutrientRound,
    *,
    reused: bool,
    mismatch: bool,
    requested_round_id: str | None,
) -> dict[str, Any]:
    return {
        "round_id": round_.round_id,
        "requested_round_id": requested_round_id,
        "round_reused": reused,
        "round_mismatch": mismatch,
        "captured_at": round_.captured_at,
        "consumers": list(round_.consumers),
    }


@router.get("/analysis-chain")
def analysis_chain(
    request: Request,
    station: str = Query(..., description="监测站点名称"),
    round_id: str | None = Query(default=None, description="复用的营养盐证据轮次"),
    analysis_round: str | None = Query(default=None),
    evidence_round: str | None = Query(default=None),
) -> dict[str, Any]:
    """从站点出发，按业务链追溯：水质→营养盐→赤潮→生物多样性→评价报告。

    可选 ``round_id``：与站点健康度共享同一轮营养盐读数，重试时沿用本轮结果。
    """
    chain: list[dict[str, Any]] = []
    alerts: list[str] = []
    summary_severity = "正常"

    water_rows = _all_rows("water_quality")
    nutrient_rows = _all_rows("nutrient_monitor")
    red_tide_rows = _all_rows("red_tide_alert")
    bio_rows = _all_rows("biodiversity_index")
    report_rows = _all_rows("assessment_report")
    sediment_rows = _all_rows("sediment_analysis")
    pollution_rows = _all_rows("pollution_source")

    # 1. 水质监测 → 营养盐监测
    station_water = [r for r in water_rows if station in str(r.get("监测站点", ""))]
    station_sediment = [r for r in sediment_rows if station in str(r.get("采样站点", ""))]
    station_pollution = [r for r in pollution_rows if station in str(r.get("排查区域", ""))]

    # 2. 分析水质异常
    for wr in station_water:
        ph = _safe_float(wr.get("pH值"))
        do_val = _safe_float(wr.get("溶解氧"))
        turbidity = _safe_float(wr.get("浊度"))
        issues = []
        if ph < 6.5 or ph > 8.5:
            issues.append(f"pH值{ph}超出正常范围[6.5,8.5]")
            alerts.append(f"水质异常(pH={ph})")
        if do_val < 4.0:
            issues.append(f"溶解氧{do_val}mg/L低于4.0mg/L阈值")
            alerts.append(f"低氧预警(DO={do_val})")
        if turbidity > 25.0:
            issues.append(f"浊度{turbidity}NTU超过25NTU阈值")

        chain.append({
            "module": "water_quality",
            "name": "水质监测",
            "record_id": wr.get("id"),
            "status": wr.get("status"),
            "data": {k: wr.get(k) for k in ["水温读数", "盐度读数", "溶解氧", "pH值", "浊度"]},
            "issues": issues,
        })

    # 3. 营养盐超标分析（共享阈值口径，本轮证据快照）
    requested_round_id = _round_field(
        round_id, request.query_params.get("round"), analysis_round, evidence_round)
    nutrient_round, round_reused, round_mismatch = nutrient_evidence.resolve_round(
        station=station,
        rows=nutrient_rows,
        requested_round_id=requested_round_id,
        consumer=nutrient_evidence.ANALYSIS_CHAIN_CONSUMER,
    )
    station_nutrient = nutrient_round.records_for_station(station)

    for nr in station_nutrient:
        assessment = nutrient_rules.recompute(nr["raw"])
        nutrient_issues = list(assessment.issues)
        alerts.extend(assessment.alerts)

        chain.append({
            "module": "nutrient_monitor",
            "name": "营养盐监测",
            "record_id": nr.get("record_id"),
            "status": nr.get("status"),
            "data": {k: nr["raw"].get(k) for k in [
                "硝酸盐浓度", "磷酸盐浓度", "硅酸盐浓度", "氨氮浓度", "采样深度"]},
            "issues": nutrient_issues,
            "eutrophication_risk": assessment.eutrophication_risk,
        })

    # 4. 赤潮预警关联（按海域模糊匹配，规则保持不变）
    # 从站点名生成可能的区域关键词
    area_keywords = {station}
    for suffix in ("监测站", "站", "观测站", "测量站"):
        if station.endswith(suffix):
            area_keywords.add(station[:-len(suffix)])
            break
    # 同时按海域关键字（如黄海、东海）尝试匹配站名中含有的海域名
    for sea in ("黄海", "东海", "南海", "渤海", "北部湾"):
        if sea in station:
            area_keywords.add(sea)

    station_red_tide = []
    for rt in red_tide_rows:
        area = str(rt.get("发生海域", ""))
        if any(kw in area for kw in area_keywords) or station in area:
            station_red_tide.append(rt)

    red_tide_events: list[dict[str, Any]] = []
    for rt in station_red_tide:
        area = str(rt.get("发生海域", ""))
        nutrient_evidence_items = [
            _evidence_item(record, nutrient_round.round_id)
            for record in _records_for_area(nutrient_round.records, area)
        ]
        active = rt.get("status") in ("持续中", "已上报")
        chain.append({
            "module": "red_tide_alert",
            "name": "赤潮预警",
            "record_id": rt.get("id"),
            "status": rt.get("status"),
            "data": {k: rt.get(k) for k in ["发生海域", "优势藻种", "藻密度", "影响面积", "持续天数"]},
            "active": active,
            # 营养盐分析证据仍进入赤潮分析结果；原有字段保持不变。
            "nutrient_evidence": nutrient_evidence_items,
            "nutrient_exceeded_any": any(item["exceeded_any"] for item in nutrient_evidence_items),
        })
        red_tide_events.append({
            "record_id": rt.get("id"),
            "area": area,
            "status": rt.get("status"),
            "active": active,
            "nutrient_evidence": nutrient_evidence_items,
            "nutrient_exceeded_any": any(item["exceeded_any"] for item in nutrient_evidence_items),
            "thresholds": dict(nutrient_rules.SHARED_THRESHOLDS),
        })
        if active:
            alerts.append(f"赤潮预警({rt.get('优势藻种')},{rt.get('发生海域')})")

    # 5. 生物多样性评估
    station_bio = []
    for br in bio_rows:
        area = str(br.get("评估区域", ""))
        if any(kw in area for kw in area_keywords) or station in area:
            station_bio.append(br)

    for br in station_bio:
        shannon = _safe_float(br.get("Shannon指数"))
        simpson = _safe_float(br.get("Simpson指数"))
        bio_issues = []
        if shannon < 2.0:
            bio_issues.append(f"Shannon指数{shannon}<2.0，生物多样性偏低")
            alerts.append(f"生物多样性偏低(Shannon={shannon})")
        if simpson > 0.3:
            bio_issues.append(f"Simpson指数{simpson}>0.3，优势种过于集中")

        chain.append({
            "module": "biodiversity_index",
            "name": "生物多样性评估",
            "record_id": br.get("id"),
            "status": br.get("status"),
            "data": {k: br.get(k) for k in ["Shannon指数", "Simpson指数", "物种丰富度", "均匀度指数"]},
            "issues": bio_issues,
        })

    # 6. 沉积物分析
    for sr in station_sediment:
        oc = _safe_float(sr.get("有机碳含量"))
        sed_issues = []
        if oc > 3.0:
            sed_issues.append(f"有机碳含量{oc}%超过3.0%阈值")

        chain.append({
            "module": "sediment_analysis",
            "name": "沉积物分析",
            "record_id": sr.get("id"),
            "status": sr.get("status"),
            "data": {k: sr.get(k) for k in ["采样深度", "粒度组成", "有机碳含量", "重金属指标"]},
            "issues": sed_issues,
        })

    # 7. 污染源排查
    for pr in station_pollution:
        chain.append({
            "module": "pollution_source",
            "name": "污染源排查",
            "record_id": pr.get("id"),
            "status": pr.get("status"),
            "data": {k: pr.get(k) for k in ["污染类型", "疑似来源", "污染程度"]},
            "issues": [f"{pr.get('污染类型')}污染({pr.get('污染程度')})"] if pr.get("污染程度") in ("严重", "中等") else [],
        })

    # 8. 评价报告
    station_reports = []
    for rep in report_rows:
        area = str(rep.get("评价海域", ""))
        if any(kw in area for kw in area_keywords) or station in area:
            station_reports.append(rep)

    for rep in station_reports:
        chain.append({
            "module": "assessment_report",
            "name": "评价报告",
            "record_id": rep.get("id"),
            "status": rep.get("status"),
            "data": {k: rep.get(k) for k in ["报告标题", "监测周期", "评价海域", "环境等级", "主要结论"]},
        })

    # 汇总
    if len(alerts) >= 3:
        summary_severity = "严重"
    elif len(alerts) >= 1:
        summary_severity = "关注"
    elif any(c.get("eutrophication_risk") == "高" for c in chain):
        summary_severity = "关注"

    return {
        "station": station,
        "chain": chain,
        "alerts": alerts,
        "alert_count": len(alerts),
        "summary_severity": summary_severity,
        "total_modules_analyzed": len(set(c["module"] for c in chain)),
        # 本轮营养盐证据：两路消费者共享，可在任意一侧复算。
        **_round_meta(
            nutrient_round,
            reused=round_reused,
            mismatch=round_mismatch,
            requested_round_id=requested_round_id,
        ),
        "nutrient_round": nutrient_round.consumer_view(
            nutrient_evidence.ANALYSIS_CHAIN_CONSUMER, station_nutrient),
        "red_tide_analysis": {
            "round_id": nutrient_round.round_id,
            "thresholds": dict(nutrient_rules.SHARED_THRESHOLDS),
            "active_event_ids": [event["record_id"] for event in red_tide_events if event["active"]],
            "nutrient_exceeded_any": any(
                event["nutrient_exceeded_any"] for event in red_tide_events),
            "events": red_tide_events,
            "nutrient_evidence_consumers": list(nutrient_round.consumers),
        },
    }


@router.get("/station-health")
def station_health_summary(
    request: Request,
    station: str = Query(...),
    round_id: str | None = Query(default=None, description="复用的营养盐证据轮次"),
    analysis_round: str | None = Query(default=None),
    evidence_round: str | None = Query(default=None),
) -> dict[str, Any]:
    """站点健康度综合评估：汇总水质、营养盐、生物多样性等多维度指标。

    可选 ``round_id``：复用分析链捕获的同一轮营养盐读数，重试时不会改用
    迟到的更正值，也不能把两个周期的阈值来源拼在一起。
    """
    water_rows = _all_rows("water_quality")
    nutrient_rows = _all_rows("nutrient_monitor")
    bio_rows = _all_rows("biodiversity_index")
    red_tide_rows = _all_rows("red_tide_alert")

    station_water = [r for r in water_rows if station in str(r.get("监测站点", ""))]
    station_bio = [r for r in bio_rows if station in str(r.get("评估区域", ""))]

    requested_round_id = _round_field(
        round_id, request.query_params.get("round"), analysis_round, evidence_round)
    nutrient_round, round_reused, round_mismatch = nutrient_evidence.resolve_round(
        station=station,
        rows=nutrient_rows,
        requested_round_id=requested_round_id,
        consumer=nutrient_evidence.STATION_HEALTH_CONSUMER,
    )
    station_nutrient = nutrient_round.records_for_station(station)

    # 如果找不到任何数据，返回满分（健康）
    if not station_water and not station_nutrient and not station_bio:
        scores = {"water_quality": 100, "nutrient": 100, "biodiversity": 100, "red_tide_risk": 0}
        return {
            "station": station,
            "scores": scores,
            "overall_health": 100.0,
            "status": "健康",
            "red_tide_active": False,
            **_round_meta(
                nutrient_round,
                reused=round_reused,
                mismatch=round_mismatch,
                requested_round_id=requested_round_id,
            ),
            "nutrient_round": nutrient_round.consumer_view(
                nutrient_evidence.STATION_HEALTH_CONSUMER, station_nutrient),
        }

    scores = {
        "water_quality": 100,
        "nutrient": 100,
        "biodiversity": 100,
        "red_tide_risk": 0,
    }

    for wr in station_water:
        ph = _safe_float(wr.get("pH值"))
        do_val = _safe_float(wr.get("溶解氧"))
        if ph < 6.5 or ph > 8.5:
            scores["water_quality"] -= 20
        if do_val < 4.0:
            scores["water_quality"] -= 25

    # 营养盐扣分只从共享口径取；同一轮读数也用于分析链的报告问题。
    for nr in station_nutrient:
        scores["nutrient"] -= nutrient_rules.recompute(nr["raw"]).health_deduction

    for br in station_bio:
        shannon = _safe_float(br.get("Shannon指数"))
        if shannon < 2.0:
            scores["biodiversity"] -= 30

    total_score = sum(scores.values()) / len(scores)

    red_tide_events = [
        r for r in red_tide_rows
        if station in str(r.get("发生海域", "")) and r.get("status") in ("持续中", "已上报")
    ]

    return {
        "station": station,
        "scores": scores,
        "overall_health": round(total_score, 1),
        "status": "健康" if total_score >= 80 else ("一般" if total_score >= 60 else "需要关注"),
        "red_tide_active": bool(red_tide_events),
        # 赤潮活跃状态继续对应自己的赤潮事件记录。
        "red_tide_event_id": red_tide_events[0].get("id") if red_tide_events else None,
        "red_tide_event_ids": [r.get("id") for r in red_tide_events],
        **_round_meta(
            nutrient_round,
            reused=round_reused,
            mismatch=round_mismatch,
            requested_round_id=requested_round_id,
        ),
        "nutrient_round": nutrient_round.consumer_view(
            nutrient_evidence.STATION_HEALTH_CONSUMER, station_nutrient),
    }


@router.get("/nutrient-evidence")
def nutrient_evidence_latest(
    round_id: str | None = Query(default=None),
    station: str | None = Query(default=None),
    area: str | None = Query(default=None),
) -> dict[str, Any]:
    """按轮次/站点/海域查询营养盐证据；不指定轮次时取最近一轮。

    返回的每条记录都带原始读数、共享阈值和复算判断，任何消费者都能核对
    本轮用到的读数与超标结论是否一致。
    """
    if round_id:
        round_ = nutrient_evidence.evidence_registry.get(round_id)
    else:
        round_ = nutrient_evidence.evidence_registry.find_latest(
            station=station, area=area)
    if round_ is None:
        from fastapi import HTTPException

        raise HTTPException(status_code=404, detail="没有匹配的营养盐证据轮次")
    return round_.summary()


@router.get("/nutrient-evidence/{round_id}")
def nutrient_evidence_detail(round_id: str) -> dict[str, Any]:
    """按轮次查询营养盐证据：任何消费者都能复算本轮读数与共享阈值判断。"""
    round_ = nutrient_evidence.evidence_registry.get(round_id)
    if round_ is None:
        from fastapi import HTTPException

        raise HTTPException(status_code=404, detail=f"营养盐证据轮次 {round_id} 不存在")
    return round_.summary()


@router.get("/module-dependencies")
def module_dependencies() -> dict[str, Any]:
    """返回模块间数据依赖关系图，供前端展示跨模块交互。"""
    dependencies = [
        {"source": "water_quality", "target": "nutrient_monitor", "relation": "水质数据→营养盐分析", "artifact": "监测站点"},
        {"source": "nutrient_monitor", "target": "red_tide_alert", "relation": "营养盐超标→赤潮预警", "artifact": "海域"},
        {"source": "water_quality", "target": "red_tide_alert", "relation": "水质恶化→赤潮形成", "artifact": "海域"},
        {"source": "plankton_survey", "target": "biodiversity_index", "relation": "浮游生物数据→多样性计算", "artifact": "物种丰度"},
        {"source": "benthos_survey", "target": "biodiversity_index", "relation": "底栖生物数据→多样性计算", "artifact": "物种丰度"},
        {"source": "biodiversity_index", "target": "assessment_report", "relation": "多样性评估→环境评价", "artifact": "评估区域"},
        {"source": "water_quality", "target": "assessment_report", "relation": "水质数据→环境评价", "artifact": "监测站点"},
        {"source": "sediment_analysis", "target": "assessment_report", "relation": "沉积物分析→环境评价", "artifact": "采样站点"},
        {"source": "pollution_source", "target": "assessment_report", "relation": "污染排查→环境评价", "artifact": "排查区域"},
        {"source": "equipment_deploy", "target": "data_calibration", "relation": "设备部署→仪器校准", "artifact": "仪器编号"},
        {"source": "meteorological_obs", "target": "model_simulation", "relation": "气象数据→模型输入", "artifact": "观测站点"},
        {"source": "current_measure", "target": "model_simulation", "relation": "海流数据→模型输入", "artifact": "测量站点"},
        {"source": "research_voyage", "target": "model_simulation", "relation": "航次数据→模型验证", "artifact": "调查海域"},
        {"source": "station_register", "target": "water_quality", "relation": "站点登记→水质监测", "artifact": "站点编号"},
        {"source": "station_register", "target": "equipment_deploy", "relation": "站点登记→设备部署", "artifact": "站点编号"},
        {"source": "habitat_map", "target": "assessment_report", "relation": "栖息地制图→环境评价", "artifact": "覆盖海域"},
        {"source": "cooperation_unit", "target": "research_voyage", "relation": "协作单位→调查航次", "artifact": "联系人"},
        {"source": "research_voyage", "target": "assessment_report", "relation": "航次数据→评价报告编制", "artifact": "调查海域"},
    ]
    return {"dependencies": dependencies, "chain_description": "海洋环境监测数据分析系统跨模块数据流"}
