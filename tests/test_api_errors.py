"""统一错误体、路由/静态资源、路径安全与并发锁测试（C12、C15 及通用健壮性）。"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from conftest import ControlledFakeDetector, make_png
from pcbapp.api import create_app
from pcbapp.tasks import Settings
from pcbapp import tasks as tasks_module


def _new_task(client, make_upload, name="错误测试"):
    r = make_upload(client, make_png(seed=401), make_png(seed=402), name=name)
    assert r.status_code == 201, r.text
    return r.json()


def _assert_error(resp, status, code):
    assert resp.status_code == status, (resp.status_code, resp.text)
    body = resp.json()
    assert set(body) == {"error"} and set(body["error"]) == {"code", "message", "details"}
    assert body["error"]["code"] == code
    assert isinstance(body["error"]["message"], str) and body["error"]["message"]
    assert isinstance(body["error"]["details"], dict)
    # 统一错误体不泄露堆栈或服务器绝对路径。
    text = resp.text
    for forbidden in ("Traceback (most recent call last)", "site-packages", "C:\\\\Users", ".venv"):
        assert forbidden not in text
    return body["error"]


def test_c12_invalid_and_nonexistent_task_ids_are_structured_404(client, make_upload):
    task = _new_task(client, make_upload)
    valid_missing = "T20260101-000000-abcdef"
    bad_ids = [valid_missing, "T20260101-000000-zzzzzz", "not-a-task", "T20260101-000000-ABCDEF"]
    for bad in bad_ids:
        r = client.get(f"/api/tasks/{bad}")
        assert r.status_code == 404 and r.json()["error"]["code"] == "TASK_NOT_FOUND"
        assert client.get(f"/api/tasks/{bad}/images/template").status_code == 404
        assert client.get(f"/api/tasks/{bad}/images/template").json()["error"]["code"] == "TASK_NOT_FOUND"
        assert client.get(f"/api/tasks/{bad}/export.csv").json()["error"]["code"] == "TASK_NOT_FOUND"
        body = {"expected_revision": 1, "review": {"status": "rejected"}}
        assert client.patch(f"/api/tasks/{bad}/candidates/C0001", json=body).json()["error"]["code"] == "TASK_NOT_FOUND"
        body = {"expected_revision": 1, "bbox": {"x1": 0, "y1": 0, "x2": 4, "y2": 4}, "defect_type": "open"}
        assert client.post(f"/api/tasks/{bad}/candidates", json=body).json()["error"]["code"] == "TASK_NOT_FOUND"
        assert client.delete(f"/api/tasks/{bad}/candidates/C0001").json()["error"]["code"] == "TASK_NOT_FOUND"
        assert client.post(f"/api/tasks/{bad}/calibration/propose", json={"expected_revision": 1}).json()["error"]["code"] == "TASK_NOT_FOUND"
        assert client.post(f"/api/tasks/{bad}/rescreen", json={"expected_revision": 1, "proposal_id": "P-1"}).json()["error"]["code"] == "TASK_NOT_FOUND"
    # 尝试穿越到上级目录：无论 httpx 是否规范化 URL，都不会返回文件内容；命中 API 时为 TASK_NOT_FOUND。
    for path in (f"/api/tasks/../../etc/passwd", f"/api/tasks/{valid_missing}/images/../../task.json"):
        r = client.get(path)
        assert r.status_code == 404
        assert r.json()["error"]["code"] in {"TASK_NOT_FOUND", "NOT_FOUND"}
        assert "root:" not in r.text and '"revision"' not in r.text
    # 已有任务不受影响，ID 没有落盘为非法路径。
    assert client.get(f"/api/tasks/{task['task_id']}").status_code == 200
    tasks_dir = client.app.state.settings.data_dir / "tasks"
    assert [p.name for p in tasks_dir.iterdir() if p.is_dir()] == [task["task_id"]]


def test_c12_invalid_candidate_id_never_reads_arbitrary_file(client, make_upload):
    task = _new_task(client, make_upload)
    tid = task["task_id"]
    before = client.get(f"/api/tasks/{tid}").json()
    for cid in ("C9999", "c0001", "C1"):
        r = client.patch(f"/api/tasks/{tid}/candidates/{cid}", json={"expected_revision": 1, "review": {"note": "x"}})
        assert r.status_code == 404 and r.json()["error"]["code"] == "CANDIDATE_NOT_FOUND"
    # 含斜杠/点段的 ID 只会在内存中做字符串比较；客户端可能先规范化 URL，但不可能访问到任意文件。
    r = client.patch(f"/api/tasks/{tid}/candidates/..%2F..%2Ftask.json", json={"expected_revision": 1, "review": {"note": "x"}})
    assert r.status_code in {404, 405} and "root:" not in r.text
    assert client.get(f"/api/tasks/{tid}").json() == before


def test_unified_http_404_405_json(client):
    r = client.get("/api/does-not-exist")
    err = _assert_error(r, 404, "NOT_FOUND")
    assert r.headers["content-type"].startswith("application/json")
    r = client.post("/api/health")
    err = _assert_error(r, 405, "METHOD_NOT_ALLOWED")
    assert "GET" in r.headers.get("allow", "")
    for method, path in (("put", "/api/tasks"), ("delete", "/api/samples"), ("post", "/api/tasks/T20260101-000000-abcdef/export.csv")):
        r = getattr(client, method)(path)
        _assert_error(r, 405, "METHOD_NOT_ALLOWED")
    # API 未知路径不能落入静态首页；未构建 web 时根路径 503 JSON。
    r = client.get("/")
    err = _assert_error(r, 503, "WEB_NOT_BUILT")
    assert "text/html" not in r.headers["content-type"]


def test_c15_static_web_served_last_and_api_unknown_stays_json(tmp_path, fake_detector, make_upload):
    web = tmp_path / "web"
    (web / "js").mkdir(parents=True)
    (web / "index.html").write_text("<!doctype html><html><body><h1>PCB 复核界面</h1></body></html>", encoding="utf-8")
    (web / "js" / "app.js").write_text("export const answer = 42;\n", encoding="utf-8")
    app = create_app(Settings(data_dir=tmp_path / "data", config_path=tmp_path / "fake.toml", web_dir=web), fake_detector)
    with TestClient(app) as c:
        r = c.get("/")
        assert r.status_code == 200 and "PCB 复核界面" in r.text and "text/html" in r.headers["content-type"]
        r = c.get("/js/app.js")
        assert r.status_code == 200 and "export const answer" in r.text
        r = c.get("/?task=T20260101-000000-abcdef")
        assert r.status_code == 200 and "PCB 复核界面" in r.text
        # /api/* 的未知路径必须是 JSON NOT_FOUND，而不是 SPA 的 index.html。
        for path in ("/api/unknown", "/api/tasks/T20260101-000000-abcdef/unknown", "/api/"):
            r = c.get(path)
            err = _assert_error(r, 404, "NOT_FOUND")
        r = c.get("/api/health")
        assert r.status_code == 200 and r.json()["status"] == "ok"
        r = c.post("/api/tasks", files={
            "template": ("t.png", make_png(seed=411), "image/png"),
            "test": ("x.png", make_png(seed=412), "image/png"),
        })
        assert r.status_code == 201 and r.json()["status"] == "ok"
        created_tid = r.json()["task_id"]
        # 不存在的普通页面由静态层抛出 404，经同一处理器转为 JSON。
        r = c.get("/definitely-not-found-page")
        assert r.status_code == 404 and r.json()["error"]["code"] == "NOT_FOUND"
        # 已注册的 /api 路由优先于静态挂载。
        listing = c.get("/api/tasks").json()["tasks"]
        assert len(listing) == 1 and listing[0]["task_id"] == created_tid
        assert "PCB 复核界面" not in c.get("/api/tasks").text


def test_422_invalid_request_is_uniform_and_json_serializable(client, make_upload):
    task = _new_task(client, make_upload)
    tid = task["task_id"]
    requests = [
        ("post", "/api/tasks/from-sample", {"json": {}}),
        ("post", "/api/tasks/from-sample", {"json": {"sample_id": 123}}),
        ("post", "/api/tasks/from-sample", {"json": []}),
        ("post", "/api/tasks/from-sample", {"content": b"{bad", "headers": {"Content-Type": "application/json"}}),
        ("post", f"/api/tasks/{tid}/calibration/propose", {"json": {"expected_revision": "abc"}}),
        ("post", f"/api/tasks/{tid}/rescreen", {"json": {"expected_revision": 1}}),
        ("get", "/api/tasks?limit=abc", {}),
        ("get", "/api/tasks?limit=0", {}),
    ]
    for method, path, kwargs in requests:
        r = getattr(client, method)(path, **kwargs)
        err = _assert_error(r, 422, "INVALID_REQUEST")
        errors = err["details"]["errors"]
        assert isinstance(errors, list) and errors
        for item in errors:
            assert set(item) == {"field", "message", "type"}
            assert isinstance(item["field"], str) and isinstance(item["message"], str)
    # multipart 结构错误亦为 422。
    r = client.post(f"/api/tasks/{tid}/candidates", content=b"not json", headers={"Content-Type": "application/json"})
    _assert_error(r, 422, "INVALID_REQUEST")
    # 请求体字段过多但类型合法不强制 422（额外字段忽略）；关键字段缺失一定 422。
    r = client.post(f"/api/tasks/{tid}/rescreen", json={"expected_revision": 1, "proposal_id": "P-1", "extra": True})
    assert r.status_code == 409 and r.json()["error"]["code"] == "CALIBRATION_INVALID"


def test_health_reports_hash_and_survives_config_failure(client, fake_detector):
    r = client.get("/api/health")
    assert r.status_code == 200
    body = r.json()
    assert set(body) == {"status", "version", "config_hash"}
    assert body["status"] == "ok" and body["version"] == "1.0.0"
    assert body["config_hash"] == fake_detector.config_hash(fake_detector.config) and len(body["config_hash"]) == 16
    fake_detector.fail_config = True
    r = client.get("/api/health")
    assert r.status_code == 200 and r.json() == {"status": "ok", "version": "1.0.0", "config_hash": ""}
    # 配置读取失败不影响 samples 等只读接口。
    assert client.get("/api/samples").status_code == 200


def test_task_busy_after_lock_timeout_then_recovers(client, make_upload, monkeypatch):
    assert tasks_module.LOCK_TIMEOUT_SECONDS == 5.0
    monkeypatch.setattr(tasks_module, "LOCK_TIMEOUT_SECONDS", 0.08)
    task = _new_task(client, make_upload)
    tid = task["task_id"]
    service = client.app.state.service
    lock = service._task_lock(tid)
    assert lock.acquire(timeout=1)
    try:
        started = time.perf_counter()
        r = client.patch(f"/api/tasks/{tid}/candidates/C0001", json={"expected_revision": 1, "review": {"status": "rejected"}})
        elapsed = time.perf_counter() - started
        _assert_error(r, 409, "TASK_BUSY")
        assert elapsed >= 0.06
        # 写请求超时不能修改任务。
        assert client.get(f"/api/tasks/{tid}").json()["revision"] == 1
        # 读操作不加锁，超时期间仍可读取。
        assert client.get(f"/api/tasks/{tid}").status_code == 200
    finally:
        lock.release()
    r = client.patch(f"/api/tasks/{tid}/candidates/C0001", json={"expected_revision": 1, "review": {"status": "rejected"}})
    assert r.status_code == 200 and r.json()["revision"] == 2


def test_unexpected_exception_returns_uniform_500_without_leak(tmp_path, fake_detector, monkeypatch, caplog):
    settings = Settings(data_dir=tmp_path / "data", config_path=tmp_path / "missing.toml", web_dir=tmp_path / "missing-web")
    app = create_app(settings, fake_detector)
    with TestClient(app) as c:
        def explode(_task_id):
            raise RuntimeError("secret stack /home/private/project/tasks.py")

        monkeypatch.setattr(app.state.service, "get_task", explode)
        with caplog.at_level("ERROR"):
            r = c.get("/api/tasks/T20260101-000000-abcdef")
        err = _assert_error(r, 500, "INTERNAL_ERROR")
        assert err["message"] == "服务器内部错误" and err["details"] == {}
        assert "secret stack" not in r.text and "/home/private" not in r.text
        assert any("RuntimeError" in rec.getMessage() or rec.exc_info for rec in caplog.records if rec.levelno >= 40)
