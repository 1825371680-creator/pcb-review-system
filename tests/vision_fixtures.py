"""合成测试图生成器（成员 A 专用；不导入 pcbdata，不读取真实数据集）。

约定：
- 图像为 uint8 灰度 (H, W)，背景约 35（BG），铜（亮）约 205（COPPER），叠加 sigma=3 的高斯噪声。
- shift_image(img, dx, dy)：正 dx 使图像内容向右移动 dx 像素，正 dy 向下移动。
- 所有随机性由 seed 固定；几何尺寸随图像边长等比缩放，支持 128~1024 任意尺寸。
"""

from __future__ import annotations

import cv2
import numpy as np

from pcbvision import DetectConfig

BG = 35
COPPER = 205


def _generate(seed: int, size: int):
    rng = np.random.default_rng(seed)
    img = np.full((size, size), BG, dtype=np.uint8)
    m = max(10, size // 16)                      # 边距
    line_lo, line_hi = max(20, size // 5), max(30, size // 2)
    # 横向细线
    for _ in range(8):
        length = int(rng.integers(line_lo, line_hi))
        t = int(rng.integers(3, 7))
        y = int(rng.integers(m, size - m - t))
        x0 = int(rng.integers(m, max(m + 1, size - m - length)))
        img[y:y + t, x0:x0 + length] = COPPER
    # 纵向细线
    for _ in range(8):
        length = int(rng.integers(line_lo, line_hi))
        t = int(rng.integers(3, 7))
        x = int(rng.integers(m, size - m - t))
        y0 = int(rng.integers(m, max(m + 1, size - m - length)))
        img[y0:y0 + length, x:x + t] = COPPER
    # 矩形焊盘（640 时 32~64 px）
    pads = []
    pad_lo, pad_hi = max(10, int(size * 0.05)), max(16, int(size * 0.10))
    for _ in range(10):
        w = int(rng.integers(pad_lo, pad_hi))
        h = int(rng.integers(pad_lo, pad_hi))
        x = int(rng.integers(m, max(m + 1, size - m - w)))
        y = int(rng.integers(m, max(m + 1, size - m - h)))
        img[y:y + h, x:x + w] = COPPER
        pads.append((x, y, w, h))
    # 圆形焊盘
    r_lo, r_hi = max(4, size // 50), max(6, size // 30)
    for _ in range(8):
        r = int(rng.integers(r_lo, r_hi))
        cx = int(rng.integers(m + r, max(m + r + 1, size - m - r)))
        cy = int(rng.integers(m + r, max(m + r + 1, size - m - r)))
        cv2.circle(img, (cx, cy), r, COPPER, -1)
    noise = rng.normal(0.0, 3.0, img.shape).astype(np.float32)
    out = np.clip(img.astype(np.float32) + noise, 0, 255).astype(np.uint8)
    return out, pads


def make_board(seed: int = 0, size: int = 640) -> np.ndarray:
    """模拟铜线路板灰度图 uint8 (H, W)。"""
    img, _pads = _generate(seed, size)
    return img


def make_board_with_target(seed: int = 0, size: int = 640):
    """返回 (img, target_bbox)：target_bbox 是某个矩形焊盘内部缩进 4 px 的实心铜区（640 时至少 24×24）。"""
    img, pads = _generate(seed, size)
    best = None
    for (x, y, w, h) in pads:
        if w >= 26 and h >= 26 and (best is None or w * h > best[2] * best[3]):
            best = (x, y, w, h)
    if best is None:
        raise RuntimeError("未找到合适的焊盘")  # pragma: no cover
    x, y, w, h = best
    return img, (x + 4, y + 4, x + w - 4, y + h - 4)


def _overlaps(a, b, gap: int = 0) -> bool:
    return not (a[2] + gap <= b[0] or b[2] + gap <= a[0] or a[3] + gap <= b[1] or b[3] + gap <= a[1])


def find_blank_region(img: np.ndarray, w: int, h: int, margin: int = 3,
                      forbidden: list[tuple[int, int, int, int]] | None = None,
                      gap: int = 8) -> tuple[int, int, int, int] | None:
    """在图上找一块 w×h 的空白（背景）矩形，要求其外扩 margin 像素也全是背景。

    forbidden：已占用区域列表（半开区间 bbox），候选区域外扩 gap 后与其中任一重叠则跳过。
    返回 (x0, y0, x0+w, y0+h)；找不到返回 None。
    """
    H, W = img.shape
    blank = (img < 90).astype(np.uint8).copy()
    for b in forbidden or []:
        x1, y1, x2, y2 = b
        blank[max(0, y1 - gap):min(H, y2 + gap), max(0, x1 - gap):min(W, x2 + gap)] = 0
    integ = cv2.integral(blank)  # (H+1, W+1)，cv2.integral 只接受 8U/16U/32F/64F
    ew, eh = w + 2 * margin, h + 2 * margin
    if ew >= W or eh >= H:
        return None
    ys = np.arange(0, H - eh + 1, 2)
    xs = np.arange(0, W - ew + 1, 2)
    if ys.size == 0 or xs.size == 0:
        return None
    s = (integ[np.ix_(ys + eh, xs + ew)] - integ[np.ix_(ys, xs + ew)]
         - integ[np.ix_(ys + eh, xs)] + integ[np.ix_(ys, xs)])
    hit = np.argwhere(s == ew * eh)
    if hit.size == 0:
        return None
    iy, ix = int(hit[0][0]), int(hit[0][1])
    x0 = int(xs[ix]) + margin
    y0 = int(ys[iy]) + margin
    return (x0, y0, x0 + w, y0 + h)


def erase_rect(img: np.ndarray, bbox: tuple[int, int, int, int], value: int | None = None) -> np.ndarray:
    """把 bbox 区域涂成背景色（缺铜），返回副本。bbox 为半开区间 (x1, y1, x2, y2)。"""
    out = img.copy()
    x1, y1, x2, y2 = bbox
    out[y1:y2, x1:x2] = BG if value is None else value
    return out


def paint_rect(img: np.ndarray, bbox: tuple[int, int, int, int], value: int | None = None) -> np.ndarray:
    """把 bbox 区域涂成铜色（多余铜），返回副本。"""
    out = img.copy()
    x1, y1, x2, y2 = bbox
    out[y1:y2, x1:x2] = COPPER if value is None else value
    return out


def shift_image(img: np.ndarray, dx: float, dy: float) -> np.ndarray:
    """平移：正 dx 使内容向右移动 dx 像素，正 dy 向下移动；边界 BORDER_REFLECT_101。"""
    H, W = img.shape
    M = np.array([[1.0, 0.0, dx], [0.0, 1.0, dy]], dtype=np.float64)
    return cv2.warpAffine(img, M, (W, H), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT_101)


def rotate_image(img: np.ndarray, angle_deg: float) -> np.ndarray:
    """绕图像中心逆时针旋转 angle_deg 度（cv2 约定：正角度为逆时针）。"""
    H, W = img.shape
    M = cv2.getRotationMatrix2D((W / 2.0, H / 2.0), angle_deg, 1.0)
    return cv2.warpAffine(img, M, (W, H), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT_101)


def make_config(**overrides) -> DetectConfig:
    """基于默认值构造测试配置。overrides 形如 detect__diff_threshold=30、register__enabled=False。"""
    # 此生成器在暗背景上绘制亮铜。
    d: dict[str, dict] = {"detect": {"copper_is_bright": True}}
    for k, v in overrides.items():
        sec, key = k.split("__", 1)
        d.setdefault(sec, {})[key] = v
    return DetectConfig.from_dict(d)


def box_iou(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> float:
    ix1, iy1 = max(a[0], b[0]), max(a[1], b[1])
    ix2, iy2 = min(a[2], b[2]), min(a[3], b[3])
    iw, ih = max(0, ix2 - ix1), max(0, iy2 - iy1)
    inter = iw * ih
    if inter == 0:
        return 0.0
    area_a = (a[2] - a[0]) * (a[3] - a[1])
    area_b = (b[2] - b[0]) * (b[3] - b[1])
    return inter / float(area_a + area_b - inter)
