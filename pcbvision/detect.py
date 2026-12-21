"""公共入口 detect_pair：串联配准 → 差异 → 候选，组装 DetectionResult（架构书 6.1 / 7 节）。"""

from __future__ import annotations

import time

import cv2
import numpy as np

from .candidates import build_candidates
from .config import DetectConfig, config_hash, load_default_config
from .diff import compute_diff
from .errors import ImageValidationError
from .register import IDENTITY, register
from .topology import build_topology_candidates, copper_maps
from .types import Candidate, DetectionResult, RegistrationInfo

_DEFAULT_CFG_CACHE: DetectConfig | None = None


def _default_config() -> DetectConfig:
    global _DEFAULT_CFG_CACHE
    if _DEFAULT_CFG_CACHE is None:
        _DEFAULT_CFG_CACHE = load_default_config()
    return _DEFAULT_CFG_CACHE


def _validate_inputs(template: np.ndarray, test: np.ndarray, limits: dict) -> None:
    for name, arr in (("template", template), ("test", test)):
        if not isinstance(arr, np.ndarray):
            raise ImageValidationError("INVALID_INPUT", f"{name} 必须是 numpy 数组", {"field": name})
        if arr.dtype != np.uint8:
            raise ImageValidationError("INVALID_INPUT", f"{name} 的 dtype 必须为 uint8，当前为 {arr.dtype}", {"field": name})
        if arr.ndim != 2:
            raise ImageValidationError("INVALID_INPUT", f"{name} 必须是二维灰度数组 (H, W)，当前 ndim={arr.ndim}", {"field": name})
    ht, wt = template.shape
    hp, wp = test.shape
    if (ht, wt) != (hp, wp):
        raise ImageValidationError(
            "SIZE_MISMATCH",
            f"模板图与待检图尺寸不一致：模板 {wt}×{ht}，待检 {wp}×{hp}",
            {"template": {"width": int(wt), "height": int(ht)},
             "test": {"width": int(wp), "height": int(hp)}},
        )
    h, w = ht, wt
    if h * w > int(limits["max_image_pixels"]):
        raise ImageValidationError("IMAGE_TOO_LARGE", f"图像像素数过大：{w}×{h}", {"width": int(w), "height": int(h)})
    if min(h, w) < int(limits["min_image_side"]):
        raise ImageValidationError("IMAGE_TOO_SMALL", f"图像尺寸过小：{w}×{h}", {"width": int(w), "height": int(h)})


def detect_pair(template: np.ndarray, test: np.ndarray,
                config: DetectConfig | None = None, *,
                id_start: int = 1) -> DetectionResult:
    """核心检测入口。

    - template / test：uint8 灰度数组 (H, W)，只读，不被修改。
    - config：None 时读取 config/default.toml（模块级缓存）。
    - id_start：候选编号起始序号（仅影响编号，不参与 config_hash）。
    输入不合法抛 ImageValidationError；配准失败 / 零候选通过返回值 status 表达。
    """
    cfg = _default_config() if config is None else config
    if not isinstance(id_start, int) or isinstance(id_start, bool) or id_start < 1:
        raise ValueError("id_start 必须为正整数")

    t_total = time.perf_counter()
    _validate_inputs(template, test, cfg.limits)
    H, W = template.shape
    dcfg = cfg.detect
    rcfg = cfg.register
    params = {"detect": dict(dcfg), "register": dict(rcfg)}
    chash = config_hash(cfg)
    margin = int(dcfg["border_margin_px"])

    # ---------- 配准 ----------
    t0 = time.perf_counter()
    reg = register(template, test, rcfg, margin=margin)
    t_reg = (time.perf_counter() - t0) * 1000.0
    warnings: list[str] = list(reg["warnings"])

    reg_info = RegistrationInfo(
        performed=bool(reg["performed"]),
        method=str(reg["method"]),
        transform_type=str(reg["transform_type"]),
        matrix=[[float(v) for v in row] for row in np.asarray(reg["matrix"], dtype=np.float64)],
        score=float(reg["score"]),
        overlap_ratio=float(reg["overlap_ratio"]),
    )

    if not reg["ok"]:
        total = (time.perf_counter() - t_total) * 1000.0
        return DetectionResult(
            status="registration_failed",
            reason_code=reg["reason_code"],
            image_size=(int(W), int(H)),
            registration=reg_info,
            candidates=[],
            params=params,
            config_hash=chash,
            timing_ms={"total": total, "registration": t_reg, "diff": 0.0, "postprocess": 0.0},
            warnings=warnings,
            aligned_test=np.ascontiguousarray(test.copy(), dtype=np.uint8),
            diff_missing=np.zeros((H, W), dtype=bool),
            diff_extra=np.zeros((H, W), dtype=bool),
        )

    M = np.asarray(reg["matrix"], dtype=np.float64)
    valid_mask = reg["valid_mask"]
    is_identity = bool(np.allclose(M, IDENTITY, atol=1e-9))

    # ---------- 差异 ----------
    t1 = time.perf_counter()
    if is_identity:
        aligned = np.ascontiguousarray(test.copy(), dtype=np.uint8)
    else:
        aligned = cv2.warpAffine(test, M, (W, H), flags=cv2.INTER_LINEAR,
                                 borderMode=cv2.BORDER_CONSTANT, borderValue=0)
    topology = dcfg.get("candidate_method") == "topology_v1"
    if topology:
        maps = copper_maps(template, aligned, valid_mask, dcfg)
    else:
        maps = compute_diff(aligned, template, valid_mask, dcfg)
    t_diff = (time.perf_counter() - t1) * 1000.0

    # ---------- 候选 ----------
    t2 = time.perf_counter()
    if topology:
        result, missing_mask, extra_mask = build_topology_candidates(maps, valid_mask, dcfg, id_start)
        candidates, cand_warnings, too_many = result
    else:
        missing_mask, extra_mask = maps.mask_missing, maps.mask_extra
        candidates, cand_warnings, too_many = build_candidates(
            maps.raw, missing_mask, extra_mask, maps.mag, valid_mask, dcfg, id_start=id_start
        )
    t_post = (time.perf_counter() - t2) * 1000.0
    warnings.extend(cand_warnings)

    if too_many:
        total = (time.perf_counter() - t_total) * 1000.0
        return DetectionResult(
            status="registration_failed",
            reason_code="TOO_MANY_CANDIDATES",
            image_size=(int(W), int(H)),
            registration=reg_info,
            candidates=[],
            params=params,
            config_hash=chash,
            timing_ms={"total": total, "registration": t_reg, "diff": t_diff, "postprocess": t_post},
            warnings=warnings,
            aligned_test=np.ascontiguousarray(aligned, dtype=np.uint8),
            diff_missing=np.ascontiguousarray(missing_mask, dtype=bool),
            diff_extra=np.ascontiguousarray(extra_mask, dtype=bool),
        )

    total = (time.perf_counter() - t_total) * 1000.0
    return DetectionResult(
        status="ok" if candidates else "no_candidate",
        reason_code=None,
        image_size=(int(W), int(H)),
        registration=reg_info,
        candidates=candidates,
        params=params,
        config_hash=chash,
        timing_ms={"total": total, "registration": t_reg, "diff": t_diff, "postprocess": t_post},
        warnings=warnings,
        aligned_test=np.ascontiguousarray(aligned, dtype=np.uint8),
        diff_missing=np.ascontiguousarray(missing_mask, dtype=bool),
        diff_extra=np.ascontiguousarray(extra_mask, dtype=bool),
    )
