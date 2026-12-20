"""pcbvision 异常类型。"""

from __future__ import annotations

ALLOWED_CODES = frozenset(
    {
        "IMAGE_DECODE_FAILED",
        "IMAGE_TOO_LARGE",
        "IMAGE_TOO_SMALL",
        "SIZE_MISMATCH",
        "INVALID_INPUT",
        "UNSUPPORTED_FORMAT",
    }
)


class ImageValidationError(Exception):
    """输入图像不合法时抛出。code 见架构书 6.7 / 任务书 A 3.1。"""

    def __init__(self, code: str, message: str, details: dict | None = None):
        self.code = code
        self.message = message
        self.details = dict(details) if details else {}
        super().__init__(f"{code}: {message}")
