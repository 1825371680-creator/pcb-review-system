"""复核反馈校准提案（P1，架构书 7.6 节）。纯函数：不读写文件、不修改输入。"""

from __future__ import annotations

import copy
import math

from .config import DetectConfig, config_hash

DEFECT_TYPE_CN = {
    "open": "断路", "short": "短路", "mousebite": "鼠咬", "spur": "毛刺",
    "copper": "余铜", "pin_hole": "针孔", "other": "其他",
}


def _floor_half(x: float) -> float:
    return math.floor(x * 2.0 + 1e-9) / 2.0


def _fmt_ids(ids: list[str]) -> str:
    return "、".join(ids) if ids else "无"


def propose_calibration(candidates: list[dict], params: dict, calibration_cfg: dict) -> dict:
    """根据复核结论判断能否通过提高差异阈值 / 最小面积来消除误报。

    返回 dict 键：base_config_hash, round, status, message, changes, rationale, predicted_effect
    status ∈ {ok, partial, no_safe_change, insufficient_feedback}
    """
    cands = copy.deepcopy(candidates)
    p = copy.deepcopy(params)
    ccfg = dict(calibration_cfg)
    dcfg = p.get("detect", {})
    t_old = float(dcfg.get("diff_threshold", 40.0))
    a_old = int(dcfg.get("min_area_px", 12))

    try:
        base_hash = config_hash(DetectConfig.from_dict({"detect": p.get("detect"), "register": p.get("register")}))
    except ValueError:
        base_hash = ""

    active_algo = [c for c in cands if c.get("source") == "algorithm" and c.get("active") is True]
    round_val = active_algo[0].get("round") if active_algo else None
    # 只有与当前轮次相同的活跃算法候选参与统计（旧轮次候选不参与、也不会出现在 removed 中）
    round_algo = [c for c in active_algo if c.get("round") == round_val]
    participating = [c for c in round_algo
                     if (c.get("review") or {}).get("status") in ("confirmed", "rejected")]
    K = [c for c in participating if c["review"]["status"] == "confirmed"]
    R = [c for c in participating if c["review"]["status"] == "rejected"]
    n_pending = sum(1 for c in round_algo if (c.get("review") or {}).get("status") == "pending")

    min_conf = int(ccfg.get("min_confirmed", 1))
    min_rej = int(ccfg.get("min_rejected", 2))
    margin_frac = float(ccfg.get("margin_frac", 0.10))
    max_delta = float(ccfg.get("max_threshold_delta", 20.0))

    def _base(status: str, message: str, changes: dict, rationale: dict, effect: dict) -> dict:
        return {
            "base_config_hash": base_hash,
            "round": round_val,
            "status": status,
            "message": message,
            "changes": changes,
            "rationale": rationale,
            "predicted_effect": effect,
        }

    if len(K) < min_conf or len(R) < min_rej:
        msg = (f"反馈数量不足：至少需要 {min_conf} 个已确认、{min_rej} 个已驳回的算法候选，"
               f"当前已确认 {len(K)} 个、已驳回 {len(R)} 个、待复核 {n_pending} 个。")
        return _base("insufficient_feedback", msg, {},
                     {"n_confirmed": len(K), "n_rejected": len(R), "n_pending": n_pending}, {})

    p_conf_min = min(float(c["peak_abs_diff"]) for c in K)
    p_rej_max = max(float(c["peak_abs_diff"]) for c in R)
    confirmed_peaks = {c["id"]: round(float(c["peak_abs_diff"]), 4) for c in K}
    rejected_peaks = {c["id"]: round(float(c["peak_abs_diff"]), 4) for c in R}
    rationale_common = {
        "n_confirmed": len(K), "n_rejected": len(R), "n_pending": n_pending,
        "p_conf_min": round(p_conf_min, 4), "p_rej_max": round(p_rej_max, 4),
        "rejected_peaks": rejected_peaks, "confirmed_peaks": confirmed_peaks,
    }

    # ---------- 杠杆一：提高差异阈值 ----------
    lever1_feasible = False
    t_new = t_old
    partial = False
    if p_rej_max < p_conf_min:
        # 规则顺序：理论值 → 向下取整到 0.5 倍数 → 不超过 floor_half(p_conf_min - 0.5) 的上限
        theory = p_rej_max + margin_frac * (p_conf_min - p_rej_max)
        t_floor = _floor_half(theory)
        cap = _floor_half(p_conf_min - 0.5)
        t_candidate = min(t_floor, cap)
        # 可行条件：高于旧阈值（否则无变化）、不低于驳回样本最高峰值（严格大于阈值才会产生候选）、低于确认样本最低峰值
        if t_candidate > t_old + 1e-9 and t_candidate >= p_rej_max - 1e-9 and t_candidate < p_conf_min - 1e-9:
            lever1_feasible = True
            t_new = t_candidate
            if t_new - t_old > max_delta + 1e-9:
                t_new = _floor_half(t_old + max_delta)
                partial = True

    if lever1_feasible:
        removed = [c["id"] for c in round_algo if float(c["peak_abs_diff"]) <= t_new + 1e-9]
        kept_confirmed = [c["id"] for c in K if c["id"] not in removed]
        # 只有"已确认却被误伤"才算风险；已驳回候选被移除正是本次调整的目标
        at_risk = [c["id"] for c in K if c["id"] in removed]
        if at_risk:
            partial = True
        status = "partial" if partial else "ok"
        changes = {"diff_threshold": {"from": round(t_old, 4), "to": round(t_new, 4)}}
        rationale = {**rationale_common, "lever": "diff_threshold"}
        effect = {"removed": removed, "kept_confirmed": kept_confirmed, "at_risk": at_risk}
        msg = (f"可将差异阈值由 {t_old:g} 提高到 {t_new:g}：{len(R)} 个已驳回候选的峰值差异"
               f"（{_fmt_ids([f'{k}={v:g}' for k, v in rejected_peaks.items()])}）均低于 "
               f"{len(K)} 个已确认候选的最低峰值（{p_conf_min:g}）。")
        if partial:
            if at_risk:
                msg += f" 但受取整/约束影响，确认候选 {_fmt_ids(at_risk)} 可能被一并移除，请谨慎评估。"
            else:
                msg += (f" 受单次调整幅度上限（{max_delta:g}）限制，本次仅能上调到 {t_new:g}，"
                        f"预计消除 {len(removed)}/{len(R)} 个已驳回候选，其余需再次复核后校准。")
        return _base(status, msg, changes, rationale, effect)

    # ---------- 杠杆二：提高最小面积 ----------
    a_conf_min = min(int(c["area_px"]) for c in K)
    a_rej_max = max(int(c["area_px"]) for c in R)
    a_new = max(a_old + 1, a_rej_max + 1)
    if a_new <= a_conf_min and a_new < dcfg.get("max_area_px", 4000):
        removed = [c["id"] for c in round_algo if int(c["area_px"]) < a_new]
        kept_confirmed = [c["id"] for c in K if c["id"] not in removed]
        at_risk = [c["id"] for c in K if c["id"] in removed]
        status = "partial" if at_risk else "ok"
        changes = {"min_area_px": {"from": a_old, "to": a_new}}
        rationale = {**rationale_common, "lever": "min_area_px",
                     "a_conf_min": a_conf_min, "a_rej_max": a_rej_max}
        effect = {"removed": removed, "kept_confirmed": kept_confirmed, "at_risk": at_risk}
        msg = (f"已驳回候选的峰值差异不低于已确认候选，无法仅靠提高差异阈值分离；"
               f"但可将最小面积由 {a_old} 提高到 {a_new} 像素：{len(R)} 个已驳回候选的面积"
               f"（最大 {a_rej_max}）均小于 {len(K)} 个已确认候选的最小面积（{a_conf_min}）。")
        if at_risk:
            msg += f" 确认候选 {_fmt_ids(at_risk)} 可能被一并移除，请谨慎评估。"
        return _base(status, msg, changes, rationale, effect)

    # ---------- 无法安全调整 ----------
    msg = (f"无法安全调整：已驳回候选的峰值差异（最高 {p_rej_max:g}）不低于已确认候选的最低峰值（{p_conf_min:g}），"
           f"且已驳回候选的面积（最大 {a_rej_max}）不小于已确认候选的最小面积（{a_conf_min}），"
           f"无法用单一差异阈值或最小面积把它们分开。建议人工复核这些候选，或保留当前参数。")
    rationale = {**rationale_common, "lever": "none", "a_conf_min": a_conf_min, "a_rej_max": a_rej_max}
    return _base("no_safe_change", msg, {}, rationale,
                 {"removed": [], "kept_confirmed": [c["id"] for c in K], "at_risk": []})
