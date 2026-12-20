"""C1–C8（P1）：propose_calibration 纯函数。"""

from __future__ import annotations

import copy

import pytest

from pcbvision import propose_calibration

pytestmark = pytest.mark.p1

PARAMS = {"detect": {"diff_threshold": 40.0, "min_area_px": 12}, "register": {"enabled": True}}
CCFG = {"min_confirmed": 1, "min_rejected": 2, "margin_frac": 0.10, "max_threshold_delta": 20.0}


def cand(cid, status, peak, area, source="algorithm", rnd=1, active=True, dtype=None):
    return {
        "id": cid,
        "source": source,
        "round": rnd,
        "active": active,
        "peak_abs_diff": peak,
        "area_px": area,
        "review": {"status": status, "defect_type": dtype, "note": "", "reviewer": "", "reviewed_at": None},
    }


def base_cands():
    return [
        cand("C0001", "confirmed", 58.0, 100, dtype="open"),
        cand("C0002", "confirmed", 121.3, 150, dtype="open"),
        cand("C0003", "rejected", 44.1, 80),
        cand("C0004", "confirmed", 96.7, 120, dtype="short"),
        cand("C0005", "pending", 80.0, 60),
        cand("C0006", "rejected", 49.8, 40),
    ]


# ---------------------------------------------------------------- C1
def test_c1_insufficient_feedback():
    p1 = propose_calibration([cand("C0001", "confirmed", 90.0, 50), cand("C0002", "rejected", 50.0, 30)], PARAMS, CCFG)
    assert p1["status"] == "insufficient_feedback"
    assert p1["changes"] == {}
    assert "1" in p1["message"] and "2" in p1["message"]

    p2 = propose_calibration([cand("C0001", "confirmed", 90.0, 50), cand("C0002", "pending", 70.0, 30)], PARAMS, CCFG)
    assert p2["status"] == "insufficient_feedback"

    p3 = propose_calibration([], PARAMS, CCFG)
    assert p3["status"] == "insufficient_feedback"
    assert p3["round"] is None


# ---------------------------------------------------------------- C2
def test_c2_threshold_lever_ok():
    p = propose_calibration(base_cands(), PARAMS, CCFG)
    # 理论值 49.8 + 0.1*(58-49.8) = 50.62 → 向下取整到 0.5 倍数 → 50.5
    assert p["status"] == "ok", p
    assert p["changes"] == {"diff_threshold": {"from": 40.0, "to": 50.5}}
    assert p["predicted_effect"]["removed"] == ["C0003", "C0006"]
    assert p["predicted_effect"]["kept_confirmed"] == ["C0001", "C0002", "C0004"]
    assert p["predicted_effect"]["at_risk"] == []
    assert p["rationale"]["lever"] == "diff_threshold"
    assert p["rationale"]["p_conf_min"] == 58.0
    assert p["rationale"]["p_rej_max"] == 49.8
    assert p["rationale"]["n_confirmed"] == 3 and p["rationale"]["n_rejected"] == 2 and p["rationale"]["n_pending"] == 1
    assert p["round"] == 1
    assert len(p["base_config_hash"]) == 16
    assert "50.5" in p["message"]


# ---------------------------------------------------------------- C3
def test_c3_threshold_delta_cap_partial():
    ccfg = dict(CCFG, max_threshold_delta=5.0)
    p = propose_calibration(base_cands(), PARAMS, ccfg)
    assert p["status"] == "partial", p
    assert p["changes"] == {"diff_threshold": {"from": 40.0, "to": 45.0}}
    # 只有峰值 44.1 的驳回候选被消除；49.8 的保留
    assert p["predicted_effect"]["removed"] == ["C0003"]
    assert p["predicted_effect"]["kept_confirmed"] == ["C0001", "C0002", "C0004"]
    assert p["predicted_effect"]["at_risk"] == []
    assert "5" in p["message"]


# ---------------------------------------------------------------- C4
def test_c4_area_lever_when_threshold_infeasible():
    cands = [
        cand("C0001", "confirmed", 30.0, 80, dtype="open"),
        cand("C0002", "confirmed", 35.0, 120, dtype="open"),
        cand("C0003", "rejected", 90.0, 15),
        cand("C0004", "rejected", 95.0, 30),
    ]
    p = propose_calibration(cands, PARAMS, CCFG)
    assert p["status"] == "ok", p
    assert p["changes"] == {"min_area_px": {"from": 12, "to": 31}}
    assert p["rationale"]["lever"] == "min_area_px"
    assert p["predicted_effect"]["removed"] == ["C0003", "C0004"]
    assert p["predicted_effect"]["kept_confirmed"] == ["C0001", "C0002"]
    assert p["predicted_effect"]["at_risk"] == []


# ---------------------------------------------------------------- C5
def test_c5_no_safe_change():
    cands = [
        cand("C0001", "confirmed", 30.0, 50, dtype="open"),
        cand("C0002", "rejected", 90.0, 200),
        cand("C0003", "rejected", 95.0, 180),
    ]
    p = propose_calibration(cands, PARAMS, CCFG)
    assert p["status"] == "no_safe_change", p
    assert p["changes"] == {}
    assert p["predicted_effect"] == {"removed": [], "kept_confirmed": ["C0001"], "at_risk": []}
    assert "无法" in p["message"]


# ---------------------------------------------------------------- C6
def test_c6_filters_non_participating_candidates():
    cands = base_cands() + [
        # 人工确认但峰值很低：若被错误计入确认集，p_conf_min 会变成 20，杠杆一不可行
        cand("C0010", "confirmed", 20.0, 500, source="manual", rnd=None, dtype="open"),
        # 已归档的旧轮次驳回候选：若被计入，p_rej_max 会变成 200
        cand("C0011", "rejected", 200.0, 50, active=False),
        # 旧轮次驳回候选
        cand("C0012", "rejected", 180.0, 50, rnd=0),
        # 人工驳回
        cand("C0013", "rejected", 150.0, 50, source="manual", rnd=None),
    ]
    p = propose_calibration(cands, PARAMS, CCFG)
    assert p["status"] == "ok", p
    assert p["changes"]["diff_threshold"]["to"] == 50.5
    assert p["rationale"]["n_confirmed"] == 3
    assert p["rationale"]["n_rejected"] == 2
    assert p["predicted_effect"]["removed"] == ["C0003", "C0006"]


# ---------------------------------------------------------------- C7
def test_c7_pure_function():
    cands = base_cands()
    params = copy.deepcopy(PARAMS)
    ccfg = copy.deepcopy(CCFG)
    snap = copy.deepcopy((cands, params, ccfg))
    p1 = propose_calibration(cands, params, ccfg)
    assert (cands, params, ccfg) == snap
    p2 = propose_calibration(cands, params, ccfg)
    assert p1 == p2


# ---------------------------------------------------------------- C8
def test_c8_rounding_boundaries():
    # A：p_rej_max=50.0, p_conf_min=50.6 → 理论 50.06 → floor 50.0；上限 floor_half(50.1)=50.0 → 可行，to=50.0
    cands_a = [
        cand("C0001", "confirmed", 50.6, 100, dtype="open"),
        cand("C0002", "rejected", 50.0, 40),
        cand("C0003", "rejected", 48.0, 40),
    ]
    pa = propose_calibration(cands_a, PARAMS, CCFG)
    assert pa["status"] == "ok", pa
    assert pa["changes"]["diff_threshold"]["to"] == 50.0
    assert pa["predicted_effect"]["removed"] == ["C0002", "C0003"]
    assert pa["predicted_effect"]["at_risk"] == []

    # B：p_rej_max=50.0, p_conf_min=50.3 → 上限 floor_half(49.8)=49.5 < p_rej_max → 阈值杠杆不可行；
    #    面积杠杆也不可行（面积 200 ≥ 100）→ no_safe_change
    cands_b = [
        cand("C0001", "confirmed", 50.3, 100, dtype="open"),
        cand("C0002", "rejected", 50.0, 200),
        cand("C0003", "rejected", 48.0, 200),
    ]
    pb = propose_calibration(cands_b, PARAMS, CCFG)
    assert pb["status"] == "no_safe_change", pb
    assert pb["changes"] == {}
