"""视觉模块的公共数据结构（契约见架构书 6.1 / 6.3）。"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np


def _r4(x: float) -> float:
    return round(float(x), 4)


def _r6(x: float) -> float:
    return round(float(x), 6)


@dataclass
class Candidate:
    id: str
    bbox: tuple[int, int, int, int]  # (x1, y1, x2, y2) 半开区间
    polarity: str                    # missing_copper | extra_copper | mixed
    score: float
    area_px: int
    mean_abs_diff: float
    peak_abs_diff: float
    elongation: float
    fill_ratio: float
    flags: list[str] = field(default_factory=list)
    core_bbox: tuple[int, int, int, int] | None = None

    def to_dict(self) -> dict:
        x1, y1, x2, y2 = self.bbox
        record = {
            "id": str(self.id),
            "bbox": {"x1": int(x1), "y1": int(y1), "x2": int(x2), "y2": int(y2)},
            "polarity": str(self.polarity),
            "score": _r4(self.score),
            "area_px": int(self.area_px),
            "mean_abs_diff": _r4(self.mean_abs_diff),
            "peak_abs_diff": _r4(self.peak_abs_diff),
            "elongation": _r4(self.elongation),
            "fill_ratio": _r4(self.fill_ratio),
            "flags": [str(f) for f in self.flags],
        }
        if self.core_bbox is not None:
            record["core_bbox"] = dict(zip(("x1", "y1", "x2", "y2"), self.core_bbox))
        return record


@dataclass
class RegistrationInfo:
    performed: bool
    method: str            # identity | phase_translation | ecc_euclidean | ecc_affine | disabled
    transform_type: str    # identity | translation | euclidean | affine
    matrix: list[list[float]]  # 2×3，待检→模板
    score: float
    overlap_ratio: float

    def to_dict(self) -> dict:
        return {
            "performed": bool(self.performed),
            "method": str(self.method),
            "transform_type": str(self.transform_type),
            "matrix": [[_r6(v) for v in row] for row in self.matrix],
            "score": _r4(self.score),
            "overlap_ratio": _r4(self.overlap_ratio),
        }


@dataclass
class DetectionResult:
    status: str
    reason_code: str | None
    image_size: tuple[int, int]  # (width, height)
    registration: RegistrationInfo
    candidates: list[Candidate]
    params: dict
    config_hash: str
    timing_ms: dict[str, float]
    warnings: list[str]
    aligned_test: np.ndarray   # (H, W) uint8
    diff_missing: np.ndarray   # (H, W) bool
    diff_extra: np.ndarray     # (H, W) bool

    def to_dict(self) -> dict:
        return {
            "status": str(self.status),
            "reason_code": None if self.reason_code is None else str(self.reason_code),
            "image_size": {"width": int(self.image_size[0]), "height": int(self.image_size[1])},
            "registration": self.registration.to_dict(),
            "candidates": [c.to_dict() for c in self.candidates],
            "params": self.params,
            "config_hash": str(self.config_hash),
            "timing_ms": {k: round(float(v), 1) for k, v in self.timing_ms.items()},
            "warnings": [str(w) for w in self.warnings],
        }
