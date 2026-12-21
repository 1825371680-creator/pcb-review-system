import json
import shutil
from pathlib import Path

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from evaluate import iou
from pcbapp.api import create_app
from pcbapp.tasks import Settings
from pcbvision import DetectConfig, config_hash, detect_pair

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("bright", [False, True])
@pytest.mark.parametrize("missing", [False, True])
def test_native_pixel_evidence_and_micro_toggle(bright, missing):
    template = np.full((68, 108), 25 if missing else 230, np.uint8)
    if bright:
        template = 255 - template
    test = template.copy()
    delta = 64 if template[0, 0] == 25 else -64
    test[30:32, 60:62] = int(template[0, 0]) + delta
    cfg = DetectConfig(detect={"copper_is_bright": bright}, register={"enabled": False})
    assert detect_pair(template, test, cfg).status == "no_candidate"
    cfg.detect["micro_hints"] = True
    result = detect_pair(template, test, cfg, id_start=10)
    c, = result.candidates
    assert (c.id, c.core_bbox, c.area_px, c.peak_abs_diff) == ("C0010", (60, 30, 62, 32), 4, 64)
    assert c.bbox == (43, 13, 79, 49) and c.flags == ["micro_hint"]
    assert c.polarity == ("missing_copper" if missing else "extra_copper")
    assert (result.diff_missing if missing else result.diff_extra).sum() == 4
    cfg.detect["diff_threshold"] = 64
    assert detect_pair(template, test, cfg).status == "no_candidate"
    cfg.detect.update(diff_threshold=40, min_area_px=5)
    assert detect_pair(template, test, cfg).status == "no_candidate"


def test_strong_evidence_and_valid_border_on_rectangular_board():
    template = np.full((48, 96), 240, np.uint8)
    test = template.copy()
    test[24:26, 90:92] = 15
    test[:2, 45:47] = 15
    cfg = DetectConfig(detect={"micro_hints": True}, register={"enabled": False})
    result = detect_pair(template, test, cfg)
    c, = result.candidates
    assert c.area_px == 4 and c.flags == [] and c.core_bbox == (90, 24, 92, 26)
    assert c.bbox[2] == 96 and result.diff_extra.sum() == 4
    cfg.detect["max_candidates"] = 1
    test[24:26, 45:47] = 15
    gated = detect_pair(template, test, cfg)
    assert gated.reason_code == "TOO_MANY_CANDIDATES" and not gated.candidates


def test_historical_round_params_reproduce_hash():
    task = json.loads((ROOT / "data/tasks/T20261219-104604-cbeb4c/task.json").read_text(encoding="utf-8"))
    params = task["detection"]["params"]
    cfg = DetectConfig.from_dict(params)
    assert cfg.detect == params["detect"]
    assert config_hash(cfg) == task["detection"]["config_hash"] == "50ef4f4ddab39bf6"
    assert config_hash(DetectConfig(detect={"candidate_method": "legacy"})) == config_hash(cfg)


def test_real_api_samples_and_upload_hint(tmp_path):
    data = tmp_path / "data"
    shutil.copytree(ROOT / "data/samples", data / "samples")
    settings = Settings(data_dir=data, config_path=ROOT / "config/default.toml")
    index = json.loads((data / "samples/index.json").read_text(encoding="utf-8"))
    with TestClient(create_app(settings=settings)) as client:
        for sample in index["samples"]:
            if sample["sample_id"] not in {f"s{i:02}" for i in range(1, 11)}:
                continue
            response = client.post("/api/tasks/from-sample", json={"sample_id": sample["sample_id"]})
            assert response.status_code == 201
            task = response.json()
            assert task["status"] == sample["expected_status"]
            if sample["sample_id"] == "s04":
                short = (567, 338, 601, 373)
                edge, = [c for c in task["candidates"] if "connectivity" in c["flags"]]
                assert edge["area_px"] == 13 and edge["polarity"] == "extra_copper"
                assert iou(tuple(edge["bbox"][k] for k in ("x1", "y1", "x2", "y2")), short) > .77
        hinted = client.post("/api/tasks/from-sample", json={"sample_id": "s04", "micro_hints": True})
        assert hinted.json()["detection"]["params"]["detect"]["micro_hints"] is True
        t = np.full((96, 128), 230, np.uint8)
        t[16:80, 16:45] = 15
        image = t.copy()
        image[42, 30] += 64
        files = {k: (k+".png", cv2.imencode(".png", a)[1].tobytes(), "image/png")
                 for k, a in (("template", t), ("test", image))}
        task = client.post("/api/tasks", files=files, data={"micro_hints": "true"}).json()
        c, = task["candidates"]
        assert c["core_bbox"] == {"x1": 30, "y1": 42, "x2": 31, "y2": 43}
        assert c["flags"] == ["micro_hint"] and c["area_px"] == 1
        assert client.get("/api/tasks/"+task["task_id"]).json()["candidates"] == task["candidates"]
        regular = client.post("/api/tasks", files=files).json()
        assert regular["status"] == "no_candidate" and not regular["detection"]["params"]["detect"]["micro_hints"]
