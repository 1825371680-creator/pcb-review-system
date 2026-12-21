"""FastAPI 路由、统一错误封装与静态前端挂载（架构书 6.5–6.7）。"""

from __future__ import annotations

import logging
from typing import Any

import cv2
from fastapi import APIRouter, FastAPI, File, Form, Query, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.concurrency import run_in_threadpool

from . import __version__
from .errors import ServiceError, TaskBusy, TaskNotFound
from .schemas import (
    CandidateCreateRequest,
    CandidatePatchRequest,
    FromSampleRequest,
    RescreenRequest,
    RevisionRequest,
    SaveSampleRequest,
)
from .tasks import Settings, TaskService

logger = logging.getLogger(__name__)


class _CatchAllMiddleware:
    """最内层用户中间件：任何未预期异常都转为统一 500 JSON。

    Starlette 的 ``@app.exception_handler(Exception)`` 在最外层处理后会重新抛出
    给服务器（TestClient 默认也会看到异常）。这里提前兜底，既保留服务端日志，
    又确保客户端拿到不含堆栈的 500 响应。
    """

    def __init__(self, asgi_app):
        self.app = asgi_app

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        response_started = False

        async def tracking_send(message):
            nonlocal response_started
            if message.get("type") == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, receive, tracking_send)
        except Exception as exc:
            logger.error("未处理的服务端异常: %s", type(exc).__name__, exc_info=exc)
            if response_started:
                raise
            response = JSONResponse(
                status_code=500,
                content={"error": {"code": "INTERNAL_ERROR", "message": "服务器内部错误", "details": {}}},
            )
            await response(scope, receive, send)


def _error_response(status_code: int, code: str, message: str,
                    details: dict[str, Any] | None = None, headers: dict[str, str] | None = None) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"error": {"code": code, "message": message, "details": details or {}}},
        headers=headers,
    )


def create_app(settings: Settings | None = None, detector=None) -> FastAPI:
    """应用工厂。detector=None 时使用延迟加载的真实 pcbvision 适配器。"""
    settings = settings or Settings()
    service = TaskService(settings, detector)
    app = FastAPI(title="PCB 裸板外观缺陷筛查与复核系统", version=__version__)
    app.add_middleware(_CatchAllMiddleware)
    app.state.service = service
    app.state.settings = settings
    app.state.detector = service.detector

    # ------------------------------------------------------------------ errors
    @app.exception_handler(ServiceError)
    async def handle_service_error(_request, exc: ServiceError):
        return JSONResponse(status_code=exc.http_status, content=exc.to_payload())

    @app.exception_handler(TaskNotFound)
    async def handle_task_not_found(_request, exc: TaskNotFound):
        return _error_response(404, "TASK_NOT_FOUND", "任务不存在")

    @app.exception_handler(TaskBusy)
    async def handle_task_busy(_request, exc: TaskBusy):
        return _error_response(409, "TASK_BUSY", "任务正在处理中，请稍后重试")

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(_request, exc: RequestValidationError):
        errors: list[dict[str, str]] = []
        try:
            raw_errors = exc.errors()
        except Exception:  # pragma: no cover - 防御异常对象异常
            raw_errors = []
        for err in raw_errors:
            loc = err.get("loc", ()) if isinstance(err, dict) else ()
            field = ".".join(str(part) for part in loc)
            errors.append({
                "field": field,
                "message": str(err.get("msg", "参数不合法")) if isinstance(err, dict) else "参数不合法",
                "type": str(err.get("type", "value_error")) if isinstance(err, dict) else "value_error",
            })
        return _error_response(422, "INVALID_REQUEST", "请求参数不合法", {"errors": errors})

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_error(_request, exc: StarletteHTTPException):
        status_code = int(exc.status_code)
        headers = dict(exc.headers or {})
        if status_code == 404:
            return _error_response(404, "NOT_FOUND", "请求的接口不存在", headers=headers or None)
        if status_code == 405:
            return _error_response(405, "METHOD_NOT_ALLOWED", "请求方法不被允许", headers=headers or None)
        # multipart 解析失败等框架级 400 按契约归入 INVALID_REQUEST。
        if status_code == 400:
            return _error_response(422, "INVALID_REQUEST", "请求格式不合法", headers=headers or None)
        return _error_response(status_code, "HTTP_ERROR", "请求无法处理", headers=headers or None)

    @app.exception_handler(Exception)
    async def handle_unexpected(_request, exc: Exception):
        # 堆栈与绝对路径只出现在服务端日志中。
        logger.error("未处理的服务端异常: %s", type(exc).__name__, exc_info=exc)
        return _error_response(500, "INTERNAL_ERROR", "服务器内部错误")

    # ------------------------------------------------------------------ API
    api = APIRouter(prefix="/api")

    @api.get("/health")
    def health() -> dict[str, Any]:
        return service.health()

    @api.get("/samples")
    def samples() -> dict[str, Any]:
        return {"samples": service.list_samples()}

    @api.delete("/samples/{sample_id}")
    def delete_sample(sample_id: str) -> dict[str, Any]:
        return {"deleted": service.delete_sample(sample_id)}

    @api.post("/tasks/from-sample", status_code=201)
    def create_from_sample(req: FromSampleRequest) -> dict[str, Any]:
        return service.create_from_sample(req.sample_id, req.micro_hints)

    @api.post("/tasks/{task_id}/save-sample", status_code=201)
    def save_task_as_sample(task_id: str, req: SaveSampleRequest) -> dict[str, Any]:
        sample = service.save_task_as_sample(task_id, req.title, req.category, req.description)
        return {"sample": sample}

    @api.post("/tasks", status_code=201)
    async def create_task(
        template: UploadFile | None = File(None),
        test: UploadFile | None = File(None),
        name: str | None = Form(None),
        micro_hints: bool | None = Form(None),
    ) -> dict[str, Any]:
        # 读取在事件循环内完成（UploadFile.read 为异步）；同步检测与磁盘写入交给线程池，
        # 避免 CPU 密集的配准/差分阻塞其它请求。
        template_bytes = await template.read() if template is not None else None
        test_bytes = await test.read() if test is not None else None
        template_name = template.filename if template is not None else None
        test_name = test.filename if test is not None else None
        return await run_in_threadpool(
            service.create_from_upload, template_bytes, template_name, test_bytes, test_name, name, micro_hints,
        )

    @api.get("/tasks")
    def list_tasks(limit: int = Query(20, ge=1)) -> dict[str, Any]:
        return {"tasks": service.list_tasks(limit)}

    @api.get("/tasks/{task_id}")
    def get_task(task_id: str) -> dict[str, Any]:
        return service.get_task(task_id)

    @api.get("/tasks/{task_id}/images/{kind}")
    def get_image(task_id: str, kind: str) -> FileResponse:
        path, media_type = service.image_response(task_id, kind)
        return FileResponse(path, media_type=media_type, headers={"Cache-Control": "no-store"})

    @api.get("/tasks/{task_id}/comparison/template.png")
    def get_comparison_template(task_id: str) -> Response:
        template = service.comparison_template(task_id)
        _, png = cv2.imencode(".png", template)
        return Response(png.tobytes(), media_type="image/png", headers={"Cache-Control": "no-store"})

    @api.get("/tasks/{task_id}/comparison/difference.png")
    def get_pixel_difference(task_id: str, min_delta: int = Query(1, ge=1, le=255),
                             expected_round: int | None = Query(None, ge=1)) -> Response:
        layer, changed, compared = service.pixel_difference(task_id, min_delta, expected_round)
        _, png = cv2.imencode(".png", layer)
        return Response(png.tobytes(), media_type="image/png", headers={
            "Cache-Control": "no-store", "X-Changed-Pixels": str(changed), "X-Compared-Pixels": str(compared),
        })

    @api.patch("/tasks/{task_id}/candidates/{cid}")
    def patch_candidate(task_id: str, cid: str, req: CandidatePatchRequest) -> dict[str, Any]:
        return service.update_review(task_id, cid, req)

    @api.post("/tasks/{task_id}/candidates", status_code=201)
    def add_candidate(task_id: str, req: CandidateCreateRequest) -> dict[str, Any]:
        return service.add_manual(task_id, req)

    @api.delete("/tasks/{task_id}/candidates/{cid}")
    def delete_candidate(task_id: str, cid: str,
                         expected_revision: int | None = Query(None)) -> dict[str, Any]:
        return service.delete_candidate(task_id, cid, expected_revision)

    @api.get("/tasks/{task_id}/export.csv")
    def export_csv(task_id: str) -> Response:
        data, filename = service.export_csv(task_id)
        return Response(
            content=data,
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
                "Cache-Control": "no-store",
            },
        )

    @api.post("/tasks/{task_id}/calibration/propose")
    def propose_calibration(task_id: str, req: RevisionRequest) -> dict[str, Any]:
        return service.propose_calibration(task_id, req.expected_revision)

    @api.post("/tasks/{task_id}/rescreen")
    def rescreen(task_id: str, req: RescreenRequest) -> dict[str, Any]:
        return service.rescreen(task_id, req.expected_revision, req.proposal_id)

    app.include_router(api)

    # ------------------------------------------------------------------ static web (D)
    if settings.web_dir is not None and settings.web_dir.is_dir():
        # 必须在所有 /api 路由之后挂载；/api/* 未匹配路径仍由上面的 JSON 异常处理器返回 404。
        app.mount("/", StaticFiles(directory=str(settings.web_dir), html=True), name="web")
    else:
        @app.get("/", include_in_schema=False)
        def web_not_built():
            return _error_response(503, "WEB_NOT_BUILT", "前端界面尚未就绪")

    return app


# ASGI 入口（uvicorn pcbapp.api:app / python app.py）。VisionDetector 延迟导入 A。
app = create_app()
