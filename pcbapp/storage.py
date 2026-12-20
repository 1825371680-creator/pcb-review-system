"""纯文件存储层：不包含复核、校准等业务规则。

每个任务一个目录，task.json 通过“同目录临时文件 → fsync → os.replace”原子替换。
所有路径均由后端生成，用户的文件名从不参与磁盘路径拼接。
"""

from __future__ import annotations

import copy
import json
import os
import re
import secrets
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

from .errors import TaskNotFound

TASK_ID_RE = re.compile(r"^T\d{8}-\d{6}-[0-9a-f]{6}$")
ARTIFACT_NAMES = frozenset({"aligned_test.png", "diff_missing.png", "diff_extra.png"})
ORIGINAL_KINDS = ("template", "test")
ALLOWED_EXTENSIONS = frozenset({".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff"})


class TaskStore:
    """data_dir/tasks/<task_id>/ 下的 JSON、原始字节与产物文件。"""

    def __init__(self, data_dir: Path):
        self.data_dir = Path(data_dir)
        self.tasks_dir = self.data_dir / "tasks"

    def new_task_id(self, now: datetime) -> str:
        return "T" + now.strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(3)

    def task_dir(self, task_id: str) -> Path:
        # fullmatch：拒绝路径分隔符、..、大小写错误、额外换行等任何非法形式。
        if not isinstance(task_id, str) or TASK_ID_RE.fullmatch(task_id) is None:
            raise TaskNotFound(str(task_id))
        candidate = self.tasks_dir / task_id
        # 双保险：正则已排除分隔符；再确认解析后仍直接位于 tasks 根目录。
        try:
            candidate.resolve().relative_to(self.tasks_dir.resolve())
        except (ValueError, OSError) as exc:  # pragma: no cover - 正则已覆盖
            raise TaskNotFound(str(task_id)) from exc
        if candidate.parent != self.tasks_dir:
            raise TaskNotFound(str(task_id))
        return candidate

    def exists(self, task_id: str) -> bool:
        try:
            return self.task_dir(task_id).is_dir()
        except TaskNotFound:
            return False

    def ensure_tasks_root(self) -> Path:
        self.tasks_dir.mkdir(parents=True, exist_ok=True)
        return self.tasks_dir

    def create_dir(self, task_id: str) -> Path:
        directory = self.task_dir(task_id)
        self.ensure_tasks_root()
        directory.mkdir(parents=False, exist_ok=False)
        return directory

    def delete_dir(self, task_id: str) -> None:
        directory = self.task_dir(task_id)
        if directory.exists():
            shutil.rmtree(directory)

    def read_task(self, task_id: str) -> dict[str, Any]:
        path = self.task_dir(task_id) / "task.json"
        try:
            raw = path.read_bytes()
        except FileNotFoundError as exc:
            raise TaskNotFound(task_id) from exc
        task = json.loads(raw.decode("utf-8"))
        if not isinstance(task, dict):
            raise ValueError("task.json 顶层必须为对象")
        return task

    def write_task(self, task_id: str, task: dict[str, Any]) -> None:
        directory = self.task_dir(task_id)
        target = directory / "task.json"
        tmp = directory / "task.json.tmp"
        try:
            # 先完成全部序列化，json.dumps 失败时不会触碰任何文件。
            text = json.dumps(task, ensure_ascii=False, indent=2) + "\n"
            with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(text)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, target)
        except BaseException:
            # 尽力清理半成品临时文件；绝不删除旧的 task.json。
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            raise

    def append_event(self, task_id: str, event: dict[str, Any]) -> None:
        directory = self.task_dir(task_id)
        line = json.dumps(event, ensure_ascii=False) + "\n"
        with open(directory / "events.jsonl", "a", encoding="utf-8", newline="\n") as fh:
            fh.write(line)
            fh.flush()

    def read_events(self, task_id: str) -> list[dict[str, Any]]:
        """读取审计日志（供测试/人工排障使用，不是 HTTP 契约的一部分）。"""
        path = self.task_dir(task_id) / "events.jsonl"
        if not path.is_file():
            return []
        events: list[dict[str, Any]] = []
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                events.append(json.loads(line))
        return events

    def list_task_ids(self) -> list[str]:
        if not self.tasks_dir.is_dir():
            return []
        ids: list[str] = []
        for entry in self.tasks_dir.iterdir():
            if entry.is_dir() and TASK_ID_RE.fullmatch(entry.name):
                ids.append(entry.name)
        return sorted(ids)

    def original_path(self, task_id: str, which: str) -> Path:
        if which not in ORIGINAL_KINDS:
            raise ValueError(f"unknown original kind: {which}")
        task = self.read_task(task_id)
        image = task.get("images", {}).get(which, {})
        # 合约示例不包含 ext 字段。保存时使用了统一小写扩展名；从展示文件名
        # （仅取 basename 的后缀）重建。若旧数据显式带 ext 也兼容读取。
        ext = str(image.get("ext") or "").lower()
        if not ext:
            filename = str(image.get("filename", ""))
            ext = Path(filename.replace("\\", "/")).suffix.lower()
        if ext not in ALLOWED_EXTENSIONS:
            raise FileNotFoundError(f"missing saved extension for {which}")
        return self.task_dir(task_id) / "original" / f"{which}{ext}"

    def artifact_path(self, task_id: str, name: str) -> Path:
        if name not in ARTIFACT_NAMES:
            raise ValueError(f"unknown artifact: {name}")
        return self.task_dir(task_id) / "artifacts" / name

    def relative_original(self, task_id: str, which: str) -> Path:
        """相对于任务目录的原图路径；任务目录尚未创建时无法读取。"""
        return self.original_path(task_id, which).relative_to(self.task_dir(task_id))

    def original_url_path(self, task_id: str, which: str) -> str:
        ext = self.original_path(task_id, which).suffix
        return f"/api/tasks/{task_id}/images/{which}{ext}"

    def clone_task(self, task_id: str) -> dict[str, Any]:
        return copy.deepcopy(self.read_task(task_id))
