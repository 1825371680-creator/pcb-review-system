"""架构书 6.4–6.7 机器化契约检查（任务书 C：C17）与真实算法集成（C18）。"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from datetime import datetime

import cv2
import numpy as np
import pytest

from conftest import make_board_png, make_png
from pcbapp.export import CSV_HEADERS, build_csv
from pcbapp.schemas import DEFECT_TYPES, POLARITIES, REVIEW_STATUSES
from pcbapp.tasks import compute_counts


TOP_KEYS = {
    "schema_version", "task_id", "name", "created_at", "updated_at", "revision", "status",
    "status_detail", "images", "registration", "detection", "next_candidate_seq",
    "candidates", "calibration", "counts",
}
STATUSES = {"ok", "no_candidate", "registration_failed", "error"}
SOURCES = {"algorithm", "manual"}
POLARITY_VALUES = {"missing_copper", "extra_copper", "mixed", "unknown"}


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_num(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _iso(value) -> datetime:
    assert isinstance(value, str) and value
    parsed = datetime.fromisoformat(value)
    assert parsed.tzinfo is not None, f"timestamp must carry timezone: {value}"
    # 秒精度：不能带小数秒。
    assert "." not in value
    return parsed


def assert_counts_task(task: dict) -> None:
    counts = task["counts"]
    assert isinstance(counts, dict)
    assert set(counts) == {"active_total", "pending", "confirmed", "rejected", "manual", "inactive"}
    assert all(_is_int(v) and v >= 0 for v in counts.values())
    assert counts == compute_counts(task["candidates"])
    assert "counts" not in json.dumps({k: v for k, v in task.items() if k != "counts"})
    # 独立重算（不复用被测 compute_counts 的实现细节）。
    active = [c for c in task["candidates"] if c["active"] is True]
    assert counts["active_total"] == len(active)
    assert counts["pending"] == sum(c["review"]["status"] == "pending" for c in active)
    assert counts["confirmed"] == sum(c["review"]["status"] == "confirmed" for c in active)
    assert counts["rejected"] == sum(c["review"]["status"] == "rejected" for c in active)
    assert counts["manual"] == sum(c["source"] == "manual" for c in active)
    assert counts["inactive"] == len(task["candidates"]) - len(active)
    assert counts["active_total"] == counts["pending"] + counts["confirmed"] + counts["rejected"]


def assert_candidate_contract(c: dict, task: dict, round_no: int) -> None:
    assert isinstance(c, dict)
    keys = {
        "id", "source", "round", "active", "bbox", "polarity", "score", "area_px",
        "mean_abs_diff", "peak_abs_diff", "elongation", "fill_ratio", "flags", "review",
        "created_at", "updated_at",
    }
    if c["source"] == "algorithm" and task["detection"]["params"]["detect"].get("candidate_method") == "topology_v1":
        keys.add("core_bbox")
        core, box = c["core_bbox"], c["bbox"]
        assert box["x1"] <= core["x1"] < core["x2"] <= box["x2"]
        assert box["y1"] <= core["y1"] < core["y2"] <= box["y2"]
    assert set(c) == keys
    assert isinstance(c["id"], str) and re.fullmatch(r"C\d{4,}", c["id"])
    assert c["source"] in SOURCES
    assert isinstance(c["active"], bool)
    bbox = c["bbox"]
    assert isinstance(bbox, dict) and set(bbox) == {"x1", "y1", "x2", "y2"}
    assert all(_is_int(v) for v in bbox.values())
    W, H = task["images"]["template"]["width"], task["images"]["template"]["height"]
    assert 0 <= bbox["x1"] < bbox["x2"] <= W and 0 <= bbox["y1"] < bbox["y2"] <= H
    assert c["polarity"] in POLARITY_VALUES
    assert isinstance(c["flags"], list) and all(isinstance(f, str) for f in c["flags"])
    created, updated = _iso(c["created_at"]), _iso(c["updated_at"])
    assert updated >= created
    if c["source"] == "algorithm":
        assert _is_int(c["round"]) and 1 <= c["round"] <= round_no
        assert c["polarity"] in {"missing_copper", "extra_copper", "mixed"}
        assert _is_num(c["score"]) and 0.0 <= c["score"] <= 1.0
        assert _is_int(c["area_px"]) and c["area_px"] > 0
        for key in ("mean_abs_diff", "peak_abs_diff", "elongation", "fill_ratio"):
            assert _is_num(c[key]), key
        assert c["elongation"] >= 1.0 and 0.0 <= c["fill_ratio"] <= 1.0
    else:
        assert c["round"] is None and c["polarity"] == "unknown"
        for key in ("score", "area_px", "mean_abs_diff", "peak_abs_diff", "elongation", "fill_ratio"):
            assert c[key] is None, key
        # 人工候选恒为 active。
        assert c["active"] is True
    review = c["review"]
    assert isinstance(review, dict) and set(review) == {"status", "defect_type", "note", "reviewer", "reviewed_at"}
    assert review["status"] in REVIEW_STATUSES
    assert isinstance(review["note"], str) and len(review["note"]) <= 500
    assert isinstance(review["reviewer"], str) and len(review["reviewer"]) <= 50
    if review["status"] == "pending":
        assert review["defect_type"] is None and review["reviewed_at"] is None
    elif review["status"] == "rejected":
        assert review["defect_type"] is None and review["reviewed_at"] is not None
        _iso(review["reviewed_at"])
    else:
        assert review["defect_type"] in DEFECT_TYPES and review["reviewed_at"] is not None
        _iso(review["reviewed_at"])


def assert_proposal_contract(p: dict, task: dict) -> None:
    assert isinstance(p, dict)
    required = {"proposal_id", "base_revision", "base_config_hash", "round", "status", "message", "changes",
                "rationale", "predicted_effect", "applied", "applied_at"}
    assert required <= set(p)
    assert isinstance(p["proposal_id"], str) and re.fullmatch(r"P-\d+", p["proposal_id"])
    assert _is_int(p["base_revision"]) and 1 <= p["base_revision"] <= task["revision"]
    assert isinstance(p["base_config_hash"], str)
    assert _is_int(p["round"])
    assert p["status"] in {"ok", "partial", "no_safe_change", "insufficient_feedback"}
    assert isinstance(p["message"], str) and isinstance(p["changes"], dict) and isinstance(p["rationale"], dict)
    assert isinstance(p["predicted_effect"], dict)
    assert isinstance(p["applied"], bool)
    if p["applied"]:
        assert p["applied_at"] is not None
        _iso(p["applied_at"])
        assert p["status"] in {"ok", "partial"}
    else:
        assert p["applied_at"] is None


def assert_task_contract(task: dict, expected_round: int = 1) -> None:
    assert isinstance(task, dict) and set(task) == TOP_KEYS
    assert task["schema_version"] == "1.0"
    assert isinstance(task["task_id"], str) and re.fullmatch(r"T\d{8}-\d{6}-[0-9a-f]{6}", task["task_id"])
    assert isinstance(task["name"], str) and 0 < len(task["name"]) <= 100
    created, updated = _iso(task["created_at"]), _iso(task["updated_at"])
    assert updated >= created
    assert _is_int(task["revision"]) and task["revision"] >= 1
    assert task["status"] in STATUSES
    detail = task["status_detail"]
    assert isinstance(detail, dict) and set(detail) == {"reason_code", "message"}
    assert isinstance(detail["message"], str)
    if task["status"] in ("registration_failed", "error"):
        assert isinstance(detail["reason_code"], str) and detail["message"] != ""
    else:
        assert detail["reason_code"] is None and detail["message"] == ""
    images = task["images"]
    assert isinstance(images, dict) and set(images) == {
        "template", "test", "aligned_test_url", "diff_missing_url", "diff_extra_url",
    }
    for which in ("template", "test"):
        info = images[which]
        assert isinstance(info, dict) and set(info) == {"filename", "width", "height", "sha256", "url"}
        assert isinstance(info["filename"], str) and "/" not in info["filename"] and "\\" not in info["filename"]
        assert _is_int(info["width"]) and _is_int(info["height"]) and info["width"] > 0 and info["height"] > 0
        assert isinstance(info["sha256"], str) and re.fullmatch(r"[0-9a-f]{64}", info["sha256"])
        assert info["url"] == f"/api/tasks/{task['task_id']}/images/{which}"
    assert images["template"]["width"] == images["test"]["width"]
    assert images["template"]["height"] == images["test"]["height"]
    for key in ("aligned_test_url", "diff_missing_url", "diff_extra_url"):
        value = images[key]
        if task["status"] in ("ok", "no_candidate"):
            kind = key.removesuffix("_url")
            assert value == f"/api/tasks/{task['task_id']}/images/{kind}"
        else:
            assert value is None
    registration = task["registration"]
    if task["status"] == "error":
        assert registration is None
    else:
        assert isinstance(registration, dict)
        assert set(registration) == {"performed", "method", "transform_type", "matrix", "score", "overlap_ratio"}
        assert isinstance(registration["performed"], bool)
        assert registration["method"] in {"identity", "phase_translation", "ecc_euclidean", "ecc_affine", "disabled"}
        assert registration["transform_type"] in {"identity", "translation", "euclidean", "affine"}
        matrix = registration["matrix"]
        assert isinstance(matrix, list) and len(matrix) == 2
        assert all(isinstance(row, list) and len(row) == 3 and all(_is_num(v) for v in row) for row in matrix)
        assert _is_num(registration["score"]) and 0.0 <= registration["score"] <= 1.0
        assert _is_num(registration["overlap_ratio"]) and 0.0 <= registration["overlap_ratio"] <= 1.0
    detection = task["detection"]
    assert isinstance(detection, dict)
    assert set(detection) == {"round", "config_hash", "params", "timing_ms", "warnings", "rounds"}
    assert _is_int(detection["round"]) and detection["round"] == expected_round
    assert isinstance(detection["config_hash"], str)
    assert isinstance(detection["params"], dict) and isinstance(detection["timing_ms"], dict)
    assert isinstance(detection["warnings"], list) and all(isinstance(x, str) for x in detection["warnings"])
    rounds = detection["rounds"]
    assert isinstance(rounds, list) and len(rounds) == expected_round
    for index, rnd in enumerate(rounds, 1):
        assert isinstance(rnd, dict)
        assert set(rnd) == {"round", "config_hash", "params", "proposal_id", "changes", "finished_at", "status"}
        assert rnd["round"] == index and isinstance(rnd["config_hash"], str)
        assert isinstance(rnd["params"], dict) and isinstance(rnd["changes"], dict)
        assert rnd["proposal_id"] is None or isinstance(rnd["proposal_id"], str)
        _iso(rnd["finished_at"])
        assert rnd["status"] in {"ok", "no_candidate", "registration_failed", "error"}
    if task["status"] == "error":
        assert detection["config_hash"] == "" and detection["params"] == {} and detection["timing_ms"] == {}
    else:
        assert len(detection["config_hash"]) == 16
        assert set(detection["params"]) == {"detect", "register"}
        assert all(isinstance(v, dict) for v in detection["params"].values())
        assert all(_is_num(v) and v >= 0 for v in detection["timing_ms"].values())
        assert "total" in detection["timing_ms"]
    assert _is_int(task["next_candidate_seq"]) and task["next_candidate_seq"] >= 1
    cands = task["candidates"]
    assert isinstance(cands, list)
    ids = [c["id"] for c in cands]
    assert len(ids) == len(set(ids))
    for cand in cands:
        assert_candidate_contract(cand, task, expected_round)
    if task["status"] != "ok":
        assert not any(c["source"] == "algorithm" and c["active"] is True for c in cands)
    calibration = task["calibration"]
    assert isinstance(calibration, dict) and set(calibration) == {"proposals"}
    assert isinstance(calibration["proposals"], list)
    for proposal in calibration["proposals"]:
        assert_proposal_contract(proposal, task)
    assert_counts_task(task)


def test_c17_contract_full_create_review_manual_export_propose_rescreen(client, make_upload):
    r = make_upload(client, make_png(seed=601), make_png(seed=602), template_name="模板图.png",
                    test_name="待检图.png", name="契约全流程")
    assert r.status_code == 201, r.text
    task = r.json()
    assert_task_contract(task, expected_round=1)
    tid = task["task_id"]
    assert task["revision"] == 1 and task["status"] == "ok" and len(task["candidates"]) == 5
    assert [c["id"] for c in task["candidates"]] == ["C0001", "C0002", "C0003", "C0004", "C0005"]
    rev = 1

    # 确认 + 驳回。
    r = client.patch(f"/api/tasks/{tid}/candidates/C0001", json={
        "expected_revision": rev, "review": {"status": "confirmed", "defect_type": "open", "note": "确认断路", "reviewer": "张三"},
    })
    assert r.status_code == 200 and set(r.json()) == {"revision", "candidate", "counts"}
    rev = r.json()["revision"]
    assert_candidate_contract(r.json()["candidate"], task, 1)
    r = client.patch(f"/api/tasks/{tid}/candidates/C0004", json={"expected_revision": rev, "review": {"status": "rejected"}})
    assert r.status_code == 200
    rev = r.json()["revision"]
    r = client.patch(f"/api/tasks/{tid}/candidates/C0004", json={"expected_revision": rev, "review": {"note": "确认误报，归档前保留说明"}})
    assert r.status_code == 200
    rev = r.json()["revision"]
    r = client.patch(f"/api/tasks/{tid}/candidates/C0005", json={"expected_revision": rev, "review": {"status": "rejected", "reviewer": "李四"}})
    assert r.status_code == 200
    rev = r.json()["revision"]
    # 人工补框。
    r = client.post(f"/api/tasks/{tid}/candidates", json={
        "expected_revision": rev, "bbox": {"x1": 40, "y1": 40, "x2": 52, "y2": 50},
        "defect_type": "short", "note": "人工补框：桥连", "reviewer": "王五",
    })
    assert r.status_code == 201 and set(r.json()) == {"revision", "candidate", "counts"}
    assert_candidate_contract(r.json()["candidate"], task, 1)
    rev = r.json()["revision"]
    assert rev == 6
    mid = client.get(f"/api/tasks/{tid}").json()
    assert_task_contract(mid, expected_round=1)
    assert mid["revision"] == 6 and mid["next_candidate_seq"] == 7
    assert mid["counts"] == {"active_total": 6, "pending": 2, "confirmed": 2, "rejected": 2, "manual": 1, "inactive": 0}
    # 导出：只含 active，16 列。
    exp = client.get(f"/api/tasks/{tid}/export.csv")
    assert exp.status_code == 200
    parsed = list(csv.reader(io.StringIO(exp.content.decode("utf-8-sig"), newline="")))
    assert parsed[0] == list(CSV_HEADERS) and len(parsed[0]) == 16
    assert [row[3] for row in parsed[1:]] == ["C0001", "C0002", "C0003", "C0004", "C0005", "C0006"]
    assert all(len(row) == 16 for row in parsed[1:])
    # 提案：响应两支契约。
    r = client.post(f"/api/tasks/{tid}/calibration/propose", json={"expected_revision": 6})
    assert r.status_code == 200 and set(r.json()) == {"revision", "proposal"}
    body = r.json()
    assert body["revision"] == 7 and body["proposal"]["proposal_id"] == "P-1"
    prop_view = client.get(f"/api/tasks/{tid}").json()
    assert prop_view["revision"] == 7
    assert_task_contract(prop_view, expected_round=1)
    assert_proposal_contract(body["proposal"], prop_view)
    assert_proposal_contract(prop_view["calibration"]["proposals"][0], prop_view)
    # 复筛：完整任务 JSON。
    r = client.post(f"/api/tasks/{tid}/rescreen", json={"expected_revision": 7, "proposal_id": "P-1"})
    assert r.status_code == 200, r.text
    final = r.json()
    assert_task_contract(final, expected_round=2)
    assert final["revision"] == 8 and final["status"] == "ok"
    assert final["next_candidate_seq"] == 9
    assert [c["id"] for c in final["candidates"]] == [f"C{i:04d}" for i in range(1, 9)]
    assert [c["active"] for c in final["candidates"]] == [False] * 5 + [True] * 3
    assert [c["round"] for c in final["candidates"]] == [1] * 5 + [None, 2, 2]
    assert final["counts"] == {"active_total": 3, "pending": 2, "confirmed": 1, "rejected": 0, "manual": 1, "inactive": 5}
    assert final["detection"]["rounds"][1]["proposal_id"] == "P-1"
    assert final["calibration"]["proposals"][0]["applied"] is True
    assert client.get(f"/api/tasks/{tid}").json() == final
    # 导出在复筛后只包含三个 active，旧轮算法候选已归档不导出。
    exp2 = client.get(f"/api/tasks/{tid}/export.csv")
    parsed2 = list(csv.reader(io.StringIO(exp2.content.decode("utf-8-sig"), newline="")))
    assert [row[3] for row in parsed2[1:]] == ["C0006", "C0007", "C0008"]
    assert [row[4] for row in parsed2[1:]] == ["人工补录", "算法检测", "算法检测"]
    assert [row[5] for row in parsed2[1:]] == ["已确认", "待复核", "待复核"]
    assert [row[6] for row in parsed2[1:]] == ["短路", "", ""]
    assert [row[11] for row in parsed2[1:]] == ["未判定", "多余铜", "缺铜"]
    assert final["revision"] == 8  # 导出不改 revision
    # build_csv 纯函数与接口输出一致（对同一任务快照）。
    stored = json.loads((client.app.state.settings.data_dir / "tasks" / tid / "task.json").read_text(encoding="utf-8"))
    assert build_csv(stored) == exp2.content


def test_c18_real_pcbvision_integration_upload_detect_images_export(real_client, make_upload):
    import pcbvision
    from pcbvision.config import config_hash as real_config_hash

    tpl_bytes, tst_bytes, target_box = make_board_png(size=640, seed=0)
    r = make_upload(real_client, tpl_bytes, tst_bytes, template_name="真实算法_模板.png",
                    test_name="真实算法_待检.png", name="C18 真实算法集成")
    assert r.status_code == 201, r.text
    task = r.json()
    assert_task_contract(task, expected_round=1)
    assert task["status"] == "ok", task["status_detail"]
    assert task["counts"]["active_total"] >= 1
    missing = [c for c in task["candidates"] if c["polarity"] == "missing_copper"]
    assert missing, [(c["id"], c["polarity"]) for c in task["candidates"]]
    # 擦除的铜区域应被缺铜候选覆盖（允许轻微平滑边界差异）。
    x1, y1, x2, y2 = target_box
    def _intersects(c):
        b = c["bbox"]
        return not (b["x2"] <= x1 or b["x1"] >= x2 or b["y2"] <= y1 or b["y1"] >= y2)
    assert any(_intersects(c) for c in missing)
    # 真实 A 的配置哈希经适配器进入任务与健康检查。
    cfg = pcbvision.DetectConfig.from_toml(pcbvision.config.DEFAULT_CONFIG_PATH)
    assert task["detection"]["config_hash"] == real_config_hash(cfg)
    assert task["detection"]["rounds"][0]["config_hash"] == real_config_hash(cfg)
    assert set(task["detection"]["params"]) == {"detect", "register"}
    assert task["detection"]["params"]["detect"]["copper_is_bright"] is False
    for key in ("copper_is_bright", "diff_threshold", "min_area_px", "max_candidates"):
        assert task["detection"]["params"]["detect"][key] == cfg.detect[key]
    assert real_client.get("/api/health").json()["config_hash"] == real_config_hash(cfg)
    tid = task["task_id"]
    for which, raw in (("template", tpl_bytes), ("test", tst_bytes)):
        rr = real_client.get(f"/api/tasks/{tid}/images/{which}")
        assert rr.status_code == 200 and rr.content == raw
        assert rr.headers["content-type"] == "image/png"
        assert task["images"][which]["sha256"] == hashlib.sha256(raw).hexdigest()
    # 配准产物是三张可解码 PNG，掩膜为单通道 0/255。
    for kind in ("aligned_test", "diff_missing", "diff_extra"):
        rr = real_client.get(f"/api/tasks/{tid}/images/{kind}")
        assert rr.status_code == 200 and rr.headers["content-type"] == "image/png"
        arr = cv2.imdecode(np.frombuffer(rr.content, np.uint8), cv2.IMREAD_UNCHANGED)
        assert arr is not None and arr.shape == (640, 640) and arr.dtype == np.uint8
        if kind != "aligned_test":
            assert set(np.unique(arr).tolist()) <= {0, 255}
            # 本例只擦除铜形成缺铜缺陷：diff_missing 必有像素，diff_extra 应为全 0。
            if kind == "diff_missing":
                assert int(np.count_nonzero(arr)) > 0
            else:
                assert int(np.count_nonzero(arr)) == 0
    # 导出对真实检测结果可用，16 列，数据行数 = active 候选数。
    exp = real_client.get(f"/api/tasks/{tid}/export.csv")
    assert exp.status_code == 200 and exp.content.startswith(b"\xef\xbb\xbf")
    rows = list(csv.reader(io.StringIO(exp.content.decode("utf-8-sig"), newline="")))
    assert rows[0] == list(CSV_HEADERS)
    assert len(rows) - 1 == task["counts"]["active_total"] == len(task["candidates"])
    for row, cand in zip(rows[1:], sorted(task["candidates"], key=lambda c: c["id"])):
        assert len(row) == 16 and row[3] == cand["id"] and row[4] == "算法检测" and row[5] == "待复核"
        assert row[11] in {"缺铜", "多余铜", "混合"}
        assert row[12] == f"{cand['score']:.4f}"
    # 后续复核可正常写入真实任务；一次确认后计数和状态在重读时保持。
    target_id = next(c["id"] for c in missing if _intersects(c))
    rr = real_client.patch(f"/api/tasks/{tid}/candidates/{target_id}", json={
        "expected_revision": task["revision"], "review": {"status": "confirmed", "defect_type": "open", "note": "真实算法确认"},
    })
    assert rr.status_code == 200 and rr.json()["candidate"]["review"]["defect_type"] == "open"
    reread = real_client.get(f"/api/tasks/{tid}").json()
    assert reread["revision"] == task["revision"] + 1 and reread["counts"]["confirmed"] == 1
