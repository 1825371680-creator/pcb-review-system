"""候选生成：闭运算 → 膨胀合并 → 连通域 → 特征 → 评分 → 排序编号（架构书 7.5 节）。"""

from __future__ import annotations

import math

import cv2
import numpy as np

from .types import Candidate


def _clip01(x: float) -> float:
    return min(1.0, max(0.0, float(x)))


def _elongation(xs: np.ndarray, ys: np.ndarray) -> float:
    dx = xs.astype(np.float64) - xs.mean()
    dy = ys.astype(np.float64) - ys.mean()
    mu20 = float((dx * dx).mean())
    mu02 = float((dy * dy).mean())
    mu11 = float((dx * dy).mean())
    lam = math.sqrt(4.0 * mu11 * mu11 + (mu20 - mu02) ** 2)
    major = (mu20 + mu02 + lam) / 2.0
    minor = (mu20 + mu02 - lam) / 2.0
    e = math.sqrt(major / max(minor, 1e-6))
    return min(99.0, max(1.0, e))


def measure_candidate(xs, ys, magnitudes, bbox, polarity, dcfg, flags=()) -> Candidate:
    """Measure only the supplied pixels; bbox is the (possibly padded) review region."""
    x1, y1, x2, y2 = bbox
    area = int(xs.size)
    mean_abs = float(magnitudes.mean())
    peak_abs = float(magnitudes.max())
    wa, wm, wp = dcfg["score_weights"]
    score = (wa * _clip01(area / (4.0 * dcfg["min_area_px"]))
             + wm * _clip01(mean_abs / 128.0)
             + wp * _clip01(peak_abs / 255.0))
    flags = list(flags)
    if area >= dcfg["max_area_px"]:
        flags.append("large_region")
    return Candidate(id="", bbox=bbox, polarity=polarity, score=round(score, 4), area_px=area,
                     mean_abs_diff=round(mean_abs, 4), peak_abs_diff=round(peak_abs, 4),
                     elongation=round(_elongation(xs, ys), 4),
                     fill_ratio=round(area / ((x2 - x1) * (y2 - y1)), 4), flags=flags)


def finish_candidates(built: list[Candidate], limit: int, id_start: int):
    large_count = sum("large_region" in c.flags for c in built)
    warnings = [f"LARGE_REGION_SUPPRESSED:{large_count}"] if large_count else []
    if len(built) > limit:
        return [], warnings, True
    built.sort(key=lambda c: (-c.score, c.bbox[1], c.bbox[0], -c.area_px))
    for i, candidate in enumerate(built, start=id_start):
        candidate.id = f"C{i:04d}"
    return built, warnings, False


def build_candidates(raw: np.ndarray, mask_missing: np.ndarray, mask_extra: np.ndarray,
                     mag: np.ndarray, valid_mask: np.ndarray, dcfg: dict,
                     id_start: int = 1) -> tuple[list[Candidate], list[str], bool]:
    """返回 (candidates, warnings, too_many)。too_many=True 时候选列表为空。"""
    warnings: list[str] = []

    # 1) 闭运算（不做开运算）
    ck = int(dcfg["close_ksize"])
    work = raw
    if ck >= 3:
        kernel = np.ones((ck, ck), np.uint8)
        closed = cv2.morphologyEx(raw.astype(np.uint8), cv2.MORPH_CLOSE, kernel) > 0
        work = closed & valid_mask & raw  # 闭运算只连接已有差异像素，不新增
        # 说明：先闭运算得到连接后的掩膜，再与原始 raw 求与，保证"候选面积/特征只统计真实超过阈值的像素"。
        # 为避免闭运算桥接的像素被丢弃导致同一连通域断裂，膨胀合并阶段使用 closed 做连通性判断。
    merged_src = work
    if ck >= 3:
        merged_src = closed & valid_mask

    # 2) 膨胀合并分组
    g = int(dcfg["merge_gap_px"])
    if g > 0:
        dk = np.ones((2 * g + 1, 2 * g + 1), np.uint8)
        merged = cv2.dilate(merged_src.astype(np.uint8), dk)
    else:
        merged = merged_src.astype(np.uint8)
    n_labels, labels, _stats, _centroids = cv2.connectedComponentsWithStats(merged, connectivity=8)

    # 只保留"原始差异像素"（raw 或闭运算桥接像素），用于面积统计
    pix_mask = merged_src
    flat_idx = np.flatnonzero(pix_mask)
    if flat_idx.size == 0 or n_labels <= 1:
        return [], warnings, False
    lab = labels.ravel()[flat_idx]
    order = np.argsort(lab, kind="stable")
    flat_sorted = flat_idx[order]
    lab_sorted = lab[order]
    boundaries = np.flatnonzero(np.diff(lab_sorted)) + 1
    starts = np.concatenate(([0], boundaries))
    ends = np.concatenate((boundaries, [flat_sorted.size]))

    missing_flat = mask_missing.ravel()
    extra_flat = mask_extra.ravel()
    mag_flat = mag.ravel()
    W = raw.shape[1]

    min_area = int(dcfg["min_area_px"])
    mixed_ratio = float(dcfg["polarity_mixed_ratio"])

    built: list[Candidate] = []
    for s, e in zip(starts, ends):
        idx = flat_sorted[s:e]
        area = int(idx.size)
        if area < min_area:
            continue
        ys = idx // W
        xs = idx % W
        x1 = int(xs.min())
        x2 = int(xs.max()) + 1
        y1 = int(ys.min())
        y2 = int(ys.max()) + 1

        n_miss = int(missing_flat[idx].sum())
        n_ext = int(extra_flat[idx].sum())
        total_pol = n_miss + n_ext
        if total_pol > 0 and min(n_miss, n_ext) / total_pol >= mixed_ratio:
            polarity = "mixed"
        elif n_ext > n_miss:
            polarity = "extra_copper"
        else:
            polarity = "missing_copper"

        built.append(measure_candidate(xs, ys, mag_flat[idx], (x1, y1, x2, y2), polarity, dcfg))

    return finish_candidates(built, dcfg["max_candidates"], id_start)
