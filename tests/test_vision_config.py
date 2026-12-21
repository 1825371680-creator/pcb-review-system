"""T18：配置加载、校验与配置哈希。"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

import pytest

from pcbvision import DetectConfig, config_hash
from pcbvision.config import DEFAULTS, DEFAULT_CONFIG_PATH

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_default_toml_matches_defaults():
    with open(DEFAULT_CONFIG_PATH, "rb") as f:
        toml_data = tomllib.load(f)
    for section, values in DEFAULTS.items():
        assert section in toml_data, f"default.toml 缺少配置段 [{section}]"
        for key, default in values.items():
            assert key in toml_data[section], f"default.toml 缺少 {section}.{key}"
            assert toml_data[section][key] == default, f"default.toml 中 {section}.{key} 与 DEFAULTS 不一致"
        extra = set(toml_data[section]) - set(values)
        assert not extra, f"default.toml 的 [{section}] 存在未在 DEFAULTS 声明的键：{extra}"


def test_from_toml_reads_default_file():
    cfg = DetectConfig.from_toml(REPO_ROOT / "config" / "default.toml")
    assert cfg.detect["diff_threshold"] == 40.0
    assert cfg.register["min_score"] == 0.60
    assert cfg.calibration["min_rejected"] == 2
    assert cfg.limits["max_upload_mb"] == 20


def test_from_dict_fills_missing():
    cfg = DetectConfig.from_dict({"detect": {"diff_threshold": 30.0}})
    assert cfg.detect["diff_threshold"] == 30.0
    assert cfg.detect["min_area_px"] == DEFAULTS["detect"]["min_area_px"]
    assert cfg.register == DEFAULTS["register"]
    assert cfg.calibration == DEFAULTS["calibration"]
    assert cfg.limits == DEFAULTS["limits"]
    cfg2 = DetectConfig.from_dict({})
    assert cfg2.to_dict() == DEFAULTS


def test_unknown_keys_ignored():
    cfg = DetectConfig.from_dict({"detect": {"no_such_key": 123}, "unknown_section": {"a": 1}})
    assert "no_such_key" not in cfg.detect
    assert cfg.to_dict() == DEFAULTS


@pytest.mark.parametrize(
    "section,key,value",
    [
        ("detect", "diff_threshold", "40"),
        ("detect", "diff_threshold", 0),
        ("detect", "diff_threshold", -5.0),
        ("detect", "smooth_ksize", 4),
        ("detect", "smooth_ksize", 0),
        ("detect", "min_area_px", 0),
        ("detect", "max_area_px", DEFAULTS["detect"]["min_area_px"]),
        ("detect", "candidate_method", "invalid"),
        ("detect", "edge_tolerance_px", -1),
        ("detect", "micro_hints", 1),
        ("detect", "merge_gap_px", -1),
        ("detect", "border_margin_px", -1),
        ("detect", "polarity_mixed_ratio", 1.5),
        ("detect", "close_ksize", 2),
        ("detect", "score_weights", [0.5, 0.5]),
        ("detect", "score_weights", [0.5, -0.1, 0.6]),
        ("detect", "max_candidates", 0),
        ("detect", "copper_is_bright", "true"),
        ("detect", "use_illumination_correction", 1),
        ("register", "highpass_sigma", 0),
        ("register", "min_shift_px", -0.1),
        ("register", "min_phase_response", 1.1),
        ("register", "min_phase_response", False),
        ("register", "ecc_downscale", 3),
        ("register", "ecc_downscale", True),
        ("register", "max_shift_px", 0),
        ("register", "ecc_motion", "homography"),
        ("register", "min_score", 1.2),
        ("register", "min_overlap_ratio", 0),
        ("register", "min_overlap_ratio", 1.5),
        ("register", "ecc_max_iter", 0),
        ("register", "ecc_eps", 0),
        ("register", "enabled", 1),
    ],
)
def test_invalid_values_raise(section, key, value):
    with pytest.raises(ValueError) as ei:
        DetectConfig.from_dict({section: {key: value}})
    assert key in str(ei.value) or section in str(ei.value)


def test_config_hash_properties():
    base = DetectConfig.from_dict({})
    h = config_hash(base)
    assert re.fullmatch(r"[0-9a-f]{16}", h)

    # calibration / limits 变化不影响哈希
    c1 = DetectConfig.from_dict({"calibration": {"min_rejected": 5}, "limits": {"max_upload_mb": 99}})
    assert config_hash(c1) == h

    # detect / register 变化影响哈希
    c2 = DetectConfig.from_dict({"detect": {"diff_threshold": 41.0}})
    assert config_hash(c2) != h
    c3 = DetectConfig.from_dict({"register": {"min_score": 0.61}})
    assert config_hash(c3) != h

    # 与键的书写顺序无关
    d_a = {"detect": {"diff_threshold": 30.0, "min_area_px": 8}, "register": {"enabled": False}}
    d_b = {"register": {"enabled": False}, "detect": {"min_area_px": 8, "diff_threshold": 30.0}}
    assert config_hash(DetectConfig.from_dict(d_a)) == config_hash(DetectConfig.from_dict(d_b))


def test_to_dict_is_deep_copy():
    cfg = DetectConfig.from_dict({})
    d = cfg.to_dict()
    d["detect"]["diff_threshold"] = 999.0
    d["detect"]["score_weights"].append(1.0)
    assert cfg.detect["diff_threshold"] == 40.0
    assert len(cfg.detect["score_weights"]) == 3
