"""HTTP 请求体模型（只做结构校验；枚举与文本长度等业务规则在 tasks.py）。

设计选择（与 docs/API.md 一致）：
- ``ReviewPatch.status`` 用 Literal 校验，非法值由 FastAPI 转为 422 INVALID_REQUEST；
- ``defect_type`` 用普通 str，由业务层返回 400 REVIEW_INVALID；
- note/reviewer 的长度由业务层返回 400 REVIEW_INVALID，而不是 422。
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

DEFECT_TYPES = ("open", "short", "mousebite", "spur", "copper", "pin_hole", "other")
REVIEW_STATUSES = ("pending", "confirmed", "rejected")
POLARITIES = ("missing_copper", "extra_copper", "mixed", "unknown")


class BBox(BaseModel):
    x1: int
    y1: int
    x2: int
    y2: int


class ReviewPatch(BaseModel):
    status: Literal["pending", "confirmed", "rejected"] | None = None
    defect_type: str | None = None
    note: str | None = None
    reviewer: str | None = None


class CandidatePatchRequest(BaseModel):
    expected_revision: int | None = None
    review: ReviewPatch


class CandidateCreateRequest(BaseModel):
    expected_revision: int | None = None
    bbox: BBox
    defect_type: str
    note: str = ""
    reviewer: str = ""


class FromSampleRequest(BaseModel):
    sample_id: str
    micro_hints: bool | None = None


class SaveSampleRequest(BaseModel):
    title: str
    category: Literal["defect", "zero", "regfail"]
    description: str = ""


class RevisionRequest(BaseModel):
    expected_revision: int | None = None


class RescreenRequest(BaseModel):
    expected_revision: int | None = None
    proposal_id: str
