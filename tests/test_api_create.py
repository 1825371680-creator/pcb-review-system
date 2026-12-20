"""创建、持久化、图像端点与样例接口测试（任务书 C：C1–C4、C11、C13）。"""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from conftest import ControlledFakeDetector, make_png
from pcbapp.api import create_app
from pcbapp.tasks import Settings
from pcbapp import storage as storage_module


TOP_KEYS = {
    "schema_version", "task_id", "name", "created_at", "updated_at", "revision", "status",
    "status_detail", "images", "registration", "detection", "next_candidate_seq",
    "candidates", "calibration", "counts",
}
CANDIDATE_KEYS = {
    "id", "source", "round", "active", "bbox", "polarity", "score", "area_px",
    "mean_abs_diff", "peak_abs_diff", "elongation", "fill_ratio", "flags", "review",
    "created_at", "updated_at",
}
REVIEW_KEYS = {"status", "defect_type", "note", "reviewer", "reviewed_at"}
IMAGE_KEYS = {"template", "test", "aligned_test_url", "diff_missing_url", "diff_extra_url"}
ORIGINAL_IMAGE_KEYS = {"filename", "width", "height", "sha256", "url"}


def _task_dirs(client) -> list[Path]:
    tasks = client.app.state.settings.data_dir / "tasks"
    if not tasks.is_dir():
        return []
    return [p for p in tasks.iterdir() if p.is_dir()]


def _create(client, make_upload, *, name="测试任务", seed_t=1, seed_x=2):
    return make_upload(
        client, make_png(seed=seed_t), make_png(seed=seed_x),
        template_name="模板.PNG", test_name="待检.PNG", name=name,
    )


def test_c1_upload_create_ok_shape_and_defaults(client, make_upload, tmp_path):
    png_t, png_x = make_png(seed=11), make_png(seed=12)
    resp = make_upload(client, png_t, png_x, template_name="C:\\fakepath\\板卡_模板.PNG",
                       test_name="板卡_待检.PNG", name=None)
    assert resp.status_code == 201, resp.text
    task = resp.json()
    assert set(task) == TOP_KEYS
    assert task["schema_version"] == "1.0"
    assert task["status"] == "ok" and task["status_detail"] == {"reason_code": None, "message": ""}
    assert task["revision"] == 1
    # 缺省任务名取模板展示文件名去扩展名，不包含客户端路径。
    assert task["name"] == "板卡_模板"
    assert task["created_at"] == task["updated_at"]
    assert "+" in task["created_at"] or task["created_at"].endswith("Z")
    assert task["calibration"] == {"proposals": []}
    assert task["registration"]["method"] == "identity"
    assert task["registration"]["matrix"] == [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]]
    assert task["detection"]["round"] == 1
    assert len(task["detection"]["rounds"]) == 1
    rnd = task["detection"]["rounds"][0]
    assert set(rnd) == {"round", "config_hash", "params", "proposal_id", "changes", "finished_at", "status"}
    assert rnd["proposal_id"] is None and rnd["changes"] == {}
    assert task["detection"]["config_hash"] == rnd["config_hash"]
    assert task["images"]["template"]["filename"] == "板卡_模板.PNG"
    assert task["images"]["test"]["filename"] == "板卡_待检.PNG"
    assert set(task["images"]) == IMAGE_KEYS
    tid = task["task_id"]
    for which, raw in (("template", png_t), ("test", png_x)):
        info = task["images"][which]
        assert set(info) == ORIGINAL_IMAGE_KEYS
        assert info["width"] == 160 and info["height"] == 120  # shape=(H,W)，width=shape[1]
        assert info["sha256"] == hashlib.sha256(raw).hexdigest()
        assert info["url"] == f"/api/tasks/{tid}/images/{which}"
    for key in ("aligned_test_url", "diff_missing_url", "diff_extra_url"):
        assert task["images"][key] == f"/api/tasks/{tid}/images/{key.removesuffix('_url')}"
    assert task["next_candidate_seq"] == 1 + len(task["candidates"]) == 6
    assert len(task["candidates"]) == 5
    assert task["counts"] == {"active_total": 5, "pending": 5, "confirmed": 0,
                              "rejected": 0, "manual": 0, "inactive": 0}
    for idx, cand in enumerate(task["candidates"], 1):
        assert set(cand) == CANDIDATE_KEYS
        assert set(cand["review"]) == REVIEW_KEYS
        assert cand["id"] == f"C{idx:04d}"
        assert cand["source"] == "algorithm" and cand["round"] == 1 and cand["active"] is True
        assert cand["review"] == {"status": "pending", "defect_type": None, "note": "",
                                  "reviewer": "", "reviewed_at": None}
        assert isinstance(cand["bbox"]["x1"], int) and set(cand["bbox"]) == {"x1", "y1", "x2", "y2"}
        assert isinstance(cand["flags"], list)
        assert cand["created_at"] == task["created_at"] == cand["updated_at"]
    # counts 是实时计算字段，不应落盘。
    on_disk = json.loads((tmp_path / "data" / "tasks" / tid / "task.json").read_text(encoding="utf-8"))
    assert "counts" not in on_disk
    # 原图按系统扩展名小写入盘，用户文件名不参与路径。
    assert (tmp_path / "data" / "tasks" / tid / "original" / "template.png").is_file()
    assert (tmp_path / "data" / "tasks" / tid / "original" / "test.png").is_file()
    # sha256 与产物原样保存。
    assert (tmp_path / "data" / "tasks" / tid / "original" / "template.png").read_bytes() == png_t


def test_name_fallbacks_truncation_and_explicit_name(client, make_upload):
    # 显式名字去两端空白；空名回退未命名任务；超过 100 字符截断。
    p_t, p_x = make_png(seed=21), make_png(seed=22)
    r = make_upload(client, p_t, p_x, template_name="only.png", test_name="t.png", name="   ")
    assert r.status_code == 201 and r.json()["name"] == "未命名任务"
    r = make_upload(client, p_t, p_x, template_name="x.png", test_name="t.png", name="  " + "题" * 120)
    assert r.status_code == 201 and r.json()["name"] == ("题" * 120)[:100]
    r = make_upload(client, p_t, p_x, template_name="x.png", test_name="t.png", name="  自定义  ")
    assert r.status_code == 201 and r.json()["name"] == "自定义"
    # 直接调用服务层可区分“显式空串”与“未提供”：空串回退未命名任务。
    task = client.app.state.service.create_from_upload(p_t, "x.png", p_x, "t.png", "")
    assert task["name"] == "未命名任务"


def test_save_uploaded_task_as_builtin_sample(client, make_upload, tmp_path):
    template, test = make_png(seed=501), make_png(seed=502)
    created_task = make_upload(client, template, test, template_name="template.PNG",
                               test_name="board.png", name="保存测试样例")
    assert created_task.status_code == 201, created_task.text
    task = created_task.json()
    response = client.post(f"/api/tasks/{task['task_id']}/save-sample", json={
        "title": "用户样例", "category": "defect", "description": "新上传的图对",
    })
    assert response.status_code == 201, response.text
    sample = response.json()["sample"]
    assert sample["title"] == "用户样例"
    assert sample["category"] == "defect"
    assert client.get("/api/samples").json()["samples"] == [sample]

    samples_dir = tmp_path / "data" / "samples"
    assert (samples_dir / sample["sample_id"] / "template.png").read_bytes() == template
    assert (samples_dir / sample["sample_id"] / "test.png").read_bytes() == test
    created = client.post("/api/tasks/from-sample", json={"sample_id": sample["sample_id"]})
    assert created.status_code == 201, created.text
    assert created.json()["name"] == "用户样例"
    duplicate = client.post(f"/api/tasks/{created.json()['task_id']}/save-sample", json={
        "title": "重复样例", "category": "defect",
    })
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "SAMPLE_ALREADY_EXISTS"
    assert len(client.get("/api/samples").json()["samples"]) == 1
    deleted = client.delete(f"/api/samples/{sample['sample_id']}")
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["deleted"]["sample_id"] == sample["sample_id"]
    assert client.get("/api/samples").json()["samples"] == []
    assert not (samples_dir / sample["sample_id"]).exists()
    missing = client.delete(f"/api/samples/{sample['sample_id']}")
    assert missing.status_code == 404


def test_c2_get_task_and_all_images_bytes(client, make_upload):
    png_t, png_x = make_png(seed=31), make_png(seed=32)
    created = make_upload(client, png_t, png_x, name="图像测试").json()
    tid = created["task_id"]
    got = client.get(f"/api/tasks/{tid}")
    assert got.status_code == 200 and got.json() == created
    for which, raw in (("template", png_t), ("test", png_x)):
        r = client.get(f"/api/tasks/{tid}/images/{which}")
        assert r.status_code == 200 and r.content == raw
        assert r.headers["content-type"] == "image/png"
        assert r.headers["cache-control"] == "no-store"
    for kind in ("aligned_test", "diff_missing", "diff_extra"):
        r = client.get(f"/api/tasks/{tid}/images/{kind}")
        assert r.status_code == 200 and r.headers["content-type"] == "image/png"
        assert r.headers["cache-control"] == "no-store"
        arr = cv2.imdecode(np.frombuffer(r.content, dtype=np.uint8), cv2.IMREAD_UNCHANGED)
        assert arr is not None and arr.shape == (120, 160) and arr.dtype == np.uint8
        if kind == "aligned_test":
            expected = cv2.imdecode(np.frombuffer(png_x, dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
            assert np.array_equal(arr, expected)
        else:
            assert set(np.unique(arr).tolist()) <= {0, 255}
            assert np.any(arr == 255)
    # 未知 kind、路径穿越 kind 均 404 IMAGE_NOT_FOUND。
    for kind in ("bogus", "exports"):
        r = client.get(f"/api/tasks/{tid}/images/{kind}")
        assert r.status_code == 404 and r.json()["error"]["code"] == "IMAGE_NOT_FOUND"
    # 编码斜杠不会进入 kind 白名单，也不会读取任意文件；结构化 404。
    r = client.get(f"/api/tasks/{tid}/images/..%2Ftask.json")
    assert r.status_code == 404 and r.json()["error"]["code"] in {"NOT_FOUND", "IMAGE_NOT_FOUND"}


@pytest.mark.parametrize(
    "template_bytes,test_bytes,template_name,test_name,status,code,field",
    [
        (None, "VALID", "template.png", "test.png", 400, "FILE_MISSING", "template"),
        ("VALID", None, "template.png", "test.png", 400, "FILE_MISSING", "test"),
        ("VALID", "VALID", "template.png", "test.gif", 400, "UNSUPPORTED_FORMAT", "test"),
        ("bad.txt", "VALID", "template.txt", "test.png", 400, "UNSUPPORTED_FORMAT", "template"),
        (b"", "VALID", "template.png", "test.png", 400, "IMAGE_DECODE_FAILED", "template"),
        (b"VALID", b"", "template.png", "test.png", 400, "IMAGE_DECODE_FAILED", "test"),
        (b"not really a png", "VALID", "template.png", "test.png", 400, "IMAGE_DECODE_FAILED", "template"),
        ("VALID", b"this is text renamed as PNG", "template.png", "test.png", 400, "IMAGE_DECODE_FAILED", "test"),
    ],
)
def test_c3_upload_validation_errors_leave_no_task_dirs(
    client, make_upload, template_bytes, test_bytes, template_name, test_name, status, code, field,
):
    valid_t, valid_x = make_png(seed=41), make_png(seed=42)
    tb = valid_t if template_bytes == "VALID" else template_bytes
    xb = valid_x if test_bytes == "VALID" else test_bytes
    before = set(_task_dirs(client))
    r = make_upload(client, tb, xb, template_name=template_name, test_name=test_name)
    assert r.status_code == status, r.text
    body = r.json()
    assert set(body) == {"error"} and set(body["error"]) == {"code", "message", "details"}
    assert body["error"]["code"] == code
    assert body["error"]["details"].get("field") == field
    assert set(_task_dirs(client)) == before
    tasks_dir = client.app.state.settings.data_dir / "tasks"
    if tasks_dir.is_dir():
        assert not list(tasks_dir.glob(".staging-*"))


def test_c3_missing_multipart_fields(client, make_upload):
    for kwargs, field in (
        (dict(template_bytes=None, test_bytes=make_png(seed=43)), "template"),
        (dict(template_bytes=make_png(seed=44), test_bytes=None), "test"),
    ):
        r = make_upload(client, **kwargs)
        assert r.status_code == 400
        assert r.json()["error"]["code"] == "FILE_MISSING" and r.json()["error"]["details"]["field"] == field
    r = client.post("/api/tasks")
    assert r.status_code == 400 and r.json()["error"]["code"] == "FILE_MISSING"
    assert r.json()["error"]["details"]["field"] == "template"


def test_c3_size_mismatch_details(client, make_upload):
    r = make_upload(client, make_png(width=160, height=120, seed=45),
                    make_png(width=140, height=100, seed=46))
    assert r.status_code == 400
    err = r.json()["error"]
    assert err["code"] == "SIZE_MISMATCH"
    assert err["details"] == {"template": {"width": 160, "height": 120},
                              "test": {"width": 140, "height": 100}}
    assert "160×120" in err["message"] and "140×100" in err["message"]
    assert _task_dirs(client) == []


def test_c3_too_small_and_too_large_pixels_with_fake_limits(client, make_upload, fake_detector):
    r = make_upload(client, make_png(width=20, height=100, seed=47), make_png(seed=48))
    assert r.status_code == 400 and r.json()["error"]["code"] == "IMAGE_TOO_SMALL"
    assert r.json()["error"]["details"]["field"] == "template"
    # 用更小像素上限构造新的服务实例。
    fake_detector.config.limits["max_image_pixels"] = 1000
    app2 = create_app(Settings(data_dir=client.app.state.settings.data_dir / "alt",
                               config_path=Path("unused.toml"), web_dir=Path("unused-web")), fake_detector)
    with TestClient(app2) as c2:
        r = c2.post("/api/tasks", files={
            "template": ("t.png", make_png(seed=49), "image/png"),
            "test": ("x.png", make_png(seed=50), "image/png"),
        })
        assert r.status_code == 400
        assert r.json()["error"]["code"] == "IMAGE_TOO_LARGE"
        assert r.json()["error"]["details"]["field"] == "template"
        assert _task_dirs(c2) == []
    assert _task_dirs(client) == []


def test_c3_file_too_large_413_and_no_residue(tmp_path, fake_detector, make_upload):
    # max_upload_mb=1e-6 → 上限约 1.05 字节；任何正常 PNG 都超限。
    app = create_app(Settings(data_dir=tmp_path / "limited-data", config_path=tmp_path / "cfg.toml",
                              web_dir=tmp_path / "missing-web", max_upload_mb=0.000001), fake_detector)
    with TestClient(app) as c:
        r = make_upload(c, make_png(seed=51), make_png(seed=52))
        assert r.status_code == 413
        assert r.json()["error"]["code"] == "FILE_TOO_LARGE"
        assert r.json()["error"]["details"]["field"] == "template"
        r = make_upload(c, make_png(seed=53), make_png(seed=54), template_name="t.png")
        assert r.status_code == 413 and r.json()["error"]["details"]["field"] == "template"
        assert _task_dirs(c) == []
    # 只让 test 超限：上限略大于合法模板 PNG、远小于待检文件。
    import os
    small = make_png(seed=55)
    limit_mb = (len(small) + 32) / (1024 * 1024)
    app2 = create_app(Settings(data_dir=tmp_path / "limited-data-2", config_path=tmp_path / "cfg.toml",
                               web_dir=tmp_path / "missing-web", max_upload_mb=limit_mb), fake_detector)
    with TestClient(app2) as c:
        big = b"\x89PNG\r\n\x1a\n" + os.urandom(5000)
        r = make_upload(c, small, big)
        assert r.status_code == 413, r.text
        assert r.json()["error"]["code"] == "FILE_TOO_LARGE"
        assert r.json()["error"]["details"]["field"] == "test"
        assert _task_dirs(c) == []


@pytest.mark.parametrize(
    "reason,keywords",
    [
        ("LOW_SCORE", "配准分数低于阈值"),
        ("LOW_OVERLAP", "有效重叠区域不足"),
        ("LOW_SHIFT_OVERFLOW", "过大的整体偏移"),
        ("TOO_MANY_CANDIDATES", "差异区域数量异常过多"),
        (None, "差异区域数量异常过多"),
    ],
)
def test_c4_registration_failed_persists_without_artifacts(client, fake_detector, make_upload, reason, keywords):
    fake_detector.status = "registration_failed"
    fake_detector.reason_code = reason
    r = make_upload(client, make_png(seed=61), make_png(seed=62), name="配准失败")
    assert r.status_code == 201, r.text
    task = r.json()
    assert task["status"] == "registration_failed"
    assert task["status_detail"]["reason_code"] == reason
    assert keywords in task["status_detail"]["message"]
    assert task["candidates"] == [] and task["next_candidate_seq"] == 1
    assert task["counts"] == {"active_total": 0, "pending": 0, "confirmed": 0,
                              "rejected": 0, "manual": 0, "inactive": 0}
    assert task["registration"] is not None
    for key in ("aligned_test_url", "diff_missing_url", "diff_extra_url"):
        assert task["images"][key] is None
    tid = task["task_id"]
    assert client.get(f"/api/tasks/{tid}").status_code == 200
    for kind in ("aligned_test", "diff_missing", "diff_extra"):
        rr = client.get(f"/api/tasks/{tid}/images/{kind}")
        assert rr.status_code == 404 and rr.json()["error"]["code"] == "IMAGE_NOT_FOUND"
    for kind in ("template", "test"):
        assert client.get(f"/api/tasks/{tid}/images/{kind}").status_code == 200
    task_dir = client.app.state.settings.data_dir / "tasks" / tid
    assert not any((task_dir / "artifacts").iterdir())
    assert task["detection"]["rounds"][0]["status"] == "registration_failed"


def test_c4_no_candidate_has_artifacts_and_message(client, fake_detector, make_upload):
    fake_detector.status = "no_candidate"
    r = make_upload(client, make_png(seed=63), make_png(seed=63))
    assert r.status_code == 201
    task = r.json()
    assert task["status"] == "no_candidate"
    assert task["status_detail"] == {"reason_code": None, "message": ""}
    assert task["candidates"] == [] and task["next_candidate_seq"] == 1
    assert task["counts"]["active_total"] == 0
    for key in ("aligned_test_url", "diff_missing_url", "diff_extra_url"):
        assert task["images"][key] is not None
    tid = task["task_id"]
    for kind in ("aligned_test", "diff_missing", "diff_extra"):
        rr = client.get(f"/api/tasks/{tid}/images/{kind}")
        assert rr.status_code == 200 and rr.headers["content-type"] == "image/png"
    # 零候选的掩膜全 0。
    dm = cv2.imdecode(np.frombuffer(client.get(f"/api/tasks/{tid}/images/diff_missing").content, np.uint8), cv2.IMREAD_UNCHANGED)
    assert dm.shape == (120, 160) and not np.any(dm)


def test_c4_detection_exception_saved_as_error_without_leaking_stack(client, fake_detector, make_upload, caplog):
    fake_detector.raise_detection = True
    with caplog.at_level("ERROR"):
        r = make_upload(client, make_png(seed=64), make_png(seed=65), name="异常任务")
    assert r.status_code == 201, r.text
    text = r.text
    assert "secret" not in text and "Traceback" not in text and "simulated detector crash" not in text
    task = r.json()
    assert task["status"] == "error"
    # 架构书 6.5 第 3 条明确使用短文案；任务书 C 表格的扩写不作为错误契约。
    assert task["status_detail"] == {"reason_code": "DETECTION_ERROR", "message": "检测过程发生内部错误"}
    assert task["registration"] is None and task["candidates"] == []
    assert task["next_candidate_seq"] == 1 and task["counts"]["active_total"] == 0
    for key in ("aligned_test_url", "diff_missing_url", "diff_extra_url"):
        assert task["images"][key] is None
    det = task["detection"]
    assert det["round"] == 1 and det["config_hash"] == "" and det["params"] == {} and det["timing_ms"] == {}
    assert det["warnings"] == [] and len(det["rounds"]) == 1
    assert det["rounds"][0]["status"] == "error" and det["rounds"][0]["round"] == 1
    assert det["rounds"][0]["config_hash"] == "" and det["rounds"][0]["params"] == {}
    assert det["rounds"][0]["proposal_id"] is None and det["rounds"][0]["changes"] == {}
    tid = task["task_id"]
    assert client.get(f"/api/tasks/{tid}").status_code == 200
    assert client.get(f"/api/tasks/{tid}/images/aligned_test").status_code == 404
    task_dir = client.app.state.settings.data_dir / "tasks" / tid
    assert not any((task_dir / "artifacts").iterdir())
    assert (task_dir / "original" / "template.png").is_file()
    # 异常堆栈只进服务端日志。
    assert any("simulated detector crash" in rec.getMessage() or "simulated detector crash" in str(rec.exc_info)
               for rec in caplog.records if rec.levelno >= 40)


def test_config_failure_returns_500_internal_and_cleans_task_dir(client, fake_detector, make_upload):
    fake_detector.fail_config = True
    r = make_upload(client, make_png(seed=66), make_png(seed=67))
    assert r.status_code == 500
    err = r.json()["error"]
    assert err["code"] == "INTERNAL_ERROR" and err["message"] == "服务器内部错误"
    assert "unreadable" not in r.text and "fake.toml" not in r.text
    assert _task_dirs(client) == []


def test_c11_samples_listing_and_creation(client, tmp_path, make_upload, caplog):
    samples = tmp_path / "data" / "samples"
    # 无 index.json → 空列表，from-sample → 404。
    assert client.get("/api/samples").json() == {"samples": []}
    r = client.post("/api/tasks/from-sample", json={"sample_id": "s01"})
    assert r.status_code == 404 and r.json()["error"]["code"] == "SAMPLE_NOT_FOUND"
    (samples / "s01").mkdir(parents=True)
    png_t, png_x = make_png(seed=71), make_png(seed=72)
    # 故意用不同大小写扩展名验证保存为小写、展示原样。
    (samples / "s01" / "模板.JPG").write_bytes(png_t)
    (samples / "s01" / "test.PNG").write_bytes(png_x)
    index = {
        "schema_version": "1.0",
        "samples": [{
            "sample_id": "s01", "title": "样例-01 断路", "category": "defect",
            "description": "一段缺铜", "attribution": "合成",
            "template": "s01/模板.JPG", "test": "s01/test.PNG",
            "expected_status": "ok", "expected_reason": None,
        }],
    }
    (samples / "index.json").write_text(json.dumps(index, ensure_ascii=False), encoding="utf-8")
    r = client.get("/api/samples")
    assert r.status_code == 200
    items = r.json()["samples"]
    assert items == [{"sample_id": "s01", "title": "样例-01 断路", "category": "defect",
                      "description": "一段缺铜", "attribution": "合成"}]
    assert "template" not in items[0] and "test" not in items[0] and "s01/" not in r.text
    r = client.post("/api/tasks/from-sample", json={"sample_id": "s01"})
    assert r.status_code == 201, r.text
    task = r.json()
    assert task["status"] == "ok" and task["name"] == "样例-01 断路"
    assert task["images"]["template"]["filename"] == "模板.JPG"
    assert task["images"]["test"]["filename"] == "test.PNG"
    assert task["images"]["template"]["sha256"] == hashlib.sha256(png_t).hexdigest()
    assert task["images"]["test"]["sha256"] == hashlib.sha256(png_x).hexdigest()
    tid = task["task_id"]
    assert client.get(f"/api/tasks/{tid}/images/template").content == png_t
    assert client.get(f"/api/tasks/{tid}/images/test").content == png_x
    task_dir = tmp_path / "data" / "tasks" / tid
    assert (task_dir / "original" / "template.jpg").is_file()
    assert (task_dir / "original" / "test.png").is_file()
    r = client.post("/api/tasks/from-sample", json={"sample_id": "nope"})
    assert r.status_code == 404 and r.json()["error"]["code"] == "SAMPLE_NOT_FOUND"
    assert client.get("/api/tasks").json()["tasks"][0]["task_id"] == tid


def test_c11_sample_index_path_escape_rejected(client, tmp_path):
    samples = tmp_path / "data" / "samples"
    samples.mkdir(parents=True)
    outside = tmp_path / "outside.png"
    outside.write_bytes(make_png(seed=73))
    index = {"samples": [{"sample_id": "evil", "title": "x", "category": "defect", "description": "", "attribution": "",
                           "template": "../../outside.png", "test": "ok.png"}]}
    (samples / "index.json").write_text(json.dumps(index), encoding="utf-8")
    r = client.post("/api/tasks/from-sample", json={"sample_id": "evil"})
    assert r.status_code == 404 and r.json()["error"]["code"] == "SAMPLE_NOT_FOUND"
    # 损坏的 index 不影响列表存活。
    (samples / "index.json").write_text("{broken", encoding="utf-8")
    assert client.get("/api/samples").status_code == 200 and client.get("/api/samples").json() == {"samples": []}


def test_c13_restart_recovery_and_revision_continuation(tmp_path, make_upload):
    detector = ControlledFakeDetector()
    settings = Settings(data_dir=tmp_path / "data", config_path=tmp_path / "fake.toml", web_dir=tmp_path / "no-web")
    app1 = create_app(settings=settings, detector=detector)
    with TestClient(app1) as c1:
        task = make_upload(c1, make_png(seed=81), make_png(seed=82), name="持久化").json()
        tid = task["task_id"]
        p = c1.patch(f"/api/tasks/{tid}/candidates/C0001",
                     json={"expected_revision": 1, "review": {"status": "confirmed", "defect_type": "open", "note": "重启前"}})
        assert p.status_code == 200 and p.json()["revision"] == 2
        before = c1.get(f"/api/tasks/{tid}").json()
    # 全新应用实例、相同 data_dir：计数实时重算，旧内容一致。
    app2 = create_app(settings=settings, detector=ControlledFakeDetector())
    with TestClient(app2) as c2:
        restored = c2.get(f"/api/tasks/{tid}")
        assert restored.status_code == 200 and restored.json() == before
        assert restored.json()["revision"] == 2 and restored.json()["counts"]["confirmed"] == 1
        p = c2.patch(f"/api/tasks/{tid}/candidates/C0002",
                     json={"expected_revision": 2, "review": {"status": "confirmed", "defect_type": "short"}})
        assert p.status_code == 200 and p.json()["revision"] == 3
        assert c2.get("/api/tasks").json()["tasks"][0]["task_id"] == tid


def test_c14_atomic_write_dumps_failure_keeps_old_task(client, monkeypatch, tmp_path):
    task = client.post("/api/tasks", files={
        "template": ("t.png", make_png(seed=91), "image/png"),
        "test": ("x.png", make_png(seed=92), "image/png"),
    }).json()
    tid = task["task_id"]
    store = client.app.state.service.store
    path = tmp_path / "data" / "tasks" / tid / "task.json"
    old_bytes = path.read_bytes()
    old_task = json.loads(old_bytes)

    def boom(*args, **kwargs):
        raise RuntimeError("injected serialization failure")

    monkeypatch.setattr(storage_module.json, "dumps", boom)
    with pytest.raises(RuntimeError, match="injected"):
        store.write_task(tid, {"revision": 999, "broken": object()})
    assert path.read_bytes() == old_bytes
    assert json.loads(path.read_text(encoding="utf-8")) == old_task
    assert not (path.parent / "task.json.tmp").exists()


def test_c14_atomic_write_replace_failure_keeps_old_task(client, monkeypatch, tmp_path):
    task = client.post("/api/tasks", files={
        "template": ("t.png", make_png(seed=93), "image/png"),
        "test": ("x.png", make_png(seed=94), "image/png"),
    }).json()
    tid = task["task_id"]
    store = client.app.state.service.store
    path = tmp_path / "data" / "tasks" / tid / "task.json"
    old_bytes = path.read_bytes()
    real_replace = storage_module.os.replace

    def fail_for_task(src, dst):
        if Path(dst) == path:
            raise OSError("injected replace failure")
        return real_replace(src, dst)

    monkeypatch.setattr(storage_module.os, "replace", fail_for_task)
    with pytest.raises(OSError, match="injected"):
        store.write_task(tid, {"revision": 999})
    monkeypatch.setattr(storage_module.os, "replace", real_replace)
    assert path.read_bytes() == old_bytes
    assert not (path.parent / "task.json.tmp").exists()
    # 旧 task 仍可被接口正常读取。
    assert client.get(f"/api/tasks/{tid}").status_code == 200


def test_task_store_path_safety_and_listing(tmp_path):
    from pcbapp.errors import TaskNotFound
    from pcbapp.storage import TaskStore
    store = TaskStore(tmp_path / "data")
    for bad in ("../../etc", "T20260101-000000-zzzzzz", "T20260101-000000-abcdef/..", "T20260101-000000-ABCDEF",
                "T20260101-000000-abcdef\n", ""):
        with pytest.raises(TaskNotFound):
            store.task_dir(bad)
        assert store.exists(bad) is False
    assert store.list_task_ids() == []
    assert store.exists("T20260101-000000-abcdef") is False
    with pytest.raises(TaskNotFound):
        store.read_task("T20260101-000000-abcdef")
    with pytest.raises(ValueError):
        store.artifact_path("T20260101-000000-abcdef", "../task.json")
    with pytest.raises(ValueError):
        store.original_path("T20260101-000000-abcdef", "evil")


def test_list_tasks_sorted_limited_and_skips_corrupt(client, make_upload, tmp_path, monkeypatch):
    ids = []
    # 时间戳来自真实时钟；用服务层时钟更可靠，这里通过连续创建 + 手改 created_at 验证排序。
    for i in range(3):
        r = make_upload(client, make_png(seed=100 + i), make_png(seed=110 + i), name=f"T{i}")
        assert r.status_code == 201
        ids.append(r.json()["task_id"])
    tasks_dir = tmp_path / "data" / "tasks"
    for i, tid in enumerate(ids):
        path = tasks_dir / tid / "task.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["created_at"] = f"2026-12-1{i + 1}T10:00:00+08:00"
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    # 注入损坏目录，不得让整个列表 500。
    corrupt = tasks_dir / "T20261230-000000-abcdef"
    corrupt.mkdir()
    (corrupt / "task.json").write_text("{not valid json", encoding="utf-8")
    outside = tasks_dir / ".staging-deadbeef"
    outside.mkdir()
    r = client.get("/api/tasks")
    assert r.status_code == 200
    rows = r.json()["tasks"]
    assert [row["task_id"] for row in rows] == list(reversed(ids))
    assert set(rows[0]) == {"task_id", "name", "status", "created_at", "updated_at", "counts"}
    r = client.get("/api/tasks?limit=2")
    assert [row["task_id"] for row in r.json()["tasks"]] == list(reversed(ids))[:2]
    for bad in ("0", "-1", "abc"):
        rr = client.get(f"/api/tasks?limit={bad}")
        assert rr.status_code == 422 and rr.json()["error"]["code"] == "INVALID_REQUEST"
