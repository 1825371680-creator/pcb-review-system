"""后端业务异常与纯存储层异常。"""

from __future__ import annotations

from typing import Any


class TaskNotFound(Exception):
    """任务不存在，或 task_id 不符合安全格式。"""

    def __init__(self, task_id: str):
        self.task_id = task_id
        super().__init__(f"task not found: {task_id}")


class TaskBusy(Exception):
    """等待任务写锁超时。"""

    def __init__(self, task_id: str):
        self.task_id = task_id
        super().__init__(f"task busy: {task_id}")


class ServiceError(Exception):
    """可直接映射为统一 HTTP 错误体的业务异常。"""

    def __init__(self, code: str, http_status: int, message: str,
                 details: dict[str, Any] | None = None):
        self.code = str(code)
        self.http_status = int(http_status)
        self.message = str(message)
        self.details = dict(details) if details else {}
        super().__init__(f"{self.code} ({self.http_status}): {self.message}")

    def to_payload(self) -> dict[str, Any]:
        return {
            "error": {
                "code": self.code,
                "message": self.message,
                "details": self.details,
            }
        }
