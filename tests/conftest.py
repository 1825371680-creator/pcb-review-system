"""C 部分公共夹具：可控假检测器、TestClient、真实算法 TestClient、marker 注册。

本文件同时服务 A/B/C 的测试收集：注册 p1 与 dataset 标记；没有 DEEPPCB_ROOT
时自动跳过 dataset 测试，测试本身不访问网络、不依赖真实数据集。
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from pcbapp.api import create_app  # noqa: E402
from pcbapp.tasks import Settings  # noqa: E402


DEFAULTS_DETECT = {
    "copper_is_bright": True, "diff_threshold": 40.0, "smooth_ksize": 3,
    "min_area_px": 12, "max_area_px": 4000, "merge_gap_px": 2,
    "border_margin_px": 4, "polarity_mixed_ratio": 0.20, "close_ksize": 3,
    "use_illumination_correction": False, "score_weights": [0.4, 0.3, 0.3],
    "max_candidates": 300,
}
DEFAULTS_REGISTER = {
    "enabled": True, "highpass_sigma": 8.0, "min_shift_px": 0.5, "max_shift_px": 16.0,
    "shift_improve_margin": 0.01, "ecc_enabled": True, "ecc_trigger_score": 0.95,
    "ecc_motion": "euclidean", "ecc_max_iter": 50, "ecc_eps": 1e-4,
    "ecc_improve_margin": 0.005, "min_score": 0.60, "min_overlap_ratio": 0.80,
}
DEFAULTS_CALIBRATION = {"min_confirmed": 1, "min_rejected": 2, "margin_frac": 0.10, "max_threshold_delta": 20.0}
DEFAULTS_LIMITS = {"max_upload_mb": 20, "max_image_pixels": 16000000, "min_image_side": 32}


def pytest_configure(config):
    config.addinivalue_line("markers", "dataset: 需要真实 DeepPCB 数据集（无 DEEPPCB_ROOT 自动跳过）")
    config.addinivalue_line("markers", "p1: P1 增强能力（校准提案、复筛或 A 的 P1 校准测试）")


def pytest_collection_modifyitems(config, items):
    if os.environ.get("DEEPPCB_ROOT"):
        return
    skip_marker = pytest.mark.skip(reason="未设置 DEEPPCB_ROOT，跳过需要真实数据集的测试")
    for item in items:
        if "dataset" in item.keywords:
            item.add_marker(skip_marker)


def make_png(width: int = 160, height: int = 120, value: int = 40, seed: int = 0) -> bytes:
    """生成真实可解码的确定性灰度 PNG 字节（用于上传/mock 测试）。"""
    rng = np.random.default_rng(seed)
    img = np.full((height, width), value, dtype=np.uint8)
    # 画几条亮线，使不同 seed 的图内容不同但仍易压缩。
    for i in range(4):
        y = int(rng.integers(4, max(5, height - 6)))
        x1 = int(rng.integers(4, max(5, width - 12)))
        cv2.line(img, (x1, y), (min(width - 4, x1 + max(8, width // 3)), y), 205, 3)
    ok, buf = cv2.imencode(".png", img)
    assert ok
    return buf.tobytes()


def make_board_png(size: int = 640, seed: int = 0) -> tuple[bytes, bytes, tuple[int, int, int, int]]:
    """用 A 的合成图生成器生成一对“模板 + 缺铜缺陷”的真实测试图；返回 PNG 字节与缺陷框。"""
    tests_dir = str(Path(__file__).resolve().parent)
    if tests_dir not in sys.path:
        sys.path.insert(0, tests_dir)
    from vision_fixtures import BG, erase_rect, make_board_with_target

    # make_board_with_target 返回 (img, target_bbox)。target_bbox 位于亮铜焊盘内部，
    # 在其中擦除一块背景则待检图相对模板缺铜。
    img, target = make_board_with_target(seed=seed, size=size)
    x1, y1, x2, y2 = target
    # 取目标中心至少 16×16 的小块作为确定的缺铜区域。
    cx, cy = (x1 + x2) // 2, (y1 + y2) // 2
    box = (cx - 8, cy - 8, cx + 8, cy + 8)
    # 用 A 提供的 erase_rect 涂背景；它使用与生成器相同的 BG 值。
    test = erase_rect(img, box, value=BG)
    ok1, b1 = cv2.imencode(".png", 255 - img)
    ok2, b2 = cv2.imencode(".png", 255 - test)
    assert ok1 and ok2
    return b1.tobytes(), b2.tobytes(), box


class FakeImageError(Exception):
    def __init__(self, code: str, message: str, details: dict | None = None):
        self.code = code
        self.message = message
        self.details = details or {}
        super().__init__(message)


def _fake_config(detect=None, register=None, calibration=None, limits=None):
    return SimpleNamespace(
        detect={**copy.deepcopy(DEFAULTS_DETECT), **copy.deepcopy(detect or {})},
        register={**copy.deepcopy(DEFAULTS_REGISTER), **copy.deepcopy(register or {})},
        calibration={**copy.deepcopy(DEFAULTS_CALIBRATION), **copy.deepcopy(calibration or {})},
        limits={**copy.deepcopy(DEFAULTS_LIMITS), **copy.deepcopy(limits or {})},
    )


class FakeResult:
    """同时具备 to_dict() 与三个数组属性的轻量结果；不导入 pcbvision。"""

    def __init__(self, payload: dict, aligned_test, diff_missing, diff_extra):
        self._payload = payload
        self.status = payload["status"]
        self.reason_code = payload["reason_code"]
        self.aligned_test = aligned_test
        self.diff_missing = diff_missing
        self.diff_extra = diff_extra

    def to_dict(self):
        return copy.deepcopy(self._payload)


class ControlledFakeDetector:
    """测试用假检测器：可控制候选、状态、异常，以及复筛轮结果。"""

    defer_config_load = False

    def __init__(self, **kwargs):
        self.config = _fake_config(**kwargs)
        self.fail_config = False
        self.raise_detection = False
        self.detect_calls: list[dict[str, Any]] = []
        self.config_from_dict_calls: list[dict[str, Any]] = []
        self.propose_result: dict[str, Any] = {
            "base_config_hash": "",
            "round": 1,
            "status": "ok",
            "message": "可将差异阈值由 40 提高到 55：虚假例的峰值差异低于真确认候选。",
            "changes": {"diff_threshold": {"from": 40.0, "to": 55.0}},
            "rationale": {"n_confirmed": 1, "n_rejected": 2, "n_pending": 2, "lever": "diff_threshold"},
            "predicted_effect": {"removed": ["C0004", "C0005"], "kept_confirmed": ["C0001"], "at_risk": []},
        }
        self.propose_raises = False
        self.propose_calls: list[dict[str, Any]] = []
        self.default_candidates = [
            {"polarity": "missing_copper", "score": 0.9521, "area_px": 128, "mean_abs_diff": 74.25,
             "peak_abs_diff": 184.0, "elongation": 1.75, "fill_ratio": 0.85, "flags": []},
            {"polarity": "extra_copper", "score": 0.8342, "area_px": 96, "mean_abs_diff": 61.5,
             "peak_abs_diff": 152.0, "elongation": 2.1, "fill_ratio": 0.72, "flags": []},
            {"polarity": "mixed", "score": 0.7321, "area_px": 70, "mean_abs_diff": 51.25,
             "peak_abs_diff": 121.5, "elongation": 1.3, "fill_ratio": 0.64, "flags": ["large_region"]},
            {"polarity": "missing_copper", "score": 0.6212, "area_px": 48, "mean_abs_diff": 42.75,
             "peak_abs_diff": 88.25, "elongation": 1.15, "fill_ratio": 0.55, "flags": []},
            {"polarity": "extra_copper", "score": 0.5123, "area_px": 30, "mean_abs_diff": 33.5,
             "peak_abs_diff": 55.75, "elongation": 1.05, "fill_ratio": 0.41, "flags": []},
        ]
        # 每个测试可改这些开关。
        self.status = "ok"
        self.reason_code = None
        self.candidates = copy.deepcopy(self.default_candidates)
        self.rescreen_status = "ok"
        self.rescreen_reason_code = None
        self.rescreen_candidates = [
            {"polarity": "extra_copper", "score": 0.8123, "area_px": 88, "mean_abs_diff": 57.25,
             "peak_abs_diff": 131.0, "elongation": 1.6, "fill_ratio": 0.77, "flags": []},
            {"polarity": "missing_copper", "score": 0.6912, "area_px": 55, "mean_abs_diff": 45.5,
             "peak_abs_diff": 99.0, "elongation": 1.2, "fill_ratio": 0.61, "flags": []},
        ]
        self.rescreen_raises = False
        self._next_is_rescreen = False
        self.last_detected_size: tuple[int, int] | None = None

    # ---- config
    def load_config(self, path):
        if self.fail_config:
            raise RuntimeError("config file is unreadable")
        return copy.deepcopy(self.config)

    def config_from_dict(self, params):
        self.config_from_dict_calls.append(copy.deepcopy(params))
        self._next_is_rescreen = True
        return _fake_config(
            detect=params.get("detect"), register=params.get("register"),
            calibration=self.config.calibration, limits=self.config.limits,
        )

    def config_hash(self, cfg):
        payload = {"detect": cfg.detect, "register": cfg.register}
        text = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
        return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]

    # ---- images
    def load_image(self, path):
        raw = Path(path).read_bytes()
        if not raw:
            raise FakeImageError("IMAGE_DECODE_FAILED", "empty image")
        arr = cv2.imdecode(np.frombuffer(raw, dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
        if arr is None or arr.size == 0:
            raise FakeImageError("IMAGE_DECODE_FAILED", "invalid image")
        return np.ascontiguousarray(arr, dtype=np.uint8)

    # ---- detection
    @staticmethod
    def _bbox(index: int, width: int, height: int) -> dict[str, int]:
        # 固定像素布局，均在测试用 64×64 及以上图像内。
        positions = [(8 + i * 6, 8 + i * 3, 18 + i * 6, 17 + i * 3) for i in range(8)]
        x1, y1, x2, y2 = positions[index % len(positions)]
        return {"x1": max(0, min(width - 3, x1)), "y1": max(0, min(height - 3, y1)),
                "x2": max(3, min(width, x2)), "y2": max(3, min(height, y2))}

    def _payload(self, templates, id_start, status, reason_code, cfg, width, height):
        raw_cands: list[dict[str, Any]] = []
        missing = np.zeros((height, width), dtype=bool)
        extra = np.zeros((height, width), dtype=bool)
        if status == "ok":
            for i, tmpl in enumerate(templates):
                b = self._bbox(i, width, height)
                c = {
                    "id": f"C{id_start + i:04d}", "bbox": b,
                    "polarity": tmpl["polarity"], "score": round(float(tmpl["score"]), 4),
                    "area_px": int(tmpl["area_px"]), "mean_abs_diff": round(float(tmpl["mean_abs_diff"]), 4),
                    "peak_abs_diff": round(float(tmpl["peak_abs_diff"]), 4),
                    "elongation": round(float(tmpl["elongation"]), 4),
                    "fill_ratio": round(float(tmpl["fill_ratio"]), 4),
                    "flags": list(tmpl.get("flags", [])),
                }
                raw_cands.append(c)
                if tmpl["polarity"] in ("missing_copper", "mixed"):
                    missing[b["y1"]:b["y2"], b["x1"]:b["x2"]] = True
                if tmpl["polarity"] in ("extra_copper", "mixed"):
                    extra[b["y1"]:b["y2"], b["x1"]:b["x2"]] = True
        payload = {
            "status": status,
            "reason_code": reason_code if status == "registration_failed" else None,
            "image_size": {"width": int(width), "height": int(height)},
            "registration": {
                "performed": True, "method": "identity", "transform_type": "identity",
                "matrix": [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]],
                "score": 0.9876, "overlap_ratio": 1.0,
            },
            "candidates": raw_cands,
            "params": {"detect": copy.deepcopy(cfg.detect), "register": copy.deepcopy(cfg.register)},
            "config_hash": self.config_hash(cfg),
            "timing_ms": {"total": 23.4, "registration": 4.5, "diff": 6.7, "postprocess": 8.9},
            "warnings": [],
        }
        return payload

    def detect_pair(self, template, test, cfg, *, id_start: int = 1):
        is_rescreen = self._next_is_rescreen or id_start > 1
        self._next_is_rescreen = False
        height, width = int(template.shape[0]), int(template.shape[1])
        self.last_detected_size = (width, height)
        self.detect_calls.append({"id_start": id_start, "rescreen": is_rescreen, "size": (width, height)})
        aligned = np.ascontiguousarray(test.copy(), dtype=np.uint8)
        if is_rescreen:
            if self.rescreen_raises:
                raise RuntimeError("simulated rescreen crash with /secret/path")
            status = self.rescreen_status
            templates = self.rescreen_candidates if status == "ok" else []
            payload = self._payload(templates, id_start, status, self.rescreen_reason_code, cfg, width, height)
        else:
            if self.raise_detection:
                raise RuntimeError("simulated detector crash with C:\\secret\\stack.py")
            status = self.status
            templates = self.candidates if status == "ok" else []
            payload = self._payload(templates, id_start, status, self.reason_code, cfg, width, height)
        shape = (height, width)
        missing = np.zeros(shape, dtype=bool)
        extra = np.zeros(shape, dtype=bool)
        if payload["status"] == "ok":
            for i, raw in enumerate(payload["candidates"]):
                b = raw["bbox"]
                if raw["polarity"] in ("missing_copper", "mixed"):
                    missing[b["y1"]:b["y2"], b["x1"]:b["x2"]] = True
                if raw["polarity"] in ("extra_copper", "mixed"):
                    extra[b["y1"]:b["y2"], b["x1"]:b["x2"]] = True
        return FakeResult(payload, aligned, missing, extra)

    # ---- P1
    def propose_calibration(self, candidates, params, calibration_cfg):
        self.propose_calls.append({"candidates": copy.deepcopy(candidates), "params": copy.deepcopy(params),
                                   "calibration_cfg": copy.deepcopy(calibration_cfg)})
        if self.propose_raises:
            raise NotImplementedError("A P1 not delivered")
        out = copy.deepcopy(self.propose_result)
        # 后端必须覆盖的字段故意返回错误值，验证后端以任务状态为准。
        out["base_config_hash"] = "algorithm-value-must-be-overridden"
        return out


@pytest.fixture
def fake_detector() -> ControlledFakeDetector:
    return ControlledFakeDetector()


@pytest.fixture
def client(tmp_path, fake_detector):
    settings = Settings(
        data_dir=tmp_path / "data",
        config_path=tmp_path / "config" / "fake.toml",
        web_dir=tmp_path / "web-not-present",
    )
    application = create_app(settings=settings, detector=fake_detector)
    with TestClient(application) as test_client:
        yield test_client


@pytest.fixture
def real_client(tmp_path):
    try:
        import pcbvision  # noqa: F401
    except ImportError:
        pytest.skip("pcbvision 不可导入，跳过真实算法集成测试")
    settings = Settings(
        data_dir=tmp_path / "data",
        config_path=REPO_ROOT / "config" / "default.toml",
        web_dir=tmp_path / "web-not-present",
    )
    application = create_app(settings=settings, detector=None)
    with TestClient(application) as test_client:
        yield test_client


@pytest.fixture
def make_upload():
    def upload(client, template_bytes=None, test_bytes=None, template_name="template.png",
               test_name="test.png", name=None, content_type="image/png"):
        files = []
        if template_bytes is not None:
            files.append(("template", (template_name, template_bytes, content_type)))
        if test_bytes is not None:
            files.append(("test", (test_name, test_bytes, content_type)))
        data = {} if name is None else {"name": name}
        return client.post("/api/tasks", files=files or None, data=data)

    return upload
