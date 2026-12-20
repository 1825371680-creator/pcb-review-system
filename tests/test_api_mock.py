"""独立 Mock 服务测试：伪检测器、P1 演示行为、无 pcbvision 时可降级运行。"""

from __future__ import annotations

import sys

from fastapi.testclient import TestClient

from conftest import make_png
from pcbapp.api import create_app
from pcbapp.tasks import Settings
from scripts.mock_server import FakeDetector, create_mock_app


def _upload(client, tpl, test):
    return client.post("/api/tasks", files={
        "template": ("模板.png", tpl, "image/png"),
        "test": ("待检.png", test, "image/png"),
    })


def test_mock_server_three_candidates_no_candidate_and_p1_demo(tmp_path):
    app = create_mock_app(data_dir=tmp_path / "data-mock")
    with TestClient(app) as c:
        assert app.state.settings.data_dir == tmp_path / "data-mock"
        health = c.get("/api/health")
        assert health.status_code == 200 and health.json()["status"] == "ok"
        assert len(health.json()["config_hash"]) == 16
        r = _upload(c, make_png(seed=701), make_png(seed=702))
        assert r.status_code == 201, r.text
        task = r.json()
        assert task["status"] == "ok" and task["name"] == "模板"
        assert len(task["candidates"]) == 3
        assert [x["polarity"] for x in task["candidates"]] == ["missing_copper", "extra_copper", "missing_copper"]
        assert [x["id"] for x in task["candidates"]] == ["C0001", "C0002", "C0003"]
        assert [x["score"] for x in task["candidates"]] == [0.9123, 0.8421, 0.7136]
        assert task["next_candidate_seq"] == 4
        # 假掩膜：两个缺铜矩形、一个多余铜矩形。
        import cv2
        import numpy as np
        for kind, expected_boxes in (
            ("diff_missing", task["candidates"][0]["bbox"]),
            ("diff_extra", task["candidates"][1]["bbox"]),
        ):
            rr = c.get(f"/api/tasks/{task['task_id']}/images/{kind}")
            assert rr.status_code == 200
            arr = cv2.imdecode(np.frombuffer(rr.content, np.uint8), cv2.IMREAD_UNCHANGED)
            assert arr.shape == (120, 160) and set(np.unique(arr).tolist()) == {0, 255}
            assert arr[int(expected_boxes["y1"]):int(expected_boxes["y2"]), int(expected_boxes["x1"]):int(expected_boxes["x2"])].min() == 255
        # 相同图像 → no_candidate，仍有配准图端点可读。
        same = make_png(seed=703)
        r = _upload(c, same, same)
        assert r.status_code == 201
        zero = r.json()
        assert zero["status"] == "no_candidate" and zero["candidates"] == []
        assert zero["images"]["aligned_test_url"] is not None
        assert c.get(f"/api/tasks/{zero['task_id']}/images/aligned_test").status_code == 200
        for kind in ("diff_missing", "diff_extra"):
            arr = cv2.imdecode(np.frombuffer(c.get(f"/api/tasks/{zero['task_id']}/images/{kind}").content, np.uint8), cv2.IMREAD_UNCHANGED)
            assert not np.any(arr)
        # 完整走一遍 Mock 的复核 → 提案 → 复筛演示。
        tid = task["task_id"]
        rev = task["revision"]
        for cid, status, dtype in (("C0001", "confirmed", "open"), ("C0002", "rejected", None), ("C0003", "rejected", None)):
            review = {"status": status}
            if dtype:
                review["defect_type"] = dtype
            rr = c.patch(f"/api/tasks/{tid}/candidates/{cid}", json={"expected_revision": rev, "review": review})
            assert rr.status_code == 200, rr.text
            rev = rr.json()["revision"]
        rr = c.post(f"/api/tasks/{tid}/calibration/propose", json={"expected_revision": rev})
        assert rr.status_code == 200, rr.text
        rev = rr.json()["revision"]
        prop = rr.json()["proposal"]
        assert prop["proposal_id"] == "P-1" and prop["status"] == "ok"
        assert prop["changes"] == {"diff_threshold": {"from": 40.0, "to": 50.0}}
        assert prop["predicted_effect"]["removed"] == ["C0002"]
        assert prop["predicted_effect"]["kept_confirmed"] == ["C0001", "C0003"]
        rr = c.post(f"/api/tasks/{tid}/rescreen", json={"expected_revision": rev, "proposal_id": "P-1"})
        assert rr.status_code == 200, rr.text
        fresh = rr.json()
        assert fresh["status"] == "ok" and fresh["detection"]["round"] == 2
        assert [x["id"] for x in fresh["candidates"]] == ["C0001", "C0002", "C0003", "C0004"]
        assert [x["active"] for x in fresh["candidates"]] == [False, False, False, True]
        assert fresh["candidates"][-1]["polarity"] == "extra_copper" and fresh["candidates"][-1]["round"] == 2
        assert fresh["counts"] == {"active_total": 1, "pending": 1, "confirmed": 0, "rejected": 0, "manual": 0, "inactive": 3}
        # Mock 数据只写指定的 data-mock 目录。
        assert (tmp_path / "data-mock" / "tasks" / tid / "task.json").is_file()
        assert not (tmp_path / "data").exists()


def test_mock_runs_without_pcbvision_installed(tmp_path, monkeypatch):
    # 模拟 A 尚未交付/无法导入：即使真实 pcbvision 已在本进程加载过，也令其导入失败。
    monkeypatch.setitem(sys.modules, "pcbvision", None)
    detector = FakeDetector()
    cfg = detector.load_config(tmp_path / "does-not-exist.toml")
    assert cfg.detect["diff_threshold"] == 40.0 and cfg.calibration["min_rejected"] == 2
    assert len(detector.config_hash(cfg)) == 16
    settings = Settings(data_dir=tmp_path / "mock-only-data", config_path=tmp_path / "does-not-exist.toml",
                        web_dir=tmp_path / "no-web")
    app = create_app(settings=settings, detector=detector)
    with TestClient(app) as c:
        health = c.get("/api/health")
        assert health.status_code == 200 and health.json()["status"] == "ok" and health.json()["config_hash"] != ""
        r = _upload(c, make_png(seed=711), make_png(seed=712))
        assert r.status_code == 201, r.text
        task = r.json()
        assert task["status"] == "ok" and len(task["candidates"]) == 3
        rev = task["revision"]
        rr = c.post(f"/api/tasks/{task['task_id']}/calibration/propose", json={"expected_revision": rev})
        assert rr.status_code == 200 and rr.json()["proposal"]["status"] == "ok"
        rev = rr.json()["revision"]
        rr = c.post(f"/api/tasks/{task['task_id']}/rescreen", json={"expected_revision": rev, "proposal_id": "P-1"})
        assert rr.status_code == 200, rr.text
        assert rr.json()["detection"]["params"]["detect"]["diff_threshold"] == 50.0
        assert rr.json()["candidates"][-1]["id"] == "C0004"
        # 走真实后端的导出与复核代码。
        assert c.get(f"/api/tasks/{task['task_id']}/export.csv").status_code == 200
    # 测试结束后 monkeypatch 自动恢复 sys.modules。
