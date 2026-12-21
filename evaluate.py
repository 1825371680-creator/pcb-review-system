#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""DeepPCB 离线评测 CLI（成员 B）。

主评测、门控集、合成偏移集、配准消融、校准模拟都在这个入口里，检测统一
调用 ``pcbvision.detect_pair``，不在本文件中复制检测算法。

用法示例：

    python evaluate.py --split dev --out data/eval/dev_full.json \
        --gate-negatives --shift-set

运行环境里需安装 requirements.txt（numpy / opencv-python-headless / pytest）。
"""

from __future__ import annotations

import argparse
import copy
import csv
import json
import os
import platform
import statistics
import sys
import time
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402

from pcbdata import (  # noqa: E402
    DEFECT_TYPES,
    POLARITY_GROUP,
    DeepPCBError,
    GTBox,
    Pair,
    assign_splits,
    load_deeppcb,
    shift_image,
    split_source,
)
from pcbvision import DetectConfig, config_hash, detect_pair, load_image  # noqa: E402

TYPE_ORDER = ["open", "short", "mousebite", "spur", "copper", "pin_hole", "unknown"]
PER_IMAGE_COLUMNS = [
    "pair_id",
    "n_gt",
    "n_cand",
    "tp",
    "fp",
    "fn",
    "recall",
    "polarity_ok",
    "polarity_wrong",
    "polarity_mixed",
    "detect_ms",
    "status",
    "reason_code",
]


class EvaluationError(RuntimeError):
    """数据或参数问题，CLI 以退出码 2 报告。"""


# ---------------------------------------------------------------------------
# 匹配与指标（可独立单元测试）
# ---------------------------------------------------------------------------


def iou(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> float:
    """半开区间轴对齐矩形的 IoU；无交集返回 0.0。"""
    ax1, ay1, ax2, ay2 = (int(v) for v in a)
    bx1, by1, bx2, by2 = (int(v) for v in b)
    inter_w = max(0, min(ax2, bx2) - max(ax1, bx1))
    inter_h = max(0, min(ay2, by2) - max(ay1, by1))
    inter = inter_w * inter_h
    if inter <= 0:
        return 0.0
    area_a = max(0, ax2 - ax1) * max(0, ay2 - ay1)
    area_b = max(0, bx2 - bx1) * max(0, by2 - by1)
    union = area_a + area_b - inter
    return float(inter) / float(union) if union > 0 else 0.0


def match(
    cands: list[tuple[int, int, int, int]],
    gts: list[tuple[int, int, int, int]],
    tau: float,
) -> list[tuple[int, int]]:
    """一对一贪心匹配：按 (-IoU, cand_index, gt_index) 排序后贪心。"""
    pairs: list[tuple[float, int, int]] = []
    for ci, c in enumerate(cands):
        for gi, g in enumerate(gts):
            inter_w = max(0, min(c[2], g[2]) - max(c[0], g[0]))
            inter_h = max(0, min(c[3], g[3]) - max(c[1], g[1]))
            if inter_w * inter_h <= 0:
                continue
            value = iou(c, g)
            if value >= tau:
                pairs.append((value, ci, gi))
    pairs.sort(key=lambda item: (-item[0], item[1], item[2]))
    used_c: set[int] = set()
    used_g: set[int] = set()
    result: list[tuple[int, int]] = []
    for _value, ci, gi in pairs:
        if ci in used_c or gi in used_g:
            continue
        used_c.add(ci)
        used_g.add(gi)
        result.append((ci, gi))
    return result


def _n(value: Any) -> int:
    return int(value)


def compute_metrics(per_image: list[dict], tau: float) -> dict:
    """由每图记录汇总指标；``per_image`` 每条至少含 n_gt/n_cand/tp 等字段。"""
    n = len(per_image)
    total_gt = sum(_n(r["n_gt"]) for r in per_image)
    total_cand = sum(_n(r["n_cand"]) for r in per_image)
    tp = sum(_n(r["tp"]) for r in per_image)
    fp = total_cand - tp
    fn = total_gt - tp
    recall = (tp / total_gt) if total_gt else 0.0
    precision = (tp / total_cand) if total_cand else 0.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0

    type_gt: Counter[str] = Counter()
    type_tp: Counter[str] = Counter()
    for record in per_image:
        type_gt.update(record.get("gt_by_type", {}))
        type_tp.update(record.get("tp_by_type", {}))
    type_names = list(TYPE_ORDER)
    for name in sorted(set(type_gt) | set(type_tp)):
        if name not in type_names:
            type_names.append(name)
    recall_by_type = {}
    for name in type_names:
        gt_n = int(type_gt.get(name, 0))
        tp_n = int(type_tp.get(name, 0))
        recall_by_type[name] = {
            "gt": gt_n,
            "tp": tp_n,
            "recall": (tp_n / gt_n) if gt_n else 0.0,
        }
    if "unknown" not in type_gt:
        # 六类 + unknown（有则列）。unknown 无样本时不列出。
        recall_by_type.pop("unknown", None)

    polarity_correct = sum(_n(r.get("polarity_ok", 0)) for r in per_image)
    polarity_mixed = sum(_n(r.get("polarity_mixed", 0)) for r in per_image)
    polarity_wrong = tp - polarity_correct - polarity_mixed
    polarity_accuracy = (polarity_correct / tp) if tp else 0.0

    status_counts = {"ok": 0, "no_candidate": 0, "registration_failed": 0}
    fail_reasons: Counter[str] = Counter()
    for record in per_image:
        status = str(record.get("status", ""))
        if status in status_counts:
            status_counts[status] += 1
        if status == "registration_failed":
            reason = record.get("reason_code")
            fail_reasons[str(reason) if reason is not None else "UNKNOWN"] += 1

    detect_vals = [float(r.get("detect_ms", 0.0)) for r in per_image]
    reg_vals = [float(r.get("registration_ms", 0.0)) for r in per_image]
    wall_vals = [float(r.get("wall_ms", 0.0)) for r in per_image]
    detect_sum = sum(detect_vals)
    timing = {
        "detect_mean": (detect_sum / n) if n else 0.0,
        "detect_median": float(statistics.median(detect_vals)) if n else 0.0,
        "detect_p95": float(np.percentile(detect_vals, 95)) if n else 0.0,
        "registration_mean": (sum(reg_vals) / n) if n else 0.0,
        "wall_mean": (sum(wall_vals) / n) if n else 0.0,
    }
    images_per_second = (n / (detect_sum / 1000.0)) if detect_sum > 0 else 0.0

    return {
        "iou_threshold": float(tau),
        **({"core_centers_in_gt": sum(r["core_centers_in_gt"] for r in per_image)}
           if per_image and all("core_centers_in_gt" in r for r in per_image) else {}),
        "n_images": n,
        "n_gt": total_gt,
        "n_cand": total_cand,
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "recall": recall,
        "precision": precision,
        "f1": f1,
        "false_alarms_per_image": (fp / n) if n else 0.0,
        "recall_by_type": recall_by_type,
        "polarity_accuracy": polarity_accuracy,
        "polarity_correct": polarity_correct,
        "polarity_wrong": polarity_wrong,
        "polarity_mixed": polarity_mixed,
        "status_counts": status_counts,
        "registration_failed_reasons": dict(fail_reasons),
        "timing_ms": timing,
        "images_per_second": images_per_second,
    }


# ---------------------------------------------------------------------------
# 单图评测与主评测
# ---------------------------------------------------------------------------

_PER_IMAGE_KEYS = [
    "pair_id",
    "n_gt",
    "n_cand",
    "tp",
    "fp",
    "fn",
    "recall",
    "polarity_ok",
    "polarity_wrong",
    "polarity_mixed",
    "detect_ms",
    "status",
    "reason_code",
]


def _gt_bbox(box: GTBox) -> tuple[int, int, int, int]:
    return (int(box.x1), int(box.y1), int(box.x2), int(box.y2))


def _match_core_centers(candidates, gts):
    """不使用复核框尺寸，将落入标注的核心中心按中心间距离一对一分配。"""
    pairs = []
    for ci, candidate in enumerate(candidates):
        x, y, r, b = candidate.core_bbox
        cx, cy = (x + r) / 2, (y + b) / 2
        for gi, (l, t, u, v) in enumerate(gts):
            if l <= cx < u and t <= cy < v:
                distance = (cx - (l + u) / 2) ** 2 + (cy - (t + v) / 2) ** 2
                pairs.append((distance, ci, gi))
    taken, covered = set(), set()
    for _, ci, gi in sorted(pairs):
        if ci not in taken and gi not in covered:
            taken.add(ci)
            covered.add(gi)
    return len(covered)


def evaluate_detection(
    pair: Pair,
    result,
    tau: float,
    wall_ms: float = 0.0,
) -> dict:
    """对一次 DetectionResult 做匹配，返回一条内部每图记录。"""
    gts = [_gt_bbox(box) for box in pair.gt]
    cands = [tuple(int(v) for v in cand.bbox) for cand in result.candidates]
    matches = match(cands, gts, float(tau)) if result.candidates else []
    n_gt = len(gts)
    n_cand = len(cands)
    tp = len(matches)
    fp = n_cand - tp
    fn = n_gt - tp
    polarity_ok = 0
    polarity_mixed = 0
    tp_by_type: Counter[str] = Counter()
    for ci, gi in matches:
        cand = result.candidates[ci]
        box = pair.gt[gi]
        # 合约中 POLARITY_GROUP 的值是 missing/extra，而 Candidate.polarity
        # 的值是 missing_copper/extra_copper；方向归因准确率比较的是二者
        # 所表达的同一极性，因此在比较前做归一化（mixed/unknown 计错）。
        expected_group = POLARITY_GROUP.get(box.type_name, "unknown")
        expected_polarity = {
            "missing": "missing_copper",
            "extra": "extra_copper",
        }.get(expected_group, "unknown")
        if cand.polarity == expected_polarity:
            polarity_ok += 1
        elif cand.polarity == "mixed":
            polarity_mixed += 1
        tp_by_type[box.type_name] += 1
    gt_by_type = Counter(box.type_name for box in pair.gt)
    return {
        **({"core_centers_in_gt": _match_core_centers(result.candidates, gts)}
           if getattr(result, "params", {}).get("detect", {}).get("candidate_method") == "topology_v1" else {}),
        "pair_id": pair.pair_id,
        "n_gt": n_gt,
        "n_cand": n_cand,
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "recall": (tp / n_gt) if n_gt else 0.0,
        "polarity_ok": polarity_ok,
        "polarity_wrong": tp - polarity_ok - polarity_mixed,
        "polarity_mixed": polarity_mixed,
        "detect_ms": float(result.timing_ms.get("total", 0.0)),
        "registration_ms": float(result.timing_ms.get("registration", 0.0)),
        "wall_ms": float(wall_ms),
        "status": result.status,
        "reason_code": result.reason_code,
        "gt_by_type": dict(gt_by_type),
        "tp_by_type": dict(tp_by_type),
    }


def public_per_image(record: dict) -> dict:
    return {key: record.get(key) for key in _PER_IMAGE_KEYS}


def run_main_evaluation(
    pairs: list[Pair],
    cfg: DetectConfig,
    taus: Iterable[float],
    quiet: bool = False,
) -> tuple[dict[str, dict], list[dict], list[dict]]:
    """逐对检测并匹配；返回 (每个 tau 的指标, 主 tau 的公开 per_image, 主 tau 的内部记录)。"""
    tau_list = [float(t) for t in taus]
    if not tau_list:
        raise EvaluationError("至少需要一个 --iou 阈值")
    internal: dict[str, list[dict]] = {str(t): [] for t in tau_list}
    for idx, pair in enumerate(pairs):
        template = load_image(pair.template_path)
        test = load_image(pair.test_path)
        wall_start = time.perf_counter()
        result = detect_pair(template, test, cfg)
        wall_ms = (time.perf_counter() - wall_start) * 1000.0
        for tau in tau_list:
            internal[str(tau)].append(evaluate_detection(pair, result, tau, wall_ms))
        if not quiet and ((idx + 1) % 50 == 0 or idx + 1 == len(pairs)):
            print(f"  [主评测] {idx + 1}/{len(pairs)} 对已完成", flush=True)
    metrics = {
        key: compute_metrics(records, float(key)) for key, records in internal.items()
    }
    primary = str(tau_list[0])
    per_image = [public_per_image(r) for r in internal[primary]]
    return metrics, per_image, internal[primary]


# ---------------------------------------------------------------------------
# 附加评测
# ---------------------------------------------------------------------------


def gate_negatives(
    pairs: list[Pair],
    cfg: DetectConfig,
    *,
    n_mismatch: int = 100,
    n_shift80: int = 30,
    seed: int = 42,
    quiet: bool = False,
) -> dict:
    """错配图对 + 80 px 偏移的门控评测。"""
    ordered = sorted(pairs, key=lambda p: p.pair_id)
    rng = np.random.default_rng(seed)
    mismatch_pairs: list[tuple[int, int]] = []
    seen: set[tuple[int, int]] = set()
    attempts = 0
    while len(mismatch_pairs) < n_mismatch and len(ordered) >= 2 and attempts < 100000:
        attempts += 1
        i = int(rng.integers(0, len(ordered)))
        j = int(rng.integers(0, len(ordered)))
        if i == j:
            continue
        key = (i, j)
        if key in seen:
            continue
        seen.add(key)
        mismatch_pairs.append(key)
        if len(seen) >= len(ordered) * (len(ordered) - 1):
            break

    passed_counts: list[int] = []
    passed_ids: list[str] = []
    mismatch_passed = 0
    for i, j in mismatch_pairs:
        try:
            template = load_image(ordered[i].template_path)
            test = load_image(ordered[j].test_path)
            result = detect_pair(template, test, cfg)
        except Exception as exc:  # noqa: BLE001
            raise EvaluationError(
                f"门控集检测失败：{ordered[i].pair_id}+{ordered[j].pair_id}: {exc}"
            ) from exc
        if result.status != "registration_failed":
            mismatch_passed += 1
            passed_counts.append(len(result.candidates))
            passed_ids.append(f"{ordered[i].pair_id}+{ordered[j].pair_id}")
    if not quiet:
        print(
            f"  [门控] 错配对 {len(mismatch_pairs)}，漏放 {mismatch_passed}", flush=True
        )

    shift_pairs = ordered[: min(n_shift80, len(ordered))]
    shift80_passed = 0
    for pair in shift_pairs:
        template = load_image(pair.template_path)
        test = np.roll(load_image(pair.test_path), 80, axis=1)
        result = detect_pair(template, test, cfg)
        if result.status != "registration_failed":
            shift80_passed += 1
            passed_counts.append(len(result.candidates))
            passed_ids.append(pair.pair_id)
    total = len(mismatch_pairs) + len(shift_pairs)
    if not quiet:
        print(
            f"  [门控] 80px 偏移 {len(shift_pairs)}，漏放 {shift80_passed}", flush=True
        )
    return {
        "n_mismatch": len(mismatch_pairs),
        "n_shift80": len(shift_pairs),
        "gate_accuracy": ((total - mismatch_passed - shift80_passed) / total) if total else 0.0,
        "mismatch_passed": mismatch_passed,
        "shift80_passed": shift80_passed,
        "passed_candidate_counts": passed_counts,
        "passed_pair_ids": passed_ids,
    }


def clean_set_eval(pairs: list[Pair], cfg: DetectConfig) -> dict:
    """Reconstruct controls in the public pairs' stored coordinates, before detection."""
    counts = Counter()
    candidates = 0
    with_candidates = 0
    for pair in pairs:
        template = load_image(pair.template_path)
        test = load_image(pair.test_path).copy()
        for box in pair.gt:
            region = np.s_[box.y1:box.y2, box.x1:box.x2]
            test[region] = template[region]
        result = detect_pair(template, test, cfg)
        counts[result.status] += 1
        candidates += len(result.candidates)
        with_candidates += bool(result.candidates)
    passed = counts["ok"] + counts["no_candidate"]
    return {"n_images": len(pairs), "n_candidates": candidates, "images_with_candidates": with_candidates,
            "status_counts": dict(counts), "candidates_per_image": candidates / len(pairs) if pairs else None,
            "candidates_per_registered_image": candidates / passed if passed else None}


def shift_set_eval(
    pairs: list[Pair],
    cfg: DetectConfig,
    taus: Iterable[float],
    *,
    limit: int = 100,
    quiet: bool = False,
) -> dict:
    """从当前划分固定种子无放回抽样，平移后重跑，输出指标子集。"""
    tau_list = [float(t) for t in taus]
    pool = sorted(pairs, key=lambda p: p.pair_id)
    indices = np.random.default_rng(42).choice(len(pool), size=min(limit, len(pool)), replace=False)
    ordered = [pool[i] for i in indices]
    internal: dict[str, list[dict]] = {str(t): [] for t in tau_list}
    for idx, pair in enumerate(ordered):
        template = load_image(pair.template_path)
        test = load_image(pair.test_path)
        dx, dy = (2, -1) if idx % 2 == 0 else (3, 2)
        shifted = shift_image(test, dx, dy)
        wall_start = time.perf_counter()
        result = detect_pair(template, shifted, cfg)
        wall_ms = (time.perf_counter() - wall_start) * 1000.0
        for tau in tau_list:
            internal[str(tau)].append(evaluate_detection(pair, result, tau, wall_ms))
    subset: dict[str, dict] = {}
    for key, records in internal.items():
        metrics = compute_metrics(records, float(key))
        subset[key] = {
            "recall": metrics["recall"],
            "false_alarms_per_image": metrics["false_alarms_per_image"],
            "status_counts": metrics["status_counts"],
            "timing_ms": metrics["timing_ms"],
        }
    if not quiet:
        print(f"  [偏移集] {len(ordered)} 对已完成", flush=True)
    return {
        "n_images": len(ordered),
        "offsets": "(2,-1)/(3,2)",
        "metrics": subset,
    }


def _sim_candidates(result, gts: list[GTBox], tau: float, round_no: int) -> list[dict]:
    """把一次检测结果转成模拟复核后的 API 形态候选列表。"""
    cands = result.candidates
    cand_boxes = [tuple(int(v) for v in c.bbox) for c in cands]
    gt_boxes = [_gt_bbox(g) for g in gts]
    matches = match(cand_boxes, gt_boxes, float(tau)) if cands else []
    matched_cand: dict[int, int] = {ci: gi for ci, gi in matches}
    api: list[dict] = []
    for ci, cand in enumerate(cands):
        d = cand.to_dict()
        gi = matched_cand.get(ci)
        if gi is not None:
            type_name = gts[gi].type_name
            review = {
                "status": "confirmed",
                "defect_type": type_name if type_name in DEFECT_TYPES.values() else "other",
                "note": "",
                "reviewer": "GT-sim",
                "reviewed_at": None,
            }
        else:
            review = {
                "status": "rejected",
                "defect_type": None,
                "note": "",
                "reviewer": "GT-sim",
                "reviewed_at": None,
            }
        d.update(
            {
                "source": "algorithm",
                "round": int(round_no),
                "active": True,
                "review": review,
                "created_at": None,
                "updated_at": None,
            }
        )
        api.append(d)
    return api


def _max_candidate_seq(result) -> int:
    maximum = 0
    for cand in result.candidates:
        if isinstance(cand.id, str) and cand.id.startswith("C"):
            try:
                maximum = max(maximum, int(cand.id[1:]))
            except ValueError:
                pass
    return maximum


def _sim_per_image(result, pair: Pair, tau: float, wall_ms: float = 0.0) -> dict:
    return evaluate_detection(pair, result, tau, wall_ms)


def _aggregate_sim(records: list[dict]) -> dict:
    n_gt = sum(r["n_gt"] for r in records)
    n_cand = sum(r["n_cand"] for r in records)
    tp = sum(r["tp"] for r in records)
    fp = sum(r["fp"] for r in records)
    fn = sum(r["fn"] for r in records)
    n = len(records)
    return {
        "n_gt": n_gt,
        "n_cand": n_cand,
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "recall": (tp / n_gt) if n_gt else 0.0,
        "false_alarms_per_image": (fp / n) if n else 0.0,
    }


def calibration_sim(
    pairs: list[Pair],
    cfg: DetectConfig,
    primary_tau: float,
    *,
    quiet: bool = False,
) -> dict:
    """用 GT 模拟复核员，执行 propose_calibration → 重新检测，最多 3 轮。"""
    try:
        from pcbvision.calibrate import propose_calibration
    except Exception as exc:  # noqa: BLE001
        raise EvaluationError(
            "校准模拟需要成员 A 的 pcbvision.calibrate.propose_calibration"
        ) from exc

    status_keys = ["ok", "partial", "no_safe_change", "insufficient_feedback"]
    status_counts = {key: 0 for key in status_keys}
    first_records: list[dict] = []
    final_records: list[dict] = []
    rounds_list: list[int] = []
    improved = 0
    worsened = 0

    for idx, pair in enumerate(pairs):
        template = load_image(pair.template_path)
        test = load_image(pair.test_path)
        result = detect_pair(template, test, cfg)
        first = _sim_per_image(result, pair, primary_tau)
        first_records.append(first)
        current_result = result
        current_round = 1
        next_seq = _max_candidate_seq(result) + 1
        params = {
            "detect": copy.deepcopy(cfg.detect),
            "register": copy.deepcopy(cfg.register),
        }
        rounds = 0

        api = _sim_candidates(current_result, list(pair.gt), primary_tau, current_round)
        proposal = propose_calibration(api, params, cfg.calibration)
        status_counts[proposal.get("status", "insufficient_feedback")] = (
            status_counts.get(proposal.get("status", "insufficient_feedback"), 0) + 1
        )
        while proposal.get("status") in {"ok", "partial"} and rounds < 3:
            # 应用变更；检测参数只覆盖 detect 中的键。
            params = {
                "detect": copy.deepcopy(params["detect"]),
                "register": copy.deepcopy(params["register"]),
            }
            for key, change in (proposal.get("changes") or {}).items():
                params["detect"][key] = change["to"]
            new_cfg = DetectConfig.from_dict(
                {"detect": params["detect"], "register": params["register"],
                 "calibration": cfg.calibration, "limits": cfg.limits}
            )
            next_result = detect_pair(template, test, new_cfg, id_start=next_seq)
            if next_result.status == "registration_failed":
                break  # 与在线复筛一致，失败时保留上轮结果。
            current_result = next_result
            rounds += 1
            current_round += 1
            next_seq = max(next_seq, _max_candidate_seq(current_result) + 1)
            api = _sim_candidates(
                current_result, list(pair.gt), primary_tau, current_round
            )
            # 复核后若没有驳回候选则停止；否则继续请求提案。
            if not any(c["review"]["status"] == "rejected" for c in api):
                break
            proposal = propose_calibration(api, params, new_cfg.calibration)
            proposal_status = proposal.get("status", "insufficient_feedback")
            status_counts[proposal_status] = status_counts.get(proposal_status, 0) + 1

        final = _sim_per_image(current_result, pair, primary_tau)
        final_records.append(final)
        rounds_list.append(rounds)

        first_rec = first
        final_rec = final
        if (
            final_rec["recall"] > first_rec["recall"] + 1e-12
            or (
                abs(final_rec["recall"] - first_rec["recall"]) <= 1e-12
                and final_rec["fp"] < first_rec["fp"]
            )
        ):
            improved += 1
        elif (
            final_rec["recall"] < first_rec["recall"] - 1e-12
            or (
                abs(final_rec["recall"] - first_rec["recall"]) <= 1e-12
                and final_rec["fp"] > first_rec["fp"]
            )
        ):
            worsened += 1
        if not quiet and ((idx + 1) % 50 == 0 or idx + 1 == len(pairs)):
            print(f"  [校准模拟] {idx + 1}/{len(pairs)} 对已完成", flush=True)

    first_agg = _aggregate_sim(first_records)
    final_agg = _aggregate_sim(final_records)
    return {
        "n_images": len(pairs),
        "first": first_agg,
        "final": final_agg,
        "mean_rounds": (sum(rounds_list) / len(rounds_list)) if rounds_list else 0.0,
        "proposal_status_counts": status_counts,
        "improved_images": improved,
        "worsened_images": worsened,
        "recall_delta": final_agg["recall"] - first_agg["recall"],
        "false_alarms_per_image_delta": (
            final_agg["false_alarms_per_image"]
            - first_agg["false_alarms_per_image"]
        ),
    }


# ---------------------------------------------------------------------------
# 输出：JSON / Markdown / CSV
# ---------------------------------------------------------------------------


def _atomic_write_text(path: Path, text: str, encoding: str = "utf-8") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding=encoding, newline="")
    os.replace(tmp, path)


def write_per_image_csv(path: str | Path, per_image: list[dict]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh, lineterminator="\r\n")
        writer.writerow(PER_IMAGE_COLUMNS)
        for record in per_image:
            row = []
            for key in PER_IMAGE_COLUMNS:
                value = record.get(key)
                if value is None:
                    row.append("")
                else:
                    row.append(value)
            writer.writerow(row)
    os.replace(tmp, path)


def _fmt(value: Any, digits: int = 4) -> str:
    if isinstance(value, float):
        return f"{value:.{digits}f}"
    return str(value)


def _md_table(headers: list[str], rows: list[list[Any]]) -> list[str]:
    lines = ["| " + " | ".join(headers) + " |"]
    lines.append("| " + " | ".join("---" for _ in headers) + " |")
    for row in rows:
        lines.append("| " + " | ".join(_fmt(cell) for cell in row) + " |")
    return lines


def render_markdown(result: dict) -> str:
    """由结果 dict 生成 Markdown 报告。"""
    lines: list[str] = []
    split = result.get("split", "?")
    limit = result.get("limit")
    title_suffix = "非正式结果（limit=%s）" % limit if limit else "正式结果"
    lines.append(f"# DeepPCB 离线评测结果（split={split}，{title_suffix}）")
    lines.append("")
    lines.append(f"- 配置哈希：`{result.get('config_hash', '')}`")
    lines.append(f"- 划分来源：`{result.get('split_source', '')}`")
    if limit:
        lines.append(f"- **注意：本次使用 `--limit {limit}`，不是正式全量结果。**")
    lines.append(f"- 创建时间：`{result.get('created_at', '')}`")
    env = result.get("environment", {})
    lines.append(
        "- 环境：Python `{}`，OpenCV `{}`，NumPy `{}`，平台 `{}`".format(
            env.get("python", "?"),
            env.get("opencv", "?"),
            env.get("numpy", "?"),
            env.get("platform", "?"),
        )
    )
    lines.append(f"- 数据根目录（运行时）：`{result.get('dataset_root', '')}`")
    lines.append(f"- 命令：`{result.get('command', '')}`")
    lines.append("")

    metrics = result.get("metrics", {})
    lines.append("## 主结果")
    lines.append("")
    lines.append(
        "| τ | 图像数 | Recall | Precision | F1 | 误报每图 | 方向归因准确率 | 中位耗时(ms) | p95(ms) |"
    )
    lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|")
    for key, m in metrics.items():
        timing = m.get("timing_ms", {})
        lines.append(
            f"| {key} | {m.get('n_images', 0)} | {_fmt(m.get('recall', 0.0))} | "
            f"{_fmt(m.get('precision', 0.0))} | {_fmt(m.get('f1', 0.0))} | "
            f"{_fmt(m.get('false_alarms_per_image', 0.0))} | "
            f"{_fmt(m.get('polarity_accuracy', 0.0))} | "
            f"{_fmt(timing.get('detect_median', 0.0), 1)} | "
            f"{_fmt(timing.get('detect_p95', 0.0), 1)} |"
        )
    lines.append("")
    lines.append(
        "> 方向归因准确率的计算口径：匹配候选中 `candidate.polarity == POLARITY_GROUP[gt.type_name]` 的比例；`mixed`/`unknown` 不计为正确。"
    )
    lines.append("")

    primary = next(iter(metrics.values()), {})
    if "core_centers_in_gt" in primary:
        lines.append(f"按证据核心外接框的中心落入标注、一对一匹配，覆盖 "
                     f"{primary['core_centers_in_gt']}/{primary['n_gt']} 个标注。此指标独立于复核框尺寸。")
        lines.append("")
    lines.append("## 分类型召回")
    lines.append("")
    for key, m in metrics.items():
        lines.append(f"### τ={key}")
        lines.append("")
        rows = []
        for name, item in m.get("recall_by_type", {}).items():
            rows.append([name, item.get("gt", 0), item.get("tp", 0), _fmt(item.get("recall", 0.0))])
        lines.extend(_md_table(["类型", "GT", "TP", "Recall"], rows))
        lines.append("")

    lines.append("## 状态统计与配准失败原因")
    lines.append("")
    primary_key = next(iter(metrics))
    primary = metrics[primary_key]
    sc = primary.get("status_counts", {})
    lines.append(
        f"主 τ={primary_key}：`ok` {sc.get('ok', 0)}，`no_candidate` {sc.get('no_candidate', 0)}，"
        f"`registration_failed` {sc.get('registration_failed', 0)}。"
    )
    reasons = primary.get("registration_failed_reasons", {})
    if reasons:
        lines.append("")
        lines.extend(_md_table(["reason_code", "图像数"], [[k, v] for k, v in reasons.items()]))
    lines.append("")

    gate = result.get("gate")
    if gate:
        lines.append("## 门控集（负样本）")
        lines.append("")
        if "split" in gate:
            lines.append(f"负例取自 {gate['split']} 划分。")
            lines.append("")
        lines.append(
            f"- 错配 {gate.get('n_mismatch')} 对，漏放 {gate.get('mismatch_passed')}；"
            f"80px 偏移 {gate.get('n_shift80')} 对，漏放 {gate.get('shift80_passed')}；"
            f"门控正确率 {_fmt(gate.get('gate_accuracy', 0.0))}。"
        )
        if gate.get("passed_pair_ids"):
            lines.append(f"- 漏放样本：`{', '.join(gate['passed_pair_ids'])}`")
        lines.append("")

    clean = result.get("clean_set")
    if clean:
        lines.extend(["## 合成去缺陷对照", "",
                      f"在 {result['split']} 划分的原图上，以模板对应区域替换标注框内部后重新检测。"
                      "残余未标注差异、取景偏差和拼接边缘均可能产生候选。",
                      f"共 {clean['n_images']} 对，{clean['images_with_candidates']} 对产生了候选，"
                      f"共 {clean['n_candidates']} 个。每图 {_fmt(clean['candidates_per_image'])} 个，"
                      f"按通过门控的图对计为 {_fmt(clean['candidates_per_registered_image'])} 个。",
                      f"状态统计：{clean['status_counts']}。", ""])
    shift = result.get("shift_set")
    if shift:
        lines.append("## 合成偏移集")
        lines.append("")
        if "split" in shift:
            lines.append(f"原图取自 {shift['split']} 划分。")
            lines.append("")
        lines.append(f"- 图像数：{shift.get('n_images')}；偏移规则：`{shift.get('offsets')}`。")
        rows = []
        for key, m in shift.get("metrics", {}).items():
            timing = m.get("timing_ms", {})
            rows.append(
                [
                    key,
                    _fmt(m.get("recall", 0.0)),
                    _fmt(m.get("false_alarms_per_image", 0.0)),
                    json.dumps(m.get("status_counts", {}), ensure_ascii=False),
                    _fmt(timing.get("detect_median", 0.0), 1),
                    _fmt(timing.get("detect_p95", 0.0), 1),
                ]
            )
        lines.extend(
            _md_table(["τ", "Recall", "误报每图", "状态统计", "中位耗时(ms)", "p95(ms)"], rows)
        )
        lines.append("")

    sim = result.get("calibration_sim")
    if sim:
        lines.append("## 复核反馈校准模拟")
        lines.append("")
        first = sim.get("first", {})
        final = sim.get("final", {})
        lines.extend(
            _md_table(
                ["阶段", "TP", "FP", "FN", "Recall", "误报每图"],
                [
                    ["首次", first.get("tp"), first.get("fp"), first.get("fn"), _fmt(first.get("recall", 0.0)), _fmt(first.get("false_alarms_per_image", 0.0))],
                    ["校准后", final.get("tp"), final.get("fp"), final.get("fn"), _fmt(final.get("recall", 0.0)), _fmt(final.get("false_alarms_per_image", 0.0))],
                ],
            )
        )
        lines.append("")
        lines.append(f"- 图像数：{sim.get('n_images')}；平均复筛次数：{_fmt(sim.get('mean_rounds', 0.0))}。")
        lines.append(f"- 提案状态分布：`{json.dumps(sim.get('proposal_status_counts', {}), ensure_ascii=False)}`。")
        lines.append(f"- 变好图像：{sim.get('improved_images')}；变差图像：{sim.get('worsened_images')}。")
        lines.append(
            f"- Recall 变化：{_fmt(sim.get('recall_delta', 0.0))}；每图误报变化：{_fmt(sim.get('false_alarms_per_image_delta', 0.0))}。"
        )
        lines.append("")

    lines.append("---")
    lines.append("")
    lines.append("本结果由 evaluate.py 自动生成，未做人工修改。")
    lines.append("")
    return "\n".join(lines)


def environment_info() -> dict:
    import cv2

    return {
        "python": platform.python_version(),
        "opencv": cv2.__version__,
        "opencv_threads": cv2.getNumThreads(),
        "numpy": np.__version__,
        "platform": platform.platform(),
    }


def write_outputs(result: dict, out_path: str | Path) -> tuple[Path, Path, Path]:
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    json_path = out
    md_path = out.with_suffix(".md")
    csv_path = out.with_suffix(".per_image.csv")
    _atomic_write_text(
        json_path,
        json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False),
        encoding="utf-8",
    )
    _atomic_write_text(md_path, render_markdown(result), encoding="utf-8")
    write_per_image_csv(csv_path, result.get("per_image", []))
    return json_path, md_path, csv_path


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def resolve_dataset_root(value: str | None) -> Path:
    if value:
        return Path(value)
    env = os.environ.get("DEEPPCB_ROOT")
    if env:
        return Path(env)
    raise EvaluationError(
        "未指定 DeepPCB 根目录：请使用 --deeppcb-root <路径> 或设置环境变量 DEEPPCB_ROOT"
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="DeepPCB 离线评测")
    parser.add_argument("--deeppcb-root", default=None, help="DeepPCB 根目录（或 DEEPPCB_ROOT）")
    parser.add_argument("--split", required=True, choices=["dev", "test"], help="评测划分")
    parser.add_argument("--out", required=True, help="输出 JSON 路径")
    parser.add_argument("--config", default="config/default.toml", help="算法配置 TOML")
    parser.add_argument("--no-register", action="store_true", help="在内存中关闭配准（消融）")
    parser.add_argument("--limit", type=int, default=None, help="只取前 N 对（冒烟测试）")
    parser.add_argument("--iou", nargs="+", type=float, default=[0.5, 0.33], help="IoU 阈值列表")
    parser.add_argument("--gate-negatives", action="store_true", help="运行门控负样本")
    parser.add_argument("--shift-set", action="store_true", help="运行合成偏移集")
    parser.add_argument("--clean-set", action="store_true", help="当前划分的 GT 框内替换为模板，统计重建图的候选数")
    parser.add_argument("--calibration-sim", action="store_true", help="运行校准模拟（仅 dev）")
    parser.add_argument("--quiet", action="store_true", help="减少进度输出")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        root = resolve_dataset_root(args.deeppcb_root)
        if not root.exists() or not root.is_dir():
            raise EvaluationError(f"数据集根目录不存在或不是目录：{root}")
        if args.limit is not None and args.limit <= 0:
            raise EvaluationError("--limit 必须为正整数")
        taus = [float(t) for t in args.iou]
        if any(not (0.0 < t <= 1.0) for t in taus):
            raise EvaluationError("--iou 阈值必须在 (0, 1] 内")
        cfg_path = Path(args.config)
        if not cfg_path.is_file():
            raise EvaluationError(f"配置文件不存在：{cfg_path}")
        cfg = DetectConfig.from_toml(cfg_path)
        if args.no_register:
            cfg.register["enabled"] = False

        pairs_all = assign_splits(load_deeppcb(root), root)
        pairs = [p for p in pairs_all if p.split == args.split]
        if args.limit:
            pairs = pairs[: args.limit]
        if not pairs:
            raise EvaluationError(f"划分 {args.split} 中没有可评测的图对")
        if args.split != "dev" and args.calibration_sim:
            print("警告：--calibration-sim 仅允许在 dev 上运行，本次跳过。", file=sys.stderr)
            args.calibration_sim = False

        if not args.quiet:
            print(
                f"评测 split={args.split}，共 {len(pairs)} 对，"
                f"config_hash={config_hash(cfg)}",
                flush=True,
            )

        metrics, per_image, _ = run_main_evaluation(pairs, cfg, taus, quiet=args.quiet)
        result: dict[str, Any] = {
            "schema_version": "1.0",
            "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "split": args.split,
            "split_source": split_source(),
            "limit": args.limit,
            "dataset_root": str(root),
            "command": " ".join([Path(sys.executable).name] + sys.argv),
            "environment": environment_info(),
            "config_hash": config_hash(cfg),
            "params": {
                "detect": copy.deepcopy(cfg.detect),
                "register": copy.deepcopy(cfg.register),
            },
            "metrics": metrics,
            "per_image": per_image,
        }

        if args.gate_negatives:
            result["gate"] = {"split": args.split, **gate_negatives(pairs, cfg, quiet=args.quiet)}
        if args.shift_set:
            result["shift_set"] = {"split": args.split, **shift_set_eval(pairs, cfg, taus, quiet=args.quiet)}
        if args.clean_set:
            result["clean_set"] = {"split": args.split, **clean_set_eval(pairs, cfg)}
        if args.calibration_sim:
            result["calibration_sim"] = calibration_sim(
                pairs, cfg, taus[0], quiet=args.quiet
            )

        json_path, md_path, csv_path = write_outputs(result, args.out)
        if not args.quiet:
            print(f"已写入：{json_path}")
            print(f"已写入：{md_path}")
            print(f"已写入：{csv_path}")
        return 0
    except (EvaluationError, DeepPCBError, OSError, ValueError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
