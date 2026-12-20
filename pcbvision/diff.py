"""有符号差异、平滑、阈值化与极性拆分（架构书 7.4 节）。"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np


@dataclass
class DiffMaps:
    s_smooth: np.ndarray    # float32，平滑后的有符号差异（待检 - 模板）
    mag: np.ndarray         # float32，|s_smooth|
    delta: np.ndarray       # float32，铜方向差异（正 = 多余铜）
    raw: np.ndarray         # bool，阈值化后的差异像素
    mask_missing: np.ndarray  # bool
    mask_extra: np.ndarray    # bool


def illumination_correct(aligned: np.ndarray, template: np.ndarray, valid_mask: np.ndarray) -> np.ndarray:
    """在有效区域内做中位数/标准差线性匹配：A' = (A - med_A) * std_T / std_A + med_T。"""
    if not valid_mask.any():
        return aligned.astype(np.float32)
    a = aligned.astype(np.float32)
    t = template.astype(np.float32)
    av = a[valid_mask]
    tv = t[valid_mask]
    med_a, std_a = float(np.median(av)), float(np.std(av))
    med_t, std_t = float(np.median(tv)), float(np.std(tv))
    if std_a < 1e-6:
        return a
    out = (a - med_a) * (std_t / std_a) + med_t
    return np.clip(out, 0.0, 255.0).astype(np.float32)


def compute_diff(aligned: np.ndarray, template: np.ndarray, valid_mask: np.ndarray, dcfg: dict) -> DiffMaps:
    a = aligned.astype(np.float32)
    if dcfg["use_illumination_correction"]:
        a = illumination_correct(aligned, template, valid_mask)
    t = template.astype(np.float32)
    signed = a - t
    k = int(dcfg["smooth_ksize"])
    s_smooth = cv2.GaussianBlur(signed, (k, k), 0)
    mag = np.abs(s_smooth)
    delta = s_smooth if dcfg["copper_is_bright"] else -s_smooth
    raw = (mag > float(dcfg["diff_threshold"])) & valid_mask
    mask_missing = raw & (delta < 0)
    mask_extra = raw & (delta > 0)
    return DiffMaps(s_smooth=s_smooth, mag=mag, delta=delta, raw=raw,
                    mask_missing=mask_missing, mask_extra=mask_extra)
