"""营养盐共享阈值、同轮证据与赤潮复查的行为测试。"""
from __future__ import annotations

import copy

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.seed import SEED_ROWS
from app.services import nutrient_evidence
from app.services import nutrient_rules
from app.services.red_tide_review import review_service
from app.store import store

client = TestClient(app)


@pytest.fixture(autouse=True)
def reset_state():
    """每个用例从种子数据出发，并清空轮次与复查。"""
    store._tables = {name: [copy.deepcopy(row) for row in rows] for name, rows in SEED_ROWS.items()}
    nutrient_evidence.evidence_registry.reset()
    review_service.reset()
    yield


def _patch(module: str, entry_id: int, values: dict) -> dict:
    resp = client.patch(f"/api/{module}/{entry_id}", json={"values": values})
    assert resp.status_code == 200, resp.text
    return resp.json()


def _chain(station: str, round_id: str | None = None) -> dict:
    params = {"station": station}
    if round_id:
        params["round_id"] = round_id
    resp = client.get("/api/pipeline/analysis-chain", params=params)
    assert resp.status_code == 200, resp.text
    return resp.json()


def _health(station: str, round_id: str | None = None) -> dict:
    params = {"station": station}
    if round_id:
        params["round_id"] = round_id
    resp = client.get("/api/pipeline/station-health", params=params)
    assert resp.status_code == 200, resp.text
    return resp.json()


class TestSharedThreshold:
    def test_boundaries_are_strict_greater_than(self):
        assert nutrient_rules.exceeds("磷酸盐浓度", "0.030") is False
        assert nutrient_rules.exceeds("磷酸盐浓度", "0.031") is True
        assert nutrient_rules.exceeds("磷酸盐浓度", "0.03") is False
        assert nutrient_rules.exceeds("硝酸盐浓度", "0.5") is False
        assert nutrient_rules.exceeds("硝酸盐浓度", "0.51") is True

    def test_assessment_separates_report_and_health_purposes(self):
        assessment = nutrient_rules.assess_nutrient({
            "id": 9, "硝酸盐浓度": "0.6", "磷酸盐浓度": "0.031", "氨氮浓度": "0.2",
        })
        assert assessment.exceeded["硝酸盐浓度"] is True
        assert assessment.exceeded["磷酸盐浓度"] is True
        assert assessment.health_deduction == 50
        assert assessment.health_by_field == {"硝酸盐浓度": 25, "磷酸盐浓度": 25}
        assert len(assessment.report_issues) == 3
        assert assessment.purposes()["report_issues"] == assessment.report_issues

    def test_recompute_from_frozen_readings(self):
        raw = {"硝酸盐浓度": "0.4", "磷酸盐浓度": "0.031", "氨氮浓度": "0.0"}
        first = nutrient_rules.assess_nutrient(raw)
        second = nutrient_rules.recompute(raw)
        assert first.judgement() == second.judgement()
        assert second.exceeded_any is True


class TestSameRoundEvidence:
    def test_chain_and_health_share_one_round(self):
        _patch("nutrient_monitor", 1, {"磷酸盐浓度": "0.030"})
        chain = _chain("黄海监测站")
        round_id = chain["round_id"]
        health = _health("黄海监测站", round_id)

        assert health["round_id"] == round_id
        assert health["round_reused"] is True
        assert health["scores"]["nutrient"] == 100
        # 两路消费者都登记在同一轮上。
        assert set(chain["consumers"]) | set(health["consumers"]) == {
            "analysis_chain", "station_health",
        }
        # 0.030 不超标：分析链无磷酸盐问题，风险为低。
        nutrient_node = next(n for n in chain["chain"] if n["module"] == "nutrient_monitor")
        assert all("磷酸盐" not in issue for issue in nutrient_node["issues"])
        assert nutrient_node["eutrophication_risk"] == "低"

    def test_late_correction_does_not_change_frozen_round(self):
        _patch("nutrient_monitor", 1, {"磷酸盐浓度": "0.030"})
        chain = _chain("黄海监测站")
        round_id = chain["round_id"]

        # 健康度返回前发生迟到更正。
        _patch("nutrient_monitor", 1, {"磷酸盐浓度": "0.031"})
        health = _health("黄海监测站", round_id)

        assert health["round_id"] == round_id
        assert health["round_reused"] is True
        assert health["scores"]["nutrient"] == 100, "第二路沿用本轮 0.030，不应按 0.031 扣分"
        round_detail = health["nutrient_round"]["records"][0]
        assert round_detail["raw"]["磷酸盐浓度"] == "0.030"
        assert round_detail["exceeded"]["磷酸盐浓度"] is False

    def test_unknown_round_is_reported_as_not_reused(self):
        chain = _chain("黄海监测站", round_id="missing-round")
        assert chain["round_reused"] is False
        assert chain["round_mismatch"] is True
        assert chain["requested_round_id"] == "missing-round"
        assert chain["round_id"] != "missing-round"

    def test_round_evidence_recomputable_by_any_consumer(self):
        chain = _chain("黄海监测站")
        resp = client.get(f"/api/pipeline/nutrient-evidence/{chain['round_id']}")
        assert resp.status_code == 200
        detail = resp.json()
        assert detail["thresholds"] == {"硝酸盐浓度": 0.5, "磷酸盐浓度": 0.03}
        for record in detail["records"]:
            assert record["recomputed"]["exceeded"] == record["exceeded"]
            assert record["recomputed"]["exceeded_any"] == record["exceeded_any"]
            assert record["recomputed"]["health_deduction"] == record["health_deduction"]

    def test_old_node_fields_still_present(self):
        chain = _chain("黄海监测站")
        water = next(n for n in chain["chain"] if n["module"] == "water_quality")
        assert set(water) >= {"module", "name", "record_id", "status", "data", "issues"}
        nutrient = next(n for n in chain["chain"] if n["module"] == "nutrient_monitor")
        assert set(nutrient) >= {
            "module", "name", "record_id", "status", "data", "issues", "eutrophication_risk"}
        red = next(n for n in chain["chain"] if n["module"] == "red_tide_alert")
        assert set(red) >= {"module", "name", "record_id", "status", "data", "active"}
        health = _health("黄海监测站")
        assert set(health) >= {"station", "scores", "overall_health", "status", "red_tide_active"}


class TestNutrientEvidenceInRedTide:
    def test_nutrient_evidence_enters_red_tide_analysis(self):
        # 黄海监测站本轮 0.045 超标；赤潮事件按海域关联取到该证据。
        _patch("nutrient_monitor", 1, {"磷酸盐浓度": "0.045"})
        chain = _chain("黄海监测站")
        red_nodes = [n for n in chain["chain"] if n["module"] == "red_tide_alert"]
        assert red_nodes
        for node in red_nodes:
            assert "nutrient_evidence" in node
        assert chain["red_tide_analysis"]["nutrient_exceeded_any"] is True
        exceeded_items = [
            item for event in chain["red_tide_analysis"]["events"]
            for item in event["nutrient_evidence"] if item["exceeded_any"]
        ]
        assert exceeded_items

    def test_red_tide_active_tracks_own_event_record(self):
        # 海域关联沿用原有规则：“黄海”命中赤潮记录的发生海域。
        health = _health("黄海")
        assert health["red_tide_active"] is True
        assert health["red_tide_event_id"] == 2
        assert health["red_tide_event_ids"] == [2]


class TestRedTideReview:
    def test_review_from_round_is_accepted_and_queryable_by_team(self):
        _patch("nutrient_monitor", 1, {"磷酸盐浓度": "0.045"})
        chain = _chain("黄海监测站")
        resp = client.post(
            "/api/red_tide_alert/2/reviews",
            json={"round_id": chain["round_id"], "request_id": "req-ok", "reviewer": "值班员"},
        )
        assert resp.status_code == 200
        body = resp.json()
        review = body["review"]
        assert body["ok"] is True
        assert review["status"] == "已受理"
        assert review["resample_required"] is True
        assert review["current_team"] == "黄海现场采样班"

        get_resp = client.get(f"/api/red_tide_alert/reviews/{review['review_id']}")
        assert get_resp.status_code == 200
        assert get_resp.json()["current_team"] == "黄海现场采样班"

    def test_late_correction_requires_reverification_and_retry_is_idempotent(self):
        _patch("nutrient_monitor", 1, {"磷酸盐浓度": "0.030"})
        chain = _chain("黄海监测站")
        round_id = chain["round_id"]

        # 更正为 0.031，并在健康响应返回之前发起复查。
        _patch("nutrient_monitor", 1, {"磷酸盐浓度": "0.031"})
        payload = {"round_id": round_id, "request_id": "req-stale", "reviewer": "赤潮值班员"}
        first = client.post("/api/red_tide_alert/2/reviews", json=payload).json()
        assert first["review"]["requires_reverification"] is True
        assert first["review"]["status"] == "须重新核验"
        assert first["review"]["divergence"]

        # 值班员断线，接班者用同一 request_id 重试：命中既有受理结果。
        second = client.post("/api/red_tide_alert/2/reviews", json=payload).json()
        assert second["already_handled"] is True
        assert second["review"]["review_id"] == first["review"]["review_id"]
        assert second["review"]["requires_reverification"] is True

        resume = client.post(
            f"/api/red_tide_alert/reviews/{first['review']['review_id']}/resume",
            json={"team": "接班班组"},
        ).json()
        assert resume["handled"] is False
        assert resume["review"]["requires_reverification"] is True
        assert "重新核验" in resume["message"]

    def test_resume_claims_on_site_resample(self):
        _patch("nutrient_monitor", 1, {"磷酸盐浓度": "0.045"})
        chain = _chain("黄海监测站")
        body = client.post(
            "/api/red_tide_alert/2/reviews",
            json={"round_id": chain["round_id"], "request_id": "req-claim"},
        ).json()
        review_id = body["review"]["review_id"]
        assert body["review"]["resample_claimed"] is False

        resumed = client.post(
            f"/api/red_tide_alert/reviews/{review_id}/resume", json={"team": "接班班组"},
        ).json()
        assert resumed["handled"] is True
        assert resumed["review"]["resample_claimed"] is True
        assert resumed["review"]["status"] == "已领取"
        assert resumed["review"]["current_team"] == "接班班组"

    def test_no_exceedance_needs_no_resample(self):
        # 本轮只用黄海监测站自己的记录，0.030 与 0.031 都不超过共享阈值。
        _patch("nutrient_monitor", 1, {"磷酸盐浓度": "0.030"})
        chain = _chain("黄海监测站")
        body = client.post(
            "/api/red_tide_alert/2/reviews",
            json={"round_id": chain["round_id"], "request_id": "req-low"},
        ).json()
        assert body["review"]["status"] == "无需复采"
        assert body["review"]["resample_required"] is False

    def test_generic_workbench_action_initiates_review(self):
        _patch("nutrient_monitor", 1, {"磷酸盐浓度": "0.045"})
        resp = client.post(
            "/api/red_tide_alert/2/actions",
            json={"action": "发起复查", "round_id": None, "request_id": "req-workbench"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["ok"] is True
        assert "复查" in body["message"]
        # 复查不改变赤潮记录自身状态。
        assert body["entry"]["status"] == "持续中"

    def test_old_endpoints_unchanged_for_uncorrected_sample(self):
        resp = client.get("/api/red_tide_alert/2")
        assert resp.status_code == 200
        assert set(resp.json()) >= {"id", "status", "发生海域", "优势藻种", "藻密度"}
        chain = _chain("黄海监测站")
        assert set(chain) >= {
            "station", "chain", "alerts", "alert_count", "summary_severity",
            "total_modules_analyzed",
        }
