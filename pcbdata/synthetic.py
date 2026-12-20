"""不依赖真实数据集的合成工具（与成员 A 的 tests/vision_fixtures.py 独立）。"""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np

from .deeppcb import Pair


def shift_image(
    img: np.ndarray,
    dx: float,
    dy: float,
    border: int = cv2.BORDER_REFLECT_101,
) -> np.ndarray:
    """平移图像内容：正 dx 向右，正 dy 向下。

    使用 ``cv2.warpAffine(img, [[1,0,dx],[0,1,dy]], (W,H), INTER_LINEAR)``；
    边界由 ``border`` 决定，默认反射。输入/输出 dtype 与形状保持一致。
    """
    if not isinstance(img, np.ndarray):
        raise TypeError("img 必须是 numpy.ndarray")
    if img.ndim not in (2, 3):
        raise ValueError("img 必须是 2D 灰度图或 3D 图像")
    h, w = img.shape[:2]
    matrix = np.array([[1.0, 0.0, float(dx)], [0.0, 1.0, float(dy)]], dtype=np.float32)
    out = cv2.warpAffine(
        img,
        matrix,
        (w, h),
        flags=cv2.INTER_LINEAR,
        borderMode=border,
        borderValue=0,
    )
    if out.shape != img.shape or out.dtype != img.dtype:
        out = out.astype(img.dtype, copy=False)
    return out


def make_mismatch_pair(pair_a: Pair, pair_b: Pair) -> tuple[Path, Path]:
    """返回错配图对的路径：A 的模板 + B 的待检。"""
    return Path(pair_a.template_path), Path(pair_b.test_path)


def make_noise_image(shape: tuple[int, int], seed: int = 0) -> np.ndarray:
    """生成固定种子的 uint8 均匀随机噪声图，形状为 (H, W)。"""
    if len(shape) != 2:
        raise ValueError("shape 必须是 (H, W)")
    rng = np.random.default_rng(seed)
    return rng.integers(0, 256, size=shape, dtype=np.uint8)


def make_blank_image(shape: tuple[int, int], value: int = 0) -> np.ndarray:
    """生成单通道空白图，形状为 (H, W)，dtype=uint8。"""
    if len(shape) != 2:
        raise ValueError("shape 必须是 (H, W)")
    if not 0 <= int(value) <= 255:
        raise ValueError("value 必须在 0..255")
    return np.full(shape, int(value), dtype=np.uint8)
