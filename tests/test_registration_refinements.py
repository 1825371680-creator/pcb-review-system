import json
from pathlib import Path

import cv2
import numpy as np
import pytest

from pcbvision import DetectConfig, config_hash
from pcbvision.register import IDENTITY, _ecc_matrix, register

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("shape, solver_shape", [((97, 141), (48, 70)), ((61, 85), (61, 85))])
@pytest.mark.parametrize("motion", [cv2.MOTION_EUCLIDEAN, cv2.MOTION_AFFINE])
def test_ecc_coordinate_roundtrip(monkeypatch, shape, solver_shape, motion):
    image = np.zeros(shape, np.float32)
    warp = cv2.getRotationMatrix2D((43, 38), 4.5, 1.0)
    if motion == cv2.MOTION_AFFINE:
        warp[0, 1] += .03
    initial = cv2.invertAffineTransform(warp)

    def solver(t, p, seed, mode, *args):
        assert t.shape == p.shape == solver_shape and mode == motion
        expected = warp.copy()
        if shape != solver_shape:
            # Origin in solver coordinates corresponds to the full pixel center (.5, .5).
            expected[:, 2] = (warp @ np.array([.5, .5, 1]) - .5) / 2
        np.testing.assert_allclose(seed, expected, atol=1e-6)
        return .99, seed

    monkeypatch.setattr(cv2, "findTransformECC", solver)
    np.testing.assert_allclose(_ecc_matrix(image, image, initial, motion, (3, 50, .0001), 2),
                               initial, atol=1e-6)


@pytest.mark.parametrize("dx,dy", [(4, -3), (-2, 5)])
def test_phase_direction_on_asymmetric_texture(dx, dy):
    rng = np.random.default_rng(17)
    t = rng.integers(0, 256, (128, 192), dtype=np.uint8)
    p = np.roll(t, (dy, dx), axis=(0, 1))
    result = register(t, p, DetectConfig(register={"ecc_enabled": False}).register, 4)
    assert result["ok"] and result["method"] == "phase_translation"
    np.testing.assert_allclose(result["matrix"][:, 2], [-dx, -dy], atol=.3)


@pytest.mark.parametrize("model", ["euclidean", "affine"])
def test_real_ecc_on_odd_rectangular_image(model):
    rng = np.random.default_rng(42)
    h, w = 195, 273
    t = cv2.GaussianBlur(rng.integers(0, 256, (h, w), dtype=np.uint8), (5, 5), 1.2)
    forward = cv2.getRotationMatrix2D((w / 2, h / 2), 1.5, 1)
    forward[:, 2] += [2.4, -1.3]
    if model == "affine":
        forward[0, 1] += .008
    p = cv2.warpAffine(t, forward, (w, h), borderMode=cv2.BORDER_REFLECT101)
    result = register(t, p, DetectConfig(register={"ecc_motion": model}).register, 4)
    assert result["ok"] and result["method"] == "ecc_" + model
    points = np.float64([[35, 44, 1], [190, 60, 1], [170, 140, 1]]).T
    mapped = result["matrix"] @ np.vstack((forward @ points, np.ones(3)))
    np.testing.assert_allclose(mapped, points[:2], atol=.4)


def test_low_response_overflow_requires_unambiguous_local_support(monkeypatch):
    rng = np.random.default_rng(33)
    unique = rng.integers(0, 256, (128, 192), dtype=np.uint8)
    tile = rng.integers(0, 256, (8, 8), dtype=np.uint8)
    repeated = np.tile(tile, (16, 24))
    monkeypatch.setattr(cv2, "phaseCorrelate", lambda *args: ((80., 0.), .05))
    cfg = DetectConfig().register
    recovered = register(unique, unique, cfg, 4)
    assert recovered["ok"] and recovered["warnings"] == ["PHASE_UNRELIABLE"]
    assert np.array_equal(recovered["matrix"], IDENTITY)
    gated = register(repeated, np.roll(repeated, 80, axis=1), cfg, 4)
    assert not gated["ok"] and gated["reason_code"] == "LOW_SHIFT_OVERFLOW"
    assert not register(unique, unique, {**cfg, "min_phase_response": 0})["ok"]
    monkeypatch.setattr(cv2, "phaseCorrelate", lambda *args: ((80., 0.), .75))
    assert not register(unique, unique, cfg)["ok"]


def test_pre_update_topology_config_preserves_hash_and_gate(monkeypatch):
    old = json.loads((ROOT/"data/eval/test_topology.json").read_text(encoding="utf-8"))
    cfg = DetectConfig.from_dict(old["params"])
    assert cfg.register == old["params"]["register"]
    assert config_hash(cfg) == old["config_hash"] == "968cbac97d0c4fa4"
    img = np.random.default_rng(33).integers(0, 256, (128, 192), dtype=np.uint8)
    monkeypatch.setattr(cv2, "phaseCorrelate", lambda *args: ((80., 0.), .05))
    assert not register(img, img, cfg.register)["ok"]
