"""配置加载、校验与配置哈希。

TOML 结构见 config/default.toml；字段语义见架构书 6.2 节。
"""

from __future__ import annotations

import copy
import hashlib
import json
import logging
import tomllib
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent.parent / "config" / "default.toml"

DEFAULTS: dict[str, dict[str, Any]] = {
    "detect": {
        "candidate_method": "topology_v1",
        "micro_hints": False,
        "copper_threshold": 128,
        "edge_tolerance_px": 4,
        "context_padding_px": 14,
        "min_review_side_px": 36,
        "copper_is_bright": False,
        "diff_threshold": 40.0,
        "smooth_ksize": 3,
        "min_area_px": 4,
        "max_area_px": 4000,
        "merge_gap_px": 1,
        "border_margin_px": 4,
        "polarity_mixed_ratio": 0.20,
        "close_ksize": 3,
        "use_illumination_correction": False,
        "score_weights": [0.4, 0.3, 0.3],
        "max_candidates": 300,
    },
    "register": {
        "ecc_downscale": 2,
        "min_phase_response": 0.30,
        "enabled": True,
        "highpass_sigma": 8.0,
        "min_shift_px": 0.5,
        "max_shift_px": 16.0,
        "shift_improve_margin": 0.01,
        "ecc_enabled": True,
        "ecc_trigger_score": 0.95,
        "ecc_motion": "euclidean",
        "ecc_max_iter": 50,
        "ecc_eps": 1e-4,
        "ecc_improve_margin": 0.005,
        "min_score": 0.60,
        "min_overlap_ratio": 0.80,
    },
    "calibration": {
        "min_confirmed": 1,
        "min_rejected": 2,
        "margin_frac": 0.10,
        "max_threshold_delta": 20.0,
    },
    "limits": {
        "max_upload_mb": 20,
        "max_image_pixels": 16000000,
        "min_image_side": 32,
    },
}

# 已保存任务的参数参与哈希，复筛时需按原字段集和原默认值重建。
_TOPOLOGY_KEYS = {"candidate_method", "micro_hints", "copper_threshold", "edge_tolerance_px",
                  "context_padding_px", "min_review_side_px"}
_LEGACY_DETECT = {k: v for k, v in DEFAULTS["detect"].items() if k not in _TOPOLOGY_KEYS}
_LEGACY_DETECT.update(min_area_px=12, merge_gap_px=2)
_NEW_REGISTER_KEYS = {"ecc_downscale", "min_phase_response"}
_OLD_REGISTER = {k: v for k, v in DEFAULTS["register"].items() if k not in _NEW_REGISTER_KEYS}

def _is_number(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _is_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _is_bool(v: Any) -> bool:
    return isinstance(v, bool)


def _check(cond: bool, key: str, msg: str) -> None:
    if not cond:
        raise ValueError(f"配置项 {key} 不合法：{msg}")


def _validate(cfg: dict[str, dict[str, Any]]) -> None:
    d = cfg["detect"]
    r = cfg["register"]
    c = cfg["calibration"]
    lim = cfg["limits"]

    if "candidate_method" in d:
        _check(d["candidate_method"] == "topology_v1", "detect.candidate_method", "应为 topology_v1 或 legacy")
        _check(_is_bool(d["micro_hints"]), "detect.micro_hints", "必须为布尔值")
        _check(_is_int(d["copper_threshold"]) and 1 <= d["copper_threshold"] <= 255,
               "detect.copper_threshold", "必须为 1 至 255 的整数")
        for key in ("edge_tolerance_px", "context_padding_px", "min_review_side_px"):
            _check(_is_int(d[key]) and d[key] >= 0, f"detect.{key}", "必须为非负整数")
    _check(_is_bool(d["copper_is_bright"]), "detect.copper_is_bright", "必须为布尔值")
    _check(_is_number(d["diff_threshold"]) and d["diff_threshold"] > 0, "detect.diff_threshold", "必须为大于 0 的数值")
    _check(_is_int(d["smooth_ksize"]) and d["smooth_ksize"] >= 1 and d["smooth_ksize"] % 2 == 1,
           "detect.smooth_ksize", "必须为正奇数")
    _check(_is_int(d["min_area_px"]) and d["min_area_px"] >= 1, "detect.min_area_px", "必须为不小于 1 的整数")
    _check(_is_int(d["max_area_px"]) and d["max_area_px"] > d["min_area_px"],
           "detect.max_area_px", "必须为大于 min_area_px 的整数")
    _check(_is_int(d["merge_gap_px"]) and d["merge_gap_px"] >= 0, "detect.merge_gap_px", "必须为不小于 0 的整数")
    _check(_is_int(d["border_margin_px"]) and d["border_margin_px"] >= 0,
           "detect.border_margin_px", "必须为不小于 0 的整数")
    _check(_is_number(d["polarity_mixed_ratio"]) and 0 <= d["polarity_mixed_ratio"] <= 1,
           "detect.polarity_mixed_ratio", "必须在 [0, 1] 内")
    _check(_is_int(d["close_ksize"]) and d["close_ksize"] >= 0 and (d["close_ksize"] == 0 or d["close_ksize"] % 2 == 1),
           "detect.close_ksize", "必须为 0 或正奇数")
    _check(_is_bool(d["use_illumination_correction"]), "detect.use_illumination_correction", "必须为布尔值")
    w = d["score_weights"]
    _check(isinstance(w, (list, tuple)) and len(w) == 3 and all(_is_number(x) and x >= 0 for x in w),
           "detect.score_weights", "必须为长度 3 的非负数值列表")
    _check(_is_int(d["max_candidates"]) and d["max_candidates"] >= 1, "detect.max_candidates", "必须为不小于 1 的整数")

    _check(_is_bool(r["enabled"]), "register.enabled", "必须为布尔值")
    if "ecc_downscale" in r:
        _check(_is_int(r["ecc_downscale"]) and r["ecc_downscale"] in (1, 2),
               "register.ecc_downscale", "必须为 1 或 2")
        _check(_is_number(r["min_phase_response"]) and 0 <= r["min_phase_response"] <= 1,
               "register.min_phase_response", "必须在 [0, 1] 内")
    _check(_is_number(r["highpass_sigma"]) and r["highpass_sigma"] > 0, "register.highpass_sigma", "必须大于 0")
    _check(_is_number(r["min_shift_px"]) and r["min_shift_px"] >= 0, "register.min_shift_px", "必须不小于 0")
    _check(_is_number(r["max_shift_px"]) and r["max_shift_px"] > 0, "register.max_shift_px", "必须大于 0")
    _check(_is_number(r["shift_improve_margin"]) and r["shift_improve_margin"] >= 0,
           "register.shift_improve_margin", "必须不小于 0")
    _check(_is_bool(r["ecc_enabled"]), "register.ecc_enabled", "必须为布尔值")
    _check(_is_number(r["ecc_trigger_score"]) and 0 <= r["ecc_trigger_score"] <= 1,
           "register.ecc_trigger_score", "必须在 [0, 1] 内")
    _check(r["ecc_motion"] in ("euclidean", "affine"), "register.ecc_motion", "必须为 'euclidean' 或 'affine'")
    _check(_is_int(r["ecc_max_iter"]) and r["ecc_max_iter"] >= 1, "register.ecc_max_iter", "必须为正整数")
    _check(_is_number(r["ecc_eps"]) and r["ecc_eps"] > 0, "register.ecc_eps", "必须大于 0")
    _check(_is_number(r["ecc_improve_margin"]) and r["ecc_improve_margin"] >= 0,
           "register.ecc_improve_margin", "必须不小于 0")
    _check(_is_number(r["min_score"]) and 0 <= r["min_score"] <= 1, "register.min_score", "必须在 [0, 1] 内")
    _check(_is_number(r["min_overlap_ratio"]) and 0 < r["min_overlap_ratio"] <= 1,
           "register.min_overlap_ratio", "必须在 (0, 1] 内")

    _check(_is_int(c["min_confirmed"]) and c["min_confirmed"] >= 0, "calibration.min_confirmed", "必须为不小于 0 的整数")
    _check(_is_int(c["min_rejected"]) and c["min_rejected"] >= 0, "calibration.min_rejected", "必须为不小于 0 的整数")
    _check(_is_number(c["margin_frac"]) and 0 <= c["margin_frac"] < 1, "calibration.margin_frac", "必须在 [0, 1) 内")
    _check(_is_number(c["max_threshold_delta"]) and c["max_threshold_delta"] > 0,
           "calibration.max_threshold_delta", "必须大于 0")

    _check(_is_number(lim["max_upload_mb"]) and lim["max_upload_mb"] > 0, "limits.max_upload_mb", "必须大于 0")
    _check(_is_int(lim["max_image_pixels"]) and lim["max_image_pixels"] >= 1, "limits.max_image_pixels", "必须为正整数")
    _check(_is_int(lim["min_image_side"]) and lim["min_image_side"] >= 1, "limits.min_image_side", "必须为正整数")


def _merge_section(name: str, given: dict[str, Any] | None, defaults: dict | None = None) -> dict[str, Any]:
    merged = copy.deepcopy(DEFAULTS[name] if defaults is None else defaults)
    if not given:
        return merged
    if not isinstance(given, dict):
        raise ValueError(f"配置段 [{name}] 必须为表（dict）")
    for k, v in given.items():
        if k in merged:
            if isinstance(merged[k], list) and isinstance(v, tuple):
                v = list(v)
            merged[k] = copy.deepcopy(v)
        else:
            logger.warning("忽略未知配置项 %s.%s", name, k)
    return merged


class DetectConfig:
    """四段生效配置：detect / register / calibration / limits。"""

    SECTIONS = ("detect", "register", "calibration", "limits")

    def __init__(self, detect: dict | None = None, register: dict | None = None,
                 calibration: dict | None = None, limits: dict | None = None):
        legacy = isinstance(detect, dict) and (
            detect.get("candidate_method") == "legacy" or
            (_LEGACY_DETECT.keys() <= detect.keys() and _TOPOLOGY_KEYS.isdisjoint(detect))
        )
        if legacy:
            self.detect = _merge_section("detect", {k: v for k, v in detect.items() if k != "candidate_method"},
                                         _LEGACY_DETECT)
        else:
            self.detect = _merge_section("detect", detect)
        # All historical task snapshots store a complete registration section.
        # Preserve its old hash and replay path even after a calibration change.
        old_register = (isinstance(register, dict) and register.keys() == _OLD_REGISTER.keys())
        if legacy and not (isinstance(register, dict) and _NEW_REGISTER_KEYS.intersection(register)):
            old_register = True
        self.register = _merge_section("register", register, _OLD_REGISTER if old_register else None)
        self.calibration = _merge_section("calibration", calibration)
        self.limits = _merge_section("limits", limits)
        _validate(self.to_dict())

    @classmethod
    def from_dict(cls, d: dict[str, Any] | None) -> "DetectConfig":
        d = d or {}
        if not isinstance(d, dict):
            raise ValueError("配置必须为 dict")
        for key in d:
            if key not in cls.SECTIONS:
                logger.warning("忽略未知配置段 %s", key)
        return cls(
            detect=d.get("detect"),
            register=d.get("register"),
            calibration=d.get("calibration"),
            limits=d.get("limits"),
        )

    @classmethod
    def from_toml(cls, path: str | Path) -> "DetectConfig":
        with open(path, "rb") as f:
            data = tomllib.load(f)
        return cls.from_dict(data)

    def to_dict(self) -> dict[str, dict[str, Any]]:
        return {
            "detect": copy.deepcopy(self.detect),
            "register": copy.deepcopy(self.register),
            "calibration": copy.deepcopy(self.calibration),
            "limits": copy.deepcopy(self.limits),
        }

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"DetectConfig(hash={config_hash(self)})"


def config_hash(cfg: DetectConfig) -> str:
    """sha256(canonical_json)[:16]；只含 detect 与 register 两段。"""
    payload = {"detect": cfg.detect, "register": cfg.register}
    text = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def load_default_config() -> DetectConfig:
    """读取仓库内 config/default.toml（每次重新读取，便于调参后无需重启）。"""
    return DetectConfig.from_toml(DEFAULT_CONFIG_PATH)
