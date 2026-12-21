"""原分辨率铜区差异、边缘连通性复核及可选微点提示。"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

from .candidates import finish_candidates, measure_candidate
from .diff import illumination_correct


@dataclass
class CopperMaps:
    template: np.ndarray  # bool, True = copper
    aligned: np.ndarray
    distance: np.ndarray  # inside each template region, in pixels
    magnitude: np.ndarray
    toward_background: np.ndarray
    changed: np.ndarray


def copper_maps(template, aligned, valid, cfg):
    if cfg["use_illumination_correction"]:
        aligned = np.rint(illumination_correct(aligned, template, valid)).astype(np.uint8)
    delta = aligned.astype(np.int16) - template
    template_copper = template < cfg["copper_threshold"]
    aligned_copper = aligned < cfg["copper_threshold"]
    if cfg["copper_is_bright"]:
        template_copper = ~template_copper
        aligned_copper = ~aligned_copper
        delta = -delta
    magnitude = np.abs(delta).astype(np.uint8)
    changed = valid & (template_copper != aligned_copper) & (magnitude > cfg["diff_threshold"])
    # Only one of the two distances is nonzero at a given pixel.
    distance = cv2.distanceTransform(template_copper.astype(np.uint8), cv2.DIST_L2, 5)
    distance += cv2.distanceTransform((~template_copper).astype(np.uint8), cv2.DIST_L2, 5)
    return CopperMaps(template_copper, aligned_copper, distance, magnitude, delta > 0, changed)


def _components(pixels, valid, gap, min_area, max_area=None):
    """膨胀域仅决定分组，坐标和面积始终取自原始像素。"""
    ys, xs = np.nonzero(pixels)
    if not xs.size:
        return
    grouped = pixels.astype(np.uint8)
    if gap:
        kernel = np.ones((2 * gap + 1, 2 * gap + 1), np.uint8)
        grouped = cv2.dilate(grouped, kernel)
        grouped[~valid] = 0
    _, labels = cv2.connectedComponents(grouped, connectivity=8)
    ids = labels[ys, xs]
    order = np.argsort(ids, kind="stable")
    starts = np.r_[0, np.flatnonzero(np.diff(ids[order])) + 1]
    ends = np.r_[starts[1:], len(order)]
    sizes = ends - starts
    keep = sizes >= min_area
    if max_area is not None:
        keep &= sizes <= max_area
    for start, end in zip(starts[keep], ends[keep]):
        selected = order[start:end]
        yield ys[selected], xs[selected]


def _review_box(core, shape, cfg):
    x, y, r, b = core
    height, width = shape
    pad, side = cfg["context_padding_px"], cfg["min_review_side_px"]
    w = max(r - x + 2 * pad, side)
    h = max(b - y + 2 * pad, side)
    return (max(0, (x + r - w) // 2), max(0, (y + b - h) // 2),
            min(width, (x + r + w + 1) // 2), min(height, (y + b + h + 1) // 2))


def _overlaps_review(box, existing):
    """IoU > 0.2，避免降低边缘容差后重复报告原候选。"""
    x, y, r, b = box
    area = (r - x) * (b - y)
    for candidate in existing:
        l, t, u, v = candidate.bbox
        intersection = max(0, min(r, u) - max(x, l)) * max(0, min(b, v) - max(y, t))
        if 6 * intersection > area + (u - l) * (v - t):
            return True
    return False


def _connectivity_changed(maps, core, valid, missing):
    x, y, r, b = core
    crop = np.s_[max(0, y-12):b+12, max(0, x-12):r+12]
    before = maps.template[crop] & valid[crop]
    after = maps.aligned[crop] & valid[crop]
    anchors = before & after
    anchors[2:-2, 2:-2] = False
    if anchors.sum() < 4:
        return False
    source, dest = (before, after) if missing else (after, before)
    a = cv2.connectedComponents(source.astype(np.uint8), connectivity=8)[1][anchors]
    b = cv2.connectedComponents(dest.astype(np.uint8), connectivity=8)[1][anchors]
    pairs, counts = np.unique(np.column_stack((a, b)), axis=0, return_counts=True)
    # Each correspondence needs two anchors. A repeated source label means a split
    # (missing copper) or, when read in reverse, a merge (extra copper).
    supported = pairs[counts >= 2, 0]
    return np.unique(supported).size < supported.size


def _micro_pixels(maps, valid, cfg):
    mag = maps.magnitude
    median = cv2.medianBlur(mag, 7)
    deviation = cv2.medianBlur(cv2.absdiff(mag, median), 7)
    threshold = np.maximum(24, median.astype(np.float32) + 8.9 * deviation)
    return (valid & (maps.distance > cfg["edge_tolerance_px"] + 1)
            & (maps.template == maps.toward_background) & (mag >= threshold))


def build_topology_candidates(maps, valid, cfg, id_start):
    """Return candidate records and the union of accepted evidence for each polarity."""
    built = []
    missing_mask = np.zeros_like(valid)
    extra_mask = np.zeros_like(valid)
    polarities = ((True, "missing_copper", missing_mask), (False, "extra_copper", extra_mask))
    radius, gap, min_area = cfg["edge_tolerance_px"], cfg["merge_gap_px"], cfg["min_area_px"]
    branches = ["interior", "connectivity"]
    # An area calibration above four pixels must also suppress isolated hints.
    if cfg["micro_hints"] and min_area <= 4:
        branches.append("micro_hint")
    for branch in branches:
        micro = branch == "micro_hint"
        if micro:
            pixels = _micro_pixels(maps, valid, cfg)
            occupied = cv2.dilate((missing_mask | extra_mask).astype(np.uint8), np.ones((5, 5), np.uint8))
        else:
            tolerance = radius if branch == "interior" else radius - 1
            pixels = maps.changed & (maps.distance > tolerance)
        for missing, polarity, output in polarities:
            group = pixels & (maps.template == missing)
            components = _components(group, valid, 0 if micro else gap,
                                     1 if micro else min_area, 4 if micro else None)
            for ys, xs in components:
                strength = maps.magnitude[ys, xs]
                if micro and (occupied[ys, xs].any() or strength.max() < 48
                              or strength.max() <= cfg["diff_threshold"]):
                    continue
                core = int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1
                box = _review_box(core, valid.shape, cfg)
                if branch == "connectivity":
                    if _overlaps_review(box, built) or not _connectivity_changed(maps, core, valid, missing):
                        continue
                flags = () if branch == "interior" else (branch,)
                candidate = measure_candidate(xs, ys, strength, box, polarity, cfg, flags)
                candidate.core_bbox = core
                built.append(candidate)
                output[ys, xs] = True
                if len(built) > cfg["max_candidates"]:
                    missing_mask.fill(False)
                    extra_mask.fill(False)
                    return ([], [], True), missing_mask, extra_mask
    return finish_candidates(built, cfg["max_candidates"], id_start), missing_mask, extra_mask
