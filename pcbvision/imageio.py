"""图像读取：统一返回 (H, W) uint8 灰度数组。

注意：Windows 下 cv2.imread 对含中文的路径会返回 None，因此这里一律
Path.read_bytes() + cv2.imdecode。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import cv2
import numpy as np

from .config import DEFAULTS
from .errors import ImageValidationError

ALLOWED_EXTENSIONS = frozenset({".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff"})


def _limits(limits: dict[str, Any] | None) -> dict[str, Any]:
    merged = dict(DEFAULTS["limits"])
    if limits:
        merged.update(limits)
    return merged


def check_image_array(img: np.ndarray, limits: dict[str, Any] | None = None) -> None:
    """对已解码的灰度数组做尺寸校验；不合法抛 ImageValidationError。"""
    lim = _limits(limits)
    h, w = img.shape[0], img.shape[1]
    if h * w > lim["max_image_pixels"]:
        raise ImageValidationError(
            "IMAGE_TOO_LARGE",
            f"图像像素数过大：{w}×{h} 超过上限 {lim['max_image_pixels']}",
            {"width": int(w), "height": int(h), "max_image_pixels": int(lim["max_image_pixels"])},
        )
    if min(h, w) < lim["min_image_side"]:
        raise ImageValidationError(
            "IMAGE_TOO_SMALL",
            f"图像尺寸过小：{w}×{h}，任一边不得小于 {lim['min_image_side']} 像素",
            {"width": int(w), "height": int(h), "min_image_side": int(lim["min_image_side"])},
        )


def load_image(path: str | Path, limits: dict[str, Any] | None = None) -> np.ndarray:
    """读取图像文件 → 灰度 uint8 数组 (H, W)。

    失败抛 ImageValidationError：
      UNSUPPORTED_FORMAT / IMAGE_DECODE_FAILED / IMAGE_TOO_LARGE / IMAGE_TOO_SMALL
    """
    p = Path(path)
    ext = p.suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise ImageValidationError(
            "UNSUPPORTED_FORMAT",
            f"不支持的图像格式：{ext or '(无扩展名)'}",
            {"ext": ext},
        )
    try:
        data = p.read_bytes()
    except OSError as exc:
        raise ImageValidationError("IMAGE_DECODE_FAILED", f"无法读取图像文件：{p.name}", {"reason": str(exc)}) from exc
    if not data:
        raise ImageValidationError("IMAGE_DECODE_FAILED", f"图像文件为空：{p.name}", {"reason": "empty"})

    buf = np.frombuffer(data, dtype=np.uint8)
    # 第一次解码只用于确认文件确实可解码（同时保留原始信息，便于排错）
    probe = cv2.imdecode(buf, cv2.IMREAD_UNCHANGED)
    if probe is None or probe.size == 0:
        raise ImageValidationError("IMAGE_DECODE_FAILED", f"图像文件无法解码：{p.name}", {"reason": "decode_failed"})
    gray = cv2.imdecode(buf, cv2.IMREAD_GRAYSCALE)
    if gray is None or gray.size == 0:
        raise ImageValidationError("IMAGE_DECODE_FAILED", f"图像文件无法解码：{p.name}", {"reason": "decode_failed"})
    if gray.ndim != 2:  # pragma: no cover - IMREAD_GRAYSCALE 必然二维
        gray = cv2.cvtColor(gray, cv2.COLOR_BGR2GRAY)
    if gray.dtype != np.uint8:
        gray = cv2.convertScaleAbs(gray)
    check_image_array(gray, limits)
    return np.ascontiguousarray(gray, dtype=np.uint8)
