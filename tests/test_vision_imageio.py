"""T19：load_image 的格式、编码、中文路径与尺寸校验。"""

from __future__ import annotations

import cv2
import numpy as np
import pytest

from pcbvision import ImageValidationError, load_image


def _write_png(path, img):
    ok, buf = cv2.imencode(".png", img)
    assert ok
    path.write_bytes(buf.tobytes())


def test_load_png_with_chinese_filename(tmp_path):
    img = np.full((80, 120), 35, dtype=np.uint8)
    img[10:20, 30:90] = 205
    p = tmp_path / "测试 图.png"
    _write_png(p, img)
    out = load_image(p)
    assert out.shape == (80, 120)          # (H, W)
    assert out.dtype == np.uint8
    assert out.ndim == 2
    assert np.array_equal(out, img)


def test_load_jpg_and_color_converted_to_gray(tmp_path):
    bgr = np.zeros((60, 100, 3), dtype=np.uint8)
    bgr[:, :, 2] = 200  # 红色通道
    p = tmp_path / "color.jpg"
    ok, buf = cv2.imencode(".jpg", bgr)
    assert ok
    p.write_bytes(buf.tobytes())
    out = load_image(p)
    assert out.shape == (60, 100)
    assert out.dtype == np.uint8
    assert int(out.mean()) > 40


def test_corrupt_png_named_file_raises_decode_failed(tmp_path):
    p = tmp_path / "fake.png"
    p.write_text("this is not an image", encoding="utf-8")
    with pytest.raises(ImageValidationError) as ei:
        load_image(p)
    assert ei.value.code == "IMAGE_DECODE_FAILED"


def test_empty_file_raises_decode_failed(tmp_path):
    p = tmp_path / "empty.png"
    p.write_bytes(b"")
    with pytest.raises(ImageValidationError) as ei:
        load_image(p)
    assert ei.value.code == "IMAGE_DECODE_FAILED"


def test_unsupported_extension(tmp_path):
    p = tmp_path / "a.gif"
    p.write_bytes(b"GIF89a")
    with pytest.raises(ImageValidationError) as ei:
        load_image(p)
    assert ei.value.code == "UNSUPPORTED_FORMAT"
    assert ei.value.details["ext"] == ".gif"


def test_tiny_image_rejected(tmp_path):
    p = tmp_path / "tiny.png"
    _write_png(p, np.zeros((1, 1), dtype=np.uint8))
    with pytest.raises(ImageValidationError) as ei:
        load_image(p)
    assert ei.value.code == "IMAGE_TOO_SMALL"


def test_too_large_by_pixel_limit(tmp_path):
    p = tmp_path / "big.png"
    _write_png(p, np.zeros((200, 200), dtype=np.uint8))
    with pytest.raises(ImageValidationError) as ei:
        load_image(p, limits={"max_image_pixels": 10000})
    assert ei.value.code == "IMAGE_TOO_LARGE"


def test_missing_file_raises_decode_failed(tmp_path):
    with pytest.raises(ImageValidationError) as ei:
        load_image(tmp_path / "nope.png")
    assert ei.value.code == "IMAGE_DECODE_FAILED"


def test_uppercase_extension_accepted(tmp_path):
    img = np.full((64, 64), 50, dtype=np.uint8)
    p = tmp_path / "UPPER.PNG"
    _write_png(p, img)
    out = load_image(p)
    assert out.shape == (64, 64)
