"""PCB 裸板外观缺陷筛查与复核系统：后端启动入口。

等价于 ``uvicorn pcbapp.api:app --host 127.0.0.1 --port 8000 --workers 1``。
任务锁为进程内锁，禁止使用多 worker。
"""

from __future__ import annotations

import os

import uvicorn

from pcbapp.api import app  # noqa: F401  （供 uvicorn pcbapp.api:app 使用）


if __name__ == "__main__":
    uvicorn.run(
        "pcbapp.api:app",
        host=os.environ.get("PCB_HOST", "127.0.0.1"),
        port=int(os.environ.get("PCB_PORT", "8000")),
        workers=1,
    )
