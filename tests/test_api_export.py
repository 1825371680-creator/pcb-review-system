"""CSV 导出规范测试（任务书 C：C10）。"""

from __future__ import annotations

import copy
import csv
import io
import json
import re
from pathlib import Path

import pytest

from conftest import make_png
from pcbapp.export import CSV_HEADERS, build_csv


EXPECTED_HEADERS = [
    "任务编号", "模板图名", "待检图名", "候选编号", "来源", "复核状态", "缺陷类型",
    "坐标x1", "坐标y1", "坐标x2", "坐标y2", "极性", "置信分", "备注", "复核人", "复核时间",
]


def _parse(data: bytes):
    assert data.startswith(b"\xef\xbb\xbf")
    text = data.decode("utf-8-sig")
    return list(csv.reader(io.StringIO(text, newline="")))


def _create(client, make_upload):
    r = make_upload(client, make_png(seed=301), make_png(seed=302), template_name="=模板.png",
                    test_name="待检+图.png", name="导出")
    assert r.status_code == 201, r.text
    return r.json()


def _patch(client, tid, cid, status, dtype=None, note=None, reviewer=None, rev=None):
    review = {"status": status}
    if dtype is not None:
        review["defect_type"] = dtype
    if note is not None:
        review["note"] = note
    if reviewer is not None:
        review["reviewer"] = reviewer
    body = {"review": review}
    if rev is not None:
        body["expected_revision"] = rev
    r = client.patch(f"/api/tasks/{tid}/candidates/{cid}", json=body)
    assert r.status_code == 200, r.text
    return r.json()


def test_c10_csv_full_spec_mappings_escaping_and_export_audit(client, make_upload):
    task = _create(client, make_upload)
    tid = task["task_id"]
    rev = 1
    # 已确认：公式备注、公式复核人、公式模板名均需中和；类型映射中文。
    r = _patch(client, tid, "C0001", "confirmed", "open", "=1+1", "@reviewer", rev)
    rev = r["revision"]
    special_note = '含逗号,引号"以及\n换行'
    r = _patch(client, tid, "C0002", "confirmed", "short", special_note, "王五", rev)
    rev = r["revision"]
    r = _patch(client, tid, "C0003", "confirmed", "mousebite", "-2+3", "赵六", rev)
    rev = r["revision"]
    # 驳回：类型强制为空、决定时间存在；备注 "+cmd" 中和。
    r = _patch(client, tid, "C0004", "rejected", None, "+cmd", "钱七", rev)
    rev = r["revision"]
    # C0005 保持 pending。
    # 人工补框：来源/确认类型 copper→余铜/极性 unknown→未判定/分数空。
    r = client.post(f"/api/tasks/{tid}/candidates", json={
        "expected_revision": rev, "bbox": {"x1": 20, "y1": 21, "x2": 36, "y2": 38},
        "defect_type": "copper", "note": "人工,备注\"引用\"", "reviewer": "人工复核员",
    })
    assert r.status_code == 201
    rev = r.json()["revision"]
    r = _patch(client, tid, "C0002", "rejected", None, None, None, rev)  # 为映射 rejected 保留 C0004；C0002 改回 confirmed 更直观
    # 上面把 C0002 改驳回后立刻恢复为 confirmed，仍验证状态/类型清理和再确认。
    rev = r["revision"]
    r = _patch(client, tid, "C0002", "confirmed", "short", None, None, rev)
    rev = r["revision"]
    # 记录导出前状态。
    before = client.get(f"/api/tasks/{tid}").json()
    assert before["revision"] == rev
    disk = client.app.state.settings.data_dir / "tasks" / tid
    task_bytes_before = (disk / "task.json").read_bytes()
    events_before = [json.loads(x) for x in (disk / "events.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]

    response = client.get(f"/api/tasks/{tid}/export.csv")
    assert response.status_code == 200
    assert response.headers["content-type"] == "text/csv; charset=utf-8"
    assert response.headers["content-disposition"] == f'attachment; filename="review_{tid}.csv"'
    assert response.headers["cache-control"] == "no-store"
    data = response.content
    assert data.startswith(b"\xef\xbb\xbf")
    # csv.writer 的 lineterminator=CRLF；字段内换行保持原始 \n。
    assert data.split(b"\r\n", 1)[0].decode("utf-8-sig") == ",".join(EXPECTED_HEADERS)
    assert data.endswith(b"\r\n")
    rows = _parse(data)
    assert rows[0] == EXPECTED_HEADERS == list(CSV_HEADERS) and len(rows[0]) == 16
    assert len(rows) == 1 + 6  # 5 个算法候选（含 pending/rejected）+ 1 个人工
    by_id = {row[3]: row for row in rows[1:]}
    assert list(by_id) == ["C0001", "C0002", "C0003", "C0004", "C0005", "C0006"]
    for row in rows[1:]:
        assert len(row) == 16
        assert row[0] == tid
        assert row[1] == "'=模板.png"  # 模板图名以 = 开头被转义

    c1 = by_id["C0001"]
    assert c1[2] == "待检+图.png"  # 开头的待字不是公式前缀，保留原样
    assert c1[4] == "算法检测" and c1[5] == "已确认" and c1[6] == "断路"
    assert c1[7:11] == [str(before["candidates"][0]["bbox"][k]) for k in ("x1", "y1", "x2", "y2")]
    assert c1[11] == "缺铜" and c1[12] == "0.9521" and c1[13] == "'=1+1"
    assert c1[14] == "'@reviewer"
    assert c1[15] == before["candidates"][0]["review"]["reviewed_at"] and c1[15] != ""
    c2 = by_id["C0002"]
    assert c2[4] == "算法检测" and c2[5] == "已确认" and c2[6] == "短路"
    assert c2[11] == "多余铜" and c2[12] == "0.8342"
    assert c2[13] == special_note  # 逗号/引号/换行经标准 csv 转义后逐字符还原
    c3 = by_id["C0003"]
    assert c3[5] == "已确认" and c3[6] == "鼠咬" and c3[11] == "混合" and c3[12] == "0.7321"
    assert c3[13] == "'-2+3" and c3[14] == "赵六"
    c4 = by_id["C0004"]
    assert c4[4] == "算法检测" and c4[5] == "已驳回" and c4[6] == ""
    assert c4[11] == "缺铜" and c4[12] == "0.6212" and c4[13] == "'+cmd" and c4[14] == "钱七"
    assert c4[15] != ""
    c5 = by_id["C0005"]
    assert c5[4] == "算法检测" and c5[5] == "待复核" and c5[6] == ""
    assert c5[11] == "多余铜" and c5[12] == "0.5123"
    assert c5[13] == "" and c5[14] == "" and c5[15] == ""
    manual = by_id["C0006"]
    assert manual[4] == "人工补录" and manual[5] == "已确认" and manual[6] == "余铜"
    assert manual[7:11] == ["20", "21", "36", "38"]
    assert manual[11] == "未判定" and manual[12] == ""
    assert manual[13] == '人工,备注"引用"' and manual[14] == "人工复核员" and manual[15] != ""

    # 导出写文件到 exports/ 且不改 task.json / revision / updated_at，只追加 exported 事件。
    export_files = list((disk / "exports").glob("review_*.csv"))
    assert len(export_files) == 1
    assert re.fullmatch(r"review_\d{8}-\d{6}\.csv", export_files[0].name)
    assert export_files[0].read_bytes() == data
    assert (disk / "task.json").read_bytes() == task_bytes_before
    after = client.get(f"/api/tasks/{tid}").json()
    assert after["revision"] == rev and after["updated_at"] == before["updated_at"]
    events_after = [json.loads(x) for x in (disk / "events.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
    assert events_after[:len(events_before)] == events_before
    new_events = events_after[len(events_before):]
    assert len(new_events) == 1
    ev = new_events[0]
    assert set(ev) == {"ts", "type", "revision", "data"}
    assert ev["type"] == "exported" and ev["revision"] == rev and ev["data"]["rows"] == 6
    # 再导出一次：仍不改 revision，事件累计。
    r2 = client.get(f"/api/tasks/{tid}/export.csv")
    assert r2.status_code == 200 and r2.content == data
    assert client.get(f"/api/tasks/{tid}").json()["revision"] == rev


def test_c10_build_csv_all_mappings_score_format_and_inactive_exclusion():
    task = {
        "task_id": "T20261218-153012-a1b2c3",
        "images": {"template": {"filename": "temp.png"}, "test": {"filename": "test.png"}},
        "candidates": [],
    }
    type_map = {"open": "断路", "short": "短路", "mousebite": "鼠咬", "spur": "毛刺",
                "copper": "余铜", "pin_hole": "针孔", "other": "其他"}
    pol_map = {"missing_copper": "缺铜", "extra_copper": "多余铜", "mixed": "混合", "unknown": "未判定"}
    candidates = []
    seq = 1
    for i, (dtype, cn) in enumerate(type_map.items()):
        candidates.append({
            "id": f"C{seq:04d}", "source": "algorithm", "round": 1, "active": True,
            "bbox": {"x1": 1, "y1": 2, "x2": 10, "y2": 20},
            "polarity": list(pol_map)[i % 4], "score": 0.9 if i == 0 else 0.12344 + i,
            "area_px": 1, "mean_abs_diff": 1.0, "peak_abs_diff": 1.0, "elongation": 1.0, "fill_ratio": 0.5,
            "flags": [], "review": {"status": "confirmed", "defect_type": dtype, "note": "", "reviewer": "", "reviewed_at": "2026-12-18T15:30:12+08:00"},
            "created_at": "x", "updated_at": "x",
        })
        seq += 1
    # 人工 + unknown 极性，score=None → 空串；纯四舍五入四位。
    candidates.append({
        "id": "C0008", "source": "manual", "round": None, "active": True,
        "bbox": {"x1": 5, "y1": 6, "x2": 15, "y2": 16}, "polarity": "unknown", "score": None,
        "area_px": None, "mean_abs_diff": None, "peak_abs_diff": None, "elongation": None, "fill_ratio": None,
        "flags": [], "review": {"status": "confirmed", "defect_type": "other", "note": "", "reviewer": "", "reviewed_at": "2026-12-18T15:30:12+08:00"},
        "created_at": "x", "updated_at": "x",
    })
    # 所有状态映射各一 + inactive 不应出现。
    for status in ("pending", "rejected"):
        candidates.append({
            "id": f"C{seq:04d}", "source": "algorithm", "round": 1, "active": True,
            "bbox": {"x1": 0, "y1": 0, "x2": 4, "y2": 4}, "polarity": "mixed", "score": 0.5,
            "area_px": 1, "mean_abs_diff": 1.0, "peak_abs_diff": 1.0, "elongation": 1.0, "fill_ratio": 0.5,
            "flags": [], "review": {"status": status, "defect_type": None, "note": "", "reviewer": "", "reviewed_at": None},
            "created_at": "x", "updated_at": "x",
        })
        seq += 1
    candidates.append({
        "id": "C0099", "source": "algorithm", "round": 1, "active": False,
        "bbox": {"x1": 0, "y1": 0, "x2": 4, "y2": 4}, "polarity": "missing_copper", "score": 0.99,
        "area_px": 1, "mean_abs_diff": 1.0, "peak_abs_diff": 1.0, "elongation": 1.0, "fill_ratio": 0.5,
        "flags": [], "review": {"status": "confirmed", "defect_type": "open", "note": "已归档不可导出", "reviewer": "", "reviewed_at": "2026-12-18T15:30:12+08:00"},
        "created_at": "x", "updated_at": "x",
    })
    task["candidates"] = candidates
    original = copy.deepcopy(task)
    rows = _parse(build_csv(task))
    assert task == original  # 纯函数，不修改输入
    assert rows[0] == EXPECTED_HEADERS
    body = rows[1:]
    assert len(body) == 10 and all(row[3] != "C0099" for row in body)
    assert [row[3] for row in body] == sorted(row[3] for row in body)
    for row, (dtype, cn) in zip(body[:7], type_map.items()):
        assert row[4] == "算法检测" and row[5] == "已确认" and row[6] == cn
        assert row[11] == pol_map[list(pol_map)[list(type_map).index(dtype) % 4]]
    assert body[0][12] == "0.9000"  # 0.9 → 四位小数
    assert body[1][12] == "1.1234"
    assert body[1][13] == "" and body[1][14] == ""
    assert body[7][4] == "人工补录" and body[7][6] == "其他" and body[7][11] == "未判定" and body[7][12] == ""
    assert body[8][5] == "待复核" and body[8][6] == "" and body[8][15] == ""
    assert body[9][5] == "已驳回" and body[9][6] == "" and body[9][11] == "混合" and body[9][15] == ""


@pytest.mark.parametrize("bad_note", ["=1+1", "+1+1", "-1+1", "@SUM(A1:A2)"])
def test_c10_formula_prefix_cells_neutralised_in_every_text_column(bad_note):
    task = {
        "task_id": "T20261218-153012-a1b2c3",
        "images": {"template": {"filename": "=t.png"}, "test": {"filename": "+x.png"}},
        "candidates": [{
            "id": "C0001", "source": "manual", "round": None, "active": True,
            "bbox": {"x1": 0, "y1": 0, "x2": 5, "y2": 5}, "polarity": "unknown", "score": None,
            "area_px": None, "mean_abs_diff": None, "peak_abs_diff": None, "elongation": None, "fill_ratio": None,
            "flags": [], "review": {"status": "confirmed", "defect_type": "open", "note": bad_note, "reviewer": bad_note,
                                     "reviewed_at": "@time"},
            "created_at": "x", "updated_at": "x",
        }],
    }
    rows = _parse(build_csv(task))
    row = rows[1]
    assert row[1] == "'=t.png" and row[2] == "'+x.png"
    assert row[13] == "'" + bad_note and row[14] == "'" + bad_note and row[15] == "'@time"
    assert len(row) == 16


@pytest.mark.parametrize("mode", ["no_candidate", "registration_failed", "error"])
def test_c10_export_allowed_for_non_ok_statuses_with_header_only(client, fake_detector, make_upload, mode):
    if mode == "no_candidate":
        fake_detector.status = "no_candidate"
    elif mode == "registration_failed":
        fake_detector.status = "registration_failed"
        fake_detector.reason_code = "LOW_SCORE"
    else:
        fake_detector.raise_detection = True
    task = make_upload(client, make_png(seed=311), make_png(seed=312)).json()
    assert task["status"] == mode
    r = client.get(f"/api/tasks/{task['task_id']}/export.csv")
    assert r.status_code == 200
    rows = _parse(r.content)
    assert rows == [EXPECTED_HEADERS]
    # revision 不因导出变化，事件仍记录。
    assert client.get(f"/api/tasks/{task['task_id']}").json()["revision"] == 1
    events = client.app.state.settings.data_dir / "tasks" / task["task_id"] / "events.jsonl"
    last = json.loads(events.read_text(encoding="utf-8").splitlines()[-1])
    assert last["type"] == "exported" and last["revision"] == 1 and last["data"]["rows"] == 0
