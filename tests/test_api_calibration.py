"""P1 校准提案与复筛编排测试（任务书 C：C16，以及回滚/过期/不可用等边界）。"""

from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path

import numpy as np
import pytest

from conftest import make_png

pytestmark = pytest.mark.p1


def _create(client, make_upload, name="校准测试"):
    r = make_upload(client, make_png(seed=501), make_png(seed=502), name=name)
    assert r.status_code == 201, r.text
    return r.json()


def _patch(client, tid, cid, rev, **review):
    r = client.patch(f"/api/tasks/{tid}/candidates/{cid}", json={"expected_revision": rev, "review": review})
    assert r.status_code == 200, r.text
    return r.json()


def _propose(client, tid, rev=None):
    payload = {} if rev is None else {"expected_revision": rev}
    return client.post(f"/api/tasks/{tid}/calibration/propose", json=payload)


def _rescreen(client, tid, rev, pid):
    body = {"proposal_id": pid}
    if rev is not None:
        body["expected_revision"] = rev
    return client.post(f"/api/tasks/{tid}/rescreen", json=body)


def _prepare_feedback(client, make_upload):
    """创建任务、人工补框、1 确认 + 2 驳回，返回反馈完成后的任务（revision=5）。"""
    task = _create(client, make_upload)
    tid = task["task_id"]
    r = client.post(f"/api/tasks/{tid}/candidates", json={
        "expected_revision": 1, "bbox": {"x1": 38, "y1": 22, "x2": 50, "y2": 35},
        "defect_type": "other", "note": "人工确认的独立缺陷", "reviewer": "人工",
    })
    assert r.status_code == 201
    rev = r.json()["revision"]  # 2
    rev = _patch(client, tid, "C0001", rev, status="confirmed", defect_type="open", note="确是断路", reviewer="张三")["revision"]  # 3
    rev = _patch(client, tid, "C0004", rev, status="rejected", note="噪声误报", reviewer="张三")["revision"]  # 4
    rev = _patch(client, tid, "C0005", rev, status="rejected", note="太小误报", reviewer="李四")["revision"]  # 5
    assert rev == 5
    return client.get(f"/api/tasks/{tid}").json()


def _snapshot(task_dir: Path) -> dict[str, bytes]:
    return {str(p.relative_to(task_dir)): p.read_bytes() for p in sorted(task_dir.rglob("*")) if p.is_file()}


def _events(client, tid):
    path = client.app.state.settings.data_dir / "tasks" / tid / "events.jsonl"
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def test_c16_propose_rescreen_success_preserves_history_and_replaces_active_set(client, make_upload, fake_detector):
    task = _prepare_feedback(client, make_upload)
    tid = task["task_id"]
    task_dir = client.app.state.settings.data_dir / "tasks" / tid
    old_by_id = {c["id"]: copy.deepcopy(c) for c in task["candidates"]}
    old_params = copy.deepcopy(task["detection"]["params"])
    old_rounds = copy.deepcopy(task["detection"]["rounds"])
    tasks_before = client.get("/api/tasks").json()["tasks"][0]

    # ---------- propose：200，revision+1，提案入库但不改候选/参数/round ----------
    r = _propose(client, tid, 5)
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body) == {"revision", "proposal"} and body["revision"] == 6
    prop = body["proposal"]
    assert prop["proposal_id"] == "P-1" and prop["base_revision"] == 6
    assert prop["base_config_hash"] == task["detection"]["config_hash"] == fake_detector.config_hash(fake_detector.config)
    assert prop["base_config_hash"] != "algorithm-value-must-be-overridden"
    assert prop["applied"] is False and prop["applied_at"] is None
    assert prop["status"] == "ok" and prop["changes"] == {"diff_threshold": {"from": 40.0, "to": 55.0}}
    assert prop["predicted_effect"] == fake_detector.propose_result["predicted_effect"]
    stored = client.get(f"/api/tasks/{tid}").json()
    assert stored["revision"] == 6 and stored["calibration"]["proposals"] == [prop]
    assert stored["candidates"] == task["candidates"] and stored["detection"]["params"] == old_params
    assert stored["detection"]["round"] == 1 and stored["status"] == "ok"
    assert stored["updated_at"] > task["updated_at"] or stored["updated_at"] > tasks_before["updated_at"]
    assert _events(client, tid)[-1]["type"] == "calibration_proposed"
    assert _events(client, tid)[-1]["revision"] == 6
    assert _events(client, tid)[-1]["data"] == {"proposal_id": "P-1", "status": "ok"}
    assert len(fake_detector.propose_calls) == 1
    call = fake_detector.propose_calls[0]
    assert [c["id"] for c in call["candidates"]] == ["C0001", "C0002", "C0003", "C0004", "C0005", "C0006"]
    assert call["candidates"][0]["review"]["status"] == "confirmed"
    assert call["candidates"][3]["review"]["status"] == "rejected"
    assert call["params"] == old_params and call["calibration_cfg"] == fake_detector.config.calibration
    # 算法返回的 dict 被深拷贝，后续修改不回写。
    fake_detector.propose_result["status"] = "mutated-later"
    assert client.get(f"/api/tasks/{tid}").json()["calibration"]["proposals"][0]["status"] == "ok"
    fake_detector.propose_result["status"] = "ok"

    # ---------- rescreen：200 完整任务，旧算法候选归档，人工候选不动，新候选 round=2 ----------
    r = _rescreen(client, tid, 6, "P-1")
    assert r.status_code == 200, r.text
    new = r.json()
    assert set(new) == {
        "schema_version", "task_id", "name", "created_at", "updated_at", "revision", "status",
        "status_detail", "images", "registration", "detection", "next_candidate_seq",
        "candidates", "calibration", "counts",
    }
    assert new["revision"] == 7 and new["status"] == "ok"
    assert new["status_detail"] == {"reason_code": None, "message": ""}
    assert new["created_at"] == task["created_at"] and new["updated_at"] > stored["updated_at"]
    assert [c["id"] for c in new["candidates"]] == ["C0001", "C0002", "C0003", "C0004", "C0005", "C0006", "C0007", "C0008"]
    # 旧算法：只改 active，review/updated_at/其它字段全部原样。
    for cid in ("C0001", "C0002", "C0003", "C0004", "C0005"):
        old = old_by_id[cid]
        archived = next(c for c in new["candidates"] if c["id"] == cid)
        assert archived["active"] is False and archived["round"] == 1 and archived["source"] == "algorithm"
        assert archived["review"] == old["review"]
        assert archived["updated_at"] == old["updated_at"] and archived["created_at"] == old["created_at"]
        assert {k: v for k, v in archived.items() if k != "active"} == {k: v for k, v in old.items() if k != "active"}
    # 人工候选：原封不动（包括 review.reviewed_at、updated_at、active、id）。
    manual_old = old_by_id["C0006"]
    manual_new = next(c for c in new["candidates"] if c["id"] == "C0006")
    assert manual_new == manual_old and manual_new["active"] is True and manual_new["source"] == "manual"
    # 新算法候选：编号从 next_candidate_seq 续号，round=2，pending 默认。
    expected_new = [
        ("C0007", "extra_copper", 0.8123, 88, 57.25, 131.0, 1.6, 0.77),
        ("C0008", "missing_copper", 0.6912, 55, 45.5, 99.0, 1.2, 0.61),
    ]
    for cid, pol, score, area, mean_v, peak_v, elong, fill in expected_new:
        c = next(x for x in new["candidates"] if x["id"] == cid)
        assert c["source"] == "algorithm" and c["round"] == 2 and c["active"] is True
        assert c["polarity"] == pol and c["score"] == score and c["area_px"] == area
        assert c["mean_abs_diff"] == mean_v and c["peak_abs_diff"] == peak_v
        assert c["elongation"] == elong and c["fill_ratio"] == fill and c["flags"] == []
        assert c["review"] == {"status": "pending", "defect_type": None, "note": "", "reviewer": "", "reviewed_at": None}
        assert c["created_at"] == c["updated_at"] == new["updated_at"] and c["created_at"] > manual_old["created_at"]
    assert new["next_candidate_seq"] == 9
    assert new["counts"] == {"active_total": 3, "pending": 2, "confirmed": 1, "rejected": 0,
                             "manual": 1, "inactive": 5}
    # 检测历史与生效参数。
    det = new["detection"]
    assert det["round"] == 2 and len(det["rounds"]) == 2
    assert det["rounds"][0] == old_rounds[0]
    second = det["rounds"][1]
    assert set(second) == {"round", "config_hash", "params", "proposal_id", "changes", "finished_at", "status"}
    assert second["round"] == 2 and second["proposal_id"] == "P-1" and second["status"] == "ok"
    assert second["changes"] == {"diff_threshold": {"from": 40.0, "to": 55.0}}
    assert second["finished_at"] == new["updated_at"]
    assert det["params"]["detect"]["diff_threshold"] == 55.0
    assert second["params"] == det["params"]
    assert old_rounds[0]["params"]["detect"]["diff_threshold"] == 40.0
    for key in ("register",):
        assert det["params"][key] == old_params[key]
    assert det["params"]["detect"]["min_area_px"] == old_params["detect"]["min_area_px"]
    assert fake_detector.config_from_dict_calls[-1]["detect"]["diff_threshold"] == 55.0
    assert len(fake_detector.config_from_dict_calls) == 1
    expected_cfg = fake_detector.config_from_dict(det["params"])
    assert det["config_hash"] == second["config_hash"] == fake_detector.config_hash(expected_cfg)
    assert det["timing_ms"] == {"total": 23.4, "registration": 4.5, "diff": 6.7, "postprocess": 8.9}
    assert new["registration"]["score"] == 0.9876
    assert fake_detector.detect_calls[-1]["rescreen"] is True and fake_detector.detect_calls[-1]["id_start"] == 7
    # 提案回写 applied/applied_at。
    proposals = new["calibration"]["proposals"]
    assert len(proposals) == 1
    assert proposals[0]["applied"] is True and proposals[0]["applied_at"] == new["updated_at"]
    assert proposals[0]["base_revision"] == 6 and proposals[0]["changes"] == prop["changes"]
    # 持久化与事件。
    on_disk = json.loads((task_dir / "task.json").read_text(encoding="utf-8"))
    assert "counts" not in on_disk and on_disk["revision"] == 7 and on_disk["candidates"] == new["candidates"]
    events = _events(client, tid)
    assert events[-1]["type"] == "rescreen_applied" and events[-1]["revision"] == 7
    assert events[-1]["data"]["proposal_id"] == "P-1" and events[-1]["data"]["round"] == 2
    assert client.get(f"/api/tasks/{tid}").json() == new
    # 产物已被新轮次覆盖：diff_extra 掩膜只剩新候选矩形，旧轮次像素不再存在。
    import cv2
    extra_png = client.get(f"/api/tasks/{tid}/images/diff_extra")
    assert extra_png.status_code == 200
    extra = cv2.imdecode(np.frombuffer(extra_png.content, np.uint8), cv2.IMREAD_UNCHANGED)
    # 新轮第 1 个候选 bbox=(8,8,18,17)，极性 extra。
    expected_mask = np.zeros((120, 160), dtype=np.uint8)
    expected_mask[8:17, 8:18] = 255
    assert np.array_equal(extra, expected_mask)
    missing = cv2.imdecode(np.frombuffer(client.get(f"/api/tasks/{tid}/images/diff_missing").content, np.uint8), cv2.IMREAD_UNCHANGED)
    expected_missing = np.zeros((120, 160), dtype=np.uint8)
    expected_missing[11:20, 14:24] = 255  # 新轮第 2 个候选 bbox
    assert np.array_equal(missing, expected_missing)

    # 同一提案再次应用：409 CALIBRATION_INVALID，不再运行检测。
    calls_before = len(fake_detector.detect_calls)
    r = _rescreen(client, tid, 7, "P-1")
    assert r.status_code == 409 and r.json()["error"]["code"] == "CALIBRATION_INVALID"
    assert "已应用" in r.json()["error"]["message"]
    assert len(fake_detector.detect_calls) == calls_before
    # 不存在的提案。
    r = _rescreen(client, tid, 7, "P-999")
    assert r.status_code == 409 and r.json()["error"]["code"] == "CALIBRATION_INVALID"
    assert len(fake_detector.detect_calls) == calls_before
    assert client.get(f"/api/tasks/{tid}").json() == new
    # 对已归档的旧算法候选复核 → CANDIDATE_INACTIVE；归档后的旧候选仍留在 task.json 可追溯。
    r = client.patch(f"/api/tasks/{tid}/candidates/C0001", json={"expected_revision": 7, "review": {"note": "不应生效"}})
    assert r.status_code == 409 and r.json()["error"]["code"] == "CANDIDATE_INACTIVE"
    # 复筛后的新人工候选继续续号，不复用旧编号。
    r = client.post(f"/api/tasks/{tid}/candidates", json={"expected_revision": 7, "bbox": {"x1": 2, "y1": 2, "x2": 6, "y2": 6}, "defect_type": "spur"})
    assert r.status_code == 201 and r.json()["candidate"]["id"] == "C0009" and r.json()["revision"] == 8
    # CSV 只含当前 active：归档的算法候选不出现，人工与第 2 轮新候选出现。
    import csv
    import io
    csv_resp = client.get(f"/api/tasks/{tid}/export.csv")
    rows = list(csv.reader(io.StringIO(csv_resp.content.decode("utf-8-sig"), newline="")))
    assert [row[3] for row in rows[1:]] == ["C0006", "C0007", "C0008", "C0009"]
    assert [row[5] for row in rows[1:]] == ["已确认", "待复核", "待复核", "已确认"]
    assert client.get(f"/api/tasks/{tid}").json()["revision"] == 8


def test_rescreen_partial_status_and_no_candidate_success(client, fake_detector, make_upload):
    fake_detector.propose_result["status"] = "partial"
    task = _prepare_feedback(client, make_upload)
    tid = task["task_id"]
    r = _propose(client, tid, 5)
    assert r.status_code == 200 and r.json()["proposal"]["status"] == "partial"
    # partial 也允许应用；新轮 no_candidate 是成功路径。
    fake_detector.rescreen_status = "no_candidate"
    before = client.get(f"/api/tasks/{tid}").json()
    r = _rescreen(client, tid, 6, "P-1")
    assert r.status_code == 200, r.text
    new = r.json()
    assert new["revision"] == 7 and new["status"] == "no_candidate"
    assert new["status_detail"] == {"reason_code": None, "message": ""}
    # 不追加候选、next_candidate_seq 不变（id_start=7 + 0）。
    assert [c["id"] for c in new["candidates"]] == [f"C{i:04d}" for i in range(1, 7)]
    assert new["next_candidate_seq"] == 7
    assert new["counts"] == {"active_total": 1, "pending": 0, "confirmed": 1, "rejected": 0,
                             "manual": 1, "inactive": 5}
    assert new["detection"]["round"] == 2 and new["detection"]["rounds"][-1]["status"] == "no_candidate"
    assert new["detection"]["rounds"][-1]["proposal_id"] == "P-1"
    assert new["detection"]["params"]["detect"]["diff_threshold"] == 55.0
    assert new["calibration"]["proposals"][-1]["applied"] is True
    # 产物存在且掩膜均为空（全 0 PNG）。
    import cv2
    for kind in ("aligned_test", "diff_missing", "diff_extra"):
        rr = client.get(f"/api/tasks/{tid}/images/{kind}")
        assert rr.status_code == 200
        arr = cv2.imdecode(np.frombuffer(rr.content, np.uint8), cv2.IMREAD_UNCHANGED)
        if kind != "aligned_test":
            assert arr.shape == (120, 160) and not np.any(arr)
    # 下一次人工补框从 id_start=7 分配 C0007。
    r = client.post(f"/api/tasks/{tid}/candidates", json={"expected_revision": 7, "bbox": {"x1": 1, "y1": 1, "x2": 5, "y2": 5}, "defect_type": "open"})
    assert r.status_code == 201 and r.json()["candidate"]["id"] == "C0007"
    assert r.json()["candidate"]["round"] is None and r.json()["candidate"]["source"] == "manual"
    assert r.json()["revision"] == 8


@pytest.mark.parametrize("bad_status", ["insufficient_feedback", "no_safe_change", "some_future_status"])
def test_non_applicable_proposal_status_is_stored_but_cannot_be_applied(client, fake_detector, make_upload, bad_status):
    fake_detector.propose_result = {
        "base_config_hash": "", "round": 1, "status": bad_status,
        "message": "当前反馈不足以校准或无法安全调整。", "changes": {},
        "rationale": {"n_confirmed": 0, "n_rejected": 0, "n_pending": 5},
        "predicted_effect": {},
    }
    task = _create(client, make_upload)
    tid = task["task_id"]
    # 提案状态为 insufficient_feedback / no_safe_change 也是 200，并存入库、revision+1。
    r = _propose(client, tid, 1)
    assert r.status_code == 200, r.text
    assert r.json()["revision"] == 2 and r.json()["proposal"]["proposal_id"] == "P-1"
    prop = r.json()["proposal"]
    assert prop["status"] == bad_status and prop["base_revision"] == 2 and prop["applied"] is False
    assert prop["message"] == "当前反馈不足以校准或无法安全调整。"
    stored_task = client.get(f"/api/tasks/{tid}").json()
    assert stored_task["calibration"]["proposals"] == [prop] and stored_task["revision"] == 2
    assert stored_task["candidates"] == task["candidates"]
    task_dir = client.app.state.settings.data_dir / "tasks" / tid
    before = _snapshot(task_dir)
    calls_before = len(fake_detector.detect_calls)
    r = _rescreen(client, tid, 2, "P-1")
    assert r.status_code == 409 and r.json()["error"]["code"] == "CALIBRATION_INVALID"
    assert len(fake_detector.detect_calls) == calls_before
    assert _snapshot(task_dir) == before
    assert client.get(f"/api/tasks/{tid}").json()["calibration"]["proposals"][0]["applied"] is False


def test_proposal_expires_after_any_patch_or_newer_propose(client, fake_detector, make_upload):
    task = _prepare_feedback(client, make_upload)
    tid = task["task_id"]
    r = _propose(client, tid, 5)
    assert r.status_code == 200 and r.json()["revision"] == 6
    # 生成提案后先 PATCH → 再 rescreen 必须 409 并提示过期，不运行检测、不改盘。
    r = _patch(client, tid, "C0002", 6, note="提案生成后又改了备注")
    assert r["revision"] == 7
    task_dir = client.app.state.settings.data_dir / "tasks" / tid
    before = _snapshot(task_dir)
    calls_before = len(fake_detector.detect_calls)
    r = _rescreen(client, tid, 7, "P-1")
    assert r.status_code == 409 and r.json()["error"]["code"] == "CALIBRATION_INVALID"
    assert r.json()["error"]["message"] == "提案已过期（任务在生成提案后又被修改），请重新生成提案"
    assert len(fake_detector.detect_calls) == calls_before
    assert _snapshot(task_dir) == before
    # 重新生成 P-2：base_revision=8，revision=8；此时 P-1 过期，P-2 可应用。
    r = _propose(client, tid, 7)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["revision"] == 8 and body["proposal"]["proposal_id"] == "P-2"
    assert body["proposal"]["base_revision"] == 8
    calls_before = len(fake_detector.detect_calls)
    r = _rescreen(client, tid, 8, "P-1")
    assert r.status_code == 409 and "过期" in r.json()["error"]["message"]
    assert len(fake_detector.detect_calls) == calls_before
    # 另一个提案 P-2 仍有效；expected_revision 省略也可应用（新鲜度由 base_revision 守护）。
    r = _rescreen(client, tid, None, "P-2")
    assert r.status_code == 200, r.text
    assert r.json()["revision"] == 9 and r.json()["calibration"]["proposals"][1]["applied"] is True
    assert r.json()["calibration"]["proposals"][0]["applied"] is False


def test_propose_revision_conflict_and_validation(client, make_upload):
    task = _create(client, make_upload)
    tid = task["task_id"]
    before = _snapshot(client.app.state.settings.data_dir / "tasks" / tid)
    r = _propose(client, tid, 99)
    assert r.status_code == 409 and r.json()["error"]["code"] == "REVISION_CONFLICT"
    assert r.json()["error"]["details"] == {"current_revision": 1}
    assert _snapshot(client.app.state.settings.data_dir / "tasks" / tid) == before
    # 请求体校验失败为 422，不改任务。
    r = client.post(f"/api/tasks/{tid}/calibration/propose", json={"expected_revision": "bad"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "INVALID_REQUEST"
    assert _snapshot(client.app.state.settings.data_dir / "tasks" / tid) == before
    # 空对象/无 expected_revision 合法。
    r = _propose(client, tid)
    assert r.status_code == 200 and r.json()["proposal"]["base_revision"] == 2


def test_calibration_unavailable_returns_409_and_changes_nothing(client, fake_detector, make_upload):
    task = _create(client, make_upload)
    tid = task["task_id"]
    fake_detector.propose_raises = True
    before = _snapshot(client.app.state.settings.data_dir / "tasks" / tid)
    r = _propose(client, tid, 1)
    assert r.status_code == 409
    err = r.json()["error"]
    assert err["code"] == "CALIBRATION_INVALID" and err["message"] == "校准功能未启用"
    assert _snapshot(client.app.state.settings.data_dir / "tasks" / tid) == before
    assert client.get(f"/api/tasks/{tid}").json()["revision"] == 1


@pytest.mark.parametrize("failure_mode,reason", [("registration_failed", "LOW_SCORE"), ("raises", "DETECTION_ERROR")])
def test_rescreen_failure_rolls_back_task_and_artifacts_completely(client, fake_detector, make_upload, failure_mode, reason):
    task = _prepare_feedback(client, make_upload)
    tid = task["task_id"]
    r = _propose(client, tid, 5)
    assert r.status_code == 200
    fake_detector.rescreen_status = "registration_failed"
    fake_detector.rescreen_reason_code = "LOW_SCORE"
    if failure_mode == "raises":
        fake_detector.rescreen_status = "ok"
        fake_detector.rescreen_raises = True
    task_dir = client.app.state.settings.data_dir / "tasks" / tid
    before = _snapshot(task_dir)
    before_task = client.get(f"/api/tasks/{tid}").json()
    calls_before = len(fake_detector.detect_calls)
    r = _rescreen(client, tid, 6, "P-1")
    assert r.status_code == 409, r.text
    err = r.json()["error"]
    assert err["code"] == "CALIBRATION_INVALID"
    assert err["message"] == "使用新参数复筛时配准未通过，已保留原结果"
    assert err["details"]["reason_code"] == reason
    assert "Traceback" not in r.text and "secret" not in r.text
    # 任务与磁盘文件逐字节完全未变（含 artifacts、events、originals、proposals.applied）。
    assert _snapshot(task_dir) == before
    assert client.get(f"/api/tasks/{tid}").json() == before_task
    assert len(fake_detector.detect_calls) == calls_before + 1
    assert fake_detector.detect_calls[-1]["rescreen"] is True
    prop = before_task["calibration"]["proposals"][0]
    assert prop["applied"] is False and prop["applied_at"] is None
    for c in before_task["candidates"]:
        assert c["active"] is True
    # 失败后同一提案仍可重试；把假检测器恢复正常后可成功应用。
    fake_detector.rescreen_status = "ok"
    fake_detector.rescreen_raises = False
    r = _rescreen(client, tid, 6, "P-1")
    assert r.status_code == 200, r.text
    assert r.json()["revision"] == 7 and r.json()["calibration"]["proposals"][0]["applied"] is True


def test_rescreen_invalid_revision_and_config_error(client, fake_detector, make_upload):
    task = _prepare_feedback(client, make_upload)
    tid = task["task_id"]
    r = _propose(client, tid, 5)
    assert r.status_code == 200 and r.json()["revision"] == 6
    before = _snapshot(client.app.state.settings.data_dir / "tasks" / tid)
    # expected_revision 不符优先返回 REVISION_CONFLICT。
    for stale in (5, 999):
        r = _rescreen(client, tid, stale, "P-1")
        assert r.status_code == 409 and r.json()["error"]["code"] == "REVISION_CONFLICT"
        assert r.json()["error"]["details"] == {"current_revision": 6}
    assert _snapshot(client.app.state.settings.data_dir / "tasks" / tid) == before
    # 缺少 proposal_id 为 422。
    r = client.post(f"/api/tasks/{tid}/rescreen", json={"expected_revision": 6})
    assert r.status_code == 422 and r.json()["error"]["code"] == "INVALID_REQUEST"
    # 配置构造失败 → CALIBRATION_INVALID，任务/产物不变且不运行 detect。
    def bad_config(_params):
        raise ValueError("invalid threshold")
    orig = fake_detector.config_from_dict
    fake_detector.config_from_dict = bad_config
    calls_before = len(fake_detector.detect_calls)
    r = _rescreen(client, tid, 6, "P-1")
    fake_detector.config_from_dict = orig
    assert r.status_code == 409 and r.json()["error"]["code"] == "CALIBRATION_INVALID"
    assert "Traceback" not in r.text and "invalid threshold" not in r.text
    assert len(fake_detector.detect_calls) == calls_before
    assert _snapshot(client.app.state.settings.data_dir / "tasks" / tid) == before


def test_repeated_rescreen_chains_rounds_and_ids(client, fake_detector, make_upload):
    task = _prepare_feedback(client, make_upload)
    tid = task["task_id"]
    r = _propose(client, tid, 5)
    pid1 = r.json()["proposal"]["proposal_id"]
    r = _rescreen(client, tid, 6, pid1)
    assert r.status_code == 200
    first = r.json()
    assert first["detection"]["round"] == 2 and first["next_candidate_seq"] == 9
    # 第二轮反馈：确认新候选 C0007、驳回 C0008（旧轮 C0001 已 inactive，不能作为反馈）。
    rev = first["revision"]
    rev = _patch(client, tid, "C0007", rev, status="confirmed", defect_type="short")["revision"]
    rev = _patch(client, tid, "C0008", rev, status="rejected")["revision"]
    calls_before = len(fake_detector.detect_calls)
    r = _propose(client, tid, rev)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["proposal"]["proposal_id"] == "P-2" and body["proposal"]["base_revision"] == rev + 1
    # 传入的候选包含归档旧候选，算法应只统计当前轮；后端忠实透传全部候选与原始算法。
    passed = fake_detector.propose_calls[-1]["candidates"]
    assert len(passed) == 8 and any(not c["active"] for c in passed)
    rev = body["revision"]
    r = _rescreen(client, tid, rev, "P-2")
    assert r.status_code == 200, r.text
    third = r.json()
    assert third["revision"] == rev + 1 and third["detection"]["round"] == 3
    assert len(third["detection"]["rounds"]) == 3
    assert [x["round"] for x in third["detection"]["rounds"]] == [1, 2, 3]
    # round2 的算法候选也已归档；人工候选始终 active；新轮编号从 9 开始。
    active_algo = [c for c in third["candidates"] if c["source"] == "algorithm" and c["active"]]
    assert [(c["id"], c["round"]) for c in active_algo] == [("C0009", 3), ("C0010", 3)]
    assert next(c for c in third["candidates"] if c["id"] == "C0007")["active"] is False
    assert next(c for c in third["candidates"] if c["id"] == "C0006")["active"] is True
    assert third["next_candidate_seq"] == 11
    assert third["counts"] == {"active_total": 3, "pending": 2, "confirmed": 1, "rejected": 0,
                               "manual": 1, "inactive": 7}
    assert len(fake_detector.detect_calls) == calls_before + 1
    assert fake_detector.detect_calls[-1]["id_start"] == 9
    assert third["calibration"]["proposals"][0]["applied"] is True
    assert third["calibration"]["proposals"][1]["applied"] is True


def test_real_pcbvision_propose_and_rescreen_end_to_end(real_client, make_upload):
    """不注入假检测器：用 A 的真实 detect_pair / propose_calibration 走通 P1 闭环。

    构造四个已知对比度的差异区：高对比缺铜应保留；两个低对比误报应被阈值上调消除；
    中对比候选保持待复核。A 的提案受单次 +20 上限约束为 partial（40→60），
    新阈值下两个低对比候选消失，高对比候选继续被检出。
    """
    import pcbvision

    H = W = 220
    tpl = np.full((H, W), 35, dtype=np.uint8)
    tpl[25:70, 25:80] = 205   # 高对比缺铜目标区
    tpl[110:150, 30:80] = 145  # 跨越铜/背景分界，反差仍为 55
    tpl[148:173, 161:195] = 100  # 低对比多余铜的基板区域
    cv2_rect = __import__("cv2").rectangle
    cv2_rect(tpl, (120, 25), (190, 40), 205, -1)
    cv2_rect(tpl, (130, 60), (145, 170), 205, -1)
    cv2_rect(tpl, (155, 100), (195, 145), 205, -1)
    cv2_rect(tpl, (20, 180), (200, 180), 205, 4)
    tpl[175:200, 120:160] = 135  # 中对比缺铜目标区（保持待复核）
    test = tpl.copy()
    test[40:55, 45:60] = 35    # 高对比缺铜，峰值 170
    test[120:135, 45:60] = 90  # 低对比缺铜，峰值 55
    test[180:195, 127:147] = 35  # 中对比缺铜，峰值 100
    test[152:168, 168:188] = 155  # 低对比多余铜，峰值 55
    import cv2
    ok1, b1 = cv2.imencode(".png", 255 - tpl)
    ok2, b2 = cv2.imencode(".png", 255 - test)
    assert ok1 and ok2
    r = make_upload(real_client, b1.tobytes(), b2.tobytes(), template_name="真实校准_模板.png",
                    test_name="真实校准_待检.png", name="真实 P1 闭环")
    assert r.status_code == 201, r.text
    task = r.json()
    assert task["status"] == "ok" and len(task["candidates"]) == 4, task.get("status_detail")
    initial_hash = task["detection"]["config_hash"]
    initial_rev = task["revision"]
    cands = task["candidates"]
    by_pol_peak = {(c["polarity"], c["peak_abs_diff"]): c for c in cands}
    high = by_pol_peak[("missing_copper", 170.0)]
    mid = by_pol_peak[("missing_copper", 100.0)]
    low_missing = by_pol_peak[("missing_copper", 55.0)]
    low_extra = by_pol_peak[("extra_copper", 55.0)]
    assert len({c["id"] for c in (high, mid, low_missing, low_extra)}) == 4
    # 真实 A 的方向归因：待检图少铜为 missing_copper、多铜为 extra_copper。
    assert high["score"] >= mid["score"] > 0

    def review(cid, rev, **fields):
        rr = real_client.patch(f"/api/tasks/{tid}/candidates/{cid}", json={"expected_revision": rev, "review": fields})
        assert rr.status_code == 200, rr.text
        return rr.json()["revision"]

    tid = task["task_id"]
    rev = initial_rev
    rev = review(high["id"], rev, status="confirmed", defect_type="open", note="高对比真实缺铜")
    rev = review(low_missing["id"], rev, status="rejected", note="低对比误报 A")
    rev = review(low_extra["id"], rev, status="rejected", note="低对比误报 B")
    assert mid["review"]["status"] == "pending"

    r = _propose(real_client, tid, rev)
    assert r.status_code == 200, r.text
    prop = r.json()["proposal"]
    assert prop["proposal_id"] == "P-1" and prop["base_revision"] == rev + 1
    assert prop["base_config_hash"] == initial_hash and prop["status"] == "partial"
    assert prop["changes"] == {"diff_threshold": {"from": 40.0, "to": 60.0}}
    assert prop["applied"] is False and prop["applied_at"] is None
    assert prop["rationale"]["n_confirmed"] == 1 and prop["rationale"]["n_rejected"] == 2
    assert prop["rationale"]["n_pending"] == 1 and prop["rationale"]["lever"] == "diff_threshold"
    assert prop["predicted_effect"]["removed"] == sorted([low_missing["id"], low_extra["id"]])
    assert prop["predicted_effect"]["kept_confirmed"] == [high["id"]]
    assert prop["predicted_effect"]["at_risk"] == []
    assert "上限" in prop["message"]
    rev = r.json()["revision"]
    staged = real_client.get(f"/api/tasks/{tid}").json()
    assert staged["calibration"]["proposals"][0] == prop
    assert staged["detection"]["params"]["detect"]["diff_threshold"] == 40.0

    r = _rescreen(real_client, tid, rev, "P-1")
    assert r.status_code == 200, r.text
    fresh = r.json()
    assert fresh["revision"] == rev + 1 and fresh["status"] == "ok"
    # 旧 4 个全部归档保留，新轮 2 个候选（高对比 + 中对比）续号，pending 默认。
    assert len(fresh["candidates"]) == 6
    old, new = fresh["candidates"][:4], fresh["candidates"][4:]
    assert all(c["active"] is False and c["round"] == 1 for c in old)
    assert [(c["id"], c["round"], c["active"]) for c in new] == [("C0005", 2, True), ("C0006", 2, True)]
    assert all(c["review"]["status"] == "pending" and c["review"]["reviewed_at"] is None for c in new)
    assert [c["polarity"] for c in new] == ["missing_copper", "missing_copper"]
    assert [c["peak_abs_diff"] for c in new] == [170.0, 100.0]
    # 旧复核记录保持：高对比已确认，两个低对比已驳回，中对比原本 pending。
    old_by_id = {c["id"]: c for c in old}
    assert old_by_id[high["id"]]["review"]["status"] == "confirmed"
    assert old_by_id[high["id"]]["review"]["note"] == "高对比真实缺铜"
    assert old_by_id[low_missing["id"]]["review"]["status"] == "rejected"
    assert old_by_id[low_extra["id"]]["review"]["status"] == "rejected"
    assert old_by_id[mid["id"]]["review"]["status"] == "pending"
    # 低对比假候选在新一轮中不再出现（真实 detect_pair 按阈值 60 复筛）。
    assert fresh["detection"]["round"] == 2 and len(fresh["detection"]["rounds"]) == 2
    assert fresh["detection"]["params"]["detect"]["diff_threshold"] == 60.0
    assert fresh["detection"]["rounds"][1]["status"] == "ok" and fresh["detection"]["rounds"][1]["proposal_id"] == "P-1"
    assert fresh["detection"]["config_hash"] != initial_hash
    new_cfg = pcbvision.DetectConfig.from_dict(fresh["detection"]["params"])
    assert fresh["detection"]["config_hash"] == pcbvision.config_hash(new_cfg)
    assert fresh["next_candidate_seq"] == 7
    assert fresh["counts"] == {"active_total": 2, "pending": 2, "confirmed": 0, "rejected": 0, "manual": 0, "inactive": 4}
    assert fresh["calibration"]["proposals"][0]["applied"] is True
    assert fresh["calibration"]["proposals"][0]["applied_at"] == fresh["updated_at"]
    # 真实产物已按新轮覆盖；导出只含活跃的 C0005、C0006。
    imported_cv2 = __import__("cv2")
    extra = imported_cv2.imdecode(np.frombuffer(real_client.get(f"/api/tasks/{tid}/images/diff_extra").content, np.uint8),
                                  imported_cv2.IMREAD_UNCHANGED)
    assert extra.shape == (H, W) and not np.any(extra)
    exp = real_client.get(f"/api/tasks/{tid}/export.csv")
    import csv
    import io
    rows = list(csv.reader(io.StringIO(exp.content.decode("utf-8-sig"), newline="")))
    assert [row[3] for row in rows[1:]] == ["C0005", "C0006"]
    assert [row[5] for row in rows[1:]] == ["待复核", "待复核"]
    # 再次应用同一提案拒绝；任务不变。
    again = _rescreen(real_client, tid, fresh["revision"], "P-1")
    assert again.status_code == 409 and again.json()["error"]["code"] == "CALIBRATION_INVALID"
    assert real_client.get(f"/api/tasks/{tid}").json() == fresh
