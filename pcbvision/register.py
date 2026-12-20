"""配准：高通 → 相位相关（平移）→ 方案评估 → ECC 精修 → 门控。

矩阵语义固定为【待检图坐标 → 模板图坐标】：p_template = M · [x_test, y_test, 1]^T，
`cv2.warpAffine(test, M, (W, H))` 直接得到与模板对齐的图像。

方向说明（均由 tests/test_vision_pipeline.py 的 T4/T5 实测确认）：
- cv2.phaseCorrelate(hp(T), hp(P)) 返回 (a, b)，本实现不信任其符号约定，而是分别构造
  平移 (+a, +b) 与 (-a, -b) 两个候选矩阵，用高通相关分数选优。
- cv2.findTransformECC(hp_T, hp_P, W, ...) 得到的 W 满足
  warpAffine(P, W, ..., flags=INTER_LINEAR | WARP_INVERSE_MAP) 对齐模板（W 为模板→待检），
  因此契约矩阵 M = inv([W; 0 0 1])[:2]。
"""

from __future__ import annotations

import time

import cv2
import numpy as np

IDENTITY = np.array([[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]], dtype=np.float64)


def highpass(img: np.ndarray, sigma: float) -> np.ndarray:
    """x - GaussianBlur(x, sigma)，float32。"""
    f = img.astype(np.float32)
    return f - cv2.GaussianBlur(f, (0, 0), float(sigma))


def _warp(img: np.ndarray, M: np.ndarray, W: int, H: int, interp: int,
          border: int = cv2.BORDER_CONSTANT, border_value: float = 0.0) -> np.ndarray:
    return cv2.warpAffine(img, np.asarray(M, dtype=np.float64), (W, H), flags=interp,
                          borderMode=border, borderValue=border_value)


def _base_valid_mask(M: np.ndarray, W: int, H: int) -> np.ndarray:
    ones = np.ones((H, W), dtype=np.uint8)
    valid = _warp(ones, M, W, H, cv2.INTER_NEAREST) > 0.5
    return valid


def valid_mask_for(M: np.ndarray, W: int, H: int, margin: int) -> np.ndarray:
    """有效区域：配准后待检图覆盖的像素，去掉图像四边 margin 带。"""
    valid = _base_valid_mask(M, W, H)
    if margin > 0:
        valid[:margin, :] = False
        valid[H - margin:, :] = False
        valid[:, :margin] = False
        valid[:, W - margin:] = False
    return valid


def _pearson(a: np.ndarray, b: np.ndarray) -> float:
    if a.size == 0:
        return 0.0
    a = a.astype(np.float64)
    b = b.astype(np.float64)
    sa = a.std()
    sb = b.std()
    if sa < 1e-6 or sb < 1e-6:
        return 0.0
    return float(((a - a.mean()) * (b - b.mean())).mean() / (sa * sb))


def evaluate_transform(M: np.ndarray, hp_t: np.ndarray, P: np.ndarray, sigma: float,
                       margin: int, is_identity: bool) -> tuple[float, float, np.ndarray]:
    """返回 (score, overlap_ratio, valid_mask)。"""
    H, W = P.shape
    valid = valid_mask_for(M, W, H, margin)
    overlap = float(valid.mean())
    if is_identity:
        warped = P
    else:
        # 用 BORDER_REPLICATE 避免边界补 0 在有效区域边缘制造虚假高频
        warped = _warp(P, M, W, H, cv2.INTER_LINEAR, cv2.BORDER_REPLICATE)
    hp_w = highpass(warped, sigma)
    score = max(0.0, _pearson(hp_t[valid], hp_w[valid]))
    return score, overlap, valid


def _inv_affine(M: np.ndarray) -> np.ndarray:
    return cv2.invertAffineTransform(np.asarray(M, dtype=np.float64))


def register(template: np.ndarray, test: np.ndarray, rcfg: dict, margin: int = 0) -> dict:
    """执行配准与门控。

    margin: 图像四边留白带宽（来自 detect.border_margin_px）。

    返回 dict：
      ok: bool
      reason_code: None | LOW_SCORE | LOW_OVERLAP | LOW_SHIFT_OVERFLOW
      method / transform_type / matrix / score / overlap_ratio
      valid_mask: (H,W) bool（失败时为全 False）
      warnings: list[str]
    """
    H, W = template.shape
    t0 = time.perf_counter()

    if not rcfg["enabled"]:
        valid = valid_mask_for(IDENTITY, W, H, margin)
        return {
            "ok": True,
            "reason_code": None,
            "performed": False,
            "method": "disabled",
            "transform_type": "identity",
            "matrix": IDENTITY.copy(),
            "score": 0.0,
            "overlap_ratio": float(valid.mean()),
            "valid_mask": valid,
            "warnings": [],
            "elapsed_ms": (time.perf_counter() - t0) * 1000.0,
        }

    sigma = float(rcfg["highpass_sigma"])
    hp_t = highpass(template, sigma)
    hp_p = highpass(test, sigma)
    warnings: list[str] = []

    score_i, overlap_i, valid_i = evaluate_transform(IDENTITY, hp_t, test, sigma, margin, True)
    best_M = IDENTITY.copy()
    best_score = score_i
    best_overlap = overlap_i
    best_valid = valid_i
    best_method = "identity"
    best_type = "identity"

    # --- 相位相关：平移 ---
    hann = cv2.createHanningWindow((W, H), cv2.CV_32F)
    (a, b), _response = cv2.phaseCorrelate(hp_t * hann, hp_p * hann)
    a, b = float(a), float(b)
    # 不信任符号约定：两个符号都评估，取分数更高者
    M_pos = np.array([[1.0, 0.0, a], [0.0, 1.0, b]], dtype=np.float64)
    M_neg = np.array([[1.0, 0.0, -a], [0.0, 1.0, -b]], dtype=np.float64)
    sc_pos, ov_pos, v_pos = evaluate_transform(M_pos, hp_t, test, sigma, margin, False)
    sc_neg, ov_neg, v_neg = evaluate_transform(M_neg, hp_t, test, sigma, margin, False)
    if sc_pos >= sc_neg:
        sx, sy, sc_t, ov_t, v_t = a, b, sc_pos, ov_pos, v_pos
    else:
        sx, sy, sc_t, ov_t, v_t = -a, -b, sc_neg, ov_neg, v_neg

    if abs(sx) > rcfg["max_shift_px"] or abs(sy) > rcfg["max_shift_px"]:
        return {
            "ok": False,
            "reason_code": "LOW_SHIFT_OVERFLOW",
            "performed": True,
            "method": "phase_translation",
            "transform_type": "identity",
            "matrix": IDENTITY.copy(),
            "score": 0.0,
            "overlap_ratio": 0.0,
            "valid_mask": np.zeros((H, W), dtype=bool),
            "warnings": warnings,
            "elapsed_ms": (time.perf_counter() - t0) * 1000.0,
        }

    if np.hypot(sx, sy) >= rcfg["min_shift_px"] and sc_t >= score_i + rcfg["shift_improve_margin"]:
        best_M = np.array([[1.0, 0.0, sx], [0.0, 1.0, sy]], dtype=np.float64)
        best_score = sc_t
        best_overlap = ov_t
        best_valid = v_t
        best_method = "phase_translation"
        best_type = "translation"

    # --- ECC 精修 ---
    if rcfg["ecc_enabled"] and best_score < rcfg["ecc_trigger_score"]:
        try:
            motion = cv2.MOTION_EUCLIDEAN if rcfg["ecc_motion"] == "euclidean" else cv2.MOTION_AFFINE
            criteria = (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, int(rcfg["ecc_max_iter"]), float(rcfg["ecc_eps"]))
            # ECC 的 warp 方向为 模板→待检，即 best_M 的逆
            warp = _inv_affine(best_M).astype(np.float32)
            hp_t32 = np.ascontiguousarray(hp_t, dtype=np.float32)
            hp_p32 = np.ascontiguousarray(hp_p, dtype=np.float32)
            _cc, warp = cv2.findTransformECC(hp_t32, hp_p32, warp, motion, criteria, None, 5)
            W3 = np.vstack([np.asarray(warp, dtype=np.float64), [0.0, 0.0, 1.0]])
            M_ecc = np.linalg.inv(W3)[:2, :]
            if np.all(np.isfinite(M_ecc)):
                sc_e, ov_e, v_e = evaluate_transform(M_ecc, hp_t, test, sigma, margin, False)
                if ov_e >= rcfg["min_overlap_ratio"] and sc_e >= best_score + rcfg["ecc_improve_margin"]:
                    best_M = M_ecc
                    best_score = sc_e
                    best_overlap = ov_e
                    best_valid = v_e
                    best_method = "ecc_euclidean" if rcfg["ecc_motion"] == "euclidean" else "ecc_affine"
                    best_type = "euclidean" if rcfg["ecc_motion"] == "euclidean" else "affine"
        except (cv2.error, np.linalg.LinAlgError, ValueError, FloatingPointError):
            warnings.append("ECC_FAILED")

    elapsed = (time.perf_counter() - t0) * 1000.0
    info = {
        "performed": True,
        "method": best_method,
        "transform_type": best_type,
        "matrix": best_M,
        "score": float(best_score),
        "overlap_ratio": float(best_overlap),
    }
    if best_overlap < rcfg["min_overlap_ratio"]:
        return {"ok": False, "reason_code": "LOW_OVERLAP", **info,
                "valid_mask": np.zeros((H, W), dtype=bool), "warnings": warnings, "elapsed_ms": elapsed}
    if best_score < rcfg["min_score"]:
        return {"ok": False, "reason_code": "LOW_SCORE", **info,
                "valid_mask": np.zeros((H, W), dtype=bool), "warnings": warnings, "elapsed_ms": elapsed}
    return {"ok": True, "reason_code": None, **info, "valid_mask": best_valid, "warnings": warnings, "elapsed_ms": elapsed}
