"""复核状态机、人工补框、删除与错误码测试（任务书 C：C5–C9）。"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from conftest import make_png


def _create(client, make_upload, name="复核测试"):
    r = make_upload(client, make_png(seed=201), make_png(seed=202), name=name)
    assert r.status_code == 201, r.text
    return r.json()


def _patch(client, tid, cid, body):
    return client.patch(f"/api/tasks/{tid}/candidates/{cid}", json=body)


def _add(client, tid, body):
    return client.post(f"/api/tasks/{tid}/candidates", json=body)


def _delete(client, tid, cid, expected=None):
    url = f"/api/tasks/{tid}/candidates/{cid}"
    if expected is not None:
        url += f"?expected_revision={expected}"
    return client.delete(url)


def _disk_task(client, tid):
    return client.app.state.settings.data_dir / "tasks" / tid / "task.json"


def _events(client, tid):
    path = client.app.state.settings.data_dir / "tasks" / tid / "events.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def test_c5_full_review_lifecycle_and_timestamps(client, make_upload):
    task = _create(client, make_upload)
    tid = task["task_id"]
    original_updated = task["updated_at"]
    original_created = task["created_at"]

    # 1) pending → confirmed（需类型）
    r = _patch(client, tid, "C0001", {
        "expected_revision": 1,
        "review": {"status": "confirmed", "defect_type": "open", "note": "线宽收窄，疑似断路", "reviewer": "张三"},
    })
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body) == {"revision", "candidate", "counts"} and body["revision"] == 2
    c = body["candidate"]
    assert c["review"]["status"] == "confirmed" and c["review"]["defect_type"] == "open"
    assert c["review"]["note"] == "线宽收窄，疑似断路" and c["review"]["reviewer"] == "张三"
    confirmed_at = c["review"]["reviewed_at"]
    assert confirmed_at is not None and confirmed_at == c["updated_at"]
    assert c["created_at"] == original_created
    assert body["counts"] == {"active_total": 5, "pending": 4, "confirmed": 1,
                              "rejected": 0, "manual": 0, "inactive": 0}
    saved = client.get(f"/api/tasks/{tid}").json()
    assert saved["revision"] == 2 and saved["updated_at"] > original_updated
    assert saved["updated_at"] == c["updated_at"]
    assert saved["candidates"][0] == c and saved["counts"] == body["counts"]
    assert _events(client, tid)[-1]["type"] == "review_updated"
    assert _events(client, tid)[-1]["revision"] == 2
    assert _events(client, tid)[-1]["data"]["candidate_id"] == "C0001"

    # 2) confirmed → rejected：类型清空，reviewed_at 更新为新决定时间，备注/复核人保留
    r = _patch(client, tid, "C0001", {"expected_revision": 2, "review": {"status": "rejected"}})
    assert r.status_code == 200
    body = r.json()
    c = body["candidate"]
    assert body["revision"] == 3
    assert c["review"]["status"] == "rejected" and c["review"]["defect_type"] is None
    assert c["review"]["note"] == "线宽收窄，疑似断路" and c["review"]["reviewer"] == "张三"
    assert c["review"]["reviewed_at"] is not None and c["review"]["reviewed_at"] > confirmed_at
    assert c["updated_at"] == c["review"]["reviewed_at"] > saved["updated_at"]
    assert body["counts"]["rejected"] == 1 and body["counts"]["confirmed"] == 0 and body["counts"]["pending"] == 4

    # 3) rejected → pending：类型/时间清空，决定时间设为 None；备注保留。
    previous_updated = c["updated_at"]
    r = _patch(client, tid, "C0001", {"expected_revision": 3, "review": {"status": "pending", "defect_type": "short"}})
    assert r.status_code == 200
    body = r.json()
    c = body["candidate"]
    assert body["revision"] == 4
    assert c["review"]["status"] == "pending" and c["review"]["defect_type"] is None
    assert c["review"]["reviewed_at"] is None and c["review"]["note"] == "线宽收窄，疑似断路"
    assert c["updated_at"] > previous_updated
    assert body["counts"] == {"active_total": 5, "pending": 5, "confirmed": 0,
                              "rejected": 0, "manual": 0, "inactive": 0}

    # 4) pending → rejected 可直接；rejected → confirmed 必须带类型。
    r = _patch(client, tid, "C0001", {"expected_revision": 4, "review": {"status": "rejected"}})
    assert r.status_code == 200 and r.json()["candidate"]["review"]["reviewed_at"] is not None
    r = _patch(client, tid, "C0001", {"expected_revision": 5, "review": {"status": "confirmed"}})
    assert r.status_code == 400 and r.json()["error"]["code"] == "REVIEW_INVALID"
    assert r.json()["error"]["message"] == "确认缺陷前必须选择有效的缺陷类型"
    r = _patch(client, tid, "C0001", {"expected_revision": 5, "review": {"status": "confirmed", "defect_type": "short"}})
    assert r.status_code == 200
    body = r.json()
    assert body["revision"] == 6 and body["candidate"]["review"]["defect_type"] == "short"
    reviewed_at = body["candidate"]["review"]["reviewed_at"]
    updated_at = body["candidate"]["updated_at"]

    # 5) 仅改类型：不再改 reviewed_at，但 updated_at/revision 递增。
    r = _patch(client, tid, "C0001", {"expected_revision": 6, "review": {"defect_type": "spur"}})
    assert r.status_code == 200
    body = r.json()
    assert body["revision"] == 7 and body["candidate"]["review"]["status"] == "confirmed"
    assert body["candidate"]["review"]["defect_type"] == "spur"
    assert body["candidate"]["review"]["reviewed_at"] == reviewed_at
    assert body["candidate"]["updated_at"] > updated_at
    updated_at = body["candidate"]["updated_at"]
    reviewed_at = body["candidate"]["review"]["reviewed_at"]

    # 6) 仅改备注/复核人（可空串清空）：reviewed_at 保持最近决定时间。
    r = _patch(client, tid, "C0001", {"review": {"note": "", "reviewer": "李四"}})
    assert r.status_code == 200
    body = r.json()
    assert body["revision"] == 8 and body["candidate"]["review"]["note"] == ""
    assert body["candidate"]["review"]["reviewer"] == "李四"
    assert body["candidate"]["review"]["defect_type"] == "spur"
    assert body["candidate"]["review"]["reviewed_at"] == reviewed_at
    assert body["candidate"]["updated_at"] > updated_at


def test_c5_status_omitted_enum_rules(client, make_upload):
    task = _create(client, make_upload)
    tid = task["task_id"]
    rev = 1
    # 未复核候选忽略 defect_type（合法或非法都不改），仍正常递增 revision。
    for attempted in ("short", "not-a-defect"):
        r = _patch(client, tid, "C0002", {"expected_revision": rev, "review": {"defect_type": attempted, "note": "仅备注"}})
        assert r.status_code == 200, r.text
        body = r.json()
        rev = body["revision"]
        assert body["candidate"]["review"]["status"] == "pending"
        assert body["candidate"]["review"]["defect_type"] is None
        assert body["candidate"]["review"]["reviewed_at"] is None
        assert body["candidate"]["review"]["note"] == "仅备注"
    # rejected 状态下仅传 defect_type 也被忽略。
    r = _patch(client, tid, "C0002", {"expected_revision": rev, "review": {"status": "rejected"}})
    rev = r.json()["revision"]
    r = _patch(client, tid, "C0002", {"expected_revision": rev, "review": {"defect_type": "open"}})
    assert r.status_code == 200
    body = r.json()
    rev = body["revision"]
    assert body["candidate"]["review"]["status"] == "rejected" and body["candidate"]["review"]["defect_type"] is None
    # confirmed 后仅传非法类型 → REVIEW_INVALID，且任务不变。
    r = _patch(client, tid, "C0003", {"expected_revision": rev, "review": {"status": "confirmed", "defect_type": "other"}})
    assert r.status_code == 200
    rev = r.json()["revision"]
    before = _disk_task(client, tid).read_bytes()
    r = _patch(client, tid, "C0003", {"expected_revision": rev, "review": {"defect_type": "burn"}})
    assert r.status_code == 400 and r.json()["error"]["code"] == "REVIEW_INVALID"
    assert _disk_task(client, tid).read_bytes() == before
    # 已 confirmed 再传 status=confirmed 而不传 defect_type：沿用已保存类型。
    r = _patch(client, tid, "C0003", {"expected_revision": rev, "review": {"status": "confirmed", "note": "再次确认"}})
    assert r.status_code == 200
    body = r.json()
    assert body["candidate"]["review"]["defect_type"] == "other" and body["candidate"]["review"]["note"] == "再次确认"
    # 其他合法类型均可用；全部为字符串枚举。
    for dtype in ("open", "short", "mousebite", "spur", "copper", "pin_hole", "other"):
        r = _patch(client, tid, "C0003", {"review": {"status": "confirmed", "defect_type": dtype}})
        assert r.status_code == 200 and r.json()["candidate"]["review"]["defect_type"] == dtype


def test_c6_patch_validation_errors_do_not_mutate(client, make_upload):
    task = _create(client, make_upload)
    tid = task["task_id"]
    path = _disk_task(client, tid)
    original = path.read_bytes()

    # 确认缺类型 / 非法类型。
    for review in ({"status": "confirmed"}, {"status": "confirmed", "defect_type": "burn"},
                   {"status": "confirmed", "defect_type": "OPEN"}):
        r = _patch(client, tid, "C0001", {"expected_revision": 1, "review": review})
        assert r.status_code == 400 and r.json()["error"]["code"] == "REVIEW_INVALID"
        if not review.get("defect_type"):
            assert r.json()["error"]["message"] == "确认缺陷前必须选择有效的缺陷类型"
        assert path.read_bytes() == original
    # 文本超长：501 / 51；恰好 500 / 50 允许。
    r = _patch(client, tid, "C0001", {"expected_revision": 1, "review": {"note": "字" * 501}})
    assert r.status_code == 400 and r.json()["error"]["code"] == "REVIEW_INVALID"
    assert "500" in r.json()["error"]["message"] and path.read_bytes() == original
    r = _patch(client, tid, "C0001", {"expected_revision": 1, "review": {"reviewer": "人" * 51}})
    assert r.status_code == 400 and r.json()["error"]["code"] == "REVIEW_INVALID"
    assert "50" in r.json()["error"]["message"] and path.read_bytes() == original
    r = _patch(client, tid, "C0001", {"expected_revision": 1, "review": {"status": "confirmed", "defect_type": "open",
                                                                          "note": "字" * 500, "reviewer": "人" * 50}})
    assert r.status_code == 200 and r.json()["candidate"]["review"]["note"] == "字" * 500
    # 过期 revision：即使候选不存在也先报 REVISION_CONFLICT（公共步骤 1）。
    for cid in ("C0001", "C9999"):
        r = _patch(client, tid, cid, {"expected_revision": 1, "review": {"status": "rejected"}})
        assert r.status_code == 409
        err = r.json()["error"]
        assert err["code"] == "REVISION_CONFLICT" and err["details"] == {"current_revision": 2}
    # 候选不存在。
    r = _patch(client, tid, "C9999", {"expected_revision": 2, "review": {"note": "x"}})
    assert r.status_code == 404 and r.json()["error"]["code"] == "CANDIDATE_NOT_FOUND"
    # 非法 status 由 Pydantic Literal 拦截为 422 INVALID_REQUEST。
    r = _patch(client, tid, "C0001", {"expected_revision": 2, "review": {"status": "approved"}})
    assert r.status_code == 422 and r.json()["error"]["code"] == "INVALID_REQUEST"
    assert r.json()["error"]["details"]["errors"]
    # 缺 review / JSON 损坏 / 类型错误。
    for kwargs in ({"json": {"expected_revision": 2}},
                   {"json": {"expected_revision": 2, "review": {"note": 123}}},
                   {"content": b"{bad json", "headers": {"Content-Type": "application/json"}}):
        r = client.patch(f"/api/tasks/{tid}/candidates/C0001", **kwargs)
        assert r.status_code == 422 and r.json()["error"]["code"] == "INVALID_REQUEST"
    # 以上失败都不应改变 revision=2 / updated_at / 磁盘。
    assert path.read_bytes() == original or client.get(f"/api/tasks/{tid}").json()["revision"] == 2
    assert client.get(f"/api/tasks/{tid}").json()["counts"]["confirmed"] == 1


def test_c7_optimistic_lock_same_revision_second_writer_conflicts(client, make_upload):
    task = _create(client, make_upload)
    tid = task["task_id"]
    first = _patch(client, tid, "C0001", {"expected_revision": 1, "review": {"status": "confirmed", "defect_type": "open"}})
    assert first.status_code == 200 and first.json()["revision"] == 2
    before = _disk_task(client, tid).read_bytes()
    second = _patch(client, tid, "C0002", {"expected_revision": 1, "review": {"status": "rejected"}})
    assert second.status_code == 409
    assert second.json()["error"]["code"] == "REVISION_CONFLICT"
    assert second.json()["error"]["details"] == {"current_revision": 2}
    assert _disk_task(client, tid).read_bytes() == before
    # 使用最新 revision 则成功。
    third = _patch(client, tid, "C0002", {"expected_revision": 2, "review": {"status": "rejected"}})
    assert third.status_code == 200 and third.json()["revision"] == 3


def test_c8_manual_candidate_create_patch_delete_and_ids(client, make_upload):
    task = _create(client, make_upload)
    tid = task["task_id"]
    r = _add(client, tid, {"expected_revision": 1, "bbox": {"x1": 20, "y1": 25, "x2": 35, "y2": 40},
                           "defect_type": "mousebite", "note": "人工发现", "reviewer": "李四"})
    assert r.status_code == 201, r.text
    body = r.json()
    assert set(body) == {"revision", "candidate", "counts"} and body["revision"] == 2
    c = body["candidate"]
    assert set(c) == {"id", "source", "round", "active", "bbox", "polarity", "score", "area_px",
                      "mean_abs_diff", "peak_abs_diff", "elongation", "fill_ratio", "flags", "review",
                      "created_at", "updated_at"}
    assert c["id"] == "C0006" and c["source"] == "manual" and c["round"] is None and c["active"] is True
    assert c["polarity"] == "unknown" and c["bbox"] == {"x1": 20, "y1": 25, "x2": 35, "y2": 40}
    for key in ("score", "area_px", "mean_abs_diff", "peak_abs_diff", "elongation", "fill_ratio"):
        assert c[key] is None
    assert c["flags"] == []
    assert c["review"]["status"] == "confirmed" and c["review"]["defect_type"] == "mousebite"
    assert c["review"]["note"] == "人工发现" and c["review"]["reviewer"] == "李四"
    assert c["review"]["reviewed_at"] == c["created_at"] == c["updated_at"] is not None
    assert body["counts"] == {"active_total": 6, "pending": 5, "confirmed": 1,
                              "rejected": 0, "manual": 1, "inactive": 0}
    saved = client.get(f"/api/tasks/{tid}").json()
    assert saved["next_candidate_seq"] == 7 and saved["candidates"][-1] == c
    assert saved["updated_at"] == c["updated_at"] > task["updated_at"]
    assert _events(client, tid)[-1]["type"] == "candidate_added"

    # 人工候选可驳回。
    r = _patch(client, tid, "C0006", {"expected_revision": 2, "review": {"status": "rejected"}})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["revision"] == 3 and body["candidate"]["review"]["status"] == "rejected"
    assert body["candidate"]["review"]["defect_type"] is None
    assert body["candidate"]["review"]["reviewed_at"] >= c["review"]["reviewed_at"]
    assert body["candidate"]["review"]["note"] == "人工发现"
    assert body["counts"] == {"active_total": 6, "pending": 5, "confirmed": 0,
                              "rejected": 1, "manual": 1, "inactive": 0}
    # manual 也可确认/待复核（任意切换）。
    r = _patch(client, tid, "C0006", {"expected_revision": 3, "review": {"status": "confirmed", "defect_type": "copper"}})
    assert r.status_code == 200 and r.json()["candidate"]["review"]["defect_type"] == "copper"
    rev = r.json()["revision"]
    r = _patch(client, tid, "C0006", {"expected_revision": rev, "review": {"status": "pending"}})
    assert r.status_code == 200 and r.json()["candidate"]["review"]["reviewed_at"] is None
    rev = r.json()["revision"]
    # 删除人工候选：返回删除号、计数、revision+1、next_candidate_seq 不回退。
    before_delete = client.get(f"/api/tasks/{tid}").json()
    r = _delete(client, tid, "C0006", expected=rev)
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body) == {"revision", "deleted", "counts"} and body["revision"] == rev + 1
    assert body["deleted"] == "C0006"
    assert body["counts"] == {"active_total": 5, "pending": 5, "confirmed": 0,
                              "rejected": 0, "manual": 0, "inactive": 0}
    after = client.get(f"/api/tasks/{tid}").json()
    assert [c["id"] for c in after["candidates"]] == ["C0001", "C0002", "C0003", "C0004", "C0005"]
    assert after["next_candidate_seq"] == 7 and after["revision"] == rev + 1
    assert after["updated_at"] >= before_delete["updated_at"]
    last_event = _events(client, tid)[-1]
    assert last_event["type"] == "candidate_deleted" and last_event["revision"] == rev + 1
    # data 为被删候选的完整快照。
    assert last_event["data"]["id"] == "C0006" and last_event["data"]["review"]["status"] == "pending"
    assert last_event["data"]["review"]["note"] == "人工发现"
    # 编号不复用：下一人工框为 C0007；允许与已有候选重叠，不去重。
    r = _add(client, tid, {"bbox": {"x1": 8, "y1": 8, "x2": 18, "y2": 17}, "defect_type": "short"})
    assert r.status_code == 201
    assert r.json()["candidate"]["id"] == "C0007"
    assert r.json()["candidate"]["review"]["note"] == "" and r.json()["candidate"]["review"]["reviewer"] == ""
    assert r.json()["counts"]["manual"] == 1 and r.json()["counts"]["active_total"] == 6
    r = _add(client, tid, {"bbox": {"x1": 8, "y1": 8, "x2": 18, "y2": 17}, "defect_type": "open"})
    assert r.status_code == 201 and r.json()["candidate"]["id"] == "C0008"
    assert client.get(f"/api/tasks/{tid}").json()["next_candidate_seq"] == 9
    # 删除人工候选可不传 expected_revision。
    r = _delete(client, tid, "C0007")
    assert r.status_code == 200 and r.json()["deleted"] == "C0007"


@pytest.mark.parametrize(
    "bbox,code",
    [
        ({"x1": 10, "y1": 10, "x2": 12, "y2": 20}, "BBOX_TOO_SMALL"),   # 宽 2
        ({"x1": 10, "y1": 10, "x2": 20, "y2": 12}, "BBOX_TOO_SMALL"),   # 高 2
        ({"x1": 10, "y1": 10, "x2": 10, "y2": 20}, "BBOX_TOO_SMALL"),
        ({"x1": 15, "y1": 10, "x2": 12, "y2": 20}, "BBOX_TOO_SMALL"),   # 反向
        ({"x1": -1, "y1": 10, "x2": 5, "y2": 20}, "BBOX_OUT_OF_BOUNDS"),
        ({"x1": 10, "y1": -1, "x2": 20, "y2": 10}, "BBOX_OUT_OF_BOUNDS"),
        ({"x1": 150, "y1": 10, "x2": 161, "y2": 20}, "BBOX_OUT_OF_BOUNDS"),
        ({"x1": 10, "y1": 115, "x2": 20, "y2": 121}, "BBOX_OUT_OF_BOUNDS"),
        # 过小判定优先于越界（先边长、后边界）。
        ({"x1": -1, "y1": 0, "x2": 1, "y2": 10}, "BBOX_TOO_SMALL"),
    ],
)
def test_c9_manual_bbox_validation(client, make_upload, bbox, code):
    task = _create(client, make_upload)
    tid = task["task_id"]
    before = _disk_task(client, tid).read_bytes()
    r = _add(client, tid, {"expected_revision": 1, "bbox": bbox, "defect_type": "open"})
    assert r.status_code == 400, r.text
    err = r.json()["error"]
    assert err["code"] == code
    if code == "BBOX_OUT_OF_BOUNDS":
        assert err["details"]["image_size"] == {"width": 160, "height": 120}
    assert _disk_task(client, tid).read_bytes() == before
    assert len(client.get(f"/api/tasks/{tid}").json()["candidates"]) == 5


def test_c9_manual_validation_order_types_length_revision_and_boundary(client, make_upload):
    task = _create(client, make_upload)
    tid = task["task_id"]
    before = _disk_task(client, tid).read_bytes()
    # revision 最先。
    r = _add(client, tid, {"expected_revision": 99, "bbox": {"x1": 0, "y1": 0, "x2": 1, "y2": 1}, "defect_type": "bad",
                           "note": "x" * 999})
    assert r.status_code == 409 and r.json()["error"]["code"] == "REVISION_CONFLICT"
    # 类型先于文本/框校验。
    r = _add(client, tid, {"expected_revision": 1, "bbox": {"x1": 0, "y1": 0, "x2": 1, "y2": 1}, "defect_type": "bad",
                           "note": "x" * 999})
    assert r.status_code == 400 and r.json()["error"]["code"] == "REVIEW_INVALID"
    for field, value in (("note", "x" * 501), ("reviewer", "x" * 51)):
        payload = {"expected_revision": 1, "bbox": {"x1": 0, "y1": 0, "x2": 1, "y2": 1},
                   "defect_type": "open", field: value}
        r = _add(client, tid, payload)
        assert r.status_code == 400 and r.json()["error"]["code"] == "REVIEW_INVALID"
    assert _disk_task(client, tid).read_bytes() == before
    # 最小合法 3×3，贴左上角 (0,0) 合法；右下角贴边合法。
    r = _add(client, tid, {"expected_revision": 1, "bbox": {"x1": 0, "y1": 0, "x2": 3, "y2": 3}, "defect_type": "open"})
    assert r.status_code == 201, r.text
    r = _add(client, tid, {"expected_revision": 2, "bbox": {"x1": 157, "y1": 117, "x2": 160, "y2": 120},
                           "defect_type": "short", "note": "n" * 500, "reviewer": "r" * 50})
    assert r.status_code == 201, r.text
    # expected_revision 是可选乐观锁：省略时仍可添加。
    r = _add(client, tid, {"bbox": {"x1": 10, "y1": 10, "x2": 13, "y2": 13}, "defect_type": "open"})
    assert r.status_code == 201 and r.json()["revision"] == 4
    # 缺必填字段/类型错误为 422。
    for payload in ({"expected_revision": 4, "bbox": {"x1": 0, "y1": 0, "x2": 3}, "defect_type": "open"},
                    {"expected_revision": 4, "defect_type": "open"},
                    {"expected_revision": 4, "bbox": {"x1": "a", "y1": 0, "x2": 3, "y2": 3}, "defect_type": "open"}):
        r = _add(client, tid, payload)
        assert r.status_code == 422 and r.json()["error"]["code"] == "INVALID_REQUEST"


def test_c9_delete_protection_and_errors(client, make_upload):
    task = _create(client, make_upload)
    tid = task["task_id"]
    before = _disk_task(client, tid).read_bytes()
    r = _delete(client, tid, "C0001", expected=1)
    assert r.status_code == 409, r.text
    assert r.json()["error"]["code"] == "CANNOT_DELETE_ALGORITHM_CANDIDATE"
    assert _disk_task(client, tid).read_bytes() == before
    r = _delete(client, tid, "C9999", expected=1)
    assert r.status_code == 404 and r.json()["error"]["code"] == "CANDIDATE_NOT_FOUND"
    # revision 优先于算法候选保护。
    r = _delete(client, tid, "C0001", expected=999)
    assert r.status_code == 409 and r.json()["error"]["code"] == "REVISION_CONFLICT"
    assert r.json()["error"]["details"]["current_revision"] == 1
    # 非整数查询参数为 422；路径穿越候选 id 不会访问到任意文件。
    r = _delete(client, tid, "C0001", expected="abc")
    assert r.status_code == 422 and r.json()["error"]["code"] == "INVALID_REQUEST"
    r = client.delete(f"/api/tasks/{tid}/candidates/..%2F..%2Ftask.json?expected_revision=1")
    assert r.status_code == 404 and r.json()["error"]["code"] in {"NOT_FOUND", "CANDIDATE_NOT_FOUND"}
    assert _disk_task(client, tid).read_bytes() == before
