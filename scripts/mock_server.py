"""独立 Mock 后端（M1 交付）：不调用 A 的检测算法，仅用于前端 D 联调。

启动：
    python scripts/mock_server.py
默认监听 http://127.0.0.1:8001 ，数据写入仓库下 data-mock/tasks/，
不会污染真实 data/tasks/。可用 PCB_MOCK_PORT 修改端口、PCB_MOCK_DATA_DIR 修改数据目录。
伪检测器与真实后端共用同一套路由、校验、存储、复核、导出和 P1 编排代码。
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import sys
from pathlib import Path
from typing import Any

import cv2
import numpy as np

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


DEFAULT_DETECT = {
    "copper_is_bright": True, "diff_threshold": 40.0, "smooth_ksize": 3,
    "min_area_px": 12, "max_area_px": 4000, "merge_gap_px": 2,
    "border_margin_px": 4, "polarity_mixed_ratio": 0.20, "close_ksize": 3,
    "use_illumination_correction": False, "score_weights": [0.4, 0.3, 0.3],
    "max_candidates": 300,
}
DEFAULT_REGISTER = {
    "enabled": True, "highpass_sigma": 8.0, "min_shift_px": 0.5, "max_shift_px": 16.0,
    "shift_improve_margin": 0.01, "ecc_enabled": True, "ecc_trigger_score": 0.95,
    "ecc_motion": "euclidean", "ecc_max_iter": 50, "ecc_eps": 1e-4,
    "ecc_improve_margin": 0.005, "min_score": 0.60, "min_overlap_ratio": 0.80,
}
DEFAULT_CALIBRATION = {"min_confirmed": 1, "min_rejected": 2, "margin_frac": 0.10, "max_threshold_delta": 20.0}
DEFAULT_LIMITS = {"max_upload_mb": 20, "max_image_pixels": 16000000, "min_image_side": 32}


class _FallbackConfig:
    """pcbvision 尚未交付时的最小配置对象（仅 Mock 使用）。"""

    def __init__(self, detect=None, register=None, calibration=None, limits=None):
        self.detect = {**copy.deepcopy(DEFAULT_DETECT), **copy.deepcopy(detect or {})}
        self.register = {**copy.deepcopy(DEFAULT_REGISTER), **copy.deepcopy(register or {})}
        self.calibration = {**copy.deepcopy(DEFAULT_CALIBRATION), **copy.deepcopy(calibration or {})}
        self.limits = {**copy.deepcopy(DEFAULT_LIMITS), **copy.deepcopy(limits or {})}

    @classmethod
    def from_dict(cls, data=None):
        data = data or {}
        return cls(data.get("detect"), data.get("register"), data.get("calibration"), data.get("limits"))

    @classmethod
    def from_toml(cls, path):
        try:
            import tomllib
            with open(path, "rb") as fh:
                return cls.from_dict(tomllib.load(fh))
        except (OSError, ValueError):
            return cls()


class _MockImageError(Exception):
    def __init__(self, code: str, message: str):
        self.code = code
        self.message = message
        self.details = {}
        super().__init__(f"{code}: {message}")


class _MockResult:
    def __init__(self, *, status, reason_code, width, height, registration, candidates,
                 params, config_hash, timing_ms, warnings, aligned_test, diff_missing, diff_extra):
        self.status = status
        self.reason_code = reason_code
        self.image_size = (width, height)
        self.registration = registration
        self.candidates = candidates
        self.params = params
        self.config_hash = config_hash
        self.timing_ms = timing_ms
        self.warnings = warnings
        self.aligned_test = aligned_test
        self.diff_missing = diff_missing
        self.diff_extra = diff_extra

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "reason_code": self.reason_code,
            "image_size": {"width": int(self.image_size[0]), "height": int(self.image_size[1])},
            "registration": copy.deepcopy(self.registration),
            "candidates": copy.deepcopy(self.candidates),
            "params": copy.deepcopy(self.params),
            "config_hash": self.config_hash,
            "timing_ms": {k: round(float(v), 1) for k, v in self.timing_ms.items()},
            "warnings": list(self.warnings),
        }


def _pcbvision_or_none():
    try:
        import pcbvision  # noqa: F401
        return pcbvision
    except ImportError:
        return None


class FakeDetector:
    """确定性伪检测器：初始返回 3 个候选，确认应用校准后返回 1 个新候选。"""

    defer_config_load = False  # 允许 TaskService 构造时读取配置（真实 A 可用时就是真 DetectConfig）

    def __init__(self):
        self._next_is_rescreen = False

    def load_config(self, path):
        mod = _pcbvision_or_none()
        if mod is not None:
            try:
                return mod.DetectConfig.from_toml(path)
            except OSError:
                return mod.DetectConfig()
        return _FallbackConfig.from_toml(path)

    def config_from_dict(self, params):
        # TaskService 只在 rescreen 中调用 config_from_dict，据此切换下一轮伪结果。
        self._next_is_rescreen = True
        mod = _pcbvision_or_none()
        if mod is not None:
            return mod.DetectConfig.from_dict(params)
        return _FallbackConfig.from_dict(params)

    def config_hash(self, cfg) -> str:
        mod = _pcbvision_or_none()
        if mod is not None and hasattr(cfg, "detect"):
            try:
                return mod.config_hash(cfg)
            except Exception:
                pass
        payload = {"detect": cfg.detect, "register": cfg.register}
        text = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
        return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]

    def load_image(self, path):
        data = Path(path).read_bytes()
        if not data:
            raise _MockImageError("IMAGE_DECODE_FAILED", "empty image")
        arr = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
        if arr is None or arr.size == 0:
            raise _MockImageError("IMAGE_DECODE_FAILED", "cannot decode image")
        return np.ascontiguousarray(arr, dtype=np.uint8)

    @staticmethod
    def _box(W: int, H: int, fx1: float, fy1: float, fx2: float, fy2: float) -> dict[str, int]:
        x1 = max(0, min(W - 3, int(round(W * fx1))))
        y1 = max(0, min(H - 3, int(round(H * fy1))))
        x2 = max(x1 + 3, min(W, int(round(W * fx2))))
        y2 = max(y1 + 3, min(H, int(round(H * fy2))))
        return {"x1": x1, "y1": y1, "x2": x2, "y2": y2}

    @staticmethod
    def _candidate(cid: str, bbox: dict[str, int], polarity: str, score: float,
                   mean_v: float, peak_v: float, elongation: float) -> dict[str, Any]:
        area = (bbox["x2"] - bbox["x1"]) * (bbox["y2"] - bbox["y1"])
        return {
            "id": cid, "bbox": bbox, "polarity": polarity, "score": round(score, 4),
            "area_px": int(area), "mean_abs_diff": mean_v, "peak_abs_diff": peak_v,
            "elongation": elongation, "fill_ratio": 0.8125, "flags": [],
        }

    def _registration(self, cfg) -> dict[str, Any]:
        enabled = bool(getattr(cfg, "register", {}).get("enabled", True))
        return {
            "performed": enabled, "method": "identity" if enabled else "disabled",
            "transform_type": "identity", "matrix": [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]],
            "score": 0.9987 if enabled else 0.0, "overlap_ratio": 1.0,
        }

    def detect_pair(self, template, test, cfg, *, id_start: int = 1):
        # 数组形状约定为 (H, W)：shape[0] 是高度，shape[1] 是宽度。
        H, W = int(template.shape[0]), int(template.shape[1])
        params = {"detect": copy.deepcopy(dict(getattr(cfg, "detect", DEFAULT_DETECT))),
                  "register": copy.deepcopy(dict(getattr(cfg, "register", DEFAULT_REGISTER)))}
        rescreen = self._next_is_rescreen or id_start > 1
        self._next_is_rescreen = False
        aligned = np.ascontiguousarray(test.copy(), dtype=np.uint8)
        missing = np.zeros((H, W), dtype=bool)
        extra = np.zeros((H, W), dtype=bool)
        candidates: list[dict[str, Any]] = []
        if rescreen:
            b = self._box(W, H, 0.42, 0.48, 0.52, 0.57)
            extra[b["y1"]:b["y2"], b["x1"]:b["x2"]] = True
            candidates = [self._candidate(f"C{id_start:04d}", b, "extra_copper", 0.8732, 54.3, 171.0, 1.6)]
        elif not np.array_equal(template, test):
            b1 = self._box(W, H, 0.15, 0.20, 0.24, 0.32)
            b2 = self._box(W, H, 0.55, 0.28, 0.66, 0.37)
            b3 = self._box(W, H, 0.30, 0.65, 0.37, 0.76)
            missing[b1["y1"]:b1["y2"], b1["x1"]:b1["x2"]] = True
            extra[b2["y1"]:b2["y2"], b2["x1"]:b2["x2"]] = True
            missing[b3["y1"]:b3["y2"], b3["x1"]:b3["x2"]] = True
            candidates = [
                self._candidate(f"C{id_start:04d}", b1, "missing_copper", 0.9123, 61.2, 185.0, 1.42),
                self._candidate(f"C{id_start + 1:04d}", b2, "extra_copper", 0.8421, 48.6, 160.0, 1.75),
                self._candidate(f"C{id_start + 2:04d}", b3, "missing_copper", 0.7136, 37.9, 132.0, 2.10),
            ]
        status = "ok" if candidates else "no_candidate"
        return _MockResult(
            status=status, reason_code=None, width=W, height=H,
            registration=self._registration(cfg), candidates=candidates, params=params,
            config_hash=self.config_hash(cfg),
            timing_ms={"total": 12.0, "registration": 2.0, "diff": 4.0, "postprocess": 5.0},
            warnings=[], aligned_test=aligned, diff_missing=missing, diff_extra=extra,
        )

    def propose_calibration(self, candidates, params, calibration_cfg):
        detect_cfg = params.get("detect", {}) if isinstance(params, dict) else {}
        old = float(detect_cfg.get("diff_threshold", DEFAULT_DETECT["diff_threshold"]))
        new = old + 10.0
        active_algo = [c for c in candidates if c.get("source") == "algorithm" and c.get("active") is True]
        ids = [c.get("id") for c in active_algo]
        removed = ids[1:2] if len(ids) >= 2 else ids[:1]
        kept = [cid for cid in ids if cid not in removed]
        round_no = active_algo[0].get("round") if active_algo else 1
        return {
            "base_config_hash": "",
            "round": round_no if round_no is not None else 1,
            "status": "ok",
            "message": f"【Mock 演示】可将差异阈值由 {old:g} 提高到 {new:g}：假驳回候选的峰值差异低于假确认候选。",
            "changes": {"diff_threshold": {"from": round(old, 4), "to": round(new, 4)}},
            "rationale": {"n_confirmed": 1, "n_rejected": 1, "n_pending": max(0, len(ids) - 2),
                          "lever": "diff_threshold", "mock": True},
            "predicted_effect": {"removed": removed, "kept_confirmed": kept, "at_risk": []},
        }


def create_mock_app(data_dir: Path | None = None):
    from pcbapp.api import create_app
    from pcbapp.tasks import Settings

    if data_dir is None:
        data_dir = Path(os.environ.get("PCB_MOCK_DATA_DIR", str(REPO_ROOT / "data-mock")))
    settings = Settings(
        data_dir=Path(data_dir),
        config_path=REPO_ROOT / "config" / "default.toml",
        web_dir=REPO_ROOT / "web",
    )
    return create_app(settings=settings, detector=FakeDetector())


def main() -> None:
    import logging
    import uvicorn

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    port = int(os.environ.get("PCB_MOCK_PORT", "8001"))
    host = os.environ.get("PCB_HOST", "127.0.0.1")
    uvicorn.run(create_mock_app(), host=host, port=port, workers=1)


if __name__ == "__main__":
    main()
