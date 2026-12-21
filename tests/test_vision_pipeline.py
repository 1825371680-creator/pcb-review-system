"""历史配置的端到端回归：旧任务复筛应保留原有紧框、极性合并和排序。"""

from __future__ import annotations

import copy
import json

import numpy as np
import pytest

from pcbvision import ImageValidationError, detect_pair
from vision_fixtures import (
    box_iou,
    erase_rect,
    find_blank_region,
    make_board,
    make_board_with_target,
    make_config as make_test_config,
    paint_rect,
    rotate_image,
    shift_image,
)

DEFAULT_KEYS = {
    "status", "reason_code", "image_size", "registration", "candidates", "params",
    "config_hash", "timing_ms", "warnings",
}


def make_config(**overrides):
    return make_test_config(detect__candidate_method="legacy", **overrides)


def _strip_timing(d: dict) -> dict:
    d = copy.deepcopy(d)
    d.pop("timing_ms", None)
    return d


# ---------------------------------------------------------------- T1
def test_t01_identical_images_no_candidate():
    img = make_board(seed=0)
    res = detect_pair(img, img.copy(), make_config())
    assert res.status == "no_candidate"
    assert res.reason_code is None
    assert res.candidates == []
    r = res.registration
    assert r.method == "identity"
    assert r.transform_type == "identity"
    assert r.matrix == [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]]
    assert r.score > 0.95
    h, w = img.shape
    margin = make_config().detect["border_margin_px"]
    assert r.overlap_ratio == pytest.approx((h - 2 * margin) * (w - 2 * margin) / (h * w))
    assert not res.diff_missing.any()
    assert not res.diff_extra.any()


# ---------------------------------------------------------------- T2
def test_t02_missing_copper_detected():
    img, target = make_board_with_target(seed=1)
    defect = erase_rect(img, target)
    res = detect_pair(img, defect, make_config())
    assert res.status == "ok"
    assert len(res.candidates) == 1
    c = res.candidates[0]
    assert c.polarity == "missing_copper"
    assert box_iou(c.bbox, target) >= 0.6
    cx, cy = (target[0] + target[2]) // 2, (target[1] + target[3]) // 2
    assert res.diff_missing[cy, cx]
    assert not res.diff_extra.any()
    assert res.registration.method == "identity"


# ---------------------------------------------------------------- T3
def test_t03_extra_copper_detected():
    img = make_board(seed=2)
    region = find_blank_region(img, 8, 12)
    assert region is not None
    defect = paint_rect(img, region)
    res = detect_pair(img, defect, make_config())
    assert res.status == "ok"
    assert len(res.candidates) == 1
    c = res.candidates[0]
    assert c.polarity == "extra_copper"
    assert box_iou(c.bbox, region) >= 0.6
    cx, cy = (region[0] + region[2]) // 2, (region[1] + region[3]) // 2
    assert res.diff_extra[cy, cx]
    assert not res.diff_missing.any()


# ---------------------------------------------------------------- T4
def test_t04_integer_translation_recovered():
    img, target = make_board_with_target(seed=3)
    defect = erase_rect(img, target)
    shifted = shift_image(defect, 3, -2)   # 内容右移 3、上移 2
    # 模板点 (x, y) 对应待检点 (x+3, y-2)，故 M: p_template = p_test + (-3, +2)
    res = detect_pair(img, shifted, make_config())
    assert res.status == "ok"
    r = res.registration
    assert r.transform_type == "translation"
    assert r.method == "phase_translation"
    assert abs(r.matrix[0][2] - (-3.0)) <= 0.5, r.matrix
    assert abs(r.matrix[1][2] - 2.0) <= 0.5, r.matrix
    assert abs(r.matrix[0][0] - 1.0) < 1e-6 and abs(r.matrix[1][1] - 1.0) < 1e-6
    assert r.score > 0.8
    best = max(box_iou(c.bbox, target) for c in res.candidates)
    assert best >= 0.5, [c.bbox for c in res.candidates]
    assert any(c.polarity == "missing_copper" for c in res.candidates)


# ---------------------------------------------------------------- T5
def test_t05_subpixel_and_small_rotation_uses_ecc():
    img, target = make_board_with_target(seed=4)
    defect = erase_rect(img, target)
    moved = rotate_image(defect, 0.6)
    moved = shift_image(moved, 2.5, -1.5)
    # 0.6° 旋转后平移方案的分数通常低于 0.95，会触发 ECC；若本机实测未触发，
    # 调高 ecc_trigger_score 强制走 ECC 路径，确保测试覆盖 ECC 采纳逻辑。
    cfg = make_config(register__ecc_trigger_score=0.999)
    res = detect_pair(img, moved, cfg)
    assert res.status == "ok", (res.status, res.reason_code, res.registration)
    r = res.registration
    assert r.transform_type in ("euclidean", "affine"), r
    assert r.method in ("ecc_euclidean", "ecc_affine")
    assert r.score > 0.8
    best = max(box_iou(c.bbox, target) for c in res.candidates)
    assert best >= 0.4, [c.bbox for c in res.candidates]
    assert any(c.polarity == "missing_copper" for c in res.candidates)


# ---------------------------------------------------------------- T6
def test_t06_unrelated_images_gated():
    a = make_board(seed=10)
    b = make_board(seed=20)
    res = detect_pair(a, b, make_config())
    assert res.status == "registration_failed"
    assert res.reason_code in ("LOW_SCORE", "LOW_OVERLAP", "LOW_SHIFT_OVERFLOW")
    assert res.candidates == []
    assert np.array_equal(res.aligned_test, b)
    assert not res.diff_missing.any() and not res.diff_extra.any()


def test_t06b_unrelated_with_noise_image_gated():
    a = make_board(seed=11)
    rng = np.random.default_rng(123)
    noise = rng.integers(0, 256, size=a.shape, dtype=np.uint8)
    res = detect_pair(a, noise, make_config())
    assert res.status == "registration_failed"
    assert res.candidates == []


# ---------------------------------------------------------------- T7
def test_t07_large_shift_overflow():
    img = make_board(seed=5)
    shifted = shift_image(img, 40, 0)
    res = detect_pair(img, shifted, make_config())
    assert res.status == "registration_failed"
    assert res.reason_code == "LOW_SHIFT_OVERFLOW"
    assert res.candidates == []


# ---------------------------------------------------------------- T8
def test_t08_input_validation():
    img = make_board(seed=0, size=128)

    with pytest.raises(ImageValidationError) as ei:
        detect_pair(img, np.zeros((128, 120), dtype=np.uint8), make_config())
    assert ei.value.code == "SIZE_MISMATCH"
    assert ei.value.details["template"] == {"width": 128, "height": 128}
    assert ei.value.details["test"] == {"width": 120, "height": 128}

    with pytest.raises(ImageValidationError) as ei:
        detect_pair(img.astype(np.float32), img, make_config())
    assert ei.value.code == "INVALID_INPUT"

    with pytest.raises(ImageValidationError) as ei:
        detect_pair(np.stack([img, img], axis=-1), img, make_config())
    assert ei.value.code == "INVALID_INPUT"

    with pytest.raises(ImageValidationError) as ei:
        detect_pair(np.zeros((20, 20), dtype=np.uint8), np.zeros((20, 20), dtype=np.uint8), make_config())
    assert ei.value.code == "IMAGE_TOO_SMALL"

    with pytest.raises(ImageValidationError) as ei:
        detect_pair(b"not an array", img, make_config())
    assert ei.value.code == "INVALID_INPUT"


def test_t08b_inputs_not_modified():
    img, target = make_board_with_target(seed=6)
    defect = erase_rect(img, target)
    a, b = img.copy(), defect.copy()
    detect_pair(img, defect, make_config())
    assert np.array_equal(img, a)
    assert np.array_equal(defect, b)


# ---------------------------------------------------------------- T9
def test_t09_small_speckle_filtered_by_min_area():
    img = make_board(seed=7)
    region = find_blank_region(img, 2, 2)
    assert region is not None
    # 对比度 85（120-35）：平滑后中心 4 像素约 48 > 40，邻域约 27 < 40，差异面积 4 < min_area 12
    defect = paint_rect(img, region, value=120)
    res = detect_pair(img, defect, make_config())
    assert res.status == "no_candidate", res.candidates


# ---------------------------------------------------------------- T10
def test_t10_nearby_defects_merged():
    img = make_board(seed=8)
    region = find_blank_region(img, 13, 8)
    assert region is not None
    x0, y0 = region[0], region[1]
    b1 = (x0, y0, x0 + 6, y0 + 8)
    b2 = (x0 + 7, y0, x0 + 13, y0 + 8)   # 间隙 1 px ≤ merge_gap 2
    defect = paint_rect(paint_rect(img, b1), b2)
    res = detect_pair(img, defect, make_config())
    assert res.status == "ok"
    assert len(res.candidates) == 1, res.candidates
    c = res.candidates[0]
    assert c.bbox[0] <= x0 + 1 and c.bbox[2] >= x0 + 12
    assert c.bbox[1] <= y0 + 1 and c.bbox[3] >= y0 + 7


# ---------------------------------------------------------------- T11
def test_t11_pin_hole_in_copper_pad():
    img = make_board(seed=9)
    region = find_blank_region(img, 44, 44)
    assert region is not None
    pad = paint_rect(img, region)
    cx, cy = region[0] + 22, region[1] + 22
    hole = (cx - 2, cy - 2, cx + 2, cy + 2)   # 4×4
    defect = erase_rect(pad, hole)
    # 模板是"完整铜焊盘"，待检图是"焊盘中心有针孔"
    res = detect_pair(pad, defect, make_config())
    assert res.status == "ok"
    assert len(res.candidates) == 1, res.candidates
    c = res.candidates[0]
    assert c.polarity == "missing_copper"
    # 4×4 针孔经 3×3 平滑后边界外扩约 1 px，面积约 36（实测为准，限定在合理范围）
    assert 12 <= c.area_px <= 64, c.area_px
    assert box_iou(c.bbox, hole) >= 0.4


# ---------------------------------------------------------------- T12
def test_t12_mixed_polarity():
    img = make_board(seed=12)
    region = find_blank_region(img, 20, 14)
    assert region is not None
    x0, y0, _x1, y1 = region
    # 模板：12×14 完整铜块；待检：右侧中间被挖掉 6×6，同时在紧邻处多出一块 6×6 铜瘤
    # → 同一连通域内 缺铜 36 px + 多铜 36 px，少数方占比 ≈ 0.5 ≥ 0.20
    block = paint_rect(img, (x0, y0, x0 + 12, y1))
    defect = erase_rect(block, (x0 + 6, y0 + 4, x0 + 12, y0 + 10))
    defect = paint_rect(defect, (x0 + 12, y0 + 4, x0 + 18, y0 + 10))
    res = detect_pair(block, defect, make_config())
    assert res.status == "ok"
    assert len(res.candidates) == 1, res.candidates
    assert res.candidates[0].polarity == "mixed"


# ---------------------------------------------------------------- T13
def test_t13_determinism_and_id_start():
    img, target = make_board_with_target(seed=13)
    defect = erase_rect(img, target)
    cfg = make_config()
    r1 = detect_pair(img, defect, cfg)
    r2 = detect_pair(img, defect, cfg)
    assert _strip_timing(r1.to_dict()) == _strip_timing(r2.to_dict())
    assert r1.candidates[0].id == "C0001"
    r3 = detect_pair(img, defect, cfg, id_start=5)
    assert r3.candidates[0].id == "C0005"
    # id_start 仅限关键字参数
    with pytest.raises(TypeError):
        detect_pair(img, defect, cfg, 5)  # type: ignore[misc]
    # id_start 不参与 config_hash
    assert r3.config_hash == r1.config_hash


# ---------------------------------------------------------------- T14
def test_t14_performance_and_structure():
    img, target = make_board_with_target(seed=14)
    defect = erase_rect(img, target)
    placed = [target]
    for _ in range(2):
        region = find_blank_region(defect, 6, 10, forbidden=placed)
        assert region is not None
        defect = paint_rect(defect, region)
        placed.append(region)
    cfg = make_config()
    res = detect_pair(img, defect, cfg)
    d = res.to_dict()
    assert set(d.keys()) == DEFAULT_KEYS
    assert res.status == "ok" and len(res.candidates) >= 3
    assert d["params"] == {"detect": cfg.detect, "register": cfg.register}
    assert len(d["config_hash"]) == 16
    assert d["image_size"] == {"width": 640, "height": 640}
    assert set(d["registration"].keys()) == {"performed", "method", "transform_type", "matrix", "score", "overlap_ratio"}
    assert set(d["candidates"][0].keys()) == {
        "id", "bbox", "polarity", "score", "area_px", "mean_abs_diff",
        "peak_abs_diff", "elongation", "fill_ratio", "flags",
    }
    assert set(d["timing_ms"].keys()) == {"total", "registration", "diff", "postprocess"}
    # 可被标准 json 序列化（无 numpy 标量）
    json.dumps(d, ensure_ascii=False)
    # 性能软断言（640×640；参考机较慢时可在交付说明中注明后放宽）
    assert d["timing_ms"]["total"] < 500.0, d["timing_ms"]


# ---------------------------------------------------------------- T15
def test_t15_too_many_candidates_gate():
    img = make_board(seed=15)
    defect = img
    placed: list[tuple[int, int, int, int]] = []
    for _ in range(6):
        region = find_blank_region(defect, 6, 6, forbidden=placed)
        assert region is not None
        defect = paint_rect(defect, region)
        placed.append(region)
    assert len(placed) == 6
    res = detect_pair(img, defect, make_config(detect__max_candidates=5))
    assert res.status == "registration_failed"
    assert res.reason_code == "TOO_MANY_CANDIDATES"
    assert res.candidates == []


# ---------------------------------------------------------------- T16
def test_t16_sorting_and_numbering():
    img = make_board(seed=16)
    defect = img
    placed: list[tuple[int, int, int, int]] = []
    specs = [(4, 4, None), (8, 8, None), (8, 8, 90)]   # 第三处对比度低 → 分数最低
    for (w, h, val) in specs:
        region = find_blank_region(defect, w, h, forbidden=placed)
        assert region is not None
        defect = paint_rect(defect, region, value=val)
        placed.append(region)
    res = detect_pair(img, defect, make_config())
    assert res.status == "ok"
    assert len(res.candidates) == 3, [(c.bbox, c.score) for c in res.candidates]
    assert [c.id for c in res.candidates] == ["C0001", "C0002", "C0003"]
    scores = [c.score for c in res.candidates]
    assert scores == sorted(scores, reverse=True)
    assert scores[0] > scores[2]


# ---------------------------------------------------------------- T17
def test_t17_register_disabled():
    img, target = make_board_with_target(seed=17)
    defect = erase_rect(img, target)
    shifted = shift_image(defect, 3, -2)
    cfg = make_config(register__enabled=False)
    res = detect_pair(img, shifted, cfg)
    r = res.registration
    assert r.method == "disabled"
    assert r.performed is False
    assert r.transform_type == "identity"
    assert r.matrix == [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]]
    assert r.score == 0.0
    h, w = img.shape
    margin = make_config().detect["border_margin_px"]
    assert r.overlap_ratio == pytest.approx((h - 2 * margin) * (w - 2 * margin) / (h * w))
    assert np.array_equal(res.aligned_test, shifted)
    # 未配准 → 缺陷随图像整体偏移了 (3, -2)，在偏移位置找不到一个像样的"缺铜"候选
    # （未配准的图在铜线边缘会产生大量条带伪候选，真正的缺陷淹没其中）
    shifted_target = (target[0] + 3, target[1] - 2, target[2] + 3, target[3] - 2)
    assert not any(c.polarity == "missing_copper" and box_iou(c.bbox, shifted_target) >= 0.8
                   for c in res.candidates), [c.bbox for c in res.candidates]
    # 对照组：开启配准后平移被自动纠正，缺陷在原位被干净地检出
    res_on = detect_pair(img, shifted, make_config())
    assert res_on.status == "ok"
    assert any(c.polarity == "missing_copper" and box_iou(c.bbox, target) >= 0.8
               for c in res_on.candidates), [c.bbox for c in res_on.candidates]


# ---------------------------------------------------------------- T20
def test_t20_large_region_flag_and_warning():
    img, target = make_board_with_target(seed=18)
    defect = erase_rect(img, target)
    res = detect_pair(img, defect, make_config(detect__max_area_px=30))
    assert res.status == "ok"
    assert len(res.candidates) == 1
    assert res.candidates[0].flags == ["large_region"]
    assert "LARGE_REGION_SUPPRESSED:1" in res.warnings


# ---------------------------------------------------------------- T21
def test_t21_illumination_correction_toggle():
    img, target = make_board_with_target(seed=19)
    defect = erase_rect(img, target)
    brighter = np.clip(defect.astype(np.int16) + 50, 0, 255).astype(np.uint8)

    # 默认关闭：整体亮度差 50 > 阈值 40 → 有效区域几乎全部成为差异像素（单个大面积候选）
    res_off = detect_pair(img, brighter, make_config())
    assert res_off.status == "ok", (res_off.status, res_off.reason_code)
    assert any("large_region" in c.flags for c in res_off.candidates), res_off.candidates

    # 开启光照校正：消除整体亮度偏移后，只剩真实缺陷
    res_on = detect_pair(img, brighter, make_config(detect__use_illumination_correction=True))
    assert res_on.status == "ok", (res_on.status, res_on.reason_code)
    assert len(res_on.candidates) == 1, [(c.bbox, c.polarity, c.flags) for c in res_on.candidates]
    c = res_on.candidates[0]
    assert c.polarity == "missing_copper"
    assert c.flags == []
    assert box_iou(c.bbox, target) >= 0.6
