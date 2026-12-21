"""任务编排：创建/持久化/复核/补框/删除/导出/校准复筛（架构书 6.4–6.7、7.7）。"""

from __future__ import annotations

import copy
import hashlib
import json
import logging
import os
import secrets
import shutil
import threading
import time
import traceback
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path, PurePosixPath
from typing import Any, Callable

import cv2
import numpy as np

from .errors import ServiceError, TaskBusy, TaskNotFound
from .export import build_csv
from .schemas import (
    DEFECT_TYPES,
    CandidateCreateRequest,
    CandidatePatchRequest,
)
from .storage import ALLOWED_EXTENSIONS, ARTIFACT_NAMES, TaskStore
from .vision_adapter import CalibrationUnavailable, VisionDetector

logger = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parent.parent
APP_VERSION = "1.0.0"
LOCK_TIMEOUT_SECONDS = 5.0
SCHEMA_VERSION = "1.0"

DEFAULT_CALIBRATION = {
    "min_confirmed": 1,
    "min_rejected": 2,
    "margin_frac": 0.10,
    "max_threshold_delta": 20.0,
}
DEFAULT_LIMITS = {
    "max_upload_mb": 20,
    "max_image_pixels": 16000000,
    "min_image_side": 32,
}

REGISTRATION_MESSAGES = {
    "LOW_SCORE": "两幅图内容差异过大，配准分数低于阈值，可能不是同一版型或同一区域，请重新核对图对。",
    "LOW_OVERLAP": "两幅图的有效重叠区域不足，请确认两张图的取景范围一致。",
    "LOW_SHIFT_OVERFLOW": "检测到过大的整体偏移，超出可配准范围，请重新核对图对。",
    "TOO_MANY_CANDIDATES": "差异区域数量异常过多，可能是图对不匹配或成像条件差异过大，请重新核对图对。",
}
MESSAGE_DETECTION_ERROR = "检测过程发生内部错误"
MESSAGE_RESCREEN_FAILED = "使用新参数复筛时配准未通过，已保留原结果"

MEDIA_TYPES = {
    ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
    ".bmp": "image/bmp", ".tif": "image/tiff", ".tiff": "image/tiff",
}
ARTIFACT_URL_KINDS = ("aligned_test", "diff_missing", "diff_extra")
IMAGE_URL_KINDS = frozenset({"template", "test", "aligned_test", "diff_missing", "diff_extra"})


@dataclass
class Settings:
    """服务配置。路径均可用显式参数注入，便于测试；其余字段有安全默认值。"""

    data_dir: Path = field(default_factory=lambda: Path(os.environ.get("PCB_DATA_DIR", "data")))
    config_path: Path = field(default_factory=lambda: Path(os.environ.get("PCB_CONFIG", "config/default.toml")))
    web_dir: Path | None = None
    max_upload_mb: float | None = None  # 可选覆盖；None 时取配置 limits.max_upload_mb
    samples_dir: Path = field(init=False)

    def __post_init__(self) -> None:
        self.data_dir = Path(self.data_dir)
        self.config_path = Path(self.config_path)
        self.web_dir = (REPO_ROOT / "web") if self.web_dir is None else Path(self.web_dir)
        self.samples_dir = self.data_dir / "samples"


def now_iso(dt: datetime | None = None) -> str:
    """带时区、精确到秒的 ISO 8601 时间戳。"""
    if dt is None:
        dt = datetime.now().astimezone()
    elif dt.tzinfo is None:
        dt = dt.astimezone()
    return dt.isoformat(timespec="seconds")


def _strictly_later(previous: str | None, candidate: str) -> str:
    """同一秒内的连续修改也给出可见变化的时间戳（仍为秒精度、带时区）。

    规范要求 updated_at 随修改变化，而时间戳只保留到秒；当真实时钟尚未跨秒时，
    从上一次时间戳顺延一秒，使修订顺序在审计记录中保持单调可辨。
    """
    if not previous:
        return candidate
    try:
        prev_dt = datetime.fromisoformat(previous)
        cand_dt = datetime.fromisoformat(candidate)
        if cand_dt <= prev_dt:
            return (prev_dt + timedelta(seconds=1)).isoformat(timespec="seconds")
    except (TypeError, ValueError):
        pass
    return candidate


def _pending_review() -> dict[str, Any]:
    return {"status": "pending", "defect_type": None, "note": "", "reviewer": "", "reviewed_at": None}


def compute_counts(candidates: list[dict[str, Any]]) -> dict[str, int]:
    """只统计 active 候选；inactive 是保留在历史中的非 active 数量。"""
    active = [c for c in candidates if c.get("active") is True]
    return {
        "active_total": len(active),
        "pending": sum(1 for c in active if c["review"]["status"] == "pending"),
        "confirmed": sum(1 for c in active if c["review"]["status"] == "confirmed"),
        "rejected": sum(1 for c in active if c["review"]["status"] == "rejected"),
        "manual": sum(1 for c in active if c["source"] == "manual"),
        "inactive": len(candidates) - len(active),
    }


def _with_counts(task: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(task)
    out["counts"] = compute_counts(out.get("candidates", []))
    return out


def _display_filename(raw: str | None) -> str:
    """仅取最后一段作为展示文件名，兼容 / 与 \\ 分隔符；空则 image。"""
    text = str(raw or "").replace("\\", "/")
    base = PurePosixPath(text).name
    return base if base else "image"


def _normalise_task_name(raw: str | None, template_display_name: str) -> str:
    if raw is None:
        value = Path(template_display_name).stem
    else:
        value = str(raw).strip()
    if not value:
        value = "未命名任务"
    return value[:100]


def _status_detail(status: str, reason_code: str | None) -> dict[str, Any]:
    if status == "registration_failed":
        message = REGISTRATION_MESSAGES.get(reason_code, "差异区域数量异常过多，请重新核对图对。")
        return {"reason_code": reason_code, "message": message}
    if status == "error":
        return {"reason_code": "DETECTION_ERROR", "message": MESSAGE_DETECTION_ERROR}
    return {"reason_code": None, "message": ""}


def _candidate_from_detection(raw: dict[str, Any], round_no: int, now: str) -> dict[str, Any]:
    """把 pcbvision 的候选 JSON 扩展为任务层候选（不改变算法特征的语义）。"""
    bbox = raw["bbox"]
    return {
        "id": str(raw["id"]),
        **({"core_bbox": dict(raw["core_bbox"])} if raw.get("core_bbox") else {}),
        "source": "algorithm",
        "round": int(round_no),
        "active": True,
        "bbox": {
            "x1": int(bbox["x1"]), "y1": int(bbox["y1"]),
            "x2": int(bbox["x2"]), "y2": int(bbox["y2"]),
        },
        "polarity": str(raw["polarity"]),
        "score": None if raw.get("score") is None else float(raw["score"]),
        "area_px": None if raw.get("area_px") is None else int(raw["area_px"]),
        "mean_abs_diff": None if raw.get("mean_abs_diff") is None else float(raw["mean_abs_diff"]),
        "peak_abs_diff": None if raw.get("peak_abs_diff") is None else float(raw["peak_abs_diff"]),
        "elongation": None if raw.get("elongation") is None else float(raw["elongation"]),
        "fill_ratio": None if raw.get("fill_ratio") is None else float(raw["fill_ratio"]),
        "flags": [str(f) for f in (raw.get("flags") or [])],
        "review": _pending_review(),
        "created_at": now,
        "updated_at": now,
    }


class TaskService:
    """业务编排。所有写操作均按 task_id 获取独立进程内锁（超时 5 秒 → TaskBusy）。"""

    def __init__(self, settings: Settings, detector=None, *, clock: Callable[[], datetime] | None = None):
        self.settings = settings
        self.store = TaskStore(settings.data_dir)
        self.detector = VisionDetector() if detector is None else detector
        self._clock = clock or (lambda: datetime.now().astimezone())
        self._locks: dict[str, threading.Lock] = {}
        self._locks_guard = threading.Lock()
        self._samples_lock = threading.Lock()
        self._calibration_cfg: dict[str, Any] = copy.deepcopy(DEFAULT_CALIBRATION)
        self._limits: dict[str, Any] = copy.deepcopy(DEFAULT_LIMITS)
        # P1 的 calibration 段在服务初始化时读取；读取失败时退回架构书默认值。
        # VisionDetector 的读取延迟到第一次实际需要时，避免仅导入 API 就加载 pcbvision。
        self._config_pending = bool(getattr(self.detector, "defer_config_load", False))
        if not self._config_pending:
            self._apply_initial_detector_config()

    def _apply_initial_detector_config(self) -> None:
        try:
            cfg = self.detector.load_config(self.settings.config_path)
            cal = getattr(cfg, "calibration", None)
            if cal is not None:
                merged = copy.deepcopy(DEFAULT_CALIBRATION)
                merged.update(copy.deepcopy(dict(cal)))
                self._calibration_cfg = merged
            lim = getattr(cfg, "limits", None)
            if lim is not None:
                merged_lim = copy.deepcopy(DEFAULT_LIMITS)
                merged_lim.update(copy.deepcopy(dict(lim)))
                self._limits = merged_lim
        except Exception:
            logger.warning("初始化时读取配置失败，使用默认的校准与限额配置", exc_info=True)

    # ------------------------------------------------------------------ time / locks
    def _now_text(self, previous: str | None = None) -> str:
        raw = self._clock()
        if raw.tzinfo is None:
            raw = raw.astimezone()
        return _strictly_later(previous, raw.isoformat(timespec="seconds"))

    def _task_lock(self, task_id: str) -> threading.Lock:
        with self._locks_guard:
            lock = self._locks.get(task_id)
            if lock is None:
                lock = threading.Lock()
                self._locks[task_id] = lock
            return lock

    def _acquire(self, task_id: str) -> threading.Lock:
        # 校验 ID 格式/存在性：非法 ID 绝不能创建锁条目。
        self.store.task_dir(task_id)
        lock = self._task_lock(task_id)
        if not lock.acquire(timeout=LOCK_TIMEOUT_SECONDS):
            raise TaskBusy(task_id)
        return lock

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _image_error(exc: Exception, field_name: str) -> ServiceError | None:
        code = getattr(exc, "code", None)
        if code == "IMAGE_DECODE_FAILED":
            return ServiceError("IMAGE_DECODE_FAILED", 400,
                                f"{'模板图' if field_name == 'template' else '待检图'}无法解码，请确认文件是有效图像",
                                {"field": field_name})
        if code == "IMAGE_TOO_SMALL":
            return ServiceError("IMAGE_TOO_SMALL", 400, "图像尺寸过小，低于最小边长限制", {"field": field_name})
        if code == "IMAGE_TOO_LARGE":
            return ServiceError("IMAGE_TOO_LARGE", 400, "图像像素数过大，超过限制", {"field": field_name})
        if code == "UNSUPPORTED_FORMAT":
            return ServiceError("UNSUPPORTED_FORMAT", 400, "不支持的图像格式", {"field": field_name})
        if code == "SIZE_MISMATCH":
            return ServiceError("SIZE_MISMATCH", 400, "模板图与待检图尺寸不一致", exc_details(exc))
        return None

    def _decode_staged(self, path: Path, field_name: str) -> np.ndarray:
        try:
            arr = self.detector.load_image(path)
        except Exception as exc:
            mapped = self._image_error(exc, field_name)
            if mapped is not None:
                raise mapped from exc
            raise
        if not hasattr(arr, "shape") or len(arr.shape) < 2:
            raise ServiceError("IMAGE_DECODE_FAILED", 400, "图像无法解码为有效的二维灰度图", {"field": field_name})
        return arr

    def _check_dimensions(self, arr, field_name: str) -> dict[str, int]:
        h, w = int(arr.shape[0]), int(arr.shape[1])
        min_side = int(self._limits.get("min_image_side", 32))
        max_pixels = int(self._limits.get("max_image_pixels", 16000000))
        if min(h, w) < min_side:
            raise ServiceError("IMAGE_TOO_SMALL", 400, "图像尺寸过小，低于最小边长限制", {"field": field_name})
        if h * w > max_pixels:
            raise ServiceError("IMAGE_TOO_LARGE", 400, "图像像素数过大，超过限制", {"field": field_name})
        return {"width": w, "height": h}

    @staticmethod
    def _encode_png(path: Path, arr, *, mask: bool = False) -> None:
        if mask:
            image = (np.asarray(arr).astype(np.uint8) * 255)
        else:
            image = np.asarray(arr, dtype=np.uint8)
        image = np.ascontiguousarray(image)
        ok, buf = cv2.imencode(".png", image)
        if not ok:
            raise RuntimeError("PNG encode failed")
        path.write_bytes(buf.tobytes())

    def _write_artifacts(self, task_id: str, result: Any, *, replace: bool) -> None:
        aligned = result.aligned_test
        missing = result.diff_missing
        extra = result.diff_extra
        artifacts_dir = self.store.task_dir(task_id) / "artifacts"
        artifacts_dir.mkdir(parents=True, exist_ok=True)
        payloads = (("aligned_test.png", aligned, False), ("diff_missing.png", missing, True), ("diff_extra.png", extra, True))
        if not replace:
            for name, arr, is_mask in payloads:
                self._encode_png(artifacts_dir / name, arr, mask=is_mask)
            return
        # 复筛：先完整写入同目录临时文件，再逐个 os.replace 覆盖旧产物。
        temps: list[tuple[Path, Path]] = []
        try:
            for name, arr, is_mask in payloads:
                tmp = artifacts_dir / f".{name}.tmp"
                self._encode_png(tmp, arr, mask=is_mask)
                temps.append((tmp, artifacts_dir / name))
            for tmp, target in temps:
                os.replace(tmp, target)
        except BaseException:
            for tmp, _target in temps:
                try:
                    tmp.unlink(missing_ok=True)
                except OSError:
                    pass
            raise

    def _remove_artifacts(self, task_id: str) -> None:
        for name in ARTIFACT_NAMES:
            try:
                self.store.artifact_path(task_id, name).unlink(missing_ok=True)
            except OSError:
                pass

    def _artifact_urls(self, task_id: str) -> dict[str, str | None]:
        return {
            "aligned_test_url": f"/api/tasks/{task_id}/images/aligned_test",
            "diff_missing_url": f"/api/tasks/{task_id}/images/diff_missing",
            "diff_extra_url": f"/api/tasks/{task_id}/images/diff_extra",
        }

    # ------------------------------------------------------------------ creation
    def create_from_upload(self, template_bytes: bytes | None, template_name: str | None,
                           test_bytes: bytes | None, test_name: str | None,
                           name: str | None = None, micro_hints: bool | None = None) -> dict[str, Any]:
        return self._create_task(template_bytes, template_name, test_bytes, test_name, name, micro_hints)

    def create_from_sample(self, sample_id: str, micro_hints: bool | None = None) -> dict[str, Any]:
        index_path = self.settings.samples_dir / "index.json"
        try:
            index = self.store_json(index_path)
        except FileNotFoundError as exc:
            raise ServiceError("SAMPLE_NOT_FOUND", 404, "样例不存在", {"sample_id": sample_id}) from exc
        except (ValueError, OSError) as exc:
            logger.error("读取样例索引失败: %s", type(exc).__name__)
            raise ServiceError("INTERNAL_ERROR", 500, "服务器内部错误") from exc
        entries = index.get("samples") if isinstance(index, dict) else None
        if not isinstance(entries, list):
            entries = []
        sample = next((s for s in entries if isinstance(s, dict) and s.get("sample_id") == sample_id), None)
        if sample is None:
            raise ServiceError("SAMPLE_NOT_FOUND", 404, "样例不存在", {"sample_id": sample_id})
        paths: dict[str, Path] = {}
        for which in ("template", "test"):
            raw = sample.get(which)
            if not isinstance(raw, str) or not raw:
                raise ServiceError("SAMPLE_NOT_FOUND", 404, "样例文件不存在", {"sample_id": sample_id})
            # 索引由 B 生成，但后端仍拒绝绝对路径/..，只允许样例目录内的文件。
            rel = PurePosixPath(raw.replace("\\", "/"))
            if rel.is_absolute() or ".." in rel.parts:
                raise ServiceError("SAMPLE_NOT_FOUND", 404, "样例文件不存在", {"sample_id": sample_id})
            base = self.settings.samples_dir.resolve()
            target = (self.settings.samples_dir / Path(*rel.parts)).resolve()
            try:
                target.relative_to(base)
            except ValueError as exc:
                raise ServiceError("SAMPLE_NOT_FOUND", 404, "样例文件不存在", {"sample_id": sample_id}) from exc
            paths[which] = target
        try:
            template_bytes = paths["template"].read_bytes()
            test_bytes = paths["test"].read_bytes()
        except OSError as exc:
            raise ServiceError("SAMPLE_NOT_FOUND", 404, "样例文件不存在或不可读", {"sample_id": sample_id}) from exc
        title = sample.get("title")
        display_name = title if isinstance(title, str) and title.strip() else "未命名任务"
        return self._create_task(template_bytes, paths["template"].name, test_bytes, paths["test"].name,
                                 display_name, micro_hints)

    @staticmethod
    def store_json(path: Path) -> Any:
        import json
        return json.loads(path.read_text(encoding="utf-8"))

    def _create_task(self, template_bytes: bytes | None, template_name: str | None,
                     test_bytes: bytes | None, test_name: str | None,
                     name: str | None, micro_hints: bool | None = None) -> dict[str, Any]:
        # 1) 缺字段优先于一切格式校验。
        if template_bytes is None:
            raise ServiceError("FILE_MISSING", 400, "缺少模板图文件", {"field": "template"})
        if test_bytes is None:
            raise ServiceError("FILE_MISSING", 400, "缺少待检图文件", {"field": "test"})
        template_display = _display_filename(template_name)
        test_display = _display_filename(test_name)
        max_mb = float(self.settings.max_upload_mb if self.settings.max_upload_mb is not None
                       else self._limits.get("max_upload_mb", 20))
        limit_bytes = max_mb * 1024 * 1024
        inputs = [
            ("template", template_bytes, template_display),
            ("test", test_bytes, test_display),
        ]
        ext_by_field: dict[str, str] = {}
        # 扩展名 → 单文件大小 → 空文件（解码失败）→ 解码/尺寸；结构校验先于解码。
        for field_name, raw_bytes, display in inputs:
            ext = Path(display).suffix.lower()
            if ext not in ALLOWED_EXTENSIONS:
                raise ServiceError("UNSUPPORTED_FORMAT", 400, "不支持的图像格式，仅支持 png/jpg/jpeg/bmp/tif/tiff",
                                   {"field": field_name})
            ext_by_field[field_name] = ext
            if len(raw_bytes) > limit_bytes:
                raise ServiceError("FILE_TOO_LARGE", 413, "单个文件超过上传大小限制", {"field": field_name})
            if len(raw_bytes) == 0:
                raise ServiceError("IMAGE_DECODE_FAILED", 400, "图像文件为空，无法解码", {"field": field_name})

        tasks_root = self.store.ensure_tasks_root()
        staging = tasks_root / f".staging-{secrets.token_hex(8)}"
        adopted = False
        task_id: str | None = None
        try:
            staging.mkdir(parents=False, exist_ok=False)
            for sub in ("original", "artifacts", "exports"):
                (staging / sub).mkdir()
            for field_name, raw_bytes, _display in inputs:
                (staging / "original" / f"{field_name}{ext_by_field[field_name]}").write_bytes(raw_bytes)
            tpl = self._decode_staged(staging / "original" / f"template{ext_by_field['template']}", "template")
            tst = self._decode_staged(staging / "original" / f"test{ext_by_field['test']}", "test")
            tpl_size = self._check_dimensions(tpl, "template")
            tst_size = self._check_dimensions(tst, "test")
            if tpl_size != tst_size:
                raise ServiceError(
                    "SIZE_MISMATCH", 400,
                    f"模板图与待检图尺寸不一致：模板 {tpl_size['width']}×{tpl_size['height']}，待检 {tst_size['width']}×{tst_size['height']}",
                    {"template": tpl_size, "test": tst_size},
                )
            task_name = _normalise_task_name(name, template_display)
            now_dt = self._clock()
            if now_dt.tzinfo is None:
                now_dt = now_dt.astimezone()
            now = now_iso(now_dt)
            for _attempt in range(5):
                candidate_id = self.store.new_task_id(now_dt)
                if not (tasks_root / candidate_id).exists():
                    task_id = candidate_id
                    break
            if task_id is None:
                raise ServiceError("INTERNAL_ERROR", 500, "服务器内部错误")
            final_dir = self.store.task_dir(task_id)
            os.replace(staging, final_dir)
            adopted = True
            # 3) 每次创建重新读取配置；失败则清理本次任务目录并返回 500。
            try:
                cfg = self.detector.load_config(self.settings.config_path)
            except Exception:
                logger.error("加载检测配置失败：\n%s", traceback.format_exc())
                raise ServiceError("INTERNAL_ERROR", 500, "服务器内部错误")

            if micro_hints is not None:
                if micro_hints and cfg.detect.get("candidate_method") != "topology_v1":
                    raise ServiceError("INVALID_REQUEST", 400, "当前检测配置不支持微点提示")
                if micro_hints and cfg.detect["min_area_px"] > 4:
                    raise ServiceError("INVALID_REQUEST", 400, "当前最小面积设置已过滤 1–4 像素的微点")
                # cfg is loaded afresh for this task. Round snapshots retain this choice.
                if "micro_hints" in cfg.detect:
                    cfg.detect["micro_hints"] = micro_hints
            lock = self._task_lock(task_id)
            lock.acquire()
            try:
                task = self._detect_for_creation(task_id, task_name, now, tpl, tst, tpl_size,
                                                 template_display, test_display,
                                                 hashlib.sha256(template_bytes).hexdigest(),
                                                 hashlib.sha256(test_bytes).hexdigest(), cfg)
                try:
                    self.store.write_task(task_id, task)
                    self.store.append_event(task_id, {
                        "ts": now, "type": "task_created", "revision": task["revision"],
                        "data": {"name": task["name"]},
                    })
                    self.store.append_event(task_id, {
                        "ts": now, "type": "detection_finished", "revision": task["revision"],
                        "data": {"round": 1, "status": task["status"],
                                 "reason_code": task["status_detail"]["reason_code"],
                                 "candidate_count": len(task["candidates"])},
                    })
                except BaseException:
                    raise
            finally:
                lock.release()
            return _with_counts(task)
        except BaseException:
            if adopted and task_id is not None:
                try:
                    self.store.delete_dir(task_id)
                except OSError:
                    logger.exception("清理创建失败的任务目录失败")
            raise
        finally:
            if staging.exists():
                shutil.rmtree(staging, ignore_errors=True)

    def _detect_for_creation(self, task_id: str, task_name: str, now: str, tpl, tst,
                             image_size: dict[str, int], template_display: str,
                             test_display: str, template_sha: str, test_sha: str,
                             cfg) -> dict[str, Any]:
        images: dict[str, Any] = {
            "template": {
                "filename": template_display, "width": image_size["width"], "height": image_size["height"],
                "sha256": template_sha, "url": f"/api/tasks/{task_id}/images/template",
            },
            "test": {
                "filename": test_display, "width": image_size["width"], "height": image_size["height"],
                "sha256": test_sha, "url": f"/api/tasks/{task_id}/images/test",
            },
            "aligned_test_url": None, "diff_missing_url": None, "diff_extra_url": None,
        }
        t0 = time.perf_counter()
        try:
            result = self.detector.detect_pair(tpl, tst, cfg, id_start=1)
            raw = result.to_dict()
            status = str(raw.get("status", getattr(result, "status", "")))
            if status not in ("ok", "no_candidate"):
                if status != "registration_failed":
                    raise ValueError(f"unexpected detection status: {status}")
            reason_code = raw.get("reason_code")
            registration = copy.deepcopy(raw["registration"])
            params = copy.deepcopy(raw["params"])
            config_hash_value = str(raw.get("config_hash", ""))
            timing = copy.deepcopy(raw["timing_ms"])
            warnings = copy.deepcopy(raw.get("warnings", []))
            candidates: list[dict[str, Any]] = []
            if status == "ok":
                candidates = [_candidate_from_detection(c, 1, now) for c in raw.get("candidates", [])]
                if not candidates:
                    # 算法的 ok 必有候选；若出现空列表，按零候选落盘更诚实。
                    status = "no_candidate"
            if status == "no_candidate":
                candidates = []
            if status in ("ok", "no_candidate"):
                self._write_artifacts(task_id, result, replace=False)
                images.update(self._artifact_urls(task_id))
            else:
                # 配准失败：绝不写 artifacts，候选必须为空。
                candidates = []
            detection = {
                "round": 1,
                "config_hash": config_hash_value,
                "params": params,
                "timing_ms": timing,
                "warnings": warnings,
                "rounds": [{
                    "round": 1, "config_hash": config_hash_value, "params": copy.deepcopy(params),
                    "proposal_id": None, "changes": {}, "finished_at": now, "status": status,
                }],
            }
            return {
                "schema_version": SCHEMA_VERSION,
                "task_id": task_id,
                "name": task_name,
                "created_at": now,
                "updated_at": now,
                "revision": 1,
                "status": status,
                "status_detail": _status_detail(status, reason_code),
                "images": images,
                "registration": registration,
                "detection": detection,
                "next_candidate_seq": 1 + len(candidates),
                "candidates": candidates,
                "calibration": {"proposals": []},
            }
        except Exception:
            # 不把堆栈写进任务或返回给客户端；仅服务端日志记录。
            logger.error("任务 %s 检测过程异常，耗时 %.1f ms：\n%s", task_id,
                         (time.perf_counter() - t0) * 1000.0, traceback.format_exc())
            self._remove_artifacts(task_id)
            return self._error_task(task_id, task_name, now, images)

    @staticmethod
    def _error_task(task_id: str, task_name: str, now: str, images: dict[str, Any]) -> dict[str, Any]:
        error_images = copy.deepcopy(images)
        for key in ("aligned_test_url", "diff_missing_url", "diff_extra_url"):
            error_images[key] = None
        return {
            "schema_version": SCHEMA_VERSION,
            "task_id": task_id,
            "name": task_name,
            "created_at": now,
            "updated_at": now,
            "revision": 1,
            "status": "error",
            "status_detail": _status_detail("error", None),
            "images": error_images,
            "registration": None,
            "detection": {
                "round": 1, "config_hash": "", "params": {}, "timing_ms": {}, "warnings": [],
                "rounds": [{
                    "round": 1, "config_hash": "", "params": {}, "proposal_id": None,
                    "changes": {}, "finished_at": now, "status": "error",
                }],
            },
            "next_candidate_seq": 1,
            "candidates": [],
            "calibration": {"proposals": []},
        }

    # ------------------------------------------------------------------ reads
    def list_tasks(self, limit: int = 20) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for task_id in self.store.list_task_ids():
            try:
                task = self.store.read_task(task_id)
                rows.append({
                    "task_id": task["task_id"],
                    "name": task["name"],
                    "status": task["status"],
                    "created_at": task["created_at"],
                    "updated_at": task["updated_at"],
                    "counts": compute_counts(task.get("candidates", [])),
                })
            except Exception as exc:
                logger.warning("跳过损坏的任务 %s：%s", task_id, type(exc).__name__)
                continue
        rows.sort(key=lambda r: str(r["created_at"]), reverse=True)
        if limit is None:
            return rows
        return rows[:max(0, int(limit))]

    def get_task(self, task_id: str) -> dict[str, Any]:
        return _with_counts(self.store.read_task(task_id))

    def list_samples(self) -> list[dict[str, Any]]:
        path = self.settings.samples_dir / "index.json"
        if not path.is_file():
            return []
        try:
            index = self.store_json(path)
        except Exception as exc:
            logger.warning("样例索引无法读取，返回空列表：%s", type(exc).__name__)
            return []
        entries = index.get("samples", []) if isinstance(index, dict) else []
        result: list[dict[str, Any]] = []
        for s in entries if isinstance(entries, list) else []:
            if not isinstance(s, dict):
                continue
            # 只暴露摘要字段，绝不返回 template/test 的相对内部路径。
            result.append({
                "sample_id": s.get("sample_id", ""),
                "title": s.get("title", ""),
                "category": s.get("category", ""),
                "description": s.get("description", ""),
                "attribution": s.get("attribution", ""),
            })
        return result

    def save_task_as_sample(self, task_id: str, title: str, category: str,
                            description: str = "") -> dict[str, Any]:
        """将任务原始图像保存为内置样例，并原子更新样例索引。"""
        title = str(title or "").strip()
        description = str(description or "").strip()
        if not title or len(title) > 30:
            raise ServiceError("SAMPLE_INVALID", 400, "样例名称不能为空且不能超过 30 个字")
        if category not in {"defect", "zero", "regfail"}:
            raise ServiceError("SAMPLE_INVALID", 400, "样例分类无效")
        if len(description) > 200:
            raise ServiceError("SAMPLE_INVALID", 400, "样例说明不能超过 200 个字")

        lock = self._acquire(task_id)
        try:
            task = self.store.read_task(task_id)
            status = task.get("status")
            if status not in {"ok", "no_candidate", "registration_failed"}:
                raise ServiceError("SAMPLE_INVALID", 400, "检测出错的任务不能保存为内置样例")
            originals: dict[str, tuple[bytes, str]] = {}
            try:
                for which in ("template", "test"):
                    source = self.store.original_path(task_id, which)
                    originals[which] = (source.read_bytes(), source.suffix.lower())
            except OSError as exc:
                raise ServiceError("SAMPLE_INVALID", 400, "任务原始图像不存在或无法读取") from exc

            with self._samples_lock:
                samples_dir = self.settings.samples_dir
                index_path = samples_dir / "index.json"
                try:
                    index = self.store_json(index_path)
                except FileNotFoundError:
                    index = {"schema_version": "1.0", "split": "user", "samples": []}
                except (ValueError, OSError) as exc:
                    logger.error("读取样例索引失败: %s", type(exc).__name__)
                    raise ServiceError("INTERNAL_ERROR", 500, "样例索引无法读取") from exc
                if not isinstance(index, dict) or not isinstance(index.get("samples"), list):
                    raise ServiceError("INTERNAL_ERROR", 500, "样例索引格式无效")

                for existing in index["samples"]:
                    if not isinstance(existing, dict):
                        continue
                    existing_payloads: dict[str, bytes] = {}
                    try:
                        for which in ("template", "test"):
                            raw_path = existing.get(which)
                            if not isinstance(raw_path, str) or not raw_path:
                                raise FileNotFoundError
                            relative = PurePosixPath(raw_path.replace("\\", "/"))
                            if relative.is_absolute() or ".." in relative.parts:
                                raise FileNotFoundError
                            target = (samples_dir / Path(*relative.parts)).resolve()
                            target.relative_to(samples_dir.resolve())
                            existing_payloads[which] = target.read_bytes()
                    except (OSError, ValueError):
                        continue
                    if all(existing_payloads[which] == originals[which][0]
                           for which in ("template", "test")):
                        raise ServiceError(
                            "SAMPLE_ALREADY_EXISTS", 409,
                            "这组模板图和待检图已经存在于内置样例中",
                            {"sample_id": existing.get("sample_id", "")},
                        )

                sample_id = "u" + secrets.token_hex(4)
                while any(isinstance(item, dict) and item.get("sample_id") == sample_id
                          for item in index["samples"]):
                    sample_id = "u" + secrets.token_hex(4)
                sample_dir = samples_dir / sample_id
                samples_dir.mkdir(parents=True, exist_ok=True)
                sample_dir.mkdir()
                try:
                    paths: dict[str, str] = {}
                    for which, (payload, ext) in originals.items():
                        filename = f"{which}{ext}"
                        (sample_dir / filename).write_bytes(payload)
                        paths[which] = f"{sample_id}/{filename}"
                    sample = {
                        "sample_id": sample_id,
                        "title": title,
                        "category": category,
                        "description": description,
                        "attribution": "用户保存",
                        "template": paths["template"],
                        "test": paths["test"],
                        "expected_status": status,
                        "expected_reason": task.get("status_detail", {}).get("reason_code"),
                    }
                    updated = copy.deepcopy(index)
                    updated["samples"].append(sample)
                    updated["generated_at"] = self._now_text(index.get("generated_at"))
                    temporary = samples_dir / f".index-{secrets.token_hex(4)}.tmp"
                    try:
                        text = json.dumps(updated, ensure_ascii=False, indent=2) + "\n"
                        with open(temporary, "w", encoding="utf-8", newline="\n") as fh:
                            fh.write(text)
                            fh.flush()
                            os.fsync(fh.fileno())
                        os.replace(temporary, index_path)
                    finally:
                        temporary.unlink(missing_ok=True)
                except BaseException:
                    shutil.rmtree(sample_dir, ignore_errors=True)
                    raise
            return {key: sample[key] for key in
                    ("sample_id", "title", "category", "description", "attribution")}
        finally:
            lock.release()

    def delete_sample(self, sample_id: str) -> dict[str, str]:
        """从内置样例索引移除样例，并清理未被其他样例引用的图像文件。"""
        if not isinstance(sample_id, str) or not sample_id.strip():
            raise ServiceError("SAMPLE_NOT_FOUND", 404, "样例不存在")
        with self._samples_lock:
            samples_dir = self.settings.samples_dir
            index_path = samples_dir / "index.json"
            try:
                index = self.store_json(index_path)
            except FileNotFoundError as exc:
                raise ServiceError("SAMPLE_NOT_FOUND", 404, "样例不存在") from exc
            except (ValueError, OSError) as exc:
                logger.error("读取样例索引失败: %s", type(exc).__name__)
                raise ServiceError("INTERNAL_ERROR", 500, "样例索引无法读取") from exc
            if not isinstance(index, dict) or not isinstance(index.get("samples"), list):
                raise ServiceError("INTERNAL_ERROR", 500, "样例索引格式无效")
            samples = index["samples"]
            sample = next((item for item in samples
                           if isinstance(item, dict) and item.get("sample_id") == sample_id), None)
            if sample is None:
                raise ServiceError("SAMPLE_NOT_FOUND", 404, "样例不存在", {"sample_id": sample_id})

            removed_paths: set[Path] = set()
            for which in ("template", "test"):
                raw_path = sample.get(which)
                if not isinstance(raw_path, str) or not raw_path:
                    continue
                relative = PurePosixPath(raw_path.replace("\\", "/"))
                if relative.is_absolute() or ".." in relative.parts:
                    continue
                path = (samples_dir / Path(*relative.parts)).resolve()
                try:
                    path.relative_to(samples_dir.resolve())
                except ValueError:
                    continue
                removed_paths.add(path)

            updated = copy.deepcopy(index)
            updated["samples"] = [item for item in samples
                                  if not (isinstance(item, dict) and item.get("sample_id") == sample_id)]
            updated["generated_at"] = self._now_text(index.get("generated_at"))
            temporary = samples_dir / f".index-{secrets.token_hex(4)}.tmp"
            try:
                text = json.dumps(updated, ensure_ascii=False, indent=2) + "\n"
                with open(temporary, "w", encoding="utf-8", newline="\n") as fh:
                    fh.write(text)
                    fh.flush()
                    os.fsync(fh.fileno())
                os.replace(temporary, index_path)
            finally:
                temporary.unlink(missing_ok=True)

            referenced: set[Path] = set()
            for item in updated["samples"]:
                if not isinstance(item, dict):
                    continue
                for which in ("template", "test"):
                    raw_path = item.get(which)
                    if not isinstance(raw_path, str) or not raw_path:
                        continue
                    relative = PurePosixPath(raw_path.replace("\\", "/"))
                    if relative.is_absolute() or ".." in relative.parts:
                        continue
                    path = (samples_dir / Path(*relative.parts)).resolve()
                    try:
                        path.relative_to(samples_dir.resolve())
                    except ValueError:
                        continue
                    referenced.add(path)
            for path in removed_paths - referenced:
                try:
                    path.unlink(missing_ok=True)
                    path.parent.rmdir()
                except OSError:
                    pass
            return {"sample_id": sample_id, "title": str(sample.get("title", ""))}

    def health(self) -> dict[str, Any]:
        config_hash_value = ""
        try:
            cfg = self.detector.load_config(self.settings.config_path)
            config_hash_value = str(self.detector.config_hash(cfg))
        except Exception as exc:
            logger.warning("健康检查读取配置失败：%s", type(exc).__name__)
        return {"status": "ok", "version": APP_VERSION, "config_hash": config_hash_value}

    def image_response(self, task_id: str, kind: str) -> tuple[Path, str]:
        task = self.store.read_task(task_id)
        if kind not in IMAGE_URL_KINDS:
            raise ServiceError("IMAGE_NOT_FOUND", 404, "图像不存在", {"kind": kind})
        if kind in ("template", "test"):
            try:
                path = self.store.original_path(task_id, kind)
            except FileNotFoundError as exc:
                raise ServiceError("IMAGE_NOT_FOUND", 404, "图像不存在", {"kind": kind}) from exc
            media_type = MEDIA_TYPES.get(path.suffix.lower())
            if not path.is_file() or media_type is None:
                raise ServiceError("IMAGE_NOT_FOUND", 404, "图像不存在", {"kind": kind})
            return path, media_type
        if task.get("status") not in ("ok", "no_candidate"):
            raise ServiceError("IMAGE_NOT_FOUND", 404, "当前任务没有该图像", {"kind": kind})
        try:
            path = self.store.artifact_path(task_id, f"{kind}.png")
        except ValueError as exc:
            raise ServiceError("IMAGE_NOT_FOUND", 404, "图像不存在", {"kind": kind}) from exc
        if not path.is_file():
            raise ServiceError("IMAGE_NOT_FOUND", 404, "当前任务没有该图像", {"kind": kind})
        return path, "image/png"

    def comparison_template(self, task_id: str) -> np.ndarray:
        path, _ = self.image_response(task_id, "template")
        return self._decode_staged(path, "template")

    def pixel_difference(self, task_id: str, min_delta: int,
                         expected_round: int | None) -> tuple[np.ndarray, int, int]:
        # 复筛会替换配准产物；一次读取对应同一轮的变换和图像。
        lock = self._acquire(task_id)
        try:
            task = self.store.read_task(task_id)
            if task["status"] not in ("ok", "no_candidate"):
                raise ServiceError("IMAGE_NOT_FOUND", 404, "此任务没有可比较的配准图")
            if expected_round is not None and task["detection"]["round"] != expected_round:
                raise ServiceError("REVISION_CONFLICT", 409, "任务已复筛，请刷新后查看当前轮次")
            aligned_path = self.store.artifact_path(task_id, "aligned_test.png")
            if not aligned_path.is_file():
                raise ServiceError("IMAGE_NOT_FOUND", 404, "缺少配准图")
            aligned = self._decode_staged(aligned_path, "test")
            template = self.comparison_template(task_id)
            matrix = np.asarray(task["registration"]["matrix"], dtype=np.float64)
        finally:
            lock.release()

        height, width = template.shape
        # 与配准的双线性插值一致。填充或部分使用图外像素的边缘不参与比较。
        coverage = cv2.warpAffine(np.ones(template.shape, np.float32), matrix,
                                  (width, height), flags=cv2.INTER_LINEAR)
        valid = coverage == 1.0
        changed = (cv2.absdiff(aligned, template) >= min_delta) & valid
        brighter = aligned > template
        layer = np.zeros((height, width, 4), dtype=np.uint8)
        layer[changed & brighter] = (79, 77, 255, 255)   # BGRA 红色
        layer[changed & ~brighter] = (255, 119, 22, 255)  # 蓝色
        return layer, int(np.count_nonzero(changed)), int(np.count_nonzero(valid))

    # ------------------------------------------------------------------ review writes
    def _check_revision(self, task: dict[str, Any], expected: int | None) -> None:
        if expected is not None and expected != task["revision"]:
            raise ServiceError("REVISION_CONFLICT", 409, "任务已被其他窗口修改，请刷新后重试",
                               {"current_revision": task["revision"]})

    @staticmethod
    def _find_candidate(task: dict[str, Any], cid: str) -> dict[str, Any]:
        for cand in task.get("candidates", []):
            if cand.get("id") == cid:
                return cand
        raise ServiceError("CANDIDATE_NOT_FOUND", 404, "候选不存在", {"candidate_id": cid})

    @staticmethod
    def _check_review_text(note: str | None, reviewer: str | None) -> None:
        if note is not None and len(note) > 500:
            raise ServiceError("REVIEW_INVALID", 400, "备注不能超过 500 字", {"field": "note", "max_length": 500})
        if reviewer is not None and len(reviewer) > 50:
            raise ServiceError("REVIEW_INVALID", 400, "复核人不能超过 50 字", {"field": "reviewer", "max_length": 50})

    @staticmethod
    def _event(task_id: str, event_type: str, revision: int, ts: str, data: dict[str, Any]) -> dict[str, Any]:
        return {"ts": ts, "type": event_type, "revision": revision, "data": copy.deepcopy(data)}

    def update_review(self, task_id: str, cid: str, req: CandidatePatchRequest) -> dict[str, Any]:
        lock = self._acquire(task_id)
        try:
            task = self.store.read_task(task_id)
            self._check_revision(task, req.expected_revision)
            cand = self._find_candidate(task, cid)
            if not cand.get("active") is True:
                raise ServiceError("CANDIDATE_INACTIVE", 409, "该候选属于已归档的旧检测轮次，不能修改", {"candidate_id": cid})
            patch = req.review
            self._check_review_text(patch.note, patch.reviewer)
            review = cand["review"]
            if patch.status is not None:
                if patch.status == "pending":
                    review["status"] = "pending"
                    review["defect_type"] = None
                    review["reviewed_at"] = None
                elif patch.status == "rejected":
                    review["status"] = "rejected"
                    review["defect_type"] = None
                    review["reviewed_at"] = None  # 先清空，稍后写本次操作时间
                else:  # confirmed
                    effective_type = patch.defect_type if patch.defect_type is not None else review.get("defect_type")
                    if effective_type not in DEFECT_TYPES:
                        raise ServiceError("REVIEW_INVALID", 400, "确认缺陷前必须选择有效的缺陷类型",
                                           {"field": "defect_type"})
                    review["status"] = "confirmed"
                    review["defect_type"] = effective_type
            elif patch.defect_type is not None:
                # 仅已确认候选允许只改类型；其他状态忽略该字段（任务书 C 3.5）。
                if review.get("status") == "confirmed":
                    if patch.defect_type not in DEFECT_TYPES:
                        raise ServiceError("REVIEW_INVALID", 400, "缺陷类型不合法", {"field": "defect_type"})
                    review["defect_type"] = patch.defect_type
            if patch.note is not None:
                review["note"] = patch.note
            if patch.reviewer is not None:
                review["reviewer"] = patch.reviewer
            now = self._now_text(task.get("updated_at"))
            if patch.status in ("confirmed", "rejected"):
                review["reviewed_at"] = now
            cand["updated_at"] = now
            task["updated_at"] = now
            task["revision"] = int(task["revision"]) + 1
            self.store.write_task(task_id, task)
            self.store.append_event(task_id, self._event(
                task_id, "review_updated", task["revision"], now,
                {"candidate_id": cid, "review": review},
            ))
            return {"revision": task["revision"], "candidate": copy.deepcopy(cand),
                    "counts": compute_counts(task["candidates"])}
        finally:
            lock.release()

    def add_manual(self, task_id: str, req: CandidateCreateRequest) -> dict[str, Any]:
        lock = self._acquire(task_id)
        try:
            task = self.store.read_task(task_id)
            self._check_revision(task, req.expected_revision)
            if req.defect_type not in DEFECT_TYPES:
                raise ServiceError("REVIEW_INVALID", 400, "缺陷类型不合法", {"field": "defect_type"})
            self._check_review_text(req.note, req.reviewer)
            bbox = req.bbox
            width, height = bbox.x2 - bbox.x1, bbox.y2 - bbox.y1
            if bbox.x1 >= bbox.x2 or bbox.y1 >= bbox.y2 or min(width, height) < 3:
                raise ServiceError("BBOX_TOO_SMALL", 400, "人工框过小：宽高均不得小于 3 像素",
                                   {"bbox": {"x1": bbox.x1, "y1": bbox.y1, "x2": bbox.x2, "y2": bbox.y2}})
            image_w = int(task["images"]["template"]["width"])
            image_h = int(task["images"]["template"]["height"])
            if bbox.x1 < 0 or bbox.y1 < 0 or bbox.x2 > image_w or bbox.y2 > image_h:
                raise ServiceError("BBOX_OUT_OF_BOUNDS", 400, "人工框超出图像范围",
                                   {"image_size": {"width": image_w, "height": image_h}})
            now = self._now_text(task.get("updated_at"))
            seq = int(task["next_candidate_seq"])
            cand = {
                "id": f"C{seq:04d}",
                "source": "manual",
                "round": None,
                "active": True,
                "bbox": {"x1": bbox.x1, "y1": bbox.y1, "x2": bbox.x2, "y2": bbox.y2},
                "polarity": "unknown",
                "score": None, "area_px": None, "mean_abs_diff": None, "peak_abs_diff": None,
                "elongation": None, "fill_ratio": None,
                "flags": [],
                "review": {"status": "confirmed", "defect_type": req.defect_type,
                           "note": req.note, "reviewer": req.reviewer, "reviewed_at": now},
                "created_at": now, "updated_at": now,
            }
            task["candidates"].append(cand)
            task["next_candidate_seq"] = seq + 1
            task["revision"] = int(task["revision"]) + 1
            task["updated_at"] = now
            self.store.write_task(task_id, task)
            self.store.append_event(task_id, self._event(
                task_id, "candidate_added", task["revision"], now, {"candidate_id": cand["id"]},
            ))
            return {"revision": task["revision"], "candidate": copy.deepcopy(cand),
                    "counts": compute_counts(task["candidates"])}
        finally:
            lock.release()

    def delete_candidate(self, task_id: str, cid: str, expected_revision: int | None = None) -> dict[str, Any]:
        lock = self._acquire(task_id)
        try:
            task = self.store.read_task(task_id)
            self._check_revision(task, expected_revision)
            cand = self._find_candidate(task, cid)
            if cand.get("source") == "algorithm":
                raise ServiceError("CANNOT_DELETE_ALGORITHM_CANDIDATE", 409,
                                   "算法候选不可删除，只能随复筛归档", {"candidate_id": cid})
            if not cand.get("active") is True:
                raise ServiceError("CANDIDATE_INACTIVE", 409, "候选已失效", {"candidate_id": cid})
            snapshot = copy.deepcopy(cand)
            task["candidates"] = [c for c in task["candidates"] if c.get("id") != cid]
            now = self._now_text(task.get("updated_at"))
            task["revision"] = int(task["revision"]) + 1
            task["updated_at"] = now
            self.store.write_task(task_id, task)
            # 审计事件 data 保留被删候选的完整快照。
            self.store.append_event(task_id, self._event(
                task_id, "candidate_deleted", task["revision"], now, snapshot,
            ))
            return {"revision": task["revision"], "deleted": cid,
                    "counts": compute_counts(task["candidates"])}
        finally:
            lock.release()

    # ------------------------------------------------------------------ export
    def export_csv(self, task_id: str) -> tuple[bytes, str]:
        lock = self._acquire(task_id)
        try:
            task = self.store.read_task(task_id)
            data = build_csv(task)
            now_dt = self._clock()
            if now_dt.tzinfo is None:
                now_dt = now_dt.astimezone()
            stamp = now_dt.strftime("%Y%m%d-%H%M%S")
            exports_dir = self.store.task_dir(task_id) / "exports"
            exports_dir.mkdir(parents=True, exist_ok=True)
            saved = exports_dir / f"review_{stamp}.csv"
            saved.write_bytes(data)
            row_count = sum(1 for c in task.get("candidates", []) if c.get("active") is True)
            event_ts = _strictly_later(task.get("updated_at"), now_iso(now_dt))
            self.store.append_event(task_id, self._event(
                task_id, "exported", task["revision"], event_ts,
                {"filename": saved.name, "rows": row_count},
            ))
            return data, f"review_{task_id}.csv"
        finally:
            lock.release()

    # ------------------------------------------------------------------ P1 calibration
    def propose_calibration(self, task_id: str, expected_revision: int | None = None) -> dict[str, Any]:
        lock = self._acquire(task_id)
        try:
            task = self.store.read_task(task_id)
            self._check_revision(task, expected_revision)
            proposals = task.setdefault("calibration", {}).setdefault("proposals", [])
            proposal_id = f"P-{len(proposals) + 1}"
            if self._config_pending:
                self._apply_initial_detector_config()
                self._config_pending = False
            try:
                raw_proposal = self.detector.propose_calibration(
                    copy.deepcopy(task.get("candidates", [])),
                    copy.deepcopy(task.get("detection", {}).get("params", {})),
                    copy.deepcopy(self._calibration_cfg),
                )
            except (CalibrationUnavailable, ImportError, AttributeError, NotImplementedError) as exc:
                raise ServiceError("CALIBRATION_INVALID", 409, "校准功能未启用") from exc
            if not isinstance(raw_proposal, dict):
                raise ValueError("propose_calibration must return a dict")
            proposal = copy.deepcopy(raw_proposal)
            now = self._now_text(task.get("updated_at"))
            # 这些字段由后端负责；覆盖算法返回值中的同名键，保证审计基准准确。
            proposal["proposal_id"] = proposal_id
            proposal["base_revision"] = int(task["revision"]) + 1
            proposal["base_config_hash"] = str(task.get("detection", {}).get("config_hash", ""))
            proposal["applied"] = False
            proposal["applied_at"] = None
            proposals.append(proposal)
            task["revision"] = proposal["base_revision"]
            task["updated_at"] = now
            self.store.write_task(task_id, task)
            self.store.append_event(task_id, self._event(
                task_id, "calibration_proposed", task["revision"], now,
                {"proposal_id": proposal_id, "status": proposal.get("status")},
            ))
            return {"revision": task["revision"], "proposal": copy.deepcopy(proposal)}
        finally:
            lock.release()

    def rescreen(self, task_id: str, expected_revision: int | None, proposal_id: str) -> dict[str, Any]:
        lock = self._acquire(task_id)
        try:
            task = self.store.read_task(task_id)
            self._check_revision(task, expected_revision)
            proposals = task.get("calibration", {}).get("proposals", [])
            proposal = next((p for p in proposals if p.get("proposal_id") == proposal_id), None)
            if proposal is None:
                raise ServiceError("CALIBRATION_INVALID", 409, "校准提案不存在", {"proposal_id": proposal_id})
            if proposal.get("applied") is True:
                raise ServiceError("CALIBRATION_INVALID", 409, "该提案已应用，不能重复复筛", {"proposal_id": proposal_id})
            if proposal.get("status") not in ("ok", "partial"):
                raise ServiceError("CALIBRATION_INVALID", 409,
                                   "该提案不可应用：仅状态为 ok 或 partial 的校准提案可以复筛",
                                   {"proposal_id": proposal_id, "status": proposal.get("status")})
            # base_revision 是提案落盘后的修订号，与接口返回的 revision 一致。
            # 生成提案后只要再有任何修改，该条件即不再成立。
            if proposal.get("base_revision") != int(task["revision"]):
                raise ServiceError("CALIBRATION_INVALID", 409,
                                   "提案已过期（任务在生成提案后又被修改），请重新生成提案",
                                   {"proposal_id": proposal_id})
            try:
                old_params = copy.deepcopy(task["detection"]["params"])
                new_params = copy.deepcopy(old_params)
                new_params.setdefault("detect", {})
                for key, change in (proposal.get("changes") or {}).items():
                    if not isinstance(change, dict) or "to" not in change:
                        raise ValueError("invalid calibration change")
                    new_params["detect"][key] = copy.deepcopy(change["to"])
                new_cfg = self.detector.config_from_dict(new_params)
            except (CalibrationUnavailable, ImportError, AttributeError, NotImplementedError) as exc:
                raise ServiceError("CALIBRATION_INVALID", 409, "校准功能未启用") from exc
            except (KeyError, TypeError, ValueError) as exc:
                raise ServiceError("CALIBRATION_INVALID", 409, "校准提案的参数无效，无法应用",
                                   {"proposal_id": proposal_id}) from exc

            old_round = int(task["detection"]["round"])
            new_round = old_round + 1
            id_start = int(task["next_candidate_seq"])
            try:
                tpl = self.detector.load_image(self.store.original_path(task_id, "template"))
                tst = self.detector.load_image(self.store.original_path(task_id, "test"))
                result = self.detector.detect_pair(tpl, tst, new_cfg, id_start=id_start)
                raw = result.to_dict()
                new_status = str(raw.get("status", getattr(result, "status", "")))
                if new_status not in ("ok", "no_candidate"):
                    reason = (raw.get("reason_code") if new_status == "registration_failed"
                              else getattr(result, "reason_code", None)) or "DETECTION_ERROR"
                    raise _RescreenFailure(reason)
                new_algo = ([_candidate_from_detection(c, new_round, "") for c in raw.get("candidates", [])]
                            if new_status == "ok" else [])
                if new_status == "ok" and not new_algo:
                    new_status = "no_candidate"
                new_registration = copy.deepcopy(raw["registration"])
                new_params_out = copy.deepcopy(raw["params"])
                new_hash = str(raw.get("config_hash", ""))
                new_timing = copy.deepcopy(raw["timing_ms"])
                new_warnings = copy.deepcopy(raw.get("warnings", []))
            except _RescreenFailure as exc:
                logger.warning("任务 %s 使用提案 %s 复筛被门控拒绝：%s", task_id, proposal_id, exc.reason)
                raise ServiceError("CALIBRATION_INVALID", 409, MESSAGE_RESCREEN_FAILED,
                                   {"reason_code": exc.reason}) from exc
            except Exception:
                logger.error("任务 %s 使用提案 %s 复筛异常：\n%s", task_id, proposal_id, traceback.format_exc())
                raise ServiceError("CALIBRATION_INVALID", 409, MESSAGE_RESCREEN_FAILED,
                                   {"reason_code": "DETECTION_ERROR"})

            # ---- 以下到写盘之前全部在内存副本上完成；检测失败时从未触碰任务或产物。
            updated = copy.deepcopy(task)
            now = self._now_text(task.get("updated_at"))
            for old_cand in updated["candidates"]:
                if old_cand.get("source") == "algorithm" and old_cand.get("active") is True:
                    old_cand["active"] = False
                    # review / updated_at 保持原值，完整保留复核痕迹。
            for cand in new_algo:
                cand["created_at"] = now
                cand["updated_at"] = now
            updated["candidates"].extend(new_algo)
            updated["next_candidate_seq"] = id_start + len(new_algo)
            updated["status"] = new_status
            updated["status_detail"] = _status_detail(new_status, None)
            updated["registration"] = new_registration
            updated["images"].update(self._artifact_urls(task_id))
            det = updated["detection"]
            det["round"] = new_round
            det["config_hash"] = new_hash
            det["params"] = new_params_out
            det["timing_ms"] = new_timing
            det["warnings"] = new_warnings
            det.setdefault("rounds", []).append({
                "round": new_round, "config_hash": new_hash, "params": copy.deepcopy(new_params_out),
                "proposal_id": proposal_id, "changes": copy.deepcopy(proposal.get("changes") or {}),
                "finished_at": now, "status": new_status,
            })
            for p in updated["calibration"]["proposals"]:
                if p.get("proposal_id") == proposal_id:
                    p["applied"] = True
                    p["applied_at"] = now
                    break
            updated["revision"] = int(task["revision"]) + 1
            updated["updated_at"] = now
            # 先原子覆盖产物（临时文件 → os.replace），再原子写 task.json。
            self._write_artifacts(task_id, result, replace=True)
            self.store.write_task(task_id, updated)
            self.store.append_event(task_id, self._event(
                task_id, "rescreen_applied", updated["revision"], now,
                {"proposal_id": proposal_id, "round": new_round, "status": new_status,
                 "changes": copy.deepcopy(proposal.get("changes") or {})},
            ))
            return _with_counts(updated)
        finally:
            lock.release()


class _RescreenFailure(Exception):
    def __init__(self, reason: str):
        self.reason = reason
        super().__init__(reason)


def exc_details(exc: Exception) -> dict[str, Any]:
    """只取验证异常中可公开的尺寸信息，不回显堆栈或绝对路径。"""
    raw = getattr(exc, "details", None)
    if not isinstance(raw, dict):
        return {}
    allowed = ("template", "test", "width", "height", "min_image_side", "max_image_pixels")
    out: dict[str, Any] = {}
    for key in allowed:
        value = raw.get(key)
        if isinstance(value, dict):
            out[key] = {k: int(value[k]) for k in ("width", "height") if k in value}
        elif isinstance(value, (int, float)) and not isinstance(value, bool):
            out[key] = value
    return out
